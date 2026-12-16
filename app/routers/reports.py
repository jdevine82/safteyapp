"""Supervisor dashboard (read-only, from records already in the app), the job file and the job pack PDF."""
import io
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..access import job_or_404
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (CompetencyItem, CompetencySignoff, CorrectiveAction, Equipment, FormSubmission, FormTemplate,
                      Incident, Job, Licence, Signature, StoredFile, SuggestionRecord, Swms, SwmsEvidence, SwmsSignOn,
                      SwmsVersion, Take5, User, now)
from ..services import servicem8
from ..services.forms import permit_state
from ..services.licences import label as licence_label
from ..services.matching import needs
from ..services.pdf import cover_pdf, table_pdf
from ..services.settings_store import get_setting
from ..services.storage import path_for, save_bytes
from ..services.swms import job_swms_status
from .jobs import SYD, day_bounds

router = APIRouter(tags=["reports"])


def _range(r: str):
    if r == "month":
        return day_bounds(-30, 31)
    if r == "all":
        return datetime(2000, 1, 1, tzinfo=timezone.utc), datetime(2100, 1, 1, tzinfo=timezone.utc)
    return day_bounds(-1, 8)  # this week: yesterday plus the next 7 days


def job_readiness(db: DbSession, job: Job) -> dict:
    sw = job_swms_status(db, job)
    task = job.task_type
    n = needs(task, has_swms=sw["has_swms"])
    if n["swms_required"]:
        return {"code": "no_swms", "label": "No SWMS"}
    if sw["has_swms"]:
        if sw["ready"]:
            return {"code": "ready", "label": "Ready"}
        return {"code": "signon", "label": "Sign-on or photos missing"}
    d0, _ = day_bounds()
    t5 = db.scalar(select(Take5.id).where(Take5.job_id == job.id, Take5.received_at >= d0))
    return {"code": "ready", "label": "Ready"} if t5 else {"code": "take5", "label": "Take 5 missing"}


