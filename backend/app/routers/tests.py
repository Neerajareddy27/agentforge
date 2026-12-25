import csv
import io
import json
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, evals, faults, jobs, models, runtime
from ..db import get_db
from ..spec import AgentSpec
from .agents import agent_chunks, owned_agent

router = APIRouter(prefix="/api/agents/{agent_id}", tags=["testing"])
MAX_CASES = 500


class CaseIn(BaseModel):
    input: str = Field(min_length=1, max_length=4000)
    expected: str = Field("", max_length=4000)


class CasePatch(BaseModel):
    input: str | None = Field(None, min_length=1, max_length=4000)
    expected: str | None = Field(None, max_length=4000)
    approved: bool | None = None


class CaseOut(BaseModel):
    id: int
    input: str
    expected: str
    source: str
    approved: bool
    meta: dict
    created_at: datetime


def _check_room(db: Session, agent_id: int, adding: int) -> None:
    have = len(db.scalars(select(models.TestCase.id).where(models.TestCase.agent_id == agent_id)).all())
    if have + adding > MAX_CASES:
        raise HTTPException(422, f"an agent can have at most {MAX_CASES} test cases")


@router.get("/cases", response_model=list[CaseOut])
def list_cases(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    return db.scalars(select(models.TestCase).where(models.TestCase.agent_id == agent_id).order_by(models.TestCase.id)).all()


@router.post("/cases", response_model=CaseOut, status_code=201)
def add_case(agent_id: int, body: CaseIn, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    _check_room(db, agent_id, 1)
    c = models.TestCase(agent_id=agent_id, input=body.input.strip(), expected=body.expected.strip(), source="manual")
    db.add(c)
    db.commit()
    return c


@router.post("/cases/upload", status_code=201)
async def upload_cases(agent_id: int, file: UploadFile = File(...), user: models.User = Depends(auth.current_user),
                       db: Session = Depends(get_db)):
    """JSONL ({"input", "expected"} per line) or CSV with input,expected columns."""
    owned_agent(db, agent_id, user)
    text = (await file.read(2_000_001)).decode("utf-8", errors="replace")
    rows: list[dict] = []
    name = (file.filename or "").lower()
    try:
        if name.endswith(".csv"):
            rows = [dict(r) for r in csv.DictReader(io.StringIO(text))]
        else:
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    except (json.JSONDecodeError, csv.Error) as e:
        raise HTTPException(422, f"could not parse file: {e}") from e
    cases = []
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict) or not str(r.get("input", "")).strip():
            raise HTTPException(422, f"row {i}: needs a non-empty 'input'")
        cases.append(models.TestCase(agent_id=agent_id, input=str(r["input"]).strip()[:4000],
                                     expected=str(r.get("expected", "") or "").strip()[:4000], source="uploaded"))
    _check_room(db, agent_id, len(cases))
    db.add_all(cases)
    db.commit()
    return {"added": len(cases)}


class GenerateIn(BaseModel):
    n: int = Field(8, ge=1, le=30)


@router.post("/cases/generate", status_code=201)
def generate_cases(agent_id: int, body: GenerateIn, user: models.User = Depends(auth.current_user),
                   db: Session = Depends(get_db)):
    """Draft question/answer cases from the agent's documents with its own model. Drafts start unapproved:
    a person checks them before they count, because a model grading itself on questions it wrote is circular."""
    a = owned_agent(db, agent_id, user)
    chunks = agent_chunks(db, a.id)
    if not chunks:
        raise HTTPException(422, "upload documents first: cases are drafted from them")
    _check_room(db, agent_id, body.n)
    spec = AgentSpec.model_validate(a.versions[-1].spec)
    try:
        drafts = evals.draft_cases(runtime.LLM_FACTORY(spec), chunks, body.n, seed=a.id)
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"model call failed: {type(e).__name__}") from e
    existing = [(c.input, c.expected) for c in db.scalars(select(models.TestCase).where(models.TestCase.agent_id == a.id))]
    kept = []
    for d in drafts:  # skip near-duplicates of existing cases and of each other
        if not evals.is_near_duplicate(d["input"], d["expected"], existing):
            kept.append(d)
            existing.append((d["input"], d["expected"]))
    db.add_all([models.TestCase(agent_id=a.id, input=d["input"], expected=d["expected"], source="generated",
                                approved=False, meta=d["meta"]) for d in kept])
    db.commit()
    return {"drafted": len(kept), "skipped_duplicates": len(drafts) - len(kept)}


@router.patch("/cases/{case_id}", response_model=CaseOut)
def edit_case(agent_id: int, case_id: int, body: CasePatch, user: models.User = Depends(auth.current_user),
              db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    c = db.get(models.TestCase, case_id)
    if not c or c.agent_id != agent_id:
        raise HTTPException(404, "case not found")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v.strip() if isinstance(v, str) else v)
    db.commit()
    return c


