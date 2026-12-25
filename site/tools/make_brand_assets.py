"""Create the social preview image and PNG favicon for the site.

Dev-only helper: the generated files are committed under site/assets/.
Usage:  .venv/Scripts/python.exe site/tools/make_brand_assets.py
"""

from __future__ import annotations

import math
import random
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SITE = Path(__file__).resolve().parent.parent
OUT = SITE / "assets"
CACHE = SITE / "tools" / ".cache" / "og-fonts"

FONTS = {
    "unbounded-600.ttf": "https://fonts.gstatic.com/s/unbounded/v12/Yq6F-LOTXCb04q32xlpat-6uR42XTqtG68b2040.ttf",
    "onest-500.ttf": "https://fonts.gstatic.com/s/onest/v11/gNMZW3F-SZuj7zOT0IfSjTS16cPhxx-Zsg.ttf",
    "onest-600.ttf": "https://fonts.gstatic.com/s/onest/v11/gNMZW3F-SZuj7zOT0IfSjTS16cPhKxiZsg.ttf",
    "onest-700.ttf": "https://fonts.gstatic.com/s/onest/v11/gNMZW3F-SZuj7zOT0IfSjTS16cPhEhiZsg.ttf",
    "literata-italic-500.ttf": "https://fonts.gstatic.com/s/literata/v40/or3NQ6P12-iJxAIgLYT1PLs1Zd0nfUwAbeGVKoRYzNiCp1OUedn8zbXWSQ.ttf",
}

INK = (16, 19, 14)
CREAM = (246, 242, 233)
ACID = (217, 255, 82)
ORANGE = (255, 98, 56)
DENTAL = (11, 107, 87)


def ensure_fonts() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    for name, url in FONTS.items():
        path = CACHE / name
        if path.is_file() and path.stat().st_size > 10_000:
            continue
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        path.write_bytes(response.content)


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(CACHE / name), size)


def rounded_bar(draw: ImageDraw.ImageDraw, x: float, y: float, w: float, h: float, fill) -> None:
    draw.rounded_rectangle((x, y, x + w, y + h), radius=min(w, h) / 2, fill=fill)


