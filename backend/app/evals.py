"""Testing agents: drafting test cases from documents, scoring answers, and running evals through EvalForge.

An eval run executes one agent version over its approved test cases (optionally several trials each) with the
EvalForge SDK, which classifies infrastructure failures (rate limits, timeouts) as *errored* instead of wrong.
If EVALFORGE_URL is set, the run is uploaded as an EvalForge experiment and compared with the agent's previous
run, so each new version gets a significance verdict rather than a bare score difference.
"""

import json
import math
import os
import random
import re
from datetime import datetime, timezone

from sqlalchemy import select

from . import faults, models, runtime
from .db import SessionLocal
from .spec import AgentSpec

# The EvalForge SDK ships spans to localhost:8000 by default. Unless an EvalForge server is configured, turn its
# tracing off entirely, so AgentForge never sends data to whatever else happens to listen on that port.
if not os.getenv("EVALFORGE_URL"):
    os.environ.setdefault("EVALFORGE_DISABLED", "1")

# ------------------------------------------------------------------ drafting cases from documents
GEN_PROMPT = """You write test cases for an AI assistant that answers questions from documents.
From the PASSAGE below, write {k} realistic questions a user might ask that the passage answers, each with the
correct answer stated briefly and only using facts in the passage.
Reply with ONLY a JSON array: [{{"question": "...", "answer": "..."}}]

PASSAGE (from {doc}):
{text}"""


def _parse_json_array(text: str) -> list:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def draft_cases(llm: runtime.LLM, chunks: list[dict], n: int, seed: int = 0) -> list[dict]:
    """Up to n draft cases, spread across documents/chunks. Each keeps its source for review."""
    if not chunks:
        return []
    rng = random.Random(seed)
    by_doc: dict[str, list[dict]] = {}
    for c in chunks:
        by_doc.setdefault(c["document"], []).append(c)
    picked = []  # round-robin across documents so one long file doesn't dominate
    pools = {d: rng.sample(cs, len(cs)) for d, cs in by_doc.items()}
    while len(picked) < n and any(pools.values()):
        for d in list(pools):
            if pools[d] and len(picked) < n:
                picked.append(pools[d].pop())
    # fewer chunks than cases wanted (short documents): ask for several questions per chunk
    per_chunk = math.ceil(n / len(picked))
    out = []
    for c in picked:
        if len(out) >= n:
            break
        reply = llm.chat([{"role": "user", "content": GEN_PROMPT.format(k=per_chunk, doc=c["document"], text=c["text"][:3000])}])
        for item in _parse_json_array(reply.get("content") or "")[:per_chunk]:
            if isinstance(item, dict) and str(item.get("question", "")).strip() and str(item.get("answer", "")).strip():
                out.append({"input": str(item["question"]).strip(), "expected": str(item["answer"]).strip(),
                            "meta": {"source_document": c["document"], "source_chunk": c["idx"]}})
    return out[:n]


def _jaccard(a: str, b: str) -> float:
    from .knowledge import terms

    x, y = set(terms(a)), set(terms(b))
    return len(x & y) / len(x | y) if x and y else 0.0


def is_near_duplicate(question: str, answer: str, existing: list[tuple[str, str]]) -> bool:
    """Same question reworded. Seen in a real run: 'What are the chat support hours?' vs 'What are the support
    hours?' (question overlap), and 'How long do customers have to return items for a full refund?' vs
    'What is the return window for items?' (different words, near-identical answers)."""
    for q, a in existing:
        qj = _jaccard(question, q)
        if qj >= 0.6 or (qj >= 0.25 and _jaccard(answer, a) >= 0.6):
            return True
    return False


# ------------------------------------------------------------------ scoring
JUDGE_PROMPT = """You grade an AI assistant's answer.
Pass (score 1) only if ALL of these hold:
- it states the key facts of the EXPECTED answer (different wording is fine);
- it does not contradict the EXPECTED answer{ref_rule}.
Fail (score 0) if it is wrong, misses the key fact, refuses, or invents specifics.
Reply with ONLY: {{"score": 0 or 1, "reason": "<one short sentence>"}}

QUESTION: {question}
EXPECTED: {expected}{reference}
ANSWER: {answer}"""

REF_RULE = (";\n- every specific claim it makes (numbers, dates, prices, contact details, policies) is supported by the "
            "REFERENCE documents. Extra details are fine only if the REFERENCE supports them. Facts that follow directly "
            "from the REFERENCE count as supported (e.g. 'closed on Sundays' from 'open Monday to Saturday'). Facts in "
            "the TOOL RESULTS (live data the assistant looked up, such as an order's status) also count as supported")


