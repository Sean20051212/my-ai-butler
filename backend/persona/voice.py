"""The hidden ``<voice>`` block at the end of a chat reply.

The model ends its final answer with

    <voice emotion="happy">一兩句口語的話</voice>

The emotion changes the character's expression and the text is what gets
spoken (docs/plan-phase4-persona-voice.md). The block is never shown or saved
as part of the reply. ``VoiceSplitter`` removes it from a token stream as the
tokens arrive, so the UI never sees even part of the tag.

When the model leaves the block out or breaks it, ``fallback`` speaks the
reply's first sentence with Markdown removed, and the emotion is neutral.
"""

from __future__ import annotations

import re

EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised", "shy")
SPOKEN_MAX = 60            # asked of the model; longer text is cut when speaking
_HARD_MAX = 200            # never speak more than this, whatever the model wrote

_OPEN = "<voice"
_CLOSE = "</voice>"
_BLOCK_RE = re.compile(r"<voice\b([^>]*)>(.*?)(?:</voice>|$)", re.S)
_EMOTION_RE = re.compile(r"""emotion\s*=\s*["'“”]?\s*([A-Za-z]+)""")


def _held_prefix(text: str) -> int:
    """Length of the longest end of *text* that could start ``<voice``."""
    for n in range(min(len(_OPEN) - 1, len(text)), 0, -1):
        if _OPEN.startswith(text[-n:]):
            return n
    return 0


def parse_block(raw: str) -> dict | None:
    """``<voice emotion="x">text</voice>`` → {"emotion", "text"}; None when unusable."""
    m = _BLOCK_RE.search(raw or "")
    if m is None:
        return None
    text = " ".join(m.group(2).split())[:_HARD_MAX]
    if not text:
        return None
    em = _EMOTION_RE.search(m.group(1))
    emotion = em.group(1).lower() if em else "neutral"
    return {"emotion": emotion if emotion in EMOTIONS else "neutral", "text": text}


class VoiceSplitter:
    """Feed reply tokens in; get back only the text that should be shown.

    Text after a closed block is shown again (models rarely write any). Use one
    splitter per model call, then read ``voice`` after ``finish()``.
    """

    def __init__(self) -> None:
        self._held = ""          # visible text that might be the start of "<voice"
        self._tag: str | None = None
        self.raw_block = ""
        self.voice: dict | None = None

    def feed(self, piece: str) -> str:
        if self._tag is not None:
            self._tag += piece
            end = self._tag.find(_CLOSE)
            if end < 0:
                return ""
            self.raw_block += self._tag[:end + len(_CLOSE)]
            rest, self._tag = self._tag[end + len(_CLOSE):], None
            return self.feed(rest) if rest else ""
        text = self._held + piece
        start = text.find(_OPEN)
        if start >= 0:
            self._held = ""
            self._tag = ""
            return text[:start] + self.feed(text[start:])
        keep = _held_prefix(text)
        self._held = text[len(text) - keep:] if keep else ""
        return text[:len(text) - keep]

    def finish(self) -> str:
        """End of the stream: return any held visible text and parse the block."""
        if self._tag is not None:          # never closed (cut off, or the model forgot)
            self.raw_block += self._tag
            self._tag = None
        held, self._held = self._held, ""
        self.voice = parse_block(self.raw_block) if self.raw_block else None
        return held


# ── fallback when the model gave no usable block ─────────────────────

_CODE_RE = re.compile(r"```.*?(?:```|$)", re.S)
_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://\S+")
_MARK_RE = re.compile(r"(^|\n)\s*(#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s*)")
_INLINE_RE = re.compile(r"[*_`~|]+")
_SENTENCE_END_RE = re.compile(r"[。！？!?]")


def spoken_text(markdown: str) -> str:
    """Plain speakable text: no code, links, URLs or Markdown marks."""
    text = _CODE_RE.sub(" ", markdown or "")
    text = _LINK_RE.sub(r"\1", text)
    text = _URL_RE.sub("", text)
    text = _MARK_RE.sub(r"\1", text)
    text = _INLINE_RE.sub("", text)
    return text.strip()


def fallback(reply: str) -> dict:
    """Speak the reply's first sentence (cut to SPOKEN_MAX), neutral face."""
    lines = [l.strip() for l in spoken_text(reply).splitlines() if l.strip()]
    line = lines[0] if lines else ""
    if len(lines) == 1 and len(line) <= SPOKEN_MAX:
        first = line                      # a short reply is spoken whole
    else:
        end = _SENTENCE_END_RE.search(line)
        first = line[:end.end()] if end else line
    if len(first) > SPOKEN_MAX:
        first = first[:SPOKEN_MAX].rstrip("，、,；; ") + "…"
    return {"emotion": "neutral", "text": first, "fallback": True}


def voice_for(splitter: VoiceSplitter, reply: str) -> dict:
    """The block the model wrote, or the fallback."""
    return splitter.voice or fallback(reply)
