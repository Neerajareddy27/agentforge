import re
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, demo, models
from ..db import get_db

router = APIRouter(prefix="/api/auth", tags=["auth"])
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SignupIn(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=200)
    name: str = ""

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("invalid email address")
        return v


class LoginIn(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: int
    email: str
    name: str


class TokenOut(BaseModel):
    token: str
    user: UserOut


def _user_out(u: models.User) -> UserOut:
    return UserOut(id=u.id, email=u.email, name=u.name)


@router.post("/signup", response_model=TokenOut, status_code=201)
def signup(body: SignupIn, db: Session = Depends(get_db)):
    if db.scalar(select(models.User).where(models.User.email == body.email)):
        raise HTTPException(409, "an account with this email already exists")
    u = models.User(email=body.email, name=body.name.strip(), password_hash=auth.hash_password(body.password))
    db.add(u)
    db.commit()
    return TokenOut(token=auth.issue_token(db, u), user=_user_out(u))


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    u = db.scalar(select(models.User).where(models.User.email == body.email.strip().lower()))
    # same message whether the email exists or not, so the endpoint can't be used to discover accounts
    if not u or not auth.verify_password(body.password, u.password_hash):
        raise HTTPException(401, "wrong email or password")
    return TokenOut(token=auth.issue_token(db, u), user=_user_out(u))


@router.post("/logout", status_code=204)
def logout(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    raw = auth._bearer(authorization)
    if raw:
        auth.revoke_token(db, raw)


@router.get("/me", response_model=UserOut)
def me(user: models.User = Depends(auth.current_user)):
    return _user_out(user)


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyOut(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None


@router.post("/api-keys", status_code=201)
def create_api_key(body: ApiKeyIn, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    """The key is shown once; only its hash is stored."""
    return {"key": auth.issue_token(db, user, kind="api", name=body.name)}


@router.get("/api-keys", response_model=list[ApiKeyOut])
def list_api_keys(user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return db.scalars(select(models.Token).where(models.Token.user_id == user.id, models.Token.kind == "api")).all()


@router.delete("/api-keys/{key_id}", status_code=204)
def delete_api_key(key_id: int, user: models.User = Depends(auth.current_user), db: Session = Depends(get_db)):
    t = db.get(models.Token, key_id)
    if not t or t.user_id != user.id or t.kind != "api":
        raise HTTPException(404, "key not found")
    db.delete(t)
    db.commit()


@router.post("/demo", response_model=TokenOut)
def demo_login(db: Session = Depends(get_db)):
    """Demo mode only: sign the visitor into the shared, read-only demo workspace. No password involved."""
    if not demo.ENABLED:
        raise HTTPException(404, "not found")
    u = db.scalar(select(models.User).where(models.User.email == demo.DEMO_EMAIL))
    if not u:
        raise HTTPException(503, "the demo workspace is not set up")
    return TokenOut(token=auth.issue_token(db, u), user=_user_out(u))
