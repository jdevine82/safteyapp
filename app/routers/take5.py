"""Take 5: submit (online or from the offline queue), supervisor acknowledge, co-sign,
late control photos, and PDF download."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..access import can_see_job, is_super, job_or_404
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (Control, Hazard, Signature, StoredFile, SuggestionRecord, Take5, Take5Control, Take5Hazard,
                      Take5Photo, TaskType, User, now)
from ..security import sign_file_link
from ..services import servicem8
from ..services.notify import notify
from ..services.pdf import fmt_dt, take5_pdf
from ..services.risk import LEVELS, at_or_above, worst
from ..services.settings_store import get_setting, next_counter
from ..services.storage import save_bytes
from .files import save_signature

router = APIRouter(prefix="/api/take5", tags=["take5"])


class ControlIn(BaseModel):
    control_id: int | None = None
    text: str = Field(max_length=300)
    level: str = "administrative"
    custom: bool = False
    source: str | None = None  # library | ai | past_job | user
    photo_required: bool = False
    photo_later: bool = False
    photo_ids: list[str] = []


class HazardIn(BaseModel):
    hazard_id: int | None = None
    name: str = Field(max_length=200)
    custom: bool = False
    source: str | None = None  # rule | library | ai | past_job | user
    residual_risk: str = "low"
    controls: list[ControlIn] = []


class SignatureIn(BaseModel):
    user_id: int | None = None
    name: str
    note: str | None = None
    signed_at: datetime
    lat: float | None = None
    lng: float | None = None
    png: str


class SuggestionIn(BaseModel):
    item_type: str
    item_id: int | None = None
    source: str
    outcome: str
    text: str | None = None


class Take5In(BaseModel):
    id: str = Field(min_length=10, max_length=36)
    job_id: int | None = None
    location_text: str | None = None
    task_type_id: int | None = None
    task_text: str | None = None
    started_at: datetime | None = None
    signed_at: datetime
    lat: float | None = None
    lng: float | None = None
    gps_accuracy_m: float | None = None
    what_is_different: str | None = None
    swms_or_permit_applies: str | None = None
    decision: str
    completed_offline: bool = False
    hazards: list[HazardIn]
    area_photo_ids: list[str] = []
    signatures: list[SignatureIn]
    suggestions: list[SuggestionIn] = []
    ask_text: str | None = None  # what the worker typed in the home-screen box, if they started from there


SOURCES = {"rule", "library", "past_job", "ai", "user"}


def _src(v: str | None) -> str | None:
    return v if v in SOURCES else None


def _users(db, ids):
    return [u for u in db.scalars(select(User).where(User.id.in_(ids)))] if ids else []


def _supervisors(db: DbSession) -> list[User]:
    return list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))


def _photos(db: DbSession, t5: Take5):
    by_ctl, area = {}, []
    for p in t5.photos:
        f = db.get(StoredFile, p.file_id)
        if p.take5_control_id:
            by_ctl.setdefault(p.take5_control_id, []).append(f)
        else:
            area.append(f)
    return by_ctl, area


def _missing_photos(t5: Take5, by_ctl: dict) -> list[Take5Control]:
    return [c for h in t5.hazards for c in h.controls if c.photo_required and not by_ctl.get(c.id)]


def render_pdf(db: DbSession, t5: Take5) -> StoredFile:
    sigs = [(s, db.get(StoredFile, s.file_id)) for s in db.scalars(
        select(Signature).where(Signature.entity == "take5", Signature.entity_id == t5.id).order_by(Signature.signed_at))]
    by_ctl, area = _photos(db, t5)
    lh = t5.letterhead or {}
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    pdf = take5_pdf(t5, sigs, by_ctl, area, logo)
    f = save_bytes(db, pdf, kind="pdf", mime="application/pdf", ext=".pdf", user_id=None)
    t5.pdf_file_id = f.id
    return f


def _push_to_sm8(db: DbSession, t5: Take5, f: StoredFile) -> None:
    if t5.job and t5.status in ("submitted", "closed"):
        servicem8.queue_push(db, t5.job, f, f"Take5-T5-{t5.number}.pdf",
                             f"Take 5 completed by {t5.user.name}, residual risk {t5.residual_risk}. "
                             f"T5-{t5.number}, signed {fmt_dt(t5.signed_at)}.")


def _settle_status(t5: Take5, by_ctl: dict) -> None:
    if t5.status == "awaiting_supervisor":
        return
    t5.status = "part_complete" if _missing_photos(t5, by_ctl) else "submitted"


def take5_json(db: DbSession, t5: Take5, full: bool = True) -> dict:
    names = {u.id: u.name for u in db.scalars(select(User))}
    d = {"id": t5.id, "number": t5.number, "user": names.get(t5.user_id), "user_id": t5.user_id,
         "job_id": t5.job_id, "job": t5.job.title if t5.job else None,
         "location": (t5.job.address if t5.job else None) or t5.location_text,
         "task_type": t5.task_type.name if t5.task_type else None,
         "received_at": t5.received_at.isoformat(), "signed_at": t5.signed_at.isoformat() if t5.signed_at else None,
         "decision": t5.decision, "residual_risk": t5.residual_risk, "status": t5.status,
         "needs_cosign": t5.needs_cosign and not t5.cosigned_at, "flagged_copy": t5.flagged_copy}
    if full:
        by_ctl, area = _photos(db, t5)
        d.update({
            "what_is_different": t5.what_is_different, "lat": t5.lat, "lng": t5.lng,
            "supervisor_ack": {"by": names.get(t5.supervisor_ack_by), "at": t5.supervisor_ack_at.isoformat(),
                               "note": t5.supervisor_ack_note} if t5.supervisor_ack_at else None,
            "hazards": [{"name": h.name, "custom": h.custom, "residual_risk": h.residual_risk,
                         "controls": [{"id": c.id, "text": c.text, "level": c.level, "custom": c.custom,
                                       "photo_required": c.photo_required, "photo_later": c.photo_later,
                                       "photos": [sign_file_link(f.id) for f in by_ctl.get(c.id, [])]}
                                      for c in h.controls]} for h in t5.hazards],
            "area_photos": [sign_file_link(f.id) for f in area],
            "signatures": [{"name": s.name, "note": s.note, "signed_at": s.signed_at.isoformat()} for s in db.scalars(
                select(Signature).where(Signature.entity == "take5", Signature.entity_id == t5.id))],
            "missing_photos": [c.id for c in _missing_photos(t5, by_ctl)],
        })
    return d


@router.post("")
def submit(body: Take5In, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    existing = db.get(Take5, body.id)
    if existing:  # a retried upload from the offline queue
        if existing.user_id != user.id:
            raise HTTPException(409, "Duplicate id.")
        return take5_json(db, existing)
    if body.decision not in ("proceed", "stop"):
        raise HTTPException(400, "Answer whether it is safe to proceed.")
    if not body.hazards:
        raise HTTPException(400, "Add at least one hazard.")
    if not body.signatures:
        raise HTTPException(400, "At least one person must sign.")
    if not body.what_is_different or not body.what_is_different.strip():
        raise HTTPException(400, "Say what is different about this job today.")
    job = job_or_404(db, user, body.job_id) if body.job_id else None
    if not job and not (body.location_text or "").strip():
        raise HTTPException(400, "Pick a job or type the location.")
    task = db.get(TaskType, body.task_type_id) if body.task_type_id else None
    for h in body.hazards:
        if h.residual_risk not in LEVELS:
            raise HTTPException(400, "Rate each hazard low, medium or high.")
        if not h.controls:
            raise HTTPException(400, f"Add at least one control for: {h.name}")

    t5 = Take5(id=body.id, user_id=user.id, job_id=job.id if job else None, location_text=body.location_text,
               task_type_id=task.id if task else None, task_text=body.task_text, started_at=body.started_at,
               signed_at=body.signed_at, lat=body.lat, lng=body.lng, gps_accuracy_m=body.gps_accuracy_m,
               what_is_different=body.what_is_different.strip(), swms_or_permit_applies=body.swms_or_permit_applies,
               decision=body.decision, completed_offline=body.completed_offline,
               letterhead=get_setting(db, "letterhead"), needs_cosign=user.is_apprentice,
               residual_risk=worst([h.residual_risk for h in body.hazards]))
    t5.number = next_counter(db, "take5")
    if body.started_at:
        t5.duration_seconds = max(0, int((body.signed_at - body.started_at).total_seconds()))
    db.add(t5)

    custom_items = []
    for i, h in enumerate(body.hazards):
        hazard_id = h.hazard_id
        if h.custom or not hazard_id:
            name = h.name.strip()[:200]
            # the same wording again (by anyone) adds evidence to one queue entry instead of a duplicate
            hz = db.scalar(select(Hazard).where(Hazard.status == "unchecked", func.lower(Hazard.name) == name.lower()).limit(1))
            if not hz:
                hz = Hazard(name=name, category="other", status="unchecked", added_by=user.id,
                            source="ai" if h.source == "ai" else "worker")
                db.add(hz)
                db.flush()
                custom_items.append(f"hazard: {hz.name}" + (" (AI suggestion)" if h.source == "ai" else ""))
            hazard_id = hz.id
        th = Take5Hazard(hazard_id=hazard_id, name=h.name.strip(), custom=h.custom, residual_risk=h.residual_risk, sort=i,
                         source=_src(h.source))
        t5.hazards.append(th)
        for j, c in enumerate(h.controls):
            control_id = c.control_id
            photo_required = c.photo_required
            if c.custom or not control_id:
                text = c.text.strip()[:300]
                ctl = db.scalar(select(Control).where(Control.status == "unchecked", Control.hazard_id == hazard_id,
                                                      func.lower(Control.text) == text.lower()).limit(1))
                if not ctl:
                    ctl = Control(hazard_id=hazard_id, text=text, level=c.level, status="unchecked", added_by=user.id,
                                  source="ai" if c.source == "ai" else "worker")
                    db.add(ctl)
                    db.flush()
                    custom_items.append(f"control: {ctl.text}" + (" (AI suggestion)" if c.source == "ai" else ""))
                control_id = ctl.id
            else:
                lib = db.get(Control, control_id)
                photo_required = bool(lib and lib.photo_required) or photo_required
            th.controls.append(Take5Control(control_id=control_id, text=c.text.strip(), level=c.level, custom=c.custom,
                                            source=_src(c.source), photo_required=photo_required, photo_later=c.photo_later, sort=j))
    db.flush()

    # photos: area photos and control evidence photos (uploaded first, by id)
    def _own_file(fid):
        f = db.get(StoredFile, fid)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "A photo hasn't finished uploading. Try again.")
        return f
    for fid in body.area_photo_ids:
        t5.photos.append(Take5Photo(file_id=_own_file(fid).id, kind="area"))
    for th, h in zip(t5.hazards, body.hazards):
        for tc, c in zip(th.controls, h.controls):
            for fid in c.photo_ids:
                t5.photos.append(Take5Photo(file_id=_own_file(fid).id, take5_control_id=tc.id, kind="control"))

    for s in body.signatures:
        f = save_signature(db, s.png, user.id)
        signer = db.get(User, s.user_id) if s.user_id else None
        note = s.note or ("apprentice" if signer and signer.is_apprentice else None)
        db.add(Signature(entity="take5", entity_id=t5.id, user_id=signer.id if signer else None, name=s.name.strip(),
                         note=note, signed_at=s.signed_at, lat=s.lat, lng=s.lng, file_id=f.id))
        if signer and signer.is_apprentice:
            t5.needs_cosign = True

    for sg in body.suggestions[:200]:
        if sg.outcome not in ("accepted", "rejected", "edited", "added") or sg.item_type not in ("hazard", "control", "task_type", "form"):
            continue
        db.add(SuggestionRecord(user_id=user.id, context="take5", context_id=t5.id, item_type=sg.item_type,
                                item_id=sg.item_id, source=_src(sg.source) or "library", outcome=sg.outcome,
                                task_type_id=t5.task_type_id, text=(sg.text or "")[:300] or None))
    from ..services.learning import learn_phrase
    learn_phrase(db, body.ask_text, t5.task_type_id, user.id)

    threshold = get_setting(db, "risk")["residual_needs_supervisor"]
    if body.decision == "stop" or at_or_above(t5.residual_risk, threshold):
        t5.status = "awaiting_supervisor"
    db.flush()
    db.refresh(t5)
    by_ctl, _ = _photos(db, t5)
    _settle_status(t5, by_ctl)

    # copy-and-paste guard: same hazards as the user's last Take 5 and done very fast
    last = db.scalar(select(Take5).where(Take5.user_id == user.id, Take5.id != t5.id)
                     .order_by(Take5.received_at.desc()).limit(1))
    if last and t5.duration_seconds is not None and t5.duration_seconds < get_setting(db, "quick_take5_seconds"):
        if sorted(h.name for h in last.hazards) == sorted(h.name for h in t5.hazards):
            t5.flagged_copy = True

    f = render_pdf(db, t5)
    _push_to_sm8(db, t5, f)
    audit(db, user.id, "take5.submitted", "take5", t5.id, request, number=t5.number, status=t5.status,
          offline=body.completed_offline, custom=custom_items)

    where = t5.job.title if t5.job else t5.location_text
    if t5.status == "awaiting_supervisor":
        why = "said STOP" if t5.decision == "stop" else f"rated the risk {t5.residual_risk}"
        notify(db, _supervisors(db), f"Take 5 needs you: {user.name} {why}",
               f"{where}. Call {user.name}" + (f" on {user.phone}" if user.phone else "") + " and acknowledge in the app.",
               url=f"/#/take5/{t5.id}", urgent=True)
    if t5.needs_cosign:
        notify(db, _supervisors(db), f"Apprentice Take 5 to co-sign: {user.name}", where or "", url=f"/#/take5/{t5.id}")
    if t5.flagged_copy:
        notify(db, _supervisors(db), f"Take 5 to review: {user.name}",
               "Same as their last Take 5 and finished in a few seconds.", url=f"/#/take5/{t5.id}")
    if custom_items:
        admins = list(db.scalars(select(User).where(User.role == "admin", User.active.is_(True))))
        notify(db, admins, "New controls or hazards to check", "; ".join(custom_items)[:300], url="/#/admin/library")
    db.commit()
    return take5_json(db, t5)


@router.get("")
def list_take5(filter: str = "mine", user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = select(Take5).order_by(Take5.received_at.desc()).limit(100)
    if filter == "attention" and is_super(user):
        q = q.where((Take5.status == "awaiting_supervisor") | ((Take5.needs_cosign.is_(True)) & (Take5.cosigned_at.is_(None)))
                    | (Take5.flagged_copy.is_(True)))
    elif filter == "all" and is_super(user):
        pass
    else:
        q = q.where(Take5.user_id == user.id)
    return [take5_json(db, t, full=False) for t in db.scalars(q)]


def _get_visible(db: DbSession, user: User, take5_id: str) -> Take5:
    t5 = db.get(Take5, take5_id)
    if not t5:
        raise HTTPException(404, "Take 5 not found.")
    if t5.user_id != user.id and not is_super(user) and not (t5.job and can_see_job(db, user, t5.job)):
        raise HTTPException(404, "Take 5 not found.")
    return t5


@router.get("/{take5_id}")
def get_take5(take5_id: str, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return take5_json(db, _get_visible(db, user, take5_id))


@router.get("/{take5_id}/pdf")
def get_pdf(take5_id: str, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """Any logged-in user can download any Take 5 PDF (spec); every download is logged."""
    t5 = db.get(Take5, take5_id)
    if not t5:
        raise HTTPException(404, "Take 5 not found.")
    f = db.get(StoredFile, t5.pdf_file_id) if t5.pdf_file_id else render_pdf(db, t5)
    audit(db, user.id, "take5.pdf_downloaded", "take5", t5.id, request)
    db.commit()
    from ..services.storage import path_for
    return Response(path_for(f).read_bytes(), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="Take5-T5-{t5.number}.pdf"'})


class AckIn(BaseModel):
    note: str


@router.post("/{take5_id}/acknowledge")
def acknowledge(take5_id: str, body: AckIn, request: Request, user: User = Depends(require_role("supervisor")),
                db: DbSession = Depends(get_db)):
    t5 = _get_visible(db, user, take5_id)
    if t5.status != "awaiting_supervisor":
        raise HTTPException(400, "This Take 5 isn't waiting for a supervisor.")
    if not body.note.strip():
        raise HTTPException(400, "Write what you agreed with the worker.")
    t5.supervisor_ack_by, t5.supervisor_ack_at, t5.supervisor_ack_note = user.id, now(), body.note.strip()
    t5.status = "submitted"
    by_ctl, _ = _photos(db, t5)
    _settle_status(t5, by_ctl)
    f = render_pdf(db, t5)
    _push_to_sm8(db, t5, f)
    audit(db, user.id, "take5.acknowledged", "take5", t5.id, request, note=body.note)
    notify(db, [t5.user], f"Supervisor acknowledged your Take 5 T5-{t5.number}", body.note.strip(), url=f"/#/take5/{t5.id}")
    db.commit()
    return take5_json(db, t5)


class CosignIn(BaseModel):
    png: str
    lat: float | None = None
    lng: float | None = None


@router.post("/{take5_id}/cosign")
def cosign(take5_id: str, body: CosignIn, request: Request, user: User = Depends(require_role("supervisor")),
           db: DbSession = Depends(get_db)):
    t5 = _get_visible(db, user, take5_id)
    if not t5.needs_cosign or t5.cosigned_at:
        raise HTTPException(400, "No co-sign needed.")
    f = save_signature(db, body.png, user.id)
    db.add(Signature(entity="take5", entity_id=t5.id, user_id=user.id, name=user.name, note="supervisor co-sign",
                     signed_at=now(), lat=body.lat, lng=body.lng, file_id=f.id))
    t5.cosigned_by, t5.cosigned_at = user.id, now()
    db.flush()
    render_pdf(db, t5)
    audit(db, user.id, "take5.cosigned", "take5", t5.id, request)
    db.commit()
    return take5_json(db, t5)


class LatePhotoIn(BaseModel):
    take5_control_id: int
    photo_id: str


@router.post("/{take5_id}/control-photo")
def add_control_photo(take5_id: str, body: LatePhotoIn, request: Request, user: User = Depends(current_user),
                      db: DbSession = Depends(get_db)):
    """'Add later today': the worker adds the evidence photo when the control is in place."""
    t5 = _get_visible(db, user, take5_id)
    if t5.user_id != user.id and not is_super(user):
        raise HTTPException(403, "Only the person who did the Take 5 can add its photos.")
    if not any(c.id == body.take5_control_id for h in t5.hazards for c in h.controls):
        raise HTTPException(400, "That control isn't on this Take 5.")
    f = db.get(StoredFile, body.photo_id)
    if not f or f.uploaded_by != user.id:
        raise HTTPException(400, "Photo not uploaded yet.")
    if not any(p.file_id == f.id for p in t5.photos):
        t5.photos.append(Take5Photo(file_id=f.id, take5_control_id=body.take5_control_id, kind="control"))
    db.flush()
    db.refresh(t5)
    was = t5.status
    by_ctl, _ = _photos(db, t5)
    _settle_status(t5, by_ctl)
    pdf = render_pdf(db, t5)
    if was == "part_complete" and t5.status == "submitted":
        _push_to_sm8(db, t5, pdf)
    audit(db, user.id, "take5.control_photo", "take5", t5.id, request, control=body.take5_control_id)
    db.commit()
    return take5_json(db, t5)
