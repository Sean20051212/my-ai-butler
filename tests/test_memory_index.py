import math

import chromadb
import pytest

from backend.memory.index import MemoryIndex
from backend.memory.store import MemoryStore
from backend.services.embedding import Embedder, EmbeddingError, EmbeddingSettings


class FakeEmbedder(Embedder):
    """Bag-of-characters vectors: texts sharing characters are close."""

    def __init__(self, model="fake-model", remote=True):
        super().__init__(EmbeddingSettings("http://x", "k", model, remote), client=object())
        self.sent: list[str] = []
        self.fail = False

    def _embed_batch(self, batch):
        if self.fail:
            raise EmbeddingError("quota exhausted")
        self.sent.extend(batch)
        out = []
        for text in batch:
            v = [0.0] * 97
            for ch in text:
                v[ord(ch) % 97] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


@pytest.fixture
def store(tmp_path):
    s = MemoryStore(tmp_path / "memory.db")
    yield s
    s.close()


@pytest.fixture
def client(tmp_path):
    return chromadb.PersistentClient(path=str(tmp_path / "chroma"))


def test_sync_is_incremental(store, client):
    emb = FakeEmbedder()
    idx = MemoryIndex(store, emb, client=client)
    hw = store.add_entity("assignment", "作業三", origin="user")
    f = store.add_fact("要寫 AVL tree", "plan", origin="user", entity_id=hw["id"])
    r = idx.sync()
    assert (r.embedded, r.updated, r.removed, r.error) == (2, 0, 0, "")
    assert idx.sync().embedded == 0 and emb.sent == ["作業三", "作業三：要寫 AVL tree"]

    store.invalidate_fact(f["id"])          # metadata only: no new embedding call
    r = idx.sync()
    assert (r.embedded, r.updated) == (0, 1)

    store.update_fact(f["id"], content="要寫 AVL tree 的刪除")
    assert idx.sync().embedded == 1

    store.delete_fact(f["id"])
    assert idx.sync().removed == 1
    assert idx._col.count() == 1


def test_search_threshold_validity_and_kinds(store, client):
    idx = MemoryIndex(store, FakeEmbedder(), client=client)
    store.add_fact("不吃香菜", "preference", origin="user")
    old = store.add_fact("住在台中", "profile", origin="user")
    store.add_episode("討論 AVL tree 旋轉")
    store.invalidate_fact(old["id"])
    idx.sync()

    hits = idx.search("不吃香菜", threshold=0.9)
    assert [h.row["content"] for h in hits] == ["不吃香菜"]
    assert hits[0].kind == "fact" and hits[0].score > 0.99

    assert idx.search("住在台中", threshold=0.9) == []
    assert [h.row["content"] for h in idx.search("住在台中", threshold=0.9, include_invalid=True)] == ["住在台中"]
    assert [h.kind for h in idx.search("AVL tree 旋轉", threshold=0.5, kinds=("episode",))] == ["episode"]
    assert idx.search("   ") == []


def test_search_skips_rows_deleted_since_sync(store, client):
    idx = MemoryIndex(store, FakeEmbedder(), client=client)
    f = store.add_fact("不吃香菜", "preference", origin="user")
    idx.sync()
    store.delete_fact(f["id"])
    assert idx.search("不吃香菜", threshold=0.5) == []


def test_remote_service_only_sees_masked_text(store, client):
    emb = FakeEmbedder(remote=True)
    idx = MemoryIndex(store, emb, client=client)
    store.add_fact("身分證 A123456789，手機 0912345678", "profile", origin="user")
    idx.sync()
    idx.search("我的身分證 A123456789 是多少", threshold=0.0)
    joined = "\n".join(emb.sent)
    assert "A123456789" not in joined and "0912345678" not in joined
    assert "〔身分證字號〕" in joined
    # Stored locally in full.
    assert "A123456789" in store.facts()[0]["content"]


def test_local_service_gets_original_text(store, client):
    emb = FakeEmbedder(remote=False)
    idx = MemoryIndex(store, emb, client=client)
    store.add_fact("手機 0912345678", "profile", origin="user")
    idx.sync()
    assert emb.sent == ["手機 0912345678"]


def test_failed_sync_resumes_later(store, client):
    emb = FakeEmbedder()
    idx = MemoryIndex(store, emb, client=client)
    store.add_fact("不吃香菜", "preference", origin="user")
    emb.fail = True
    r = idx.sync()
    assert r.embedded == 0 and "quota" in r.error
    assert store.index_state(idx.collection_name) == {}
    emb.fail = False
    assert idx.sync().embedded == 1


def test_search_propagates_service_errors(store, client):
    emb = FakeEmbedder()
    idx = MemoryIndex(store, emb, client=client)
    store.add_fact("不吃香菜", "preference", origin="user")
    idx.sync()
    emb.fail = True
    with pytest.raises(EmbeddingError):
        idx.search("香菜")


def test_each_model_gets_its_own_collection(store, client):
    store.add_fact("不吃香菜", "preference", origin="user")
    a = MemoryIndex(store, FakeEmbedder(model="BAAI/bge-m3"), client=client)
    b = MemoryIndex(store, FakeEmbedder(model="nomic-embed-text"), client=client)
    assert a.collection_name == "memory-baai-bge-m3" and b.collection_name == "memory-nomic-embed-text"
    assert a.sync().embedded == 1
    assert b.sync().embedded == 1          # rebuilt from the database for the new model