@router.delete("/cases/{case_id}", status_code=204)
def delete_case(agent_id: int, case_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    c = db.get(models.TestCase, case_id)
    if not c or c.agent_id != agent_id:
        raise HTTPException(404, "case not found")
    db.delete(c)
    db.commit()


# ------------------------------------------------------------------ eval runs
class EvalIn(BaseModel):
    version: int | None = None  # default: latest
    trials: int = Field(1, ge=1, le=5)
    scorer: str = Field("judge", pattern="^(judge|contains)$")
    fault: str | None = None  # robustness test: break part of the environment on purpose (see faults.py)


def _run_out(db: Session, r: models.EvalRun) -> dict:
    v = db.get(models.AgentVersion, r.version_id)
    return {"id": r.id, "version": v.number if v else None, "status": r.status, "trials": r.trials, "n_cases": r.n_cases,
            "pass_rate": r.pass_rate, "summary": r.summary, "results": r.results, "error": r.error,
            "evalforge_experiment_id": r.evalforge_experiment_id, "created_at": r.created_at, "finished_at": r.finished_at}


def _queue_run(db: Session, background: BackgroundTasks, a: models.Agent, body: EvalIn) -> models.EvalRun:
    v = next((x for x in a.versions if x.number == body.version), None) if body.version else a.versions[-1]
    if v is None:
        raise HTTPException(404, "version not found")
    n = len(db.scalars(select(models.TestCase.id).where(models.TestCase.agent_id == a.id,
                                                        models.TestCase.approved.is_(True))).all())
    if n == 0:
        raise HTTPException(422, "no approved test cases: add or approve some first")
    if body.fault is not None:
        ok = faults.applicable(AgentSpec.model_validate(v.spec))
        if body.fault not in ok:
            raise HTTPException(422, f"fault '{body.fault}' does not apply to this agent version; applicable: {ok or 'none'}")
    elif body.scorer == "contains" and db.scalar(select(models.TestCase.id).where(
            models.TestCase.agent_id == a.id, models.TestCase.approved.is_(True), models.TestCase.expected == "")):
        raise HTTPException(422, "the 'contains' scorer needs an expected answer on every approved case")
    r = models.EvalRun(agent_id=a.id, version_id=v.id, trials=body.trials, n_cases=n,
                       summary={"fault": body.fault} if body.fault else {})
    db.add(r)
    db.flush()
    jobs.enqueue(db, r, body.scorer, body.fault)  # run and its queue entry commit together: no run without a job
    db.commit()
    background.add_task(jobs.kick)
    return r


@router.post("/evals", status_code=202)
def start_eval(agent_id: int, body: EvalIn, background: BackgroundTasks, user: models.User = Depends(auth.current_user),
               db: Session = Depends(get_db)):
    a = owned_agent(db, agent_id, user)
    return _run_out(db, _queue_run(db, background, a, body))


# ------------------------------------------------------------------ robustness
@router.get("/robustness")
def robustness(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    """The faults that apply to the latest version, each with its most recent finished run on that version."""
    a = owned_agent(db, agent_id, user)
    v = a.versions[-1]
    runs = db.scalars(select(models.EvalRun).where(models.EvalRun.agent_id == a.id, models.EvalRun.version_id == v.id)
                      .order_by(models.EvalRun.id.desc())).all()
    out = []
    for f in faults.describe(AgentSpec.model_validate(v.spec)):
        mine = [r for r in runs if (r.summary or {}).get("fault") == f["key"]]
        latest = mine[0] if mine else None
        out.append({**f, "latest": {**_run_out(db, latest), "results": None} if latest else None})
    return {"version": v.number, "faults": out}


class RobustnessIn(BaseModel):
    trials: int = Field(1, ge=1, le=3)


@router.post("/robustness", status_code=202)
def run_robustness(agent_id: int, body: RobustnessIn, background: BackgroundTasks,
                   user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    """Queue one run per applicable fault on the latest version (they run one after another)."""
    a = owned_agent(db, agent_id, user)
    keys = faults.applicable(AgentSpec.model_validate(a.versions[-1].spec))
    if not keys:
        raise HTTPException(422, "this agent has no API tools and no documents, so there is nothing to break")
    runs = [_queue_run(db, background, a, EvalIn(trials=body.trials, fault=k)) for k in keys]
    return {"queued": [{"id": r.id, "fault": k} for r, k in zip(runs, keys)]}


@router.get("/evals")
def list_evals(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    runs = db.scalars(select(models.EvalRun).where(models.EvalRun.agent_id == agent_id).order_by(models.EvalRun.id.desc()))
    return [{**_run_out(db, r), "results": None} for r in runs]


@router.get("/evals/{run_id}")
def get_eval(agent_id: int, run_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    r = db.get(models.EvalRun, run_id)
    if not r or r.agent_id != agent_id:
        raise HTTPException(404, "eval run not found")
    return _run_out(db, r)
