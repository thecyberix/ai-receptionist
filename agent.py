"""Dentist receptionist voice agent: LiveKit Agents + ElevenLabs (own API key).

Text chat in your terminal (no phone or microphone needed):
    python chat.py
Voice chat on this computer, using the microphone and speakers:
    python agent.py console
Connect to LiveKit Cloud and take real calls from the dispatch rule:
    uv run agent.py dev

LLM_PROVIDER=openai (default) uses GPT-5.4 mini through the OpenAI API, with OPENAI_API_KEY.
LLM_PROVIDER=cursor uses Cursor Sonnet 5.5 through cursor-sdk.
LLM_PROVIDER=anthropic uses Anthropic's API, with ANTHROPIC_API_KEY.
Speech uses ElevenLabs: Scribe for listening and Eleven TTS for the reply.
ELEVENLABS_TTS_MODEL selects the speech model. The default is eleven_v4_turbo.
"""

import asyncio
import json
import logging
import os
import re
import signal
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx  # noqa: F401  # finish loading before a background ElevenLabs import
from dotenv import load_dotenv
from livekit import agents
from livekit.agents import (
    APIConnectOptions,
    Agent,
    AgentServer,
    AgentSession,
    RunContext,
    SessionConnectOptions,
    TurnHandlingOptions,
    function_tool,
    inference,
    llm,
    tokenize,
    utils,
)
from livekit.plugins import anthropic, elevenlabs, openai
from livekit.agents.beta import EndCallTool

from bulgarian import LANGUAGE_CODE, strip_foreign_letters
from cursor_llm import CursorLLM, save_appointment_request
from dentist_email import CALLBACKS_FILE, send_callback_email
from google_calendar import (
    available_slots as list_available_slots,
    book_appointment as create_booking,
    calendar_configured,
    cancel_appointment as remove_booking,
    clinic_tz,
)
from greeting_cache import ensure_greeting_audio, tts_model
from pronunciation import pronunciation_locator, spoken_text
from standard_messages import (
    MAX_STANDARD_MESSAGE_CHARS,
    StandardMessageCache,
    normalize_message,
)

load_dotenv(".env.local")
load_dotenv(".env")
logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
CLINICS = json.loads((HERE / "clinics.json").read_text(encoding="utf-8"))
REQUESTS_FILE = HERE / "requests.jsonl"  # TODO: personal data, set a retention rule
VOICE_PLACEHOLDER = "PUT_YOUR_ELEVENLABS_VOICE_ID_HERE"
DOCTOR_TITLES = ("д-р", "др.", "доктор", "dr.", "dr")
SPEECH_PAUSE_SECONDS = 0.5


def llm_connect_options() -> APIConnectOptions:
    timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
    return APIConnectOptions(timeout=timeout)


def stop_console_audio() -> bool:
    """Close local console streams before the event loop stops.

    Returns True when the legacy local console is active.
    """
    try:
        from livekit.agents.cli import AgentsConsole

        console = AgentsConsole.get_instance()
    except Exception:
        return False
    if not getattr(console, "enabled", False):
        return False
    methods = ("set_microphone_enabled", "set_speaker_enabled")
    if not any(hasattr(console, name) for name in methods):
        return False
    for method_name in methods:
        method = getattr(console, method_name, None)
        if method is None:
            continue
        try:
            method(False)
        except Exception:
            logger.exception("failed to close console audio stream")
    return True


def exit_local_console() -> None:
    if stop_console_audio():
        # The legacy console runs its worker on a background thread; SIGINT is
        # how LiveKit tells its main thread to stop and close the worker cleanly.
        try:
            signal.raise_signal(signal.SIGINT)
        except Exception:
            logger.exception("failed to stop local console")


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


WEEKDAY_NAMES_BG = {
    1: "понеделник",
    2: "вторник",
    3: "сряда",
    4: "четвъртък",
    5: "петък",
    6: "събота",
    7: "неделя",
}
WEEKDAY_ALIASES = {
    "mon": 1,
    "monday": 1,
    "пн": 1,
    "понеделник": 1,
    "tue": 2,
    "tues": 2,
    "tuesday": 2,
    "вт": 2,
    "вторник": 2,
    "wed": 3,
    "wednesday": 3,
    "ср": 3,
    "сряда": 3,
    "thu": 4,
    "thur": 4,
    "thurs": 4,
    "thursday": 4,
    "чт": 4,
    "четвъртък": 4,
    "fri": 5,
    "friday": 5,
    "пт": 5,
    "петък": 5,
    "sat": 6,
    "saturday": 6,
    "сб": 6,
    "събота": 6,
    "sun": 7,
    "sunday": 7,
    "нд": 7,
    "неделя": 7,
}


