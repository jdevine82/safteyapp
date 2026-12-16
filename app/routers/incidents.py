"""Incident, near miss and hazard reports; corrective actions register."""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super, job_or_404
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import CorrectiveAction, Incident, IncidentPhoto, JobAllocation, StoredFile, User, now
from ..security import sign_file_link
from ..services import servicem8
from ..services.notify import notify
from ..services.pdf import incident_pdf
from ..services.settings_store import get_setting
from ..services.sms import send_sms
from ..services.storage import save_bytes

router = APIRouter(tags=["incidents"])
KINDS = {"near_miss": "Near miss", "injury": "Injury", "damage": "Property damage", "hazard": "Hazard"}


class IncidentIn(BaseModel):
    kind: str
    quick_form: bool = False
    job_id: int | None = None
    occurred_at: datetime | None = None
    description: str = Field(min_length=3, max_length=5000)
    people_involved: str | None = None
    notifiable: str = "no"
    stop_work: bool = False
    photo_ids: list[str] = []
    lat: float | None = None
    lng: float | None = None


def _supers(db: DbSession) -> list[User]:
    return list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))


def incident_json(db: DbSession, i: Incident, full: bool = True) -> dict:
    d = {"id": i.id, "kind": i.kind, "kind_label": KINDS.get(i.kind, i.kind), "quick_form": i.quick_form,
         "job_id": i.job_id, "job": i.job.title if i.job else None, "address": i.job.address if i.job else None,
         "reporter": i.reporter.name, "occurred_at": i.occurred_at.isoformat(), "description": i.description,
         "notifiable": i.notifiable, "stop_work": i.stop_work, "status": i.status,
         "created_at": i.created_at.isoformat()}
    if full:
        d.update({"people_involved": i.people_involved, "cause": i.cause, "witnesses": i.witnesses,
                  "what_changed": i.what_changed,
                  "safework": {"called_by": i.safework_called_by, "called_at": i.safework_called_at.isoformat(),
                               "reference": i.safework_reference} if i.safework_called_at else None,
                  "insurer_due_at": i.insurer_due_at.isoformat() if i.insurer_due_at else None,
                  "insurer_notified_at": i.insurer_notified_at.isoformat() if i.insurer_notified_at else None,
                  "in_injury_register": i.in_injury_register,
                  "photos": [sign_file_link(p.file_id) for p in i.photos],
                  "actions": [action_json(a) for a in db.scalars(select(CorrectiveAction).where(
                      CorrectiveAction.source_type == "incident", CorrectiveAction.source_id == str(i.id)))]})
    return d


def _visible(db: DbSession, user: User, incident_id: int) -> Incident:
    i = db.get(Incident, incident_id)
    if not i or (not is_super(user) and i.reporter_id != user.id):
        raise HTTPException(404, "Report not found.")
    return i


@router.post("/api/incidents")
def report(body: IncidentIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    if body.kind not in KINDS:
        raise HTTPException(400, "Choose what kind of report this is.")
    if body.notifiable not in ("yes", "unsure", "no"):
        raise HTTPException(400, "Answer the SafeWork question.")
    job = job_or_404(db, user, body.job_id) if body.job_id else None
    i = Incident(kind=body.kind, quick_form=body.quick_form, job_id=job.id if job else None, reporter_id=user.id,
                 occurred_at=body.occurred_at or now(), description=body.description.strip(),
                 people_involved=body.people_involved, notifiable=body.notifiable,
                 stop_work=body.stop_work and not body.quick_form, lat=body.lat, lng=body.lng)
    years = get_setting(db, "incident_retention_years")
    i.retain_until = date.today() + timedelta(days=365 * years)
    db.add(i)
    db.flush()
    for fid in body.photo_ids:
        f = db.get(StoredFile, fid)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "A photo hasn't finished uploading. Try again.")
        db.add(IncidentPhoto(incident_id=i.id, file_id=f.id))
    if i.stop_work and job:
        job.stop_work = True
        job.stop_work_reason = f"{KINDS[i.kind]} reported by {user.name}: {i.description[:200]}"
    audit(db, user.id, "incident.reported", "incident", i.id, request, kind=i.kind, notifiable=i.notifiable,
          stop_work=i.stop_work)
    if job:  # review trigger: an incident or near miss on a job flags its SWMS for review
        from ..services.swms import linked_swms
        for sw in linked_swms(db, job):
            sw.review_flag = f"{KINDS[i.kind]} INC-{i.id} on {job.title}: {i.description[:150]}"
            notify(db, _supers(db), f"Review SWMS {sw.number} after a {KINDS[i.kind].lower()}",
                   f"{sw.title}. Use Job has changed if the controls need to change.", url=f"/#/swms/{sw.id}")

    where = f"{job.title}, {job.address}" if job else "No job"
    title = f"{KINDS[i.kind]} reported by {user.name}"
    serious = i.kind == "injury" or i.notifiable in ("yes", "unsure")
    recipients = _supers(db)
    if i.kind in ("near_miss", "hazard") and job:
        crew = db.scalars(select(User).join(JobAllocation, JobAllocation.user_id == User.id)
                          .where(JobAllocation.job_id == job.id)).all()
        recipients += list(crew)
    if serious:
        title = ("URGENT: possible notifiable incident. " if i.notifiable != "no" else "URGENT: ") + title
    notify(db, recipients, title, f"{where}. {i.description[:200]}", url=f"/#/incident/{i.id}", urgent=serious,
           email=serious)
    if serious:
        r = send_sms(db, [u.phone for u in _supers(db) if u.phone],
                     f"B2B Safety URGENT: {KINDS[i.kind]} reported by {user.name} at {where}. "
                     + ("May be notifiable: call SafeWork NSW 13 10 50. " if i.notifiable != "no" else "")
                     + "Open the app.", ref=f"incident-{i.id}")
        audit(db, None, "incident.sms_alert", "incident", i.id, None, result=r)
    db.commit()
    return incident_json(db, i)


