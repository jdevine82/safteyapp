"""Jobs (cached from ServiceM8), the job screen, emergency card and stop work."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DbSession

from ..access import can_see_job, is_super, job_or_404
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (CheckIn, Client, CorrectiveAction, Incident, Job, JobAllocation, Signature, Take5,
                      TaskType, User)
from ..services.matching import match_task_types, needs
from ..services.swms import job_swms_status

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
SYD = ZoneInfo("Australia/Sydney")


def day_bounds(days_from_today: int = 0, span_days: int = 1):
    start = datetime.now(SYD).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days_from_today)
    return start.astimezone(timezone.utc), (start + timedelta(days=span_days)).astimezone(timezone.utc)


def take5_status(db: DbSession, job: Job, user: User) -> dict:
    d0, d1 = day_bounds()
    t5s = db.scalars(select(Take5).where(Take5.job_id == job.id, Take5.received_at >= d0)).all()
    mine = [t for t in t5s if t.user_id == user.id or db.scalar(
        select(Signature.id).where(Signature.entity == "take5", Signature.entity_id == t.id,
                                   Signature.user_id == user.id))]
    if any(t.status == "awaiting_supervisor" for t in mine):
        return {"code": "awaiting", "label": "Waiting for supervisor"}
    if any(t.status == "part_complete" for t in mine):
        return {"code": "part", "label": "Photo still needed"}
    if mine:
        return {"code": "done", "label": "Take 5 done"}
    return {"code": "needed", "label": "Take 5 needed"}


def job_json(db: DbSession, job: Job, user: User, brief: bool = True) -> dict:
    task = job.task_type
    if not task:
        m = match_task_types(db, f"{job.title} {job.description}", limit=1)
        task = m[0][0] if m else None
    d = {"id": job.id, "title": job.title or "Job", "address": job.address, "job_number": job.job_number,
         "client": job.client.name if job.client else None,
         "scheduled_start": job.scheduled_start.isoformat() if job.scheduled_start else None,
         "status": job.status, "stop_work": job.stop_work, "from_servicem8": bool(job.sm8_uuid),
         "task_type": {"id": task.id, "name": task.name, "high_risk": task.high_risk,
                       "needs_roof_screens": task.needs_roof_screens, "guessed": job.task_type_id is None} if task else None,
         "take5": take5_status(db, job, user)}
    sw = job_swms_status(db, job, user)
    d["swms"] = sw
    d["needs"] = needs(task, has_swms=sw["has_swms"])
    from .forms import job_forms
    d["forms_needed"] = job_forms(db, job)
    if not brief:
        names = {u.id: u.name for u in db.scalars(select(User))}
        d.update({
            "description": job.description,
            "crew": [names.get(a.user_id) for a in job.allocations],
            "stop_work_reason": job.stop_work_reason,
            "emergency": {"address": job.address, "nearest_hospital": job.nearest_hospital,
                          "contact": job.emergency_contact},
        })
        forms = []
        for t in db.scalars(select(Take5).where(Take5.job_id == job.id).order_by(Take5.received_at.desc())):
            forms.append({"type": "take5", "id": t.id, "title": f"Take 5 T5-{t.number}", "who": names.get(t.user_id),
                          "at": t.received_at.isoformat(), "status": t.status})
        for i in db.scalars(select(Incident).where(Incident.job_id == job.id).order_by(Incident.created_at.desc())):
            forms.append({"type": "incident", "id": i.id, "title": i.kind.replace("_", " ").capitalize(),
                          "who": names.get(i.reporter_id), "at": i.created_at.isoformat(), "status": i.status})
        for it in sw["items"]:
            forms.append({"type": "swms", "id": f"{it['swms_id']}", "title": f"SWMS {it['number']} {it['title']}",
                          "who": f"{it.get('signed_count', 0)} of {len(it.get('crew', []))} signed" if it["approved"] else "Not approved yet",
                          "at": None, "status": ("done" if it.get("all_signed") else "needs_signature") if it["approved"] else "draft",
                          "url": f"#/job/{job.id}/swms/{it['swms_id']}"})
        from ..models import FormSubmission
        from ..services.forms import permit_state
        for fs in db.scalars(select(FormSubmission).where(FormSubmission.job_id == job.id).order_by(FormSubmission.id.desc())):
            st = permit_state(fs) if fs.template.kind == "permit" else ("flagged" if fs.flagged else "done")
            forms.append({"type": fs.template.kind, "id": fs.id, "title": f"{fs.template.name} F-{fs.number}", "who": names.get(fs.user_id),
                          "at": fs.created_at.isoformat(), "status": st, "url": f"#/form/{fs.id}"})
        d["forms"] = forms
        d["open_actions"] = [{"id": a.id, "title": a.title} for a in db.scalars(
            select(CorrectiveAction).where(CorrectiveAction.job_id == job.id, CorrectiveAction.status == "open"))]
        ci = db.scalar(select(CheckIn).where(CheckIn.user_id == user.id, CheckIn.ended_at.is_(None)))
        d["my_checkin"] = checkin_json(ci) if ci else None
    return d


def checkin_json(ci: CheckIn) -> dict:
    return {"id": ci.id, "job_id": ci.job_id, "interval_minutes": ci.interval_minutes,
            "next_due_at": ci.next_due_at.isoformat(), "alert_state": ci.alert_state,
            "last_checkin_at": ci.last_checkin_at.isoformat() if ci.last_checkin_at else None}


def visible_jobs_query(user: User):
    q = select(Job)
    if not is_super(user):
        q = q.join(JobAllocation, JobAllocation.job_id == Job.id).where(JobAllocation.user_id == user.id)
    return q


@router.get("")
def list_jobs(scope: str = "today", q: str | None = None, user: User = Depends(current_user),
              db: DbSession = Depends(get_db)):
    query = visible_jobs_query(user)
    if scope == "today":
        d0, d1 = day_bounds()
        query = query.where(Job.scheduled_start >= d0, Job.scheduled_start < d1)
    elif scope == "week":
        d0, d1 = day_bounds(0, 7)
        query = query.where(Job.scheduled_start >= d0, Job.scheduled_start < d1)
    if q:
        like = f"%{q}%"
        query = query.where(or_(Job.title.ilike(like), Job.address.ilike(like), Job.job_number.ilike(like)))
    jobs = db.scalars(query.order_by(Job.scheduled_start.desc().nulls_last()).limit(200)).unique().all()
    return [job_json(db, j, user) for j in jobs]


@router.get("/snapshot")
def snapshot(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """The next 7 days of jobs (plus yesterday) for offline use on the phone."""
    d0, d1 = day_bounds(-1, 8)
    jobs = db.scalars(visible_jobs_query(user).where(Job.scheduled_start >= d0, Job.scheduled_start < d1)
                      .order_by(Job.scheduled_start)).unique().all()
    return [job_json(db, j, user, brief=False) for j in jobs]


@router.get("/{job_id}")
def get_job(job_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    return job_json(db, job, user, brief=False)


class JobIn(BaseModel):
    title: str
    address: str
    description: str = ""
    scheduled_start: datetime | None = None
    task_type_id: int | None = None
    crew_user_ids: list[int] = []


@router.post("")
def create_job(body: JobIn, request: Request, user: User = Depends(require_role("supervisor")),
               db: DbSession = Depends(get_db)):
    """A job made in the app, for work that isn't in ServiceM8."""
    job = Job(title=body.title.strip(), address=body.address.strip(), description=body.description,
              scheduled_start=body.scheduled_start or datetime.now(timezone.utc), task_type_id=body.task_type_id)
    db.add(job)
    db.flush()
    for uid in set(body.crew_user_ids):
        db.add(JobAllocation(job_id=job.id, user_id=uid))
    audit(db, user.id, "job.created", "job", job.id, request, title=job.title)
    db.commit()
    return job_json(db, job, user, brief=False)


