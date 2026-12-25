"""Hard rule: receptionist speech stays in Bulgarian."""

from __future__ import annotations

import re

LANGUAGE_CODE = "bg"

# ы, э and ё are Russian letters and do not belong in Bulgarian.
_RUSSIAN_MARKERS = re.compile(
    r"[ыэёЫЭЁ]|спасибо|пожалуйста|здравствуйте|благодарю|хорошо|сожалява",
    re.IGNORECASE,
)

# Common near-miss spellings that are not Bulgarian but are close enough to
# pass the script check. Correct them before speaking or showing the reply.
_SPELLING_FIXES = (
    (re.compile(r"(?<!\w)сожалява", re.IGNORECASE), "съжалява"),
)

# 21 is masculine when it names an hour: "двадесет и един часа", not "двадесет и едно".
_HOUR_TIME_RE = re.compile(
    r"(?<!\d)(0?1|21):([0-5]\d)(?:\s*(?:ч\.|часа|часът|час))?(?!\d)",
    re.IGNORECASE,
)
_HOUR_WORD_RE = re.compile(
    r"(?<!\d)(0?1|21)\s*(ч\.|часа|часът|час)(?!\w)",
    re.IGNORECASE,
)
_HOUR_PHRASE_RE = re.compile(
    r"(?i)(?<!\w)(двадесет и едно|едно)(?=\s*(?:час|часа|часът|ч\.|и половина))"
)

FALLBACK_REPLY = "Извинете, моля повторете. С какво мога да ви помогна?"
BULGARIAN_REPLY_REMINDER = (
    "Reply in Bulgarian only for this response. "
    "Never reply in Russian or English, even if the caller uses another language. "
    "Use short polite Bulgarian."
)


def with_bulgarian_reminder(chat_ctx):
    """Return a copy of the chat context with a per-response Bulgarian reminder."""
    if chat_ctx is None:
        return chat_ctx
    reminder_ctx = chat_ctx.copy()
    reminder_ctx.add_message(role="system", content=BULGARIAN_REPLY_REMINDER)
    return reminder_ctx


def _match_word_case(source: str, replacement: str) -> str:
    if source.isupper():
        return replacement.upper()
    if source[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def correct_bulgarian_spelling(text: str) -> str:
    """Fix known non-Bulgarian near-miss spellings while keeping the case."""
    corrected = text
    for pattern, replacement in _SPELLING_FIXES:
        corrected = pattern.sub(
            lambda match, replacement=replacement: _match_word_case(
                match.group(0), replacement
            ),
            corrected,
        )
    return corrected


def _hour_words(value: str) -> str:
    return "един" if value in {"1", "01"} else "двадесет и един"


def normalize_spoken_hours(text: str) -> str:
    """Make hour expressions use the masculine Bulgarian form for 1 and 21."""

    def _replace_time(match: re.Match[str]) -> str:
        words = _hour_words(match.group(1))
        minute = int(match.group(2))
        if minute == 0:
            return f"{words} часа"
        return f"{words} часа и {minute} минути"

    def _replace_hour_word(match: re.Match[str]) -> str:
        suffix = match.group(2)
        if suffix.casefold() == "ч.":
            suffix = "часа"
        return f"{_hour_words(match.group(1))} {suffix}"

    def _replace_phrase(match: re.Match[str]) -> str:
        phrase = match.group(0)
        replacement = (
            "двадесет и един"
            if phrase.casefold().startswith("двадесет")
            else "един"
        )
        if phrase[:1].isupper():
            replacement = replacement[:1].upper() + replacement[1:]
        return replacement

    text = _HOUR_TIME_RE.sub(_replace_time, text)
    text = _HOUR_WORD_RE.sub(_replace_hour_word, text)
    return _HOUR_PHRASE_RE.sub(_replace_phrase, text)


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
    """Correct near-miss Bulgarian spellings and drop stray foreign-script tokens."""
    text = correct_bulgarian_spelling(text)
    if not has_foreign_letters(text):
        return text
    cleaned = "".join(
        char for char in text if not char.isalpha() or _is_allowed_letter(char)
    )
    return re.sub(r"[ \t]{2,}", " ", cleaned)


def is_bulgarian_speech(text: str) -> bool:
    text = correct_bulgarian_spelling(text or "")
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return False
    if has_foreign_letters(text):
        return False
    cyrillic = sum(1 for char in letters if "\u0400" <= char <= "\u04FF")
    if cyrillic / len(letters) < 0.85:
        return False
    return _RUSSIAN_MARKERS.search(text) is None
