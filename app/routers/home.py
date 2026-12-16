"""Home screen, the 'What are you about to do?' box (keyword matching) and notifications."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super
from ..audit import audit
from ..db import get_db
from ..deps import current_user
from ..models import CorrectiveAction, Incident, Job, Notification, Take5, User, now
from ..services.matching import is_emergency, match_jobs, match_task_types, needs
from .jobs import day_bounds, job_json, visible_jobs_query

router = APIRouter(prefix="/api", tags=["home"])


@router.get("/home")
def home(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    d0, d1 = day_bounds()
    jobs = db.scalars(visible_jobs_query(user).where(Job.scheduled_start >= d0, Job.scheduled_start < d1)
                      .order_by(Job.scheduled_start)).unique().all()
    attention = []
    today = date.today()
    mine = db.scalars(select(CorrectiveAction).where(CorrectiveAction.owner_id == user.id,
                                                     CorrectiveAction.status == "open")).all()
    overdue = [a for a in mine if a.due_date and a.due_date < today]
    soon = [a for a in mine if a.due_date and today <= a.due_date <= today + timedelta(days=7)]
    if overdue:
        attention.append({"kind": "red", "text": f"{len(overdue)} of your actions are overdue", "url": "#/actions"})
    if soon:
        attention.append({"kind": "amber", "text": f"{len(soon)} action{'s' if len(soon) > 1 else ''} due this week",
                          "url": "#/actions"})
    part = db.scalars(select(Take5).where(Take5.user_id == user.id, Take5.status == "part_complete")).all()
    for t in part:
        attention.append({"kind": "amber", "text": f"Take 5 T5-{t.number}: a control photo is still needed",
                          "url": f"#/take5/{t.id}"})
    if is_super(user):
        waiting = db.scalar(select(func.count()).select_from(Take5).where(Take5.status == "awaiting_supervisor"))
        if waiting:
            attention.append({"kind": "red", "text": f"{waiting} Take 5 waiting for a supervisor", "url": "#/take5-list/attention"})
        cos = db.scalar(select(func.count()).select_from(Take5).where(Take5.needs_cosign.is_(True), Take5.cosigned_at.is_(None)))
        if cos:
            attention.append({"kind": "amber", "text": f"{cos} apprentice Take 5 to co-sign", "url": "#/take5-list/attention"})
        open_inc = db.scalar(select(func.count()).select_from(Incident).where(Incident.status == "open"))
        if open_inc:
            attention.append({"kind": "amber", "text": f"{open_inc} incident report{'s' if open_inc > 1 else ''} to investigate",
                              "url": "#/incidents"})
        due = db.scalars(select(Incident).where(Incident.insurer_due_at.is_not(None),
                                                Incident.insurer_notified_at.is_(None))).all()
        for i in due:
            attention.append({"kind": "red", "text": f"Notify the insurer about INC-{i.id} within 48 hours",
                              "url": f"#/incident/{i.id}"})
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id,
                                                                            Notification.read_at.is_(None)))
    return {"user": {"name": user.name, "role": user.role}, "jobs": [job_json(db, j, user) for j in jobs],
            "attention": attention, "unread": unread}


class AskIn(BaseModel):
    text: str


@router.post("/assistant")
def assistant(body: AskIn, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """Phase 1: keyword matching only. Coded rules decide what is mandatory."""
    text = body.text.strip()[:500]
    if is_emergency(text):
        audit(db, user.id, "assistant.emergency", None, None, None, text=text)
        db.commit()
        return {"emergency": True}
    d0, d1 = day_bounds(-1, 8)
    jobs = db.scalars(visible_jobs_query(user).where(Job.scheduled_start >= d0, Job.scheduled_start < d1)).unique().all()
    job_hits = match_jobs(text, jobs)
    tasks = match_task_types(db, text)
    cards = []
    task = tasks[0][0] if tasks else None
    job = job_hits[0] if job_hits else None
    if task:
        rule = needs(task)
        if rule["swms_required"]:
            cards.append({"type": "required", "title": "SWMS required",
                          "text": rule["reasons"][0] + " SWMS comes in phase 2; talk to your supervisor before starting.",
                          "rule": "High-risk task type"})
        cards.append({"type": "form", "title": "Start Take 5, hazards prefilled",
                      "text": f"{task.name}" + (f", {job.title}" if job else ""),
                      "action": {"take5": {"task_type_id": task.id, "job_id": job.id if job else None, "task_text": text}}})
    else:
        cards.append({"type": "pick", "title": "Pick the task type",
                      "text": "I couldn't match that to a task. Pick one to start a Take 5.",
                      "action": {"take5": {"task_text": text, "job_id": job.id if job else None}}})
    low = text.lower()
    if "alone" in low or "by myself" in low or "on my own" in low:
        cards.append({"type": "point", "title": "Working alone",
                      "text": "Start the lone-worker check-in timer on the job screen.", "rule": "You said you're alone"})
    if "live" in low or "energised" in low or "energized" in low:
        cards.append({"type": "warning", "title": "Live work",
                      "text": "Energised electrical work needs a permit and a safety observer. Isolate if at all possible.",
                      "rule": "You mentioned live work"})
    audit(db, user.id, "assistant.asked", None, None, None, text=text,
          matched=task.name if task else None, job=job.id if job else None)
    db.commit()
    return {"emergency": False, "task_type": {"id": task.id, "name": task.name} if task else None,
            "job": job_json(db, job, user) if job else None,
            "other_tasks": [{"id": t.id, "name": t.name} for t, _ in tasks[1:]], "cards": cards}


@router.get("/notifications")
def notifications(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    rows = db.scalars(select(Notification).where(Notification.user_id == user.id)
                      .order_by(Notification.created_at.desc()).limit(50)).all()
    return [{"id": n.id, "title": n.title, "body": n.body, "url": n.url, "urgent": n.urgent,
             "at": n.created_at.isoformat(), "read": n.read_at is not None} for n in rows]


@router.post("/notifications/read-all")
def read_all(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))):
        n.read_at = now()
    db.commit()
    return {"ok": True}
