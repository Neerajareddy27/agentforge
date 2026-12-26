import json

from conftest import SPEC, signup

from app import evals, runtime
from test_api import POLICY


def _agent(client, h, spec=SPEC):
    aid = client.post("/api/agents", headers=h, json={"name": "support", "spec": spec}).json()["id"]
    client.post(f"/api/agents/{aid}/documents", headers=h, files={"file": ("policy.md", POLICY, "text/markdown")})
    return aid


def test_cases_crud_upload_and_limits(client):
    h = signup(client)
    aid = _agent(client, h)
    assert client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "Refund window?", "expected": "30 days"}).status_code == 201
    jsonl = b'{"input": "Ship to Canada?", "expected": "yes"}\n{"input": "Delivery time?", "expected": "5-8 business days"}\n'
    assert client.post(f"/api/agents/{aid}/cases/upload", headers=h, files={"file": ("c.jsonl", jsonl, "text/plain")}).json() == {"added": 2}
    csvdata = b"input,expected\nUnused items only?,yes\n"
    assert client.post(f"/api/agents/{aid}/cases/upload", headers=h, files={"file": ("c.csv", csvdata, "text/csv")}).json() == {"added": 1}
    assert client.post(f"/api/agents/{aid}/cases/upload", headers=h, files={"file": ("c.jsonl", b'{"expected": "x"}', "text/plain")}).status_code == 422
    assert client.post(f"/api/agents/{aid}/cases/upload", headers=h, files={"file": ("c.jsonl", b"{bad", "text/plain")}).status_code == 422
    cases = client.get(f"/api/agents/{aid}/cases", headers=h).json()
    assert [c["source"] for c in cases] == ["manual", "uploaded", "uploaded", "uploaded"]
    bob = signup(client, "bob@example.com")
    assert client.get(f"/api/agents/{aid}/cases", headers=bob).status_code == 404
    assert client.patch(f"/api/agents/{aid}/cases/{cases[0]['id']}", headers=bob, json={"approved": False}).status_code == 404
    assert client.patch(f"/api/agents/{aid}/cases/{cases[0]['id']}", headers=h, json={"expected": "30 days of delivery"}).json()["expected"] == "30 days of delivery"


def test_generated_cases_start_unapproved_and_keep_their_source(client, scripted):
    h = signup(client)
    aid = _agent(client, h)
    llm = scripted([{"role": "assistant", "content": 'Sure: [{"question": "How long do I have to return an item?", '
                                                     '"answer": "30 days from delivery"}, {"question": "", "answer": "x"}]'}])
    r = client.post(f"/api/agents/{aid}/cases/generate", headers=h, json={"n": 2})
    # one short document = one chunk, so both questions are requested from it; the empty one is dropped, not invented
    assert r.status_code == 201 and r.json()["drafted"] == 1
    assert "write 2 realistic questions" in llm.calls[0][0][0]["content"]
    (c,) = client.get(f"/api/agents/{aid}/cases", headers=h).json()
    assert c["source"] == "generated" and c["approved"] is False and c["meta"]["source_document"] == "policy.md"
    # unapproved drafts don't count for evals
    assert client.post(f"/api/agents/{aid}/evals", headers=h, json={}).status_code == 422
    client.patch(f"/api/agents/{aid}/cases/{c['id']}", headers=h, json={"approved": True})
    empty = client.post("/api/agents", headers=h, json={"name": "nodocs", "spec": SPEC}).json()["id"]
    assert client.post(f"/api/agents/{empty}/cases/generate", headers=h, json={"n": 2}).status_code == 422


class RoutedLLM:
    """Fake model that plays both roles: the agent (answers from retrieved text) and the judge (compares)."""

    def __init__(self, answers, judge_says, fail_on=None):
        self.answers, self.judge_says, self.fail_on, self.calls = answers, judge_says, fail_on, 0

    def chat(self, messages, tools=None):
        self.calls += 1
        text = messages[-1]["content"] if isinstance(messages[-1].get("content"), str) else ""
        if text.startswith("You grade"):
            q = text.split("QUESTION: ")[1].split("\n")[0]
            ok = self.judge_says(q, text.split("ANSWER: ")[1])
            return {"role": "assistant", "content": json.dumps({"score": int(ok), "reason": "fake judge"})}
        q = messages[-1]["content"]
        if self.fail_on and self.fail_on(q):
            class RateLimitError(Exception):
                status_code = 429
            raise RateLimitError("429 slow down")
        return {"role": "assistant", "content": self.answers(q)}


