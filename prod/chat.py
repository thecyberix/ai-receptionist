"""Text chat with the production dental receptionist. No microphone or speakers needed.

    .\\.venv\\Scripts\\python.exe prod\\chat.py

For a spoken conversation on this computer, run:
    .\\.venv\\Scripts\\python.exe prod\\agent.py console

Type a message and press Enter. Type изход to stop.
A confirmed booking in this chat is written to the connected Google Calendar.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from livekit.agents.llm import ChatContext, FunctionCall, FunctionCallOutput  # noqa: E402

from core.bulgarian import strip_foreign_letters, with_bulgarian_reminder  # noqa: E402
from core.receptionist import llm_connect_options  # noqa: E402
from prod.agent import (  # noqa: E402
    CLINICS,
    REQUESTS_FILE,
    build_instructions,
    build_llm,
    build_receptionist,
)
from prod.dentist_email import CALLBACKS_FILE, send_callback_email  # noqa: E402
from prod.google_calendar import (  # noqa: E402
    available_slots as list_available_slots,
    book_appointment as create_booking,
    calendar_configured,
    cancel_appointment as remove_booking,
)
from prod.storage import save_appointment_request  # noqa: E402

CLINIC_ID = "dentist-1"


async def run_chat_tool(clinic_id: str, clinic: dict, name: str, arguments: str) -> str:
    args = json.loads(arguments or "{}")
    if name == "end_call":
        return "The conversation is over. Say one short polite goodbye in Bulgarian, exactly once."
    if name == "available_slots":
        return await asyncio.to_thread(
            list_available_slots,
            clinic,
            str(args.get("date", "")),
            str(args.get("service", "")),
        )
    if name == "book_appointment":
        return await asyncio.to_thread(
            create_booking,
            clinic_id,
            clinic,
            REQUESTS_FILE,
            str(args.get("patient_name", "")),
            str(args.get("phone", "")),
            str(args.get("reason", "")),
            str(args.get("service", "")),
            str(args.get("date", "")),
            str(args.get("time", "")),
        )
    if name == "cancel_appointment":
        return await asyncio.to_thread(
            remove_booking,
            clinic_id,
            clinic,
            REQUESTS_FILE,
            str(args.get("patient_name", "")),
            str(args.get("phone", "")),
            str(args.get("date", "")),
            str(args.get("time", "")),
        )
    if name == "save_request":
        return save_appointment_request(
            clinic_id,
            REQUESTS_FILE,
            str(args.get("patient_name", "")),
            str(args.get("phone", "")),
            str(args.get("reason", "")),
            str(args.get("preferred_time", "")),
        )
    if name == "notify_dentist":
        return await asyncio.to_thread(
            send_callback_email,
            clinic_id,
            clinic,
            CALLBACKS_FILE,
            str(args.get("caller_name", "")),
            str(args.get("phone", "")),
            str(args.get("details", "")),
            str(args.get("preferred_time", "")),
        )
    return f"Unknown tool: {name}"


async def reply_text(
    llm, chat_ctx: ChatContext, clinic_id: str, clinic: dict, tools
) -> tuple[str, bool]:
    complete = getattr(llm, "complete", None)
    if complete is not None:
        return strip_foreign_letters(await complete(chat_ctx)), False

    ended = False
    for _ in range(6):
        pieces: list[str] = []
        tool_calls = []
        async with llm.chat(
            chat_ctx=with_bulgarian_reminder(chat_ctx),
            tools=tools,
            conn_options=llm_connect_options(),
        ) as stream:
            async for chunk in stream:
                if not chunk.delta:
                    continue
                if chunk.delta.content:
                    pieces.append(chunk.delta.content)
                tool_calls.extend(chunk.delta.tool_calls)
        if not tool_calls:
            return strip_foreign_letters("".join(pieces)).strip(), ended
        for call in tool_calls:
            if call.name == "end_call":
                ended = True
            chat_ctx.insert(
                FunctionCall(call_id=call.call_id, name=call.name, arguments=call.arguments)
            )
            try:
                output = await run_chat_tool(clinic_id, clinic, call.name, call.arguments)
                is_error = False
            except Exception as exc:
                output = str(exc)
                is_error = True
            chat_ctx.insert(
                FunctionCallOutput(
                    call_id=call.call_id,
                    name=call.name,
                    output=output,
                    is_error=is_error,
                )
            )
    return "Извинете, моля повторете. С какво мога да ви помогна?", ended


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")

    clinic = CLINICS[CLINIC_ID]
    llm = build_llm(CLINIC_ID, clinic)
    receptionist = build_receptionist(CLINIC_ID, clinic, can_end_call=True)
    tools = receptionist.tools
    chat_ctx = ChatContext()
    chat_ctx.add_message(
        role="system",
        content=build_instructions(clinic, can_end_call=True),
    )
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
            answer, ended = await reply_text(llm, chat_ctx, CLINIC_ID, clinic, tools)
            chat_ctx.add_message(role="assistant", content=answer)
            print(f"Рецепция: {answer}")
            if ended:
                break
    finally:
        await llm.aclose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print()
