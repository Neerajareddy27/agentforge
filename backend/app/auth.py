"""Email + password accounts. Passwords: scrypt (stdlib) with a per-user salt. Tokens: random, only their
SHA-256 is stored, so a database leak doesn't hand out live sessions."""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .db import get_db

SESSION_DAYS = 14
_SCRYPT = dict(n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), **_SCRYPT)
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user: models.User, kind: str = "session", name: str = "") -> str:
    raw = ("af_" if kind == "api" else "afs_") + secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS) if kind == "session" else None
    db.add(models.Token(user_id=user.id, token_hash=_digest(raw), kind=kind, name=name, prefix=raw[:10],
                        expires_at=expires))
    db.commit()
    return raw


def revoke_token(db: Session, raw: str) -> None:
    t = db.scalar(select(models.Token).where(models.Token.token_hash == _digest(raw)))
    if t:
        db.delete(t)
        db.commit()


def _user_for(db: Session, raw: str | None, kinds: tuple[str, ...]) -> models.User | None:
    if not raw:
        return None
    t = db.scalar(select(models.Token).where(models.Token.token_hash == _digest(raw)))
    if not t or t.kind not in kinds:
        return None
    exp = t.expires_at
    if exp is not None and (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) < datetime.now(timezone.utc):
        return None
    t.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return db.get(models.User, t.user_id)


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def current_user(authorization: str | None = Header(None), db: Session = Depends(get_db)) -> models.User:
    """Signed-in browser session (the dashboard forwards the session token as a bearer token)."""
    u = _user_for(db, _bearer(authorization), ("session",))
    if not u:
        raise HTTPException(401, "not signed in")
    return u


def session_or_api_user(authorization: str | None = Header(None), db: Session = Depends(get_db)) -> models.User:
    """Chat endpoint: accepts a session or an API key, so agents can be called from other programs."""
    u = _user_for(db, _bearer(authorization), ("session", "api"))
    if not u:
        raise HTTPException(401, "missing or invalid token")
    return u
