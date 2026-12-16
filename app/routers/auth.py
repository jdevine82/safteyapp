"""Sign in, second factor, password set and reset, sign out."""
import io
from datetime import datetime, timedelta, timezone

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..audit import audit
from ..config import settings
from ..db import get_db
from ..deps import COOKIE, current_session, current_user, load_session
from ..models import LoginToken, PushSubscription, Session, User, now
from ..ratelimit import limit
from ..security import (decrypt, encrypt, hash_password, new_token, new_totp_secret, password_problem,
                        token_hash, totp_uri, verify_password, verify_totp)
from ..services.notify import send_email

router = APIRouter(prefix="/api/auth", tags=["auth"])
MAX_FAILS = 5
LOCK_MINUTES = 15


class LoginIn(BaseModel):
    email: str
    password: str


class CodeIn(BaseModel):
    code: str


class SetPasswordIn(BaseModel):
    token: str
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class EmailIn(BaseModel):
    email: str


def user_json(u: User) -> dict:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "is_apprentice": u.is_apprentice,
            "phone": u.phone, "can_approve_swms": u.can_approve_swms, "can_approve_sogs": u.can_approve_sogs,
            "can_approve_forms": u.can_approve_forms, "prefs": u.prefs or {}, "mfa_enabled": u.totp_enabled}


def _session_state(s: Session) -> dict:
    u = s.user
    return {"user": user_json(u), "csrf": s.csrf,
            "mfa_required": u.needs_mfa and not s.mfa_ok,
            "mfa_setup_required": u.needs_mfa and not u.totp_enabled,
            "admin_unlocked": bool(s.admin_active_at and datetime.now(timezone.utc) - s.admin_active_at
                                   < timedelta(minutes=settings.admin_idle_minutes)),
            "vapid_public_key": settings.vapid_public_key or None}


def issue_login_token(db: DbSession, user: User, purpose: str, hours: int = 72) -> str:
    tok = new_token()
    db.add(LoginToken(token_hash=token_hash(tok), user_id=user.id, purpose=purpose,
                      expires_at=now() + timedelta(hours=hours)))
    return tok


def revoke_all_sessions(db: DbSession, user_id: int) -> int:
    n = 0
    for s in db.scalars(select(Session).where(Session.user_id == user_id, Session.revoked.is_(False))):
        s.revoked = True
        n += 1
    for p in db.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id)):
        db.delete(p)
    return n


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: DbSession = Depends(get_db)):
    limit(request, "login", 20, 600)
    email = body.email.strip().lower()
    u = db.scalar(select(User).where(User.email == email))
    t = now()
    if u and u.locked_until and u.locked_until > t:
        raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes or ask an admin.")
    if not u or not u.active or not verify_password(u.password_hash, body.password):
        if u:
            u.failed_logins += 1
            if u.failed_logins >= MAX_FAILS:
                u.locked_until = t + timedelta(minutes=LOCK_MINUTES)
                u.failed_logins = 0
                audit(db, u.id, "login.locked", "user", u.id, request)
            db.commit()
        raise HTTPException(401, "Email or password is wrong.")
    u.failed_logins = 0
    u.locked_until = None
    token = new_token()
    life = timedelta(hours=settings.elevated_session_hours) if u.needs_mfa else timedelta(days=settings.worker_session_days)
    s = Session(token_hash=token_hash(token), user_id=u.id, csrf=new_token(), mfa_ok=not u.needs_mfa,
                expires_at=t + life, user_agent=(request.headers.get("user-agent") or "")[:300])
    db.add(s)
    audit(db, u.id, "login", "user", u.id, request)
    db.commit()
    db.refresh(s)
    response.set_cookie(COOKIE, token, httponly=True, secure=settings.cookie_secure, samesite="lax",
                        max_age=int(life.total_seconds()), path="/")
    return _session_state(s)


def _partial(request: Request, db: DbSession) -> Session:
    s = load_session(request, db)
    if not s:
        raise HTTPException(401, "Please sign in.")
    if request.method != "GET" and request.headers.get("x-csrf-token") != s.csrf:
        raise HTTPException(403, "Security check failed. Reload the page and try again.")
    return s


@router.get("/me")
def me(request: Request, db: DbSession = Depends(get_db)):
    s = load_session(request, db)
    if not s:
        raise HTTPException(401, "Please sign in.")
    return _session_state(s)


@router.get("/mfa/setup")
def mfa_setup(request: Request, db: DbSession = Depends(get_db)):
    s = _partial(request, db)
    u = s.user
    if u.totp_enabled:
        raise HTTPException(400, "Already set up. Ask an admin to reset it if you lost your phone.")
    if not u.totp_secret_enc:
        u.totp_secret_enc = encrypt(new_totp_secret())
        db.commit()
    secret = decrypt(u.totp_secret_enc)
    uri = totp_uri(secret, u.email)
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
    buf = io.BytesIO()
    img.save(buf)
    return {"secret": secret, "uri": uri, "qr_svg": buf.getvalue().decode()}


