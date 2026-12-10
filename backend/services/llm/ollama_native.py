"""Tool-calling stream over Ollama's native /api/chat.

Why not the OpenAI-compatible endpoint used elsewhere: it ignores per-request
options, so the context window stays at Ollama's default (4096 tokens) unless
the server is configured globally — and when the Ollama desktop app is already
running, start.bat can't set that. With tool results (files, web pages) in the
conversation, 4096 tokens silently truncates the prompt. The native API takes
``num_ctx`` and ``think`` per request.

Produces the same StreamEvent sequence as ``openai_compat.stream_chat_events``,
and accepts OpenAI-format messages (converted here), so the agent loop doesn't
care which backend it talks to.
"""

from __future__ import annotations

import json
import uuid

from backend.services.llm.openai_compat import StreamEvent, ToolCall


def to_native_messages(messages: list[dict]) -> list[dict]:
    """OpenAI chat messages → Ollama native messages."""
    out: list[dict] = []
    names: dict[str, str] = {}               # tool_call_id → tool name
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = c.get("function", {})
                names[c.get("id", "")] = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                calls.append({"function": {"name": fn.get("name", ""), "arguments": args}})
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        elif role == "tool":
            out.append({"role": "tool", "content": m.get("content") or "",
                        "tool_name": names.get(m.get("tool_call_id", ""), "")})
        else:
            out.append({"role": role, "content": m.get("content") or ""})
    return out


async def stream_native_events(client, *, model: str, messages: list, tools: list | None = None,
                               temperature: float | None = None, num_ctx: int | None = None,
                               think: bool | None = None):
    """Async generator of StreamEvent from ``ollama.AsyncClient.chat``."""
    options: dict = {}
    if temperature is not None:
        options["temperature"] = temperature
    if num_ctx:
        options["num_ctx"] = num_ctx
    kwargs: dict = {"model": model, "messages": to_native_messages(messages),
                    "stream": True, "options": options}
    if tools:
        kwargs["tools"] = tools
    if think is not None:
        kwargs["think"] = think

    calls: list[ToolCall] = []
    done_reason = None
    stream = await client.chat(**kwargs)
    async for part in stream:
        msg = part.message
        if getattr(msg, "thinking", None):
            yield StreamEvent("reasoning", msg.thinking)
        if msg.content:
            yield StreamEvent("text", msg.content)
        for tc in msg.tool_calls or []:
            args = tc.function.arguments
            calls.append(ToolCall(
                # Ollama doesn't send ids; make them unique across rounds so the
                # UI and the confirmation flow can't mix up two calls.
                id=f"call_{uuid.uuid4().hex[:12]}",
                name=tc.function.name,
                arguments=args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False),
            ))
        if part.done:
            done_reason = part.done_reason

    if calls:
        yield StreamEvent("tool_calls", calls)
        yield StreamEvent("done", "tool_calls")
    else:
        yield StreamEvent("done", done_reason or "stop")
