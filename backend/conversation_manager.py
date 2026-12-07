"""Per-connection conversation orchestration.

This sits between the transport (the WebSocket endpoint) and a single turn
(``run_turn_streaming``).  Every decision about *whether* and *when* Furina
speaks lives here, so the protocol and the frontend stay thin.  See
plan-freeform-conversation.md for the phased design:

Phase 1  The manager owns the turn lifecycle (start / supersede / cancel).
Phase 2  Continuation merging.  If the user keeps talking before she has made
         a sound, the follow-up is folded into the same context instead of her
         answering half a thought.  A voice "interrupt" that arrives before any
         of her audio was heard *holds* the pending text for the continuation.
Phase 3  Moderate proactivity.  An idle loop occasionally lets her start a
         topic herself, gated by probability, a long cooldown, mood/energy, and
         a cap on unanswered openers.
Phase 4  Full-duplex behaviours built on the existing local stack:
         * overlap handling — when the user talks over her, a bare filler
           ("嗯", "對") lets her carry on from the interrupted sentence, while a
           real utterance records that she was cut off and answers it;
         * backchannels — short listener cues ("嗯嗯，然後呢？") during the
           user's mid-utterance pauses;
         * partial transcripts (incremental STT) feed the backchannel decision.
"""

from __future__ import annotations

import asyncio
import base64
import random
import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

Emit = Callable[[dict], Awaitable[None]]
# run_turn(text, emit, register_queue, **opts) drives one streaming LLM turn.
RunTurn = Callable[..., Awaitable[None]]
# speak(sentences, emit, register_queue) voices ready-made text (no LLM).
Speak = Callable[[list, Emit, Callable[[object], None]], Awaitable[None]]

# ── Phase 2: continuation ────────────────────────────────────────────────────
# A follow-up only merges into an in-flight turn that has not produced audio
# yet and started recently; beyond this it is a genuinely new message.
MERGE_WINDOW = 12.0
# A hold (or an interruption) waits this long for the user's utterance before
# giving up. Generous because the user may simply be talking for a while.
FOLLOWUP_TIMEOUT = 30.0

# ── Phase 3: proactive initiation ────────────────────────────────────────────
# The user's own words for silence, matching the role card's few-shot example
# ("主人：（沉默，沒有說話）") so the model already knows how to react.
PROACTIVE_PROMPT = "（沉默，沒有說話）"
IDLE_TICK = 5.0
IDLE_DELAY_RANGE = (45.0, 90.0)
PROACTIVE_PROBABILITY = 0.6
MAX_UNANSWERED_PROACTIVE = 2
# After a speech-start with no utterance yet, assume the user may still be
# talking (or recording push-to-talk) for this long before she may chime in.
USER_SPEAKING_GUARD = 120.0

# ── Phase 4: overlap + backchannel ───────────────────────────────────────────
INTERRUPTED_SUFFIX = "……（話說到一半被主人打斷了）"
_FILLER_CHARS = set("嗯恩喔哦噢對好是哈欸誒啊阿呃唔嘛啦呀耶ㄜ哼亨")
_PUNCT_RE = re.compile(r"[\s，。！？、…~～.,!?]+")
BACKCHANNELS = ["嗯嗯，然後呢？", "真的假的？", "哇，是喔？", "欸，真的喔？", "嗯嗯，我在聽。"]
BACKCHANNEL_MIN_SPEECH_MS = 3000
BACKCHANNEL_COOLDOWN = 12.0
BACKCHANNEL_PROBABILITY = 0.5
_QUESTION_TAIL_RE = re.compile(r"[嗎呢吧?？]\s*$")


def is_filler(text: str) -> bool:
    """True for a bare acknowledgement ("嗯", "對啊", "哈哈") — not a real turn."""
    core = _PUNCT_RE.sub("", text or "")
    return 0 < len(core) <= 4 and all(ch in _FILLER_CHARS for ch in core)


def merge_utterances(first: str, second: str) -> str:
    first, second = first.strip(), second.strip()
    if not first:
        return second
    if not second:
        return first
    sep = "" if first[-1] in "，。！？、,.!?…" else "，"
    return f"{first}{sep}{second}"


@dataclass
class _Turn:
    text: str
    kind: str  # "user" | "proactive" | "resume"
    started_at: float
    chunks: list = field(default_factory=list)
    audio_n: int = 0


