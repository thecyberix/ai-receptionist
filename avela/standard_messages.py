"""Cache recorded standard replies for the Avela line and reuse them on later calls."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import wave
from pathlib import Path

from dotenv import load_dotenv

from avela.greeting_cache import tts_model
from avela.pronunciation import SPEECH_TRANSFORM
from core.bulgarian import LANGUAGE_CODE
from core.text import MAX_STANDARD_MESSAGE_CHARS, normalize_message

logger = logging.getLogger("avela.messages")

HERE = Path(__file__).resolve().parent
MESSAGE_CACHE_DIR = HERE / "standard_messages"

MIN_STANDARD_MESSAGE_CHARS = 4
# Formal polite pronouns are capitalized mid-sentence in Bulgarian but are not names.
POLITE_CAPITALIZED = {
    "ви",
    "вие",
    "вас",
    "ваш",
    "ваша",
    "ваше",
    "вашето",
    "ваши",
    "вашия",
    "вашият",
    "вашите",
}


def is_cacheable_message(text: str) -> bool:
    """Only cache short, generic replies without phone numbers, dates or names."""
    stripped = " ".join(text.split())
    if not (MIN_STANDARD_MESSAGE_CHARS <= len(stripped) <= MAX_STANDARD_MESSAGE_CHARS):
        return False
    if not normalize_message(stripped):
        return False
    if any(char.isdigit() for char in stripped):
        return False
    # A capitalized word inside a sentence is usually a caller's or staff name.
    words = stripped.split()
    for index, word in enumerate(words[1:], start=1):
        if word.casefold().strip(".,!?;:\"'«»()") in POLITE_CAPITALIZED:
            continue
        if not any(char.isupper() for char in word):
            continue
        previous = words[index - 1].rstrip("\"'»”)]")
        if not previous.endswith((".", "!", "?", "…")):
            return False
    return True


class StandardMessageCache:
    """File-backed PCM/WAV cache of short, generic assistant replies for one voice."""

    def __init__(self, profile_id: str, profile: dict) -> None:
        self._profile_id = profile_id
        self._profile = profile
        self._directory = MESSAGE_CACHE_DIR / profile_id
        self._entries: dict[str, Path] = {}
        self._loaded = False
        self._lock = threading.Lock()

    def _signature(self) -> dict[str, str]:
        load_dotenv(HERE / ".env.local")
        return {
            "voice_id": str(self._profile.get("voice_id", "")),
            "model_id": tts_model(),
            "language_code": LANGUAGE_CODE,
            "speech_transform": SPEECH_TRANSFORM,
        }

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self._directory.is_dir():
            return
        try:
            signature = self._signature()
        except Exception:
            logger.exception("failed to load standard message cache")
            return
        for meta_path in self._directory.glob("*.json"):
            audio_path = meta_path.with_suffix(".wav")
            if not audio_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if meta.get("signature") != signature:
                continue
            normalized = meta.get("normalized") or normalize_message(str(meta.get("text", "")))
            if normalized:
                self._entries[str(normalized)] = audio_path
        if self._entries:
            logger.info("standard message cache loaded", extra={"count": len(self._entries)})

    def keys(self) -> tuple[str, ...]:
        self._ensure_loaded()
        return tuple(self._entries)

    def path_for(self, text: str) -> Path | None:
        self._ensure_loaded()
        path = self._entries.get(normalize_message(text))
        if path is not None:
            logger.info("standard message replayed", extra={"chars": len(text)})
        return path

    async def store(
        self,
        text: str,
        *,
        sample_rate: int,
        num_channels: int,
        pcm: bytes,
    ) -> None:
        if not pcm or not is_cacheable_message(text):
            return
        normalized = normalize_message(text)
        self._ensure_loaded()
        if normalized in self._entries:
            return
        try:
            signature = self._signature()
            saved = await asyncio.to_thread(
                self._write,
                text.strip(),
                normalized,
                sample_rate,
                num_channels,
                pcm,
                signature,
            )
        except Exception:
            logger.exception("failed to record standard message")
            return
        if saved is not None:
            self._entries[normalized] = saved
            logger.info("standard message recorded", extra={"profile_id": self._profile_id})

    def _write(
        self,
        text: str,
        normalized: str,
        sample_rate: int,
        num_channels: int,
        pcm: bytes,
        signature: dict[str, str],
    ) -> Path | None:
        with self._lock:
            if normalized in self._entries:
                return None
            self._directory.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]
            audio_path = self._directory / f"{digest}.wav"
            tmp_audio = self._directory / f".{digest}.tmp.wav"
            with wave.open(str(tmp_audio), "wb") as handle:
                handle.setnchannels(num_channels)
                handle.setsampwidth(2)
                handle.setframerate(sample_rate)
                handle.writeframes(pcm)
            tmp_audio.replace(audio_path)

            meta_path = audio_path.with_suffix(".json")
            tmp_meta = self._directory / f".{digest}.tmp.json"
            tmp_meta.write_text(
                json.dumps(
                    {
                        "text": text,
                        "normalized": normalized,
                        "signature": signature,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            tmp_meta.replace(meta_path)
            return audio_path