@router.get("/api/dashboard")
def dashboard(range: str = "week", user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    d0, d1 = _range(range)
    today = date.today()
    jobs = db.scalars(select(Job).where(Job.scheduled_start >= d0, Job.scheduled_start < d1)
                      .order_by(Job.scheduled_start).limit(300)).all()
    job_rows = []
    for j in jobs:
        r = job_readiness(db, j)
        job_rows.append({"id": j.id, "title": j.title, "address": j.address,
                         "scheduled_start": j.scheduled_start.isoformat() if j.scheduled_start else None, **r})
    names = {u.id: u.name for u in db.scalars(select(User))}
    # overdue and due soon
    due = []
    for a in db.scalars(select(CorrectiveAction).where(CorrectiveAction.status == "open", CorrectiveAction.due_date.is_not(None),
                                                       CorrectiveAction.due_date <= today + timedelta(days=14))):
        due.append({"kind": "Action", "text": a.title, "who": names.get(a.owner_id), "days": (a.due_date - today).days,
                    "url": f"#/action/{a.id}"})
    for l in db.scalars(select(Licence).where(Licence.expires_on.is_not(None), Licence.expires_on <= today + timedelta(days=60))):
        due.append({"kind": "Licence", "text": f"{names.get(l.user_id)}: {licence_label(db, l.kind)}", "who": names.get(l.user_id),
                    "days": (l.expires_on - today).days, "url": "#/licences"})
    for sw in db.scalars(select(Swms).where(Swms.archived.is_(False), Swms.current_version_id.is_not(None),
                                            Swms.review_due <= today + timedelta(days=30))):
        due.append({"kind": "SWMS review", "text": f"{sw.number} {sw.title}", "who": None, "days": (sw.review_due - today).days,
                    "url": f"#/swms/{sw.id}"})
    for e in db.scalars(select(Equipment).where(Equipment.status == "in_service", Equipment.next_due.is_not(None),
                                                Equipment.next_due <= today + timedelta(days=14))):
        due.append({"kind": "Equipment", "text": f"{e.name}" + (f" ({e.asset_tag})" if e.asset_tag else ""), "who": names.get(e.assigned_to),
                    "days": (e.next_due - today).days, "url": f"#/equipment/{e.id}"})
    due.sort(key=lambda x: x["days"])
    # refreshers in the next 30 days (planning training, not ranking)
    items = {i.id: i.name for i in db.scalars(select(CompetencyItem))}
    refresh = []
    for so in db.scalars(select(CompetencySignoff).where(CompetencySignoff.status == "competent")):
        if so.refresh_flag or (so.refresh_due and so.refresh_due <= today + timedelta(days=30)):
            refresh.append({"name": names.get(so.user_id), "item": items.get(so.item_id), "reason": so.refresh_flag,
                            "due": so.refresh_due.isoformat() if so.refresh_due else None, "signoff_id": so.id})
    # incidents and near misses per month, last 12 months
    start = (today.replace(day=1) - timedelta(days=330)).replace(day=1)
    months = []
    m = start
    while m <= today:
        months.append(m.strftime("%Y-%m"))
        m = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
    per = {k: {"near_miss": 0, "incident": 0} for k in months}
    for i in db.scalars(select(Incident).where(Incident.occurred_at >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc))):
        k = i.occurred_at.astimezone(SYD).strftime("%Y-%m")
        if k in per:
            per[k]["near_miss" if i.kind in ("near_miss", "hazard") else "incident"] += 1
    month_start = datetime.combine(today.replace(day=1), datetime.min.time(), tzinfo=timezone.utc)
    near_misses = db.scalar(select(func.count()).select_from(Incident).where(Incident.kind == "near_miss", Incident.occurred_at >= month_start))
    # library suggestions
    outcomes = Counter(o for (o,) in db.execute(select(SuggestionRecord.outcome).where(SuggestionRecord.at >= d0)))
    # permits and flagged forms
    permits = []
    for s in db.scalars(select(FormSubmission).join(FormTemplate, FormTemplate.id == FormSubmission.template_id)
                        .where(FormTemplate.kind == "permit", FormSubmission.status.in_(["requested", "issued"]))):
        permits.append({"id": s.id, "name": s.template.name, "who": names.get(s.user_id), "state": permit_state(s),
                        "valid_to": s.valid_to.isoformat() if s.valid_to else None})
    flagged = [{"id": s.id, "name": s.template.name, "who": names.get(s.user_id), "flagged": s.flagged, "at": s.created_at.isoformat()}
               for s in db.scalars(select(FormSubmission).where(FormSubmission.created_at >= now() - timedelta(days=7))
                                   .order_by(FormSubmission.id.desc())) if s.flagged][:30]
    overrides = [{"job_id": e.job_id, "reason": e.override_reason, "who": names.get(e.user_id), "at": e.at.isoformat()}
                 for e in db.scalars(select(SwmsEvidence).where(SwmsEvidence.override_reason.is_not(None), SwmsEvidence.at >= d0)
                                     .order_by(SwmsEvidence.at.desc()).limit(30))]
    overdue = sum(1 for x in due if x["days"] < 0)
    return {"range": range,
            "headline": {"jobs_without_swms": sum(1 for j in job_rows if j["code"] == "no_swms"),
                         "overdue": overdue, "near_misses_this_month": near_misses,
                         "open_permits": len(permits)},
            "jobs": job_rows, "due": due, "refreshers": refresh,
            "monthly": [{"month": k, **per[k]} for k in months],
            "suggestions": {"accepted": outcomes.get("accepted", 0), "edited": outcomes.get("edited", 0),
                            "rejected": outcomes.get("rejected", 0), "added": outcomes.get("added", 0)},
            "permits": permits, "flagged_forms": flagged, "photo_overrides": overrides}


