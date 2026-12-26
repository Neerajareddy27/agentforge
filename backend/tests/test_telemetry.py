"""Live chats as OpenTelemetry traces: opt-in per agent, GenAI attributes, never test runs, never other agents."""

import json

import httpx
import pytest
from conftest import SPEC, signup
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app import evals, runtime, telemetry
from app.runtime import tool_call
from test_api import POLICY


@pytest.fixture()
def spans(monkeypatch):
    monkeypatch.setenv("AGENTFORGE_OTLP_ENDPOINT", "http://collector.example.com/v1/traces")
    exp = InMemorySpanExporter()
    telemetry.use_exporter(exp)
    yield exp
    exp.clear()


def _agent(client, h, name="support"):
    aid = client.post("/api/agents", headers=h, json={"name": name, "spec": SPEC}).json()["id"]
    client.post(f"/api/agents/{aid}/documents", headers=h, files={"file": ("policy.md", POLICY, "text/markdown")})
    return aid


def test_tracing_is_off_by_default_and_needs_an_endpoint(client, monkeypatch):
    h = signup(client)
    aid = _agent(client, h)
    monkeypatch.delenv("AGENTFORGE_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("EVALFORGE_URL", raising=False)
    t = client.get(f"/api/agents/{aid}/tracing", headers=h).json()
    inst = t.pop("instance")
    assert t == {"enabled": False, "available": False, "endpoint_host": None, "evalforge_ui": None}
    assert len(inst) == 12 and client.get(f"/api/agents/{aid}/tracing", headers=h).json()["instance"] == inst  # stable
    monkeypatch.setenv("AGENTFORGE_INSTANCE_ID", "staging")
    assert client.get(f"/api/agents/{aid}/tracing", headers=h).json()["instance"] == "staging"
    monkeypatch.delenv("AGENTFORGE_INSTANCE_ID")
    r = client.put(f"/api/agents/{aid}/tracing", headers=h, json={"enabled": True})
    assert r.status_code == 422 and "no trace endpoint" in r.json()["detail"]
    monkeypatch.setenv("EVALFORGE_URL", "http://evalforge.example.com:8123/")
    t = client.put(f"/api/agents/{aid}/tracing", headers=h, json={"enabled": True}).json()
    assert t["enabled"] and t["endpoint_host"] == "evalforge.example.com:8123"
    assert telemetry.endpoint() == "http://evalforge.example.com:8123/v1/traces"
    other = signup(client, "bob@example.com")
    assert client.put(f"/api/agents/{aid}/tracing", headers=other, json={"enabled": False}).status_code == 404


def test_a_traced_chat_becomes_one_trace_with_agent_and_tool_spans(client, scripted, spans):
    h = signup(client)
    aid = _agent(client, h)
    quiet = _agent(client, h, "quiet")  # tracing never turned on
    client.put(f"/api/agents/{aid}/tracing", headers=h, json={"enabled": True})
    scripted([tool_call("search_documents", query="refund"), {"role": "assistant", "content": "30 days [policy.md]"}])
    out = client.post(f"/api/agents/{aid}/chat", headers=h, json={"message": "refund window?"}).json()
    got = {s.name: s for s in spans.get_finished_spans()}
    assert set(got) == {"agentforge.chat", "agent.run", "execute_tool search_documents"}
    root = got["agentforge.chat"]
    assert root.parent is None and format(root.context.trace_id, "032x") == out["trace_id"]
    a = root.attributes
    assert a["agentforge.agent.id"] == aid and a["agentforge.agent.name"] == "support" and a["agentforge.agent.version"] == 1
    assert a["gen_ai.agent.name"] == "support" and a["agentforge.model"] == "groq/openai/gpt-oss-120b"
    assert a["agentforge.instance"] == client.get(f"/api/agents/{aid}/tracing", headers=h).json()["instance"]
    assert a["input.value"] == "refund window?" and a["output.value"] == "30 days [policy.md]"
    assert list(a["agentforge.citations"]) == ["policy.md #0"] and a["agentforge.tool_calls"] == 1
    tool = got["execute_tool search_documents"]
    assert tool.attributes["gen_ai.tool.name"] == "search_documents" and json.loads(tool.attributes["input.value"]) == {"query": "refund"}
    assert "Refunds are accepted" in tool.attributes["output.value"]
    assert {s.context.trace_id for s in got.values()} == {root.context.trace_id}
    assert root.resource.attributes["service.name"] == "agentforge"

    spans.clear()
    scripted([{"role": "assistant", "content": "hello"}])
    assert client.post(f"/api/agents/{quiet}/chat", headers=h, json={"message": "hi"}).json()["trace_id"] is None
    assert spans.get_finished_spans() == ()  # an agent that didn't opt in sends nothing


def test_model_calls_carry_gen_ai_usage_and_failures_mark_the_trace(client, spans, monkeypatch):
    from openai import OpenAI

    h = signup(client)
    aid = _agent(client, h)
    client.put(f"/api/agents/{aid}/tracing", headers=h, json={"enabled": True})
    completion = {"id": "x", "object": "chat.completion", "created": 0, "model": "openai/gpt-oss-120b",
                  "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "Hi there"}}],
                  "usage": {"prompt_tokens": 42, "completion_tokens": 7, "total_tokens": 49}}
    status = {"code": 200}

    def handler(req):
        return httpx.Response(status["code"], json=completion if status["code"] == 200 else {"error": {"message": "boom"}})

    def factory(spec):
        llm = runtime.OpenAICompatLLM(spec.model.provider, spec.model.model)
        llm.client = OpenAI(api_key="test", base_url="http://llm.test/v1", max_retries=0,
                            http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        return llm
    monkeypatch.setattr(runtime, "LLM_FACTORY", factory)
    assert client.post(f"/api/agents/{aid}/chat", headers=h, json={"message": "hi"}).json()["answer"] == "Hi there"
    llm_span = next(s for s in spans.get_finished_spans() if s.name == "chat openai/gpt-oss-120b")
    assert llm_span.attributes["gen_ai.operation.name"] == "chat"
    assert llm_span.attributes["gen_ai.request.model"] == "openai/gpt-oss-120b"
    assert llm_span.attributes["gen_ai.usage.input_tokens"] == 42 and llm_span.attributes["gen_ai.usage.output_tokens"] == 7

    spans.clear()
    status["code"] = 500
    assert client.post(f"/api/agents/{aid}/chat", headers=h, json={"message": "hi"}).status_code == 502
    root = next(s for s in spans.get_finished_spans() if s.name == "agentforge.chat")
    assert root.status.status_code == StatusCode.ERROR and "InternalServerError" in root.status.description


def test_test_runs_are_never_sent_as_live_traffic(client, spans, monkeypatch):
    from test_testing import RoutedLLM

    h = signup(client)
    aid = _agent(client, h)
    client.put(f"/api/agents/{aid}/tracing", headers=h, json={"enabled": True})
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "Refund window?", "expected": "30 days"})
    monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: RoutedLLM(lambda q: "30 days", lambda q, a: True))
    monkeypatch.setattr(evals, "JUDGE_LLM_FACTORY", lambda spec: RoutedLLM(lambda q: "", lambda q, a: True))
    r = client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "contains"}).json()
    assert client.get(f"/api/agents/{aid}/evals/{r['id']}", headers=h).json()["status"] == "done"
    assert spans.get_finished_spans() == ()


