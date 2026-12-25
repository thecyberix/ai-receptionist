"""Builds and sends the after-call email. Standard library only."""

import logging
import smtplib
import ssl
import time
from datetime import datetime
from email.message import EmailMessage

logger = logging.getLogger("avela.mailer")


def build_email(
    *,
    sender: str,
    recipient: str,
    caller: str,
    started: datetime,
    duration_s: int,
    transcript: list[tuple[str, str]],  # (role, text); role is "user" or "assistant"
) -> EmailMessage:
    number = caller or "скрит номер"
    minutes, seconds = divmod(duration_s, 60)
    lines = [
        f"Номер: {number}",
        f"Начало: {started:%d.%m.%Y %H:%M:%S}",
        f"Продължителност: {minutes} мин {seconds} сек",
        "",
    ]
    if not any(role == "user" for role, _ in transcript):
        lines += ["Обаждащият се не е казал нищо.", ""]
    lines.append("Разговор:")
    lines += [f"{'Обаждащ се' if role == 'user' else 'Авела'}: {text}" for role, text in transcript]
    lines += ["", "Транскрипцията е автоматична: проверете имената и номерата."]

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = f"Обаждане от {number}, {started:%d.%m %H:%M}"
    msg.set_content("\n".join(lines))
    return msg


def send_email(
    msg: EmailMessage,
    *,
    host: str,
    port: int,
    user: str = "",
    password: str = "",
    security: str = "starttls",  # "starttls", "ssl", or "none" (local testing only)
    attempts: int = 3,
) -> bool:
    context = ssl.create_default_context()
    for attempt in range(1, attempts + 1):
        try:
            if security == "ssl":
                smtp = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
            else:
                smtp = smtplib.SMTP(host, port, timeout=15)
            with smtp:
                if security == "starttls":
                    smtp.starttls(context=context)
                if user:
                    smtp.login(user, password)
                smtp.send_message(msg)
            return True
        except (smtplib.SMTPException, OSError) as err:
            logger.warning("email attempt %d failed: %s", attempt, type(err).__name__)
            if attempt < attempts:
                time.sleep(2 * attempt)
    return False
