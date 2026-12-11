import threading

import pytest

from backend import runtime_config
from backend.models.character import CharacterState
from backend.services.memory import MemoryService


class _Col:
    def __init__(self):
        self.docs = []

    def upsert(self, ids, embeddings, documents, metadatas):
        self.docs += documents


def _service(tmp_path):
    svc = MemoryService.__new__(MemoryService)
    svc.enabled = True
    svc.vault = tmp_path
    svc._lock = threading.Lock()
    svc._col = _Col()
    svc._embed = lambda text: [0.0]
    return svc


@pytest.mark.parametrize("roleplay,speaker,absent", [
    (False, "**助理：**", "芙寧娜"),
    (True, "**芙寧娜：**", None),
])
def test_memory_entries_name_the_right_speaker(tmp_path, monkeypatch, roleplay, speaker, absent):
    monkeypatch.setitem(runtime_config._settings, "memory_enabled", True)
    monkeypatch.setitem(runtime_config._settings, "roleplay_enabled", roleplay)
    svc = _service(tmp_path)
    svc.write_memory("我在寫作業", "好，加油", "neutral", CharacterState())
    entry = svc._col.docs[0]
    assert speaker in entry and "我在寫作業" in entry
    if absent:
        assert absent not in entry and "trust:" not in entry
