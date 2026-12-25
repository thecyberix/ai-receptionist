"""In-memory bookings, cancellations and staff relays for the demo. Nothing is written to disk or sent anywhere."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit.agents import RunContext, function_tool

DEFAULT_TIMEZONE = "Europe/Sofia"
DEFAULT_SLOT_MINUTES = 30
WEEKDAY_NAMES_BG = {
    1: "понеделник",
    2: "вторник",
    3: "сряда",
    4: "четвъртък",
    5: "петък",
    6: "събота",
    7: "неделя",
}

_COMMON_RELAY_RULES = """- Use relay_to_staff for anything you cannot handle with the available facts and tools:
  a cancellation or booking that cannot be completed, a complaint or dissatisfaction, a
  service, answer or request outside what you can do, an unclear request after a second
  attempt, or any other request the staff needs to handle. Always use it when the caller
  asks for a message to be passed on, a special request, or someone to call back.
- Before calling relay_to_staff, collect only the missing details: the caller's name,
  callback phone number and a short description of the request. Keep every detail already
  given earlier in this conversation (including name, phone, booking and request details)
  and never ask for it again.
- When the request is clear and the caller has already given their name and phone, call
  relay_to_staff right away. Do not ask permission to pass the request on and do not ask
  the caller to confirm the relay again; the details they already gave are enough.
- After relay_to_staff succeeds, tell the caller in one short polite Bulgarian sentence
  that you will pass their request to the staff. Use "въпроса" for a question and
  "молбата" for a request or message, for example: "Ще предам въпроса ви на екипа."
  Then ask "Има ли още нещо, с което мога да помогна?" Do not list what you cannot do,
  do not mention limitations, do not ask permission, and do not promise an exact callback
  time.
- You can confirm and cancel bookings yourself. Never say you need to check with the
  staff or that someone will call back for a booking or cancellation you can handle.
- Do not say goodbye before the caller says goodbye. After a booking or cancellation is
  confirmed, repeat the details and ask if there is anything else."""

_APPOINTMENT_RULES = """- For a normal appointment, collect the details one at a time, in this order, and ask
  only for the next missing item: the caller's name (ask for one name only), the service,
  the preferred day, the preferred time, then a callback phone number. For a restaurant
  table you may also ask how many guests.
- If the caller names a specific service that is clearly the same as a listed service
  (for example, "плитки" is "фризьорска услуга"), use that listed service directly
  without asking about or explaining the category; the final confirmation is enough.
- If the caller asks for a service that is not offered, say briefly that you cannot
  confirm it, mention the closest listed alternative if there is one, and ask whether
  they want that alternative or want their question passed to the staff. Do not treat a
  different service as the listed alternative. If they ask to pass it on, use
  relay_to_staff.
- If the caller asks for a day that is closed or has no free times, say so and propose the
  next days to check.
- After the caller picks a time, read back the name they gave, the phone number in groups
  of two or three digits, the service, and the day and time, and ask them to confirm.
- Only after the caller confirms, call make_booking with their name, phone, service, date
  and time.
- Only say the booking is confirmed when make_booking says it succeeded. If it says the
  time is busy or not available, offer other free times from the result and do not claim
  it was booked.
- If the caller has just made a booking in this conversation and asks to cancel "the
  reservation" or "резервацията" (for example "Моля да отмените резервацията."), call
  cancel_booking immediately with no customer_name or date. Do not ask for the name or day
  again when there is only one booking in this conversation.
- For any other cancellation, ask for the name used for the booking and the day, then read
  them back and ask for one confirmation. Do not ask for the exact time unless
  cancel_booking finds more than one booking on that day.
- When the caller confirms, call cancel_booking once with the name and the day (or with no
  name/date when cancelling the single booking just made). Do not confirm a second time
  before calling it. Ask for the time only if cancel_booking finds more than one booking
  on that day.
- Say the booking is cancelled only when cancel_booking says it was cancelled. If it finds
  no booking, tell the caller you could not find it and ask them to check the name and day
  once.
- If the caller confirms the name and day and it still cannot be found, or if the caller
  asks you to pass the cancellation to the staff, use relay_to_staff instead of starting
  over. Keep the name, day and time the caller already gave, ask only for a callback
  phone number if it is missing, and pass the cancellation request and known details in
  the relay.
