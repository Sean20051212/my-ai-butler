from dataclasses import dataclass, field


@dataclass
class CharacterState:
    """Runtime state of the voice / desktop-pet conversation.

    Who the assistant is comes from the active persona card (backend/persona/);
    this only holds the current expression, the last screen glimpse and the
    short voice history. (The old trust / stress / energy numbers were part of
    the Furina role card and were removed in phase 4.)
    """
    current_mood:  str  = "neutral"
    latest_vision: str  = "目前沒看到什麼特別的"
    chat_history:  list = field(default_factory=list)
    MAX_HISTORY:   int  = 6

    def add_to_history(self, user_msg: str, assistant_msg: str) -> None:
        self.chat_history.append({"role": "user",      "content": user_msg})
        self.chat_history.append({"role": "assistant", "content": assistant_msg})
        while len(self.chat_history) > self.MAX_HISTORY:
            self.chat_history.pop(0)

    def apply_emotion(self, emotion: str) -> None:
        self.current_mood = emotion