class ConversationManager:
    def __init__(
        self,
        state,
        memory,
        emit: Emit,
        run_turn: RunTurn,
        speak: Speak | None = None,
        backchannel_audio: Callable[[str], bytes | None] | None = None,
        proactive_enabled: Callable[[], bool] = lambda: False,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._state = state
        self._memory = memory
        self._emit = emit
        self._run_turn = run_turn
        self._speak = speak
        self._backchannel_audio = backchannel_audio
        self._proactive_enabled = proactive_enabled
        self._rng = rng or random.Random()
        self._clock = clock

        self._task: asyncio.Task | None = None
        self._queue = None  # the in-flight turn's TTSTaskQueue, for barge-in
        self._turn: _Turn | None = None

        self._held: dict | None = None         # Phase 2: text awaiting continuation
        self._interrupted: dict | None = None  # Phase 4: a turn the user talked over
        self._followup_task: asyncio.Task | None = None
        # Segments the frontend had actually played when the next utterance
        # started (it holds audio back while you add to what you said).
        self._client_heard: int | None = None
        # The turn that just finished on the backend (its audio may still be
        # playing on the frontend), for talk-over after the turn ended.
        self._last_done: dict | None = None

        self._last_activity = self._clock()
        self._user_speaking_since: float | None = None
        self._unanswered = 0
        self._next_idle = self._draw_idle_delay()
        self._idle_task: asyncio.Task | None = None

        self._last_partial = ""
        self._last_backchannel = float("-inf")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the idle loop (Phase 3). Call once the transport is open."""
        if self._idle_task is None:
            self._idle_task = asyncio.create_task(self._idle_loop())

    def shutdown(self) -> None:
        """Connection is closing — drop everything without emitting."""
        for task in (self._task, self._followup_task, self._idle_task):
            if task and not task.done():
                task.cancel()
        self._task = self._followup_task = self._idle_task = None
        self._queue = None
        self._turn = None
        self._held = self._interrupted = None

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    # ------------------------------------------------------------------
    # Inbound events
    # ------------------------------------------------------------------

    async def handle_user_text(self, text: str) -> None:
        """A user utterance (typed or transcribed) arrived. May be empty."""
        text = (text or "").strip()
        now = self._clock()
        self._last_activity = now
        self._user_speaking_since = None
        self._last_partial = ""
        client_heard, self._client_heard = self._client_heard, None
        if text:
            self._unanswered = 0

        # 1) A turn is still running.
        if self.busy:
            turn = self._turn
            # Audio may already be sent but held back by the frontend while the
            # user was still talking; what counts is what they actually heard.
            unspoken = turn.audio_n == 0 or client_heard == 0
            if turn.kind == "user" and unspoken and now - turn.started_at <= MERGE_WINDOW:
                if not text:
                    return  # an empty continuation changes nothing
                await self._respond(merge_utterances(turn.text, text))  # Phase 2
                return
            if not text:
                return
            if is_filler(text) and not unspoken:
                return  # a typed "嗯" while she talks: let her carry on
            await self._interrupt_turn(heard=client_heard)

        # 2) A held utterance is waiting for its continuation (Phase 2).
        if self._held is not None:
            held, self._held = self._held, None
            self._cancel_followup()
            await self._respond(merge_utterances(held["text"], text))
            return

        # 3) She was talked over (Phase 4).
        if self._interrupted is not None:
            intr, self._interrupted = self._interrupted, None
            self._cancel_followup()
            if not text or is_filler(text):
                await self._resume(intr)
                return
            self._record_interrupted(intr)

        if text:
            await self._respond(text)

    async def interrupt(self, heard: int | None = None, audible: bool = False,
                        resume_from: int | None = None, buffered: int = 0) -> None:
        """The user started talking (or pressed the mic): stop speaking now.

        *heard* is how many reply segments the user has started hearing (sent by
        the frontend, which knows playback). ``None`` means unknown, in which
        case every segment already sent counts as heard. *audible* says the
        frontend is still playing her reply. *resume_from* is the segment the
        frontend stopped in (or would play next) and *buffered* how many
        segments from there it still holds, so a resume can replay them locally
        from the exact moment she was cut off instead of re-synthesizing.
        """
        local = {"start": resume_from, "buffered": max(int(buffered or 0), 0)}             if resume_from is not None else {}
        now = self._clock()
        self._last_activity = now
        self._user_speaking_since = now
        if not self.busy:
            # The backend finishes a turn once its last audio is *sent*, but the
            # frontend may still be playing it. Talking over that is still an
            # interruption of the turn that just ended.
            done = self._last_done
            self._last_done = None
            if audible and done and done["chunks"] and heard:
                self._interrupted = dict(done, heard=min(heard, len(done["chunks"])),
                                         in_history=True, **local)
                self._arm_followup()
            return
        turn = self._turn
        if heard is None:
            heard = turn.audio_n
        await self.cancel()

        if turn.kind == "user" and heard == 0:
            # Nothing audible yet: hold the text for the continuation (Phase 2).
            self._held = {"text": turn.text}
            self._arm_followup()
        elif turn.chunks and heard > 0:
            self._interrupted = {
                "text": turn.text, "kind": turn.kind,
                "chunks": list(turn.chunks), "heard": min(heard, len(turn.chunks)),
                **local,
            }
            self._arm_followup()
        # A proactive opener nobody heard is simply dropped.

    def note_heard(self, heard: int) -> None:
        """The frontend's playback position for the utterance that follows.

        Sent right before a continuation (speech that started while she was
        still thinking). Unlike ``interrupt`` it cancels nothing: noise that
        transcribes to nothing must not throw her reply away.
        """
        self._client_heard = heard

    def note_partial(self, text: str) -> None:
        """Latest incremental transcript of the utterance in progress."""
        self._last_partial = (text or "").strip()

    async def on_user_pause(self, speech_ms: int) -> None:
        """A short mid-utterance pause: maybe give a backchannel (Phase 4)."""
        if self._backchannel_audio is None or self.busy:
            return
        now = self._clock()
        if speech_ms < BACKCHANNEL_MIN_SPEECH_MS:
            return
        if now - self._last_backchannel < BACKCHANNEL_COOLDOWN:
            return
        if _QUESTION_TAIL_RE.search(self._last_partial):
            return  # a question wants an answer, not "嗯嗯"
        if self._rng.random() > BACKCHANNEL_PROBABILITY:
            return
        self._last_backchannel = now
        phrase = self._rng.choice(BACKCHANNELS)
        try:
            audio = await asyncio.to_thread(self._backchannel_audio, phrase)
        except Exception as exc:  # pragma: no cover - TTS is best-effort
            print(f"[backchannel] 合成失敗: {exc}")
            return
        if not audio:
            return
        await self._emit({
            "type": "backchannel", "text": phrase,
            "base64": base64.b64encode(audio).decode("utf-8"),
        })

    def prewarm_backchannels(self) -> None:
        """Synthesize the cue phrases in the background so the first is instant."""
        if self._backchannel_audio is None:
            return

        async def _warm():
            for phrase in BACKCHANNELS:
                try:
                    await asyncio.to_thread(self._backchannel_audio, phrase)
                except Exception as exc:  # pragma: no cover
                    print(f"[backchannel] 預熱失敗: {exc}")
                    return

        asyncio.create_task(_warm())

    # ------------------------------------------------------------------
    # Turn lifecycle
    # ------------------------------------------------------------------

    def _make_emit(self, turn: _Turn) -> Emit:
        async def emit(msg: dict) -> None:
            kind = msg.get("type")
            if kind == "reply_chunk":
                turn.chunks.append(msg.get("text") or "")
            elif kind == "audio":
                turn.audio_n += 1
            elif kind == "turn_end":
                self._last_activity = self._clock()
                if turn.kind in ("user", "proactive") and turn.chunks:
                    self._last_done = {"text": turn.text, "kind": turn.kind,
                                       "chunks": list(turn.chunks)}
            await self._emit(msg)
        return emit

    def _register_queue(self, queue) -> None:
        self._queue = queue

    async def _respond(self, text: str, kind: str = "user") -> None:
        await self.cancel()  # a new message supersedes the in-flight turn
        self._cancel_followup()
        self._last_done = None
        turn = _Turn(text=text, kind=kind, started_at=self._clock())
        self._turn = turn
        emit = self._make_emit(turn)
        if kind == "proactive":
            coro = self._run_turn(text, emit, self._register_queue, proactive=True)
        else:
            coro = self._run_turn(text, emit, self._register_queue)
        self._task = asyncio.create_task(coro)

    async def _resume(self, intr: dict) -> None:
        """Carry on from where the user talked over her (Phase 4).

        Segments the frontend still holds are replayed there (``resume_local``),
        the first one from the moment she was cut off; only sentences it never
        received are synthesized again.
        """
        chunks = intr["chunks"]
        start = intr.get("start")
        if start is None:
            start = max(intr["heard"] - 1, 0)  # no local audio: redo that sentence
        start = min(max(start, 0), len(chunks))
        local = chunks[start:start + intr.get("buffered", 0)]
        rest = chunks[start + len(local):]
        if not local and (not rest or self._speak is None):
            self._record_interrupted(intr)
            return
        await self.cancel()
        self._last_done = None
        turn = _Turn(text=intr["text"], kind="resume", started_at=self._clock())
        self._turn = turn
        emit = self._make_emit(turn)
        full_reply = "".join(chunks)
        offset = len(local)

        async def emit_after_local(msg: dict) -> None:
            if msg.get("type") == "audio":
                msg = dict(msg, seq=msg["seq"] + offset)
            await emit(msg)

        async def _run():
            for text in local:
                await emit({"type": "reply_chunk", "text": text})
            if local:
                await emit({"type": "resume_local", "count": len(local)})
            if rest and self._speak is not None:
                await self._speak(rest, emit_after_local, self._register_queue)
            else:
                await emit({"type": "turn_end"})
            if not intr.get("in_history"):  # a finished turn is already recorded
                self._add_history(intr["text"], full_reply)

        self._task = asyncio.create_task(_run())

    async def _interrupt_turn(self, heard: int | None) -> None:
        turn = self._turn
        if heard is None:
            heard = turn.audio_n if turn else 0
        await self.cancel()
        if turn and turn.chunks and heard > 0:
            self._interrupted = {
                "text": turn.text, "kind": turn.kind,
                "chunks": list(turn.chunks), "heard": min(heard, len(turn.chunks)),
            }

    def _record_interrupted(self, intr: dict) -> None:
        spoken = "".join(intr["chunks"][: intr["heard"]]).strip()
        if not spoken:
            return
        if intr.get("in_history"):
            # The finished turn already logged its full reply; she never got
            # to say all of it, so rewrite that entry instead of adding one.
            self._rewrite_last_reply(intr["text"], spoken + INTERRUPTED_SUFFIX)
        else:
            self._add_history(intr["text"], spoken + INTERRUPTED_SUFFIX)

    def _rewrite_last_reply(self, user: str, reply: str) -> None:
        history = getattr(self._state, "chat_history", None)
        if (isinstance(history, list) and len(history) >= 2
                and history[-1].get("role") == "assistant"
                and history[-2].get("role") == "user"
                and history[-2].get("content") == user):
            history[-1]["content"] = reply

    def _add_history(self, user: str, reply: str) -> None:
        if self._state is not None and hasattr(self._state, "add_to_history"):
            self._state.add_to_history(user, reply)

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
        self._turn = None

    # ------------------------------------------------------------------
    # Follow-up timer (hold / interruption safety net)
    # ------------------------------------------------------------------

    def _arm_followup(self) -> None:
        self._cancel_followup()
        self._followup_task = asyncio.create_task(self._followup_expired())

    def _cancel_followup(self) -> None:
        if self._followup_task and not self._followup_task.done():
            if self._followup_task is not asyncio.current_task():
                self._followup_task.cancel()
        self._followup_task = None

    async def _followup_expired(self) -> None:
        await asyncio.sleep(FOLLOWUP_TIMEOUT)
        self._followup_task = None
        self._user_speaking_since = None
        if self._held is not None:
            held, self._held = self._held, None
            await self._respond(held["text"])
        elif self._interrupted is not None:
            intr, self._interrupted = self._interrupted, None
            self._record_interrupted(intr)

    # ------------------------------------------------------------------
    # Phase 3: idle proactive initiation
    # ------------------------------------------------------------------

    def _draw_idle_delay(self) -> float:
        lo, hi = IDLE_DELAY_RANGE
        delay = self._rng.uniform(lo, hi) * (1 + self._unanswered)
        energy = getattr(self._state, "energy_level", 100)
        if isinstance(energy, (int, float)) and energy < 30:
            delay *= 2  # tired: talks less
        return delay

    def _proactive_probability(self) -> float:
        mood = getattr(self._state, "current_mood", "neutral")
        return PROACTIVE_PROBABILITY / 2 if mood in ("sad", "angry") else PROACTIVE_PROBABILITY

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(IDLE_TICK)
            try:
                await self.maybe_initiate()
            except Exception as exc:  # pragma: no cover - never kill the loop
                print(f"[proactive] error: {exc}")

    async def maybe_initiate(self) -> bool:
        """One idle check. Returns True when she started a topic."""
        if not self._proactive_enabled():
            return False
        now = self._clock()
        if self.busy or self._held is not None or self._interrupted is not None:
            return False
        if self._user_speaking_since is not None and now - self._user_speaking_since < USER_SPEAKING_GUARD:
            return False
        if self._unanswered >= MAX_UNANSWERED_PROACTIVE:
            return False
        if now - self._last_activity < self._next_idle:
            return False

        self._last_activity = now
        self._next_idle = self._draw_idle_delay()
        if self._rng.random() > self._proactive_probability():
            return False  # stay quiet this time

        self._unanswered += 1
        self._next_idle = self._draw_idle_delay()  # longer after each unanswered opener
        await self._emit({"type": "turn_start", "proactive": True})
        await self._respond(PROACTIVE_PROMPT, kind="proactive")
        return True