def _weekday_number(token: str) -> int:
    cleaned = token.strip().casefold().rstrip(".")
    if cleaned.isdigit():
        number = int(cleaned)
        if 1 <= number <= 7:
            return number
    else:
        number = WEEKDAY_ALIASES.get(cleaned)
        if number is not None:
            return number
    raise ValueError(
        f"Invalid weekday {token!r} in WORKING_DAYS; "
        "use ISO numbers 1-7 (1=Monday) or names like mon-fri."
    )


def parse_working_days(value: str) -> list[int]:
    days: set[int] = set()
    for token in re.split(r"[,;]", value):
        token = token.strip()
        if not token:
            continue
        bounds = re.split(r"\s*[-–—]\s*", token)
        if len(bounds) > 2:
            raise ValueError(f"Invalid weekday range {token!r} in WORKING_DAYS.")
        start = _weekday_number(bounds[0])
        end = _weekday_number(bounds[-1])
        if start > end:
            raise ValueError(
                f"Invalid weekday range {token!r} in WORKING_DAYS; "
                "list the earlier weekday first."
            )
        days.update(range(start, end + 1))
    if not days:
        raise ValueError("WORKING_DAYS must contain at least one weekday.")
    return sorted(days)


def _clock_minutes(hour: int, minute: int) -> int:
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("WORKING_HOURS contains an invalid time.")
    return hour * 60 + minute


def parse_working_hours(value: str) -> tuple[str, str]:
    match = re.fullmatch(
        r"\s*(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})\s*",
        value,
    )
    if match is None:
        raise ValueError("WORKING_HOURS must look like 09:00-18:00.")
    start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
    start = _clock_minutes(start_hour, start_minute)
    end = _clock_minutes(end_hour, end_minute)
    if start >= end:
        raise ValueError("WORKING_HOURS start time must be earlier than the end time.")
    return f"{start_hour:02d}:{start_minute:02d}", f"{end_hour:02d}:{end_minute:02d}"


def _display_time(value: str) -> str:
    hour, minute = value.strip().split(":")
    return f"{int(hour)}:{minute}"


def format_working_hours(weekdays: list[int], start: str, end: str) -> str:
    days = sorted({int(day) for day in weekdays})
    if not days or any(day not in WEEKDAY_NAMES_BG for day in days):
        raise ValueError("Clinic schedule weekdays must be ISO numbers 1-7.")
    ranges: list[tuple[int, int]] = []
    run_start = run_end = days[0]
    for day in days[1:]:
        if day == run_end + 1:
            run_end = day
            continue
        ranges.append((run_start, run_end))
        run_start = run_end = day
    ranges.append((run_start, run_end))
    labels = [
        WEEKDAY_NAMES_BG[first]
        if first == last
        else f"{WEEKDAY_NAMES_BG[first]} до {WEEKDAY_NAMES_BG[last]}"
        for first, last in ranges
    ]
    day_text = (
        labels[0]
        if len(labels) == 1
        else ", ".join(labels[:-1]) + " и " + labels[-1]
    )
    return f"{day_text}, {_display_time(start)} до {_display_time(end)}"


def apply_schedule_config(clinics: dict) -> None:
    days_raw = os.getenv("WORKING_DAYS", "").strip()
    hours_raw = os.getenv("WORKING_HOURS", "").strip()
    slot_raw = os.getenv("SLOT_MINUTES", "").strip()
    timezone_name = os.getenv("CLINIC_TIMEZONE", "").strip()

    days = parse_working_days(days_raw) if days_raw else None
    hours = parse_working_hours(hours_raw) if hours_raw else None
    slot_minutes = None
    if slot_raw:
        try:
            slot_minutes = int(slot_raw)
        except ValueError as exc:
            raise ValueError("SLOT_MINUTES must be a positive whole number.") from exc
        if not 1 <= slot_minutes <= 24 * 60:
            raise ValueError("SLOT_MINUTES must be between 1 and 1440.")
    if timezone_name:
        try:
            ZoneInfo(timezone_name)
        except Exception as exc:
            raise ValueError(
                f"CLINIC_TIMEZONE is not a valid timezone: {timezone_name!r}."
            ) from exc

    if days is None and hours is None and slot_minutes is None and not timezone_name:
        return

    for clinic in clinics.values():
        schedule = dict(clinic.get("schedule") or {})
        if days is not None:
            schedule["weekdays"] = list(days)
        if hours is not None:
            schedule["start"], schedule["end"] = hours
        if slot_minutes is not None:
            schedule["slot_minutes"] = slot_minutes
        if timezone_name:
            clinic["timezone"] = timezone_name
        if days is not None or hours is not None:
            schedule["weekdays"] = sorted(
                {int(day) for day in schedule.get("weekdays", [])}
            )
            clinic["hours"] = format_working_hours(
                schedule["weekdays"], schedule["start"], schedule["end"]
            )
        clinic["schedule"] = schedule


