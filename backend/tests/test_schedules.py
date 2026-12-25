"""Scheduled re-tests: they fire when due (once, even with several workers), and alert on drops, floors and failures."""

import socket
import time

import httpx
from conftest import signup

from app import http_tools, jobs, runtime, schedules
from test_testing import RoutedLLM, _agent

DAY = 24 * 3600


def _setup(client, monkeypatch, answers=lambda q: "It's 30 days.", n_cases=4, **schedule):
    h = signup(client)
    aid = _agent(client, h)
    for i in range(n_cases):
        client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": f"Refund window {i}?", "expected": "30 days"})
    llm = {"answers": answers}
    monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: RoutedLLM(lambda q: llm["answers"](q), lambda q, a: True))
    sent = []
    monkeypatch.setattr(http_tools, "post_json", lambda url, payload, client=None: sent.append((url, payload)) or "sent")
    r = client.put(f"/api/agents/{aid}/schedule", headers=h, json={"enabled": True, "scorer": "contains", **schedule})
    assert r.status_code == 200, r.text
    return h, aid, llm, sent


def _retest(client, h, aid, when):
    ids = schedules.tick(now=when)
    jobs.drain()
    return [client.get(f"/api/agents/{aid}/evals/{i}", headers=h).json() for i in ids]


def _alerts(client, h, aid):
    return client.get(f"/api/agents/{aid}/alerts", headers=h).json()


def test_schedule_settings_are_validated_and_private(client):
    h = signup(client)
    aid = _agent(client, h)
    s = client.get(f"/api/agents/{aid}/schedule", headers=h).json()
    assert s["enabled"] is False and s["next_run_at"] is None and s["every_hours_choices"] == [6, 12, 24, 168]
    put = lambda body: client.put(f"/api/agents/{aid}/schedule", headers=h, json={"enabled": True, **body})  # noqa: E731
    assert put({"every_hours": 5}).status_code == 422
    assert put({"webhook_url": "ftp://x"}).status_code == 422
    assert put({"max_drop": 0}).status_code == 422 and put({"min_pass_rate": 1.5}).status_code == 422
    before = time.time()
    s = put({"every_hours": 12, "min_pass_rate": 0.8, "webhook_url": " https://hooks.example.com/abc "}).json()
    assert s["webhook_url"] == "https://hooks.example.com/abc" and s["min_pass_rate"] == 0.8
    from datetime import datetime
    assert datetime.fromisoformat(s["next_run_at"]).timestamp() >= before + 12 * 3600 - 1  # first one an interval away
    other = signup(client, "bob@example.com")
    assert client.get(f"/api/agents/{aid}/schedule", headers=other).status_code == 404
    assert client.put(f"/api/agents/{aid}/schedule", headers=other, json={"enabled": False}).status_code == 404
    assert client.get(f"/api/agents/{aid}/alerts", headers=other).status_code == 404


def test_a_due_schedule_queues_one_retest_and_moves_on(client, monkeypatch):
    h, aid, _, _ = _setup(client, monkeypatch)
    assert schedules.tick(now=time.time()) == []  # not due yet
    first = _retest(client, h, aid, time.time() + DAY + 1)
    assert len(first) == 1 and first[0]["status"] == "done" and first[0]["summary"]["trigger"] == "schedule"
    assert first[0]["created_at"].endswith("+00:00")  # SQLite drops the zone; without it the dashboard shows UTC as local
    assert schedules.tick(now=time.time() + DAY + 2) == []  # already taken: next one is a day later
    assert _alerts(client, h, aid) == []  # nothing to compare with yet, and nothing below a floor


def test_a_drop_raises_an_alert_and_posts_the_webhook(client, monkeypatch):
    h, aid, llm, sent = _setup(client, monkeypatch, webhook_url="https://hooks.example.com/x")
    _retest(client, h, aid, time.time() + DAY + 1)
    llm["answers"] = lambda q: "It's 30 days." if q.endswith("0?") else "Sorry, I don't know."  # 1 of 4 right now
    run = _retest(client, h, aid, time.time() + 2 * DAY + 2)[0]
    assert run["pass_rate"] == 0.25
    (alert,) = _alerts(client, h, aid)
    assert alert["kind"] == "drop" and alert["run_id"] == run["id"] and alert["delivery"] == "sent"
    assert "fell from 100%" in alert["message"] and "to 25%" in alert["message"] and "p = 0.01" in alert["message"]
    assert alert["details"]["drop_points"] == 75.0 and alert["details"]["p_value"] < 0.05
    url, payload = sent[0]
    assert url == "https://hooks.example.com/x" and payload["text"].startswith("AgentForge · support: Scheduled re-test")
    assert payload["alert"]["kind"] == "drop"
    agent = client.get(f"/api/agents/{aid}", headers=h).json()
    assert agent["unseen_alerts"] == 1
    assert client.post(f"/api/agents/{aid}/alerts/seen", headers=h).status_code == 204
    assert client.get(f"/api/agents/{aid}", headers=h).json()["unseen_alerts"] == 0


