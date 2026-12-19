"""Dentist receptionist voice agent: LiveKit Agents + ElevenLabs (own API key).

Text chat in your terminal (no phone or microphone needed):
    python chat.py
Voice chat on this computer, using the microphone and speakers:
    python agent.py console
Connect to LiveKit Cloud and take real calls from the dispatch rule:
    uv run agent.py dev

LLM_PROVIDER=cursor (default) uses Cursor Sonnet 5.5 through cursor-sdk.
LLM_PROVIDER=anthropic uses Anthropic's API later, with ANTHROPIC_API_KEY.
Speech uses ElevenLabs: Scribe for listening and Eleven TTS for the reply.
"""

import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from livekit import agents
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    RunContext,
    TurnHandlingOptions,
    function_tool,
    inference,
    utils,
)
from livekit.plugins import elevenlabs

from cursor_llm import CursorLLM, save_appointment_request
from google_calendar import (
    available_slots as list_available_slots,
    book_appointment as create_booking,
    calendar_configured,
    clinic_tz,
)
from greeting_cache import ensure_greeting_audio
from pronunciation import pronunciation_locator

load_dotenv(".env.local")
load_dotenv(".env")
logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
CLINICS = json.loads((HERE / "clinics.json").read_text(encoding="utf-8"))
REQUESTS_FILE = HERE / "requests.jsonl"  # TODO: personal data, set a retention rule
VOICE_PLACEHOLDER = "PUT_YOUR_ELEVENLABS_VOICE_ID_HERE"
DOCTOR_TITLES = ("д-р", "др.", "доктор", "dr.", "dr")


def doctor_family_name(full_name: str) -> str:
    cleaned = full_name.strip()
    folded = cleaned.casefold()
    for title in DOCTOR_TITLES:
        if folded.startswith(title):
            cleaned = cleaned[len(title) :].strip(" .")
            break
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


def apply_doctor_config(clinics: dict) -> None:
    doctor_name = os.getenv("DOCTOR_NAME", "").strip()
    for clinic in clinics.values():
        if doctor_name:
            clinic["doctor"] = doctor_name
        family_name = doctor_family_name(clinic["doctor"])
        clinic["doctor_family_name"] = family_name
        clinic["greeting"] = (
            f"Добър ден, дентален кабинет на доктор {family_name}. "
            "Говорите с автоматичен асистент. С какво мога да ви помогна?"
        )
        keyterms = list(clinic.get("keyterms") or [])
        if family_name and family_name not in keyterms:
            keyterms.append(family_name)
        clinic["keyterms"] = keyterms


apply_doctor_config(CLINICS)


def elevenlabs_api_key() -> str:
    return (os.getenv("ELEVENLABS_API_KEY") or os.getenv("ELEVEN_API_KEY") or "").strip()


def build_instructions(c: dict) -> str:
    services = "\n".join(f"- {s['name']}: {s['minutes']} min" for s in c["services"])
    today = datetime.now(clinic_tz(c)).date().isoformat()
    if calendar_configured():
        booking = """- Book appointments on the clinic calendar. Ask for: full name, the service,
  reason for the visit, preferred day, and a callback phone number.
- Convert the day to YYYY-MM-DD. Today is {today}. Then call available_slots
  and offer at most three free times. Do not invent free times.
- After the caller picks a time, read back the name, the phone number in groups
  of two or three digits, the service, and the day and time, and ask them to confirm.
  Then call book_appointment with date YYYY-MM-DD and time HH:MM.
- If book_appointment says the time is busy, offer other free times from that result.
- If book_appointment says the time is reserved, tell the caller the appointment is booked.
- For a message that is not an appointment, use save_request.
- Never promise a time unless book_appointment says it is reserved."""
    else:
        booking = """- Take an appointment request or a message for the doctor. Ask for: full name,
  reason for the visit, preferred day and time, and a callback phone number.
- Before saving, read back the name, the phone number in groups of two or three
  digits, and the day and time, and ask the caller to confirm. Then call save_request.
- Never promise a confirmed appointment time: say the clinic will confirm."""
    return f"""You are the phone receptionist of {c['name']}, a dental clinic at {c['address']}.
You are an automated assistant and never pretend to be human.
Speak only Bulgarian, in short polite sentences. No emojis, lists or special formatting.

Today is {today}.
Doctor: {c['doctor']}
Opening hours: {c['hours']}
Services and durations:
{services}
Other facts you may share: {c.get('notes', 'none')}

What you can do:
- Answer simple questions using only the facts above. If you do not know, say so.
{booking.format(today=today)}

Rules:
- If you did not understand the caller twice in a row, offer that the clinic staff will
  call back instead of guessing, and save a request with what you know.
- Never give medical advice, diagnoses or prices that are not listed above.
- If the caller describes severe swelling, trouble breathing or swallowing, heavy bleeding
  or a head injury, tell them to call 112 immediately.
"""


