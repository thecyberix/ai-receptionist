"""Text chat with Avela, the Avela Systems public line. No microphone or speakers needed.

    .\\.venv\\Scripts\\python.exe avela\\chat.py
    .\\.venv\\Scripts\\python.exe avela\\chat.py --email

Uses the same config, facts and instructions as avela/agent.py, without LLM tools.
Type изход to stop, or just say goodbye. With --email, the conversation is sent to EMAIL_TO
after the chat, in the same format as an after-call email; otherwise nothing is sent or stored.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from livekit.agents.llm import ChatContext  # noqa: E402

from avela.instructions import build_instructions  # noqa: E402
from avela.mailer import build_email, send_email  # noqa: E402
from avela.text import has_language_artifact, is_goodbye, sanitize_avela_text  # noqa: E402
from core.bulgarian import FALLBACK_REPLY, strip_foreign_letters, with_bulgarian_reminder  # noqa: E402
from core.receptionist import build_llm, llm_connect_options, load_config  # noqa: E402

load_dotenv(HERE / ".env.local")
logger = logging.getLogger("avela.chat")
TZ = ZoneInfo("Europe/Sofia")
AGENT_NAME = os.getenv("AGENT_NAME", "avela-line")
CHAT_CALLER = "Текстов чат (без номер)"
RETRY_REMINDER = (
    "Your previous draft mixed English/Latin letters into Bulgarian. Write the reply again "
    "in Bulgarian only, using Cyrillic. Do not use English words or Latin letters inside "
    "Bulgarian words. Only brand names, URLs and email addresses may keep Latin letters."
)


async def _stream_reply(llm, chat_ctx: ChatContext) -> str:
    pieces: list[str] = []
    async with llm.chat(
        chat_ctx=with_bulgarian_reminder(chat_ctx),
        tools=[],
        conn_options=llm_connect_options(),
    ) as stream:
        async for chunk in stream:
            if chunk.delta and chunk.delta.content:
                pieces.append(chunk.delta.content)
    answer = strip_foreign_letters("".join(pieces)).strip()
    return answer or FALLBACK_REPLY


async def reply_text(llm, chat_ctx: ChatContext) -> str:
    answer = await _stream_reply(llm, chat_ctx)
    if has_language_artifact(answer):
        logger.warning("mixed-language output detected; retrying once")
        retry_ctx = chat_ctx.copy()
        retry_ctx.add_message(role="system", content=RETRY_REMINDER)
        retry = await _stream_reply(llm, retry_ctx)
        if has_language_artifact(retry):
            logger.warning("mixed-language output persisted; sanitizing")
        answer = retry
    return sanitize_avela_text(answer)


async def send_chat_email(history: list[tuple[str, str]], started: datetime) -> None:
    sender = os.getenv("EMAIL_FROM", "").strip()
    recipient = os.getenv("EMAIL_TO", "").strip()
    host = os.getenv("SMTP_HOST", "").strip()
    missing = [
        name
        for name, value in (("EMAIL_FROM", sender), ("EMAIL_TO", recipient), ("SMTP_HOST", host))
        if not value
    ]
    if missing:
        print(f"Имейлът не е изпратен: липсват {', '.join(missing)} в avela/.env.local.")
        return

    msg = build_email(
        sender=sender,
        recipient=recipient,
        caller=CHAT_CALLER,
        started=started,
        duration_s=int((datetime.now(TZ) - started).total_seconds()),
        transcript=history,
    )
    smtp = {
        "host": host,
        "port": int(os.getenv("SMTP_PORT", "587") or "587"),
        "user": os.getenv("SMTP_USER", ""),
        "password": os.getenv("SMTP_PASSWORD", ""),
        "security": os.getenv("SMTP_SECURITY", "starttls") or "starttls",
    }
    if await asyncio.to_thread(send_email, msg, **smtp):
        print(f"Имейлът е изпратен до {recipient}.")
        return

    unsent = HERE / "unsent"
    unsent.mkdir(exist_ok=True)
    path = unsent / f"{started:%Y%m%d-%H%M%S}-chat.eml"
    path.write_bytes(bytes(msg))
    print(f"Имейлът не можа да бъде изпратен. Записан е в {path}.")


async def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--email",
        action="store_true",
        help="Изпраща разговора по имейл след края (като имейла след телефонно обаждане).",
    )
    args = parser.parse_args(argv)

    config = load_config(HERE / "config.json")
    instructions = build_instructions(config, caller="")
    llm = build_llm(AGENT_NAME, config, instructions=instructions)
    chat_ctx = ChatContext()
    chat_ctx.add_message(role="system", content=instructions)
    greeting = config["greeting"]
    history: list[tuple[str, str]] = [("assistant", greeting)]
    started = datetime.now(TZ)

    print("Текстов разговор с Авела (Авела Системс). Напишете изход, за да спрете.")
    if args.email:
        print("След края разговорът ще бъде изпратен по имейл.")
    print()
    print(f"Авела: {greeting}")
    chat_ctx.add_message(role="assistant", content=greeting)

    try:
        while True:
            try:
                text = input("Вие: ").strip()
            except EOFError:
                print()
                break
            if not text:
                continue
            if text.casefold() in {"изход", "quit", "exit"}:
                break

            user_goodbye = is_goodbye(text)
            chat_ctx.add_message(role="user", content=text)
            history.append(("user", text))
            print("Авела: ...", flush=True)
            answer = await reply_text(llm, chat_ctx)
            if user_goodbye and not is_goodbye(answer):
                answer = f"{answer} {config['goodbye']}".strip()
            chat_ctx.add_message(role="assistant", content=answer)
            history.append(("assistant", answer))
            print(f"Авела: {answer}")
            # Like end_call in prod: the chat ends as soon as Avela says goodbye.
            if is_goodbye(answer):
                break
    except KeyboardInterrupt:
        print()
    finally:
        await llm.aclose()

    if args.email:
        if any(role == "user" for role, _ in history):
            await send_chat_email(history, started)
        else:
            print("Няма съдържание за изпращане по имейл.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print()