def test_small_drops_and_manual_runs_do_not_alert_but_a_floor_does(client, monkeypatch):
    h, aid, llm, _ = _setup(client, monkeypatch, max_drop=30)
    _retest(client, h, aid, time.time() + DAY + 1)
    llm["answers"] = lambda q: "Sorry, I don't know." if q.endswith("0?") else "It's 30 days."  # 75%: a 25-point drop
    _retest(client, h, aid, time.time() + 2 * DAY + 2)
    assert _alerts(client, h, aid) == []  # below the 30-point threshold
    llm["answers"] = lambda q: "no"
    client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "contains"})  # manual run at 0%: no alert
    assert _alerts(client, h, aid) == []
    client.put(f"/api/agents/{aid}/schedule", headers=h, json={"enabled": True, "scorer": "contains", "max_drop": 30,
                                                               "min_pass_rate": 0.9})
    llm["answers"] = lambda q: "Sorry, I don't know." if q.endswith("0?") else "It's 30 days."
    _retest(client, h, aid, time.time() + 4 * DAY)
    (alert,) = _alerts(client, h, aid)
    # compared with the last run graded the same way (the manual 0% run): no drop, but under the floor
    assert alert["kind"] == "below_floor" and "75% on the standard tests is below your minimum of 90%" in alert["message"]


def test_failed_and_skipped_retests_alert_and_busy_agents_are_not_piled_on(client, monkeypatch):
    h, aid, _, _ = _setup(client, monkeypatch)
    working = runtime.LLM_FACTORY

    def broken(spec):
        raise RuntimeError("GROQ_API_KEY is not set")
    monkeypatch.setattr(runtime, "LLM_FACTORY", broken)  # the runtime can't be built
    run = _retest(client, h, aid, time.time() + DAY + 1)[0]
    assert run["status"] == "failed"
    alert = _alerts(client, h, aid)[0]
    assert alert["kind"] == "failed" and "could not run: RuntimeError: GROQ_API_KEY is not set" in alert["message"]
    monkeypatch.setattr(runtime, "LLM_FACTORY", working)
    monkeypatch.setattr(jobs, "kick", lambda: None)
    client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "contains"})  # still queued
    assert schedules.tick(now=time.time() + 3 * DAY) == []  # busy: skip this round rather than stack runs
    jobs.drain()
    for c in client.get(f"/api/agents/{aid}/cases", headers=h).json():
        client.patch(f"/api/agents/{aid}/cases/{c['id']}", headers=h, json={"approved": False})
    assert schedules.tick(now=time.time() + 5 * DAY) == []
    assert _alerts(client, h, aid)[0]["kind"] == "skipped" and "no approved test cases" in _alerts(client, h, aid)[0]["message"]


def test_robustness_retests_and_the_webhook_guard(client, monkeypatch):
    h, aid, _, _ = _setup(client, monkeypatch, robustness=True)
    runs = _retest(client, h, aid, time.time() + DAY + 1)
    assert [r["summary"]["fault"] for r in runs] == [None, "search_down", "doc_injection"]
    monkeypatch.undo()  # the real post_json from here on
    monkeypatch.setenv("AGENTFORGE_EMBEDDINGS", "0")

    def resolver(ip):
        return lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    assert http_tools.post_json("http://hooks.example.com/x", {}, resolver=resolver("169.254.169.254")).startswith("blocked")
    seen = []
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)))
    assert http_tools.post_json("https://hooks.example.com/x", {"text": "hi"}, client=ok, resolver=resolver("93.184.215.14")) == "sent"
    assert seen[0].method == "POST" and b'"text":"hi"' in seen[0].content.replace(b" ", b"")
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://10.0.0.1/"})))
    assert http_tools.post_json("https://hooks.example.com/x", {}, client=bad, resolver=resolver("93.184.215.14")) == "failed: HTTP 302"
