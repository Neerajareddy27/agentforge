from conftest import SPEC, signup

from app import demo


def test_demo_mode_is_read_only_with_capped_chat(client, scripted, monkeypatch):
    owner = signup(client, demo.DEMO_EMAIL)  # the workspace the demo shows
    aid = client.post("/api/agents", headers=owner, json={"name": "Northwind", "spec": SPEC}).json()["id"]
    assert client.post("/api/auth/demo").status_code == 404  # off unless demo mode

    monkeypatch.setattr(demo, "ENABLED", True)
    monkeypatch.setattr(demo, "SESSION_CHATS", 2)
    monkeypatch.setattr(demo, "DAILY_CHATS", 3)
    demo._per_session.clear(); demo._total[0] = 0
    assert client.get("/api/meta").json() == {"demo": True, "session_chats": 2}
    v1 = {"Authorization": f"Bearer {client.post('/api/auth/demo').json()['token']}"}
    assert client.get(f"/api/agents/{aid}", headers=v1).status_code == 200  # visitors see the demo workspace
    for method, path, body in [("post", "/api/auth/signup", {"email": "x@y.io", "password": "x" * 9}),
                               ("post", "/api/agents", {"name": "n", "spec": SPEC}),
                               ("post", f"/api/agents/{aid}/versions", {"spec": SPEC}),
                               ("post", f"/api/agents/{aid}/evals", {}),
                               ("post", f"/api/agents/{aid}/cases", {"input": "q"}),
                               ("delete", f"/api/agents/{aid}", None),
                               ("post", "/api/auth/api-keys", {"name": "k"})]:
        r = client.request(method.upper(), path, headers=v1, json=body)
        assert r.status_code == 403 and "read-only demo" in r.json()["detail"], (method, path)

    scripted([{"role": "assistant", "content": "a"}] * 5)
    chat = lambda h, m="hi": client.post(f"/api/agents/{aid}/chat", headers=h, json={"message": m})
    assert chat(v1, "x" * 401).status_code == 422  # long messages refused before any model call
    assert chat(v1).status_code == 200 and chat(v1).status_code == 200
    third = chat(v1)
    assert third.status_code == 429 and "2 messages a day" in third.json()["detail"]  # per-visitor cap
    v2 = {"Authorization": f"Bearer {client.post('/api/auth/demo').json()['token']}"}
    assert chat(v2).status_code == 200
    r = chat(v2)
    assert r.status_code == 429 and "today's chat budget" in r.json()["detail"]  # global daily cap (3)
    assert client.post("/api/auth/logout", headers=v1).status_code == 204
