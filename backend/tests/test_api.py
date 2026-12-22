from conftest import SPEC, signup

from app.runtime import tool_call


def test_signup_login_logout(client):
    h = signup(client)
    assert client.get("/api/auth/me", headers=h).json()["email"] == "ana@example.com"
    assert client.post("/api/auth/signup", json={"email": "ANA@example.com", "password": "x" * 8}).status_code == 409
    assert client.post("/api/auth/signup", json={"email": "nope", "password": "x" * 8}).status_code == 422
    assert client.post("/api/auth/signup", json={"email": "b@x.io", "password": "short"}).status_code == 422
    wrong = client.post("/api/auth/login", json={"email": "ana@example.com", "password": "wrong password"})
    nobody = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "wrong password"})
    assert wrong.status_code == nobody.status_code == 401 and wrong.json() == nobody.json()  # no account probing
    ok = client.post("/api/auth/login", json={"email": " Ana@Example.com ", "password": "correct horse battery"})
    h2 = {"Authorization": f"Bearer {ok.json()['token']}"}
    client.post("/api/auth/logout", headers=h2)
    assert client.get("/api/auth/me", headers=h2).status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=h).status_code == 200  # other session unaffected


def test_passwords_are_hashed_and_tokens_stored_as_digests(client):
    from sqlalchemy import select

    from app import models
    from app.db import SessionLocal

    h = signup(client)
    with SessionLocal() as db:
        u = db.scalar(select(models.User))
        t = db.scalar(select(models.Token))
    assert u.password_hash.startswith("scrypt$") and "correct horse" not in u.password_hash
    assert t.token_hash != h["Authorization"][7:] and len(t.token_hash) == 64


def test_agents_are_private_and_versioned(client):
    ana, bob = signup(client), signup(client, "bob@example.com")
    bad = client.post("/api/agents", headers=ana, json={"name": "x", "spec": {**SPEC, "model": {"provider": "gemini", "model": "m"}}})
    assert bad.status_code == 422 and "not configured" in bad.text  # no key on this server
    a = client.post("/api/agents", headers=ana, json={"name": "Support bot", "spec": SPEC}).json()
    assert (a["kind"], a["latest_version"]["number"], a["n_versions"]) == ("documents", 1, 1)
    assert client.get(f"/api/agents/{a['id']}", headers=bob).status_code == 404
    assert client.get("/api/agents", headers=bob).json() == []
    assert client.post(f"/api/agents/{a['id']}/versions", headers=bob, json={"spec": SPEC}).status_code == 404

    assert client.post(f"/api/agents/{a['id']}/versions", headers=ana, json={"spec": SPEC}).status_code == 409
    v2 = client.post(f"/api/agents/{a['id']}/versions", headers=ana,
                     json={"spec": {**SPEC, "max_steps": 4}, "note": "fewer steps"}).json()
    assert v2["latest_version"]["number"] == 2
    assert [v["number"] for v in client.get(f"/api/agents/{a['id']}/versions", headers=ana).json()] == [2, 1]


POLICY = b"""Refund policy

Refunds are accepted within 30 days of delivery. Items must be unused.

Shipping

We ship to Canada. Delivery takes 5-8 business days."""


def test_documents_upload_search_and_isolation(client):
    ana, bob = signup(client), signup(client, "bob@example.com")
    aid = client.post("/api/agents", headers=ana, json={"name": "s", "spec": SPEC}).json()["id"]
    r = client.post(f"/api/agents/{aid}/documents", headers=ana, files={"file": ("policy.md", POLICY, "text/markdown")})
    assert r.status_code == 201 and r.json()["n_chunks"] >= 1
    assert client.post(f"/api/agents/{aid}/documents", headers=ana,
                       files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 422
    assert client.post(f"/api/agents/{aid}/documents", headers=bob,
                       files={"file": ("p.md", b"hi", "text/markdown")}).status_code == 404
    hits = client.get(f"/api/agents/{aid}/search", headers=ana, params={"q": "refunds"}).json()
    assert "30 days" in hits[0]["text"] and hits[0]["document"] == "policy.md"
    docs = client.get(f"/api/agents/{aid}/documents", headers=ana).json()
    assert docs[0]["filename"] == "policy.md"
    assert client.delete(f"/api/agents/{aid}/documents/{docs[0]['id']}", headers=bob).status_code == 404
    assert client.delete(f"/api/agents/{aid}/documents/{docs[0]['id']}", headers=ana).status_code == 204
    assert client.get(f"/api/agents/{aid}/search", headers=ana, params={"q": "refunds"}).json() == []


def test_chat_over_documents_with_session_and_api_key(client, scripted):
    ana = signup(client)
    aid = client.post("/api/agents", headers=ana, json={"name": "s", "spec": SPEC}).json()["id"]
    client.post(f"/api/agents/{aid}/documents", headers=ana, files={"file": ("policy.md", POLICY, "text/markdown")})
    llm = scripted([tool_call("search_documents", query="refund"), {"role": "assistant", "content": "30 days [policy.md]"}])
    out = client.post(f"/api/agents/{aid}/chat", headers=ana, json={"message": "refund window?"}).json()
    assert out["answer"] == "30 days [policy.md]" and out["citations"][0]["document"] == "policy.md"
    assert out["version"] == 1 and "Refunds are accepted" in llm.calls[1][0][-1]["content"]

    key = client.post("/api/auth/api-keys", headers=ana, json={"name": "ci"}).json()["key"]
    assert key.startswith("af_")
    scripted([{"role": "assistant", "content": "hello"}])
    via_key = client.post(f"/api/agents/{aid}/chat", headers={"Authorization": f"Bearer {key}"}, json={"message": "hi"})
    assert via_key.status_code == 200 and via_key.json()["answer"] == "hello"
    # API keys can chat but can't manage the account
    assert client.get("/api/agents", headers={"Authorization": f"Bearer {key}"}).status_code == 401
    keys = client.get("/api/auth/api-keys", headers=ana).json()
    assert keys[0]["prefix"] == key[:10] and keys[0]["last_used_at"] is not None and "key" not in keys[0]
    client.delete(f"/api/auth/api-keys/{keys[0]['id']}", headers=ana)
    assert client.post(f"/api/agents/{aid}/chat", headers={"Authorization": f"Bearer {key}"},
                       json={"message": "hi"}).status_code == 401
    assert client.post(f"/api/agents/{aid}/chat", headers=ana, json={"message": "hi", "version": 9}).status_code == 404


def test_chat_reports_provider_problems_cleanly(client, monkeypatch):
    ana = signup(client)
    aid = client.post("/api/agents", headers=ana, json={"name": "s", "spec": SPEC}).json()["id"]
    monkeypatch.delenv("GROQ_API_KEY")  # key removed after the agent was created
    r = client.post(f"/api/agents/{aid}/chat", headers=ana, json={"message": "hi"})
    assert r.status_code == 503 and "GROQ_API_KEY" in r.json()["detail"]
