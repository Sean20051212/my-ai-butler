from backend.conversation import _MEMORY_CONTEXT_TURNS, _memory_query_text
from backend.models.character import CharacterState


def test_query_text_includes_current_message_last():
    state = CharacterState()
    text = _memory_query_text("現在這句", state)
    # With no history the query is just the current message.
    assert text == "現在這句"


def test_query_text_folds_in_recent_user_turns():
    state = CharacterState()
    state.add_to_history("我養了一隻貓", "喔真的嗎")
    state.add_to_history("牠叫小黑", "可愛的名字")
    text = _memory_query_text("那牠幾歲了", state)
    lines = text.splitlines()
    # Recent user turns give context so the pronoun "牠" retrieves sensibly...
    assert "我養了一隻貓" in text
    assert "牠叫小黑" in text
    # ...but the current message stays last (most-weighted).
    assert lines[-1] == "那牠幾歲了"
    # Assistant replies are not part of the retrieval query.
    assert "可愛的名字" not in text


def test_query_text_caps_at_context_window():
    state = CharacterState()
    for i in range(_MEMORY_CONTEXT_TURNS + 3):
        state.add_to_history(f"使用者第{i}句", f"回覆{i}")
    text = _memory_query_text("最新這句", state)
    # At most _MEMORY_CONTEXT_TURNS prior user turns + the current message.
    assert len(text.splitlines()) <= _MEMORY_CONTEXT_TURNS + 1
    assert text.splitlines()[-1] == "最新這句"
