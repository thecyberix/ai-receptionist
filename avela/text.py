"""Cleanup helpers for Avela's Bulgarian output and text chat."""

from __future__ import annotations

import re

# Farewell detection for the text chat (same phrases as demo/config.py).
_GOODBYE_RE = re.compile(
    r"(?<!\w)("
    r"довиждане|чао|сбогом|приятен ден|приятна вечер|приятен уикенд|"
    r"до скоро|до утре|лека вечер|лека нощ|всичко хубаво|"
    r"благодаря(?: ви)? за обаждането|goodbye|bye"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

# English function words that occasionally slip into Bulgarian model output.
# Nouns/brand names (AI, Avela, Google, avela.systems, e-mail addresses) are NOT listed.
_ENGLISH_STOPWORDS = (
    "while", "whilst", "the", "and", "or", "but", "if", "then", "else", "when",
    "where", "which", "who", "whom", "whose", "what", "why", "how", "this", "that",
    "these", "those", "is", "are", "was", "were", "be", "been", "being", "am",
    "do", "does", "did", "have", "has", "had", "will", "would", "shall", "should",
    "can", "could", "may", "might", "must", "to", "of", "in", "on", "at", "by",
    "for", "with", "from", "as", "about", "into", "over", "after", "before",
    "between", "during", "without", "within", "under", "again", "further", "once",
    "here", "there", "all", "any", "both", "each", "few", "more", "most", "other",
    "some", "such", "only", "own", "same", "so", "than", "too", "very", "just",
    "also", "not", "yes", "you", "your", "yours", "we", "our", "ours", "they",
    "their", "them", "he", "she", "his", "her", "it", "its", "me", "my", "mine",
)
_STOPWORD_RE = re.compile(
    r"(?<![A-Za-z0-9@._/:–-])(?:" + "|".join(_ENGLISH_STOPWORDS) + r")"
    r"(?![A-Za-z0-9@_/:–-]|\.[A-Za-z])",
    re.IGNORECASE,
)
_ATTACHED_LATIN_AFTER_CYRILLIC = re.compile(r"(?<=[А-Яа-яЁё])([A-Za-z]+)")
_ATTACHED_LATIN_BEFORE_CYRILLIC = re.compile(r"([A-Za-z]+)(?=[А-Яа-яЁё])")
_MIXED_SCRIPT_EDGE = re.compile(r"[А-Яа-яЁё][A-Za-z]|[A-Za-z][А-Яа-яЁё]")

# Known model artifacts seen in Bulgarian output. "следовwhile" is a blend of
# "следобед"/"след" and English "while"; after removing "while" the orphan is fixed here.
_KNOWN_ARTIFACTS = (
    (re.compile(r"\bследов\b(?=\s+удобното\b)", re.IGNORECASE), "в"),
    (re.compile(r"\bследов\b", re.IGNORECASE), "след"),
)


def is_goodbye(text: str) -> bool:
    return bool(_GOODBYE_RE.search(text or ""))


def has_language_artifact(text: str) -> bool:
    """True when a Bulgarian reply contains mixed-script fragments or stray English words."""
    if not text or not re.search(r"[А-Яа-яЁё]", text):
        return False
    if _MIXED_SCRIPT_EDGE.search(text):
        return True
    return bool(_STOPWORD_RE.search(text))


def _sanitize(text: str) -> str:
    cleaned = _ATTACHED_LATIN_AFTER_CYRILLIC.sub("", text)
    cleaned = _ATTACHED_LATIN_BEFORE_CYRILLIC.sub("", cleaned)
    cleaned = _STOPWORD_RE.sub("", cleaned)
    for pattern, replacement in _KNOWN_ARTIFACTS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([.,!?;:])", r"\1", cleaned)
    return cleaned


def sanitize_avela_text(text: str) -> str:
    """Clean a full reply (chat.py); preserves surrounding spaces for streaming use."""
    if not text:
        return text
    return _sanitize(text).strip()


def sanitize_stream_piece(text: str) -> str:
    """Clean one streamed LLM chunk without stripping word-separating whitespace."""
    if not text:
        return text
    return _sanitize(text)
