"""Admin: add, change and deactivate people; login resets; approval switches."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..audit import audit
from ..config import settings
from ..db import get_db
from ..deps import current_user, require_admin
from ..models import ROLES, Session, User
from ..services.notify import send_email
from ..services.settings_store import get_setting
from .auth import issue_login_token, revoke_all_sessions, user_json

router = APIRouter(prefix="/api/users", tags=["users"])


class UserIn(BaseModel):
    email: str
    name: str
    role: str = "worker"
    phone: str | None = None
    is_apprentice: bool = False


class UserPatch(BaseModel):
    name: str | None = None
    phone: str | None = None
    role: str | None = None
    is_apprentice: bool | None = None
    active: bool | None = None
    can_approve_swms: bool | None = None
    can_approve_sogs: bool | None = None
    can_approve_forms: bool | None = None


def _admin_json(db: DbSession, u: User) -> dict:
    d = user_json(u)
    d.update({"active": u.active, "has_password": bool(u.password_hash),
              "sm8_linked": bool(u.sm8_staff_uuid), "locked": bool(u.locked_until),
              "devices": db.scalar(select(func.count()).select_from(Session).where(
                  Session.user_id == u.id, Session.revoked.is_(False)))})
    return d


def _active_admins(db: DbSession) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True)))


def _link(tok: str) -> str:
    return f"{settings.base_url}/#/set-password/{tok}"


@router.get("/staff")
def staff_list(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """Names only, for picking people (owners of actions, co-signers). Any logged-in user."""
    return [{"id": u.id, "name": u.name, "role": u.role, "is_apprentice": u.is_apprentice}
            for u in db.scalars(select(User).where(User.active.is_(True)).order_by(User.name))]


@router.get("")
def list_users(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    users = db.scalars(select(User).order_by(User.active.desc(), User.name)).all()
    return {"users": [_admin_json(db, u) for u in users],
            "author_rule": get_setting(db, "author_cannot_approve_swms"),
            "author_rule_sogs": get_setting(db, "author_cannot_approve_sogs"),
            "swms_approvers": sum(1 for u in users if u.active and u.can_approve_swms)}


@router.post("")
def create_user(body: UserIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    email = body.email.strip().lower()
    if "@" not in email:
        raise HTTPException(400, "Enter a valid email.")
    if body.role not in ROLES:
        raise HTTPException(400, "Unknown role.")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(400, "Someone already has that email.")
    u = User(email=email, name=body.name.strip(), role=body.role, phone=body.phone,
             is_apprentice=body.is_apprentice and body.role == "worker")
    db.add(u)
    db.flush()
    tok = issue_login_token(db, u, "set_password", hours=72)
    audit(db, admin.id, "user.created", "user", u.id, request, email=email, role=body.role)
    db.commit()
    emailed = send_email(email, "Your Border to Border Safety login",
                         f"Hi {u.name},\n\nAn account has been made for you. Set your password within 3 days:\n{_link(tok)}")
    return {"user": _admin_json(db, u), "set_password_link": _link(tok), "emailed": emailed}


@router.patch("/{user_id}")
def update_user(user_id: int, body: UserPatch, request: Request, admin: User = Depends(require_admin),
                db: DbSession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "No such user.")
    changes = body.model_dump(exclude_none=True)
    if "role" in changes and changes["role"] not in ROLES:
        raise HTTPException(400, "Unknown role.")
    losing_admin = u.role == "admin" and u.active and (
        changes.get("role", "admin") != "admin" or changes.get("active") is False)
    if losing_admin and _active_admins(db) <= 1:
        raise HTTPException(400, "This is the last admin. Make someone else an admin first.")
    if changes.get("is_apprentice") and changes.get("role", u.role) != "worker":
        raise HTTPException(400, "Only workers can be marked as apprentices.")
    before = {k: getattr(u, k) for k in changes}
    for k, v in changes.items():
        setattr(u, k, v.strip() if isinstance(v, str) else v)
    if changes.get("role") in ("supervisor", "admin"):
        u.is_apprentice = False
    if changes.get("active") is False:
        revoke_all_sessions(db, u.id)  # deactivating signs them out of every device
    if "role" in changes and changes["role"] != before.get("role"):
        revoke_all_sessions(db, u.id)  # new role needs a fresh login (and MFA for supervisors)
    audit(db, admin.id, "user.updated", "user", u.id, request,
          before={k: before[k] for k in changes}, after=changes)
    db.commit()
    return _admin_json(db, u)


@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "No such user.")
    u.password_hash = None
    u.must_set_password = True
    revoke_all_sessions(db, u.id)
    tok = issue_login_token(db, u, "reset_password", hours=72)
    audit(db, admin.id, "user.password_reset", "user", u.id, request)
    db.commit()
    emailed = send_email(u.email, "Set a new Border to Border Safety password",
                         f"An admin reset your password. Set a new one within 3 days:\n{_link(tok)}")
    return {"set_password_link": _link(tok), "emailed": emailed}


@router.post("/{user_id}/reset-mfa")
def reset_mfa(user_id: int, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "No such user.")
    u.totp_secret_enc = None
    u.totp_enabled = False
    revoke_all_sessions(db, u.id)
    audit(db, admin.id, "user.mfa_reset", "user", u.id, request)
    db.commit()
    return {"ok": True}


@router.post("/{user_id}/sign-out-everywhere")
def sign_out_everywhere(user_id: int, request: Request, admin: User = Depends(require_admin),
                        db: DbSession = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "No such user.")
    n = revoke_all_sessions(db, u.id)
    audit(db, admin.id, "user.signed_out_everywhere", "user", u.id, request, sessions=n)
    db.commit()
    return {"signed_out": n}
