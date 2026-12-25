"""A small, database-backed job queue for eval runs, so a restart never loses one.

Queueing a run writes an EvalJob row in the same database as the run. A worker claims the oldest job by taking a
lease (an atomic UPDATE that only succeeds if nobody holds a live lease) and renews the lease while the run executes.
If the process dies mid-run (a restart, a crash, a redeploy), the lease simply runs out and the next worker to look,
in this process after it comes back or in another one, claims the run again and runs it from the start. A run that
keeps getting interrupted is marked failed after MAX_ATTEMPTS instead of looping forever.

The web process starts one worker thread (runs execute one at a time, as before). Set AGENTFORGE_WORKER=0 to run
workers separately with `python -m app.worker`; several workers can share one database safely.
"""

import logging
import os
import socket
import threading
import time
import uuid

from sqlalchemy import select, update

from . import evals, faults, models
from .spec import AgentSpec
from .db import SessionLocal

log = logging.getLogger("agentforge.jobs")

LEASE_SECONDS = float(os.getenv("AGENTFORGE_JOB_LEASE", "60"))
POLL_SECONDS = float(os.getenv("AGENTFORGE_JOB_POLL", "5"))
MAX_ATTEMPTS = 3
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
INLINE = os.getenv("AGENTFORGE_JOBS") == "inline"  # tests: run queued jobs in the request's background task

_wake = threading.Event()
_stop = threading.Event()
_thread: threading.Thread | None = None


class QueueError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def queue_run(db, a: models.Agent, version: int | None = None, trials: int = 1, scorer: str = "judge",
              fault: str | None = None, trigger: str = "manual") -> models.EvalRun:
    """Check a run can happen, then save it and its queue entry in one commit (never a run without a job).
    Raises QueueError(status, why) when it can't. The caller wakes the worker (kick)."""
    v = next((x for x in a.versions if x.number == version), None) if version else a.versions[-1]
    if v is None:
        raise QueueError(404, "version not found")
    approved = select(models.TestCase.id).where(models.TestCase.agent_id == a.id, models.TestCase.approved.is_(True))
    n = len(db.scalars(approved).all())
    if n == 0:
        raise QueueError(422, "no approved test cases: add or approve some first")
    if fault is not None:
        ok = faults.applicable(AgentSpec.model_validate(v.spec))
        if fault not in ok:
            raise QueueError(422, f"fault '{fault}' does not apply to this agent version; applicable: {ok or 'none'}")
    elif scorer == "contains" and db.scalar(approved.where(models.TestCase.expected == "")):
        raise QueueError(422, "the 'contains' scorer needs an expected answer on every approved case")
    r = models.EvalRun(agent_id=a.id, version_id=v.id, trials=trials, n_cases=n,
                       summary={"fault": fault, "trigger": trigger} if fault else {"trigger": trigger})
    db.add(r)
    db.flush()
    db.add(models.EvalJob(run_id=r.id, scorer=scorer, fault=fault))
    db.commit()
    return r


def kick() -> None:
    """Called after a request queued work: wake the worker (or, in inline mode, do the work now)."""
    if INLINE:
        drain()
    else:
        _wake.set()


def _give_up(db, job: models.EvalJob) -> None:
    run = db.get(models.EvalRun, job.run_id)
    if run is not None and run.status in ("queued", "running"):
        run.status = "failed"
        run.error = (f"Interrupted {job.attempts} times (server restarts or crashes) before it could finish; "
                     "not retried again. Start a new run.")
        run.finished_at = models.now()
    db.delete(job)
    db.commit()
    if run is not None and (run.summary or {}).get("trigger") == "schedule":
        from . import schedules

        schedules.check_run(db, run)


def claim_next(session_factory=SessionLocal, now: float | None = None, worker: str = WORKER_ID) -> models.EvalJob | None:
    """Take the oldest job nobody holds a live lease on. Safe with several workers: the UPDATE only matches while
    the lease is still free, so exactly one claimant gets rowcount 1."""
    now = time.time() if now is None else now
    with session_factory() as db:
        free = db.scalars(select(models.EvalJob).where(models.EvalJob.lease_until < now)
                          .order_by(models.EvalJob.run_id).limit(20)).all()
        for job in free:
            if job.attempts >= MAX_ATTEMPTS:
                _give_up(db, job)
                continue
            got = db.execute(update(models.EvalJob)
                             .where(models.EvalJob.run_id == job.run_id, models.EvalJob.lease_until < now)
                             .values(worker=worker, lease_until=now + LEASE_SECONDS,
                                     attempts=models.EvalJob.attempts + 1)).rowcount
            db.commit()
            if got == 1:
                db.refresh(job)
                return job
    return None


