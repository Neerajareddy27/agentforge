import os

os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite:///./test_agentforge.db")
os.environ["GROQ_API_KEY"] = "test-key-not-real"  # makes the 'groq' provider "available"; no request is made
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("EVALFORGE_URL", None)
os.environ["AGENTFORGE_EMBEDDINGS"] = "0"  # no model download in tests; embedding tests install a fake model
os.environ["AGENTFORGE_JOBS"] = "inline"  # queued eval runs execute in the request's background task

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import runtime  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    from app import instance

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    instance.forget()
    return TestClient(app)


@pytest.fixture()
def scripted(monkeypatch):
    """Install a scripted LLM for every runtime created during the test."""
    holder = {}

    def install(script):
        llm = runtime.ScriptedLLM(script)
        holder["llm"] = llm
        monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: llm)
        return llm
    return install


def signup(client, email="ana@example.com"):
    r = client.post("/api/auth/signup", json={"email": email, "password": "correct horse battery"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


SPEC = {"instructions": "Answer customer questions using the store policy documents.",
        "model": {"provider": "groq", "model": "openai/gpt-oss-120b"}, "knowledge": {"enabled": True, "top_k": 2}}
