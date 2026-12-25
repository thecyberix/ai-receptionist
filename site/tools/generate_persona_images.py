"""Generate raw persona portraits with Gemini using the youtube-stories setup.

The API key and image model are read from C:\\Users\\Acer\\Projects\\youtube-stories\\.env
(or YOUTUBE_STORIES_ENV / GEMINI_API_KEY in the environment). The Gemini call mirrors
youtube-stories' flux_runner: generate_content first, then the Interactions API only
when the model is not supported by generate_content.

Raw images are saved to site/tools/.cache/persona-raw/<id>.png and are then cropped,
resized and converted to WebP by site/tools/process_persona_images.py.

Usage:
    .venv/Scripts/python.exe site/tools/generate_persona_images.py
    .venv/Scripts/python.exe site/tools/generate_persona_images.py --only angel-dental
    .venv/Scripts/python.exe site/tools/generate_persona_images.py --force
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from PIL import Image

SITE = Path(__file__).resolve().parent.parent
ROOT = SITE.parent
PROMPTS_PATH = SITE / "tools" / "persona_portraits.json"
RAW_DIR = SITE / "tools" / ".cache" / "persona-raw"
DEFAULT_MODEL = "gemini-2.5-flash-image"


def load_gemini_settings() -> tuple[str, str]:
    """Read GEMINI_API_KEY and GEMINI_IMAGE_MODEL from youtube-stories/.env."""
    candidates = [
        Path(os.getenv("YOUTUBE_STORIES_ENV", "")) if os.getenv("YOUTUBE_STORIES_ENV") else None,
        ROOT.parent / "youtube-stories" / ".env",
        ROOT.parent / "youtube-stories" / ".env.local",
    ]
    for path in candidates:
        if path and path.is_file():
            load_dotenv(path, override=False)
    # Fall back to the repository root .env only if it explicitly defines GEMINI_API_KEY.
    root_env = ROOT / ".env"
    if root_env.is_file() and not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        load_dotenv(root_env, override=False)
    key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    model = (os.getenv("GEMINI_IMAGE_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if not key:
        raise SystemExit(
            "GEMINI_API_KEY is missing. Add it to C:\\Users\\Acer\\Projects\\youtube-stories\\.env "
            "(or set YOUTUBE_STORIES_ENV to another .env file)."
        )
    return key, model


def model_not_supported(exc: Exception) -> bool:
    if getattr(exc, "code", None) == 404:
        return True
    text = str(exc).lower()
    return any(
        phrase in text
        for phrase in ("not found", "not supported", "unsupported", "is not a valid model")
    )


def generate_via_generate_content(client, model: str, prompt: str, aspect_ratio: str) -> bytes:
    from google.genai import types

    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
        ),
    )
    for candidate in getattr(response, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            data = getattr(inline, "data", None) if inline is not None else None
            if data:
                return data if isinstance(data, (bytes, bytearray)) else base64.b64decode(data)
    raise RuntimeError("Gemini generate_content returned no image data.")


def generate_via_interactions(client, model: str, prompt: str, aspect_ratio: str) -> bytes:
    interaction = client.interactions.create(
        model=model,
        input=prompt,
        response_format={
            "type": "image",
            "mime_type": "image/png",
            "aspect_ratio": aspect_ratio,
            "image_size": "1K",
        },
    )
    image = getattr(interaction, "output_image", None)
    data = getattr(image, "data", None) if image is not None else None
    if not data:
        raise RuntimeError("Gemini interactions returned no image data.")
    return data if isinstance(data, (bytes, bytearray)) else base64.b64decode(data)


def generate_image_bytes(client, model: str, prompt: str, aspect_ratio: str) -> bytes:
    """Try generate_content first; use Interactions only if the model is unsupported."""
    try:
        return generate_via_generate_content(client, model, prompt, aspect_ratio)
    except Exception as exc:
        if not model_not_supported(exc):
            raise
        first = f"generate_content: {exc.__class__.__name__}: {exc}"
    try:
        return generate_via_interactions(client, model, prompt, aspect_ratio)
    except Exception as exc:
        raise RuntimeError(f"{first}; interactions: {exc.__class__.__name__}: {exc}") from exc


def save_png(raw: bytes, path: Path) -> tuple[int, int]:
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")
    return image.size


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", help="Persona id to generate (repeatable).")
    parser.add_argument("--force", action="store_true", help="Regenerate even if a raw image exists.")
    args = parser.parse_args()

    prompts = json.loads(PROMPTS_PATH.read_text(encoding="utf-8"))
    selected = [entry for entry in prompts if not args.only or entry["id"] in args.only]
    if not selected:
        raise SystemExit(f"No personas matched: {', '.join(args.only or [])}")

    api_key, model = load_gemini_settings()
    print(f"Using Gemini model: {model}", flush=True)
    from google import genai

    client = genai.Client(api_key=api_key)
    for entry in selected:
        raw_path = RAW_DIR / f"{entry['id']}.png"
        if raw_path.is_file() and not args.force:
            print(f"[skip] {entry['id']} already exists at {raw_path.relative_to(SITE)} (use --force to regenerate)", flush=True)
            continue
        print(f"[gen]  {entry['name']} ({entry['id']})...", flush=True)
        started = time.time()
        raw = generate_image_bytes(client, model, entry["prompt"], entry.get("aspect_ratio", "4:5"))
        size = save_png(raw, raw_path)
        print(f"       -> {raw_path.relative_to(SITE)}  {size[0]}x{size[1]}  {raw_path.stat().st_size / 1024:.0f} KB  ({time.time() - started:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
