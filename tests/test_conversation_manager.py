import asyncio
import random

import pytest

import backend.conversation_manager as cm
from backend.conversation_manager import ConversationManager, is_filler, merge_utterances


class _Queue:
    def __init__(self):
        self.cancelled = False

    def cancel_all(self):
        self.cancelled = True


class _State:
    def __init__(self):
        self.history = []
        self.energy_level = 80
        self.current_mood = "neutral"

    def add_to_history(self, user, reply):
        self.history.append((user, reply))


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class _FixedRng(random.Random):
    """random() always returns *value*; choice() picks the first element."""

    def __init__(self, value=0.0):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value

    def uniform(self, a, b):
        return a

    def choice(self, seq):
        return seq[0]


def _make(run_turn, **kwargs):
    emitted = []

    async def emit(msg):
        emitted.append(msg)

    kwargs.setdefault("state", None)
    mgr = ConversationManager(memory=None, emit=emit, run_turn=run_turn, **kwargs)
    return mgr, emitted


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


# ── Phase 1: lifecycle ──────────────────────────────────────────────────────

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
    mgr.shutdown()


# ── Phase 2: continuation merging ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_follow_up_before_she_speaks_is_merged():
    q1 = _Queue()
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        register_queue(q1 if not started[1:] else _Queue())
        await asyncio.sleep(5)

    mgr, emitted = _make(turn)
    await mgr.handle_user_text("我今天去買東西")
    await asyncio.sleep(0)
    await mgr.handle_user_text("結果錢包忘了帶")  # she has not made a sound yet
    assert q1.cancelled is True
    await asyncio.sleep(0)
    assert started == ["我今天去買東西", "我今天去買東西，結果錢包忘了帶"]
    mgr.shutdown()


@pytest.mark.asyncio
async def test_noise_continuation_leaves_her_reply_alone():
    # Regression: speech that starts while she is still thinking must not
    # cancel her turn; if it transcribes to nothing, the reply carries on.
    q1 = _Queue()
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        register_queue(q1)
        await asyncio.sleep(5)

    mgr, emitted = _make(turn)
    await mgr.handle_user_text("你今天好嗎")
    await asyncio.sleep(0)
    mgr.note_heard(0)
    await mgr.handle_user_text("")  # noise
    assert q1.cancelled is False and mgr.busy
    assert started == ["你今天好嗎"]
    assert not any(m["type"] == "stopped" for m in emitted)
    mgr.shutdown()


@pytest.mark.asyncio
async def test_continuation_merges_when_audio_was_held_back_unheard():
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        await emit({"type": "reply_chunk", "text": "第一句。"})
        await emit({"type": "audio", "seq": 0, "base64": "QQ=="})  # sent, not played
        await asyncio.sleep(5)

    state = _State()
    mgr, _ = _make(turn, state=state)
    await mgr.handle_user_text("我今天去買東西")
    await _settle()
    mgr.note_heard(0)  # frontend held the audio back while the user kept talking
    await mgr.handle_user_text("結果錢包忘了帶")
    await _settle()
    assert started == ["我今天去買東西", "我今天去買東西，結果錢包忘了帶"]
    assert state.history == []  # nothing recorded as "interrupted"
    mgr.shutdown()


@pytest.mark.asyncio
async def test_voice_hold_then_continuation_merges():
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        await asyncio.sleep(5)

    mgr, _ = _make(turn)
    await mgr.handle_user_text("那個")
    await asyncio.sleep(0)
    await mgr.interrupt(heard=0)          # user starts talking again, nothing heard
    assert mgr._task is None and mgr._held == {"text": "那個"}
    await mgr.handle_user_text("我想問你一件事")
    await asyncio.sleep(0)
    assert started == ["那個", "那個，我想問你一件事"]
    mgr.shutdown()


@pytest.mark.asyncio
async def test_voice_hold_then_empty_transcript_resumes_original():
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        await asyncio.sleep(5)

    mgr, _ = _make(turn)
    await mgr.handle_user_text("早安")
    await asyncio.sleep(0)
    await mgr.interrupt(heard=0)
    await mgr.handle_user_text("")         # it was just noise
    await asyncio.sleep(0)
    assert started == ["早安", "早安"]
    mgr.shutdown()