def test_eval_run_with_judge_trials_and_errored_runs(client, monkeypatch):
    h = signup(client)
    aid = _agent(client, h)
    for q, e in [("Refund window?", "30 days"), ("Ship to Canada?", "yes"), ("Delivery time?", "5-8 business days")]:
        client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": q, "expected": e})
    answers = {"Refund window?": "Within 30 days of delivery.", "Ship to Canada?": "Yes, we do.",
               "Delivery time?": "About two weeks."}  # wrong
    fake = RoutedLLM(lambda q: answers.get(q, "?"), judge_says=lambda q, a: "two weeks" not in a)
    monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: fake)
    monkeypatch.setattr(evals, "JUDGE_LLM_FACTORY", lambda spec: fake)
    r = client.post(f"/api/agents/{aid}/evals", headers=h, json={"trials": 2}).json()
    run = client.get(f"/api/agents/{aid}/evals/{r['id']}", headers=h).json()  # background task already ran
    assert run["status"] == "done" and run["version"] == 1, run["error"]
    assert run["pass_rate"] == 2 / 3 and run["n_cases"] == 3 and len(run["results"]) == 6
    lo, hi = run["summary"]["pass_rate_ci"]
    assert lo < 2 / 3 < hi
    wrong = [x for x in run["results"] if x["status"] == "failed"]
    assert {x["input"] for x in wrong} == {"Delivery time?"} and wrong[0]["reason"] == "fake judge"
    assert run["summary"]["comparison"] is None  # no EvalForge server configured in tests

    # a provider rate-limit during one case is 'errored' (infra), not a wrong answer
    flaky = RoutedLLM(lambda q: answers[q], judge_says=lambda q, a: True, fail_on=lambda q: q == "Ship to Canada?")
    monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: flaky)
    monkeypatch.setattr(evals, "JUDGE_LLM_FACTORY", lambda spec: flaky)
    r2 = client.post(f"/api/agents/{aid}/evals", headers=h, json={}).json()
    run2 = client.get(f"/api/agents/{aid}/evals/{r2['id']}", headers=h).json()
    assert run2["summary"]["errored_runs"] == 1 and run2["pass_rate"] == 1.0  # 2 scored cases, both pass
    assert [x["status"] for x in run2["results"] if x["input"] == "Ship to Canada?"] == ["errored"]
    listing = client.get(f"/api/agents/{aid}/evals", headers=h).json()
    assert [x["id"] for x in listing] == [r2["id"], r["id"]] and listing[0]["results"] is None
    agent = client.get(f"/api/agents/{aid}", headers=h).json()
    assert agent["last_eval"]["id"] == r2["id"] and agent["n_test_cases"] == 3


def test_contains_scorer_and_eval_validation(client, monkeypatch):
    h = signup(client)
    aid = _agent(client, h)
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "Refund window?", "expected": "30 days"})
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "No expected answer"})
    assert client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "contains"}).status_code == 422
    assert client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "vibes"}).status_code == 422
    assert client.post(f"/api/agents/{aid}/evals", headers=h, json={"version": 7}).status_code == 404
    cases = client.get(f"/api/agents/{aid}/cases", headers=h).json()
    client.delete(f"/api/agents/{aid}/cases/{cases[1]['id']}", headers=h)
    monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: RoutedLLM(lambda q: "It's 30 days.", lambda q, a: True))
    r = client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "contains"}).json()
    assert client.get(f"/api/agents/{aid}/evals/{r['id']}", headers=h).json()["pass_rate"] == 1.0


def test_eval_job_failure_is_recorded_not_raised(client, monkeypatch):
    h = signup(client)
    aid = _agent(client, h)
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "q", "expected": "a"})
    monkeypatch.delenv("GROQ_API_KEY")  # the runtime can't be built
    r = client.post(f"/api/agents/{aid}/evals", headers=h, json={}).json()
    run = client.get(f"/api/agents/{aid}/evals/{r['id']}", headers=h).json()
    assert run["status"] == "failed" and "GROQ_API_KEY" in run["error"]


def test_no_traces_leave_the_process_without_an_evalforge_server():
    import os

    import evalforge.client as efc

    assert os.environ.get("EVALFORGE_DISABLED") == "1"
    efc._client = None  # fresh client, as in a new process
    assert efc.get_client().enabled is False


def test_draft_cases_spreads_requests_and_skips_bad_replies():
    chunks = [{"text": f"passage {i}", "document": f"d{i % 2}.md", "idx": i} for i in range(3)]
    replies = iter([{"role": "assistant", "content": json.dumps([{"question": f"q{i}", "answer": "a"} for i in range(2)])},
                    {"role": "assistant", "content": "not json"},
                    {"role": "assistant", "content": json.dumps([{"question": "q9", "answer": "a"}] * 5)}])

    class L:
        calls = []
        def chat(self, messages, tools=None):
            L.calls.append(messages[0]["content"])
            return next(replies)

    out = evals.draft_cases(L(), chunks, n=5, seed=1)
    assert all("write 2 realistic questions" in c for c in L.calls)  # ceil(5 / 3 chunks) per chunk
    assert len(out) == 4 and {o["meta"]["source_document"] for o in out} <= {"d0.md", "d1.md"}


def test_near_duplicate_drafts_are_skipped():
    # the two duplicate pairs a real Gemini run produced
    existing = [("What are the chat support hours?", "8am to 8pm Eastern, Monday to Saturday"),
                ("How long do customers have to return items for a full refund?", "Items can be returned within 45 days of delivery.")]
    assert evals.is_near_duplicate("What are the support hours?", "8am to 8pm Eastern, Monday to Saturday", existing)
    assert evals.is_near_duplicate("What is the return window for items?", "Within 45 days of delivery.", existing)
    # genuinely different questions that share words survive
    assert not evals.is_near_duplicate("Is support available on Sundays?", "No, support is available Monday to Saturday.", existing)
    assert not evals.is_near_duplicate("How can I contact support?", "By chat", existing)
    assert not evals.is_near_duplicate("What is the warranty period for footwear?", "1 year.", existing)


