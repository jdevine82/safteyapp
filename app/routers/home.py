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
from ..models import CorrectiveAction, Incident, Job, Licence, Notification, Swms, SwmsVersion, Take5, User, now
from ..services.licences import label
from ..services.settings_store import get_setting
from ..services.matching import is_emergency, match_jobs, match_task_types, needs
from .jobs import day_bounds, job_json, visible_jobs_query
from ..services.swms import job_swms_status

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
    # SWMS awaiting your signature (this week's jobs)
    w0, w1 = day_bounds(-1, 8)
    week = db.scalars(visible_jobs_query(user).where(Job.scheduled_start >= w0, Job.scheduled_start < w1)).unique().all()
    for j in week:
        if not any(a.user_id == user.id for a in j.allocations):
            continue
        for it in job_swms_status(db, j, user)["items"]:
            if it["approved"] and not it.get("i_signed"):
                attention.append({"kind": "red" if it.get("resign") else "amber",
                                  "text": ("SWMS changed, sign again: " if it.get("resign") else "SWMS to sign: ")
                                  + f"{it['title']} ({j.title})", "url": f"#/job/{j.id}/swms/{it['swms_id']}"})
    # licences nearing expiry
    lic_days = max(get_setting(db, "licence_reminder_days") or [60])
    for l in db.scalars(select(Licence).where(Licence.user_id == user.id, Licence.expires_on.is_not(None),
                                              Licence.expires_on <= today + timedelta(days=lic_days))):
        left = (l.expires_on - today).days
        attention.append({"kind": "red" if left <= 30 else "amber",
                          "text": f"Your {label(db, l.kind)} " + (f"expired {-left} days ago" if left < 0 else f"expires in {left} days"),
                          "url": "#/me/licences"})
    # SOGs to read, competency
    from .sogs import sogs_to_ack
    from ..models import CompetencySignoff, SogVersion
    from .competency import state_of
    unread_sogs = sogs_to_ack(db, user)
    if len(unread_sogs) == 1:
        attention.append({"kind": "amber", "text": f"SOG to read: {unread_sogs[0]['title']}", "url": f"#/sog/{unread_sogs[0]['sog_id']}"})
    elif unread_sogs:
        attention.append({"kind": "amber", "text": f"{len(unread_sogs)} SOGs to read", "url": "#/sogs?unread=1"})
    for so in db.scalars(select(CompetencySignoff).where(CompetencySignoff.user_id == user.id, CompetencySignoff.status == "competent")):
        if state_of(so) == "refresher_due":
            attention.append({"kind": "amber", "text": "Competency refresher due", "url": f"#/competency/{so.item_id}"})
    if user.can_approve_sogs:
        n = len([v for v in db.scalars(select(SogVersion).where(SogVersion.status == "submitted"))
                 if not (get_setting(db, "author_cannot_approve_sogs") and v.author_id == user.id)])
        if n:
            attention.append({"kind": "amber", "text": f"{n} SOG{'s' if n > 1 else ''} waiting for your approval", "url": "#/sogs?status=draft"})
    if is_super(user):
        n = db.scalar(select(func.count()).select_from(CompetencySignoff).where(CompetencySignoff.status == "practical_due",
                                                                                CompetencySignoff.user_id != user.id))
        if n:
            attention.append({"kind": "amber", "text": f"{n} competency practical check{'s' if n > 1 else ''} to do", "url": "#/competency/to-do"})
    # forms, pre-starts and permits
    from .forms import scheduled_due
    from ..models import FormSubmission, FormTemplate, FormVersion
    from ..services.forms import permit_state
    for f in scheduled_due(db, user):
        attention.append({"kind": "amber", "text": f"{'Daily' if f['schedule'] == 'daily' else 'Weekly'} check due: {f['name']}",
                          "url": f"#/fill/{f['template_id']}"})
    permit_q = (select(FormSubmission).join(FormTemplate, FormTemplate.id == FormSubmission.template_id)
                .where(FormTemplate.kind == "permit", FormSubmission.status.in_(["requested", "issued"])))
    for p in db.scalars(permit_q.where(FormSubmission.user_id == user.id)):
        st = permit_state(p)
        if st == "active":
            attention.append({"kind": "blue", "text": f"Permit active: {p.template.name}. Close it when done.", "url": f"#/form/{p.id}"})
        elif st == "expired":
            attention.append({"kind": "red", "text": f"Permit expired: {p.template.name}. Stop and close it or get a new one.", "url": f"#/form/{p.id}"})
    if is_super(user):
        req = [p for p in db.scalars(permit_q) if p.status == "requested" and p.user_id != user.id]
        if req:
            attention.append({"kind": "red", "text": f"{len(req)} permit{'s' if len(req) > 1 else ''} waiting to be issued", "url": "#/permits"})
    if user.can_approve_forms:
        n = db.scalar(select(func.count()).select_from(FormVersion).where(FormVersion.status == "submitted"))
        if n:
            attention.append({"kind": "amber", "text": f"{n} form{'s' if n > 1 else ''} waiting for your approval", "url": "#/form-builder?status=draft"})
    if user.can_approve_swms:
        to_approve = db.scalars(select(SwmsVersion).where(SwmsVersion.status == "submitted")).all()
        mine_ok = [v for v in to_approve if not (get_setting(db, "author_cannot_approve_swms") and v.author_id == user.id)]
        if mine_ok:
            attention.append({"kind": "amber", "text": f"{len(mine_ok)} SWMS waiting for your approval", "url": "#/swms?status=submitted"})
    if is_super(user):
        due = db.scalar(select(func.count()).select_from(Swms).where(Swms.archived.is_(False), Swms.current_version_id.is_not(None),
                                                                      (Swms.review_due <= today) | Swms.review_flag.is_not(None)))
        if due:
            attention.append({"kind": "amber", "text": f"{due} SWMS due for review", "url": "#/swms?status=review"})
        from ..models import SwmsSignOn
        certs = db.execute(select(SwmsSignOn.job_id, SwmsSignOn.version_id).where(
            SwmsSignOn.cert_file_id.is_not(None), SwmsSignOn.cert_checked_at.is_(None),
            SwmsSignOn.signed_at >= now() - timedelta(days=30))).all()
        if certs:
            jid, vid = certs[0]
            sv = db.get(SwmsVersion, vid)
            attention.append({"kind": "red", "text": f"{len(certs)} guest working at heights certificate{'s' if len(certs) > 1 else ''} to check",
                              "url": f"#/job/{jid}/swms/{sv.swms_id}"})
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
    """Keyword and learned-phrase matching, then coded rules decide what is mandatory. The phone then
    asks /api/ai/assistant for AI considerations, shown separately and labelled as AI."""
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
        sw = job_swms_status(db, job, user) if job else {"has_swms": False, "items": []}
        rule = needs(task, has_swms=sw["has_swms"])
        if sw["has_swms"]:
            for it in sw["items"]:
                if it["approved"]:
                    signed = it.get("i_signed")
                    cards.append({"type": "form", "title": f"SWMS {it['number']}: " + ("signed" if signed else "read and sign"),
                                  "text": it["title"] + ("" if signed else ". You haven't signed it for this job yet."),
                                  "url": f"#/job/{job.id}/swms/{it['swms_id']}",
                                  "rule": "A SWMS is in place, so no Take 5 is needed"})
        elif rule["swms_required"]:
            cards.append({"type": "required", "title": "SWMS required",
                          "text": rule["reasons"][0] + " Your supervisor writes it in the app and you sign it before starting.",
                          "rule": "High-risk task type"})
        if rule["take5"]:
            cards.append({"type": "form", "title": "Start Take 5, hazards prefilled",
                          "text": f"{task.name}" + (f", {job.title}" if job else ""),
                          "action": {"take5": {"task_type_id": task.id, "job_id": job.id if job else None, "task_text": text,
                                               "ask_text": text}}})
    else:
        cards.append({"type": "pick", "title": "Pick the task type",
                      "text": "I couldn't match that to a task. Pick one to start a Take 5.",
                      "action": {"take5": {"task_text": text, "ask_text": text, "job_id": job.id if job else None}}})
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
    from ..services import ai as ai_service
    return {"emergency": False, "ai": ai_service.status(db, user),
            "task_type": {"id": task.id, "name": task.name} if task else None,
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
