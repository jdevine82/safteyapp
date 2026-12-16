"""Licence register checks: who holds what, and what has expired or is due."""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..models import Licence, User
from .settings_store import get_setting


def kinds(db: DbSession) -> dict:
    return get_setting(db, "licence_kinds")


def label(db: DbSession, kind: str) -> str:
    return kinds(db).get(kind, {}).get("label", kind)


def status_of(lic: Licence, today: date | None = None) -> str:
    today = today or date.today()
    if lic.expires_on is None:
        return "current"
    if lic.expires_on < today:
        return "expired"
    if (lic.expires_on - today).days <= 30:
        return "due"
    return "current"


def check_user(db: DbSession, user: User, required: list[str]) -> list[str]:
    """Plain-language warnings for required licences that are missing or expired."""
    if not required:
        return []
    have = db.scalars(select(Licence).where(Licence.user_id == user.id, Licence.kind.in_(required))).all()
    out = []
    for k in required:
        mine = [l for l in have if l.kind == k]
        if not mine:
            out.append(f"No {label(db, k)} on file")
        elif all(status_of(l) == "expired" for l in mine):
            latest = max(l.expires_on for l in mine)
            out.append(f"{label(db, k)} expired {latest.strftime('%-d %b %Y')}")
    return out