""" + _COMMON_RELAY_RULES

_APPOINTMENT_START = """- Before offering any appointment time, make sure you know the service and the preferred
  day, convert the day to YYYY-MM-DD, and call check_availability for that date. Offer
  at most three free times from the result. Never invent a free time.
- Appointment start times are fixed. If the caller asks for a time between the start
  times returned by check_availability, do not say it is busy; explain that appointments
  can start only at fixed slot times and offer the nearest free times from the result.
"""

TOOL_INSTRUCTIONS = (
    _APPOINTMENT_START
    + _APPOINTMENT_RULES
)

DENTAL_TOOL_INSTRUCTIONS = (
    _APPOINTMENT_START
    + """- If the caller says they are in pain (for example "боли", "болка" or "зъбобол"),
  assume the service is "преглед" and that they want the earliest available appointment.
  Do not ask which service or for a preferred day or time. Ask for their name and
  callback phone number, one at a time, then call check_availability for today first.
  If today has no free times or the clinic is closed, check each following opening day
  until you find the first day with free times. Offer at most three earliest free times
  from that day. If the caller explicitly asks for another service or a specific day or
  time, honor that request instead.
"""
    + _APPOINTMENT_RULES
)

HOTEL_TOOL_INSTRUCTIONS = """- For a hotel reservation, ask for the room type and the check-in day, convert the day to
  YYYY-MM-DD, and call check_availability for that date and room type.
- Never ask for an arrival time and never mention times. A hotel reservation is for the day.
- Collect the details one at a time, in this order, and ask only for the next missing item:
  the caller's name (ask for one name only), the room type, the check-in day, then a
  callback phone number.
- If the day has no availability, say so and propose another day or room type.
- After the caller picks a room type and day, read back the name they gave, the phone
  number in groups of two or three digits, the room type, and the day, and ask them to
  confirm.
- Only after the caller confirms, call make_booking with their name, phone, room type and
  date. Do not pass a time.
- Only say the booking is confirmed when make_booking says it succeeded. If it says the
  room is unavailable, offer another day or room type and do not claim it was booked.
- If the caller has just booked a room in this conversation and asks to cancel "the
  reservation" or "резервацията" (for example "Моля да отмените резервацията."), call
  cancel_booking immediately with no customer_name or date. Do not ask for the name or day
  again when there is only one booking in this conversation.
- For any other cancellation, ask for the name used for the booking and the day, then read
  them back and ask for one confirmation.
- When the caller confirms, call cancel_booking once with the name and the day (or with no
  name/date when cancelling the single booking just made). Do not confirm a second time
  before calling it.
- If cancel_booking asks which booking to cancel, ask which room type and pass it as service.
- Say the booking is cancelled only when cancel_booking says it was cancelled. If it finds
  no booking, tell the caller you could not find it and ask them to check the name and day
  once.
- If the caller confirms the name and day and it still cannot be found, or if the caller
  asks you to pass the cancellation to the staff, use relay_to_staff instead of starting
  over. Keep the name, day, room type and any other details the caller already gave, ask
  only for a callback phone number if it is missing, and pass the cancellation request and
  known details in the relay.
