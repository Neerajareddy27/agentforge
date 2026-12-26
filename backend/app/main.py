import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from . import demo, jobs, models, telemetry  # noqa: F401
from .db import Base, engine
from .routers import agents, auth, tests

Base.metadata.create_all(engine)



@asynccontextmanager
async def lifespan(app: FastAPI):
    # Eval runs live in a database-backed queue (jobs.py): this process works through it unless workers run separately.
    worker = os.getenv("AGENTFORGE_WORKER", "1") != "0" and not jobs.INLINE
    if worker:
        jobs.start()
    yield
    if worker:
        jobs.stop()
    telemetry.shutdown()  # send traces still waiting in the batch


app = FastAPI(title="AgentForge", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","),
                   allow_methods=["*"], allow_headers=["*"])
for r in (auth, agents, tests):
    app.include_router(r.router)


@app.middleware("http")
async def demo_guard(request: Request, call_next):
    if demo.ENABLED and not demo.write_allowed(request.method, request.url.path):
        return JSONResponse({"detail": "This is a read-only demo. Run AgentForge yourself to build agents."}, status_code=403)
    return await call_next(request)


@app.get("/api/meta")
def meta():
    return {"demo": demo.ENABLED, "session_chats": demo.SESSION_CHATS if demo.ENABLED else None}


@app.get("/health")
def health():
    return {"status": "ok"}
