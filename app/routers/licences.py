"""Licence and ticket register: each person's licences with expiry dates and a photo of the card."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_admin
from ..models import Licence, StoredFile, User, now
from ..security import sign_file_link
from ..services.licences import kinds, label, status_of

router = APIRouter(prefix="/api/licences", tags=["licences"])


class LicenceIn(BaseModel):
    user_id: int | None = None
    kind: str
    number: str | None = Field(None, max_length=80)
    issued_on: date | None = None
    expires_on: date | None = None
    card_file_id: str | None = None


def licence_json(db: DbSession, l: Licence) -> dict:
    return {"id": l.id, "user_id": l.user_id, "user": l.user.name, "kind": l.kind, "label": label(db, l.kind),
            "number": l.number, "issued_on": l.issued_on.isoformat() if l.issued_on else None,
            "expires_on": l.expires_on.isoformat() if l.expires_on else None,
            "days_left": (l.expires_on - date.today()).days if l.expires_on else None,
            "status": status_of(l), "verified": l.verified_at is not None,
            "card": sign_file_link(l.card_file_id) if l.card_file_id else None}


def _can_edit(user: User, l_user_id: int) -> bool:
    return user.role == "admin" or user.id == l_user_id


@router.get("/kinds")
def get_kinds(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return [{"key": k, **v} for k, v in kinds(db).items()]


@router.get("")
def list_licences(user_id: int | None = None, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """Your own licences; supervisors and admins can see anyone's (spec: see at a glance who may do which task)."""
    q = select(Licence).order_by(Licence.user_id, Licence.kind)
    if user_id is None:
        q = q.where(Licence.user_id == user.id)
    elif user_id != user.id and not is_super(user):
        raise HTTPException(403, "You can only see your own licences.")
    else:
        q = q.where(Licence.user_id == user_id)
    return [licence_json(db, l) for l in db.scalars(q)]


@router.get("/register")
def register(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    if not is_super(user):
        raise HTTPException(403, "Supervisors and admins only.")
    users = db.scalars(select(User).where(User.active.is_(True)).order_by(User.name)).all()
    lics = db.scalars(select(Licence)).all()
    by_user = {}
    for l in lics:
        by_user.setdefault(l.user_id, []).append(licence_json(db, l))
    return [{"user_id": u.id, "name": u.name, "licences": by_user.get(u.id, [])} for u in users]


@router.post("")
def add_licence(body: LicenceIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    target = body.user_id or user.id
    if not _can_edit(user, target):
        raise HTTPException(403, "Only admins can add licences for other people.")
    if body.kind not in kinds(db):
        raise HTTPException(400, "Choose the licence type.")
    if not db.get(User, target):
        raise HTTPException(404, "Person not found.")
    if body.card_file_id:
        f = db.get(StoredFile, body.card_file_id)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "The card photo hasn't finished uploading.")
    l = Licence(user_id=target, kind=body.kind, number=(body.number or "").strip() or None, issued_on=body.issued_on,
                expires_on=body.expires_on, card_file_id=body.card_file_id)
    if user.role == "admin":
        l.verified_by, l.verified_at = user.id, now()
    db.add(l)
    db.flush()
    audit(db, user.id, "licence.added", "licence", l.id, request, holder=target, kind=l.kind,
          expires_on=str(l.expires_on) if l.expires_on else None)
    db.commit()
    db.refresh(l)
    return licence_json(db, l)


@router.patch("/{licence_id}")
def edit_licence(licence_id: int, body: LicenceIn, request: Request, user: User = Depends(current_user),
                 db: DbSession = Depends(get_db)):
    l = db.get(Licence, licence_id)
    if not l or not _can_edit(user, l.user_id):
        raise HTTPException(404, "Licence not found.")
    if body.kind not in kinds(db):
        raise HTTPException(400, "Choose the licence type.")
    if body.card_file_id and body.card_file_id != l.card_file_id:
        f = db.get(StoredFile, body.card_file_id)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "The card photo hasn't finished uploading.")
        l.card_file_id = body.card_file_id
    before = {"number": l.number, "expires_on": str(l.expires_on) if l.expires_on else None}
    l.kind, l.number, l.issued_on, l.expires_on = body.kind, body.number, body.issued_on, body.expires_on
    l.reminded = []
    if user.role == "admin":
        l.verified_by, l.verified_at = user.id, now()
    else:
        l.verified_by, l.verified_at = None, None  # a worker's change needs checking again
    audit(db, user.id, "licence.updated", "licence", l.id, request, before=before,
          after={"number": l.number, "expires_on": str(l.expires_on) if l.expires_on else None})
    db.commit()
    return licence_json(db, l)


@router.post("/{licence_id}/verify")
def verify(licence_id: int, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    l = db.get(Licence, licence_id)
    if not l:
        raise HTTPException(404, "Licence not found.")
    l.verified_by, l.verified_at = admin.id, now()
    audit(db, admin.id, "licence.verified", "licence", l.id, request)
    db.commit()
    return licence_json(db, l)


@router.delete("/{licence_id}")
def delete_licence(licence_id: int, request: Request, admin: User = Depends(require_admin),
                   db: DbSession = Depends(get_db)):
    l = db.get(Licence, licence_id)
    if not l:
        raise HTTPException(404, "Licence not found.")
    audit(db, admin.id, "licence.deleted", "licence", l.id, request, holder=l.user_id, kind=l.kind, number=l.number)
    db.delete(l)
    db.commit()
    return {"ok": True}