def _renew(run_id: int, worker: str, done: threading.Event, session_factory) -> None:
    """Keep the lease alive while the run executes."""
    while not done.wait(LEASE_SECONDS / 3) and not _stop.is_set():
        try:
            with session_factory() as db:
                db.execute(update(models.EvalJob).where(models.EvalJob.run_id == run_id, models.EvalJob.worker == worker)
                           .values(lease_until=time.time() + LEASE_SECONDS))
                db.commit()
        except Exception:  # a missed renewal is fine; several in a row only mean another worker may retry the run
            log.exception("lease renewal failed for run %s", run_id)


def execute(job: models.EvalJob, session_factory=SessionLocal, worker: str = WORKER_ID) -> None:
    """Run a claimed job to the end, then remove it from the queue."""
    done = threading.Event()
    renewer = threading.Thread(target=_renew, args=(job.run_id, worker, done, session_factory), daemon=True)
    renewer.start()
    try:
        with session_factory() as db:
            run = db.get(models.EvalRun, job.run_id)
            if run is not None and job.attempts > 1:  # starting over: clear what the interrupted attempt left behind
                run.status, run.results, run.pass_rate, run.error = "queued", [], None, None
                db.commit()
        if run is not None:  # None: the agent was deleted while its run waited
            evals.run_eval_job(job.run_id, job.scorer, session_factory=session_factory, fault=job.fault)
    finally:
        done.set()
        renewer.join(timeout=5)
    with session_factory() as db:
        run = db.get(models.EvalRun, job.run_id)
        if run is not None and job.attempts > 1:
            run.summary = {**(run.summary or {}), "restarts": job.attempts - 1}
        db.execute(models.EvalJob.__table__.delete().where(models.EvalJob.run_id == job.run_id,
                                                           models.EvalJob.worker == worker))
        db.commit()
        if run is not None and (run.summary or {}).get("trigger") == "schedule":
            from . import schedules

            schedules.check_run(db, run)


def drain(session_factory=SessionLocal) -> int:
    """Run queued jobs until none is free. Returns how many ran."""
    n = 0
    while (job := claim_next(session_factory)) is not None:
        execute(job, session_factory)
        n += 1
    return n


def adopt_orphans(session_factory=SessionLocal) -> int:
    """Runs queued before the job queue existed (or whose job row was lost) have no job: give them one, so they run
    instead of showing 'queued' forever."""
    with session_factory() as db:
        orphans = db.scalars(select(models.EvalRun).outerjoin(models.EvalJob, models.EvalJob.run_id == models.EvalRun.id)
                             .where(models.EvalRun.status.in_(("queued", "running")), models.EvalJob.run_id.is_(None))).all()
        for r in orphans:
            db.add(models.EvalJob(run_id=r.id, scorer=(r.summary or {}).get("scorer") or "judge",
                                  fault=(r.summary or {}).get("fault")))
        db.commit()
        return len(orphans)


def release_mine(session_factory=SessionLocal, worker: str = WORKER_ID) -> None:
    """On a clean shutdown, free our lease now so the next start doesn't wait for it to run out."""
    with session_factory() as db:
        db.execute(update(models.EvalJob).where(models.EvalJob.worker == worker).values(lease_until=0.0))
        db.commit()


def run_forever(session_factory=SessionLocal) -> None:
    adopted = adopt_orphans(session_factory)
    if adopted:
        log.info("adopted %d eval runs that had no queue entry", adopted)
    from . import schedules

    while not _stop.is_set():
        try:
            schedules.tick(session_factory)
            drain(session_factory)
        except Exception:  # keep the worker alive; the job's lease runs out and it is retried
            log.exception("eval worker error")
        _wake.wait(POLL_SECONDS)
        _wake.clear()


def start() -> None:
    global _thread
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        _thread = threading.Thread(target=run_forever, name="eval-worker", daemon=True)
        _thread.start()


def stop() -> None:
    _stop.set()
    _wake.set()
    try:
        release_mine()
    except Exception:
        log.exception("could not release eval job leases")

