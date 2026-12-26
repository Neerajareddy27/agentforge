"""Importing answers reviewers marked wrong in EvalForge as draft test cases."""

import httpx
import pytest
from conftest import SPEC, signup

from app import evalforge_link


def failure(item_id, question, correct="30 days from delivery", version=2, output="90 days, no receipt needed"):
    """One entry of EvalForge's GET /api/review-items/failed, as it serves them."""
    return {"item_id": item_id, "queue_id": 1, "trace_id": f"t{item_id}", "input": question, "output": output,
            "correct_answer": correct, "note": "policy says 30 days", "reviewer": "ana", "labeled_at": None,
            "attributes": {"agentforge.agent.id": 1, "agentforge.agent.name": "support", "agentforge.agent.version": version}}


@pytest.fixture()
def evalforge(monkeypatch):
    monkeypatch.setenv("EVALFORGE_URL", "http://evalforge.test:8310")
    state = {"items": [], "calls": []}

    def fetch(url, params):
        state["calls"].append((url, params))
        if state.get("down"):
            raise httpx.ConnectError("refused")
        return [i for i in state["items"]]
    monkeypatch.setattr(evalforge_link, "FETCH", fetch)
    return state


def _agent(client, h):
    return client.post("/api/agents", headers=h, json={"name": "support", "spec": SPEC}).json()["id"]


def test_reviewed_failures_become_draft_cases_once(client, evalforge):
    h = signup(client)
    aid = _agent(client, h)
    evalforge["items"] = [failure(11, "Can I return shoes after 3 weeks?"), failure(12, {"q": "Gift returns?"}, correct=None)]
    p = client.get(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json()
    assert p["connected"] and p["pending"] == 2 and p["preview"][0]["reviewer"] == "ana" and p["preview"][0]["version"] == 2
    url, params = evalforge["calls"][-1]
    assert url == "http://evalforge.test:8310/api/review-items/failed" and ("attr", f"agentforge.agent.id:{aid}") in params
    inst = client.get(f"/api/agents/{aid}/tracing", headers=h).json()["instance"]
    assert ("attr", f"agentforge.instance:{inst}") in params  # never another installation's agent #N

    r = client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=h)
    assert r.status_code == 201 and r.json() == {"imported": 2, "skipped_duplicates": 0, "without_correct_answer": 1, "remaining": 0}
    cases = client.get(f"/api/agents/{aid}/cases", headers=h).json()
    assert [(c["input"], c["expected"], c["source"], c["approved"]) for c in cases] == [
        ("Can I return shoes after 3 weeks?", "30 days from delivery", "evalforge", False),
        ("Gift returns?", "", "evalforge", False)]  # {"q": ...} unwrapped; no correct answer: the reviewer fills it in
    m = cases[0]["meta"]
    assert m["wrong_answer"] == "90 days, no receipt needed" and m["review_note"] == "policy says 30 days"
    assert m["trace_id"] == "t11" and m["agent_version"] == 2 and m["evalforge_item"] == 11

    # nothing new: nothing offered, nothing imported, even after a case is deleted
    assert client.get(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json()["pending"] == 0
    client.delete(f"/api/agents/{aid}/cases/{cases[1]['id']}", headers=h)
    assert client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json()["imported"] == 0


def test_near_duplicates_are_skipped_and_not_offered_again(client, evalforge):
    h = signup(client)
    aid = _agent(client, h)
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "What are the support hours?", "expected": "8am to 8pm"})
    evalforge["items"] = [failure(21, "What are the chat support hours?", correct="8am to 8pm"), failure(22, "Do you ship to Canada?", correct="Yes")]
    assert client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json() == {
        "imported": 1, "skipped_duplicates": 1, "without_correct_answer": 0, "remaining": 0}
    assert client.get(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json()["pending"] == 0
    assert len(client.get(f"/api/agents/{aid}/cases", headers=h).json()) == 2


def test_not_connected_unreachable_and_other_users(client, evalforge, monkeypatch):
    h = signup(client)
    aid = _agent(client, h)
    evalforge["down"] = True
    p = client.get(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json()
    assert p["connected"] and p["pending"] == 0 and "could not reach EvalForge" in p["error"]
    r = client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=h)
    assert r.status_code == 502 and "ConnectError" in r.json()["detail"]
    monkeypatch.delenv("EVALFORGE_URL")
    assert client.get(f"/api/agents/{aid}/cases/from-evalforge", headers=h).json() == {"connected": False, "pending": 0, "preview": []}
    r = client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=h)
    assert r.status_code == 422 and "EVALFORGE_URL" in r.json()["detail"]
    other = signup(client, "bob@example.com")
    assert client.get(f"/api/agents/{aid}/cases/from-evalforge", headers=other).status_code == 404
    assert client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=other).status_code == 404


def test_imported_cases_are_removed_with_the_agent(client, evalforge):
    from sqlalchemy import select

    from app import models
    from app.db import SessionLocal

    h = signup(client)
    aid = _agent(client, h)
    evalforge["items"] = [failure(31, "Refund for sale items?", correct="Sale items are final")]
    client.post(f"/api/agents/{aid}/cases/from-evalforge", headers=h)
    assert client.delete(f"/api/agents/{aid}", headers=h).status_code == 204
    with SessionLocal() as db:
        assert db.scalars(select(models.EvalForgeImport)).all() == []