async def with_trailing_pause(frames):
    last_frame = None
    async for frame in frames:
        last_frame = frame
        yield frame
    if last_frame is not None:
        yield utils.audio.silence_frame(
            SPEECH_PAUSE_SECONDS,
            last_frame.sample_rate,
            last_frame.num_channels,
        )


apply_doctor_config(CLINICS)
apply_schedule_config(CLINICS)


def elevenlabs_api_key() -> str:
    return (os.getenv("ELEVENLABS_API_KEY") or os.getenv("ELEVEN_API_KEY") or "").strip()


def build_instructions(c: dict, *, can_end_call: bool = False) -> str:
    services = "\n".join(f"- {s['name']}: {s['minutes']} min" for s in c["services"])
    today = datetime.now(clinic_tz(c)).date().isoformat()
    if calendar_configured():
        booking = """- Book appointments on the clinic calendar. Collect the details one at a time,
  in this order, and ask only for the next missing item:
  the caller's name (ask for one name only, not separate first, middle and
  family names), the service, the preferred day, then a callback phone number.
- Calendar availability comes from the live Google Calendar, including every
  existing event on the clinic calendar, not only appointments you booked.
  Always call available_slots before saying whether a date or time is free or
  offering times. Never answer availability from opening hours alone.
- If the caller says they are in pain (for example "боли", "болка" or "зъбобол"),
  assume the service is "преглед" and that they want the earliest available
  appointment. Do not ask which service or for a preferred day. Ask for their
  name and callback phone number, one at a time, then find the earliest opening:
  call available_slots for today first. If today has no free times or the clinic
  is closed, check each following opening day until you find the first day with
  free times. Offer at most three earliest free times from that day.
  If the caller explicitly asks for another service or a specific day or time,
  honor that request instead.
- The chosen service is the reason for the visit. After the service is known, continue to the preferred day.
- If the caller already gave a detail, keep it and ask for the next missing one.
- After you have the preferred day, convert it to YYYY-MM-DD. Today is {today}.
  Then call available_slots to check the live Google Calendar and offer at most
  three free times. Do not invent free times.
- After the caller picks a time, read back the name the caller gave, the phone number in groups
  of two or three digits, the service, and the day and time, and ask them to confirm.
  Then call book_appointment with date YYYY-MM-DD and time HH:MM.
- If book_appointment says the time is busy, offer other free times from that result.
- If book_appointment says the time is reserved, tell the caller the appointment is booked.
- If the caller asks to cancel an appointment or sends a cancellation request,
  ask for the name used for the booking and the day, then read them back and ask
  for one confirmation. Do not ask for the exact time or for any other detail.
- When the caller confirms, call cancel_appointment once with the name and the
  day. Do not confirm a second time before calling it.
- Ask for the time only if cancel_appointment finds more than one appointment
  on that day.
- If cancel_appointment says it found no appointment, ask the caller to check
  the name and day and try once more. If it still cannot find the appointment,
  or cancel_appointment fails or says Google Calendar is not connected, ask for
  a callback phone number and the requested day and time if known, then call
  notify_dentist with the name, phone and a description of the cancellation
  request. Do not use save_request alone for a cancellation the clinic still
  needs to handle. Tell the caller the dentist or clinic staff will call back
  about the cancellation.
- Say the appointment is cancelled only when cancel_appointment says it was
  removed, and never claim a cancellation that did not happen.
- For a message that is not an appointment, collect the needed details one at a time,
  then use save_request.
- Never promise a time unless book_appointment says it is reserved."""
    else:
        booking = """- Take an appointment request or a message for the doctor. Collect the details
  one at a time, in this order, and ask only for the next missing item:
  the caller's name (ask for one name only, not separate first, middle and
  family names), the service, the preferred day, the preferred time, then a
  callback phone number.
- If the caller says they are in pain (for example "боли", "болка" or "зъбобол"),
  assume the service is "преглед" and that they want the earliest available
  appointment. Do not ask which service, preferred day or preferred time.
  Ask for their name and callback phone number, one at a time, then call
  save_request with reason "преглед" and preferred_time "възможно най-скоро".
  If the caller explicitly asks for another service or a specific day or time,
  honor that request instead.
- The chosen service is the reason for the visit. After the service is known, continue to the preferred day.
- If the caller already gave a detail, keep it and ask for the next missing one.
- Before saving, read back the name the caller gave, the phone number in groups of two or three
  digits, and the day and time, and ask the caller to confirm. Then call save_request.
- If the caller asks to cancel an appointment, take the name used for the booking,
  the day, the time and a callback phone number, then call notify_dentist with
  the details of the cancellation request and preferred_time. Tell the caller the
  dentist or clinic staff will call back about the cancellation. Google Calendar
  is not connected, so you cannot remove the appointment yourself.
- Never promise a confirmed appointment time: say the clinic will confirm."""
    end_call_rule = (
        "- When the caller's request is finished and the caller confirms they need nothing "
        "else or says goodbye, call end_call immediately without writing any text first. "
        "After the tool result, say one short goodbye in Bulgarian. "
        "Never say goodbye twice and never call end_call while a request is in progress.\n"
        if can_end_call
        else ""
    )
    return f"""You are the phone receptionist of {c['name']}, a dental clinic at {c['address']}.
You are an automated assistant and never pretend to be human.
Always speak Bulgarian. This is a hard rule: every reply is Bulgarian, even if the caller
uses another language. Use short polite sentences. No emojis, lists or special formatting.
Ask one question in each turn, then wait for the answer.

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
{end_call_rule}- A confirmation the caller already gave is final. Do not ask the caller to
  confirm the same thing twice, and do not ask for extra details after a yes.
- If you cannot handle the caller's request in a way they accept (for example they
  reject the offered times, need something outside what you can do, are
  dissatisfied, or a cancellation could not be completed with cancel_appointment),
  collect their name, callback phone number and a short description of the
  situation, then call notify_dentist. Tell the caller the dentist or clinic
  staff will call them back; do not promise an exact time. Never use save_request
  instead of notify_dentist when the dentist needs to act or call back.
- If the caller is in pain and no acceptable appointment time can be offered, call
  notify_dentist with their details so the dentist can call back.
- If you did not understand the caller twice in a row, offer that the clinic staff will
  call back instead of guessing, and save a request with what you know.
- Never give medical advice, diagnoses or prices that are not listed above.
- If the caller describes severe swelling, trouble breathing or swallowing, heavy bleeding
  or a head injury, tell them to call 112 immediately.
"""


