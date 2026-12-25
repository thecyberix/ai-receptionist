"""Shared receptionist logic. Production and the demo both use this, unchanged,
so the demo always shows what the real product does. Only config and tools differ.
"""

from __future__ import annotations

import json
import logging
import os
import signal
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx  # noqa: F401  # finish loading before a background ElevenLabs import
from livekit.agents import (
    APIConnectOptions,
    Agent,
    AgentSession,
    SessionConnectOptions,
    TurnHandlingOptions,
    inference,
    llm,
    utils,
)
from livekit.plugins import anthropic, elevenlabs, openai

from core.bulgarian import LANGUAGE_CODE, strip_foreign_letters, with_bulgarian_reminder
from core.cursor_llm import CursorLLM
from core.text import MAX_STANDARD_MESSAGE_CHARS, normalize_message

logger = logging.getLogger("receptionist")

VOICE_PLACEHOLDER = "PUT_YOUR_ELEVENLABS_VOICE_ID_HERE"
DEFAULT_TTS_MODEL = "eleven_v4_turbo"
SPEECH_PAUSE_SECONDS = 0.5
DEFAULT_TIMEZONE = "Europe/Sofia"


def load_config(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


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


def elevenlabs_api_key() -> str:
    return (os.getenv("ELEVENLABS_API_KEY") or os.getenv("ELEVEN_API_KEY") or "").strip()


def tts_model() -> str:
    return os.getenv("ELEVENLABS_TTS_MODEL", DEFAULT_TTS_MODEL).strip() or DEFAULT_TTS_MODEL


def _clinic_timezone(clinic: dict) -> ZoneInfo:
    try:
        return ZoneInfo(str(clinic.get("timezone") or DEFAULT_TIMEZONE))
    except Exception:
        return ZoneInfo(DEFAULT_TIMEZONE)


def _format_services(clinic: dict) -> str:
    services = clinic.get("services") or []
    if services and isinstance(services[0], dict):
        return "\n".join(f"- {item['name']}: {item['minutes']} min" for item in services)
    return "\n".join(f"- {item}" for item in services)


def _production_tool_instructions(
    clinic: dict, *, today: str, calendar_connected: bool
) -> str:
    slot_minutes = int((clinic.get("schedule") or {}).get("slot_minutes") or 30)
    if calendar_connected:
        return f"""- Book appointments on the clinic calendar. Collect the details one at a time,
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
- Appointment start times follow a {slot_minutes}-minute slot grid. If the caller
  asks for a time between those start times (for example 15:15), do not say it is
  busy or unavailable; explain that appointments can start only every
  {slot_minutes} minutes and offer the nearest free start times from available_slots.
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
    return """- Take an appointment request or a message for the doctor. Collect the details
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


def build_instructions(
    c: dict,
    *,
    can_save: bool = False,
    calendar_connected: bool | None = None,
    can_end_call: bool = False,
    tool_instructions: str = "",
    extra_rules: str = "",
) -> str:
    services = _format_services(c)
    today = datetime.now(_clinic_timezone(c)).date().isoformat()
    spelling_rule = (
        '- Use correct Bulgarian spelling: write "Съжалявам", never "Сожалявам".'
    )
    voice_gender = str(c.get("voice_gender") or c.get("gender") or "").strip().casefold()
    gender_rule = ""
    if voice_gender in {"female", "f", "woman", "жена"}:
        gender_rule = (
            "- The receptionist voice is female. When referring to yourself in Bulgarian, "
            'use feminine grammatical endings for adjectives and participles (for example '
            '"готова съм", "сигурна съм"). Keep fixed role wording such as '
            '"автоматичен асистент" unchanged.'
        )
    elif voice_gender in {"male", "m", "man", "мъж"}:
        gender_rule = (
            "- The receptionist voice is male. When referring to yourself in Bulgarian, "
            'use masculine grammatical endings for adjectives and participles (for example '
            '"готов съм", "сигурен съм"). Keep fixed role wording such as '
            '"автоматичен асистент" unchanged.'
        )
    slot_minutes = int((c.get("schedule") or {}).get("slot_minutes") or 30)
    slot_rule = ""
    if str(c.get("business_type") or "").strip().casefold() != "hotel":
        slot_rule = (
            f"- Appointment start times are fixed every {slot_minutes} minutes. "
            "If the caller asks for a time between them, do not say it is busy or "
            f"unavailable: explain briefly that appointments can start only every "
            f"{slot_minutes} minutes, then offer the nearest free times from the "
            "tool result.\n"
        )

    if calendar_connected is not None:
        tool_instructions = _production_tool_instructions(
            c, today=today, calendar_connected=calendar_connected
        )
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
{spelling_rule}
{gender_rule}

Today is {today}.
Doctor: {c['doctor']}
Opening hours: {c['hours']}
Services and durations:
{services}
Other facts you may share: {c.get('notes', 'none')}

What you can do:
- Answer simple questions using only the facts above. If you do not know, say so.
{tool_instructions}

Rules:
{end_call_rule}{slot_rule}- A confirmation the caller already gave is final. Do not ask the caller to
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
{extra_rules}"""

    end_call_rule = (
        "- When the caller says goodbye or clearly ends the conversation, call end_call "
        "immediately without writing any text first. After the tool result, say one short "
        "goodbye in Bulgarian. Never call end_call while a request is in progress.\n"
        if can_end_call
        else ""
    )
    if tool_instructions:
        what_you_can_do = (
            "- Answer simple questions using only the facts above. If you do not know, say so.\n"
            f"{tool_instructions}"
        )
        confirmation_rule = (
            "- Never promise a confirmed time or booking unless the booking tool confirms it."
        )
        misunderstanding_rule = (
            "- If you did not understand the caller twice in a row, apologize and ask them "
            "to repeat slowly."
        )
    else:
        if can_save:
            finish = (
                'Then call save_request, putting the specifics (dates, guests, service, reason) '
                'into "details".'
            )
        else:
            finish = "Then confirm the request with the caller."
        request_prompt = c.get("request_prompt") or "the caller name, phone number and details"
        what_you_can_do = f"""- Answer simple questions using only the facts above. If you do not know, say so.
- Take a request or a message for the staff. Ask for: {request_prompt}.
- Before finishing, read back the name, the phone number in groups of two or three
  digits, and the main details, and ask the caller to confirm. {finish}"""
        confirmation_rule = (
            "- Never promise a confirmed time or booking: say the staff will confirm."
        )
        misunderstanding_rule = (
            "- If you did not understand the caller twice in a row, offer that the staff will "
            "call back instead of guessing."
        )
    safety = c.get("safety_rule", "")
    staff = c.get("staff") or c.get("doctor") or ""
    return f"""You are the phone receptionist of {c['name']}, a {c.get('business_type', 'business')} at {c['address']}.
You are an automated assistant and never pretend to be human.
Speak only Bulgarian, in short polite sentences. No emojis, lists or special formatting.
{spelling_rule}
{gender_rule}

Today is {today}.
Staff: {staff}
Opening hours: {c['hours']}
Services and prices:
{services}
Other facts you may share: {c.get('notes', 'none')}

What you can do:
{what_you_can_do}

Rules:
{end_call_rule}{slot_rule}{misunderstanding_rule}
- Never give medical or legal advice, or prices that are not listed above.
{confirmation_rule}
{safety}{extra_rules}"""


def build_llm(
    clinic_id: str,
    clinic: dict,
    *,
    instructions: str = "",
    custom_tools: dict | None = None,
    workspace: Path | None = None,
):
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
        instructions=instructions,
        custom_tools=custom_tools,
        workspace=workspace,
    )


def build_speech(clinic: dict, *, tts_kwargs: dict | None = None) -> tuple[object | None, object | None]:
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
        **(tts_kwargs or {}),
    )
    return stt, tts


def make_session(
    clinic: dict,
    *,
    llm=None,
    stt=None,
    tts=None,
    instructions: str = "",
    custom_tools: dict | None = None,
    workspace: Path | None = None,
    tts_kwargs: dict | None = None,
) -> AgentSession:
    if stt is None and tts is None:
        stt, tts = build_speech(clinic, tts_kwargs=tts_kwargs)
    if llm is None:
        clinic_id = str(clinic.get("id") or clinic.get("name") or "receptionist")
        llm = build_llm(
            clinic_id,
            clinic,
            instructions=instructions,
            custom_tools=custom_tools,
            workspace=workspace,
        )
    return AgentSession(
        stt=stt,
        llm=llm,
        tts=tts,
        conn_options=SessionConnectOptions(llm_conn_options=llm_connect_options()),
        turn_handling=TurnHandlingOptions(turn_detection=inference.TurnDetector()),
    )


class Receptionist(Agent):
    """The same agent everywhere. Production passes persistent tools; the demo passes in-memory tools."""

    def __init__(
        self,
        clinic_id: str,
        clinic: dict,
        *,
        instructions: str,
        tools=None,
        message_cache=None,
        text_transform=None,
    ) -> None:
        super().__init__(instructions=instructions, tools=list(tools or []))
        self.clinic_id = clinic_id
        self.clinic = clinic
        self._message_cache = message_cache
        self._text_transform = text_transform or (lambda value: value)

    async def llm_node(self, chat_ctx, tools, model_settings):
        prompt_ctx = with_bulgarian_reminder(chat_ctx)
        async for chunk in Agent.default.llm_node(self, prompt_ctx, tools, model_settings):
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
        keys = cache.keys() if cache is not None else ()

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
        capture = self._message_cache is not None

        async def stressed():
            nonlocal capture
            pending = ""
            async for chunk in source:
                if capture:
                    raw_parts.append(chunk)
                    if (
                        sum(len(part) for part in raw_parts)
                        > MAX_STANDARD_MESSAGE_CHARS
                    ):
                        capture = False
                        pcm_parts.clear()
                pending += chunk
                # Keep the trailing word until a separator arrives so a word split
                # across stream chunks is still transformed as a whole.
                split = len(pending)
                while split > 0 and (
                    pending[split - 1].isalnum() or pending[split - 1] in "'’"
                ):
                    split -= 1
                if split:
                    piece = pending[:split]
                    pending = pending[split:]
                    transformed = self._text_transform(piece)
                    if transformed:
                        yield transformed
            if pending:
                transformed = self._text_transform(pending)
                if transformed:
                    yield transformed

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

        if (
            capture
            and self._message_cache is not None
            and pcm_parts
            and sample_rate is not None
            and num_channels is not None
        ):
            await self._message_cache.store(
                "".join(raw_parts),
                sample_rate=sample_rate,
                num_channels=num_channels,
                pcm=b"".join(pcm_parts),
            )
