"""The eval job queue: a run survives its worker dying, is claimed by exactly one worker, and gives up eventually."""

import threading
import time

from conftest import signup
from sqlalchemy import select

from app import jobs, models, runtime
from app.db import SessionLocal
from test_testing import RoutedLLM, _agent


def _queued_run(client, monkeypatch):
    """An agent with one case, and an eval run that is queued but not executed (no worker is running)."""
    h = signup(client)
    aid = _agent(client, h)
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "Refund window?", "expected": "30 days"})
    monkeypatch.setattr(runtime, "LLM_FACTORY", lambda spec: RoutedLLM(lambda q: "It's 30 days.", lambda q, a: True))
    monkeypatch.setattr(jobs, "kick", lambda: None)
    r = client.post(f"/api/agents/{aid}/evals", headers=h, json={"scorer": "contains"}).json()
    assert r["status"] == "queued"
    return h, aid, r["id"]


def _run(client, h, aid, rid):
    return client.get(f"/api/agents/{aid}/evals/{rid}", headers=h).json()


def test_run_and_its_queue_entry_are_saved_together_and_the_entry_goes_when_done(client, monkeypatch):
    h, aid, rid = _queued_run(client, monkeypatch)
    with SessionLocal() as db:
        job = db.get(models.EvalJob, rid)
        assert job is not None and job.scorer == "contains" and job.fault is None and job.attempts == 0
    assert jobs.drain() == 1
    run = _run(client, h, aid, rid)
    assert run["status"] == "done" and run["pass_rate"] == 1.0 and "restarts" not in run["summary"]
    with SessionLocal() as db:
        assert db.get(models.EvalJob, rid) is None
    assert jobs.drain() == 0


def test_a_run_whose_worker_died_is_picked_up_again_after_its_lease_runs_out(client, monkeypatch):
    h, aid, rid = _queued_run(client, monkeypatch)
    dead = jobs.claim_next(worker="dead-worker")  # claims, then "crashes" (never runs it, never renews)
    assert dead.run_id == rid
    with SessionLocal() as db:  # what a crash mid-run leaves behind
        run = db.get(models.EvalRun, rid)
        run.status, run.results = "running", [{"half": "done"}]
        db.commit()
    assert jobs.claim_next(worker="other") is None  # the lease is still live: nobody else may take it
    later = time.time() + jobs.LEASE_SECONDS + 1
    job = jobs.claim_next(now=later, worker="new-worker")
    assert job.run_id == rid and job.attempts == 2 and job.worker == "new-worker"
    jobs.execute(job, worker="new-worker")
    run = _run(client, h, aid, rid)
    assert run["status"] == "done" and run["pass_rate"] == 1.0 and run["summary"]["restarts"] == 1
    assert {"half": "done"} not in run["results"]
    with SessionLocal() as db:
        assert db.get(models.EvalJob, rid) is None


def test_only_one_of_many_workers_claims_a_job(client, monkeypatch):
    _, _, rid = _queued_run(client, monkeypatch)
    got, barrier = [], threading.Barrier(6)

    def worker(i):
        barrier.wait()
        job = jobs.claim_next(worker=f"w{i}")
        if job:
            got.append(job.worker)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 1
    with SessionLocal() as db:
        assert db.get(models.EvalJob, rid).worker == got[0]


def test_a_run_that_keeps_getting_interrupted_is_failed_not_retried_forever(client, monkeypatch):
    h, aid, rid = _queued_run(client, monkeypatch)
    now = time.time()
    for i in range(jobs.MAX_ATTEMPTS):
        assert jobs.claim_next(now=now, worker=f"crash{i}").attempts == i + 1
        now += jobs.LEASE_SECONDS + 1
    assert jobs.claim_next(now=now) is None
    run = _run(client, h, aid, rid)
    assert run["status"] == "failed" and "Interrupted 3 times" in run["error"] and run["finished_at"]
    with SessionLocal() as db:
        assert db.get(models.EvalJob, rid) is None


def test_runs_queued_before_the_queue_existed_are_adopted(client, monkeypatch):
    h, aid, rid = _queued_run(client, monkeypatch)
    with SessionLocal() as db:
        db.delete(db.get(models.EvalJob, rid))
        db.commit()
    assert jobs.drain() == 0  # without a queue entry nothing would ever run it
    assert jobs.adopt_orphans() == 1 and jobs.adopt_orphans() == 0
    with SessionLocal() as db:
        assert db.get(models.EvalJob, rid).scorer == "judge"  # pre-queue runs didn't record a scorer: the default
    monkeypatch.setattr("app.evals.JUDGE_LLM_FACTORY", lambda spec: RoutedLLM(lambda q: "", lambda q, a: True))
    assert jobs.drain() == 1
    assert _run(client, h, aid, rid)["status"] == "done"


def test_a_clean_shutdown_frees_the_lease_and_deleting_the_agent_removes_its_jobs(client, monkeypatch):
    h, aid, rid = _queued_run(client, monkeypatch)
    jobs.claim_next(worker="me")
    jobs.release_mine(worker="me")
    assert jobs.claim_next(worker="next").run_id == rid  # no waiting for the lease to run out
    assert client.delete(f"/api/agents/{aid}", headers=h).status_code == 204
    with SessionLocal() as db:
        assert db.scalars(select(models.EvalJob)).all() == []
