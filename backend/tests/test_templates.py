"""Agent templates: the incident-triage agent from ai-sre-agent, created in one click."""

import socket

import httpx
from conftest import signup

from app import faults, runtime, templates
from app.runtime import tool_call
from app.spec import AgentSpec

MODEL = {"provider": "groq", "model": "openai/gpt-oss-120b"}


def test_templates_are_listed_with_their_settings(client):
    h = signup(client)
    (t,) = client.get("/api/templates", headers=h).json()
    assert t["id"] == "incident-triage" and t["n_cases"] == 20 and t["scorer"] == "contains"
    assert t["tools"] == ["get_service_health", "get_logs", "get_metrics", "get_recent_deploys"]
    assert t["settings"][0]["key"] == "INCIDENT_API" and t["settings"][0]["default"].startswith("http")
    assert client.get("/api/templates").status_code == 401


def test_creating_from_the_template_gives_a_ready_agent_with_approved_cases(client):
    h = signup(client)
    r = client.post("/api/templates/incident-triage", headers=h,
                    json={**MODEL, "settings": {"INCIDENT_API": "https://incidents.example.com/"}})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["name"] == "Incident triage" and a["kind"] == "tools" and a["n_test_cases"] == 20
    spec = a["latest_version"]["spec"]
    assert spec["tools"][1]["url"] == "https://incidents.example.com/incidents/{incident}/logs"  # trailing / dropped
    assert spec["max_steps"] == 10 and "Root cause: <category>" in spec["instructions"]
    cases = client.get(f"/api/agents/{a['id']}/cases", headers=h).json()
    assert all(c["approved"] and c["source"] == "template" for c in cases)
    assert cases[0]["expected"].startswith("Root cause: ") and cases[0]["input"].startswith("ALERT [incident inc-")
    assert cases[0]["meta"]["template"] == "incident-triage" and "scenario" in cases[0]["meta"]
    # its API tools make every API fault applicable, so the robustness tests run on it as on any agent
    assert {"tool_down", "tool_timeout", "tool_bad_data", "tool_injection"} <= set(
        faults.applicable(AgentSpec.model_validate(spec)))


def test_template_input_is_checked(client):
    h = signup(client)
    bad = client.post("/api/templates/incident-triage", headers=h, json={**MODEL, "settings": {"INCIDENT_API": "ftp://x"}})
    assert bad.status_code == 422 and "Incident API address" in bad.json()["detail"]
    assert client.post("/api/templates/nope", headers=h, json=MODEL).status_code == 404
    other = client.post("/api/templates/incident-triage", headers=h, json={"provider": "gemini", "model": "x"})
    assert other.status_code == 422  # provider not configured on this server
    default = client.post("/api/templates/incident-triage", headers=h, json={**MODEL, "name": "On-call bot"}).json()
    assert default["name"] == "On-call bot"
    assert default["latest_version"]["spec"]["tools"][0]["url"].startswith(templates.load()["incident-triage"]["settings"][0]["default"])


def test_the_agent_calls_the_incident_api_with_the_alerts_incident_id():
    t = templates.load()["incident-triage"]
    spec = AgentSpec.model_validate({**templates.fill(t, {"INCIDENT_API": "https://incidents.example.com"}), "model": MODEL})
    seen = []

    def api(req):
        seen.append(str(req.url))
        return httpx.Response(200, json=["2026-12-21T10:37:32Z ERROR checkout-api java.lang.OutOfMemoryError: Java heap space"])
    llm = runtime.ScriptedLLM([tool_call("get_logs", incident="inc-e55ee5", service="checkout-api"),
                               {"role": "assistant", "content": "Heap exhaustion; raise the heap and fix the leak.\nRoot cause: memory_leak"}])
    rt = runtime.AgentRuntime(spec, [], llm=llm, http_client=httpx.Client(transport=httpx.MockTransport(api)),
                              resolver=lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))])
    out = rt.run(t["cases"][0]["input"])
    assert seen == ["https://incidents.example.com/incidents/inc-e55ee5/logs?service=checkout-api"]
    assert out["answer"].endswith("Root cause: memory_leak") and "OutOfMemoryError" in out["tool_calls"][0]["result"]
