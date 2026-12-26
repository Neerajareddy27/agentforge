"""This installation's id. Agent ids are per database, so two AgentForge installations sending chats to one EvalForge
(say staging and production) both have an "agent #1"; every trace and every import filter carries
`agentforge.instance` so their traffic and reviews never mix. AGENTFORGE_INSTANCE_ID sets it; otherwise a random id is
created once and stored in the database."""

import os
import secrets
import threading

from sqlalchemy.exc import IntegrityError

from . import models

_cached: dict[str, str] = {}
_lock = threading.Lock()


def instance_id(db) -> str:
    explicit = os.getenv("AGENTFORGE_INSTANCE_ID", "").strip()
    if explicit:
        return explicit[:64]
    url = str(db.get_bind().url)
    with _lock:
        if url in _cached:
            return _cached[url]
        row = db.get(models.InstanceInfo, "instance_id")
        if row is None:
            db.add(models.InstanceInfo(key="instance_id", value=secrets.token_hex(6)))
            try:
                db.commit()
            except IntegrityError:  # another process created it first
                db.rollback()
            row = db.get(models.InstanceInfo, "instance_id")
        _cached[url] = row.value
        return row.value


def forget() -> None:
    """Tests recreate the database: drop the cached id."""
    _cached.clear()
