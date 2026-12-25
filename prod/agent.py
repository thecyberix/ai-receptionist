"""PRODUCTION entrypoint: real businesses, reached by phone through the SIP dispatch rule.

Own LiveKit project, own ElevenLabs key, own env file (prod/.env.local).
Run:  uv run prod/agent.py console   |   uv run prod/agent.py dev
Text chat:  uv run prod/chat.py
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

from dotenv import load_dotenv  # noqa: E402

load_dotenv(HERE / ".env.local")
load_dotenv(HERE / ".env")

from livekit import agents  # noqa: E402
from livekit.agents import AgentServer, RunContext, function_tool, tokenize, utils  # noqa: E402
from livekit.agents.beta import EndCallTool  # noqa: E402

from core.receptionist import (  # noqa: E402
    VOICE_PLACEHOLDER,
    Receptionist,
    build_instructions as shared_build_instructions,
    build_llm as shared_build_llm,
    build_speech,
    elevenlabs_api_key,
    exit_local_console,
    make_session,
    with_trailing_pause,
)
from core.recording import (  # noqa: E402
    attach_recording_copy,
    disable_cloud_upload,
    recording_start_options,
)
from prod.config import (  # noqa: E402
    CLINICS,
    RECORD_CONVERSATIONS,
    RECORDINGS_DIR,
    REQUESTS_FILE,
)
from prod.dentist_email import CALLBACKS_FILE, send_callback_email  # noqa: E402
from prod.google_calendar import (  # noqa: E402
    available_slots as list_available_slots,
    book_appointment as create_booking,
    calendar_configured,
    cancel_appointment as remove_booking,
)
from prod.greeting_cache import ensure_greeting_audio  # noqa: E402
from prod.pronunciation import pronunciation_locator, spoken_text  # noqa: E402
from prod.standard_messages import StandardMessageCache  # noqa: E402
from prod.storage import save_appointment_request  # noqa: E402

logger = logging.getLogger("receptionist.prod")
AGENT_NAME = os.getenv("AGENT_NAME", "dentist-receptionist")  # must match the dispatch rule


def build_instructions(clinic: dict, *, can_end_call: bool = False) -> str:
    return shared_build_instructions(
        clinic,
        can_save=True,
        calendar_connected=calendar_configured(),
        can_end_call=can_end_call,
    )


def make_tools(
    clinic_id: str,
    clinic: dict,
    requests_file: Path,
    *,
    can_end_call: bool = True,
):
    tools = []
    if can_end_call:
        tools.append(
            EndCallTool(
                extra_description=(
                    "Call as soon as the caller's request is finished and the caller "
                    "confirms they need nothing else or says goodbye. Do not say goodbye "
                    "before calling this tool and call it without accompanying text. "
                    "Never call it while a request is still in progress."
                ),
                end_instructions=(
                    "Say one short polite goodbye in Bulgarian, exactly once. "
                    "The call will end after you finish speaking."
                ),
                delete_room=True,
                ignore_on_enter=True,
            )
        )

    @function_tool
    async def available_slots(context: RunContext, date: str, service: str) -> str:
        """List live free appointment start times from Google Calendar.
        Checks opening hours and all existing calendar events, not only bookings
        made by this assistant. date must be YYYY-MM-DD. service must be one of
        the clinic services. If the caller is in pain, use service "преглед" and
        check dates from today forward. Start times follow the clinic's fixed slot
        grid; explain times between them as off-grid, not busy."""
        return await asyncio.to_thread(list_available_slots, clinic, date, service)

    @function_tool
    async def book_appointment(
        context: RunContext,
        patient_name: str,
        phone: str,
        reason: str,
        service: str,
        date: str,
        time: str,
    ) -> str:
        """Book a confirmed appointment on the clinic calendar.
        Call this only after the caller confirmed the details you read back.
        date must be YYYY-MM-DD and time must be HH:MM.
        reason is the chosen service."""
        return await asyncio.to_thread(
            create_booking,
            clinic_id,
            clinic,
            requests_file,
            patient_name,
            phone,
            reason or service,
            service,
            date,
            time,
        )

    @function_tool
    async def cancel_appointment(
        context: RunContext,
        patient_name: str,
        phone: str = "",
        date: str = "",
        time: str = "",
    ) -> str:
        """Remove an appointment from the clinic calendar when the caller asks to cancel it.
        Call this once the caller confirmed the name and day you read back.
        date must be YYYY-MM-DD. time is optional: pass it only when the caller
        already said it or this tool asked which of several appointments to cancel."""
        return await asyncio.to_thread(
            remove_booking,
            clinic_id,
            clinic,
            requests_file,
            patient_name,
            phone,
            date,
            time,
        )

    @function_tool
    async def save_request(
        context: RunContext,
        patient_name: str,
        phone: str,
        reason: str,
        preferred_time: str,
    ) -> str:
        """Save an appointment request or message for the clinic staff.
        Call this only after the caller confirmed the details you read back.
        Do not use this alone for a cancellation the clinic still needs to act on;
        use notify_dentist so the dentist gets an email."""
        return save_appointment_request(
            clinic_id,
            requests_file,
            patient_name,
            phone,
            reason,
            preferred_time,
        )

    @function_tool
    async def notify_dentist(
        context: RunContext,
        caller_name: str,
        phone: str,
        details: str,
        preferred_time: str = "",
    ) -> str:
        """Email the dentist with caller details for a callback.
        Use when the caller does not accept the available options, the request
        cannot be handled in a way the caller accepts, or a cancellation could
        not be completed (including when Google Calendar is not connected).
        Collect their name, callback phone number and a short description first."""
        return await asyncio.to_thread(
            send_callback_email,
            clinic_id,
            clinic,
            CALLBACKS_FILE,
            caller_name,
            phone,
            details,
            preferred_time,
        )

    tools.extend(
        [
            available_slots,
            book_appointment,
            cancel_appointment,
            save_request,
            notify_dentist,
        ]
    )
    return tools


def production_cursor_tools(
    clinic_id: str,
    clinic: dict,
    requests_file: Path,
) -> dict[str, dict]:
    """Tool definitions handed to the Cursor agent runtime in production."""

    def slots(args, context) -> str:
        return list_available_slots(
            clinic,
            str(args.get("date", "")),
            str(args.get("service", "")),
        )

    def book(args, context) -> str:
        return create_booking(
            clinic_id,
            clinic,
            requests_file,
            str(args.get("patient_name", "")),
            str(args.get("phone", "")),
            str(args.get("reason", "")),
            str(args.get("service", "")),
            str(args.get("date", "")),
            str(args.get("time", "")),
        )

    def cancel(args, context) -> str:
        return remove_booking(
            clinic_id,
            clinic,
            requests_file,
            str(args.get("patient_name", "")),
            str(args.get("phone", "")),
            str(args.get("date", "")),
            str(args.get("time", "")),
        )

    def save(args, context) -> str:
        return save_appointment_request(
            clinic_id,
            requests_file,
            str(args.get("patient_name", "")),
            str(args.get("phone", "")),
            str(args.get("reason", "")),
            str(args.get("preferred_time", "")),
        )

    def notify(args, context) -> str:
        return send_callback_email(
            clinic_id,
            clinic,
            CALLBACKS_FILE,
            str(args.get("caller_name", "")),
            str(args.get("phone", "")),
            str(args.get("details", "")),
            str(args.get("preferred_time", "")),
        )

    return {
        "available_slots": {
            "description": (
                "List live free appointment start times from Google Calendar. "
                "Checks opening hours and all existing calendar events, not only "
                "bookings made by this assistant. "
                "date must be YYYY-MM-DD. service must be a clinic service. "
                'If the caller is in pain, use service "преглед" and check dates '
                "from today forward. Start times follow the clinic's fixed slot "
                "grid; explain times between them as off-grid, not busy."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "date": {"type": "string"},
                    "service": {"type": "string"},
                },
                "required": ["date", "service"],
            },
            "execute": slots,
        },
        "book_appointment": {
            "description": (
                "Book a confirmed appointment on the clinic calendar. "
                "Call this only after the caller confirmed the details. "
                "date must be YYYY-MM-DD and time must be HH:MM."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "patient_name": {"type": "string"},
                    "phone": {"type": "string"},
                    "reason": {"type": "string"},
                    "service": {"type": "string"},
                    "date": {"type": "string"},
                    "time": {"type": "string"},
                },
                "required": [
                    "patient_name",
                    "phone",
                    "reason",
                    "service",
                    "date",
                    "time",
                ],
            },
            "execute": book,
        },
        "cancel_appointment": {
            "description": (
                "Remove an appointment from the clinic calendar when the caller "
                "asks to cancel it. Call this once the caller confirmed the "
                "name and day read back to them. date must be YYYY-MM-DD. "
                "time is optional: pass it only when the caller already said "
                "it or this tool asked which of several appointments to cancel."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "patient_name": {"type": "string"},
                    "phone": {"type": "string"},
                    "date": {"type": "string"},
                    "time": {"type": "string"},
                },
                "required": ["patient_name"],
            },
            "execute": cancel,
        },
        "save_request": {
            "description": (
                "Save an appointment request or message for the clinic staff. "
                "Call this only after the caller confirmed the details. "
                "Do not use this alone for a cancellation the clinic still "
                "needs to act on; use notify_dentist so the dentist gets an email."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "patient_name": {"type": "string"},
                    "phone": {"type": "string"},
                    "reason": {"type": "string"},
                    "preferred_time": {"type": "string"},
                },
                "required": [
                    "patient_name",
                    "phone",
                    "reason",
                    "preferred_time",
                ],
            },
            "execute": save,
        },
        "notify_dentist": {
            "description": (
                "Email the dentist with caller details for a callback. "
                "Use when the caller rejects the available options, the "
                "request cannot be handled in a way the caller accepts, or "
                "a cancellation could not be completed (including when "
                "Google Calendar is not connected). Collect name, callback "
                "phone and a short description first."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "caller_name": {"type": "string"},
                    "phone": {"type": "string"},
                    "details": {"type": "string"},
                    "preferred_time": {"type": "string"},
                },
                "required": ["caller_name", "phone", "details"],
            },
            "execute": notify,
        },
    }


def build_llm(clinic_id: str, clinic: dict):
    return shared_build_llm(
        clinic_id,
        clinic,
        instructions=build_instructions(clinic),
        custom_tools=production_cursor_tools(clinic_id, clinic, REQUESTS_FILE),
        workspace=HERE,
    )


def production_tts_kwargs() -> dict:
    return {
        # A short sentence such as "Благодаря, господин Узунов." can be read as
        # Russian when it is synthesized alone. Keep it with the next sentence.
        "word_tokenizer": tokenize.blingfire.SentenceTokenizer(min_token_len=180),
        "pronunciation_dictionary_locators": [pronunciation_locator()],
    }


def build_production_speech(clinic: dict):
    tts_kwargs = None
    voice_id = clinic.get("voice_id", "")
    if elevenlabs_api_key() and voice_id and voice_id != VOICE_PLACEHOLDER:
        tts_kwargs = production_tts_kwargs()
    return build_speech(clinic, tts_kwargs=tts_kwargs)


def build_receptionist(
    clinic_id: str,
    clinic: dict,
    *,
    can_end_call: bool = True,
) -> Receptionist:
    return Receptionist(
        clinic_id,
        clinic,
        instructions=build_instructions(clinic, can_end_call=can_end_call),
        tools=make_tools(
            clinic_id,
            clinic,
            REQUESTS_FILE,
            can_end_call=can_end_call,
        ),
        message_cache=StandardMessageCache(clinic_id, clinic),
        text_transform=spoken_text,
    )


server = AgentServer()


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: agents.JobContext) -> None:
    # The dispatch rule passes {"clinic_id": "..."} as job metadata.
    meta = json.loads(ctx.job.metadata or "{}")
    clinic_id = meta.get("clinic_id", "dentist-1")
    clinic = CLINICS[clinic_id]
    if calendar_configured():
        logger.info("Google Calendar bookings enabled", extra={"clinic_id": clinic_id})
    else:
        logger.info(
            "Google Calendar is not connected; saving appointment requests only",
            extra={"clinic_id": clinic_id},
        )
    logger.info("call started", extra={"clinic_id": clinic_id})

    stt, tts = build_production_speech(clinic)
    session = make_session(
        clinic,
        llm=build_llm(clinic_id, clinic),
        stt=stt,
        tts=tts,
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
            label=clinic_id,
        )
    if record is None:
        await session.start(
            room=ctx.room,
            agent=build_receptionist(clinic_id, clinic, can_end_call=True),
        )
    else:
        await session.start(
            room=ctx.room,
            agent=build_receptionist(clinic_id, clinic, can_end_call=True),
            record=record,
        )
        disable_cloud_upload(session)
    if tts is not None:
        try:
            audio_path = await asyncio.to_thread(ensure_greeting_audio, clinic_id, clinic)
        except Exception:
            logger.exception("greeting recording failed; speaking it live")
            audio_path = None
        if audio_path is not None:
            await session.say(
                clinic["greeting"],
                audio=with_trailing_pause(
                    utils.audio.audio_frames_from_file(str(audio_path))
                ),
                allow_interruptions=False,
            )
        else:
            await session.say(spoken_text(clinic["greeting"]), allow_interruptions=False)
    else:
        logger.info("greeting ready for text mode: %s", clinic["greeting"])


if __name__ == "__main__":
    agents.cli.run_app(server)
