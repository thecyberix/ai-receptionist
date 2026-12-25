"""Email the dentist caller details when the receptionist cannot resolve a call."""

from __future__ import annotations

import json
import logging
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
CALLBACKS_FILE = HERE / "callbacks.jsonl"
SMTP_TIMEOUT_SECONDS = 15


def _email_settings(clinic: dict) -> tuple[list[str], str, int, str, str, str] | None:
    load_dotenv(HERE / ".env.local")
    load_dotenv(HERE / ".env")
    recipients = [
        address.strip()
        for address in (
            os.getenv("DOCTOR_EMAIL") or str(clinic.get("doctor_email") or "")
        ).split(",")
        if address.strip()
    ]
    host = os.getenv("SMTP_HOST", "").strip()
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    sender = os.getenv("SMTP_FROM", "").strip() or username
    try:
        port = int(os.getenv("SMTP_PORT", "587") or "587")
    except ValueError:
        return None
    if not recipients or not host or not sender or port <= 0:
        return None
    if bool(username) != bool(password):
        return None
    return recipients, host, port, username, password, sender


def _deliver(message: EmailMessage, settings: tuple[list[str], str, int, str, str, str]) -> None:
    _, host, port, username, password, _ = settings
    server: smtplib.SMTP | None = None
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(
                host, port, timeout=SMTP_TIMEOUT_SECONDS, context=ssl.create_default_context()
            )
        else:
            server = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_SECONDS)
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        if username and password:
            server.login(username, password)
        server.send_message(message)
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass


def send_callback_email(
    clinic_id: str,
    clinic: dict,
    callbacks_file: Path,
    caller_name: str,
    phone: str,
    details: str,
    preferred_time: str = "",
) -> str:
    name = " ".join(caller_name.split())
    phone_clean = " ".join(phone.split())
    details_clean = details.strip()
    preferred_clean = preferred_time.strip()
    if not name:
        return "Caller name is required before notifying the dentist."
    if not phone_clean:
        return "The caller's callback phone number is required before notifying the dentist."
    if not details_clean:
        return "A short description of the caller's situation is required before notifying the dentist."

    try:
        timezone = ZoneInfo(str(clinic.get("timezone") or "Europe/Sofia"))
    except Exception:
        timezone = ZoneInfo("Europe/Sofia")
    now = datetime.now(timezone)
    record = {
        "time": now.isoformat(),
        "clinic_id": clinic_id,
        "caller_name": name,
        "phone": phone_clean,
        "details": details_clean,
        "preferred_time": preferred_clean,
        "emailed": False,
        "error": None,
    }

    settings = _email_settings(clinic)
    if settings is None:
        record["error"] = "DOCTOR_EMAIL or SMTP settings are missing"
        result = (
            "The email to the dentist is not configured, so no email was sent. "
            "The callback details were saved. Tell the caller the clinic will contact them."
        )
        logger.error("dentist callback email is not configured", extra={"clinic_id": clinic_id})
    else:
        recipients, _, _, _, _, sender = settings
        lines = [
            f"Дентален кабинет: {clinic.get('name', '')}",
            f"Лекар: {clinic.get('doctor', '')}",
            "",
            "Обаждане за връщане",
            f"Име на обаждащия се: {name}",
            f"Телефон за връзка: {phone_clean}",
            f"Причина/ситуация: {details_clean}",
        ]
        if preferred_clean:
            lines.append(f"Желано време за връзка: {preferred_clean}")
        lines.extend(
            [
                "",
                f"Час на запитване: {now.strftime('%Y-%m-%d %H:%M %Z')}",
                "Асистентът не успя да реши случая по начин, приет от обаждащия се.",
            ]
        )
        message = EmailMessage()
        message["Subject"] = f"Обаждане за връщане – {clinic.get('name', 'клиниката')}"
        message["From"] = sender
        message["To"] = ", ".join(recipients)
        message.set_content("\n".join(lines) + "\n", charset="utf-8")
        try:
            _deliver(message, settings)
            record["emailed"] = True
            result = (
                "Email sent to the dentist. Tell the caller the dentist or clinic staff "
                "will call them back. Do not promise an exact time."
            )
            logger.info("dentist callback email sent", extra={"clinic_id": clinic_id})
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            result = (
                "The email to the dentist could not be sent, but the callback details were saved. "
                "Apologize and tell the caller the clinic will contact them."
            )
            logger.exception("failed to email the dentist", extra={"clinic_id": clinic_id})

    try:
        callbacks_file.parent.mkdir(parents=True, exist_ok=True)
        with callbacks_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("failed to save dentist callback", extra={"clinic_id": clinic_id})

    return result