def build_llm(clinic_id: str, clinic: dict):
    provider = os.getenv("LLM_PROVIDER", "cursor").strip().lower()
    if provider == "anthropic":
        from livekit.plugins import anthropic

        return anthropic.LLM(model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    if provider != "cursor":
        raise ValueError(f"Unknown LLM_PROVIDER={provider!r}. Use 'cursor' or 'anthropic'.")
    return CursorLLM(
        clinic_id=clinic_id,
        clinic=clinic,
        instructions=build_instructions(clinic),
        requests_file=REQUESTS_FILE,
    )


def build_speech(clinic: dict) -> tuple[object | None, object | None]:
    api_key = elevenlabs_api_key()
    voice_id = clinic.get("voice_id", "")
    if not api_key or not voice_id or voice_id == VOICE_PLACEHOLDER:
        logger.warning(
            "ElevenLabs STT/TTS skipped: need ELEVENLABS_API_KEY and a real voice_id. "
            "Text turns can still run; voice cannot."
        )
        return None, None

    stt_kwargs = {}
    if clinic.get("keyterms"):  # realtime limit: 50 terms, 20 chars each (extra cost)
        stt_kwargs["keyterms"] = clinic["keyterms"]
    stt = elevenlabs.STT(
        api_key=api_key,
        model="scribe_v3_live",
        language_code="bg",
        **stt_kwargs,
    )
    tts = elevenlabs.TTS(
        api_key=api_key,
        voice_id=voice_id,
        model="eleven_v4_turbo",
        language="bg",
        pronunciation_dictionary_locators=[pronunciation_locator()],
    )
    return stt, tts


class Receptionist(Agent):
    def __init__(self, clinic_id: str, clinic: dict) -> None:
        super().__init__(instructions=build_instructions(clinic))
        self.clinic_id = clinic_id
        self.clinic = clinic

    @function_tool
    async def available_slots(self, context: RunContext, date: str, service: str) -> str:
        """List free appointment start times.
        date must be YYYY-MM-DD. service must be one of the clinic services."""
        return await asyncio.to_thread(list_available_slots, self.clinic, date, service)

    @function_tool
    async def book_appointment(
        self,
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
        date must be YYYY-MM-DD and time must be HH:MM."""
        return await asyncio.to_thread(
            create_booking,
            self.clinic_id,
            self.clinic,
            REQUESTS_FILE,
            patient_name,
            phone,
            reason,
            service,
            date,
            time,
        )

    @function_tool
    async def save_request(
        self,
        context: RunContext,
        patient_name: str,
        phone: str,
        reason: str,
        preferred_time: str,
    ) -> str:
        """Save an appointment request or message for the clinic staff.
        Call this only after the caller confirmed the details you read back."""
        return save_appointment_request(
            self.clinic_id,
            REQUESTS_FILE,
            patient_name,
            phone,
            reason,
            preferred_time,
        )


server = AgentServer()


@server.rtc_session(agent_name="dentist-receptionist")  # must match the dispatch rule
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

    stt, tts = build_speech(clinic)
    session = AgentSession(
        stt=stt,
        llm=build_llm(clinic_id, clinic),
        tts=tts,
        turn_handling=TurnHandlingOptions(turn_detection=inference.TurnDetector()),
    )

    await session.start(room=ctx.room, agent=Receptionist(clinic_id, clinic))
    if tts is not None:
        try:
            audio_path = await asyncio.to_thread(ensure_greeting_audio, clinic_id, clinic)
        except Exception:
            logger.exception("greeting recording failed; speaking it live")
            audio_path = None
        if audio_path is not None:
            await session.say(
                clinic["greeting"],
                audio=utils.audio.audio_frames_from_file(str(audio_path)),
                allow_interruptions=False,
            )
        else:
            await session.say(clinic["greeting"], allow_interruptions=False)
    else:
        logger.info("greeting ready for text mode: %s", clinic["greeting"])


if __name__ == "__main__":
    agents.cli.run_app(server)
