"""Scheduled re-tests and alerts.

An agent nobody edited can still get worse: the provider updates the model behind the same name, an API it calls
changes its response, a document is replaced. A schedule re-runs the agent's tests on its latest version every N
hours (optionally the robustness faults too) and raises an alert when a scheduled run:

- scores lower than the last run graded the same way (same scorer, grounding and fault) by at least `max_drop` points,
- ends below `min_pass_rate`,
- could not run at all, or mostly could not be scored (rate limits, timeouts),
- or was skipped (no approved test cases).

Alerts appear in the dashboard and, if a webhook URL is set, are POSTed there as JSON with a `text` field (the shape
Slack-style incoming webhooks read) through the same address guard as agent tools.

The scheduler runs inside the eval worker loop (jobs.run_forever). Claiming a due schedule is a compare-and-swap on
its due time, so several workers never queue the same re-test twice.
"""

import math
import os
import time

from sqlalchemy import select, update

from . import faults, http_tools, jobs, models
from .db import SessionLocal
from .spec import AgentSpec

EVERY_HOURS = (6, 12, 24, 168)
PUBLIC_URL = os.getenv("AGENTFORGE_PUBLIC_URL", "").rstrip("/")  # dashboard address, for links in webhook messages


def _p_drop(p_old: float, n_old: int, p_new: float, n_new: int) -> float | None:
    """One-sided two-proportion z-test: how likely a drop this large is by chance alone. Shown next to the alert so
    a 1-case wobble on 10 cases reads differently from a real regression; it does not decide whether to alert."""
    if n_old <= 0 or n_new <= 0:
        return None
    pooled = (p_old * n_old + p_new * n_new) / (n_old + n_new)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n_old + 1 / n_new))
    if se == 0:
        return None
    z = (p_old - p_new) / se
    return 0.5 * math.erfc(z / math.sqrt(2))


def _pct(x: float) -> str:
    """Round half up, like the dashboard (Python's :.0% rounds 0.625 to 62%, the dashboard shows 63%)."""
    return f"{math.floor(x * 100 + 0.5)}%"


def previous_comparable(db, run: models.EvalRun) -> models.EvalRun | None:
    s = run.summary or {}
    earlier = db.scalars(select(models.EvalRun).where(models.EvalRun.agent_id == run.agent_id, models.EvalRun.id < run.id,
                                                      models.EvalRun.status == "done", models.EvalRun.pass_rate.is_not(None))
                         .order_by(models.EvalRun.id.desc())).all()
    for r in earlier:
        p = r.summary or {}
        if (p.get("scorer"), p.get("grounded"), p.get("fault")) == (s.get("scorer"), s.get("grounded"), s.get("fault")):
            return r
    return None


def _label(run: models.EvalRun) -> str:
    f = (run.summary or {}).get("fault")
    return f"the '{faults.FAULTS[f].label}' robustness test" if f in faults.FAULTS else "the standard tests"


def raise_alert(db, agent_id: int, kind: str, message: str, run_id: int | None = None, details: dict | None = None,
                client=None) -> models.Alert:
    a = models.Alert(agent_id=agent_id, run_id=run_id, kind=kind, message=message, details=details or {})
    db.add(a)
    db.commit()
    sched = db.get(models.AgentSchedule, agent_id)
    if sched and sched.webhook_url:
        agent = db.get(models.Agent, agent_id)
        link = f" {PUBLIC_URL}/agents/{agent_id}/evals/{run_id}" if PUBLIC_URL and run_id else ""
        a.delivery = http_tools.post_json(sched.webhook_url, {
            "text": f"AgentForge · {agent.name if agent else agent_id}: {message}{link}",
            "alert": {"id": a.id, "agent_id": agent_id, "run_id": run_id, "kind": kind, **(details or {})}}, client=client)
        db.commit()
    return a


