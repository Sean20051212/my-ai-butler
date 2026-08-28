"""Per-connection conversation orchestration.

This sits between the transport (the WebSocket endpoint) and a single turn
(``run_turn_streaming``).  The transport used to decide, inline, that *one user
utterance == one reply, right now*.  Pulling that decision out into a manager is
the backbone for free-form (non-turn-based) conversation: the seams where we
choose *whether* and *when* Furina speaks live here, so upgrading toward
full-duplex later means changing this class — not the protocol or the frontend.

Phase 1 (this file) is deliberately behaviour-preserving: ``handle_user_text``
always responds immediately, exactly like the old ``start_turn``.  The decision
seams (``_should_respond``, the idle hook) are stubbed so Phase 2
(continuation-merging) and Phase 3 (idle proactive initiation) can slot in
without touching callers.  See plan-freeform-conversation.md.
"""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

# emit is the transport sink; run_turn drives one streaming turn. Injecting
# run_turn (rather than importing it) keeps the manager transport-agnostic and
# preserves the test seam that monkeypatches the runner on the ws module.
Emit = Callable[[dict], Awaitable[None]]
RunTurn = Callable[[str, Emit, Callable[[object], None]], Awaitable[None]]


class ConversationManager:
    def __init__(self, state, memory, emit: Emit, run_turn: RunTurn) -> None:
        self._state = state
        self._memory = memory
        self._emit = emit
        self._run_turn = run_turn
        self._task: asyncio.Task | None = None
        self._queue = None  # the in-flight turn's TTSTaskQueue, for barge-in
        self._last_activity = time.monotonic()

    # ------------------------------------------------------------------
    # Inbound events
    # ------------------------------------------------------------------

    async def handle_user_text(self, text: str) -> None:
        """A user utterance (typed or transcribed) arrived."""
        text = (text or "").strip()
        if not text:
            return
        self._last_activity = time.monotonic()
        if self._should_respond(text):
            await self._respond(text)

    async def interrupt(self) -> None:
        """Barge-in: stop the current reply now."""
        self._last_activity = time.monotonic()
        await self.cancel()

    # ------------------------------------------------------------------
    # Decision seams (Phase 2/3 fill these in)
    # ------------------------------------------------------------------

    def _should_respond(self, text: str) -> bool:
        # Phase 1: always respond immediately (current behaviour). Phase 2 adds
        # continuation-merging (fold a quick follow-up into the same context);
        # Phase 3 adds backchannels / staying silent.
        return True

    # ------------------------------------------------------------------
    # Turn lifecycle
    # ------------------------------------------------------------------

    async def _respond(self, text: str) -> None:
        await self.cancel()  # a new message supersedes the in-flight turn

        def register_queue(queue) -> None:
            self._queue = queue

        self._task = asyncio.create_task(self._run_turn(text, self._emit, register_queue))

    async def cancel(self) -> None:
        """Cancel the in-flight turn (pending TTS first, then the task)."""
        if self._queue is not None:
            self._queue.cancel_all()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            await self._emit({"type": "stopped"})
        self._task = None
        self._queue = None

    def shutdown(self) -> None:
        """Connection is closing — drop any in-flight turn without emitting."""
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        self._queue = None
