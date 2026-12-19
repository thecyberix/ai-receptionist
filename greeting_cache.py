"""Save the spoken greeting once and reuse the recording on later calls."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from pronunciation import ensure_pronunciation_dictionary

logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
GREETING_DIR = HERE / "greetings"
GREETING_MODEL = "eleven_v3"
RECORDING_METHOD = "continuous-v3-stress-v2"
TRAILING_SILENCE_SECONDS = 0.7


def greeting_paths(clinic_id: str) -> tuple[Path, Path]:
    return GREETING_DIR / f"{clinic_id}.mp3", GREETING_DIR / f"{clinic_id}.json"


def _metadata(clinic: dict) -> dict[str, str]:
    dictionary = ensure_pronunciation_dictionary()
    return {
        "text": clinic["greeting"],
        "voice_id": clinic.get("voice_id", ""),
        "model_id": GREETING_MODEL,
        "pronunciation_dictionary_id": dictionary["pronunciation_dictionary_id"],
        "pronunciation_version_id": dictionary["version_id"],
        "recording_method": RECORDING_METHOD,
    }


def _synthesize(client, clinic: dict, dictionary: dict, text: str, path: Path) -> None:
    from elevenlabs.types import PronunciationDictionaryVersionLocator

    audio = client.text_to_speech.convert(
        voice_id=clinic["voice_id"],
        text=text,
        model_id=GREETING_MODEL,
        language_code="bg",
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


def _govorite_pitches(client, path: Path, text: str) -> list[float]:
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
        return [0.0, 0.0, 0.0]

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

    pitches: list[float] = []
    for first, last in ((0, 2), (2, 4), (4, 6)):
        segment = samples[int(word[first][1] * rate) : int(word[last - 1][2] * rate)]
        frame = segment - segment.mean() if len(segment) else segment
        pitch = 0.0
        if len(frame) > 10 and np.max(np.abs(frame)) >= 0.01:
            corr = np.correlate(frame, frame, mode="full")[len(frame) - 1 :]
            min_lag = int(rate / 350)
            max_lag = min(len(corr) - 1, int(rate / 80))
            if max_lag > min_lag:
                lag = int(np.argmax(corr[min_lag:max_lag])) + min_lag
                if corr[lag] > 0.25 * corr[0]:
                    pitch = rate / lag
        pitches.append(pitch)
    return pitches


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


def _synthesize_greeting(client, clinic: dict, dictionary: dict, path: Path) -> None:
    best_score = float("-inf")
    best_bytes: bytes | None = None
    text = clinic["greeting"]
    for _ in range(6):
        _synthesize(client, clinic, dictionary, text, path)
        pitches = _govorite_pitches(client, path, text)
        # говОрите: the second syllable should be the highest of the first three.
        score = pitches[1] - max(pitches[0], pitches[2])
        if score > best_score:
            best_score = score
            best_bytes = path.read_bytes()
        if score >= 8:
            break
    if best_bytes is None:
        raise RuntimeError("Could not record the greeting")
    path.write_bytes(best_bytes)
    _pad_trailing_silence(path)
    logger.info("selected greeting take", extra={"stress_margin": round(best_score, 1)})


def cached_greeting_audio(clinic_id: str, clinic: dict) -> Path | None:
    audio_path, meta_path = greeting_paths(clinic_id)
    if not audio_path.is_file() or not meta_path.is_file():
        return None
    try:
        saved = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if saved != _metadata(clinic):
        return None
    return audio_path


def ensure_greeting_audio(clinic_id: str, clinic: dict) -> Path | None:
    cached = cached_greeting_audio(clinic_id, clinic)
    if cached is not None:
        return cached

    from elevenlabs import ElevenLabs

    GREETING_DIR.mkdir(parents=True, exist_ok=True)
    audio_path, meta_path = greeting_paths(clinic_id)
    dictionary = ensure_pronunciation_dictionary()
    client = ElevenLabs()
    tmp_path = audio_path.with_suffix(".tmp.mp3")
    _synthesize_greeting(client, clinic, dictionary, tmp_path)
    tmp_path.replace(audio_path)
    meta_path.write_text(
        json.dumps(_metadata(clinic), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    logger.info("greeting recorded", extra={"clinic_id": clinic_id})
    return audio_path
