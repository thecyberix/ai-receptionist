"""Avela Systems' own public phone line.

Answers questions about Avela and takes messages in conversation. There are no LLM tools:
when the call ends, the caller's number and the full transcript are emailed to you.

Run:  .venv\\Scripts\\python.exe avela\\agent.py console   |   .venv\\Scripts\\python.exe avela\\agent.py dev
"""

import asyncio
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # make the shared "core" and "avela" packages importable

from dotenv import load_dotenv  # noqa: E402
from livekit import agents  # noqa: E402
from livekit.agents import Agent, AgentServer, llm, utils  # noqa: E402
from livekit.agents.beta import EndCallTool  # noqa: E402

from avela.call_limit import reserve_call  # noqa: E402
from avela.greeting_cache import ensure_greeting_audio  # noqa: E402
from avela.instructions import build_instructions as _build_instructions  # noqa: E402
from avela.mailer import build_email, send_email  # noqa: E402
from avela.pronunciation import spoken_text  # noqa: E402
from avela.standard_messages import StandardMessageCache  # noqa: E402
from avela.text import sanitize_stream_piece  # noqa: E402
from core.receptionist import (  # noqa: E402
    Receptionist,
    build_speech,
    exit_local_console,
    load_config,
    make_session,
    with_trailing_pause,
)

load_dotenv(HERE / ".env.local")
logger = logging.getLogger("avela.line")

CONFIG = load_config(HERE / "config.json")
AGENT_NAME = os.getenv("AGENT_NAME", "avela-line")  # must match the SIP dispatch rule
# Hard cap at 5 minutes; MAX_CALL_SECONDS in the env can only lower it.
MAX_CALL_SECONDS = max(1, min(int(os.getenv("MAX_CALL_SECONDS", "300")), 300))
DAILY_CALL_LIMIT = max(1, int(os.getenv("MAX_CALLS_PER_DAY", "2")))
CALL_LIMIT_DB = Path(os.getenv("CALL_LIMIT_DB") or (HERE / ".state" / "calls.sqlite3")).expanduser()
LIMIT_REACHED_MESSAGE = CONFIG["limit_reached"].format(limit=DAILY_CALL_LIMIT)
TZ = ZoneInfo("Europe/Sofia")

# Fail at startup, not after a call has been lost.
SENDER = os.environ["EMAIL_FROM"]
RECIPIENT = os.environ["EMAIL_TO"]
SMTP = {
    "host": os.environ["SMTP_HOST"],
    "port": int(os.getenv("SMTP_PORT", "587")),
    "user": os.getenv("SMTP_USER", ""),
    "password": os.getenv("SMTP_PASSWORD", ""),
    "security": os.getenv("SMTP_SECURITY", "starttls"),
}


def build_instructions(caller: str) -> str:
    """Phone instructions with the caller's number and the end_call rule."""
    return _build_instructions(CONFIG, caller, can_end_call=True)


def make_end_call() -> EndCallTool:
    return EndCallTool(
        extra_description=(
            "Call immediately when the caller's request is finished and they confirm they need "
            "nothing else, or when the caller says goodbye or clearly ends the conversation. "
            "Never call it while a request is still in progress."
        ),
        end_instructions=(
            "Say one short polite goodbye in Bulgarian, exactly once. Do not repeat the callback "
            "promise or any earlier information; the call will end after you finish speaking."
        ),
        delete_room=True,
        ignore_on_enter=True,
    )


class AvelaReceptionist(Receptionist):
    """Receptionist with an extra cleanup for stray English words in Bulgarian replies."""

    async def llm_node(self, chat_ctx, tools, model_settings):
        async for chunk in super().llm_node(chat_ctx, tools, model_settings):
            if isinstance(chunk, str):
                cleaned = sanitize_stream_piece(chunk)
                if cleaned != chunk:
                    logger.warning("removed stray non-Bulgarian fragment from reply")
                if cleaned:
                    yield cleaned
            elif isinstance(chunk, llm.ChatChunk) and chunk.delta is not None and chunk.delta.content:
                original = chunk.delta.content
                cleaned = sanitize_stream_piece(original)
                if cleaned != original:
                    logger.warning("removed stray non-Bulgarian fragment from reply")
                chunk.delta.content = cleaned
                yield chunk
            else:
                yield chunk


def build_receptionist(caller: str) -> Receptionist:
    """The shared Receptionist wrapper adds Bulgarian cleanup and caches standard replies."""
    return AvelaReceptionist(
        AGENT_NAME,
        CONFIG,
        instructions=build_instructions(caller),
        tools=[make_end_call()],
        message_cache=StandardMessageCache(AGENT_NAME, CONFIG),
        text_transform=spoken_text,
    )


