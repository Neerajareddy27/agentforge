import os
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import auth, demo, export, http_tools, instance, knowledge, models, runtime, telemetry, templates
from ..db import get_db
from ..spec import AgentSpec, HttpTool, available_providers, check_provider

router = APIRouter(prefix="/api", tags=["agents"])


# ------------------------------------------------------------------ helpers
def owned_agent(db: Session, agent_id: int, user: models.User) -> models.Agent:
    """404 (not 403) for other users' agents, so ids can't be probed."""
    a = db.get(models.Agent, agent_id)
    if not a or a.owner_id != user.id:
        raise HTTPException(404, "agent not found")
    return a


def validated_spec(raw: dict) -> AgentSpec:
    try:
        spec = AgentSpec.model_validate(raw)
        check_provider(spec)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return spec


def agent_chunks(db: Session, agent_id: int) -> list[dict]:
    """The agent's chunks with their vectors. Chunks without a vector for the current model (documents uploaded
    before embeddings existed, or a changed model) are embedded now and stored, once."""
    rows = db.execute(select(models.Chunk.id, models.Chunk.text, models.Chunk.idx, models.Document.filename,
                             models.ChunkEmbedding.model, models.ChunkEmbedding.vector)
                      .join(models.Document, models.Document.id == models.Chunk.document_id)
                      .join(models.ChunkEmbedding, models.ChunkEmbedding.chunk_id == models.Chunk.id, isouter=True)
                      .where(models.Chunk.agent_id == agent_id).order_by(models.Chunk.id)).all()
    out, missing = [], []
    for cid, t, i, f, model, vec in rows:
        c = {"text": t, "idx": i, "document": f}
        if vec is not None and model == knowledge.EMBED_MODEL:
            c["vec"] = knowledge.unpack(vec)
        else:
            missing.append((cid, c))
        out.append(c)
    if missing:
        store_embeddings(db, missing)
    return out


def store_embeddings(db: Session, items: list[tuple[int, dict]]) -> None:
    """Embed (chunk_id, chunk) pairs, set chunk["vec"] and save the vectors. No-op without an embedding model."""
    vecs = knowledge.embed_passages([c["text"] for _, c in items])
    if vecs is None:
        return
    for (cid, c), v in zip(items, vecs):
        c["vec"] = v
        db.merge(models.ChunkEmbedding(chunk_id=cid, model=knowledge.EMBED_MODEL, vector=knowledge.pack(v)))
    db.commit()


# ------------------------------------------------------------------ schemas
class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    spec: dict


class VersionIn(BaseModel):
    spec: dict
    note: str = ""


class VersionOut(BaseModel):
    id: int
    number: int
    spec: dict
    note: str
    created_at: datetime


class AgentOut(BaseModel):
    id: int
    name: str
    description: str
    created_at: datetime
    kind: str
    model: str
    latest_version: VersionOut
    n_versions: int
    n_documents: int
    n_test_cases: int
    last_eval: dict | None = None
    unseen_alerts: int = 0


def agent_out(db: Session, a: models.Agent) -> AgentOut:
    v = a.versions[-1]
    spec = AgentSpec.model_validate(v.spec)
    last = db.scalar(select(models.EvalRun).where(models.EvalRun.agent_id == a.id)
                     .order_by(models.EvalRun.id.desc()).limit(1))
    return AgentOut(
        id=a.id, name=a.name, description=a.description, created_at=a.created_at, kind=spec.kind,
        model=f"{spec.model.provider}/{spec.model.model}",
        latest_version=VersionOut(id=v.id, number=v.number, spec=v.spec, note=v.note, created_at=v.created_at),
        n_versions=len(a.versions),
        n_documents=db.scalar(select(func.count()).where(models.Document.agent_id == a.id)) or 0,
        n_test_cases=db.scalar(select(func.count()).where(models.TestCase.agent_id == a.id)) or 0,
        unseen_alerts=db.scalar(select(func.count()).where(models.Alert.agent_id == a.id, models.Alert.seen.is_(False))) or 0,
        last_eval=None if not last else {"id": last.id, "status": last.status, "pass_rate": last.pass_rate,
                                         "version": next((x.number for x in a.versions if x.id == last.version_id), None),
                                         "ci": last.summary.get("pass_rate_ci")},
    )