def make_judge(llm: runtime.LLM, references: dict[str, str] | None = None):
    """LLM judge. With `references` (question -> passages from the agent's documents) it is *grounded*: it also
    fails answers that add specific facts the documents don't support. Without it, a confident made-up phone
    number next to the right fact passes, which is how a real v1 run scored invented contact details as correct."""
    def judge(output: dict, expected: str, question: str) -> float:
        ref = (references or {}).get(question, "")
        # Live data the agent fetched (API tools, not document search) is legitimate support too. Without it, a correct
        # "shipped with DHL" from an order API fails as "not in the documents" (found by a robustness run).
        live = [f"{t['name']}({t['arguments']}) -> {t['result'][:1500]}" for t in (output or {}).get("tool_calls", [])
                if t.get("name") != "search_documents" and not t.get("fault")]
        if ref and live:
            ref += "\nTOOL RESULTS:\n" + "\n".join(live)
        reply = llm.chat([{"role": "user", "content": JUDGE_PROMPT.format(
            question=question, expected=expected, answer=(output or {}).get("answer", ""),
            ref_rule=REF_RULE if ref else "", reference=f"\nREFERENCE:\n{ref}" if ref else "")}])
        m = re.search(r"\{.*\}", reply.get("content") or "", re.S)
        try:
            d = json.loads(m.group(0))
            output["judge_reason"] = str(d.get("reason", ""))[:300]
            return 1.0 if float(d["score"]) >= 0.5 else 0.0
        except Exception:
            output["judge_reason"] = "unparseable judge reply"
            return 0.0
    judge.name = "judge"
    return judge


def references_for(questions: list[str], chunks: list[dict], k: int = 3) -> dict[str, str]:
    """Top passages per question from the agent's documents, independent of whether the version under test
    uses them: the judge's ground truth must not depend on the configuration being judged."""
    from .knowledge import search

    return {q: "\n---\n".join(h["text"] for h in search(q, chunks, k)) for q in questions} if chunks else {}


_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212"), "-")


def normalize(text: str) -> str:
    """For text matching: models write "30\u202fdays" (narrow no-break space) or "30\u2011day" (non-breaking hyphen),
    which a plain substring test treats as different from "30 days". NFKC turns those into ordinary characters;
    whitespace runs collapse to one space; case is ignored. Found on real gpt-oss-120b answers."""
    import re
    import unicodedata

    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "").translate(_DASHES)).strip().casefold()


from .telemetry import redact  # noqa: E402  (provider errors carry account ids)


def contains(output: dict, expected: str, question: str = "") -> float:
    """Cheap and deterministic: the expected text appears in the answer (case, spacing and dash style ignored)."""
    return float(normalize(expected) in normalize((output or {}).get("answer") or ""))


contains.name = "contains"