def make_og() -> None:
    width, height = 1200, 630
    base = Image.new("RGBA", (width, height), INK + (255,))

    grid = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(0, width, 64):
        gd.line([(x, 0), (x, height)], fill=(255, 255, 255, 12), width=1)
    for y in range(0, height, 64):
        gd.line([(0, y), (width, y)], fill=(255, 255, 255, 12), width=1)
    base = Image.alpha_composite(base, grid)

    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((760, -280, 1500, 460), fill=(217, 255, 82, 52))
    gd.ellipse((-260, 380, 420, 1060), fill=(255, 98, 56, 48))
    base = Image.alpha_composite(base, glow.filter(ImageFilter.GaussianBlur(130)))
    d = ImageDraw.Draw(base)

    # Brand
    logo = Image.new("RGBA", (44, 44), (0, 0, 0, 0))
    ld = ImageDraw.Draw(logo)
    ld.rounded_rectangle((0, 0, 44, 44), radius=13, fill=ACID)
    for bx, by, bh in ((0.20, 0.38, 0.22), (0.36, 0.25, 0.50), (0.52, 0.32, 0.36), (0.69, 0.42, 0.16)):
        rounded_bar(ld, 44 * bx, 44 * by, 44 * 0.105, 44 * bh, INK)
    base.alpha_composite(logo, (64, 46))
    word_font = font("unbounded-600.ttf", 27)
    d.text((122, 49), "Авела", font=word_font, fill=CREAM)

    # Eyebrow
    d.ellipse((63, 129, 73, 139), fill=ACID)
    d.text((86, 124), "AI РЕЦЕПЦИОНИСТ НА БЪЛГАРСКИ", font=font("onest-700.ttf", 18), fill=(246, 242, 233, 200))

    # Headline
    headline = font("unbounded-600.ttf", 58)
    d.text((62, 172), "Нито едно", font=headline, fill=(250, 246, 236))
    d.text((62, 242), "обаждане", font=headline, fill=(250, 246, 236))
    d.text((60, 310), "без отговор.", font=font("literata-italic-500.ttf", 74), fill=ACID)

    d.text((66, 444), "Говори български. Записва часове. Работи 24/7.", font=font("onest-500.ttf", 21), fill=(246, 242, 233, 175))

    # CTA pill
    d.rounded_rectangle((64, 500, 468, 560), radius=30, fill=ACID)
    cx, cy, r = 95, 530, 17
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=INK)
    d.polygon([(cx - 4, cy - 7), (cx - 4, cy + 7), (cx + 8, cy)], fill=ACID)
    d.text((124, 515), "Чуйте 4 демо разговора", font=font("onest-700.ttf", 21), fill=INK)
    d.line([(422, 530), (450, 530)], fill=INK, width=3)
    d.line([(439, 520), (450, 530), (439, 540)], fill=INK, width=3, joint="curve")

    d.text((500, 519), "24/7", font=font("onest-700.ttf", 18), fill=CREAM)
    d.text((500, 542), "на линия", font=font("onest-600.ttf", 14), fill=(246, 242, 233, 140))

    # Call card
    cw, ch = 388, 366
    card = Image.new("RGBA", (cw + 40, ch + 60), (0, 0, 0, 0))
    shadow = Image.new("RGBA", card.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle((20, 38, 20 + cw, 38 + ch), radius=30, fill=(0, 0, 0, 190))
    card = Image.alpha_composite(card, shadow.filter(ImageFilter.GaussianBlur(26)))
    cd = ImageDraw.Draw(card)
    ox, oy = 20, 16
    cd.rounded_rectangle((ox, oy, ox + cw, oy + ch), radius=30, fill=(250, 247, 240, 255))

    cd.rounded_rectangle((ox + 22, oy + 22, ox + 166, oy + 52), radius=15, fill=(233, 229, 220, 255))
    cd.ellipse((ox + 34, oy + 33, ox + 44, oy + 43), fill=ORANGE)
    cd.text((ox + 52, oy + 29), "ОБАЖДАНЕ", font=font("onest-600.ttf", 14), fill=(55, 72, 65))
    cd.rounded_rectangle((ox + cw - 84, oy + 22, ox + cw - 22, oy + 52), radius=10, fill=INK)
    cd.text((ox + cw - 74, oy + 29), "00:42", font=font("onest-600.ttf", 14), fill=ACID)

    cd.ellipse((ox + 22, oy + 68, ox + 76, oy + 122), fill=DENTAL)
    avatar_path = OUT / "images" / "personas" / "angel-dental-avatar.webp"
    if avatar_path.is_file():
        avatar = Image.open(avatar_path).convert("RGBA").resize((54, 54), Image.Resampling.LANCZOS)
        mask = Image.new("L", (54, 54), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 53, 53), fill=255)
        avatar.putalpha(mask)
        card.alpha_composite(avatar, (ox + 22, oy + 68))
        cd = ImageDraw.Draw(card)
    else:
        cd.text((ox + 43, oy + 80), "А", font=font("onest-700.ttf", 22), fill=(255, 255, 255))
    cd.text((ox + 88, oy + 69), "ОБАЖДАНЕ КЪМ", font=font("onest-600.ttf", 14), fill=(78, 107, 98))
    cd.text((ox + 88, oy + 91), "Дентален кабинет", font=font("onest-700.ttf", 19), fill=(10, 45, 38))
    cd.text((ox + 88, oy + 113), "„Светла усмивка“", font=font("onest-700.ttf", 19), fill=(10, 45, 38))

    random.seed(11)
    count = 40
    x0, x1 = ox + 24, ox + cw - 24
    gap = 4
    bw = (x1 - x0 - gap * (count - 1)) / count
    base_y = oy + 178
    for i in range(count):
        env = 0.5 + 0.5 * math.sin(math.pi * (i + 0.5) / count)
        h = 8 + (40 + random.random() * 30) * env
        x = x0 + i * (bw + gap)
        col = DENTAL if i % 4 != 1 else (11, 107, 87, 150)
        rounded_bar(cd, x, base_y - h / 2, bw, h, col)

    cd.rounded_rectangle((ox + 22, oy + 212, ox + cw - 22, oy + 290), radius=18, fill=(233, 229, 220, 255))
    cd.text((ox + 31, oy + 219), "“", font=font("literata-italic-500.ttf", 44), fill=DENTAL)
    quote = font("onest-600.ttf", 17)
    cd.text((ox + 61, oy + 222), "От 2 дни ме боли зъб.", font=quote, fill=(10, 45, 38))
    cd.text((ox + 61, oy + 243), "Можете ли да ме", font=quote, fill=(10, 45, 38))
    cd.text((ox + 61, oy + 264), "приемете днес?", font=quote, fill=(10, 45, 38))

    cd.rounded_rectangle((ox + 22, oy + 302, ox + cw - 22, oy + 348), radius=16, fill=INK)
    cd.ellipse((ox + 34, oy + 314, ox + 56, oy + 336), fill=ACID)
    cd.line([(ox + 40, oy + 325), (ox + 44, oy + 329), (ox + 50, oy + 321)], fill=INK, width=2, joint="curve")
    cd.text((ox + 64, oy + 309), "РЕЗУЛТАТ", font=font("onest-700.ttf", 11), fill=(150, 155, 145))
    cd.text((ox + 64, oy + 323), "Записан час — днес, 11:30", font=font("onest-600.ttf", 14), fill=CREAM)

    card = card.rotate(-3.5, resample=Image.BICUBIC, expand=True)
    base.alpha_composite(card, (760, 122))

    # Orange stamp
    stamp = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.ellipse((8, 8, 142, 142), fill=ORANGE)
    sd.ellipse((48, 48, 102, 102), fill=INK)
    for i, bar_h in enumerate([12, 24, 17, 9]):
        rounded_bar(sd, 61 + i * 8, 75 - bar_h / 2, 3, bar_h, ACID)
    base.alpha_composite(stamp.rotate(10, resample=Image.BICUBIC), (1064, 30))

    border = ImageDraw.Draw(base)
    border.rounded_rectangle((12, 12, width - 12, height - 12), radius=28, outline=(255, 255, 255, 24), width=2)

    base.convert("RGB").save(OUT / "og-image.png", optimize=True)


def make_favicon_png() -> None:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=18, fill=INK)
    for bx, by, bh, col in (
        (0.19, 0.41, 0.18, ACID),
        (0.34, 0.24, 0.52, ACID),
        (0.50, 0.31, 0.38, ACID),
        (0.66, 0.38, 0.24, ORANGE),
        (0.79, 0.45, 0.10, ORANGE),
    ):
        rounded_bar(d, size * bx, size * by, size * 0.09, size * bh, col)
    img.save(OUT / "favicon.png", optimize=True)
    img.resize((32, 32), Image.LANCZOS).save(OUT / "favicon-32.png", optimize=True)


def main() -> None:
    ensure_fonts()
    make_og()
    make_favicon_png()
    print("Wrote og-image.png, favicon.png, favicon-32.png")


if __name__ == "__main__":
    main()
