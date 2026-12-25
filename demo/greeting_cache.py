"""Save each demo persona's spoken greeting once and reuse the recording."""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path

from dotenv import load_dotenv

from core.bulgarian import LANGUAGE_CODE
from core.pronunciation import SPEECH_TRANSFORM
from demo.pronunciation import (
    ensure_pronunciation_dictionary,
    spoken_rules_hash,
    spoken_text,
)

logger = logging.getLogger("receptionist.demo")

HERE = Path(__file__).parent
GREETING_DIR = HERE / "greetings"
DEFAULT_TTS_MODEL = "eleven_v4_turbo"
RECORDING_METHOD = "continuous-v3-stress-v5-caps-demo"
TRAILING_SILENCE_SECONDS = 0.7


def tts_model() -> str:
    load_dotenv(HERE / ".env.local")
    load_dotenv(HERE / ".env")
    return os.getenv("ELEVENLABS_TTS_MODEL", DEFAULT_TTS_MODEL).strip() or DEFAULT_TTS_MODEL


def greeting_paths(persona_id: str) -> tuple[Path, Path]:
    return GREETING_DIR / f"{persona_id}.mp3", GREETING_DIR / f"{persona_id}.json"


def _metadata(persona: dict) -> dict[str, str]:
    dictionary = ensure_pronunciation_dictionary()
    return {
        "text": persona["greeting"],
        "voice_id": persona.get("voice_id", ""),
        "model_id": tts_model(),
        "pronunciation_dictionary_id": dictionary["pronunciation_dictionary_id"],
        "pronunciation_version_id": dictionary["version_id"],
        "spoken_rules_hash": spoken_rules_hash(),
        "speech_transform": SPEECH_TRANSFORM,
        "recording_method": RECORDING_METHOD,
    }


def _synthesize(client, persona: dict, dictionary: dict, text: str, path: Path) -> None:
    from elevenlabs.types import PronunciationDictionaryVersionLocator

    audio = client.text_to_speech.convert(
        voice_id=persona["voice_id"],
        text=spoken_text(text, include_dictionary=True),
        model_id=tts_model(),
        language_code=LANGUAGE_CODE,
        output_format="mp3_44100_128",
        pronunciation_dictionary_locators=[
            PronunciationDictionaryVersionLocator(
                pronunciation_dictionary_id=dictionary["pronunciation_dictionary_id"],
                version_id=dictionary["version_id"],
            )
        ],
    )
    with path.open("wb") as handle:
        for chunk in audio:
            handle.write(chunk)


def _govorite_stress(client, path: Path, text: str) -> tuple[float, bool]:
    import av
    import numpy as np

    with path.open("rb") as handle:
        aligned = client.forced_alignment.create(file=handle, text=text)
    letters = [
        (char.text.lower(), char.start, char.end)
        for char in (aligned.characters or [])
        if char.text.isalpha()
    ]
    target = list("говорите")
    start = None
    for index in range(len(letters) - len(target) + 1):
        if [letters[index + offset][0] for offset in range(len(target))] == target:
            start = index
            break
    if start is None:
        return float("-inf"), False

    word = letters[start : start + len(target)]
    container = av.open(str(path))
    frames: list = []
    rate = 44100
    try:
        for frame in container.decode(audio=0):
            rate = frame.sample_rate
            array = frame.to_ndarray()
            if array.ndim > 1:
                array = array.mean(axis=0)
            frames.append(array.astype(np.float32))
    finally:
        container.close()
    samples = np.concatenate(frames)
    if np.max(np.abs(samples)) > 2:
        samples = samples / 32768.0

    durations: list[float] = []
    energies: list[float] = []
    for first, last in ((0, 2), (2, 4), (4, 6)):
        start_s = word[first][1]
        end_s = word[last - 1][2]
        segment = samples[int(start_s * rate) : int(end_s * rate)]
        durations.append(max(end_s - start_s, 0.0))
        energies.append(float(np.sqrt(np.mean(segment**2))) if len(segment) else 0.0)

    # говОрите: the second syllable should carry the stress: louder than the
    # neighbours and no shorter than the first syllable.
    duration_ok = durations[1] >= durations[0]
    energy_ok = energies[1] > max(energies[0], energies[2])
    score = (durations[1] - max(durations[0], durations[2])) + (
        energies[1] - max(energies[0], energies[2])
    )
    return score, duration_ok and energy_ok


def _pad_trailing_silence(path: Path) -> None:
    padded = path.with_suffix(".padded.mp3")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(path),
            "-af",
            f"apad=pad_dur={TRAILING_SILENCE_SECONDS}",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(padded),
        ],
        check=True,
        capture_output=True,
    )
    padded.replace(path)


def _synthesize_greeting(client, persona: dict, dictionary: dict, path: Path) -> None:
    best_score = float("-inf")
    best_bytes: bytes | None = None
    accepted = False
    text = persona["greeting"]
    for _ in range(6):
        _synthesize(client, persona, dictionary, text, path)
        score, stress_ok = _govorite_stress(client, path, text)
        if score > best_score:
            best_score = score
            best_bytes = path.read_bytes()
            accepted = stress_ok
        if stress_ok:
            accepted = True
            best_bytes = path.read_bytes()
            best_score = score
            break
    if best_bytes is None or not accepted:
        raise RuntimeError("Could not record говОрите with the stress on the second syllable")
    path.write_bytes(best_bytes)
    _pad_trailing_silence(path)
    logger.info("selected greeting take", extra={"stress_margin": round(best_score, 3)})


def cached_greeting_audio(persona_id: str, persona: dict) -> Path | None:
    audio_path, meta_path = greeting_paths(persona_id)
    if not audio_path.is_file() or not meta_path.is_file():
        return None
    try:
        saved = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if saved != _metadata(persona):
        return None
    return audio_path


def ensure_greeting_audio(persona_id: str, persona: dict) -> Path | None:
    load_dotenv(HERE / ".env.local")
    load_dotenv(HERE / ".env")
    cached = cached_greeting_audio(persona_id, persona)
    if cached is not None:
        return cached

    from elevenlabs import ElevenLabs

    GREETING_DIR.mkdir(parents=True, exist_ok=True)
    audio_path, meta_path = greeting_paths(persona_id)
    dictionary = ensure_pronunciation_dictionary()
    client = ElevenLabs()
    tmp_path = audio_path.with_suffix(".tmp.mp3")
    _synthesize_greeting(client, persona, dictionary, tmp_path)
    tmp_path.replace(audio_path)
    meta_path.write_text(
        json.dumps(_metadata(persona), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info("greeting recorded", extra={"persona_id": persona_id})
    return audio_path
