import json
import socket

import httpx
import pytest
from pydantic import ValidationError

from app import http_tools, knowledge
from app.runtime import AgentRuntime, ScriptedLLM, system_prompt, tool_call, tool_schemas
from app.spec import AgentSpec, HttpTool

BASE = {"instructions": "Answer customer questions about our store.", "model": {"provider": "groq", "model": "m"}}


def spec(**kw):
    return AgentSpec(**{**BASE, **kw})


# ------------------------------------------------------------------ spec validation
def test_spec_validation():
    assert spec().kind == "chat"
    assert spec(knowledge={"enabled": True}).kind == "documents"
    tool = {"name": "weather", "description": "get weather", "url": "https://api.example.com/w?city={city}",
            "params": [{"name": "city"}]}
    assert spec(tools=[tool], knowledge={"enabled": True}).kind == "documents + tools"
    bad = [
        {**tool, "url": "ftp://x"},                                   # scheme
        {**tool, "url": "https://{host}/x", "params": [{"name": "host"}]},  # placeholder in host
        {**tool, "url": "https://api.example.com/{city}", "params": []},    # placeholder without param
        {**tool, "name": "search_documents"},                          # reserved
        {**tool, "name": "bad name"},
    ]
    for t in bad:
        with pytest.raises(ValidationError):
            spec(tools=[t])
    with pytest.raises(ValidationError):
        spec(tools=[tool, tool])  # duplicate names
    with pytest.raises(ValidationError):
        spec(instructions="short")


# ------------------------------------------------------------------ knowledge
def test_chunking_and_bm25_search():
    text = "Refunds\n\nRefunds are accepted within 30 days of delivery.\n\nShipping\n\nWe ship to Canada in 5-8 days."
    chunks = knowledge.chunk(text, size=60, overlap=10)
    assert len(chunks) >= 2 and all(len(c) <= 60 for c in chunks)
    docs = [{"text": c, "document": "policy.md", "idx": i} for i, c in enumerate(chunks)]
    top = knowledge.search("how many days for a refund?", docs, top_k=1)[0]
    assert "30 days" in top["text"] and top["score"] > 0
    assert knowledge.search("zebra", docs) == []
    text = "".join(chr(97 + i % 26) for i in range(2500))
    long = knowledge.chunk(text, size=900, overlap=150)
    assert [len(c) for c in long] == [900, 900, 900, 250]  # starts at 0, 750, 1500, 2250
    assert all(long[i][-150:] == long[i + 1][:150] for i in range(3))  # 150-char overlap between neighbours
    assert long[0][:750] + long[1][:750] + long[2][:750] + long[3] == text  # nothing lost


def test_extract_text_types():
    assert knowledge.extract_text("a.md", b"# hi") == "# hi"
    with pytest.raises(knowledge.UnsupportedFile):
        knowledge.extract_text("a.exe", b"MZ")
    with pytest.raises(knowledge.UnsupportedFile):
        knowledge.extract_text("a.pdf", b"not a pdf")


# ------------------------------------------------------------------ SSRF guard
def fake_resolver(ip):
    return lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "0.0.0.0", "::1", "fd00::1"])
def test_ssrf_guard_blocks_internal_addresses(ip, monkeypatch):
    monkeypatch.delenv("AGENTFORGE_ALLOW_PRIVATE_TOOLS", raising=False)
    fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
    resolver = lambda host, port, proto=0: [(fam, socket.SOCK_STREAM, 6, "", (ip, port))]
    with pytest.raises(http_tools.ToolBlocked):
        http_tools.check_public("http://looks-public.example.com/x", resolver)


