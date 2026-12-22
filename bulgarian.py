"""Hard rule: receptionist speech stays in Bulgarian."""

from __future__ import annotations

import re

LANGUAGE_CODE = "bg"

# ы, э and ё are Russian letters and do not belong in Bulgarian.
_RUSSIAN_MARKERS = re.compile(
    r"[ыэёЫЭЁ]|спасибо|пожалуйста|здравствуйте|благодарю|хорошо",
    re.IGNORECASE,
)

FALLBACK_REPLY = "Извинете, моля повторете. С какво мога да ви помогна?"


def _is_allowed_letter(char: str) -> bool:
    code = ord(char)
    return (
        0x0400 <= code <= 0x052F  # Cyrillic, including supplement
        or 0x0041 <= code <= 0x005A  # A-Z
        or 0x0061 <= code <= 0x007A  # a-z
        or 0x00C0 <= code <= 0x024F  # Latin-1 supplement / extended
    )


def has_foreign_letters(text: str) -> bool:
    """Detect letters from scripts other than Bulgarian Cyrillic and Latin."""
    return any(char.isalpha() and not _is_allowed_letter(char) for char in text)


def strip_foreign_letters(text: str) -> str:
    """Drop stray characters from other scripts, e.g. CJK tokens."""
    if not has_foreign_letters(text):
        return text
    cleaned = "".join(
        char for char in text if not char.isalpha() or _is_allowed_letter(char)
    )
    return re.sub(r"[ \t]{2,}", " ", cleaned)


def is_bulgarian_speech(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return False
    if has_foreign_letters(text):
        return False
    cyrillic = sum(1 for char in letters if "\u0400" <= char <= "\u04FF")
    if cyrillic / len(letters) < 0.85:
        return False
    return _RUSSIAN_MARKERS.search(text) is None