@router.get("/api/dashboard/pdf")
def dashboard_pdf(range: str = "week", user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    if user.role != "admin":
        raise HTTPException(403, "Admins only.")
    d = dashboard(range, user, db)
    h = d["headline"]
    lh = get_setting(db, "letterhead")
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    sections = [
        ("Headline", [("Jobs without a SWMS", str(h["jobs_without_swms"])), ("Overdue items", str(h["overdue"])),
                      ("Near misses this month", str(h["near_misses_this_month"])), ("Open permits", str(h["open_permits"]))]),
        ("Jobs", [(f"{j['title']}", f"{j['label']}. {j['address'] or ''}") for j in d["jobs"]]),
        ("Overdue and due soon", [(f"{x['kind']}: {x['text']}", f"{x['days']} days" if x["days"] >= 0 else f"{-x['days']} days overdue") for x in d["due"]]),
        ("Refreshers due", [(f"{r['name']}: {r['item']}", r["reason"] or (r["due"] or "")) for r in d["refreshers"]]),
        ("Near misses and incidents per month", [(m["month"], f"{m['near_miss']} near misses, {m['incident']} incidents") for m in d["monthly"]]),
    ]
    pdf = table_pdf(f"Safety dashboard ({range})", sections, lh, logo,
                    note="A rising number of near misses can mean more people are reporting, not more danger.")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="dashboard.pdf"'})


# ---------------------------------------------------------------- job file and job pack
def job_records(db: DbSession, job: Job) -> list[dict]:
    """Every safety record on a job, oldest first, with the PDF bytes maker for the pack."""
    out = []
    for t in db.scalars(select(Take5).where(Take5.job_id == job.id).order_by(Take5.received_at)):
        out.append({"kind": "Take 5", "title": f"T5-{t.number}", "at": t.received_at, "who": t.user.name,
                    "pdf": (lambda t=t: _stored(db, t.pdf_file_id))})
    shown = set()
    for so in db.scalars(select(SwmsSignOn).where(SwmsSignOn.job_id == job.id).order_by(SwmsSignOn.signed_at)):
        if so.version_id in shown:
            continue
        shown.add(so.version_id)
        v = db.get(SwmsVersion, so.version_id)
        out.append({"kind": "SWMS", "title": f"{v.swms.number} v{v.version} {v.swms.title}", "at": so.signed_at,
                    "who": "sign-ons included", "pdf": (lambda v=v: _swms_pdf(db, v, job))})
    for fs in db.scalars(select(FormSubmission).where(FormSubmission.job_id == job.id).order_by(FormSubmission.created_at)):
        out.append({"kind": fs.template.name, "title": f"F-{fs.number}", "at": fs.created_at, "who": fs.user.name,
                    "pdf": (lambda fs=fs: _form_pdf(db, fs))})
    for i in db.scalars(select(Incident).where(Incident.job_id == job.id).order_by(Incident.created_at)):
        out.append({"kind": i.kind.replace("_", " ").capitalize(), "title": f"INC-{i.id}", "at": i.created_at,
                    "who": i.reporter.name, "pdf": (lambda i=i: _incident_pdf(db, i))})
    out.sort(key=lambda r: r["at"])
    return out


def _stored(db, file_id):
    f = db.get(StoredFile, file_id) if file_id else None
    return path_for(f).read_bytes() if f else None


def _swms_pdf(db, v, job):
    from .swms import render_pdf
    return render_pdf(db, v, job)


def _form_pdf(db, fs):
    from .forms import render_pdf
    return render_pdf(db, fs)


def _incident_pdf(db, i):
    from .incidents import render_incident_pdf
    return render_incident_pdf(db, i)


@router.get("/api/jobs/{job_id}/file")
def job_file(job_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    return [{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in r.items() if k != "pdf"} for r in job_records(db, job)]


def build_pack(db: DbSession, job: Job) -> bytes:
    from pypdf import PdfReader, PdfWriter
    recs = job_records(db, job)
    lh = get_setting(db, "letterhead")
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    rows = [("Job", job.title or "-"), ("Address", job.address or "-"), ("Job number", job.job_number or "-"),
            ("Records", str(len(recs)))]
    contents = [(f"{r['kind']} {r['title']}", f"{r['who']}, {r['at'].astimezone(SYD):%-d %b %Y %-I:%M %p}") for r in recs]
    w = PdfWriter()
    for page in PdfReader(io.BytesIO(cover_pdf("Job safety pack", rows, contents, lh, logo))).pages:
        w.add_page(page)
    for r in recs:
        try:
            data = r["pdf"]()
        except Exception:  # noqa: BLE001 - one bad record must not stop the pack
            data = None
        if not data:
            continue
        for page in PdfReader(io.BytesIO(data)).pages:
            w.add_page(page)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


@router.get("/api/jobs/{job_id}/pack.pdf")
def job_pack(job_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    return Response(build_pack(db, job), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="job-{job.job_number or job.id}-safety-pack.pdf"'})


@router.post("/api/jobs/{job_id}/pack/send")
def send_pack(job_id: int, request: Request, user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    """Attach the job pack to the ServiceM8 job."""
    job = job_or_404(db, user, job_id)
    if not job.sm8_uuid:
        raise HTTPException(400, "This job isn't from ServiceM8, so there is nowhere to attach the pack.")
    f = save_bytes(db, build_pack(db, job), kind="pdf", mime="application/pdf", ext=".pdf", user_id=user.id)
    servicem8.queue_push(db, job, f, f"Safety-pack-{job.job_number or job.id}.pdf", f"Job safety pack made by {user.name}.")
    audit(db, user.id, "job.pack_sent", "job", job.id, request)
    db.commit()
    return {"ok": True}