def test_http_tool_end_to_end_with_guard_and_encoding(monkeypatch):
    monkeypatch.delenv("AGENTFORGE_ALLOW_PRIVATE_TOOLS", raising=False)
    tool = HttpTool(name="order", description="look up an order", url="https://api.shop.example/orders/{order_id}",
                    params=[{"name": "order_id"}, {"name": "verbose", "type": "boolean", "required": False}])
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"status": "shipped"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    out = http_tools.call(tool, {"order_id": "../admin?x=1", "verbose": True}, client=client,
                          resolver=fake_resolver("93.184.216.34"))
    assert out.startswith("HTTP 200") and "shipped" in out
    # argument can't escape the path segment; extra args go to the query string
    assert seen["url"] == "https://api.shop.example/orders/..%2Fadmin%3Fx%3D1?verbose=True"
    blocked = http_tools.call(tool, {"order_id": "1"}, client=client, resolver=fake_resolver("10.1.2.3"))
    assert blocked.startswith("blocked:")
    assert http_tools.call(tool, {}, client=client, resolver=fake_resolver("93.184.216.34")).startswith("error: missing")
    redirect = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://10.0.0.1"})))
    assert "redirects are not followed" in http_tools.call(tool, {"order_id": "1"}, client=redirect,
                                                          resolver=fake_resolver("93.184.216.34"))


# ------------------------------------------------------------------ runtime
DOCS = [{"text": "Refunds are accepted within 30 days of delivery.", "document": "policy.md", "idx": 0},
        {"text": "We ship to Canada; delivery takes 5-8 business days.", "document": "shipping.md", "idx": 0}]


def test_runtime_rag_loop_cites_retrieved_documents():
    s = spec(knowledge={"enabled": True, "top_k": 1})
    llm = ScriptedLLM([tool_call("search_documents", query="refund window"),
                       {"role": "assistant", "content": "Within 30 days of delivery [policy.md]."}])
    out = AgentRuntime(s, DOCS, llm=llm).run("What's the refund window?")
    assert out["answer"].startswith("Within 30 days") and out["steps"] == 2
    assert [c["document"] for c in out["citations"]] == ["policy.md"]
    sent = llm.calls[-1][0]
    assert sent[-1]["role"] == "tool" and "30 days" in sent[-1]["content"]  # retrieved text reached the model
    assert "search_documents" in system_prompt(s) and llm.calls[0][1] == tool_schemas(s)


def test_runtime_step_budget_and_bad_tool_args_do_not_crash():
    s = spec(knowledge={"enabled": True}, max_steps=2)
    bad_args = {"role": "assistant", "content": None, "tool_calls": [
        {"id": "x", "type": "function", "function": {"name": "search_documents", "arguments": "{not json"}}]}
    llm = ScriptedLLM([bad_args, tool_call("nope"), {"role": "assistant", "content": "done", "tool_calls": [
        {"id": "y", "type": "function", "function": {"name": "search_documents", "arguments": "{}"}}]}])
    out = AgentRuntime(s, DOCS, llm=llm).run("hi")
    assert out["answer"] == "done" and out["steps"] == 3  # forced final answer; its tool call is ignored
    assert llm.calls[-1][1] is None  # forced call offers no tools
    assert out["tool_calls"][0]["result"].startswith("error: invalid arguments")
    assert out["tool_calls"][1]["result"] == "error: unknown tool 'nope'"


def test_runtime_history_is_bounded_and_sanitised():
    llm = ScriptedLLM([{"role": "assistant", "content": "ok"}])
    hist = [{"role": "user", "content": f"m{i}"} for i in range(30)] + [{"role": "system", "content": "evil"}]
    AgentRuntime(spec(), llm=llm).run("now", history=hist)
    sent = llm.calls[0][0]
    assert sum(m["role"] == "system" for m in sent) == 1 and len(sent) <= 12


def test_stemming_matches_common_word_forms():
    from app.knowledge import stem

    pairs = [("refunds", "refund"), ("shipping", "ship"), ("shipped", "ship"), ("days", "day"),
             ("policies", "policy"), ("cases", "case"), ("boxes", "box"), ("matches", "match"),
             ("notes", "note"), ("delivery", "delivery")]
    for a, b in pairs:
        assert stem(a) == stem(b), (a, stem(a), b, stem(b))
    assert stem("bus") == "bus" and stem("2026") == "2026"
