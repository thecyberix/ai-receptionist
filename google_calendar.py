"""Google Calendar booking for the dental receptionist.

One-time setup, after credentials.json is in this folder:
    .\\.venv\\Scripts\\python.exe calendar_setup.py
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
]
DEFAULT_TIMEZONE = "Europe/Sofia"

_lock = threading.RLock()
_service = None


def credentials_path() -> Path:
    return HERE / os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")


def token_path() -> Path:
    return HERE / os.getenv("GOOGLE_TOKEN_FILE", ".google-token.json")


def calendar_id(clinic: dict | None = None) -> str:
    env_id = os.getenv("GOOGLE_CALENDAR_ID", "").strip()
    if env_id:
        return env_id
    if clinic and clinic.get("calendar_id"):
        return str(clinic["calendar_id"])
    return "primary"


def clinic_tz(clinic: dict) -> ZoneInfo:
    return ZoneInfo(clinic.get("timezone", DEFAULT_TIMEZONE))


def calendar_configured() -> bool:
    return token_path().is_file()


def _parse_hhmm(value: str) -> time:
    hour, minute = value.strip().split(":")
    return time(int(hour), int(minute))


def _parse_date(value: str) -> date:
    return date.fromisoformat(value.strip())


def _parse_clock(value: str) -> time:
    cleaned = value.strip().replace(".", ":")
    parts = cleaned.split(":")
    if len(parts) != 2:
        raise ValueError("time must be HH:MM")
    return time(int(parts[0]), int(parts[1]))


def match_service(clinic: dict, service: str) -> tuple[str, int] | None:
    needle = service.strip().casefold()
    if not needle:
        return None
    exact = None
    partial: list[tuple[str, int]] = []
    for item in clinic["services"]:
        name = str(item["name"])
        folded = name.casefold()
        minutes = int(item["minutes"])
        if needle == folded:
            exact = (name, minutes)
            break
        if needle in folded or folded in needle:
            partial.append((name, minutes))
    if exact:
        return exact
    if len(partial) == 1:
        return partial[0]
    return None


def service_list(clinic: dict) -> str:
    return ", ".join(f"{item['name']} ({item['minutes']} min)" for item in clinic["services"])


def day_window(clinic: dict, day: date) -> tuple[datetime, datetime] | None:
    schedule = clinic["schedule"]
    if day.isoweekday() not in schedule["weekdays"]:
        return None
    tz = clinic_tz(clinic)
    start = datetime.combine(day, _parse_hhmm(schedule["start"]), tzinfo=tz)
    end = datetime.combine(day, _parse_hhmm(schedule["end"]), tzinfo=tz)
    return start, end


def _aware(value: str, tz: ZoneInfo) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def overlaps(start: datetime, end: datetime, busy: list[tuple[datetime, datetime]]) -> bool:
    return any(start < busy_end and busy_start < end for busy_start, busy_end in busy)


def free_starts(
    clinic: dict,
    day: date,
    duration_minutes: int,
    busy: list[tuple[datetime, datetime]],
    now: datetime | None = None,
) -> list[datetime]:
    window = day_window(clinic, day)
    if window is None:
        return []
    open_at, close_at = window
    tz = clinic_tz(clinic)
    now = now or datetime.now(tz)
    step = timedelta(minutes=int(clinic["schedule"].get("slot_minutes", 30)))
    duration = timedelta(minutes=duration_minutes)
    starts: list[datetime] = []
    cursor = open_at
    while cursor + duration <= close_at:
        if cursor > now and not overlaps(cursor, cursor + duration, busy):
            starts.append(cursor)
        cursor += step
    return starts


def _load_credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = token_path()
    if not path.is_file():
        return None
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        path.write_text(creds.to_json(), encoding="utf-8")
        return creds
    return None


def calendar_service():
    global _service
    with _lock:
        if _service is not None:
            return _service
        creds = _load_credentials()
        if creds is None:
            return None
        from googleapiclient.discovery import build

        _service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return _service


def busy_intervals(clinic: dict, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    service = calendar_service()
    if service is None:
        raise RuntimeError("Google Calendar is not connected")
    cal_id = calendar_id(clinic)
    with _lock:
        result = (
            service.freebusy()
            .query(
                body={
                    "timeMin": start.isoformat(),
                    "timeMax": end.isoformat(),
                    "timeZone": str(clinic_tz(clinic)),
                    "items": [{"id": cal_id}],
                }
            )
            .execute()
        )
    calendar = result.get("calendars", {}).get(cal_id, {})
    errors = calendar.get("errors")
    if errors:
        raise RuntimeError(f"Calendar free/busy failed: {errors}")
    tz = clinic_tz(clinic)
    busy = []
    for block in calendar.get("busy", []):
        busy.append((_aware(block["start"], tz), _aware(block["end"], tz)))
    return busy


def _format_times(starts: list[datetime]) -> str:
    if not starts:
        return "none"
    return ", ".join(item.strftime("%H:%M") for item in starts)


def available_slots(clinic: dict, day_text: str, service: str) -> str:
    matched = match_service(clinic, service)
    if matched is None:
        return f"Unknown service. Use one of: {service_list(clinic)}."
    service_name, minutes = matched
    try:
        day = _parse_date(day_text)
    except ValueError:
        return "Use date as YYYY-MM-DD."

    window = day_window(clinic, day)
    if window is None:
        return f"{day.isoformat()} is outside opening hours. The clinic is closed that day."

    if not calendar_configured():
        open_at, close_at = window
        hours_only = free_starts(clinic, day, minutes, busy=[])
        return (
            "Google Calendar is not connected, so these times only follow opening hours "
            f"and are not reserved: {_format_times(hours_only)}. "
            "Save a request instead of promising a time. "
            f"Clinic hours that day: {open_at.strftime('%H:%M')}-{close_at.strftime('%H:%M')}."
        )

    try:
        open_at, close_at = window
        busy = busy_intervals(clinic, open_at, close_at)
        starts = free_starts(clinic, day, minutes, busy)
    except Exception:
        logger.exception("calendar availability failed")
        return (
            "Could not read Google Calendar. Do not promise a time. "
            "Take the request and say the clinic will confirm."
        )

    return (
        f"Free start times on {day.isoformat()} for {service_name} ({minutes} min): "
        f"{_format_times(starts)}. Offer at most three of these."
    )


def _append_record(requests_file: Path, record: dict[str, Any]) -> None:
    with requests_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def book_appointment(
    clinic_id_value: str,
    clinic: dict,
    requests_file: Path,
    patient_name: str,
    phone: str,
    reason: str,
    service: str,
    day_text: str,
    time_text: str,
) -> str:
    matched = match_service(clinic, service)
    if matched is None:
        return f"Unknown service. Use one of: {service_list(clinic)}."
    service_name, minutes = matched

    try:
        day = _parse_date(day_text)
        clock = _parse_clock(time_text)
    except ValueError:
        return "Use date as YYYY-MM-DD and time as HH:MM."

    window = day_window(clinic, day)
    if window is None:
        return f"{day.isoformat()} is outside opening hours. Ask for a weekday."

    tz = clinic_tz(clinic)
    start = datetime.combine(day, clock, tzinfo=tz)
    end = start + timedelta(minutes=minutes)
    open_at, close_at = window
    now = datetime.now(tz)
    if start <= now:
        return "That time is in the past. Ask for a later time."
    if start < open_at or end > close_at:
        return (
            f"That visit does not fit in opening hours "
            f"{open_at.strftime('%H:%M')}-{close_at.strftime('%H:%M')}."
        )

    from cursor_llm import save_appointment_request

    preferred = f"{day.isoformat()} {start.strftime('%H:%M')}"
    if not calendar_configured():
        return save_appointment_request(
            clinic_id_value,
            requests_file,
            patient_name,
            phone,
            reason,
            preferred,
        )

    try:
        busy = busy_intervals(clinic, open_at, close_at)
        if overlaps(start, end, busy):
            alternatives = free_starts(clinic, day, minutes, busy)
            return (
                f"{start.strftime('%H:%M')} is busy. "
                f"Free start times that day: {_format_times(alternatives)}."
            )

        event = {
            "summary": f"{patient_name} — {service_name}",
            "description": (
                f"Телефон: {phone}\n"
                f"Причина: {reason}\n"
                f"Услуга: {service_name}\n"
                "Записано от автоматичния асистент."
            ),
            "start": {"dateTime": start.isoformat(), "timeZone": str(tz)},
            "end": {"dateTime": end.isoformat(), "timeZone": str(tz)},
        }
        cal_service = calendar_service()
        if cal_service is None:
            raise RuntimeError("Google Calendar is not connected")
        with _lock:
            created = (
                cal_service.events()
                .insert(calendarId=calendar_id(clinic), body=event)
                .execute()
            )
    except Exception:
        logger.exception("calendar booking failed")
        from cursor_llm import save_appointment_request

        saved = save_appointment_request(
            clinic_id_value,
            requests_file,
            patient_name,
            phone,
            reason,
            preferred,
        )
        return (
            "Google Calendar booking failed. "
            f"{saved} Tell the caller the clinic will confirm."
        )

    _append_record(
        requests_file,
        {
            "time": datetime.now(tz).isoformat(),
            "clinic_id": clinic_id_value,
            "name": patient_name,
            "phone": phone,
            "reason": reason,
            "service": service_name,
            "preferred_time": preferred,
            "status": "booked",
            "calendar_event_id": created.get("id"),
        },
    )
    logger.info("appointment booked", extra={"clinic_id": clinic_id_value})
    return (
        f"Booked on Google Calendar for {day.isoformat()} "
        f"{start.strftime('%H:%M')}-{end.strftime('%H:%M')} "
        f"({service_name}). Tell the caller this time is reserved."
    )
