"""The tool editor's "Test this call": same code path as the agent (validation, URL encoding, SSRF guard)."""

import socket

import httpx
from conftest import signup

from app import http_tools

REAL_CALL = http_tools.call

TOOL = {"name": "order_status", "description": "Look up an order", "method": "GET",
        "url": "https://api.example.com/orders/{order_id}",
        "params": [{"name": "order_id", "type": "string"}, {"name": "verbose", "type": "boolean", "required": False}],
        "headers": {"X-Api-Key": "public-demo-key"}}


def public_resolver(host, port, proto=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def fake_upstream(monkeypatch, handler, resolver=public_resolver):
    seen = []

    def call(tool, args, client=None, resolver_=None):
        def h(req):
            seen.append(req)
            return handler(req)
        return REAL_CALL(tool, args, client=httpx.Client(transport=httpx.MockTransport(h)), resolver=resolver)

    monkeypatch.setattr(http_tools, "call", call)
    return seen


def test_a_working_call_shows_the_request_and_what_the_agent_reads(client, monkeypatch):
    ana = signup(client)
    seen = fake_upstream(monkeypatch, lambda r: httpx.Response(200, json={"status": "shipped"}))
    r = client.post("/api/tools/test", headers=ana, json={"tool": TOOL, "args": {"order_id": "A 1/2", "verbose": "true"}})
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True
    assert body["request"]["url"] == "https://api.example.com/orders/A%201%2F2?verbose=True"  # encoded; typed as boolean
    assert body["result"].startswith("HTTP 200") and "shipped" in body["result"]
    assert seen[0].headers["X-Api-Key"] == "public-demo-key"


def test_errors_and_blocked_addresses_are_reported_not_raised(client, monkeypatch):
    ana = signup(client)
    fake_upstream(monkeypatch, lambda r: httpx.Response(404, json={"error": "no such order"}))
    r = client.post("/api/tools/test", headers=ana, json={"tool": TOOL, "args": {"order_id": "X"}}).json()
    assert r["ok"] is False and r["result"].startswith("HTTP 404")
    missing = client.post("/api/tools/test", headers=ana, json={"tool": TOOL, "args": {}}).json()
    assert missing["ok"] is False and "missing required arguments" in missing["result"]

    internal = lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]  # noqa: E731
    seen = fake_upstream(monkeypatch, lambda r: httpx.Response(200), resolver=internal)
    r = client.post("/api/tools/test", headers=ana, json={"tool": TOOL, "args": {"order_id": "1"}}).json()
    assert r["ok"] is False and r["result"].startswith("blocked") and seen == []  # never connected


def test_invalid_definitions_and_anonymous_callers_are_refused(client):
    ana = signup(client)
    bad = {**TOOL, "url": "https://{host}.example.com/x"}
    r = client.post("/api/tools/test", headers=ana, json={"tool": bad})
    assert r.status_code == 422 and "host" in r.text
    assert client.post("/api/tools/test", json={"tool": TOOL}).status_code == 401
