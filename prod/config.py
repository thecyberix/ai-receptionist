"""Load production clinic configuration and apply doctor/schedule overrides."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
load_dotenv(HERE / ".env.local")
load_dotenv(HERE / ".env")

REQUESTS_FILE = HERE / "requests.jsonl"  # TODO: personal data, set a retention rule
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
DOCTOR_TITLES = ("д-р", "др.", "доктор", "dr.", "dr")

WEEKDAY_NAMES_BG = {
    1: "понеделник",
    2: "вторник",
    3: "сряда",
    4: "четвъртък",
    5: "петък",
    6: "събота",
    7: "неделя",
}
WEEKDAY_ALIASES = {
    "mon": 1,
    "monday": 1,
    "пн": 1,
    "понеделник": 1,
    "tue": 2,
    "tues": 2,
    "tuesday": 2,
    "вт": 2,
    "вторник": 2,
    "wed": 3,
    "wednesday": 3,
    "ср": 3,
    "сряда": 3,
    "thu": 4,
    "thur": 4,
    "thurs": 4,
    "thursday": 4,
    "чт": 4,
    "четвъртък": 4,
    "fri": 5,
    "friday": 5,
    "пт": 5,
    "петък": 5,
    "sat": 6,
    "saturday": 6,
    "сб": 6,
    "събота": 6,
    "sun": 7,
    "sunday": 7,
    "нд": 7,
    "неделя": 7,
}


def doctor_family_name(full_name: str) -> str:
    cleaned = full_name.strip()
    folded = cleaned.casefold()
    for title in DOCTOR_TITLES:
        if folded.startswith(title):
            cleaned = cleaned[len(title) :].strip(" .")
            break
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


def apply_doctor_config(clinics: dict) -> None:
    doctor_name = os.getenv("DOCTOR_NAME", "").strip()
    for clinic in clinics.values():
        if doctor_name:
            clinic["doctor"] = doctor_name
        family_name = doctor_family_name(clinic["doctor"])
        clinic["doctor_family_name"] = family_name
        clinic["greeting"] = (
            f"Добър ден, дентален кабинет на доктор {family_name}. "
            "Говорите с автоматичен асистент Авела. С какво мога да ви помогна?"
        )
        keyterms = list(clinic.get("keyterms") or [])
        if family_name and family_name not in keyterms:
            keyterms.append(family_name)
        clinic["keyterms"] = keyterms


def _weekday_number(token: str) -> int:
    cleaned = token.strip().casefold().rstrip(".")
    if cleaned.isdigit():
        number = int(cleaned)
        if 1 <= number <= 7:
            return number
    else:
        number = WEEKDAY_ALIASES.get(cleaned)
        if number is not None:
            return number
    raise ValueError(
        f"Invalid weekday {token!r} in WORKING_DAYS; "
        "use ISO numbers 1-7 (1=Monday) or names like mon-fri."
    )


def parse_working_days(value: str) -> list[int]:
    days: set[int] = set()
    for token in re.split(r"[,;]", value):
        token = token.strip()
        if not token:
            continue
        bounds = re.split(r"\s*[-–—]\s*", token)
        if len(bounds) > 2:
            raise ValueError(f"Invalid weekday range {token!r} in WORKING_DAYS.")
        start = _weekday_number(bounds[0])
        end = _weekday_number(bounds[-1])
        if start > end:
            raise ValueError(
                f"Invalid weekday range {token!r} in WORKING_DAYS; "
                "list the earlier weekday first."
            )
        days.update(range(start, end + 1))
    if not days:
        raise ValueError("WORKING_DAYS must contain at least one weekday.")
    return sorted(days)


def _clock_minutes(hour: int, minute: int) -> int:
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("WORKING_HOURS contains an invalid time.")
    return hour * 60 + minute


def parse_working_hours(value: str) -> tuple[str, str]:
    match = re.fullmatch(
        r"\s*(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})\s*",
        value,
    )
    if match is None:
        raise ValueError("WORKING_HOURS must look like 09:00-18:00.")
    start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
    start = _clock_minutes(start_hour, start_minute)
    end = _clock_minutes(end_hour, end_minute)
    if start >= end:
        raise ValueError("WORKING_HOURS start time must be earlier than the end time.")
    return f"{start_hour:02d}:{start_minute:02d}", f"{end_hour:02d}:{end_minute:02d}"


def _display_time(value: str) -> str:
    hour, minute = value.strip().split(":")
    return f"{int(hour)}:{minute}"


def format_working_hours(weekdays: list[int], start: str, end: str) -> str:
    days = sorted({int(day) for day in weekdays})
    if not days or any(day not in WEEKDAY_NAMES_BG for day in days):
        raise ValueError("Clinic schedule weekdays must be ISO numbers 1-7.")
    ranges: list[tuple[int, int]] = []
    run_start = run_end = days[0]
    for day in days[1:]:
        if day == run_end + 1:
            run_end = day
            continue
        ranges.append((run_start, run_end))
        run_start = run_end = day
    ranges.append((run_start, run_end))
    labels = [
        WEEKDAY_NAMES_BG[first]
        if first == last
        else f"{WEEKDAY_NAMES_BG[first]} до {WEEKDAY_NAMES_BG[last]}"
        for first, last in ranges
    ]
    day_text = (
        labels[0]
        if len(labels) == 1
        else ", ".join(labels[:-1]) + " и " + labels[-1]
    )
    return f"{day_text}, {_display_time(start)} до {_display_time(end)}"


def apply_schedule_config(clinics: dict) -> None:
    days_raw = os.getenv("WORKING_DAYS", "").strip()
    hours_raw = os.getenv("WORKING_HOURS", "").strip()
    slot_raw = os.getenv("SLOT_MINUTES", "").strip()
    timezone_name = os.getenv("CLINIC_TIMEZONE", "").strip()

    days = parse_working_days(days_raw) if days_raw else None
    hours = parse_working_hours(hours_raw) if hours_raw else None
    slot_minutes = None
    if slot_raw:
        try:
            slot_minutes = int(slot_raw)
        except ValueError as exc:
            raise ValueError("SLOT_MINUTES must be a positive whole number.") from exc
        if not 1 <= slot_minutes <= 24 * 60:
            raise ValueError("SLOT_MINUTES must be between 1 and 1440.")
    if timezone_name:
        try:
            ZoneInfo(timezone_name)
        except Exception as exc:
            raise ValueError(
                f"CLINIC_TIMEZONE is not a valid timezone: {timezone_name!r}."
            ) from exc

    if days is None and hours is None and slot_minutes is None and not timezone_name:
        return

    for clinic in clinics.values():
        schedule = dict(clinic.get("schedule") or {})
        if days is not None:
            schedule["weekdays"] = list(days)
        if hours is not None:
            schedule["start"], schedule["end"] = hours
        if slot_minutes is not None:
            schedule["slot_minutes"] = slot_minutes
        if timezone_name:
            clinic["timezone"] = timezone_name
        if days is not None or hours is not None:
            schedule["weekdays"] = sorted(
                {int(day) for day in schedule.get("weekdays", [])}
            )
            clinic["hours"] = format_working_hours(
                schedule["weekdays"], schedule["start"], schedule["end"]
            )
        clinic["schedule"] = schedule


def load_clinics() -> dict:
    clinics = json.loads((HERE / "clinics.json").read_text(encoding="utf-8"))
    apply_doctor_config(clinics)
    apply_schedule_config(clinics)
    return clinics


CLINICS = load_clinics()
