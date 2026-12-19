"""Text chat with the dental receptionist. No microphone or speakers needed.

    .\\.venv\\Scripts\\python.exe chat.py

For a spoken conversation on this computer, keep this text chat and run:
    .\\.venv\\Scripts\\python.exe agent.py console

Type a message and press Enter. Type изход to stop.
A confirmed booking in this chat is written to the connected Google Calendar.
"""

from __future__ import annotations

import asyncio
import sys

from livekit.agents.llm import ChatContext

from agent import CLINICS, build_llm
from google_calendar import calendar_configured

CLINIC_ID = "dentist-1"


async def reply_text(llm, chat_ctx: ChatContext) -> str:
    complete = getattr(llm, "complete", None)
    if complete is not None:
        return await complete(chat_ctx)

    pieces: list[str] = []
    async with llm.chat(chat_ctx=chat_ctx) as stream:
        async for chunk in stream:
            if chunk.delta and chunk.delta.content:
                pieces.append(chunk.delta.content)
    return "".join(pieces).strip()


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")

    clinic = CLINICS[CLINIC_ID]
    llm = build_llm(CLINIC_ID, clinic)
    chat_ctx = ChatContext()
    greeting = clinic["greeting"]

    print("Текстов разговор с рецепцията. Напишете изход, за да спрете.")
    if calendar_configured():
        print("Google Calendar е свързан. Потвърден час ще бъде записан там.")
    else:
        print("Google Calendar не е свързан. Ще се записва само заявка.")
    print()
    print(f"Рецепция: {greeting}")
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

            chat_ctx.add_message(role="user", content=text)
            print("Рецепция: ...", flush=True)
            answer = await reply_text(llm, chat_ctx)
            chat_ctx.add_message(role="assistant", content=answer)
            print(f"Рецепция: {answer}")
    finally:
        await llm.aclose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print()