# The default shutdown window is 10 s, too short for retrying an email.
server = AgentServer(shutdown_process_timeout=60)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: agents.JobContext) -> None:
    caller = ""
    await ctx.connect()
    if not ctx.is_fake_job():  # console mode has no phone participant
        participant = await ctx.wait_for_participant()
        caller = participant.attributes.get("sip.phoneNumber", "")

    allowed = True
    try:
        allowed, _used = reserve_call(CALL_LIMIT_DB, caller, limit=DAILY_CALL_LIMIT)
    except Exception:
        # A broken counter must not block a real caller.
        logger.exception("call limit check failed; allowing the call")

    if not allowed:
        logger.info("daily call limit reached")
        session = make_session(CONFIG)
        await session.start(room=ctx.room, agent=Agent(instructions=build_instructions(caller)))
        await session.say(LIMIT_REACHED_MESSAGE, allow_interruptions=False).wait_for_playout()
        try:
            await ctx.delete_room()
        except Exception:
            logger.warning("could not delete room")
        finally:
            ctx.shutdown(reason="daily call limit reached")
        return

    logger.info("call started")
    started = datetime.now(TZ)
    stt, tts = build_speech(CONFIG)
    session = make_session(CONFIG, stt=stt, tts=tts)

    email_done = False
    email_lock = asyncio.Lock()

    async def email_call() -> None:
        nonlocal email_done
        if email_done:
            return
        async with email_lock:
            if email_done:
                return
            email_done = True
            try:
                transcript = [
                    (item.role, item.text_content)
                    for item in session.history.items
                    if item.type == "message"
                    and item.role in ("user", "assistant")
                    and item.text_content
                ]
                msg = build_email(
                    sender=SENDER,
                    recipient=RECIPIENT,
                    caller=caller,
                    started=started,
                    duration_s=int((datetime.now(TZ) - started).total_seconds()),
                    transcript=transcript,
                )
                logger.info("sending call email")
                if await asyncio.to_thread(send_email, msg, **SMTP):
                    logger.info("call email sent")
                else:
                    # Last resort. On managed hosting this file does not survive a redeploy.
                    unsent = HERE / "unsent"
                    unsent.mkdir(exist_ok=True)
                    path = unsent / f"{started:%Y%m%d-%H%M%S}.eml"
                    path.write_bytes(bytes(msg))
                    logger.error("call email could not be sent; saved to %s", path)
            except Exception:
                logger.exception("call email failed")
            finally:
                # Must happen only after the email attempt, otherwise console mode exits
                # before the shutdown callback gets to send/save the transcript.
                exit_local_console()

    ctx.add_shutdown_callback(email_call)
    tasks: set[asyncio.Task] = set()

    async def hang_up() -> None:
        try:
            await ctx.delete_room()  # also ends the phone call if it is still open
        except Exception:  # the room may already be gone
            logger.warning("could not delete room")
        finally:
            ctx.shutdown(reason="call ended")  # runs the shutdown callbacks (email)

    def on_close(_event) -> None:  # caller hung up, or the session failed
        task = asyncio.create_task(hang_up())
        tasks.add(task)

    session.on("close", on_close)
    await session.start(room=ctx.room, agent=build_receptionist(caller))

    async def limit_call() -> None:
        await asyncio.sleep(MAX_CALL_SECONDS)
        await session.say(CONFIG["time_limit"], allow_interruptions=False).wait_for_playout()
        await session.say(CONFIG["goodbye"], allow_interruptions=False).wait_for_playout()
        await hang_up()

    limit_task = asyncio.create_task(limit_call())

    async def stop_timer() -> None:
        limit_task.cancel()

    ctx.add_shutdown_callback(stop_timer)
    if tts is not None:
        try:
            audio_path = await asyncio.to_thread(ensure_greeting_audio, CONFIG)
        except Exception:
            logger.exception("greeting recording failed; speaking it live")
            audio_path = None
        if audio_path is not None:
            # Not interruptible, so every caller hears that the conversation is sent to the team.
            await session.say(
                CONFIG["greeting"],
                audio=with_trailing_pause(
                    utils.audio.audio_frames_from_file(str(audio_path))
                ),
                allow_interruptions=False,
            )
        else:
            await session.say(spoken_text(CONFIG["greeting"]), allow_interruptions=False)
    else:
        logger.info("greeting ready for text mode: %s", CONFIG["greeting"])


if __name__ == "__main__":
    # Like demo/agent.py: running the file without a subcommand starts local console voice.
    if len(sys.argv) == 1:
        sys.argv.append("console")
    agents.cli.run_app(server)