def check_run(db, run: models.EvalRun) -> models.Alert | None:
    """Called when a scheduled run finishes (or is given up on). Raises at most one alert, naming every reason."""
    sched = db.get(models.AgentSchedule, run.agent_id)
    what = _label(run)
    if run.status == "failed":
        return raise_alert(db, run.agent_id, "failed", f"Scheduled re-test #{run.id} of {what} could not run: {run.error}",
                           run.id)
    s = run.summary or {}
    total = max(1, run.n_cases * run.trials)
    unscored = (s.get("errored_runs") or 0) + (s.get("not_exercised_runs") or 0)
    if run.pass_rate is None or (s.get("errored_runs") or 0) * 2 >= total:
        return raise_alert(db, run.agent_id, "unscored",
                           f"Scheduled re-test #{run.id} of {what} could not score most answers ({unscored} of {total} "
                           "runs errored or were not exercised: rate limits or timeouts?). No verdict this time.", run.id)
    reasons, details = [], {"pass_rate": run.pass_rate}
    prev = previous_comparable(db, run)
    if prev is not None:
        drop = (prev.pass_rate - run.pass_rate) * 100
        details.update(previous_run=prev.id, previous_pass_rate=prev.pass_rate, drop_points=round(drop, 1))
        if sched and drop >= sched.max_drop - 1e-9:
            p = _p_drop(prev.pass_rate, (prev.summary or {}).get("n_scored_cases") or 0, run.pass_rate,
                        s.get("n_scored_cases") or 0)
            details["p_value"] = None if p is None else round(p, 3)
            versions = {v.id: v.number for v in db.scalars(select(models.AgentVersion).where(
                models.AgentVersion.id.in_((prev.version_id, run.version_id))))}
            same = prev.version_id == run.version_id
            reasons.append(("drop", f"pass rate on {what} fell from {_pct(prev.pass_rate)} (run #{prev.id}"
                            f"{'' if same else f', version {versions.get(prev.version_id)}'}) to {_pct(run.pass_rate)} "
                            f"(run #{run.id}, version {versions.get(run.version_id)})"
                            + ("" if p is None else "; a drop this size by chance alone: "
                               + ("p < 0.01" if p < 0.01 else f"p = {p:.2f}"))))
    if sched and sched.min_pass_rate is not None and run.pass_rate < sched.min_pass_rate - 1e-9:
        reasons.append(("below_floor", f"{_pct(run.pass_rate)} on {what} is below your minimum of {_pct(sched.min_pass_rate)}"))
    if not reasons:
        return None
    text = "; ".join(r[1] for r in reasons)
    return raise_alert(db, run.agent_id, reasons[0][0], f"Scheduled re-test: {text[0].lower()}{text[1:]}.", run.id, details)


def tick(session_factory=SessionLocal, now: float | None = None) -> list[int]:
    """Queue the re-tests that are due. Returns the ids of the runs queued."""
    now = time.time() if now is None else now
    queued = []
    with session_factory() as db:
        due = db.scalars(select(models.AgentSchedule).where(models.AgentSchedule.enabled.is_(True),
                                                            models.AgentSchedule.next_run_at <= now)).all()
        for sch in due:
            got = db.execute(update(models.AgentSchedule)
                             .where(models.AgentSchedule.agent_id == sch.agent_id,
                                    models.AgentSchedule.next_run_at == sch.next_run_at)
                             .values(next_run_at=now + sch.every_hours * 3600, last_run_at=now)).rowcount
            db.commit()
            if got != 1:
                continue  # another worker took it
            agent = db.get(models.Agent, sch.agent_id)
            if agent is None:
                continue
            busy = db.scalar(select(models.EvalRun.id).join(models.EvalJob, models.EvalJob.run_id == models.EvalRun.id)
                             .where(models.EvalRun.agent_id == agent.id).limit(1))
            if busy:  # the previous re-test (or a manual run) hasn't finished: don't pile up runs
                continue
            keys = [None]
            if sch.robustness:
                keys += faults.applicable(AgentSpec.model_validate(agent.versions[-1].spec))
            for key in keys:
                try:
                    queued.append(jobs.queue_run(db, agent, scorer=sch.scorer, fault=key, trigger="schedule").id)
                except jobs.QueueError as e:
                    raise_alert(db, agent.id, "skipped", f"Scheduled re-test skipped: {e}.")
                    break
    return queued
