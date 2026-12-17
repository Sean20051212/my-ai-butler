import pytest

from backend import runtime_config


@pytest.fixture(autouse=True)
def _no_real_memory_writes(monkeypatch):
    """Keep tests out of the user's real long-term memory.

    Memory is on by default; tests that want it turn it on themselves, against
    the temporary database from ``_temp_layered_memory``.
    """
    monkeypatch.setitem(runtime_config._settings, "memory_enabled", False)


@pytest.fixture(autouse=True)
def _temp_conversations_db(monkeypatch, tmp_path):
    """Point the app's conversation store at a throwaway file, never data/."""
    import backend.app as app_mod
    monkeypatch.setattr(app_mod, "CONVERSATIONS_DB_PATH", tmp_path / "conversations.db")
    monkeypatch.setattr(app_mod, "MCP_SERVERS_PATH", tmp_path / "mcp_servers.json")
    monkeypatch.setattr(app_mod, "PERSONAS_DIR", tmp_path / "personas")


@pytest.fixture(autouse=True)
def _temp_layered_memory(monkeypatch, tmp_path):
    """The layered memory database and its vector index live in tmp_path, and
    nothing is ever sent to a remote embedding API from tests."""
    import backend.app as app_mod
    from backend import config
    monkeypatch.setattr(app_mod, "MEMORY_DB_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(config, "CHROMA_DB_PATH", tmp_path / "chroma")
    monkeypatch.setattr(config, "EMBED_API_BASE_URL", "")


@pytest.fixture(autouse=True)
def _no_auth_unless_tested(monkeypatch, tmp_path):
    """Most tests exercise features, not auth: skip the token check and keep the
    token file out of data/. tests/test_auth.py turns enforcement back on."""
    from backend import auth, config
    monkeypatch.setattr(config, "AUTH_TOKEN_PATH", tmp_path / "auth_token")
    monkeypatch.setattr(auth, "_token", None)
    monkeypatch.setattr(auth, "enforced", False)


@pytest.fixture(autouse=True)
def _temp_settings_file(monkeypatch, tmp_path):
    """Settings changes made by tests must never be saved over data/settings.json."""
    monkeypatch.setattr(runtime_config, "_PATH", tmp_path / "settings.json")


@pytest.fixture(autouse=True)
def _no_real_google(monkeypatch, tmp_path):
    """Never touch the user's Google token or use the OAuth client from .env."""
    from backend import config
    monkeypatch.setattr(config, "GOOGLE_TOKEN_PATH", tmp_path / "google_token.json")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "")
