import asyncio
import json
from types import SimpleNamespace as NS

from backend.services.llm.openai_compat import ToolCallAssembler, stream_chat_events


def _frag(index=None, id=None, name=None, args=None):
    fn = NS(name=name, arguments=args)
    return NS(index=index, id=id, function=fn)


def _chunk(content=None, tool_calls=None, finish=None, **extra):
    delta = NS(content=content, tool_calls=tool_calls, model_extra=extra, **extra)
    return NS(choices=[NS(delta=delta, finish_reason=finish)])


class FakeClient:
    """Mimics openai.OpenAI(...).chat.completions.create(stream=True)."""

    def __init__(self, chunks):
        self.kwargs = None
        self._chunks = chunks
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        self.kwargs = kwargs
        return iter(self._chunks)


def _run(client, **kw):
    async def go():
        return [e async for e in stream_chat_events(client, model="m", messages=[], **kw)]
    return asyncio.run(go())


def test_assembler_joins_argument_fragments_per_index():
    a = ToolCallAssembler()
    a.add([_frag(0, "c1", "read_file", '{"pa'), _frag(1, "c2", "now", "{}")])
    a.add([_frag(0, None, None, 'th": "a.txt"}')])
    calls = a.result()
    assert [(c.id, c.name) for c in calls] == [("c1", "read_file"), ("c2", "now")]
    assert json.loads(calls[0].arguments) == {"path": "a.txt"}


def test_assembler_without_index():
    a = ToolCallAssembler()
    a.add([_frag(None, "x", "search", '{"q":')])
    a.add([_frag(None, None, None, '"貓"}')])
    a.add([_frag(None, "y", "now", "{}")])
    calls = a.result()
    assert [c.name for c in calls] == ["search", "now"]
    assert json.loads(calls[0].arguments) == {"q": "貓"}


def test_assembler_generates_missing_ids_and_skips_nameless():
    a = ToolCallAssembler()
    a.add([_frag(0, None, "now", "{}"), _frag(1, None, None, "garbage")])
    calls = a.result()
    assert len(calls) == 1 and calls[0].id


def test_stream_text_only():
    client = FakeClient([_chunk("你"), _chunk("好", finish="stop")])
    events = _run(client)
    assert [(e.kind, e.data) for e in events] == [("text", "你"), ("text", "好"), ("done", "stop")]
    assert "tools" not in client.kwargs


def test_stream_tool_calls_emitted_once_at_end():
    tools = [{"type": "function", "function": {"name": "now", "parameters": {}}}]
    client = FakeClient([
        _chunk(tool_calls=[_frag(0, "c1", "now", "{")]),
        _chunk(tool_calls=[_frag(0, None, None, "}")], finish="tool_calls"),
    ])
    events = _run(client, tools=tools)
    assert [e.kind for e in events] == ["tool_calls", "done"]
    assert events[0].data[0].to_message() == {
        "id": "c1", "type": "function", "function": {"name": "now", "arguments": "{}"}}
    assert events[1].data == "tool_calls"
    assert client.kwargs["tools"] == tools


def test_stream_reasoning_from_either_field_name():
    client = FakeClient([
        _chunk(reasoning_content="先想想"),     # DeepSeek
        _chunk(reasoning="再想想"),             # Ollama
        _chunk("答案", finish="stop"),
    ])
    events = _run(client)
    assert [(e.kind, e.data) for e in events[:3]] == [
        ("reasoning", "先想想"), ("reasoning", "再想想"), ("text", "答案")]


def test_stream_skips_chunks_without_choices():
    client = FakeClient([NS(choices=[]), _chunk("ok", finish="stop")])
    assert [e.kind for e in _run(client)] == ["text", "done"]