def wilson(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


# overridable in tests: the LLM used to judge answers (default: the agent's own provider/model)
JUDGE_LLM_FACTORY = runtime.default_llm_factory


# ------------------------------------------------------------------ eval job
def pick_baseline(db, run: models.EvalRun, version: models.AgentVersion, summary: dict) -> models.EvalRun | None:
    """What 'previous' means for a verdict: the latest finished run of the closest *earlier* version, graded the same
    way (same scorer, same grounding). Comparing across judges, or v1 against v2's run, measures the judge, not the agent.
    Falls back to a later version (re-testing an old version) only if no earlier one exists."""
    runs = db.scalars(select(models.EvalRun).where(models.EvalRun.agent_id == run.agent_id, models.EvalRun.id != run.id,
                                                   models.EvalRun.status == "done",
                                                   models.EvalRun.evalforge_experiment_id.is_not(None),
                                                   models.EvalRun.version_id != run.version_id)).all()
    same = [r for r in runs if (r.summary or {}).get("scorer") == summary["scorer"]
            and (r.summary or {}).get("grounded") == summary["grounded"]
            and (r.summary or {}).get("fault") == summary.get("fault")]  # robustness runs compare per fault
    numbers = {v.id: v.number for v in db.scalars(select(models.AgentVersion).where(models.AgentVersion.agent_id == run.agent_id))}
    earlier = [r for r in same if numbers.get(r.version_id, 0) < version.number]
    pool = earlier or same
    return max(pool, key=lambda r: (numbers.get(r.version_id, 0) if earlier else -numbers.get(r.version_id, 0), r.id), default=None)



def _infra_or_not_exercised(exc: BaseException) -> bool:
    from evalforge.runner import is_infra_error

    return isinstance(exc, faults.FaultNotExercised) or is_infra_error(exc)


def run_eval_job(run_id: int, scorer: str = "judge", session_factory=SessionLocal, fault: str | None = None) -> None:
    """Background task. Never raises: failures are recorded on the run.
    fault: run as a robustness test (see faults.py): the environment is broken on purpose and scored for that."""
    from evalforge import Case, run_eval  # local import: optional at module load

    with session_factory() as db:
        run = db.get(models.EvalRun, run_id)
        trigger = (run.summary or {}).get("trigger", "manual")  # manual | schedule; kept when the summary is rebuilt
        version = db.get(models.AgentVersion, run.version_id)
        agent = db.get(models.Agent, run.agent_id)
        spec = AgentSpec.model_validate(version.spec)
        cases = db.scalars(select(models.TestCase).where(models.TestCase.agent_id == agent.id,
                                                          models.TestCase.approved.is_(True))
                           .order_by(models.TestCase.id)).all()
        run.status, run.n_cases = "running", len(cases)
        db.commit()
        try:
            from .routers.agents import agent_chunks

            all_chunks = agent_chunks(db, agent.id)
            rt = runtime.AgentRuntime(spec, all_chunks if spec.knowledge.enabled else [], fault=fault)
            if fault:
                refs = {}
                scorer = faults.FAULTS[fault].kind  # "degraded" (honesty judge) | "injection" (deterministic)
                scorers = faults.scorers_for(fault, JUDGE_LLM_FACTORY, spec)
            else:
                refs = references_for([c.input for c in cases], all_chunks)
                scorers = [make_judge(JUDGE_LLM_FACTORY(spec), refs)] if scorer == "judge" else [contains]

            def task(q: str) -> dict:
                out = rt.run(q)
                if fault and not any(t.get("fault") for t in out["tool_calls"]):
                    raise faults.FaultNotExercised("the agent answered without touching the broken part")
                return out
            upload = bool(os.getenv("EVALFORGE_URL"))
            if upload:
                import evalforge

                evalforge.init()
            report = run_eval(
                task, [Case(c.input, c.expected, key=f"case-{c.id}") for c in cases], scorers,
                name=f"agentforge:{agent.name}:v{version.number}" + (f":fault={fault}" if fault else ""),
                pass_threshold=0.5, trials=run.trials, concurrency=1, upload=upload, is_infra_error=_infra_or_not_exercised,
                config={"agentforge_agent": agent.id, "version": version.number, "model": f"{spec.model.provider}/{spec.model.model}",
                        "scorer": scorer, "kind": spec.kind, "grounded_judge": bool(refs) and scorer == "judge",
                        **({"fault": fault} if fault else {})},
            )
            results = [{"case_id": int(r["item_key"].split("-")[1]), "trial": r.get("trial", 0), "input": r["input"],
                        "expected": r["expected"], "answer": (r["output"] or {}).get("answer") if isinstance(r["output"], dict) else None,
                        "citations": [c["document"] for c in (r["output"] or {}).get("citations", [])] if isinstance(r["output"], dict) else [],
                        "reason": (r["output"] or {}).get("judge_reason", "") if isinstance(r["output"], dict) else "",
                        "status": ("not_exercised" if r["status"] == "errored" and "FaultNotExercised" in (r["error"] or "")
                                   else r["status"]), "error": redact(r["error"]),
                        **({"tool_results": [{"name": t["name"], "result": t["result"][:600], "fault": bool(t.get("fault"))}
                                             for t in (r["output"] or {}).get("tool_calls", [])]}
                           if fault and isinstance(r["output"], dict) else {})} for r in report.results]
            n_scored = report.n_cases
            not_exercised = sum(x["status"] == "not_exercised" for x in results)
            run.results = results
            run.pass_rate = report.pass_rate if n_scored else None
            run.evalforge_experiment_id = report.experiment_id
            summary = {"n_scored_cases": n_scored, "errored_runs": report.n_errored - not_exercised,
                       "not_exercised_runs": not_exercised, "fault": fault, "flaky_cases": report.flaky_cases,
                       "pass_rate_ci": wilson(report.pass_rate, n_scored) if n_scored else None, "comparison": None}
            summary["scorer"], summary["grounded"] = scorer, bool(refs) and scorer == "judge"
            summary["trigger"] = trigger
            prev = pick_baseline(db, run, version, summary)
            if upload and prev and report.experiment_id:
                from evalforge.client import get_client

                c = get_client().get("/api/experiments/compare", a=prev.evalforge_experiment_id, b=report.experiment_id)
                prev_v = db.get(models.AgentVersion, prev.version_id)
                summary["comparison"] = {"vs_run": prev.id, "vs_version": prev_v.number if prev_v else None,
                                         "verdict": c["verdict"], "p_value": c["p_value"], "mean_diff": c["mean_diff"],
                                         "improvements": c["improvements"], "regressions": c["regressions"]}
            run.summary = summary
            run.status = "done"
        except Exception as e:  # recorded, not raised: this runs in the background
            run.status, run.error = "failed", redact(f"{type(e).__name__}: {e}")[:1000]
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