@router.get("/api/incidents")
def list_incidents(status: str | None = None, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = select(Incident).order_by(Incident.created_at.desc()).limit(200)
    if not is_super(user):
        q = q.where(Incident.reporter_id == user.id)
    if status:
        q = q.where(Incident.status == status)
    return [incident_json(db, i, full=False) for i in db.scalars(q)]


@router.get("/api/incidents/{incident_id}")
def get_incident(incident_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return incident_json(db, _visible(db, user, incident_id))


class SafeworkIn(BaseModel):
    called_by: str
    called_at: datetime
    reference: str | None = None


@router.post("/api/incidents/{incident_id}/safework-call")
def record_safework(incident_id: int, body: SafeworkIn, request: Request,
                    user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    i = _visible(db, user, incident_id)
    i.safework_called_by, i.safework_called_at, i.safework_reference = body.called_by.strip(), body.called_at, body.reference
    i.insurer_due_at = body.called_at + timedelta(hours=48)
    i.in_injury_register = True
    years = get_setting(db, "incident_retention_years")
    i.retain_until = body.called_at.date() + timedelta(days=365 * years)
    audit(db, user.id, "incident.safework_recorded", "incident", i.id, request, **body.model_dump(mode="json"))
    db.commit()
    return incident_json(db, i)


@router.post("/api/incidents/{incident_id}/insurer-notified")
def insurer_notified(incident_id: int, request: Request, user: User = Depends(require_role("supervisor")),
                     db: DbSession = Depends(get_db)):
    i = _visible(db, user, incident_id)
    i.insurer_notified_at = now()
    audit(db, user.id, "incident.insurer_notified", "incident", i.id, request)
    db.commit()
    return incident_json(db, i)


class InvestigationIn(BaseModel):
    cause: str | None = None
    witnesses: str | None = None
    what_changed: str | None = None
    status: str | None = None
    in_injury_register: bool | None = None


@router.patch("/api/incidents/{incident_id}")
def investigate(incident_id: int, body: InvestigationIn, request: Request,
                user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    """Edits are kept in the audit log. Reports can't be deleted."""
    i = _visible(db, user, incident_id)
    ch = body.model_dump(exclude_none=True)
    if "status" in ch and ch["status"] not in ("open", "investigating", "closed"):
        raise HTTPException(400, "Unknown status.")
    before = {k: getattr(i, k) for k in ch}
    for k, v in ch.items():
        setattr(i, k, v)
    audit(db, user.id, "incident.updated", "incident", i.id, request, before=before, after=ch)
    db.commit()
    if i.status == "closed" and i.job:
        lh = get_setting(db, "letterhead")
        logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
        actions = db.scalars(select(CorrectiveAction).where(CorrectiveAction.source_type == "incident",
                                                            CorrectiveAction.source_id == str(i.id))).all()
        pdf = incident_pdf(i, lh, logo, [db.get(StoredFile, p.file_id) for p in i.photos], actions)
        f = save_bytes(db, pdf, kind="pdf", mime="application/pdf", ext=".pdf", user_id=None)
        servicem8.queue_push(db, i.job, f, f"Incident-INC-{i.id}.pdf", f"{KINDS[i.kind]} INC-{i.id} closed by {user.name}.")
        db.commit()
    return incident_json(db, i)


@router.get("/api/incidents/{incident_id}/pdf")
def incident_pdf_download(incident_id: int, request: Request, user: User = Depends(current_user),
                          db: DbSession = Depends(get_db)):
    i = _visible(db, user, incident_id)
    lh = get_setting(db, "letterhead")
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    actions = db.scalars(select(CorrectiveAction).where(CorrectiveAction.source_type == "incident",
                                                        CorrectiveAction.source_id == str(i.id))).all()
    pdf = incident_pdf(i, lh, logo, [db.get(StoredFile, p.file_id) for p in i.photos], actions)
    audit(db, user.id, "incident.pdf_downloaded", "incident", i.id, request)
    db.commit()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="INC-{i.id}.pdf"'})


# ---------------------------------------------------------------- corrective actions
def action_json(a: CorrectiveAction) -> dict:
    today = date.today()
    overdue = a.status == "open" and a.due_date is not None and a.due_date < today
    return {"id": a.id, "title": a.title, "detail": a.detail, "owner_id": a.owner_id,
            "owner": a.owner.name if a.owner else None, "due_date": a.due_date.isoformat() if a.due_date else None,
            "status": a.status, "overdue": overdue, "source_type": a.source_type, "source_id": a.source_id,
            "job_id": a.job_id, "done_note": a.done_note,
            "days_left": (a.due_date - today).days if a.due_date and a.status == "open" else None}


class ActionIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    detail: str | None = None
    owner_id: int
    due_date: date
    source_type: str | None = "manual"
    source_id: str | None = None
    job_id: int | None = None


@router.get("/api/actions")
def list_actions(filter: str = "open", user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = select(CorrectiveAction).order_by(CorrectiveAction.due_date.asc().nulls_last())
    if not is_super(user):
        q = q.where(or_(CorrectiveAction.owner_id == user.id, CorrectiveAction.created_by == user.id))
    if filter == "done":
        q = q.where(CorrectiveAction.status == "done")
    elif filter == "mine":
        q = q.where(CorrectiveAction.owner_id == user.id, CorrectiveAction.status == "open")
    elif filter != "all":
        q = q.where(CorrectiveAction.status == "open")
    items = [action_json(a) for a in db.scalars(q.limit(300))]
    all_q = select(CorrectiveAction)
    if not is_super(user):
        all_q = all_q.where(or_(CorrectiveAction.owner_id == user.id, CorrectiveAction.created_by == user.id))
    every = [action_json(a) for a in db.scalars(all_q)]
    return {"items": items, "counts": {"open": sum(a["status"] == "open" for a in every),
                                       "overdue": sum(a["overdue"] for a in every),
                                       "done": sum(a["status"] == "done" for a in every)}}


@router.post("/api/actions")
def create_action(body: ActionIn, request: Request, user: User = Depends(require_role("supervisor")),
                  db: DbSession = Depends(get_db)):
    owner = db.get(User, body.owner_id)
    if not owner or not owner.active:
        raise HTTPException(400, "Pick an owner.")
    a = CorrectiveAction(title=body.title.strip(), detail=body.detail, owner_id=owner.id, due_date=body.due_date,
                         source_type=body.source_type, source_id=body.source_id, job_id=body.job_id, created_by=user.id)
    db.add(a)
    db.flush()
    audit(db, user.id, "action.created", "action", a.id, request, owner=owner.id, due=str(body.due_date))
    notify(db, [owner], f"New action for you: {a.title}", f"Due {body.due_date.strftime('%-d %b %Y')}", url="/#/actions")
    db.commit()
    return action_json(a)


class ActionPatch(BaseModel):
    status: str | None = None
    done_note: str | None = None
    owner_id: int | None = None
    due_date: date | None = None


@router.patch("/api/actions/{action_id}")
def update_action(action_id: int, body: ActionPatch, request: Request, user: User = Depends(current_user),
                  db: DbSession = Depends(get_db)):
    a = db.get(CorrectiveAction, action_id)
    if not a or (not is_super(user) and a.owner_id != user.id):
        raise HTTPException(404, "Action not found.")
    ch = body.model_dump(exclude_none=True)
    if ("owner_id" in ch or "due_date" in ch) and not is_super(user):
        raise HTTPException(403, "Only a supervisor can change the owner or due date.")
    if ch.get("status") == "done":
        if not (body.done_note or "").strip():
            raise HTTPException(400, "Say what was done.")
        a.done_at = now()
    elif "status" in ch and ch["status"] != "open":
        raise HTTPException(400, "Unknown status.")
    before = {k: str(getattr(a, k)) for k in ch}
    for k, v in ch.items():
        setattr(a, k, v)
    audit(db, user.id, "action.updated", "action", a.id, request, before=before, after={k: str(v) for k, v in ch.items()})
    db.commit()
    return action_json(a)


def render_incident_pdf(db: DbSession, i) -> bytes:
    """Used by the job pack."""
    lh = get_setting(db, "letterhead")
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    actions = db.scalars(select(CorrectiveAction).where(CorrectiveAction.source_type == "incident",
                                                        CorrectiveAction.source_id == str(i.id))).all()
    return incident_pdf(i, lh, logo, [db.get(StoredFile, p.file_id) for p in i.photos], actions)
