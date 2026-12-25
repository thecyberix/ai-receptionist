"""LiveKit LLM adapter that talks to Cursor through cursor-sdk.

This follows the youtube-stories pattern: launch a local SDK bridge, create an
agent with model claude-sonnet-5-5, and send each turn with agent.send.
Cursor is an agent runtime, not a chat-completions API.
"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Any

from livekit.agents import APIConnectionError, llm
from livekit.agents.llm import ChatChunk, ChatContext, ChoiceDelta
from livekit.agents.types import (
    DEFAULT_API_CONNECT_OPTIONS,
    NOT_GIVEN,
    APIConnectOptions,
    NotGivenOr,
)

from core.bulgarian import FALLBACK_REPLY, BULGARIAN_REPLY_REMINDER, is_bulgarian_speech

logger = logging.getLogger("receptionist")

HERE = Path(__file__).parent
DEFAULT_MODEL = "claude-sonnet-5-5"


def _message_text(item: Any) -> str:
    text = getattr(item, "raw_text_content", None) or getattr(item, "text_content", None)
    return (text or "").strip()


def latest_user_text(chat_ctx: ChatContext) -> str:
    for item in reversed(list(chat_ctx.items)):
        if getattr(item, "type", None) == "message" and getattr(item, "role", None) == "user":
            text = _message_text(item)
            if text:
                return text
    return ""


RECEPTIONIST_RULES = (
    "You are on a live phone call. Always reply in Bulgarian. This is a hard rule: "
    "use Bulgarian even if the caller speaks another language. "
    "Ask one question in each turn, then wait for the answer. "
    "No markdown, lists, or stage directions. Follow the clinic instructions "
    "for whether to book the appointment or only save a request."
)


def transcript_prompt(chat_ctx: ChatContext, instructions: str = "") -> str:
    lines: list[str] = []
    for item in chat_ctx.items:
        item_type = getattr(item, "type", None)
        if item_type == "message":
            role = getattr(item, "role", "")
            if role in ("system", "developer"):
                continue
            text = _message_text(item)
            if text:
                speaker = "Caller" if role == "user" else "Receptionist"
                lines.append(f"{speaker}: {text}")
        elif item_type == "function_call_output":
            output = getattr(item, "output", "") or ""
            lines.append(f"Tool result: {output}")
    latest = latest_user_text(chat_ctx)
    history = "\n".join(lines) if lines else "(no prior turns)"
    clinic_block = f"{instructions.strip()}\n\n" if instructions.strip() else ""
    return (
        f"{clinic_block}"
        f"{RECEPTIONIST_RULES}\n\n"
        "Continue this phone call. Reply only as the receptionist, always in Bulgarian, "
        "with the next spoken sentence or two. Do not mention tools, files, or that "
        "you are a Cursor agent.\n\n"
        f"Conversation so far:\n{history}\n\n"
        f"Latest caller turn:\n{latest or '(the call just connected; greet the caller)'}\n\n"
        f"{BULGARIAN_REPLY_REMINDER}"
    )


class CursorLLM(llm.LLM):
    def __init__(
        self,
        *,
        clinic_id: str,
        clinic: dict,
        instructions: str,
        custom_tools: dict[str, dict[str, Any]] | None = None,
        api_key: str | None = None,
        model: str | None = None,
        workspace: Path | None = None,
        store_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self._clinic_id = clinic_id
        self._clinic = clinic
        self._instructions = instructions
        self._custom_tools = custom_tools or {}
        self._api_key = api_key if api_key is not None else os.getenv("CURSOR_API_KEY")
        self._model = model or os.getenv("CURSOR_MODEL", DEFAULT_MODEL)
        self._workspace = workspace or HERE.parent
        self._store_dir = store_dir or (self._workspace / ".cursor-agent-store")
        self._client = None
        self._agent = None
        self._turns_sent = 0

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return "cursor"

    def chat(
        self,
        *,
        chat_ctx: ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
        tool_choice: NotGivenOr[llm.ToolChoice] = NOT_GIVEN,
        extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN,
    ) -> llm.LLMStream:
        return CursorLLMStream(
            self,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )

    async def _ensure_agent(self) -> Any:
        if self._agent is not None:
            return self._agent
        if not self._api_key:
            raise APIConnectionError(
                "CURSOR_API_KEY is required for the Cursor LLM",
                retryable=False,
            )

        from cursor_sdk import AgentOptions, CustomTool, LocalAgentOptions
        from cursor_sdk.asyncio import AsyncAgent, AsyncClient

        self._store_dir.mkdir(parents=True, exist_ok=True)
        custom_tools = {
            name: CustomTool(
                description=str(spec["description"]),
                input_schema=spec.get(
                    "input_schema",
                    {"type": "object", "properties": {}},
                ),
                execute=spec["execute"],
            )
            for name, spec in self._custom_tools.items()
        }
        local_kwargs: dict[str, Any] = {
            "cwd": str(self._workspace),
            "store": {"type": "jsonl", "root_dir": str(self._store_dir.resolve())},
        }
        if custom_tools:
            local_kwargs["custom_tools"] = custom_tools

        self._client = await AsyncClient.launch_bridge(workspace=str(self._workspace))
        self._agent = await AsyncAgent.create(
            AgentOptions(
                api_key=self._api_key,
                model=self._model,
                local=LocalAgentOptions(**local_kwargs),
            ),
            client=self._client,
        )
        return self._agent

    async def _complete_prompt(self, prompt: str) -> str:
        from cursor_sdk import SDKAssistantMessage, TextBlock

        agent = await self._ensure_agent()
        run = await agent.send(prompt)
        self._turns_sent += 1

        pieces: list[str] = []
        async for message in run.messages():
            if isinstance(message, SDKAssistantMessage):
                for block in message.message.content:
                    if isinstance(block, TextBlock) and block.text:
                        pieces.append(block.text)
        await run.wait()
        text = "".join(pieces).strip()
        if not text:
            text = (await run.text()).strip()
        return text

    async def complete(self, chat_ctx: ChatContext) -> str:
        text = await self._complete_prompt(transcript_prompt(chat_ctx, self._instructions))
        if is_bulgarian_speech(text):
            return text

        logger.warning("receptionist reply was not Bulgarian; asking again")
        retry = await self._complete_prompt(
            "The previous receptionist reply was not used. "
            "Reply again in Bulgarian only, in one or two short spoken sentences. "
            "Do not use Russian, English, or any other language.\n\n"
            f"Rejected reply:\n{text or '(empty)'}"
        )
        if is_bulgarian_speech(retry):
            return retry

        logger.warning("receptionist reply stayed outside Bulgarian; using the fallback")
        return FALLBACK_REPLY

    async def aclose(self) -> None:
        if self._agent is not None:
            close = getattr(self._agent, "close", None)
            if close is not None:
                result = close()
                if hasattr(result, "__await__"):
                    await result
            self._agent = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        await super().aclose()


class CursorLLMStream(llm.LLMStream):
    async def _run(self) -> None:
        assert isinstance(self._llm, CursorLLM)
        try:
            text = await self._llm.complete(self._chat_ctx)
        except APIConnectionError:
            raise
        except Exception as exc:
            raise APIConnectionError(f"Cursor LLM failed: {exc}", retryable=False) from exc

        self._event_ch.send_nowait(
            ChatChunk(
                id=str(uuid.uuid4()),
                delta=ChoiceDelta(role="assistant", content=text),
            )
        )