@pytest.mark.asyncio
async def test_hold_times_out_and_answers(monkeypatch):
    monkeypatch.setattr(cm, "FOLLOWUP_TIMEOUT", 0.01)
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        await asyncio.sleep(5)

    mgr, _ = _make(turn)
    await mgr.handle_user_text("在嗎")
    await asyncio.sleep(0)
    await mgr.interrupt(heard=0)
    await asyncio.sleep(0.05)
    assert started == ["在嗎", "在嗎"]
    mgr.shutdown()


def test_merge_utterances_punctuation():
    assert merge_utterances("你好", "我回來了") == "你好，我回來了"
    assert merge_utterances("你好。", "我回來了") == "你好。我回來了"
    assert merge_utterances("", "嗨") == "嗨"


# ── Phase 4: talk-over handling ─────────────────────────────────────────────

async def _speaking_turn(text, emit, register_queue):
    for i, s in enumerate(["第一句。", "第二句。", "第三句。"]):
        await emit({"type": "reply_chunk", "text": s})
        await emit({"type": "audio", "seq": i, "base64": "QQ=="})
    await asyncio.sleep(5)


@pytest.mark.asyncio
async def test_filler_after_talk_over_resumes_from_interrupted_sentence():
    spoken = {}

    async def speak(sentences, emit, register_queue):
        spoken["sentences"] = list(sentences)
        await emit({"type": "turn_end"})

    state = _State()
    mgr, _ = _make(_speaking_turn, state=state, speak=speak)
    await mgr.handle_user_text("說個故事")
    await _settle()
    await mgr.interrupt(heard=2)           # user talked over sentence 2
    await mgr.handle_user_text("嗯嗯")       # just an acknowledgement
    await mgr._task
    assert spoken["sentences"] == ["第二句。", "第三句。"]
    assert state.history == [("說個故事", "第一句。第二句。第三句。")]
    mgr.shutdown()


@pytest.mark.asyncio
async def test_real_utterance_after_talk_over_records_interruption():
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        if text == "說個故事":
            await _speaking_turn(text, emit, register_queue)
        await asyncio.sleep(5)

    state = _State()
    mgr, _ = _make(turn, state=state, speak=None)
    await mgr.handle_user_text("說個故事")
    await _settle()
    await mgr.interrupt(heard=1)
    await mgr.handle_user_text("等等，先幫我查天氣")
    await asyncio.sleep(0)
    assert state.history == [("說個故事", "第一句。" + cm.INTERRUPTED_SUFFIX)]
    assert started[-1] == "等等，先幫我查天氣"
    mgr.shutdown()


@pytest.mark.asyncio
async def test_typed_filler_while_she_talks_is_ignored():
    mgr, emitted = _make(_speaking_turn)
    await mgr.handle_user_text("說個故事")
    await _settle()
    task = mgr._task
    await mgr.handle_user_text("嗯")
    assert mgr._task is task and not task.done()   # she keeps going
    assert {"type": "stopped"} not in emitted
    mgr.shutdown()


class _HistState:
    """Mimics CharacterState's chat_history list."""

    def __init__(self):
        self.chat_history = []
        self.energy_level = 80
        self.current_mood = "neutral"

    def add_to_history(self, user, reply):
        self.chat_history += [{"role": "user", "content": user},
                              {"role": "assistant", "content": reply}]


def _finished_turn(state):
    """A turn that sends all its audio and ends (frontend still playing)."""
    async def turn(text, emit, register_queue):
        for i, s in enumerate(["第一句。", "第二句。"]):
            await emit({"type": "reply_chunk", "text": s})
            await emit({"type": "audio", "seq": i, "base64": "QQ=="})
        state.add_to_history(text, "第一句。第二句。")
        await emit({"type": "turn_end"})
    return turn