class JobPatch(BaseModel):
    task_type_id: int | None = None
    nearest_hospital: str | None = None
    emergency_contact: str | None = None
    crew_user_ids: list[int] | None = None


@router.patch("/{job_id}")
def patch_job(job_id: int, body: JobPatch, request: Request, user: User = Depends(require_role("supervisor")),
              db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    ch = body.model_dump(exclude_none=True)
    if "task_type_id" in ch and not db.get(TaskType, ch["task_type_id"]):
        raise HTTPException(400, "Unknown task type.")
    crew = ch.pop("crew_user_ids", None)
    for k, v in ch.items():
        setattr(job, k, v)
    if crew is not None:
        job.allocations.clear()
        db.flush()
        for uid in set(crew):
            job.allocations.append(JobAllocation(user_id=uid))
    audit(db, user.id, "job.updated", "job", job.id, request, changes=body.model_dump(exclude_none=True))
    db.commit()
    return job_json(db, job, user, brief=False)


class ClearIn(BaseModel):
    note: str


@router.post("/{job_id}/clear-stop")
def clear_stop(job_id: int, body: ClearIn, request: Request, user: User = Depends(require_role("supervisor")),
               db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    if not body.note.strip():
        raise HTTPException(400, "Say what was checked before work restarts.")
    job.stop_work = False
    audit(db, user.id, "job.stop_cleared", "job", job.id, request, note=body.note, reason=job.stop_work_reason)
    job.stop_work_reason = None
    db.commit()
    return job_json(db, job, user, brief=False)
