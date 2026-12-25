"""DEMO entrypoint: public browser demos of fictional businesses.

Separate LiveKit project, separate ElevenLabs key/account, separate demo/.env.local.
Bookings, cancellations and staff relays live only in memory for one session. No stored data, hard time limit.
Only demo/personas.json is reachable.
Run:  uv run demo/agent.py demo-dental   |   uv run demo/agent.py dev
      (console mode is used by default when only a persona is given)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from livekit import agents  # noqa: E402
from livekit.agents import AgentServer, tokenize, utils  # noqa: E402
from livekit.agents.beta import EndCallTool  # noqa: E402

from core.receptionist import (  # noqa: E402
    Receptionist,
    build_instructions,
    build_llm,
    build_speech,
    exit_local_console,
    make_session,
    with_trailing_pause,
)
from core.recording import (  # noqa: E402
    attach_recording_copy,
    disable_cloud_upload,
    recording_start_options,
)
from demo.booking import (  # noqa: E402
    create_tools,
    cursor_tools,
    tool_instructions_for,
)
from demo.greeting_cache import ensure_greeting_audio  # noqa: E402
from demo.pronunciation import pronunciation_locator, spoken_text  # noqa: E402
from demo.standard_messages import StandardMessageCache  # noqa: E402
from demo.config import (  # noqa: E402
    AGENT_NAME,
    DEMO_RULES,
    DEMO_TIME_LIMIT_MESSAGE,
    MAX_DEMO_SECONDS,
    PERSONAS,
    RECORD_CONVERSATIONS,
    RECORDINGS_DIR,
)

logger = logging.getLogger("receptionist.demo")

server = AgentServer()


def demo_tts_kwargs() -> dict:
    kwargs = {
        # Match production: keep short sentences together so they are not read
        # as Russian when synthesized alone.
        "word_tokenizer": tokenize.blingfire.SentenceTokenizer(min_token_len=180),
    }
    try:
        kwargs["pronunciation_dictionary_locators"] = [pronunciation_locator()]
    except Exception:
        logger.exception("demo pronunciation dictionary unavailable")
    return kwargs


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: agents.JobContext) -> None:
    # The token server passes {"persona": "..."} as job metadata.
    meta = json.loads(ctx.job.metadata or "{}")
    # DEFAULT_PERSONA is only for local console testing; real sessions always carry a persona.
    persona_id = meta.get("persona") or os.getenv("DEFAULT_PERSONA", "")
    persona = PERSONAS[persona_id]  # unknown persona raises: fail loudly
    logger.info("demo started", extra={"persona": persona_id})

    booking, booking_tools = create_tools(persona)
    end_call = EndCallTool(
        extra_description=(
            "Call only when the caller says goodbye or clearly ends the conversation. "
            "Never call it while a request is in progress."
        ),
        end_instructions=(
            "Say one short polite goodbye in Bulgarian, exactly once. "
            "The call will end after you finish speaking."
        ),
        delete_room=True,
        ignore_on_enter=True,
    )
    tools = [*booking_tools, end_call]
    instructions = build_instructions(
        persona,
        can_save=False,
        can_end_call=True,
        tool_instructions=tool_instructions_for(persona),
        extra_rules=DEMO_RULES,
    )
    stt, tts = build_speech(persona, tts_kwargs=demo_tts_kwargs())
    session_llm = build_llm(
        persona_id,
        persona,
        instructions=instructions,
        custom_tools=cursor_tools(booking),
        workspace=HERE,
    )
    session = make_session(persona, llm=session_llm, stt=stt, tts=tts)
    agent = Receptionist(
        persona_id,
        persona,
        instructions=instructions,
        tools=tools,
        message_cache=StandardMessageCache(persona_id, persona),
        text_transform=spoken_text,
    )

    @session.on("close")
    def _on_session_close(_event) -> None:
        exit_local_console()

    record = recording_start_options(RECORD_CONVERSATIONS)
    if record is not None:
        attach_recording_copy(
            session,
            source=ctx.session_directory / "audio.ogg",
            directory=RECORDINGS_DIR,
            label=persona_id,
        )
    if record is None:
        await session.start(room=ctx.room, agent=agent)
    else:
        await session.start(room=ctx.room, agent=agent, record=record)
        disable_cloud_upload(session)

    # Hard stop so a demo can never run (and bill) indefinitely.
    async def end_demo() -> None:
        await asyncio.sleep(MAX_DEMO_SECONDS)
        final_message = f"{DEMO_TIME_LIMIT_MESSAGE} {persona['goodbye']}"
        try:
            if tts is not None:
                await session.say(
                    spoken_text(final_message),
                    allow_interruptions=False,
                    add_to_chat_ctx=False,
                ).wait_for_playout()
        finally:
            session.shutdown(drain=False)
            await ctx.delete_room()  # removes the visitor too, so the slot frees up

    limit_task = asyncio.create_task(end_demo())

    async def stop_timer() -> None:
        limit_task.cancel()

    ctx.add_shutdown_callback(stop_timer)
    if tts is not None:
        try:
            audio_path = await asyncio.to_thread(
                ensure_greeting_audio, persona_id, persona
            )
        except Exception:
            logger.exception("demo greeting recording failed; speaking it live")
            audio_path = None
        if audio_path is not None:
            await session.say(
                spoken_text(persona["greeting"]),
                audio=with_trailing_pause(
                    utils.audio.audio_frames_from_file(str(audio_path))
                ),
                allow_interruptions=False,
            )
        else:
            await session.say(
                spoken_text(persona["greeting"]),
                allow_interruptions=False,
            )
    else:
        logger.info("greeting ready for text mode: %s", persona["greeting"])


def _configure_cli(argv: list[str]) -> list[str]:
    """Allow a persona argument like chat.py: `agent.py demo-hotel` or
    `agent.py console demo-hotel`. With no subcommand, console mode is used."""
    args = list(argv[1:])
    persona = None
    for index, arg in enumerate(args):
        if arg in PERSONAS:
            persona = arg
            del args[index]
            break
    if args and not args[0].startswith("-") and args[0] not in {
        "console",
        "start",
        "dev",
        "connect",
        "download-files",
    }:
        choices = ", ".join(PERSONAS)
        raise SystemExit(
            f"Unknown persona or command {args[0]!r}. "
            f"Personas: {choices}. Commands: console, dev, start, connect, download-files."
        )
    if persona:
        os.environ["DEFAULT_PERSONA"] = persona
    if not args:
        args = ["console"]
    return [argv[0], *args]


if __name__ == "__main__":
    sys.argv = _configure_cli(sys.argv)
    agents.cli.run_app(server)
