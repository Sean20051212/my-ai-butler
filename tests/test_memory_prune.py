import threading

from backend.services.memory import MemoryService


class _FakeCollection:
    """Just enough of a ChromaDB collection for pruning."""

    def __init__(self, rows):
        self.rows = dict(rows)  # id -> metadata

    def get(self, include=None, where=None):
        return {"ids": list(self.rows), "metadatas": list(self.rows.values())}

    def delete(self, ids):
        for i in ids:
            self.rows.pop(i, None)


def _service(rows):
    # Bypass __init__: no real vault, no ChromaDB client, no indexing thread.
    svc = MemoryService.__new__(MemoryService)
    svc._lock = threading.Lock()
    svc._col = _FakeCollection(rows)
    return svc


def test_prune_removes_chunks_of_deleted_notes():
    svc = _service({
        "a:0": {"source": "vault/kept.md"},
        "b:0": {"source": "vault/deleted.md"},
        "b:1": {"source": "vault/deleted.md"},
        "x": {},  # no source: leave alone
    })
    removed = svc._prune_deleted({"vault/kept.md"})
    assert removed == 2
    assert set(svc._col.rows) == {"a:0", "x"}


def test_prune_skips_when_vault_looks_empty():
    # A wrong vault path finds no notes; that must not wipe the whole index.
    svc = _service({"a:0": {"source": "vault/kept.md"}})
    assert svc._prune_deleted(set()) == 0
    assert set(svc._col.rows) == {"a:0"}
