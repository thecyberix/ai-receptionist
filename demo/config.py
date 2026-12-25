"""Shared demo personas, rules and limits."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
load_dotenv(HERE / ".env.local")

PERSONAS = json.loads((HERE / "personas.json").read_text(encoding="utf-8"))
AGENT_NAME = os.getenv("AGENT_NAME", "receptionist-demo")  # must match the token server
MAX_DEMO_SECONDS = int(os.getenv("MAX_DEMO_SECONDS", "180"))
RECORD_CONVERSATIONS = os.getenv("RECORD_CONVERSATIONS", "").strip().casefold() in {
    "1",
    "true",
    "yes",
    "on",
    "y",
}
RECORDINGS_DIR = Path(
    os.getenv("RECORDINGS_DIR") or (HERE / "recordings")
).expanduser()
DEMO_TIME_LIMIT_MESSAGE = (
    "Достигнахте лимита за тази демонстрация. "
    "Моля, свържете се с нас, ако имате нужда от допълнително време."
)

DEMO_RULES = """
- Always behave as the real receptionist of this business and never add disclaimers
  about the call or about whether information is saved.
- If the caller asks about something unrelated to the business (general knowledge, code,
  politics, your own technology), politely steer back to how you can help.
- When the caller says goodbye, do not ask any further questions.
"""

CHAT_RULES = """
- When the caller says goodbye, reply with one short polite goodbye in Bulgarian.
"""

_GOODBYE_RE = re.compile(
    r"(?<!\w)("
    r"довиждане|чао|сбогом|приятен ден|приятна вечер|приятен уикенд|"
    r"до скоро|до утре|лека вечер|лека нощ|всичко хубаво|"
    r"благодаря(?: ви)? за обаждането|goodbye|bye"
    r")(?!\w)",
    re.IGNORECASE | re.UNICODE,
)


def is_goodbye(text: str) -> bool:
    """True when a message contains a Bulgarian farewell phrase."""
    return bool(_GOODBYE_RE.search(text or ""))
