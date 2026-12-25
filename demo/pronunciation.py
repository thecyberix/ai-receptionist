"""ElevenLabs pronunciation dictionary for the demo receptionist."""

from __future__ import annotations

from pathlib import Path

from core.pronunciation import PronunciationDictionary

HERE = Path(__file__).resolve().parent
RULES_FILE = HERE / "pronunciation_rules.json"
STATE_FILE = HERE / "pronunciation_dictionary.json"
DICTIONARY_NAME = "receptionist-demo"

_dictionary = PronunciationDictionary(
    rules_file=RULES_FILE,
    state_file=STATE_FILE,
    dictionary_name=DICTIONARY_NAME,
    description="Bulgarian stress fixes for the demo receptionist.",
    env_files=(HERE / ".env.local", HERE / ".env"),
)


def ensure_pronunciation_dictionary() -> dict[str, str]:
    return _dictionary.ensure()


def spoken_text(text: str, *, include_dictionary: bool = False) -> str:
    return _dictionary.spoken_text(text, include_dictionary=include_dictionary)


def ipa_text(text: str) -> str:
    return _dictionary.ipa_text(text)


def spoken_rules_hash() -> str:
    return _dictionary.spoken_rules_hash()


def pronunciation_locator():
    return _dictionary.locator()
