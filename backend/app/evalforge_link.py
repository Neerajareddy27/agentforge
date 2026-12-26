"""Bring reviewed failures back from EvalForge as draft test cases (the "improve" end of build → watch → improve).

An agent with Live monitoring sends its chats to EvalForge (telemetry.py). There, monitors flag suspicious answers
and a person reviews them; an answer marked wrong, with the reviewer's correct answer, is exactly the test case the
agent was missing. AgentForge *pulls* those (GET /api/review-items/failed?attr=agentforge.agent.id:<id>) rather than
EvalForge pushing them: no AgentForge credentials are stored in EvalForge, and the agent's owner decides when to
import. Imported cases start as drafts, like every other suggested case: a person approves them before they count.
"""

import os

import httpx

from . import evals, models

TIMEOUT_S = 10


def base_url() -> str:
    return os.getenv("EVALFORGE_URL", "").strip().rstrip("/")


def _get(url: str, params: list[tuple[str, str]]) -> list[dict]:
    r = httpx.get(url, params=params, timeout=TIMEOUT_S)
    r.raise_for_status()
    return r.json()


FETCH = _get  # overridable in tests


class LinkError(Exception):
    pass


def imported_items(db, agent_id: int) -> set[int]:
    from sqlalchemy import select

    return set(db.scalars(select(models.EvalForgeImport.item_id).where(models.EvalForgeImport.agent_id == agent_id)))


def fetch_failures(db, agent_id: int) -> list[dict]:
    from .instance import instance_id

    base = base_url()
    if not base:
        raise LinkError("EvalForge is not connected: set EVALFORGE_URL on the server")
    try:  # this installation's agent only: another AgentForge sending to the same EvalForge has its own agent #N
        return FETCH(f"{base}/api/review-items/failed", [("attr", f"agentforge.instance:{instance_id(db)}"),
                                                         ("attr", f"agentforge.agent.id:{agent_id}"), ("limit", "500")])
    except httpx.HTTPStatusError as e:
        raise LinkError(f"EvalForge answered HTTP {e.response.status_code}") from e
    except (httpx.HTTPError, ValueError) as e:
        raise LinkError(f"could not reach EvalForge: {type(e).__name__}") from e


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, dict) and len(v) == 1:  # a single-argument call recorded as {"q": "..."}
        return _text(next(iter(v.values())))
    import json

    return json.dumps(v, ensure_ascii=False)


def pending(db, agent_id: int) -> list[dict]:
    """Reviewed failures for this agent that haven't been imported yet."""
    done = imported_items(db, agent_id)
    return [f for f in fetch_failures(db, agent_id) if int(f["item_id"]) not in done and _text(f.get("input")).strip()]


def import_failures(db, agent: models.Agent, room: int) -> dict:
    """Create draft cases from new reviewed failures (at most `room`). Returns counts for the UI."""
    from sqlalchemy import select

    new = pending(db, agent.id)
    existing = [(c.input, c.expected) for c in db.scalars(select(models.TestCase).where(models.TestCase.agent_id == agent.id))]
    added, duplicates, no_answer = 0, 0, 0
    for f in new:
        item = int(f["item_id"])
        question = _text(f.get("input")).strip()[:4000]
        expected = _text(f.get("correct_answer")).strip()[:4000]
        if evals.is_near_duplicate(question, expected, existing):
            duplicates += 1
            db.add(models.EvalForgeImport(agent_id=agent.id, item_id=item, outcome="duplicate"))
            continue
        if added >= room:
            break
        case = models.TestCase(agent_id=agent.id, input=question, expected=expected, source="evalforge", approved=False,
                               meta={"evalforge_item": item, "trace_id": f.get("trace_id"),
                                     "reviewer": f.get("reviewer") or "", "review_note": (f.get("note") or "")[:1000],
                                     "wrong_answer": _text(f.get("output"))[:2000],
                                     "agent_version": (f.get("attributes") or {}).get("agentforge.agent.version")})
        db.add(case)
        db.flush()
        db.add(models.EvalForgeImport(agent_id=agent.id, item_id=item, case_id=case.id, outcome="imported"))
        existing.append((question, expected))
        no_answer += not expected
        added += 1
    db.commit()
    return {"imported": added, "skipped_duplicates": duplicates, "without_correct_answer": no_answer,
            "remaining": max(0, len(new) - added - duplicates)}
