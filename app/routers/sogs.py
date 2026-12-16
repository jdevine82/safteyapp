"""SOGs (standard operating guidelines): versions, approval and publishing, acknowledgements,
and the link from library controls ("follow SOG: Isolation and proving dead")."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (CompetencyItem, CompetencySignoff, Control, Hazard, Sog, SogAck, SogVersion, User, now)
from ..services.notify import notify
from ..services.settings_store import get_setting, next_counter

router = APIRouter(prefix="/api/sogs", tags=["sogs"])

CONTENT = ("purpose", "scope", "steps", "ppe", "equipment", "hazard_ids", "control_ids", "references")


def _staff(db: DbSession) -> list[User]:
    return list(db.scalars(select(User).where(User.active.is_(True)).order_by(User.name)))


def _get_sog(db: DbSession, sog_id: int) -> Sog:
    s = db.get(Sog, sog_id)
    if not s:
        raise HTTPException(404, "SOG not found.")
    return s


def _can_see_draft(user: User, v: SogVersion) -> bool:
    return is_super(user) or user.can_approve_sogs or v.author_id == user.id


def _get_version(db: DbSession, user: User, vid: int) -> SogVersion:
    v = db.get(SogVersion, vid)
    if not v or (v.status in ("draft", "submitted") and not _can_see_draft(user, v)):
        raise HTTPException(404, "SOG not found.")
    return v


def _can_approve(db: DbSession, user: User, v: SogVersion) -> str | None:
    if not user.can_approve_sogs:
        return "You don't have the SOG approval permission."
    if get_setting(db, "author_cannot_approve_sogs") and v.author_id == user.id:
        return "The person who wrote a SOG can't publish it. Another approver must check it."
    return None


def problems(v: SogVersion) -> list[str]:
    out = []
    if not (v.purpose or "").strip():
        out.append("Add the purpose.")
    if not [s for s in (v.steps or []) if (s.get("text") or "").strip()]:
        out.append("Add at least one step.")
    if v.version > 1 and not (v.change_note or "").strip():
        out.append("Say what changed in this version.")
    return out


def acks_for(db: DbSession, v: SogVersion) -> dict:
    done = {a.user_id: a.acknowledged_at for a in db.scalars(select(SogAck).where(SogAck.version_id == v.id))}
    staff = _staff(db)
    return {"done": [{"user_id": u.id, "name": u.name, "at": done[u.id].isoformat()} for u in staff if u.id in done],
            "missing": [{"user_id": u.id, "name": u.name} for u in staff if u.id not in done]}


def version_json(db: DbSession, v: SogVersion, user: User) -> dict:
    s = v.sog
    names = {u.id: u.name for u in db.scalars(select(User))}
    hz = {h.id: h.name for h in db.scalars(select(Hazard).where(Hazard.id.in_(v.hazard_ids or [-1])))}
    ctl = db.scalars(select(Control).where(Control.id.in_(v.control_ids or [-1]))).all()
    editable = v.status == "draft" and (is_super(user) or v.author_id == user.id)
    mine = db.scalar(select(SogAck).where(SogAck.version_id == v.id, SogAck.user_id == user.id))
    d = {"id": v.id, "sog_id": s.id, "number": s.number, "title": s.title, "version": v.version, "status": v.status,
         "is_current": s.current_version_id == v.id, "author": names.get(v.author_id), "author_id": v.author_id,
         "purpose": v.purpose, "scope": v.scope, "steps": v.steps or [], "ppe": v.ppe or [], "equipment": v.equipment or [],
         "hazard_ids": v.hazard_ids or [], "hazards": [{"id": i, "name": hz.get(i)} for i in v.hazard_ids or [] if i in hz],
         "control_ids": v.control_ids or [], "controls": [{"id": c.id, "text": c.text, "hazard": c.hazard.name} for c in ctl],
         "references": v.references, "change_note": v.change_note, "material": v.material,
         "effective_date": v.effective_date.isoformat() if v.effective_date else None,
         "approved_by": names.get(v.approved_by), "approved_at": v.approved_at.isoformat() if v.approved_at else None,
         "decision_note": v.decision_note, "updated_at": v.updated_at.isoformat(),
         "acknowledged_at": mine.acknowledged_at.isoformat() if mine else None,
         "statement": get_setting(db, "sog_ack_statement"),
         "problems": problems(v) if v.status == "draft" else [],
         "versions": [{"id": x.id, "version": x.version, "status": x.status}
                      for x in db.scalars(select(SogVersion).where(SogVersion.sog_id == s.id).order_by(SogVersion.version))],
         "current_version_id": s.current_version_id,
         "competency_items": [{"id": i.id, "name": i.name} for i in
                              db.scalars(select(CompetencyItem).where(CompetencyItem.sog_id == s.id, CompetencyItem.active.is_(True)))],
         "can": {"edit": editable, "submit": editable,
                 "approve": v.status == "submitted" and _can_approve(db, user, v) is None,
                 "approve_blocked": _can_approve(db, user, v) if v.status == "submitted" else None,
                 "revise": is_super(user) and v.status == "published" and not _open_draft(db, s),
                 "ack": v.status == "published" and s.current_version_id == v.id and not mine}}
    if is_super(user) and v.status == "published":
        d["acks"] = acks_for(db, v)
    return d


def _open_draft(db: DbSession, s: Sog) -> SogVersion | None:
    return db.scalar(select(SogVersion).where(SogVersion.sog_id == s.id, SogVersion.status.in_(["draft", "submitted"])))


def sogs_to_ack(db: DbSession, user: User) -> list[dict]:
    rows = db.execute(select(Sog, SogVersion).join(SogVersion, SogVersion.id == Sog.current_version_id)
                      .where(Sog.archived.is_(False))).all()
    done = set(db.scalars(select(SogAck.version_id).where(SogAck.user_id == user.id)))
    return [{"sog_id": s.id, "version_id": v.id, "number": s.number, "title": s.title, "version": v.version}
            for s, v in rows if v.id not in done]


# ---------------------------------------------------------------- browse
@router.get("")
def list_sogs(q: str | None = None, hazard_id: int | None = None, status: str = "published",
              user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    out = []
    done = set(db.scalars(select(SogAck.version_id).where(SogAck.user_id == user.id)))
    for s in db.scalars(select(Sog).where(Sog.archived.is_(False)).order_by(Sog.number)):
        cur = db.get(SogVersion, s.current_version_id) if s.current_version_id else None
        draft = _open_draft(db, s)
        if status == "published":
            if not cur:
                continue
            v = cur
        else:  # drafts and submitted, for people who can see them
            if not draft or not _can_see_draft(user, draft):
                continue
            v = draft
        if q and q.lower() not in (s.title + " " + s.number + " " + (v.purpose or "")).lower():
            continue
        if hazard_id and hazard_id not in (v.hazard_ids or []):
            continue
        out.append({"id": s.id, "number": s.number, "title": s.title, "version": v.version, "version_id": v.id,
                    "status": v.status, "acknowledged": v.id in done if cur and v is cur else None,
                    "has_draft": bool(draft), "effective_date": v.effective_date.isoformat() if v.effective_date else None})
    return out


@router.get("/to-read")
def to_read(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return sogs_to_ack(db, user)


class NewSog(BaseModel):
    title: str = Field(min_length=3, max_length=200)


@router.post("")
def create(body: NewSog, request: Request, user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    s = Sog(number=f"BTB-SOG-{next_counter(db, 'sog'):03d}", title=body.title.strip(), created_by=user.id)
    db.add(s)
    db.flush()
    v = SogVersion(sog_id=s.id, version=1, author_id=user.id, material=True)
    db.add(v)
    db.flush()
    audit(db, user.id, "sog.created", "sog", s.id, request)
    db.commit()
    return {"id": s.id, "version_id": v.id}


@router.get("/versions/{vid}")
def get_version(vid: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return version_json(db, _get_version(db, user, vid), user)


@router.get("/{sog_id}")
def get_sog(sog_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    s = _get_sog(db, sog_id)
    vid = s.current_version_id
    if not vid:
        d = _open_draft(db, s)
        if not d or not _can_see_draft(user, d):
            raise HTTPException(404, "This SOG hasn't been published yet.")
        vid = d.id
    return version_json(db, db.get(SogVersion, vid), user)


# ---------------------------------------------------------------- drafts
class Step(BaseModel):
    text: str = Field(max_length=2000)
    warning: str | None = Field(None, max_length=500)


class SaveDraft(BaseModel):
    title: str | None = Field(None, max_length=200)
    purpose: str = Field("", max_length=4000)
    scope: str = Field("", max_length=4000)
    steps: list[Step] = []
    ppe: list[str] = []
    equipment: list[str] = []
    hazard_ids: list[int] = []
    control_ids: list[int] = []
    references: str = Field("", max_length=4000)
    change_note: str | None = Field(None, max_length=2000)
    material: bool | None = None


@router.put("/versions/{vid}")
def save_draft(vid: int, body: SaveDraft, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, vid)
    if v.status != "draft" or not (is_super(user) or v.author_id == user.id):
        raise HTTPException(400, "Only a draft can be changed.")
    if body.title and body.title.strip():
        v.sog.title = body.title.strip()
    v.purpose, v.scope, v.references = body.purpose, body.scope, body.references
    v.steps = [s.model_dump() for s in body.steps if s.text.strip()]
    v.ppe = [p.strip() for p in body.ppe if p.strip()]
    v.equipment = [p.strip() for p in body.equipment if p.strip()]
    v.hazard_ids = sorted({i for i in body.hazard_ids if db.get(Hazard, i)})
    v.control_ids = sorted({c.id for c in db.scalars(select(Control).where(Control.id.in_(body.control_ids or [-1])))})
    v.change_note = body.change_note
    if body.material is not None and v.version > 1:
        v.material = body.material
    db.commit()
    return version_json(db, v, user)


@router.post("/versions/{vid}/submit")
def submit(vid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, vid)
    if v.status != "draft" or not (is_super(user) or v.author_id == user.id):
        raise HTTPException(400, "Only a draft can be sent for approval.")
    if problems(v):
        raise HTTPException(400, " ".join(problems(v)))
    v.status, v.submitted_at = "submitted", now()
    approvers = [u for u in db.scalars(select(User).where(User.can_approve_sogs.is_(True), User.active.is_(True)))]
    notify(db, approvers, f"SOG to check: {v.sog.number}", v.sog.title, url=f"/#/sog/v/{v.id}")
    audit(db, user.id, "sog.submitted", "sog_version", v.id, request)
    db.commit()
    return version_json(db, v, user)


class Decision(BaseModel):
    note: str | None = Field(None, max_length=2000)
    effective_date: date | None = None


@router.post("/versions/{vid}/approve")
def approve(vid: int, body: Decision, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, vid)
    if v.status != "submitted":
        raise HTTPException(400, "Only a SOG waiting for approval can be published.")
    why = _can_approve(db, user, v)
    if why:
        raise HTTPException(403, why)
    s = v.sog
    prev = db.get(SogVersion, s.current_version_id) if s.current_version_id else None
    if prev:
        prev.status = "superseded"
    v.status, v.approved_by, v.approved_at, v.decision_note = "published", user.id, now(), body.note
    v.effective_date = body.effective_date or date.today()
    s.current_version_id = v.id
    # library controls that point here
    for c in db.scalars(select(Control).where(Control.sog_id == s.id)):
        if c.id not in (v.control_ids or []):
            c.sog_id = None
    for c in db.scalars(select(Control).where(Control.id.in_(v.control_ids or [-1]))):
        c.sog_id = s.id
    db.flush()
    if prev and not v.material:
        # a minor fix (typo, formatting): earlier acknowledgements carry over
        for a in db.scalars(select(SogAck).where(SogAck.version_id == prev.id)):
            db.add(SogAck(version_id=v.id, user_id=a.user_id, acknowledged_at=a.acknowledged_at))
    flagged = 0
    if prev and v.material:
        items = [i.id for i in db.scalars(select(CompetencyItem).where(CompetencyItem.sog_id == s.id))]
        for so in db.scalars(select(CompetencySignoff).where(CompetencySignoff.item_id.in_(items or [-1]),
                                                              CompetencySignoff.status == "competent")):
            so.refresh_flag = f"{s.number} changed (version {v.version})"
            flagged += 1
    if v.material or not prev:
        notify(db, _staff(db), f"New SOG to read: {s.title}" if not prev else f"SOG updated, please read: {s.title}",
               v.change_note or (v.purpose or "")[:200], url=f"/#/sog/{s.id}")
    audit(db, user.id, "sog.published", "sog_version", v.id, request, material=v.material, refreshers_flagged=flagged)
    db.commit()
    return version_json(db, v, user)


@router.post("/versions/{vid}/reject")
def reject(vid: int, body: Decision, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, vid)
    if v.status != "submitted" or not user.can_approve_sogs:
        raise HTTPException(403, "You can't send this SOG back.")
    if not (body.note or "").strip():
        raise HTTPException(400, "Say what needs to change.")
    v.status, v.decision_note = "draft", body.note
    notify(db, [db.get(User, v.author_id)], f"SOG sent back: {v.sog.number}", body.note, url=f"/#/sog/v/{v.id}")
    audit(db, user.id, "sog.rejected", "sog_version", v.id, request)
    db.commit()
    return version_json(db, v, user)


@router.delete("/versions/{vid}")
def discard(vid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, vid)
    if v.status != "draft" or not (is_super(user) or v.author_id == user.id):
        raise HTTPException(400, "Only a draft can be discarded.")
    s = v.sog
    db.delete(v)
    if not s.current_version_id:
        db.flush()
        if not db.scalar(select(SogVersion.id).where(SogVersion.sog_id == s.id)):
            db.delete(s)
    audit(db, user.id, "sog.draft_discarded", "sog", s.id, request)
    db.commit()
    return {"ok": True}


class Revise(BaseModel):
    material: bool = True


@router.post("/{sog_id}/revise")
def revise(sog_id: int, body: Revise, request: Request, user: User = Depends(require_role("supervisor")),
           db: DbSession = Depends(get_db)):
    s = _get_sog(db, sog_id)
    if _open_draft(db, s):
        raise HTTPException(400, "There is already a draft of this SOG.")
    cur = db.get(SogVersion, s.current_version_id) if s.current_version_id else None
    if not cur:
        raise HTTPException(400, "This SOG has no published version yet.")
    v = SogVersion(sog_id=s.id, version=cur.version + 1, author_id=user.id, material=body.material,
                   **{k: getattr(cur, k) for k in CONTENT})
    db.add(v)
    db.flush()
    audit(db, user.id, "sog.revision_started", "sog_version", v.id, request)
    db.commit()
    return {"version_id": v.id}


@router.post("/versions/{vid}/ack")
def acknowledge(vid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, vid)
    if v.status != "published" or v.sog.current_version_id != v.id:
        raise HTTPException(409, "A newer version has been published. Reload and read it.")
    if not db.scalar(select(SogAck).where(SogAck.version_id == v.id, SogAck.user_id == user.id)):
        db.add(SogAck(version_id=v.id, user_id=user.id))
        audit(db, user.id, "sog.acknowledged", "sog_version", v.id, request)
        db.commit()
    return version_json(db, v, user)


@router.post("/{sog_id}/archive")
def archive(sog_id: int, request: Request, user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    if not user.can_approve_sogs:
        raise HTTPException(403, "You don't have the SOG approval permission.")
    s = _get_sog(db, sog_id)
    s.archived = True
    for c in db.scalars(select(Control).where(Control.sog_id == s.id)):
        c.sog_id = None
    audit(db, user.id, "sog.archived", "sog", s.id, request)
    db.commit()
    return {"ok": True}