def test_inside_an_eval_run_spans_go_to_the_evalforge_sdk_and_accept_attributes(monkeypatch):
    """Regression: with EVALFORGE_URL set, eval runs record through the EvalForge SDK, whose spans had no set():
    every test run failed with AttributeError (found by an end-to-end run against a real EvalForge server)."""
    import evalforge
    from evalforge.client import get_client

    from conftest import SPEC as spec_dict
    from app.spec import AgentSpec

    monkeypatch.setenv("EVALFORGE_URL", "http://evalforge.test:8310")
    sent = []
    monkeypatch.setattr(get_client(), "emit", lambda span: sent.append(span))
    rt = runtime.AgentRuntime(AgentSpec.model_validate(spec_dict), [], llm=runtime.ScriptedLLM([{"role": "assistant", "content": "30 days"}]))
    with evalforge.span("eval:case-1"):
        assert rt.run("refund window?")["answer"] == "30 days"
    run = next(s for s in sent if s["name"] == "agent.run")
    assert run["meta"]["agentforge.steps"] == 1 and run["output"] == "30 days"
    assert {s["trace_id"] for s in sent} == {sent[-1]["trace_id"]}  # nested in the eval case's trace
    assert not telemetry.active()


def test_provider_account_ids_are_redacted_from_stored_errors():
    """Groq's 429 messages include the organization id; it must not end up in test results, traces or EvalForge."""
    msg = "RateLimitError: Rate limit reached in organization `org_01abcdefghijklmnop` service tier on_demand; key gsk_ABCDEFGH1234"
    out = telemetry.redact(msg)
    assert "org_01abcdefghijklmnop" not in out and "gsk_ABCDEFGH1234" not in out and out.startswith("RateLimitError")
    assert evals.redact is telemetry.redact and telemetry.redact(None) is None