@pytest.mark.asyncio
async def test_filler_after_turn_ended_but_still_playing_resumes():
    state = _HistState()
    spoken = []

    async def speak(sentences, emit, register_queue):
        spoken.append(list(sentences))

    mgr, _ = _make(_finished_turn(state), state=state, speak=speak)
    await mgr.handle_user_text("幾點了")
    await _settle()
    assert not mgr.busy  # backend is done; the frontend is still playing
    await mgr.interrupt(heard=2, audible=True)
    await mgr.handle_user_text("嗯哼")
    await _settle()
    assert spoken == [["第二句。"]]
    assert len(state.chat_history) == 2  # not logged twice
    mgr.shutdown()


@pytest.mark.asyncio
async def test_real_utterance_after_turn_ended_rewrites_history():
    state = _HistState()
    started = []

    async def turn(text, emit, register_queue):
        started.append(text)
        await _finished_turn(state)(text, emit, register_queue)

    mgr, _ = _make(turn, state=state)
    await mgr.handle_user_text("幾點了")
    await _settle()
    await mgr.interrupt(heard=1, audible=True)
    await mgr.handle_user_text("我要去睡了")
    await _settle()
    assert state.chat_history[1]["content"] == "第一句。" + cm.INTERRUPTED_SUFFIX
    assert started == ["幾點了", "我要去睡了"]
    mgr.shutdown()


@pytest.mark.asyncio
async def test_resume_replays_frontend_audio_and_synthesizes_only_the_rest():
    # Interrupted mid-sentence 2 of 3; the frontend still holds sentence 2's
    # audio (and nothing after it), so only sentence 3 is synthesized again.
    spoken = []

    async def speak(sentences, emit, register_queue):
        spoken.append(list(sentences))
        await emit({"type": "audio", "seq": 0, "base64": "QQ=="})
        await emit({"type": "turn_end"})

    mgr, emitted = _make(_speaking_turn, speak=speak)
    await mgr.handle_user_text("講個故事")
    await _settle()
    await mgr.interrupt(heard=2, audible=True, resume_from=1, buffered=1)
    emitted.clear()
    await mgr.handle_user_text("嗯")
    await _settle()
    assert spoken == [["第三句。"]]
    kinds = [(m["type"], m.get("text"), m.get("count"), m.get("seq")) for m in emitted]
    assert ("reply_chunk", "第二句。", None, None) in kinds
    assert ("resume_local", None, 1, None) in kinds
    assert ("audio", None, None, 1) in kinds  # shifted after the local segment
    mgr.shutdown()


@pytest.mark.asyncio
async def test_resume_entirely_from_frontend_audio_needs_no_tts():
    state = _HistState()
    spoken = []

    async def speak(sentences, emit, register_queue):
        spoken.append(sentences)

    mgr, emitted = _make(_finished_turn(state), state=state, speak=speak)
    await mgr.handle_user_text("幾點了")
    await _settle()
    await mgr.interrupt(heard=1, audible=True, resume_from=0, buffered=2)
    emitted.clear()
    await mgr.handle_user_text("嗯")
    await _settle()
    assert spoken == []
    assert [m["type"] for m in emitted] == ["reply_chunk", "reply_chunk", "resume_local", "turn_end"]
    assert len(state.chat_history) == 2
    mgr.shutdown()


@pytest.mark.asyncio
async def test_speaking_after_she_finished_playing_is_not_an_interruption():
    state = _HistState()
    spoken = []

    async def speak(sentences, emit, register_queue):
        spoken.append(sentences)

    mgr, _ = _make(_finished_turn(state), state=state, speak=speak)
    await mgr.handle_user_text("幾點了")
    await _settle()
    await mgr.interrupt(heard=2, audible=False)  # playback already over
    assert mgr._interrupted is None
    mgr.shutdown()


def test_is_filler():
    assert is_filler("嗯")
    assert is_filler("對啊。")
    assert is_filler("哈哈")
    assert is_filler("嗯哼")
    assert not is_filler("")
    assert not is_filler("對了我跟你說")
    assert not is_filler("好啊我們走吧")


