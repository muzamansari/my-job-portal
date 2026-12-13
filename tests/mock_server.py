"""Run the app with both AI providers replaced by fixed answers, on a throwaway database.

For trying the interface without API costs and without touching your real data:
    .venv\\Scripts\\python.exe tests\\mock_server.py      ->  http://localhost:8111
Nothing is sent to OpenAI or Anthropic: only their network clients are faked, so the app's real request code,
fixed-model routing, redaction and checks all run. The demo data (Jane Doe) lives in a temporary folder."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["JOBPORTAL_STORAGE"] = tempfile.mkdtemp(prefix="vegeta-mock-")
os.environ["OPENAI_API_KEY"] = "sk-mock-not-real"
os.environ["ANTHROPIC_API_KEY"] = "sk-ant-mock-not-real"
os.environ.pop("OPENAI_MODEL", None)
os.environ.pop("ANTHROPIC_MODEL", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402

import ai  # noqa: E402
import openai_agent  # noqa: E402
import server  # noqa: E402
from test_agents import RESUME, FakeAnthropic, FakeOpenAI, openai_by_name  # noqa: E402

_openai, _anthropic = FakeOpenAI(openai_by_name), FakeAnthropic()
openai_agent.client = lambda: _openai
ai.client = lambda: _anthropic
server.init_db()
server.set_setting("resume", RESUME * 2)

if __name__ == "__main__":
    print(f"MOCK MODE (no real AI calls). Temporary data: {os.environ['JOBPORTAL_STORAGE']}", flush=True)
    uvicorn.run(server.app, host="127.0.0.1", port=int(os.environ.get("JOBPORTAL_MOCK_PORT", "8111")))
