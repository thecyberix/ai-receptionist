"""Crop and compress the generated persona portraits for the website.

Reads raw Gemini images from site/tools/.cache/persona-raw/<id>.png and writes:
  site/assets/images/personas/<id>.webp           full 4:5 portrait (960x1200)
  site/assets/images/personas/<id>-avatar.webp    square 256x256 avatar crop

Usage:
    .venv/Scripts/python.exe site/tools/process_persona_images.py
    .venv/Scripts/python.exe site/tools/process_persona_images.py --only angel-dental
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageOps

SITE = Path(__file__).resolve().parent.parent
RAW_DIR = SITE / "tools" / ".cache" / "persona-raw"
OUT_DIR = SITE / "assets" / "images" / "personas"

PORTRAIT_SIZE = (960, 1200)
AVATAR_SIZE = (256, 256)

# Square crop boxes (left, top, right, bottom) in raw-image pixels, chosen around
# each persona's face so the circular avatars stay consistent across the set.
AVATAR_BOXES = {
    "angel-dental": (243, 140, 573, 470),
    "georgi-hotel": (265, 120, 615, 470),
    "milena-salon": (265, 130, 625, 490),
    "yoana-restaurant": (265, 155, 625, 515),
}


def process(persona_id: str) -> None:
    raw_path = RAW_DIR / f"{persona_id}.png"
    if not raw_path.is_file():
        raise SystemExit(f"Missing raw image {raw_path}. Run generate_persona_images.py first.")
    image = Image.open(raw_path).convert("RGB")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Full 4:5 portrait, center-cropped to the target aspect before resizing.
    portrait = ImageOps.fit(image, PORTRAIT_SIZE, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    portrait_path = OUT_DIR / f"{persona_id}.webp"
    portrait.save(portrait_path, "WEBP", quality=84, method=6)

    # Square avatar crop.
    box = AVATAR_BOXES.get(persona_id)
    if box:
        avatar = image.crop(box).resize(AVATAR_SIZE, Image.Resampling.LANCZOS)
    else:
        avatar = ImageOps.fit(image, AVATAR_SIZE, method=Image.Resampling.LANCZOS, centering=(0.5, 0.25))
    avatar_path = OUT_DIR / f"{persona_id}-avatar.webp"
    avatar.save(avatar_path, "WEBP", quality=86, method=6)

    print(
        f"{persona_id}: portrait {portrait_path.stat().st_size / 1024:.0f} KB, "
        f"avatar {avatar_path.stat().st_size / 1024:.0f} KB"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", help="Persona id to process (repeatable).")
    args = parser.parse_args()
    ids = args.only or list(AVATAR_BOXES)
    for persona_id in ids:
        process(persona_id)


if __name__ == "__main__":
    main()
