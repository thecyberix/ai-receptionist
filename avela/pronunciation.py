"""Spoken forms for Avela's TTS text (transcripts keep the original digits).

ElevenLabs (eleven_v4_turbo, Bulgarian) sometimes reads digit groups such as "29" as
"двадесет, девет" with a pause instead of "двадесет и девет". Avela's phone numbers are
shown as digits in the transcript/email, but this transform turns every number token into
proper Bulgarian words before it is sent to TTS.
"""

from __future__ import annotations

import re

# Bump when the TTS text transform changes so cached greeting/standard audio is re-recorded.
SPEECH_TRANSFORM = "avela-stress-avEla-phone-v1"
AVELA_NAME = "Авела"
AVELA_SPOKEN = "АвЕла"  # stress-caps: ElevenLabs reads the stressed "е" as avEla

_UNITS = ("нула", "едно", "две", "три", "четири", "пет", "шест", "седем", "осем", "девет")
_TEENS = (
    "десет", "единайсет", "дванайсет", "тринайсет", "четиринайсет",
    "петнайсет", "шестнайсет", "седемнайсет", "осемнайсет", "деветнайсет",
)
_TENS = (
    "", "", "двадесет", "тридесет", "четиридесет", "петдесет",
    "шестдесет", "седемдесет", "осемдесет", "деветдесет",
)
_HUNDREDS = (
    "", "сто", "двеста", "триста", "четиристотин", "петстотин",
    "шестстотин", "седемстотин", "осемстотин", "деветстотин",
)


def _under_100(n: int) -> str:
    if n < 10:
        return _UNITS[n]
    if n < 20:
        return _TEENS[n - 10]
    tens, units = divmod(n, 10)
    return _TENS[tens] + (f" и {_UNITS[units]}" if units else "")


def _under_1000(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    if rest == 0:
        return _HUNDREDS[hundreds]
    if hundreds and rest < 20:
        return f"{_HUNDREDS[hundreds]} и {_under_100(rest)}"
    return (f"{_HUNDREDS[hundreds]} " if hundreds else "") + _under_100(rest)


def _under_10000(n: int) -> str:
    thousands, rest = divmod(n, 1000)
    lead = "хиляда" if thousands == 1 else f"{_UNITS[thousands]} хиляди"
    if rest == 0:
        return lead
    if rest < 20:
        return f"{lead} и {_under_100(rest)}"
    return f"{lead} {_under_1000(rest)}"


def _digit_by_digit(token: str) -> str:
    return " ".join(_UNITS[int(char)] for char in token)


def number_to_words(token: str) -> str:
    """Read one digit token as Bulgarian words.

    10-digit phone numbers are grouped 4-3-3 ("0889 295 427"); groups with a leading
    zero (088, 0889, 047) are read digit by digit. Other numbers use "и" between tens
    and units ("двадесет и девет"), which the TTS reads without an odd pause.
    """
    national = token
    if national.startswith("359") and len(national) >= 11:
        national = "0" + national[3:]
    elif len(national) == 9 and national[0] in {"8", "9"}:
        national = "0" + national

    if len(national) == 10 and national.startswith("0"):
        groups = (national[:4], national[4:7], national[7:])
        return ", ".join(
            _digit_by_digit(group) if group.startswith("0") else _under_1000(int(group))
            for group in groups
        )

    if len(token) > 1 and token.startswith("0"):
        return _digit_by_digit(token)

    number = int(token)
    if number < 1000:
        return _under_1000(number)
    if number < 10000:
        return _under_10000(number)
    return _digit_by_digit(token)


def spoken_phone_numbers(text: str) -> str:
    """Transform digit tokens in TTS input without changing the transcript text."""
    return re.sub(r"\d+", lambda match: number_to_words(match.group(0)), text)


def stress_avela_name(text: str) -> str:
    """Spell the brand as АвЕла for TTS only, so ElevenLabs stresses the second syllable."""
    return text.replace(AVELA_NAME, AVELA_SPOKEN)


def spoken_text(text: str) -> str:
    """Full TTS transform: correct phone-number reading and the avEla name stress."""
    return stress_avela_name(spoken_phone_numbers(text))