@router.post("/mfa")
def mfa(body: CodeIn, request: Request, db: DbSession = Depends(get_db)):
    limit(request, "mfa", 10, 300)
    s = _partial(request, db)
    u = s.user
    secret = decrypt(u.totp_secret_enc) if u.totp_secret_enc else None
    if not secret or not verify_totp(secret, body.code):
        audit(db, u.id, "mfa.failed", "user", u.id, request)
        db.commit()
        raise HTTPException(401, "That code didn't match. Check your authenticator app and try again.")
    if not u.totp_enabled:
        u.totp_enabled = True
        audit(db, u.id, "mfa.enabled", "user", u.id, request)
    s.mfa_ok = True
    if u.role == "admin":
        s.admin_active_at = now()
    db.commit()
    return _session_state(s)


@router.post("/unlock-admin")
def unlock_admin(body: CodeIn, request: Request, s: Session = Depends(current_session), db: DbSession = Depends(get_db)):
    limit(request, "mfa", 10, 300)
    u = s.user
    if u.role != "admin":
        raise HTTPException(403, "Admins only.")
    if not verify_totp(decrypt(u.totp_secret_enc) or "", body.code):
        raise HTTPException(401, "That code didn't match.")
    s.admin_active_at = now()
    db.commit()
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, db: DbSession = Depends(get_db)):
    s = load_session(request, db)
    if s:
        s.revoked = True
        audit(db, s.user_id, "logout", "user", s.user_id, request)
        db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/set-password")
def set_password(body: SetPasswordIn, request: Request, db: DbSession = Depends(get_db)):
    limit(request, "setpw", 10, 600)
    lt = db.scalar(select(LoginToken).where(LoginToken.token_hash == token_hash(body.token)))
    if not lt or lt.used_at or lt.expires_at < now():
        raise HTTPException(400, "This link has expired. Ask an admin for a new one.")
    problem = password_problem(body.password)
    if problem:
        raise HTTPException(400, problem)
    u = db.get(User, lt.user_id)
    u.password_hash = hash_password(body.password)
    u.must_set_password = False
    u.failed_logins = 0
    u.locked_until = None
    lt.used_at = now()
    revoke_all_sessions(db, u.id)
    audit(db, u.id, "password.set", "user", u.id, request, purpose=lt.purpose)
    db.commit()
    return {"ok": True, "email": u.email}


@router.post("/forgot")
def forgot(body: EmailIn, request: Request, db: DbSession = Depends(get_db)):
    """Always answers the same way so it can't be used to find out who has an account."""
    limit(request, "forgot", 5, 900)
    u = db.scalar(select(User).where(User.email == body.email.strip().lower(), User.active.is_(True)))
    if u:
        tok = issue_login_token(db, u, "reset_password", hours=2)
        audit(db, u.id, "password.reset_requested", "user", u.id, request)
        db.commit()
        send_email(u.email, "Reset your Border to Border Safety password",
                   f"Open this link within 2 hours to set a new password:\n{settings.base_url}/#/set-password/{tok}\n\n"
                   "If you didn't ask for this, ignore this email.")
    return {"ok": True, "message": "If that email has an account, a reset link is on its way."}


@router.post("/change-password")
def change_password(body: ChangePasswordIn, request: Request, user: User = Depends(current_user),
                    db: DbSession = Depends(get_db)):
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(400, "Your current password is wrong.")
    problem = password_problem(body.new_password)
    if problem:
        raise HTTPException(400, problem)
    user.password_hash = hash_password(body.new_password)
    audit(db, user.id, "password.changed", "user", user.id, request)
    db.commit()
    return {"ok": True}


class PrefsIn(BaseModel):
    theme: str | None = None
    large_buttons: bool | None = None


@router.post("/prefs")
def prefs(body: PrefsIn, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    p = dict(user.prefs or {})
    for k, v in body.model_dump(exclude_none=True).items():
        p[k] = v
    user.prefs = p
    db.commit()
    return {"prefs": p}


class PushIn(BaseModel):
    endpoint: str
    keys: dict


@router.post("/push-subscribe")
def push_subscribe(body: PushIn, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if not sub:
        db.add(PushSubscription(user_id=user.id, endpoint=body.endpoint, p256dh=body.keys.get("p256dh", ""),
                                auth=body.keys.get("auth", "")))
    else:
        sub.user_id = user.id
    db.commit()
    return {"ok": True}
