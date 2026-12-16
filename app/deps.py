"""Request dependencies: who is logged in, and role checks done on the server."""
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .config import settings
from .db import get_db
from .models import Session, User
from .security import token_hash

COOKIE = "b2b_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
ROLE_RANK = {"worker": 1, "supervisor": 2, "admin": 3}


def load_session(request: Request, db: DbSession) -> Session | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    s = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
    if not s or s.revoked or s.expires_at < datetime.now(timezone.utc) or not s.user.active:
        return None
    return s


def current_session(request: Request, db: DbSession = Depends(get_db)) -> Session:
    s = load_session(request, db)
    if not s:
        raise HTTPException(401, "Please sign in.")
    if request.method not in SAFE_METHODS:
        if request.headers.get("x-csrf-token") != s.csrf:
            raise HTTPException(403, "Security check failed. Reload the page and try again.")
    if s.user.needs_mfa and not s.mfa_ok:
        raise HTTPException(401, "Second factor needed.")
    now = datetime.now(timezone.utc)
    if (now - s.last_seen) > timedelta(minutes=1):
        s.last_seen = now
        db.commit()
    request.state.session = s
    return s


def current_user(s: Session = Depends(current_session)) -> User:
    return s.user


def require_role(min_role: str):
    def dep(user: User = Depends(current_user)) -> User:
        if ROLE_RANK.get(user.role, 0) < ROLE_RANK[min_role]:
            raise HTTPException(403, "You don't have permission to do that.")
        return user
    return dep


def require_admin(s: Session = Depends(current_session), db: DbSession = Depends(get_db)) -> User:
    """Admin functions lock again after a period of inactivity (spec: Login on a phone).
    Unlock with the authenticator code at POST /api/auth/unlock-admin."""
    if s.user.role != "admin":
        raise HTTPException(403, "Admins only.")
    now = datetime.now(timezone.utc)
    if not s.admin_active_at or now - s.admin_active_at > timedelta(minutes=settings.admin_idle_minutes):
        raise HTTPException(423, "Admin pages are locked after inactivity. Enter your code to unlock.")
    s.admin_active_at = now
    db.commit()
    return s.user
