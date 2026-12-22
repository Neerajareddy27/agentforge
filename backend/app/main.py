import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import models  # noqa: F401
from .db import Base, engine
from .routers import agents, auth, tests

Base.metadata.create_all(engine)

app = FastAPI(title="AgentForge", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","),
                   allow_methods=["*"], allow_headers=["*"])
for r in (auth, agents, tests):
    app.include_router(r.router)


@app.get("/health")
def health():
    return {"status": "ok"}
