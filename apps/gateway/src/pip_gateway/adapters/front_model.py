"""The fast front model (ADR-005): streams a reply and any `ask_pip` calls.

Talks the OpenAI-compatible chat API that OpenRouter serves. A direct
Anthropic client can replace `OpenRouterFrontModel` behind the same
`FrontModel` interface.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

import httpx

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"


@dataclass(frozen=True)
class TextChunk:
    text: str


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class FrontDone:
    cost_usd: float | None = None
    served_by: str | None = None


FrontEvent = TextChunk | ToolCall | FrontDone


class FrontModelError(Exception):
    pass


class FrontModel(Protocol):
    name: str

    def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[FrontEvent]: ...

    async def close(self) -> None: ...


@dataclass
class _PendingCall:
    call_id: str = ""
    name: str = ""
    arguments: str = ""


@dataclass
class OpenRouterFrontModel:
    api_key: str
    model: str = DEFAULT_MODEL
    max_tokens: int = 300
    timeout_s: float = 20.0
    http: httpx.AsyncClient | None = None
    name: str = field(init=False, default="openrouter")

    def __post_init__(self) -> None:
        if self.http is None:
            self.http = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_s, read=self.timeout_s))

    async def close(self) -> None:
        await self.http.aclose()

    async def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[FrontEvent]:
        body = {
            "model": self.model,
            "stream": True,
            "max_tokens": self.max_tokens,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "reasoning": {"enabled": False},  # measured fastest with thinking off (front-model spike)
            "usage": {"include": True},
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        calls: dict[int, _PendingCall] = {}
        cost, served_by = None, None
        try:
            async with self.http.stream("POST", OPENROUTER_URL, json=body, headers=headers) as resp:
                if resp.status_code != 200:
                    detail = (await resp.aread())[:300].decode("utf-8", "replace")
                    raise FrontModelError(f"http_{resp.status_code}: {detail}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:") or line.strip() == "data: [DONE]":
                        continue
                    try:
                        chunk = json.loads(line[5:])
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        raise FrontModelError(str(chunk["error"])[:300])
                    served_by = chunk.get("provider", served_by)
                    if chunk.get("usage"):
                        cost = chunk["usage"].get("cost", cost)
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            yield TextChunk(delta["content"])
                        for c in delta.get("tool_calls") or []:
                            pending = calls.setdefault(c.get("index", 0), _PendingCall())
                            pending.call_id = c.get("id") or pending.call_id
                            fn = c.get("function") or {}
                            pending.name = fn.get("name") or pending.name
                            pending.arguments += fn.get("arguments") or ""
        except httpx.HTTPError as exc:
            raise FrontModelError(f"{type(exc).__name__}: {exc}") from exc
        for index in sorted(calls):
            pending = calls[index]
            try:
                arguments = json.loads(pending.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            yield ToolCall(call_id=pending.call_id or f"call_{index}", name=pending.name, arguments=arguments)
        yield FrontDone(cost_usd=cost, served_by=served_by)
