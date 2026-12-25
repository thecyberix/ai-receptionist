"""Small text helpers shared by the receptionist and its message cache."""

from __future__ import annotations

import re

MAX_STANDARD_MESSAGE_CHARS = 120


def normalize_message(text: str) -> str:
    """Case-fold, drop punctuation and collapse whitespace for cache lookups."""
    cleaned = re.sub(r"[\W_]+", " ", text.casefold(), flags=re.UNICODE)
    return " ".join(cleaned.split())