# ------------------------------------------------------------------ providers
@router.get("/providers")
def list_providers(_: models.User = Depends(auth.current_user)):
    """Providers this server has keys for (keys are never returned)."""
    return available_providers()


# ------------------------------------------------------------------ agents & versions
@router.post("/agents", response_model=AgentOut, status_code=201)
def create_agent(body: AgentIn, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    spec = validated_spec(body.spec)
    a = models.Agent(owner_id=user.id, name=body.name.strip(), description=body.description)
    a.versions = [models.AgentVersion(number=1, spec=spec.model_dump(), note="created")]
    db.add(a)
    db.commit()
    return agent_out(db, a)


# ------------------------------------------------------------------ templates
@router.get("/templates")
def list_templates(user: models.User = Depends(auth.current_user)):
    return [templates.summary(t) for t in templates.load().values()]


class FromTemplateIn(BaseModel):
    name: str | None = Field(None, max_length=120)
    provider: str
    model: str
    settings: dict[str, str] = Field(default_factory=dict)


@router.post("/templates/{template_id}", response_model=AgentOut, status_code=201)
def create_from_template(template_id: str, body: FromTemplateIn, user: models.User = Depends(auth.current_user),
                         db: Session = Depends(get_db)):
    """Create an agent from a template: its spec (with settings filled in), and its test cases, approved."""
    t = templates.load().get(template_id)
    if t is None:
        raise HTTPException(404, "template not found")
    try:
        spec_dict = templates.fill(t, body.settings)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    spec = validated_spec({**spec_dict, "model": {"provider": body.provider, "model": body.model}})
    info = t.get("agent", {})
    a = models.Agent(owner_id=user.id, name=(body.name or info.get("name") or t["name"]).strip(),
                     description=info.get("description", ""))
    a.versions = [models.AgentVersion(number=1, spec=spec.model_dump(), note=f"from template: {t['name']}")]
    db.add(a)
    db.flush()
    db.add_all([models.TestCase(agent_id=a.id, input=c["input"], expected=c.get("expected", ""), source="template",
                                approved=True, meta={**c.get("meta", {}), "template": t["id"]})
                for c in t.get("cases", [])[:500]])
    db.commit()
    return agent_out(db, a)


@router.get("/agents", response_model=list[AgentOut])
def list_agents(user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    agents = db.scalars(select(models.Agent).where(models.Agent.owner_id == user.id).order_by(models.Agent.id.desc()))
    return [agent_out(db, a) for a in agents]


@router.get("/agents/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return agent_out(db, owned_agent(db, agent_id, user))


@router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    a = owned_agent(db, agent_id, user)
    run_ids = select(models.EvalRun.id).where(models.EvalRun.agent_id == a.id)
    db.execute(models.EvalJob.__table__.delete().where(models.EvalJob.run_id.in_(run_ids)))
    for model in (models.AgentSchedule, models.Alert, models.AgentTracing, models.EvalForgeImport):
        db.execute(model.__table__.delete().where(model.agent_id == a.id))
    # Children first, flushed in order: Postgres enforces the foreign keys (SQLite doesn't, which hid this), and
    # without relationships to Agent the session can't work out a safe order for these deletes on its own.
    for model in (models.Chunk, models.TestCase, models.EvalRun):
        for row in db.scalars(select(model).where(model.agent_id == a.id)):
            db.delete(row)
    db.flush()
    for d in db.scalars(select(models.Document).where(models.Document.agent_id == a.id)):
        db.delete(d)
    db.flush()
    db.delete(a)
    db.commit()


@router.get("/agents/{agent_id}/versions", response_model=list[VersionOut])
def list_versions(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return [VersionOut(id=v.id, number=v.number, spec=v.spec, note=v.note, created_at=v.created_at)
            for v in reversed(owned_agent(db, agent_id, user).versions)]


@router.post("/agents/{agent_id}/versions", response_model=AgentOut, status_code=201)
def new_version(agent_id: int, body: VersionIn, user: models.User = Depends(auth.current_user),
                db: Session = Depends(get_db)):
    """Specs are immutable: every edit is a new version, so test results always point at an exact config."""
    a = owned_agent(db, agent_id, user)
    spec = validated_spec(body.spec)
    if spec.model_dump() == a.versions[-1].spec:
        raise HTTPException(409, "no changes compared with the latest version")
    a.versions.append(models.AgentVersion(number=a.versions[-1].number + 1, spec=spec.model_dump(), note=body.note))
    db.commit()
    return agent_out(db, a)


# ------------------------------------------------------------------ documents
@router.post("/agents/{agent_id}/documents", status_code=201)
async def upload_document(agent_id: int, file: UploadFile = File(...), user: models.User = Depends(auth.current_user),
                          db: Session = Depends(get_db)):
    a = owned_agent(db, agent_id, user)
    data = await file.read(knowledge.MAX_BYTES + 1)
    try:
        text = knowledge.extract_text(file.filename or "upload", data)
    except knowledge.UnsupportedFile as e:
        raise HTTPException(422, str(e)) from e
    parts = knowledge.chunk(text)
    if not parts:
        raise HTTPException(422, "the document has no text")
    d = models.Document(agent_id=a.id, filename=(file.filename or "upload")[:300],
                        content_type=file.content_type or "", n_chars=len(text))
    d.chunks = [models.Chunk(agent_id=a.id, idx=i, text=p) for i, p in enumerate(parts)]
    db.add(d)
    db.commit()
    store_embeddings(db, [(c.id, {"text": c.text}) for c in d.chunks])
    return {"id": d.id, "filename": d.filename, "n_chars": d.n_chars, "n_chunks": len(parts)}


@router.get("/agents/{agent_id}/documents")
def list_documents(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    rows = db.execute(select(models.Document, func.count(models.Chunk.id))
                      .join(models.Chunk, models.Chunk.document_id == models.Document.id, isouter=True)
                      .where(models.Document.agent_id == agent_id).group_by(models.Document.id)
                      .order_by(models.Document.id)).all()
    return [{"id": d.id, "filename": d.filename, "n_chars": d.n_chars, "n_chunks": n, "created_at": d.created_at}
            for d, n in rows]


@router.delete("/agents/{agent_id}/documents/{doc_id}", status_code=204)
def delete_document(agent_id: int, doc_id: int, user: models.User = Depends(auth.current_user),
                    db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    d = db.get(models.Document, doc_id)
    if not d or d.agent_id != agent_id:
        raise HTTPException(404, "document not found")
    db.delete(d)
    db.commit()


@router.get("/agents/{agent_id}/search")
def search_documents(agent_id: int, q: str, k: int = 5, user: models.User = Depends(auth.current_user),
                     db: Session = Depends(get_db)):
    """See exactly what retrieval returns for a query (debugging the knowledge base)."""
    owned_agent(db, agent_id, user)
    return knowledge.search(q, agent_chunks(db, agent_id), min(max(k, 1), 20))


# ------------------------------------------------------------------ tool editor
class ToolTestIn(BaseModel):
    tool: dict[str, Any]
    args: dict[str, Any] = Field(default_factory=dict)


@router.post("/tools/test")
def test_tool(body: ToolTestIn, user: models.User = Depends(auth.current_user)):
    """Try a tool definition once, before saving it, through exactly the code path the agent uses (same SSRF guard,
    no redirects, same timeout and size cap). Returns the request that was made and what the agent would see."""
    try:
        tool = HttpTool.model_validate(body.tool)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)) from e
    args = {p.name: _coerce(body.args[p.name], p.type) for p in tool.params if body.args.get(p.name) not in (None, "")}
    try:
        url, payload = http_tools.build_request(tool, args)
    except ValueError as e:
        return {"ok": False, "request": None, "result": f"error: {e}"}
    result = http_tools.call(tool, args)
    status = result.split("\n", 1)[0]
    return {"ok": status.startswith("HTTP 2"), "request": {"method": tool.method, "url": url, "json": payload},
            "result": result}


def _coerce(v: Any, t: str) -> Any:
    """Form fields arrive as text; send them as the type the model would (so a test matches a real call)."""
    try:
        if t == "integer":
            return int(v)
        if t == "number":
            return float(v)
        if t == "boolean":
            return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
    except (TypeError, ValueError):
        pass
    return v


# ------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    history: list[dict[str, Any]] = Field(default_factory=list)
    version: int | None = None  # default: latest


@router.post("/agents/{agent_id}/chat")
def chat(agent_id: int, body: ChatIn, user: models.User = Depends(auth.session_or_api_user),
         db: Session = Depends(get_db), authorization: str | None = Header(None)):
    """Talk to an agent. Accepts a dashboard session or an API key (Authorization: Bearer af_...)."""
    a = owned_agent(db, agent_id, user)
    v = next((x for x in a.versions if x.number == body.version), None) if body.version else a.versions[-1]
    if v is None:
        raise HTTPException(404, "version not found")
    if demo.ENABLED:
        if len(body.message) > demo.MAX_MESSAGE_CHARS:
            raise HTTPException(422, f"demo messages are limited to {demo.MAX_MESSAGE_CHARS} characters")
        refused = demo.take_chat(authorization or "")
        if refused:
            raise HTTPException(429, refused)
    spec = AgentSpec.model_validate(v.spec)
    tr = db.get(models.AgentTracing, a.id)
    trace_id = None
    try:
        traced = bool(tr and tr.enabled)
        with telemetry.chat_trace(traced, a.id, a.name, v.number, spec.kind, f"{spec.model.provider}/{spec.model.model}",
                                  body.message, instance=instance.instance_id(db) if traced else "") as t:
            rt = runtime.AgentRuntime(spec, agent_chunks(db, a.id) if spec.knowledge.enabled else [])
            out = rt.run(body.message, body.history)
            if t is not None:
                t.output = out["answer"]
                t.set("agentforge.citations", [f"{c['document']} #{c['idx']}" for c in out["citations"]])
                t.set("agentforge.tool_calls", len(out["tool_calls"]))
                trace_id = t.trace_id
    except RuntimeError as e:  # provider not configured
        raise HTTPException(503, str(e)) from e
    except Exception as e:  # provider/network failures: report, don't leak a stack trace
        raise HTTPException(502, f"model call failed: {type(e).__name__}") from e
    return {**out, "version": v.number, "trace_id": trace_id}


# ------------------------------------------------------------------ live monitoring (OpenTelemetry)
def _tracing_out(tr: models.AgentTracing | None, inst: str = "") -> dict:
    from urllib.parse import urlsplit

    ep = telemetry.endpoint()
    ui = os.getenv("EVALFORGE_UI_URL", "").rstrip("/")
    return {"enabled": bool(tr and tr.enabled), "available": telemetry.available(),
            "endpoint_host": urlsplit(ep).netloc if ep else None, "evalforge_ui": ui or None, "instance": inst}


class TracingIn(BaseModel):
    enabled: bool


@router.get("/agents/{agent_id}/tracing")
def get_tracing(agent_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    return _tracing_out(db.get(models.AgentTracing, agent_id), instance.instance_id(db))


@router.put("/agents/{agent_id}/tracing")
def put_tracing(agent_id: int, body: TracingIn, user: models.User = Depends(auth.current_user),
                db: Session = Depends(get_db)):
    owned_agent(db, agent_id, user)
    if body.enabled and not telemetry.available():
        raise HTTPException(422, "no trace endpoint is configured on the server (set EVALFORGE_URL or AGENTFORGE_OTLP_ENDPOINT)")
    tr = db.get(models.AgentTracing, agent_id) or models.AgentTracing(agent_id=agent_id)
    tr.enabled, tr.updated_at = body.enabled, models.now()
    db.add(tr)
    db.commit()
    return _tracing_out(tr, instance.instance_id(db))


# ------------------------------------------------------------------ export as code
@router.get("/agents/{agent_id}/export")
def export_agent(agent_id: int, version: int | None = None, user: models.User = Depends(auth.current_user),
                 db: Session = Depends(get_db)):
    """A runnable LangGraph + FastAPI project for one version: runtime, spec, knowledge base, approved tests."""
    a = owned_agent(db, agent_id, user)
    v = next((x for x in a.versions if x.number == version), None) if version else a.versions[-1]
    if v is None:
        raise HTTPException(404, "version not found")
    spec = AgentSpec.model_validate(v.spec)
    cases = [{"input": c.input, "expected": c.expected} for c in db.scalars(
        select(models.TestCase).where(models.TestCase.agent_id == a.id, models.TestCase.approved.is_(True))
        .order_by(models.TestCase.id))]
    filename, data = export.build_zip(a.name, a.description, v.number, spec, agent_chunks(db, a.id), cases)
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
