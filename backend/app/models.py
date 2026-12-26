from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Timestamps are stored in UTC. SQLite drops the zone on the way back, and the dashboard then showed UTC times as
    local times (5.5 hours off in India); this puts the zone back on load. Postgres keeps it anyway."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(timezone.utc) if value is not None and value.tzinfo else value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class Token(Base):
    """Session tokens (browser) and API tokens (programmatic chat). Only a SHA-256 of the token is stored."""
    __tablename__ = "tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # session | api
    name: Mapped[str] = mapped_column(String(100), default="")
    prefix: Mapped[str] = mapped_column(String(12), default="")  # first chars, to recognise a key in the UI
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Agent(Base):
    __tablename__ = "agents"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    versions: Mapped[list["AgentVersion"]] = relationship(
        back_populates="agent", cascade="all, delete-orphan", order_by="AgentVersion.number")


class AgentVersion(Base):
    """Immutable snapshot of an agent spec. Editing an agent creates a new version, so every test result
    and every chat answer can be traced to the exact configuration that produced it."""
    __tablename__ = "agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    agent: Mapped[Agent] = relationship(back_populates="versions")


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(100), default="")
    n_chars: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    idx: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    document: Mapped[Document] = relationship(back_populates="chunks")
    embedding: Mapped["ChunkEmbedding | None"] = relationship(cascade="all, delete-orphan", uselist=False)


class ChunkEmbedding(Base):
    """A chunk's vector for meaning-based search, in its own table so existing databases gain it without a migration.
    Rows from another embedding model are ignored and recomputed."""
    __tablename__ = "chunk_embeddings"
    chunk_id: Mapped[int] = mapped_column(ForeignKey("chunks.id"), primary_key=True)
    model: Mapped[str] = mapped_column(String(120))
    vector: Mapped[bytes] = mapped_column(LargeBinary)


class TestCase(Base):
    __tablename__ = "test_cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    input: Mapped[str] = mapped_column(Text)
    expected: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | uploaded | generated
    approved: Mapped[bool] = mapped_column(Boolean, default=True)  # generated cases start unapproved
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("agent_versions.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | done | failed
    trials: Mapped[int] = mapped_column(Integer, default=1)
    n_cases: Mapped[int] = mapped_column(Integer, default=0)
    pass_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    results: Mapped[list] = mapped_column(JSON, default=list)
    evalforge_experiment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class EvalJob(Base):
    """The queue entry behind a queued or running eval run (deleted when the run finishes). A worker holds a *lease*
    on the job and keeps renewing it while the run executes; if the worker dies (restart, crash, deploy), the lease
    runs out and any worker picks the run up again. Times are epoch seconds so the comparison is the same in SQLite
    and Postgres."""
    __tablename__ = "eval_jobs"
    run_id: Mapped[int] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), primary_key=True)
    scorer: Mapped[str] = mapped_column(String(20), default="judge")
    fault: Mapped[str | None] = mapped_column(String(40), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    worker: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lease_until: Mapped[float] = mapped_column(Float, default=0.0)  # 0: never claimed, or released


class AgentSchedule(Base):
    """Re-test an agent's latest version on a timer. Models, APIs and documents change under an agent that nobody
    edited; a scheduled re-test notices. Due times are epoch seconds (the scheduler compares and swaps them)."""
    __tablename__ = "agent_schedules"
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    every_hours: Mapped[int] = mapped_column(Integer, default=24)
    scorer: Mapped[str] = mapped_column(String(20), default="judge")
    robustness: Mapped[bool] = mapped_column(Boolean, default=False)
    max_drop: Mapped[float] = mapped_column(Float, default=10.0)  # alert if the pass rate falls by this many points
    min_pass_rate: Mapped[float | None] = mapped_column(Float, nullable=True)  # ...or ends up below this (0-1)
    webhook_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    next_run_at: Mapped[float] = mapped_column(Float, default=0.0)
    last_run_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(20))  # drop | below_floor | failed | unscored | skipped
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    seen: Mapped[bool] = mapped_column(Boolean, default=False)
    delivery: Mapped[str | None] = mapped_column(String(300), nullable=True)  # webhook outcome, if one is set
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class AgentTracing(Base):
    """Per-agent opt-in for sending live chats as OpenTelemetry traces (see telemetry.py). Off unless turned on."""
    __tablename__ = "agent_tracing"
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class EvalForgeImport(Base):
    """Which EvalForge reviewed failures an agent has already handled, so they're offered once: imported as a draft
    case (case_id), or skipped as a near-duplicate of an existing case. Deleting the case doesn't bring it back."""
    __tablename__ = "evalforge_imports"
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str] = mapped_column(String(20))  # imported | duplicate
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class InstanceInfo(Base):
    """Small key/value facts about this AgentForge installation (e.g. its id, so EvalForge can tell two
    installations' agent #1 apart)."""
    __tablename__ = "instance_info"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
