"""Streaming chat with tool calling for any OpenAI-compatible endpoint.

Ollama (``/v1``) and hosted APIs (DeepSeek, OpenAI, …) share the same wire
format, so both providers use this one implementation. The stream is turned
into a small set of provider-neutral events for the agent loop:

    StreamEvent("text", "...")          a piece of the visible answer
    StreamEvent("reasoning", "...")     a piece of the model's thinking, if exposed
    StreamEvent("tool_calls", [ToolCall, ...])  emitted once, after the stream ends
    StreamEvent("done", "stop" | "tool_calls" | "length" | ...)

Tool-call arguments arrive as JSON fragments spread over many chunks (keyed by
``index``); they are concatenated here and only parsed by the caller, so a
model that emits broken JSON produces a readable error instead of a crash.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

# Sentinel so a blocking iterator drained in a thread can signal "no more".
_STREAM_DONE = object()


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str = ""          # raw JSON text, exactly as the model produced it

    def to_message(self) -> dict:
        """The OpenAI ``tool_calls`` entry for an assistant message."""
        return {"id": self.id, "type": "function",
                "function": {"name": self.name, "arguments": self.arguments}}


@dataclass
class StreamEvent:
    kind: str                    # "text" | "reasoning" | "tool_calls" | "done"
    data: Any = None


@dataclass
class _Partial:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


def _reasoning_of(delta) -> str:
    """Thinking text, if the server exposes it (field name differs by vendor)."""
    for key in ("reasoning_content", "reasoning"):   # DeepSeek / Ollama
        value = getattr(delta, key, None)
        if value is None:
            extra = getattr(delta, "model_extra", None) or {}
            value = extra.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


class ToolCallAssembler:
    """Accumulates streamed ``delta.tool_calls`` fragments into whole calls."""

    def __init__(self) -> None:
        self._parts: dict[int, _Partial] = {}

    def add(self, fragments) -> None:
        for frag in fragments or []:
            index = getattr(frag, "index", None)
            if index is None:
                # Some servers omit the index: a fragment with an id starts a new
                # call, anything else continues the latest one.
                starts_new = bool(getattr(frag, "id", None)) or not self._parts
                index = len(self._parts) if starts_new else max(self._parts)
            part = self._parts.setdefault(index, _Partial())
            if getattr(frag, "id", None):
                part.id = frag.id
            fn = getattr(frag, "function", None)
            if fn is not None:
                if getattr(fn, "name", None):
                    part.name = fn.name
                if getattr(fn, "arguments", None):
                    part.arguments.append(fn.arguments)

    def result(self) -> list[ToolCall]:
        calls = []
        for i, (index, part) in enumerate(sorted(self._parts.items())):
            if not part.name:
                continue
            calls.append(ToolCall(id=part.id or f"call_{index}_{i}", name=part.name,
                                  arguments="".join(part.arguments)))
        return calls


async def stream_chat_events(client, *, model: str, messages: list, tools: list | None = None,
                             temperature: float | None = None, extra: dict | None = None):
    """Async generator of StreamEvent for one model call."""
    kwargs: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
    if tools:
        kwargs["tools"] = tools
    if temperature is not None:
        kwargs["temperature"] = temperature
    if extra:
        kwargs["extra_body"] = extra

    stream = await asyncio.to_thread(client.chat.completions.create, **kwargs)

    def _next():
        try:
            return next(stream)
        except StopIteration:
            return _STREAM_DONE

    assembler = ToolCallAssembler()
    finish_reason = None
    try:
        while True:
            chunk = await asyncio.to_thread(_next)
            if chunk is _STREAM_DONE:
                break
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if delta is not None:
                thought = _reasoning_of(delta)
                if thought:
                    yield StreamEvent("reasoning", thought)
                if delta.content:
                    yield StreamEvent("text", delta.content)
                if getattr(delta, "tool_calls", None):
                    assembler.add(delta.tool_calls)
            if choice.finish_reason:
                finish_reason = choice.finish_reason
    finally:
        close = getattr(stream, "close", None)
        if close:                       # stop the HTTP stream if the caller bailed out
            try:
                close()
            except Exception:
                pass

    calls = assembler.result()
    if calls:
        yield StreamEvent("tool_calls", calls)
    yield StreamEvent("done", finish_reason or ("tool_calls" if calls else "stop"))
