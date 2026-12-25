"""Per-caller daily call limit for the Avela public line.

Calls are counted in a small SQLite database (standard library only) so the limit
survives process restarts and works across multiple LiveKit worker processes.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Sofia")
DEFAULT_DAILY_LIMIT = 2


def normalize_phone(raw: str | None) -> str:
    """Normalize Bulgarian caller IDs to one key (10 digits starting with 0).

    +359 888 541 217, 00359888541217 and 0888 541 217 all become 0888541217.
    Returns an empty string when there is no usable number (hidden/unknown caller).
    """
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("359") and len(digits) >= 11:
        digits = "0" + digits[3:]
    elif len(digits) == 9 and digits[0] in {"8", "9"}:
        digits = "0" + digits
    return digits


def today_key(now: datetime | None = None) -> str:
    return (now or datetime.now(TZ)).astimezone(TZ).strftime("%Y-%m-%d")


def reserve_call(
    db_path: Path,
    caller: str | None,
    *,
    limit: int = DEFAULT_DAILY_LIMIT,
    day: str | None = None,
) -> tuple[bool, int]:
    """Try to reserve one call for this caller today.

    Returns (allowed, used_today). A caller without a detectable number is allowed
    and not counted, because the limit is per phone number.
    """
    phone = normalize_phone(caller)
    if not phone:
        return True, 0
    if limit < 1:
        return False, 0
    day = day or today_key()
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    try:
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_calls (
                day TEXT NOT NULL,
                phone TEXT NOT NULL,
                count INTEGER NOT NULL,
                PRIMARY KEY (day, phone)
            )
            """
        )
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT count FROM daily_calls WHERE day = ? AND phone = ?",
                (day, phone),
            ).fetchone()
            used = int(row[0]) if row else 0
            if used >= limit:
                connection.execute("ROLLBACK")
                return False, used
            used += 1
            connection.execute(
                """
                INSERT INTO daily_calls (day, phone, count) VALUES (?, ?, ?)
                ON CONFLICT(day, phone) DO UPDATE SET count = excluded.count
                """,
                (day, phone, used),
            )
            connection.execute("DELETE FROM daily_calls WHERE day < ?", (day,))
            connection.execute("COMMIT")
            return True, used
        except Exception:
            connection.execute("ROLLBACK")
            raise
    finally:
        connection.close()
