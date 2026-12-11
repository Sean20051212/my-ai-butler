import logging
import sys

import pytest

from backend import logfile

FAKE_KEY = "sk-" + "0" * 20


def test_redact_masks_tokens_and_keys():
    line = f'WebSocket /ws?token=abcdef123456&x=1 key {FAKE_KEY} Authorization: Bearer abcdefghijklmnop'
    out = logfile.redact(line)
    assert "abcdef123456" not in out and "token=***&x=1" in out
    assert FAKE_KEY not in out and "sk-***" in out
    assert "abcdefghijklmnop" not in out
    assert logfile.redact("一般訊息 token 沒有值") == "一般訊息 token 沒有值"


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(logfile, "_installed", False)
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    loggers = [logging.getLogger(n) for n in ("uvicorn", "uvicorn.access")]
    before = [list(lg.handlers) for lg in loggers]
    yield
    for lg, hs in zip(loggers, before):
        for h in lg.handlers[:]:
            if h not in hs:
                lg.removeHandler(h)
                h.stream.close()


def test_install_copies_prints_and_uvicorn_logs(tmp_path, fresh, capsys):
    path = tmp_path / "logs" / "backend.log"
    logfile.install(path)
    print("chat memory query error: boom")
    print("partial", end="")                 # not a full line yet
    logging.getLogger("uvicorn.error").warning('"WebSocket /ws?token=secretsecret" [accepted]')
    text = path.read_text(encoding="utf-8")
    assert "backend started" in text
    assert "chat memory query error: boom" in text
    assert "partial" not in text
    assert "WARNING uvicorn.error" in text and "secretsecret" not in text
    assert "chat memory query error: boom" in capsys.readouterr().out   # console still gets it


def test_install_rotates_a_big_file(tmp_path, fresh, monkeypatch):
    path = tmp_path / "backend.log"
    path.write_text("x" * 20, encoding="utf-8")
    monkeypatch.setattr(logfile, "MAX_BYTES", 10)
    logfile.install(path)
    assert (tmp_path / "backend.log.1").read_text(encoding="utf-8") == "x" * 20
    assert "x" * 20 not in path.read_text(encoding="utf-8")