# ── Phase 3: proactive initiation ───────────────────────────────────────────

def _proactive_mgr(enabled=True, rng_value=0.0, state=None):
    calls = []

    async def turn(text, emit, register_queue, **opts):
        calls.append((text, opts))
        await emit({"type": "turn_end"})

    clock = _Clock()
    mgr, emitted = _make(
        turn, state=state, proactive_enabled=lambda: enabled,
        rng=_FixedRng(rng_value), clock=clock,
    )
    return mgr, emitted, calls, clock


@pytest.mark.asyncio
async def test_proactive_starts_topic_after_idle():
    mgr, emitted, calls, clock = _proactive_mgr()
    assert await mgr.maybe_initiate() is False          # not idle long enough
    clock.now += cm.IDLE_DELAY_RANGE[0] + 1
    assert await mgr.maybe_initiate() is True
    await mgr._task
    assert emitted[0] == {"type": "turn_start", "proactive": True}
    assert calls == [(cm.PROACTIVE_PROMPT, {"proactive": True})]


@pytest.mark.asyncio
async def test_proactive_disabled_stays_silent():
    mgr, _, calls, clock = _proactive_mgr(enabled=False)
    clock.now += 10_000
    assert await mgr.maybe_initiate() is False
    assert calls == []


@pytest.mark.asyncio
async def test_proactive_probability_gate_can_stay_silent():
    mgr, _, calls, clock = _proactive_mgr(rng_value=0.99)
    clock.now += 10_000
    assert await mgr.maybe_initiate() is False
    assert calls == []


@pytest.mark.asyncio
async def test_proactive_stops_after_unanswered_openers():
    mgr, _, calls, clock = _proactive_mgr()
    for _ in range(cm.MAX_UNANSWERED_PROACTIVE + 2):
        clock.now += 10_000
        await mgr.maybe_initiate()
        if mgr._task:
            await mgr._task
    assert len(calls) == cm.MAX_UNANSWERED_PROACTIVE
    await mgr.handle_user_text("我回來了")             # the user answers → reset
    await mgr._task
    clock.now += 10_000
    assert await mgr.maybe_initiate() is True
    mgr.shutdown()


@pytest.mark.asyncio
async def test_proactive_not_while_user_is_speaking():
    mgr, _, calls, clock = _proactive_mgr()
    await mgr.interrupt()                               # VAD: the user started talking
    clock.now += cm.IDLE_DELAY_RANGE[1] + 1
    assert await mgr.maybe_initiate() is False
    assert calls == []


# ── Phase 4: backchannels ───────────────────────────────────────────────────

def _bc_mgr():
    synth = []

    def audio(text):
        synth.append(text)
        return b"WAV"

    async def turn(text, emit, register_queue):  # pragma: no cover - unused
        pass

    clock = _Clock()
    mgr, emitted = _make(turn, backchannel_audio=audio, rng=_FixedRng(0.0), clock=clock)
    return mgr, emitted, synth, clock


@pytest.mark.asyncio
async def test_backchannel_on_long_speech_pause():
    mgr, emitted, synth, clock = _bc_mgr()
    await mgr.on_user_pause(5000)
    assert emitted and emitted[0]["type"] == "backchannel"
    assert emitted[0]["text"] == cm.BACKCHANNELS[0]
    assert synth == [cm.BACKCHANNELS[0]]


@pytest.mark.asyncio
async def test_backchannel_skips_short_speech_question_and_cooldown():
    mgr, emitted, _, clock = _bc_mgr()
    await mgr.on_user_pause(1000)                       # too short
    mgr.note_partial("你覺得這樣好嗎")
    await mgr.on_user_pause(5000)                       # a question wants an answer
    assert emitted == []
    mgr.note_partial("然後我就走了")
    await mgr.on_user_pause(5000)
    await mgr.on_user_pause(5000)                       # cooldown
    assert len(emitted) == 1
    clock.now += cm.BACKCHANNEL_COOLDOWN + 1
    await mgr.on_user_pause(5000)
    assert len(emitted) == 2
