"""Generate the four prerecorded demo calls for the website.

Reads the dialogues from ``site/tools/dialogues.json``, renders every line with
ElevenLabs (using the native Bulgarian voices from the demo personas), stitches
the lines together with natural pauses, normalises loudness, and writes:

  site/assets/audio/<call-id>.mp3
  site/js/demo-data.js  (transcript with timestamps + durations)

Usage:
    .venv/Scripts/python.exe site/tools/generate_demo_audio.py
    .venv/Scripts/python.exe site/tools/generate_demo_audio.py --only angel-dental
    .venv/Scripts/python.exe site/tools/generate_demo_audio.py --force

The API key is read from ELEVENLABS_API_KEY, or from demo/.env.local.
The real audio files are committed, so normal site builds need neither the key
nor this script.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import requests

SITE = Path(__file__).resolve().parent.parent
ROOT = SITE.parent
DIALOGUES_PATH = SITE / "tools" / "dialogues.json"
AUDIO_DIR = SITE / "assets" / "audio"
DATA_JS = SITE / "js" / "demo-data.js"
CACHE_DIR = SITE / "tools" / ".cache"

SAMPLE_RATE = 44100
SAMPLE_WIDTH = 2
CHANNELS = 1
SILENCE_THRESHOLD = 240
EDGE_PAD_START_SECONDS = 0.03
EDGE_PAD_END_SECONDS = 0.08
GAP_SECONDS = 0.36
LEAD_IN_SECONDS = 0.4
TAIL_SECONDS = 0.55
MODEL = "eleven_v4_turbo"

VOICE_SETTINGS = {
    "stability": 0.5,
    "similarity_boost": 0.78,
    "style": 0.0,
    "use_speaker_boost": True,
}


def load_api_key() -> str:
    key = (os.getenv("ELEVENLABS_API_KEY") or "").strip()
    if key:
        return key
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - the repo venv always has dotenv
        return ""
    for env_path in (ROOT / "demo" / ".env.local", ROOT / "demo" / ".env"):
        if env_path.is_file():
            load_dotenv(env_path)
            key = (os.getenv("ELEVENLABS_API_KEY") or "").strip()
            if key:
                return key
    return ""


def tts_line(api_key: str, voice_id: str, text: str, force: bool) -> bytes:
    """Return raw mono s16le PCM at 44.1 kHz for one line."""
    digest = hashlib.sha256(f"{MODEL}|{voice_id}|{json.dumps(VOICE_SETTINGS)}|{text}".encode()).hexdigest()[:20]
    cached = CACHE_DIR / f"{digest}.pcm"
    if cached.is_file() and not force:
        return cached.read_bytes()

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    payload = {
        "text": text,
        "model_id": MODEL,
        "language_code": "bg",
        "voice_settings": VOICE_SETTINGS,
    }
    last_error = ""
    for attempt in range(4):
        response = requests.post(
            url,
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=120,
        )
        if response.status_code == 200 and response.content:
            # Decode locally so every line shares the exact same PCM format.
            decoded = subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    "pipe:0",
                    "-f",
                    "s16le",
                    "-acodec",
                    "pcm_s16le",
                    "-ac",
                    str(CHANNELS),
                    "-ar",
                    str(SAMPLE_RATE),
                    "pipe:1",
                ],
                input=response.content,
                check=True,
                capture_output=True,
            ).stdout
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(decoded)
            return decoded
        last_error = f"HTTP {response.status_code}: {response.text[:300]}"
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"ElevenLabs TTS failed for {voice_id}: {last_error}")


def trim_silence(pcm: bytes) -> bytes:
    samples = array.array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return b""
    threshold = SILENCE_THRESHOLD
    first = 0
    last = len(samples) - 1
    while first < len(samples) and abs(samples[first]) < threshold:
        first += 1
    while last > first and abs(samples[last]) < threshold:
        last -= 1
    first = max(0, first - int(EDGE_PAD_START_SECONDS * SAMPLE_RATE))
    last = min(len(samples) - 1, last + int(EDGE_PAD_END_SECONDS * SAMPLE_RATE))
    trimmed = samples[first : last + 1]
    if sys.byteorder != "little":
        trimmed.byteswap()
    return trimmed.tobytes()


def silence(seconds: float) -> bytes:
    frame_count = max(0, round(seconds * SAMPLE_RATE))
    return b"\x00" * (frame_count * SAMPLE_WIDTH * CHANNELS)


def decode_frames(pcm: bytes) -> int:
    return len(pcm) // (SAMPLE_WIDTH * CHANNELS)


def probe_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return round(float(result.stdout.strip()), 3)


def build_call(call: dict, api_key: str, force: bool) -> dict:
    call_id = call["id"]
    print(f"\n[{call['number']}] {call['name']} — {call['business']}", flush=True)
    audio_parts: list[bytes] = []
    transcript: list[dict] = []
    cursor_samples = 0

    lead_in = silence(LEAD_IN_SECONDS)
    audio_parts.append(lead_in)
    cursor_samples += decode_frames(lead_in)

    for index, line in enumerate(call["lines"]):
        speaker = line["speaker"]
        voice_id = call["assistantVoiceId"] if speaker == "assistant" else call["callerVoiceId"]
        # The transcript shows digits ("11:30", "0897 512 334"), while the voice
        # reads the optional natural-language "spoken" form ("единайсет и трийсет").
        spoken = line.get("spoken") or line["text"]
        raw = tts_line(api_key, voice_id, spoken, force)
        pcm = trim_silence(raw)
        frames = decode_frames(pcm)
        start = cursor_samples / SAMPLE_RATE
        transcript.append(
            {
                "speaker": speaker,
                "text": line["text"],
                "start": round(start, 3),
                "end": round((cursor_samples + frames) / SAMPLE_RATE, 3),
            }
        )
        audio_parts.append(pcm)
        cursor_samples += frames

        gap = TAIL_SECONDS if index == len(call["lines"]) - 1 else GAP_SECONDS
        gap_pcm = silence(gap)
        audio_parts.append(gap_pcm)
        cursor_samples += decode_frames(gap_pcm)
        print(f"  {index + 1:02d}/{len(call['lines']):02d} {speaker:<9} {frames / SAMPLE_RATE:5.2f}s  {line['text'][:58]}", flush=True)

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    mp3_path = AUDIO_DIR / f"{call_id}.mp3"
    with tempfile.TemporaryDirectory(prefix="avela-audio-") as tmp:
        wav_path = Path(tmp) / f"{call_id}.wav"
        with wave.open(str(wav_path), "wb") as wav:
            wav.setnchannels(CHANNELS)
            wav.setsampwidth(SAMPLE_WIDTH)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(b"".join(audio_parts))

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(wav_path),
                "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                str(CHANNELS),
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(mp3_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    duration = probe_duration(mp3_path)
    # The final line's end is based on PCM before MP3 padding; keep it inside the file.
    transcript[-1]["end"] = round(min(transcript[-1]["end"], duration), 3)
    print(f"  -> {mp3_path.relative_to(SITE)}  {duration:.2f}s  {mp3_path.stat().st_size / 1024:.0f} KB", flush=True)

    result = {key: value for key, value in call.items() if key not in {"assistantVoiceId", "callerVoiceId", "lines"}}
    result["duration"] = duration
    result["transcript"] = transcript
    return result


def write_demo_data(calls: list[dict]) -> None:
    DATA_JS.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(calls, ensure_ascii=False, indent=2)
    DATA_JS.write_text(
        "// Generated by site/tools/generate_demo_audio.py. Do not edit by hand.\n"
        "// Audio recordings are in site/assets/audio/. Transcript times are in seconds.\n"
        f"window.AVELA_DEMO_CALLS = {body};\n",
        encoding="utf-8",
    )


def main() -> None:
    try:  # Windows consoles often default to cp1252, which cannot print Cyrillic.
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", help="Call id to generate (repeatable).")
    parser.add_argument("--force", action="store_true", help="Ignore cached TTS lines and regenerate everything.")
    parser.add_argument(
        "--data-only",
        action="store_true",
        help="Refresh js/demo-data.js metadata from dialogues.json without calling ElevenLabs or touching audio.",
    )
    args = parser.parse_args()

    dialogues = json.loads(DIALOGUES_PATH.read_text(encoding="utf-8"))
    selected = [c for c in dialogues if not args.only or c["id"] in args.only]
    if not selected:
        raise SystemExit(f"No dialogues matched: {', '.join(args.only or [])}")

    existing: dict[str, dict] = {}
    if DATA_JS.is_file():
        raw = DATA_JS.read_text(encoding="utf-8")
        try:
            start = raw.index("window.AVELA_DEMO_CALLS = ") + len("window.AVELA_DEMO_CALLS = ")
            existing = {c["id"]: c for c in json.loads(raw[start:].rstrip().rstrip(";"))}
        except Exception:
            existing = {}

    if args.data_only:
        for call in selected:
            previous = existing.get(call["id"])
            if not previous or "transcript" not in previous:
                raise SystemExit(
                    f"{call['id']} has no existing transcript in demo-data.js; run a full generation first."
                )
            merged = {key: value for key, value in call.items() if key not in {"assistantVoiceId", "callerVoiceId", "lines"}}
            merged["duration"] = previous.get("duration")
            merged["transcript"] = previous["transcript"]
            existing[call["id"]] = merged
        ordered = [existing[c["id"]] for c in dialogues if c["id"] in existing]
        write_demo_data(ordered)
        print(f"Refreshed {DATA_JS.relative_to(SITE)} metadata without regenerating audio.")
        return

    api_key = load_api_key()
    if not api_key:
        raise SystemExit("ELEVENLABS_API_KEY is missing. Put it in demo/.env.local or the environment.")

    for call in selected:
        existing[call["id"]] = build_call(call, api_key, args.force)

    ordered = [existing[c["id"]] for c in dialogues if c["id"] in existing]
    write_demo_data(ordered)
    print(f"\nWrote {DATA_JS.relative_to(SITE)} with {len(ordered)} call(s).")


if __name__ == "__main__":
    main()
