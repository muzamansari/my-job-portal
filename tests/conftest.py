"""Shared test setup. Every test uses a temporary database, and no test can reach a real AI API."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("JOBPORTAL_STORAGE", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import ai  # noqa: E402
import openai_agent  # noqa: E402
import server  # noqa: E402


class _NoRealCalls:
    def __getattr__(self, name):
        raise AssertionError("A test tried to call a real AI API. Mock it instead.")


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    """Block real clients, and start each test with OpenAI unconfigured and default models (the user's .env is ignored)."""
    monkeypatch.setattr(ai, "client", lambda: _NoRealCalls())
    monkeypatch.setattr(openai_agent, "client", lambda: _NoRealCalls())
    for key in ("OPENAI_API_KEY", "OPENAI_MODEL", "ANTHROPIC_MODEL"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "STORAGE", tmp_path)
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "jobportal.db")
    server.init_db()
    return tmp_path