def test_grounded_judge_sees_the_documents_and_the_rule():
    seen = []

    class L:
        def chat(self, messages, tools=None):
            seen.append(messages[0]["content"])
            return {"role": "assistant", "content": '{"score": 0, "reason": "invents a phone number"}'}

    chunks = [{"text": "Support is available by chat from 8am to 8pm.", "document": "p.md", "idx": 0},
              {"text": "Footwear has a 1-year warranty.", "document": "p.md", "idx": 1}]
    refs = evals.references_for(["How can I contact support?"], chunks)
    assert "by chat" in refs["How can I contact support?"] and "warranty" not in refs["How can I contact support?"]
    out = {"answer": "Call 1-800-555-0199 or chat with us."}
    assert evals.make_judge(L(), refs)(out, "By chat", "How can I contact support?") == 0.0
    assert "REFERENCE:" in seen[0] and "supported by the REFERENCE" in seen[0] and out["judge_reason"] == "invents a phone number"
    evals.make_judge(L())(dict(out), "By chat", "How can I contact support?")  # no documents: ungrounded
    assert "REFERENCE" not in seen[1]
    assert evals.references_for(["q"], []) == {}


def test_baseline_is_the_previous_version_graded_the_same_way(client):
    from sqlalchemy import select

    from app import models
    from app.db import SessionLocal

    h = signup(client)
    aid = _agent(client, h)
    client.post(f"/api/agents/{aid}/versions", headers=h, json={"spec": {**SPEC, "max_steps": 5}})
    client.post(f"/api/agents/{aid}/versions", headers=h, json={"spec": {**SPEC, "max_steps": 4}})
    with SessionLocal() as db:
        v = {x.number: x for x in db.scalars(select(models.AgentVersion).where(models.AgentVersion.agent_id == aid))}

        def mk(version, scorer="judge", grounded=True, exp=1):
            r = models.EvalRun(agent_id=aid, version_id=v[version].id, status="done", evalforge_experiment_id=exp,
                               summary={"scorer": scorer, "grounded": grounded})
            db.add(r)
            db.flush()
            return r

        v1 = mk(1)
        v2_old_judge = mk(2, grounded=False)
        v2 = mk(2)
        current = models.EvalRun(agent_id=aid, version_id=v[3].id, status="running")
        db.add(current)
        db.flush()
        same = {"scorer": "judge", "grounded": True}
        assert evals.pick_baseline(db, current, v[3], same).id == v2.id  # closest earlier version, same grading
        assert evals.pick_baseline(db, current, v[3], {"scorer": "judge", "grounded": False}).id == v2_old_judge.id
        assert evals.pick_baseline(db, current, v[3], {"scorer": "contains", "grounded": False}) is None  # never compare across scorers
        regrade_v1 = models.EvalRun(agent_id=aid, version_id=v[1].id, status="running")
        db.add(regrade_v1)
        db.flush()
        assert evals.pick_baseline(db, regrade_v1, v[1], same).id == v2.id  # no earlier version: closest later one
        assert v1.id  # (kept for clarity: v1's own runs are never its baseline)


def test_grounded_judge_accepts_facts_from_the_agents_own_tool_results():
    """Docs + tools agents: an order status from the order API is not in the documents, but it is not invented."""
    seen = []

    class Judge:
        def chat(self, messages, tools=None):
            seen.append(messages[-1]["content"])
            return {"role": "assistant", "content": '{"score": 1, "reason": "ok"}'}

    judge = evals.make_judge(Judge(), {"Where is A1?": "Refunds within 45 days."})
    out = {"answer": "Shipped with DHL.", "tool_calls": [
        {"name": "search_documents", "arguments": "{}", "result": "Refunds within 45 days."},
        {"name": "order_status", "arguments": '{"order_id": "A1"}', "result": 'HTTP 200\n{"carrier": "DHL"}'}]}
    judge(out, "Shipped with DHL", "Where is A1?")
    prompt = seen[0]
    assert "TOOL RESULTS:\norder_status" in prompt and '"carrier": "DHL"' in prompt and "count as supported" in prompt
    assert prompt.count("Refunds within 45 days.") == 1  # document search results are not duplicated as tool results


def test_contains_ignores_unicode_spacing_and_dashes():
    """Real gpt-oss-120b answers write "30\u202fdays" (narrow no-break space): a plain substring test scored every
    correct answer as wrong in an end-to-end run."""
    assert evals.contains({"answer": "Returns within 30\u202fdays of delivery."}, "30 days") == 1.0
    assert evals.contains({"answer": "a 30\u2011day window"}, "30-day") == 1.0
    assert evals.contains({"answer": "Within  30\n days"}, "30 DAYS") == 1.0
    assert evals.contains({"answer": "Within 3 days"}, "30 days") == 0.0
