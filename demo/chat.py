"""Text chat with the demo receptionist. No microphone or speakers needed.

    .\\.venv\\Scripts\\python.exe demo/chat.py
    .\\.venv\\Scripts\\python.exe demo/chat.py demo-hotel

Uses DEFAULT_PERSONA from demo/.env.local when no persona argument is given
(falling back to demo-dental). Type изход to stop, or just say goodbye.
Bookings, cancellations and staff relays are kept in memory for this conversation only
and are not stored or sent anywhere.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from livekit.agents.llm import ChatContext, FunctionCall, FunctionCallOutput  # noqa: E402

from core.bulgarian import (  # noqa: E402
    FALLBACK_REPLY,
    strip_foreign_letters,
    with_bulgarian_reminder,
)
from core.receptionist import (  # noqa: E402
    build_instructions,
    build_llm,
    llm_connect_options,
)
from demo.booking import (  # noqa: E402
    create_tools,
    cursor_tools,
    run_tool,
    tool_instructions_for,
)
from demo.config import CHAT_RULES, DEMO_RULES, PERSONAS, is_goodbye  # noqa: E402


async def reply_text(llm, chat_ctx: ChatContext, state, tools) -> str:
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
            answer = "".join(pieces)
            cleaned = strip_foreign_letters(answer).strip()
            return cleaned or FALLBACK_REPLY
        for call in tool_calls:
            chat_ctx.insert(
                FunctionCall(call_id=call.call_id, name=call.name, arguments=call.arguments)
            )
            try:
                output = run_tool(state, call.name, call.arguments)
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
    return FALLBACK_REPLY


def select_persona(argv: list[str]) -> tuple[str, dict]:
    if len(argv) > 1 and not argv[1].startswith("-"):
        persona_id = argv[1].strip()
    else:
        persona_id = os.getenv("DEFAULT_PERSONA", "").strip() or "demo-dental"
    if persona_id not in PERSONAS:
        choices = ", ".join(PERSONAS)
        raise SystemExit(f"Unknown persona {persona_id!r}. Choose one of: {choices}")
    return persona_id, PERSONAS[persona_id]


async def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")

    persona_id, persona = select_persona(sys.argv if argv is None else argv)
    state, tools = create_tools(persona)
    instructions = build_instructions(
        persona,
        can_save=False,
        tool_instructions=tool_instructions_for(persona),
        extra_rules=DEMO_RULES + CHAT_RULES,
    )
    llm = build_llm(
        persona_id,
        persona,
        instructions=instructions,
        custom_tools=cursor_tools(state),
        workspace=HERE,
    )
    chat_ctx = ChatContext()
    chat_ctx.add_message(role="system", content=instructions)
    greeting = persona["greeting"]

    print(f"Текстов разговор с рецепцията: {persona['name']}. Напишете изход, за да спрете.")
    print()
    print(f"Рецепция: {greeting}")
    chat_ctx.add_message(role="assistant", content=greeting)

    last_assistant_goodbye = False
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
            if user_goodbye and last_assistant_goodbye:
                break

            chat_ctx.add_message(role="user", content=text)
            print("Рецепция: ...", flush=True)
            answer = await reply_text(llm, chat_ctx, state, tools)
            if user_goodbye and not is_goodbye(answer):
                answer = f"{answer} {persona['goodbye']}".strip()
            last_assistant_goodbye = is_goodbye(answer)
            chat_ctx.add_message(role="assistant", content=answer)
            print(f"Рецепция: {answer}")
            if user_goodbye and last_assistant_goodbye:
                break
    finally:
        await llm.aclose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print()
