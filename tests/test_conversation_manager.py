import asyncio

import pytest

from backend.conversation_manager import ConversationManager


class _Queue:
    def __init__(self):
        self.cancelled = False

    def cancel_all(self):
        self.cancelled = True


def _make(run_turn):
    emitted = []

    async def emit(msg):
        emitted.append(msg)

    return ConversationManager(state=None, memory=None, emit=emit, run_turn=run_turn), emitted


@pytest.mark.asyncio
async def test_user_text_runs_a_turn():
    seen = {}

    async def run_turn(text, emit, register_queue):
        seen["text"] = text
        await emit({"type": "reply_chunk", "text": "回覆"})

    mgr, emitted = _make(run_turn)
    await mgr.handle_user_text("早安")
    await mgr._task  # let the turn finish
    assert seen["text"] == "早安"
    assert {"type": "reply_chunk", "text": "回覆"} in emitted


@pytest.mark.asyncio
async def test_blank_text_ignored():
    ran = {"value": False}

    async def run_turn(text, emit, register_queue):
        ran["value"] = True

    mgr, _ = _make(run_turn)
    await mgr.handle_user_text("   ")
    assert mgr._task is None
    assert ran["value"] is False


@pytest.mark.asyncio
async def test_interrupt_cancels_and_emits_stopped():
    q = _Queue()

    async def slow_turn(text, emit, register_queue):
        register_queue(q)
        await asyncio.sleep(5)

    mgr, emitted = _make(slow_turn)
    await mgr.handle_user_text("開始")
    await asyncio.sleep(0)  # let the turn task start
    await mgr.interrupt()
    assert q.cancelled is True
    assert {"type": "stopped"} in emitted
    assert mgr._task is None


@pytest.mark.asyncio
async def test_new_message_supersedes_in_flight_turn():
    q1 = _Queue()
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        register_queue(q1 if text == "第一句" else _Queue())
        await asyncio.sleep(5)

    mgr, emitted = _make(turn)
    await mgr.handle_user_text("第一句")
    await asyncio.sleep(0)
    await mgr.handle_user_text("第二句")  # supersedes the first
    assert q1.cancelled is True          # first turn's TTS was cancelled
    assert {"type": "stopped"} in emitted
    await asyncio.sleep(0)               # let the superseding turn start
    assert started == ["第一句", "第二句"]