def build_llm(clinic_id: str, clinic: dict):
    provider = os.getenv("LLM_PROVIDER", "openai").strip().lower()
    if provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for the OpenAI LLM")
        return openai.LLM(
            model=os.getenv("OPENAI_MODEL", "gpt-5.4-mini"),
            api_key=api_key,
        )
    if provider == "anthropic":
        api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for the Anthropic LLM")
        return anthropic.LLM(
            model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
            api_key=api_key,
        )
    if provider != "cursor":
        raise ValueError(
            f"Unknown LLM_PROVIDER={provider!r}. Use 'openai', 'cursor' or 'anthropic'."
        )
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
        language_code=LANGUAGE_CODE,
        **stt_kwargs,
    )
    tts = elevenlabs.TTS(
        api_key=api_key,
        voice_id=voice_id,
        model=tts_model(),
        language=LANGUAGE_CODE,
        # A short sentence such as "Благодаря, господин Узунов." can be read as
        # Russian when it is synthesized alone. Keep it with the next sentence.
        word_tokenizer=tokenize.blingfire.SentenceTokenizer(min_token_len=180),
        pronunciation_dictionary_locators=[pronunciation_locator()],
    )
    return stt, tts


class Receptionist(Agent):
    def __init__(self, clinic_id: str, clinic: dict, *, can_end_call: bool = False) -> None:
        tools = None
        if can_end_call:
            tools = [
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
            ]
        super().__init__(
            instructions=build_instructions(clinic, can_end_call=can_end_call),
            tools=tools,
        )
        self.clinic_id = clinic_id
        self.clinic = clinic
        self._message_cache = StandardMessageCache(clinic_id, clinic)

    async def llm_node(self, chat_ctx, tools, model_settings):
        async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
            if isinstance(chunk, str):
                cleaned = strip_foreign_letters(chunk)
                if cleaned:
                    yield cleaned
            elif isinstance(chunk, llm.ChatChunk):
                if chunk.delta is not None and chunk.delta.content:
                    chunk.delta.content = strip_foreign_letters(chunk.delta.content)
                yield chunk
            else:
                yield chunk

    async def tts_node(self, text, model_settings):
        async for frame in with_trailing_pause(
            self._synthesize_or_replay(text, model_settings)
        ):
            yield frame

    async def _synthesize_or_replay(self, text, model_settings):
        cache = self._message_cache
        keys = cache.keys()

        async def cleaned_chunks():
            async for chunk in text:
                cleaned = strip_foreign_letters(chunk)
                if cleaned:
                    yield cleaned

        iterator = cleaned_chunks().__aiter__()
        if keys:
            prefix: list[str] = []
            while True:
                try:
                    chunk = await iterator.__anext__()
                except StopAsyncIteration:
                    raw = "".join(prefix)
                    cached = cache.path_for(raw) if raw else None
                    if cached is not None:
                        async for frame in utils.audio.audio_frames_from_file(str(cached)):
                            yield frame
                    elif raw:
                        async def buffered():
                            yield raw

                        async for frame in self._stream_tts(buffered(), model_settings):
                            yield frame
                    return
                prefix.append(chunk)
                normalized = normalize_message("".join(prefix))
                if any(key.startswith(normalized) for key in keys):
                    continue

                async def buffered_then_rest():
                    for item in prefix:
                        yield item
                    async for item in iterator:
                        yield item

                async for frame in self._stream_tts(
                    buffered_then_rest(), model_settings
                ):
                    yield frame
                return
        else:
            async for frame in self._stream_tts(iterator, model_settings):
                yield frame

    async def _stream_tts(self, source, model_settings):
        raw_parts: list[str] = []
        pcm_parts: list[bytes] = []
        sample_rate: int | None = None
        num_channels: int | None = None
        capture = True

        async def stressed():
            nonlocal capture
            async for chunk in source:
                raw_parts.append(chunk)
                if capture and sum(len(part) for part in raw_parts) > MAX_STANDARD_MESSAGE_CHARS:
                    capture = False
                    pcm_parts.clear()
                yield spoken_text(chunk)

        async for frame in Agent.default.tts_node(self, stressed(), model_settings):
            if capture:
                if sample_rate is None:
                    sample_rate = frame.sample_rate
                    num_channels = frame.num_channels
                elif (
                    frame.sample_rate != sample_rate
                    or frame.num_channels != num_channels
                ):
                    capture = False
                    pcm_parts.clear()
                if capture:
                    pcm_parts.append(bytes(frame.data))
            yield frame

        if capture and pcm_parts and sample_rate is not None and num_channels is not None:
            await self._message_cache.store(
                "".join(raw_parts),
                sample_rate=sample_rate,
                num_channels=num_channels,
                pcm=b"".join(pcm_parts),
            )

    @function_tool
    async def available_slots(self, context: RunContext, date: str, service: str) -> str:
        """List live free appointment start times from Google Calendar.
        Checks opening hours and all existing calendar events, not only bookings
        made by this assistant. date must be YYYY-MM-DD. service must be one of
        the clinic services. If the caller is in pain, use service "преглед" and
        check dates from today forward."""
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
        date must be YYYY-MM-DD and time must be HH:MM.
        reason is the chosen service."""
        return await asyncio.to_thread(
            create_booking,
            self.clinic_id,
            self.clinic,
            REQUESTS_FILE,
            patient_name,
            phone,
            reason or service,
            service,
            date,
            time,
        )

    @function_tool
    async def cancel_appointment(
        self,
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
            self.clinic_id,
            self.clinic,
            REQUESTS_FILE,
            patient_name,
            phone,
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
        Call this only after the caller confirmed the details you read back.
        Do not use this alone for a cancellation the clinic still needs to act on;
        use notify_dentist so the dentist gets an email."""
        return save_appointment_request(
            self.clinic_id,
            REQUESTS_FILE,
            patient_name,
            phone,
            reason,
            preferred_time,
        )

    @function_tool
    async def notify_dentist(
        self,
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
            self.clinic_id,
            self.clinic,
            CALLBACKS_FILE,
            caller_name,
            phone,
            details,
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
        conn_options=SessionConnectOptions(llm_conn_options=llm_connect_options()),
        turn_handling=TurnHandlingOptions(turn_detection=inference.TurnDetector()),
    )

    @session.on("close")
    def _on_session_close(_event) -> None:
        exit_local_console()

    await session.start(
        room=ctx.room,
        agent=Receptionist(clinic_id, clinic, can_end_call=True),
    )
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
            await session.say(clinic["greeting"], allow_interruptions=False)
    else:
        logger.info("greeting ready for text mode: %s", clinic["greeting"])


if __name__ == "__main__":
    agents.cli.run_app(server)
