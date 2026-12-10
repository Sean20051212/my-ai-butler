"""Asking the user before a tool that changes things runs.

The reply streams one way (server → UI over SSE), so the user's answer comes
back on a separate request: ``POST /conversations/{id}/confirm``. The agent
opens a pending confirmation, tells the UI (``confirm_request`` event), then
waits here until the answer arrives, the wait times out, or the turn is
stopped — the last two count as "no".
"""

from __future__ import annotations

import asyncio

CONFIRM_TIMEOUT = 300.0   # seconds the agent waits for an answer


class ConfirmationBroker:
    def __init__(self) -> None:
        self._pending: dict[tuple[str, str], asyncio.Future] = {}

    def open(self, conversation_id: str, request_id: str) -> asyncio.Future:
        """Register a pending question; call before telling the UI about it."""
        key = (conversation_id, request_id)
        old = self._pending.pop(key, None)
        if old is not None and not old.done():
            old.set_result(False)
        future = asyncio.get_running_loop().create_future()
        self._pending[key] = future
        return future

    async def wait(self, conversation_id: str, request_id: str, future: asyncio.Future,
                   timeout: float | None = None) -> tuple[bool, str]:
        """Wait for the answer. Returns (approved, why) where why is
        "approved" | "denied" | "timeout"."""
        try:
            approved = await asyncio.wait_for(asyncio.shield(future), timeout or CONFIRM_TIMEOUT)
            return bool(approved), "approved" if approved else "denied"
        except asyncio.TimeoutError:
            return False, "timeout"
        finally:
            # Stop, timeout or answer: the question is no longer open either way.
            self.discard(conversation_id, request_id, future)

    def discard(self, conversation_id: str, request_id: str, future: asyncio.Future) -> None:
        """Forget a question (turn stopped before or while waiting)."""
        if self._pending.get((conversation_id, request_id)) is future:
            del self._pending[(conversation_id, request_id)]
        if not future.done():
            future.cancel()

    def answer(self, conversation_id: str, request_id: str, approved: bool) -> bool:
        """Deliver the user's answer. False if nothing is waiting for it."""
        future = self._pending.get((conversation_id, request_id))
        if future is None or future.done():
            return False
        future.set_result(bool(approved))
        return True

    def pending(self, conversation_id: str) -> list[str]:
        return [rid for (cid, rid), f in self._pending.items() if cid == conversation_id and not f.done()]
