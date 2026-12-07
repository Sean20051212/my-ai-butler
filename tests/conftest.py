import pytest

from backend import runtime_config


@pytest.fixture(autouse=True)
def _no_real_memory_writes(monkeypatch):
    """Keep tests out of the user's real long-term memory.

    The app wires the real Obsidian vault + ChromaDB in, so any test that runs a
    full turn would otherwise append fake dialogue ("早安" → "哈囉主人") to the
    personal memory files and index it for retrieval.
    """
    monkeypatch.setitem(runtime_config._settings, "memory_enabled", False)
