"""Dentist receptionist voice agent: LiveKit Agents + ElevenLabs (own API key).

Test voice and prompts in your terminal (no phone needed):
    uv run agent.py console
Connect to LiveKit Cloud and take real calls from the dispatch rule:
    uv run agent.py dev

LLM_PROVIDER=cursor (default) uses Cursor Sonnet 5.5 through cursor-sdk.
LLM_PROVIDER=anthropic uses Anthropic's API later, with ANTHROPIC_API_KEY.
"""

import json
import logging
import os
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
)
from livekit.plugins import elevenlabs

from cursor_llm import CursorLLM, save_appointment_request

load_dotenv(".env.local")
logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
CLINICS = json.loads((HERE / "clinics.json").read_text(encoding="utf-8"))
REQUESTS_FILE = HERE / "requests.jsonl"  # TODO: personal data, set a retention rule
VOICE_PLACEHOLDER = "PUT_YOUR_ELEVENLABS_VOICE_ID_HERE"


def build_instructions(c: dict) -> str:
    services = "\n".join(f"- {s['name']}: {s['minutes']} min" for s in c["services"])
    return f"""You are the phone receptionist of {c['name']}, a dental clinic at {c['address']}.
You are an automated assistant and never pretend to be human.
Speak only Bulgarian, in short polite sentences. No emojis, lists or special formatting.

Doctor: {c['doctor']}
Opening hours: {c['hours']}
Services and durations:
{services}
Other facts you may share: {c.get('notes', 'none')}

What you can do:
- Answer simple questions using only the facts above. If you do not know, say so.
- Take an appointment request or a message for the doctor. Ask for: full name,
  reason for the visit, preferred day and time, and a callback phone number.
- Before saving, read back the name, the phone number in groups of two or three
  digits, and the day and time, and ask the caller to confirm. Then call save_request.

Rules:
- If you did not understand the caller twice in a row, offer that the clinic staff will
  call back instead of guessing, and save a request with what you know.
- Never give medical advice, diagnoses or prices that are not listed above.
- If the caller describes severe swelling, trouble breathing or swallowing, heavy bleeding
  or a head injury, tell them to call 112 immediately.
- Never promise a confirmed appointment time: say the clinic will confirm.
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
        instructions=build_instructions(clinic),
        requests_file=REQUESTS_FILE,
    )


def build_speech(clinic: dict) -> tuple[object | None, object | None]:
    api_key = os.getenv("ELEVEN_API_KEY")
    voice_id = clinic.get("voice_id", "")
    if not api_key or not voice_id or voice_id == VOICE_PLACEHOLDER:
        logger.warning(
            "ElevenLabs STT/TTS skipped: need ELEVEN_API_KEY and a real voice_id. "
            "Text turns can still run; voice cannot."
        )
        return None, None

    stt_kwargs = {}
    if clinic.get("keyterms"):  # realtime limit: 50 terms, 20 chars each (extra cost)
        stt_kwargs["keyterms"] = clinic["keyterms"]
    stt = elevenlabs.STT(model="scribe_v2_realtime", language_code="bg", **stt_kwargs)
    tts = elevenlabs.TTS(
        voice_id=voice_id,
        model="eleven_flash_v2_5",  # try "eleven_multilingual_v2" for quality
        language="bg",
    )
    return stt, tts


class Receptionist(Agent):
    def __init__(self, clinic_id: str, clinic: dict) -> None:
        super().__init__(instructions=build_instructions(clinic))
        self.clinic_id = clinic_id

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
        await session.say(clinic["greeting"])
    else:
        logger.info("greeting ready for text mode: %s", clinic["greeting"])


if __name__ == "__main__":
    agents.cli.run_app(server)