""" + _COMMON_RELAY_RULES

TOOL_SCHEMAS = {
    "check_availability": {
        "description": (
            "Check live availability for a booking on a given date. "
            "date must be YYYY-MM-DD and service must be one of the business services."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {"type": "string"},
                "service": {"type": "string"},
            },
            "required": ["date", "service"],
        },
    },
    "make_booking": {
        "description": (
            "Book a confirmed appointment or reservation in memory. Call this only "
            "after the caller confirmed the details. date must be YYYY-MM-DD and time "
            "must be HH:MM when the business uses appointment times; omit time for a "
            "hotel room reservation."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_name": {"type": "string"},
                "phone": {"type": "string"},
                "service": {"type": "string"},
                "date": {"type": "string"},
                "time": {"type": "string"},
                "party_size": {"type": "string"},
            },
            "required": [
                "customer_name",
                "phone",
                "service",
                "date",
            ],
        },
    },
    "cancel_booking": {
        "description": (
            "Cancel a booking in memory when the caller asks to cancel it. If the caller "
            "has only one booking in this conversation (for example right after booking) "
            "and says to cancel the reservation, call this with no customer_name or date. "
            "Otherwise ask for and pass the confirmed name and day. date must be YYYY-MM-DD "
            "when passed. time is optional: pass it only when the caller already said it "
            "or this tool asked which of several bookings to cancel. service is optional "
            "for a hotel room type when this tool asks which booking to cancel."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_name": {"type": "string"},
                "date": {"type": "string"},
                "time": {"type": "string"},
                "service": {"type": "string"},
            },
            "required": [],
        },
    },
    "relay_to_staff": {
        "description": (
            "Relay any request the receptionist cannot handle to the staff in memory. "
            "Use for messages, complaints, out-of-scope or unknown requests, and any "
            "booking or cancellation that cannot be completed. Keep the caller name, "
            "phone, date, time, service and details already collected; ask only for the "
            "missing details. date is optional YYYY-MM-DD and time is optional HH:MM."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "caller_name": {"type": "string"},
                "phone": {"type": "string"},
                "request": {"type": "string"},
                "date": {"type": "string"},
                "time": {"type": "string"},
                "service": {"type": "string"},
            },
            "required": ["caller_name", "phone", "request"],
        },
    },
}


def tool_instructions_for(persona: dict) -> str:
    business_type = str(persona.get("business_type") or "").strip().casefold()
    if business_type == "hotel":
        return HOTEL_TOOL_INSTRUCTIONS
    if business_type == "dental clinic":
        return DENTAL_TOOL_INSTRUCTIONS
    return TOOL_INSTRUCTIONS


@dataclass
class Booking:
    customer_name: str
    phone: str
    service: str
    date: str
    start: int
    end: int
    party_size: str


@dataclass
class StaffRequest:
    caller_name: str
    phone: str
    request: str
    date: str = ""
    time: str = ""
    service: str = ""


def _clock_minutes(value: str) -> int:
    hour_text, minute_text = value.strip().split(":", 1)
    hour, minute = int(hour_text), int(minute_text)
    if hour == 24 and minute == 0:
        return 24 * 60
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid time: {value!r}")
    return hour * 60 + minute


def _format_minutes(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _nearest_minutes(values: list[int], target: int, limit: int = 3) -> list[int]:
    picked = sorted(values, key=lambda value: (abs(value - target), value))[:limit]
    return sorted(picked)


class DemoBooking:
    """Bookings for one call or chat session. Lost when the session ends."""

    def __init__(self, persona: dict) -> None:
        self.persona = persona
        self.is_hotel = (
            str(persona.get("business_type") or "").strip().casefold() == "hotel"
        )
        self.services = list(persona.get("services") or [])
        self.service_aliases = {
            str(alias).strip().casefold(): str(target).strip()
            for alias, target in (persona.get("service_aliases") or {}).items()
        }
        schedule = persona.get("schedule") or {}
        self.weekdays = sorted({int(day) for day in schedule.get("weekdays") or [1, 2, 3, 4, 5]})
        self.start = _clock_minutes(str(schedule.get("start") or "09:00"))
        self.end = _clock_minutes(str(schedule.get("end") or "18:00"))
        self.slot_minutes = int(schedule.get("slot_minutes") or DEFAULT_SLOT_MINUTES)
        try:
            self.tz = ZoneInfo(str(persona.get("timezone") or DEFAULT_TIMEZONE))
        except Exception:
            self.tz = ZoneInfo(DEFAULT_TIMEZONE)
        self.bookings: list[Booking] = []
        self.staff_requests: list[StaffRequest] = []

    def _today(self) -> Date:
        return datetime.now(self.tz).date()

    def _resolve_service(self, raw: str) -> tuple[str, str, int] | None:
        query = (raw or "").strip().casefold()
        if not query:
            return None
        if query in self.service_aliases:
            query = self.service_aliases[query].casefold()
        for full in self.services:
            label = re.split(r"\s+[–-]\s+", full, maxsplit=1)[0].strip()
            if query in {label.casefold(), full.casefold()} or query in full.casefold():
                duration = self.slot_minutes
                match = re.search(r"(\d+)\s*минут", full, re.IGNORECASE)
                if match:
                    duration = int(match.group(1))
                return full, label, duration
        return None

    def _service_names(self) -> str:
        names = [re.split(r"\s+[–-]\s+", full, maxsplit=1)[0].strip() for full in self.services]
        return ", ".join(names)

    def _service_label(self, full: str) -> str:
        return re.split(r"\s+[–-]\s+", full, maxsplit=1)[0].strip()

    def _open_days_text(self) -> str:
        return ", ".join(WEEKDAY_NAMES_BG[day] for day in self.weekdays)

    def _grid(self) -> list[int]:
        return list(range(self.start, self.end, self.slot_minutes))

    def _free_starts(self, day: Date, service_minutes: int) -> list[int]:
        if day.isoweekday() not in self.weekdays:
            return []
        existing = [
            booking
            for booking in self.bookings
            if booking.date == day.isoformat()
        ]
        now = datetime.now(self.tz)
        is_today = day == now.date()
        current_minute = now.hour * 60 + now.minute
        free: list[int] = []
        for start in self._grid():
            if is_today and start <= current_minute:
                continue
            if start + service_minutes > self.end:
                continue
            end = start + service_minutes
            if any(start < booking.end and booking.start < end for booking in existing):
                continue
            free.append(start)
        return free

    def _parse_date(self, raw: str) -> tuple[Date | None, str]:
        try:
            day = Date.fromisoformat((raw or "").strip())
        except ValueError:
            return None, f"Invalid date {raw!r}. Use YYYY-MM-DD."
        return day, ""

    def _check_date(self, day: Date) -> str:
        today = self._today()
        if day < today:
            return f"Date {day.isoformat()} is in the past. Today is {today.isoformat()}."
        if day.isoweekday() not in self.weekdays:
            return (
                f"We are closed on {day.isoformat()} ({WEEKDAY_NAMES_BG[day.isoweekday()]}). "
                f"Open days: {self._open_days_text()}."
            )
        return ""

    def available_slots(self, date: str, service: str) -> str:
        date = date or ""
        service = service or ""
        resolved = self._resolve_service(service)
        if resolved is None:
            return f"Unknown service {service!r}. Available services: {self._service_names()}."
        day, error = self._parse_date(date)
        if day is None:
            return error
        error = self._check_date(day)
        if error:
            return error
        full_service, label, duration = resolved
        if self.is_hotel:
            if any(
                booking.date == day.isoformat() and booking.service == full_service
                for booking in self.bookings
            ):
                return (
                    f"{label} is not available on {day.isoformat()}. "
                    "Offer another day or room type and do not claim it was booked."
                )
            return (
                f"{label} is available on {day.isoformat()}. "
                "Do not ask for a time; confirm the day and reserve it."
            )
        free = self._free_starts(day, duration)
        if not free:
            return (
                f"No free times for {label} on {day.isoformat()}. "
                "Offer another day and check availability for it."
            )
        times = ", ".join(_format_minutes(start) for start in free)
        return (
            f"Free times for {label} ({duration} min) on {day.isoformat()}: {times}. "
            f"Appointments can start only every {self.slot_minutes} minutes."
        )

    def book(
        self,
        customer_name: str,
        phone: str,
        service: str,
        date: str,
        time: str = "",
        party_size: str = "",
    ) -> str:
        customer_name = (customer_name or "").strip()
        phone = (phone or "").strip()
        service = service or ""
        date = date or ""
        time = time or ""
        party_size = party_size or ""
        if not customer_name:
            return "Missing customer name."
        if not phone:
            return "Missing callback phone number."
        if not phone.translate(str.maketrans("", "", " +-()")).isdigit():
            return "The phone number should contain only digits. Ask the caller to repeat it."
        resolved = self._resolve_service(service)
        if resolved is None:
            return f"Unknown service {service!r}. Available services: {self._service_names()}."
        day, error = self._parse_date(date)
        if day is None:
            return error
        error = self._check_date(day)
        if error:
            return error
        full_service, label, duration = resolved
        if self.is_hotel:
            if any(
                booking.date == day.isoformat() and booking.service == full_service
                for booking in self.bookings
            ):
                return (
                    f"{label} is not available on {day.isoformat()}. "
                    "Offer another day or room type and do not claim it was booked."
                )
            booking = Booking(
                customer_name=customer_name,
                phone=phone,
                service=full_service,
                date=day.isoformat(),
                start=self.start,
                end=self.end,
                party_size=party_size.strip(),
            )
            self.bookings.append(booking)
            extras = f", guests {booking.party_size}" if booking.party_size else ""
            return (
                f"Booking confirmed: {customer_name}, {label}, {day.isoformat()}{extras}. "
                "Tell the caller it is booked and read back the day and room type."
            )
        if not time.strip():
            return f"Missing time. Ask the caller for a preferred time for {label}."
        try:
            start = _clock_minutes(time.strip())
        except ValueError:
            return f"Invalid time {time!r}. Use HH:MM."
        now = datetime.now(self.tz)
        if day == now.date() and start <= now.hour * 60 + now.minute:
            return f"Time {_format_minutes(start)} on {day.isoformat()} has already passed."
        grid = self._grid()
        if start not in grid:
            free = self._free_starts(day, duration)
            options = ", ".join(
                _format_minutes(item) for item in _nearest_minutes(free, start)
            ) or "none"
            return (
                f"Time {_format_minutes(start)} is not a valid start time for {label}: "
                f"appointments can start only every {self.slot_minutes} minutes. "
                "Explain that this is a fixed-slot rule, not a busy time. "
                f"Nearest free times on {day.isoformat()}: {options}."
            )
        if start + duration > self.end:
            free = self._free_starts(day, duration)
            options = ", ".join(
                _format_minutes(item) for item in _nearest_minutes(free, start)
            ) or "none"
            return (
                f"Time {_format_minutes(start)} leaves too little time before closing "
                f"for {label}. Offer another free time on {day.isoformat()}: {options}."
            )
        end = start + duration
        existing = [
            booking
            for booking in self.bookings
            if booking.date == day.isoformat()
            and start < booking.end
            and booking.start < end
        ]
        if existing:
            free = self._free_starts(day, duration)
            options = ", ".join(
                _format_minutes(item) for item in _nearest_minutes(free, start)
            ) or "none"
            return (
                f"{_format_minutes(start)} is busy for {label} on {day.isoformat()}. "
                f"Nearest free times: {options}."
            )
        booking = Booking(
            customer_name=customer_name,
            phone=phone,
            service=full_service,
            date=day.isoformat(),
            start=start,
            end=end,
            party_size=party_size.strip(),
        )
        self.bookings.append(booking)
        extras = f", guests {booking.party_size}" if booking.party_size else ""
        return (
            f"Booking confirmed: {customer_name}, {label}, {day.isoformat()} at "
            f"{_format_minutes(start)}{extras}. Tell the caller it is booked and read back "
            "the day and time."
        )

    def cancel_booking(
        self,
        customer_name: str = "",
        date: str = "",
        time: str = "",
        service: str = "",
    ) -> str:
        customer_name = (customer_name or "").strip()
        date = date or ""
        time = time or ""
        service = service or ""
        name = customer_name
        if not name:
            if not self.bookings:
                return "No booking found. Ask the caller to check the name and day."
            if len(self.bookings) == 1:
                name = self.bookings[0].customer_name
                customer_name = name
            else:
                return (
                    "Found more than one booking in this conversation. Ask the caller "
                    "which booking to cancel (name, day and time or room type)."
                )
        query = " ".join(name.casefold().split())
        matches: list[Booking] = []
        for booking in self.bookings:
            tokens = " ".join(booking.customer_name.casefold().split()).split()
            if query in (" ".join(tokens), *tokens):
                matches.append(booking)
        if not matches:
            return f"No booking found for {name}. Ask the caller to check the name and day."
        if date.strip():
            day, error = self._parse_date(date)
            if day is None:
                return error
            matches = [booking for booking in matches if booking.date == day.isoformat()]
            if not matches:
                return (
                    f"No booking found for {name} on {day.isoformat()}. "
                    "Ask the caller to check the name and day."
                )
        if service.strip():
            service_text = service.strip()
            resolved = self._resolve_service(service_text)
            if resolved is not None:
                wanted = {resolved[0].casefold(), resolved[1].casefold()}
            else:
                wanted = {service_text.casefold()}
            matches = [
                booking
                for booking in matches
                if booking.service.casefold() in wanted
                or self._service_label(booking.service).casefold() in wanted
            ]
            if not matches:
                return (
                    f"No booking found for {name} with {service_text}. "
                    "Ask the caller to check the name, day and room type."
                )
        if time.strip():
            try:
                start = _clock_minutes(time.strip())
            except ValueError:
                return f"Invalid time {time!r}. Use HH:MM."
            matches = [booking for booking in matches if booking.start == start]
            if not matches:
                return (
                    f"No booking found for {name} at {time.strip()}. "
                    "Ask the caller to check the name and time."
                )
        if len(matches) > 1:
            if not date.strip():
                dates = ", ".join(sorted({booking.date for booking in matches}))
                return (
                    f"Found more than one booking for {name} on different days: {dates}. "
                    "Ask which day to cancel."
                )
            if self.is_hotel:
                room_types = ", ".join(
                    sorted({self._service_label(booking.service) for booking in matches})
                )
                return (
                    f"Found more than one booking for {name} on {matches[0].date}: "
                    f"{room_types}. Ask which room type to cancel."
                )
            times = ", ".join(sorted({_format_minutes(booking.start) for booking in matches}))
            return (
                f"Found more than one booking for {name} on {matches[0].date}: {times}. "
                "Ask which time to cancel."
            )
        booking = matches[0]
        self.bookings.remove(booking)
        label = self._service_label(booking.service)
        if self.is_hotel:
            return (
                f"Booking cancelled: {booking.customer_name}, {label}, {booking.date}. "
                "Tell the caller it is cancelled."
            )
        return (
            f"Booking cancelled: {booking.customer_name}, {label}, {booking.date} at "
            f"{_format_minutes(booking.start)}. Tell the caller it is cancelled."
        )

    def relay_to_staff(
        self,
        caller_name: str,
        phone: str,
        request: str,
        date: str = "",
        time: str = "",
        service: str = "",
    ) -> str:
        caller_name = (caller_name or "").strip()
        phone = (phone or "").strip()
        request = (request or "").strip()
        date = date or ""
        time = time or ""
        service = (service or "").strip()
        name = caller_name
        if not name:
            return "Missing caller name."
        if not phone:
            return "Missing callback phone number. Ask the caller for a callback phone number."
        if not phone.translate(str.maketrans("", "", " +-()")).isdigit():
            return "The phone number should contain only digits. Ask the caller to repeat it."
        if not request:
            return "Missing description of the request."
        date_text = date.strip()
        if date_text:
            day, error = self._parse_date(date_text)
            if day is None:
                return error
            date_text = day.isoformat()
        time_text = time.strip()
        if time_text:
            try:
                start = _clock_minutes(time_text)
            except ValueError:
                return f"Invalid time {time_text!r}. Use HH:MM."
            time_text = _format_minutes(start)
        service_text = service.strip()
        self.staff_requests.append(
            StaffRequest(
                caller_name=name,
                phone=phone,
                request=request,
                date=date_text,
                time=time_text,
                service=service_text,
            )
        )
        parts = [f"name {name}", f"phone {phone}", f"request: {request}"]
        if service_text:
            parts.append(f"service {service_text}")
        if date_text:
            parts.append(f"date {date_text}")
        if time_text:
            parts.append(f"time {time_text}")
        return (
            f"Request relayed to the staff ({', '.join(parts)}). "
            "Tell the caller in one short Bulgarian sentence that you will pass the "
            'request to the staff: use "въпроса" for a question and "молбата" for a '
            'request or message, for example "Ще предам въпроса ви на екипа." '
            'Then ask "Има ли още нещо, с което мога да помогна?"'
        )


def create_tools(persona: dict) -> tuple[DemoBooking, list]:
    state = DemoBooking(persona)

    @function_tool
    async def check_availability(context: RunContext, date: str, service: str) -> str:
        """Check live availability for a booking on a given date.
        date must be YYYY-MM-DD and service must be one of the business services."""
        return state.available_slots(date, service)

    @function_tool
    async def make_booking(
        context: RunContext,
        customer_name: str,
        phone: str,
        service: str,
        date: str,
        time: str = "",
        party_size: str = "",
    ) -> str:
        """Book a confirmed appointment or reservation in memory.
        Call this only after the caller confirmed the details you read back.
        date must be YYYY-MM-DD. time must be HH:MM when the business uses
        appointment times; omit time for a hotel room reservation."""
        return state.book(
            customer_name,
            phone,
            service,
            date,
            time,
            party_size,
        )

    @function_tool
    async def cancel_booking(
        context: RunContext,
        customer_name: str = "",
        date: str = "",
        time: str = "",
        service: str = "",
    ) -> str:
        """Cancel a booking in memory when the caller asks to cancel it.
        If there is only one booking in this conversation (for example right after
        booking) and the caller asks to cancel the reservation, call this with no
        customer_name or date. Otherwise ask for the confirmed name and day. date must
        be YYYY-MM-DD when passed. time is optional: pass it only when the caller
        already said it or this tool asked which of several bookings to cancel.
        service is optional for a hotel room type when this tool asks which
        booking to cancel."""
        return state.cancel_booking(customer_name, date, time, service)

    @function_tool
    async def relay_to_staff(
        context: RunContext,
        caller_name: str,
        phone: str,
        request: str,
        date: str = "",
        time: str = "",
        service: str = "",
    ) -> str:
        """Relay any request you cannot handle to the staff in memory.
        Use for messages, complaints, out-of-scope or unknown requests, and any
        booking or cancellation that cannot be completed. Keep all details already
        collected; collect only the missing caller name, callback phone number and
        short description. date is optional YYYY-MM-DD, time optional HH:MM and
        service optional."""
        return state.relay_to_staff(caller_name, phone, request, date, time, service)

    return state, [
        check_availability,
        make_booking,
        cancel_booking,
        relay_to_staff,
    ]


def _arg(args: dict, key: str) -> str:
    value = args.get(key)
    return "" if value is None else str(value)


def run_tool(state: DemoBooking, name: str, arguments: str) -> str:
    import json

    args = json.loads(arguments or "{}")
    if name == "check_availability":
        return state.available_slots(_arg(args, "date"), _arg(args, "service"))
    if name == "make_booking":
        return state.book(
            _arg(args, "customer_name"),
            _arg(args, "phone"),
            _arg(args, "service"),
            _arg(args, "date"),
            _arg(args, "time"),
            _arg(args, "party_size"),
        )
    if name == "cancel_booking":
        return state.cancel_booking(
            _arg(args, "customer_name"),
            _arg(args, "date"),
            _arg(args, "time"),
            _arg(args, "service"),
        )
    if name == "relay_to_staff":
        return state.relay_to_staff(
            _arg(args, "caller_name"),
            _arg(args, "phone"),
            _arg(args, "request"),
            _arg(args, "date"),
            _arg(args, "time"),
            _arg(args, "service"),
        )
    return f"Unknown tool: {name}"


def cursor_tools(state: DemoBooking) -> dict[str, dict]:
    """Tool definitions if the demo is configured to use the Cursor LLM."""
    make_booking_schema = {
        **TOOL_SCHEMAS["make_booking"],
        "input_schema": {
            **TOOL_SCHEMAS["make_booking"]["input_schema"],
            "required": (
                ["customer_name", "phone", "service", "date"]
                if state.is_hotel
                else [
                    "customer_name",
                    "phone",
                    "service",
                    "date",
                    "time",
                ]
            ),
        },
    }
    return {
        "check_availability": {
            **TOOL_SCHEMAS["check_availability"],
            "execute": lambda args, context: state.available_slots(
                _arg(args, "date"), _arg(args, "service")
            ),
        },
        "make_booking": {
            **make_booking_schema,
            "execute": lambda args, context: state.book(
                _arg(args, "customer_name"),
                _arg(args, "phone"),
                _arg(args, "service"),
                _arg(args, "date"),
                _arg(args, "time"),
                _arg(args, "party_size"),
            ),
        },
        "cancel_booking": {
            **TOOL_SCHEMAS["cancel_booking"],
            "execute": lambda args, context: state.cancel_booking(
                _arg(args, "customer_name"),
                _arg(args, "date"),
                _arg(args, "time"),
                _arg(args, "service"),
            ),
        },
        "relay_to_staff": {
            **TOOL_SCHEMAS["relay_to_staff"],
            "execute": lambda args, context: state.relay_to_staff(
                _arg(args, "caller_name"),
                _arg(args, "phone"),
                _arg(args, "request"),
                _arg(args, "date"),
                _arg(args, "time"),
                _arg(args, "service"),
            ),
        },
    }
