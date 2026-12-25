"""Record Avela's greeting once and replay it on later calls."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from avela.pronunciation import SPEECH_TRANSFORM, spoken_text
from core.bulgarian import LANGUAGE_CODE
from core.receptionist import elevenlabs_api_key

logger = logging.getLogger("avela.greeting")

HERE = Path(__file__).resolve().parent
GREETING_DIR = HERE / "greetings"
DEFAULT_TTS_MODEL = "eleven_v4_turbo"
VOICE_PLACEHOLDER = "PUT_YOUR_ELEVENLABS_VOICE_ID_HERE"


def tts_model() -> str:
    load_dotenv(HERE / ".env.local")
    return os.getenv("ELEVENLABS_TTS_MODEL", DEFAULT_TTS_MODEL).strip() or DEFAULT_TTS_MODEL


def greeting_paths() -> tuple[Path, Path]:
    return GREETING_DIR / "greeting.mp3", GREETING_DIR / "greeting.json"


def _metadata(config: dict) -> dict[str, str]:
    return {
        "text": config["greeting"],
        "voice_id": str(config.get("voice_id", "")),
        "model_id": tts_model(),
        "language_code": LANGUAGE_CODE,
        "speech_transform": SPEECH_TRANSFORM,
    }


def cached_greeting_audio(config: dict) -> Path | None:
    audio_path, meta_path = greeting_paths()
    if not audio_path.is_file() or not meta_path.is_file() or audio_path.stat().st_size == 0:
        return None
    try:
        saved = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if saved != _metadata(config):
        return None
    return audio_path


def _synthesize_greeting(config: dict, path: Path) -> None:
    from elevenlabs import ElevenLabs

    client = ElevenLabs(api_key=elevenlabs_api_key())
    audio = client.text_to_speech.convert(
        voice_id=str(config["voice_id"]),
        text=spoken_text(config["greeting"]),
        model_id=tts_model(),
        language_code=LANGUAGE_CODE,
        output_format="mp3_44100_128",
    )
    with path.open("wb") as handle:
        for chunk in audio:
            handle.write(chunk)


def ensure_greeting_audio(config: dict) -> Path | None:
    """Return a cached MP3 for the current greeting, recording it when missing or stale."""
    load_dotenv(HERE / ".env.local")
    voice_id = str(config.get("voice_id", "")).strip()
    if not voice_id or voice_id == VOICE_PLACEHOLDER or not elevenlabs_api_key():
        return None

    cached = cached_greeting_audio(config)
    if cached is not None:
        logger.info("greeting replayed from cache")
        return cached

    GREETING_DIR.mkdir(parents=True, exist_ok=True)
    audio_path, meta_path = greeting_paths()
    tmp_path = audio_path.with_suffix(".tmp.mp3")
    tmp_path.unlink(missing_ok=True)
    _synthesize_greeting(config, tmp_path)
    tmp_path.replace(audio_path)
    meta_path.write_text(
        json.dumps(_metadata(config), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info("greeting recorded", extra={"voice_id": voice_id, "model_id": tts_model()})
    return audio_path
