"""SWMS: builder, versions and approval, linking to jobs, worker and guest sign-on, revisions,
control photo evidence, principal contractor copies and the letterhead PDF."""
import io
from datetime import date, datetime, timedelta, timezone

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super, job_or_404
from ..audit import audit
from ..config import settings
from ..db import get_db
from ..deps import current_user, require_admin, require_role
from ..models import (Control, Hazard, Job, Signature, StoredFile, Swms, SwmsDelivery, SwmsEvidence, SwmsGuestLink,
                      SwmsJob, SwmsRevisionRequest, SwmsSignOn, SwmsVersion, TaskType, User, now)
from ..ratelimit import limit
from ..security import new_token, sign_file_link, token_hash
from ..services import servicem8
from ..services import roof as R
from ..services import swms as S
from ..services.licences import check_user
from ..services.notify import notify
from ..services.pdf import fmt_dt, swms_pdf
from ..services.settings_store import get_setting
from ..services.storage import clean_image, path_for, save_bytes
from .files import save_signature

router = APIRouter(prefix="/api/swms", tags=["swms"])
public = APIRouter(prefix="/api/guest", tags=["guest"])


# ---------------------------------------------------------------- helpers
def _approvers(db: DbSession) -> list[User]:
    return list(db.scalars(select(User).where(User.can_approve_swms.is_(True), User.active.is_(True))))


def _supers(db: DbSession) -> list[User]:
    return list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))


def _get_swms(db: DbSession, swms_id: int) -> Swms:
    sw = db.get(Swms, swms_id)
    if not sw:
        raise HTTPException(404, "SWMS not found.")
    return sw


def _get_version(db: DbSession, user: User, version_id: int) -> SwmsVersion:
    v = db.get(SwmsVersion, version_id)
    if not v:
        raise HTTPException(404, "SWMS not found.")
    if v.status in ("draft", "submitted") and not (is_super(user) or user.can_approve_swms or v.author_id == user.id):
        raise HTTPException(404, "SWMS not found.")
    return v


def _can_approve(db: DbSession, user: User, v: SwmsVersion) -> str | None:
    """None if this user may approve; otherwise the reason they can't."""
    if not user.can_approve_swms:
        return "You don't have the SWMS approval permission."
    if get_setting(db, "author_cannot_approve_swms") and v.author_id == user.id:
        return "The person who wrote a SWMS can't approve it. Another approver must sign off."
    return None


def version_json(db: DbSession, v: SwmsVersion, user: User, full: bool = True) -> dict:
    sw = v.swms
    names = {u.id: u.name for u in db.scalars(select(User))}
    d = {"id": v.id, "swms_id": sw.id, "number": sw.number, "title": sw.title, "version": v.version, "status": v.status,
         "task_type_id": sw.task_type_id, "task_type": sw.task_type.name if sw.task_type else None,
         "author": names.get(v.author_id), "author_id": v.author_id, "updated_at": v.updated_at.isoformat(),
         "approved_by": names.get(v.approved_by), "approved_at": v.approved_at.isoformat() if v.approved_at else None,
         "is_current": sw.current_version_id == v.id, "review_due": sw.review_due.isoformat() if sw.review_due else None,
         "review_flag": sw.review_flag}
    if not full:
        return d
    matrix, effects = get_setting(db, "risk_matrix"), get_setting(db, "control_effects")
    lib = S.library_effects(db, S.version_control_ids(v))
    sog_of = S.control_sogs(db, S.version_control_ids(v))
    steps = []
    for s in v.steps:
        hz = []
        for h in s.hazards:
            hz.append({"hazard_id": h.hazard_id, "name": h.name, "custom": h.custom,
                       "likelihood_before": h.likelihood_before, "consequence_before": h.consequence_before,
                       "likelihood_after": h.likelihood_after, "consequence_after": h.consequence_after,
                       "after_reason": h.after_reason, "responsible": h.responsible, "monitor": h.monitor,
                       "rating": S.hazard_rating(h, matrix, effects, lib),
                       "controls": [{"key": c.key, "control_id": c.control_id, "text": c.text, "level": c.level,
                                     "custom": c.custom, "implement": c.implement, "photo_required": c.photo_required,
                                     "photo_timing": c.photo_timing,
                                     "effect": lib.get(c.control_id, "none") if c.control_id else "none",
                                     "sog": sog_of.get(c.control_id) if c.control_id else None}
                                    for c in h.controls]})
        steps.append({"key": s.key, "activity": s.activity, "high_risk": s.high_risk, "reviewed": s.reviewed,
                      "changed": s.changed, "source": s.source, "hazards": hz})
    editable = v.status == "draft" and (is_super(user) or v.author_id == user.id)
    cur = db.get(SwmsVersion, sw.current_version_id) if sw.current_version_id else None
    d.update({
        "site": v.site, "principal_contractor": v.principal_contractor, "job_task": v.job_task,
        "checklists": v.checklists or {}, "high_risk_categories": v.high_risk_categories or [],
        "site_factors": v.site_factors or {}, "consulted": v.consulted or [], "steps": steps,
        "revision": {"reason": v.revision_reason, "reason_label": S.REVISION_REASONS.get(v.revision_reason or "", ""),
                     "note": v.revision_note, "photos": [sign_file_link(f) for f in v.revision_photo_ids or []],
                     "based_on_version": db.get(SwmsVersion, v.based_on_version_id).version if v.based_on_version_id else None}
        if v.based_on_version_id else None,
        "decision_note": v.decision_note, "minor": v.minor,
        "roof": R.to_json(db, v), "roof_needs_review": R.needs_review(v),
        "submitted_at": v.submitted_at.isoformat() if v.submitted_at else None,
        "problems": S.problems(db, v) if v.status == "draft" else [],
        "required": S.required_items(db, sw.task_type),
        "jobs": [{"id": l.job_id, "title": db.get(Job, l.job_id).title, "address": db.get(Job, l.job_id).address}
                 for l in db.scalars(select(SwmsJob).where(SwmsJob.swms_id == sw.id))],
        "versions": [{"id": x.id, "version": x.version, "status": x.status}
                     for x in db.scalars(select(SwmsVersion).where(SwmsVersion.swms_id == sw.id).order_by(SwmsVersion.version))],
        "current_version_id": cur.id if cur else None,
        "can": {"edit": editable, "submit": editable,
                "approve": v.status == "submitted" and _can_approve(db, user, v) is None,
                "approve_blocked": _can_approve(db, user, v) if v.status == "submitted" else None,
                "revise": is_super(user) and v.status == "approved" and v.id == sw.current_version_id,
                "link": is_super(user)},
    })
    return d


def _history(db: DbSession, sw: Swms, upto: SwmsVersion) -> list[dict]:
    names = {u.id: u.name for u in db.scalars(select(User))}
    out = []
    for x in db.scalars(select(SwmsVersion).where(SwmsVersion.swms_id == sw.id, SwmsVersion.version <= upto.version,
                                                  SwmsVersion.status.in_(["approved", "superseded"]))
                        .order_by(SwmsVersion.version)):
        out.append({"version": x.version, "date": fmt_dt(x.approved_at),
                    "reason": "First issue" if not x.revision_reason else
                    f"{S.REVISION_REASONS.get(x.revision_reason, x.revision_reason)}: {x.revision_note or ''}",
                    "author": names.get(x.author_id, ""), "approver": names.get(x.approved_by, "")})
    return out


def render_pdf(db: DbSession, v: SwmsVersion, job: Job | None = None) -> bytes:
    sw = v.swms
    matrix, effects = get_setting(db, "risk_matrix"), get_setting(db, "control_effects")
    lib = S.library_effects(db, S.version_control_ids(v))
    ratings = {h.id: S.hazard_rating(h, matrix, effects, lib) for s in v.steps for h in s.hazards}
    signons, deliveries, evidence = [], [], {}
    if job:
        for so in db.scalars(select(SwmsSignOn).where(SwmsSignOn.version_id == v.id, SwmsSignOn.job_id == job.id)
                             .order_by(SwmsSignOn.signed_at)):
            sig = db.get(Signature, so.signature_id)
            signons.append((so, db.get(StoredFile, sig.file_id)))
        deliveries = db.scalars(select(SwmsDelivery).where(SwmsDelivery.version_id == v.id,
                                                           SwmsDelivery.job_id == job.id)).all()
        for e in db.scalars(select(SwmsEvidence).where(SwmsEvidence.job_id == job.id)):
            evidence[e.control_key] = ("photo " + fmt_dt(e.at)) if e.file_id else f"overridden: {e.override_reason}"
    lh = v.letterhead or get_setting(db, "letterhead")
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    return swms_pdf(sw, v, {"matrix": matrix, "legislation": get_setting(db, "legislation"),
                            "statement": get_setting(db, "swms_sign_statement"), "ratings": ratings,
                            "signons": signons, "job": job, "history": _history(db, sw, v),
                            "approver": db.get(User, v.approved_by) if v.approved_by else None,
                            "logo": logo, "factors": S.SITE_FACTORS, "deliveries": deliveries,
                            "letterhead": lh, "evidence": evidence, "roof": _roof_pdf_ctx(db, v)})


def _roof_pdf_ctx(db: DbSession, v: SwmsVersion) -> dict | None:
    r = R.to_json(db, v)
    if not r:
        return None
    files = lambda ids: [f for f in (db.get(StoredFile, i) for i in ids) if f]  # noqa: E731
    plan_img = None
    if r["plan"]["file_id"]:
        f = db.get(StoredFile, r["plan"]["file_id"])
        if f:
            try:
                plan_img = R.render_plan(str(path_for(f)), r["plan"])
            except Exception:  # noqa: BLE001 - a broken image shouldn't stop the PDF
                plan_img = None
    return {"r": r, "labels": R.labels(), "evidence_key": R.evidence_key, "ground": files(r["photos"]["ground"]),
            "access": files(r["photos"]["access"]), "plan_img": plan_img}


# ---------------------------------------------------------------- list, create, search
@router.get("")
def list_swms(q: str | None = None, status: str | None = None, task_type_id: int | None = None,
              user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """Approved SWMS anyone can read; drafts and approvals for supervisors and approvers.
    status: approved | draft | submitted | review"""
    query = select(Swms).where(Swms.archived.is_(False))
    if q:
        like = f"%{q}%"
        query = query.outerjoin(TaskType, TaskType.id == Swms.task_type_id).where(
            or_(Swms.title.ilike(like), Swms.number.ilike(like), TaskType.name.ilike(like)))
    if task_type_id:
        query = query.where(Swms.task_type_id == task_type_id)
    out = []
    used = dict(db.execute(select(SwmsJob.swms_id, func.count()).group_by(SwmsJob.swms_id)).all())
    for sw in db.scalars(query.order_by(Swms.id.desc()).limit(200)):
        cur = db.get(SwmsVersion, sw.current_version_id) if sw.current_version_id else None
        rev = S.pending_revision(db, sw)
        latest = rev or cur
        if not latest:
            continue
        if latest.status in ("draft", "submitted") and not cur and not (is_super(user) or user.can_approve_swms
                                                                        or latest.author_id == user.id):
            continue
        item = version_json(db, cur or latest, user, full=False)
        item["used_on_jobs"] = used.get(sw.id, 0)
        item["pending"] = {"version_id": rev.id, "status": rev.status, "version": rev.version} if rev else None
        if status == "approved" and not cur:
            continue
        if status in ("draft", "submitted") and not (rev and rev.status == status):
            continue
        if status == "review" and not (sw.review_flag or (sw.review_due and sw.review_due <= date.today())):
            continue
        out.append(item)
    return out


class NewSwmsIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    task_type_id: int | None = None
    job_id: int | None = None
    copy_from_swms_id: int | None = None


@router.post("")
def create_swms(body: NewSwmsIn, request: Request, user: User = Depends(require_role("supervisor")),
                db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, body.job_id) if body.job_id else None
    task = db.get(TaskType, body.task_type_id) if body.task_type_id else (job.task_type if job else None)
    sw = Swms(number=S.new_number(db), title=body.title.strip(), task_type_id=task.id if task else None,
              created_by=user.id)
    db.add(sw)
    db.flush()
    v = SwmsVersion(swms_id=sw.id, version=1, author_id=user.id, status="draft",
                    site_factors={k: "" for k, _ in S.SITE_FACTORS})
    v.swms = sw
    if body.copy_from_swms_id:
        src_sw = _get_swms(db, body.copy_from_swms_id)
        if not src_sw.current_version_id:
            raise HTTPException(400, "You can only copy an approved SWMS.")
        src = db.get(SwmsVersion, src_sw.current_version_id)
        S.copy_header(src, v)
        S.copy_steps(src, v, keep_keys=False, reviewed=False, source="copied")
        S.copy_roof_for_new_site(v)
        v.copied_from_swms_id = src_sw.id
        if not sw.task_type_id:
            sw.task_type_id = src_sw.task_type_id
    elif task:
        S.prefill_from_task(db, v, task)
    else:
        v.checklists = {k: [] for k in S.CHECKLISTS}
    if job:
        v.site = job.address or v.site
        if job.client:
            v.principal_contractor = v.principal_contractor or job.client.name
        sf = dict(v.site_factors or {})
        if job.nearest_hospital:
            sf["nearest_hospital"] = job.nearest_hospital
        v.site_factors = sf
        v.job_task = v.job_task or job.description[:1000]
        db.add(SwmsJob(swms_id=sw.id, job_id=job.id, linked_by=user.id))
    db.add(v)
    db.flush()
    audit(db, user.id, "swms.created", "swms", sw.id, request, number=sw.number, copied_from=body.copy_from_swms_id,
          job=job.id if job else None)
    db.commit()
    db.refresh(v)
    return version_json(db, v, user)


@router.get("/versions/{version_id}")
def get_version(version_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return version_json(db, _get_version(db, user, version_id), user)


@router.get("/{swms_id}")
def get_current(swms_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """The current approved version, or the latest draft for those allowed to see it."""
    sw = _get_swms(db, swms_id)
    vid = sw.current_version_id
    if not vid:
        rev = S.pending_revision(db, sw)
        if not rev:
            raise HTTPException(404, "SWMS not found.")
        vid = rev.id
    return version_json(db, _get_version(db, user, vid), user)


class DraftIn(BaseModel):
    roof: dict | None = None  # Working at heights section (services/roof.py)
    title: str | None = None
    task_type_id: int | None = None
    site: str | None = None
    principal_contractor: str | None = None
    job_task: str | None = None
    checklists: dict | None = None
    high_risk_categories: list[str] | None = None
    site_factors: dict | None = None
    consulted: list[dict] | None = None
    steps: list[dict] | None = None


@router.put("/versions/{version_id}")
def save_draft(version_id: int, body: DraftIn, request: Request, user: User = Depends(current_user),
               db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    if v.status != "draft":
        raise HTTPException(409, "Only a draft can be changed. Approved versions are locked; revise instead.")
    if not (is_super(user) or v.author_id == user.id):
        raise HTTPException(403, "Only supervisors can edit a SWMS.")
    sw = v.swms
    if body.title is not None and body.title.strip():
        sw.title = body.title.strip()[:200]
    if body.task_type_id is not None and v.version == 1:
        if not db.get(TaskType, body.task_type_id):
            raise HTTPException(400, "Unknown task type.")
        sw.task_type_id = body.task_type_id
    base = db.get(SwmsVersion, v.based_on_version_id) if v.based_on_version_id else None
    S.apply_content(db, v, body.model_dump(exclude_unset=True), base)
    if body.roof is not None:
        for fid in _roof_files(body.roof):
            f = db.get(StoredFile, fid)
            if not f:
                raise HTTPException(400, "A roof photo hasn't finished uploading.")
        v.roof = R.clean(body.roof, v.roof or {})
    v.updated_at = now()
    db.flush()
    db.commit()
    db.refresh(v)
    return version_json(db, v, user)


@router.post("/versions/{version_id}/submit")
def submit(version_id: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    if v.status != "draft":
        raise HTTPException(409, "This version isn't a draft.")
    if not (is_super(user) or v.author_id == user.id):
        raise HTTPException(403, "Only supervisors can submit a SWMS.")
    p = S.problems(db, v)
    if p:
        raise HTTPException(400, p[0] + (f" (and {len(p) - 1} more)" if len(p) > 1 else ""))
    approvers = [a for a in _approvers(db) if _can_approve(db, a, v) is None]
    if not approvers:
        raise HTTPException(400, "Nobody else can approve this SWMS yet. An admin needs to turn on "
                                 "\"Can approve SWMS\" for a second person.")
    v.status, v.submitted_at = "submitted", now()
    audit(db, user.id, "swms.submitted", "swms_version", v.id, request, number=v.swms.number, version=v.version)
    notify(db, approvers, f"SWMS to approve: {v.swms.number} {v.swms.title}",
           f"Version {v.version} from {user.name}." + (" This is a revision; affected steps are on hold." if v.version > 1 else ""),
           url=f"/#/swms/v/{v.id}", urgent=v.version > 1)
    db.commit()
    return version_json(db, v, user)


def _roof_files(roof: dict) -> list[str]:
    ph = roof.get("photos") or {}
    ids = [*(ph.get("ground") or []), *(ph.get("access") or [])]
    if (roof.get("plan") or {}).get("file_id"):
        ids.append(roof["plan"]["file_id"])
    return [str(i)[:36] for i in ids if i]


class DecisionIn(BaseModel):
    note: str | None = None
    minor: bool = False  # approve only: a typo or wording fix, earlier sign-ons carry over
    roof_reviewed: bool = False  # approve only: needed when a roof job relies on harnesses


@router.post("/versions/{version_id}/approve")
def approve(version_id: int, body: DecisionIn, request: Request, user: User = Depends(current_user),
            db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    if v.status != "submitted":
        raise HTTPException(409, "This version isn't waiting for approval.")
    why = _can_approve(db, user, v)
    if why:
        raise HTTPException(403, why)
    sw = v.swms
    if R.needs_review(v):
        if not body.roof_reviewed:
            raise HTTPException(400, "This roof job has no edge protection, scaffold or platform. Tick that you've "
                                     "reviewed the roof plan, anchors and rescue plan before approving.")
        v.roof = {**(v.roof or {}), "review": R.review_stamp(user)}
    old = db.get(SwmsVersion, sw.current_version_id) if sw.current_version_id else None
    if old:
        old.status = "superseded"
    v.status, v.approved_by, v.approved_at, v.decision_note = "approved", user.id, now(), (body.note or "").strip() or None
    minor = bool(old and body.minor)
    if old and body.minor and not (body.note or "").strip():
        raise HTTPException(400, "Say what the minor change was.")
    v.minor = minor
    if minor:
        for so in db.scalars(select(SwmsSignOn).where(SwmsSignOn.version_id == old.id)).all():
            db.add(SwmsSignOn(version_id=v.id, job_id=so.job_id, user_id=so.user_id, guest_link_id=so.guest_link_id,
                              name=so.name, company=so.company, phone=so.phone, licence_number=so.licence_number,
                              licence_warnings=so.licence_warnings, signature_id=so.signature_id, signed_at=so.signed_at))
    v.letterhead = get_setting(db, "letterhead")
    sw.current_version_id = v.id
    sw.review_due = S.review_due_date(db)
    sw.review_flag = None
    # custom hazards and controls go to the admin library queue, unchecked (never offered to others until checked)
    custom = []
    for s in v.steps:
        for h in s.hazards:
            if not h.hazard_id:
                hz = Hazard(name=h.name, category="other", status="unchecked", added_by=v.author_id)
                db.add(hz)
                db.flush()
                h.hazard_id = hz.id
                custom.append(f"hazard: {h.name}")
            for c in h.controls:
                if not c.control_id:
                    ctl = Control(hazard_id=h.hazard_id, text=c.text, level=c.level, status="unchecked",
                                  added_by=v.author_id)
                    db.add(ctl)
                    db.flush()
                    c.control_id = ctl.id
                    custom.append(f"control: {c.text}")
    for r in db.scalars(select(SwmsRevisionRequest).where(SwmsRevisionRequest.swms_id == sw.id,
                                                          SwmsRevisionRequest.closed_at.is_(None))):
        r.closed_at = now()
    db.flush()
    pdf = render_pdf(db, v)
    f = save_bytes(db, pdf, kind="pdf", mime="application/pdf", ext=".pdf", user_id=None)
    v.pdf_file_id = f.id
    jobs = [db.get(Job, l.job_id) for l in db.scalars(select(SwmsJob).where(SwmsJob.swms_id == sw.id))]
    for job in jobs:
        servicem8.queue_push(db, job, f, f"SWMS-{sw.number}-v{v.version}.pdf",
                             f"SWMS {sw.number} version {v.version} approved by {user.name}. "
                             "Crew must sign on in the safety app before starting.")
        crew = S.crew_of(db, job)
        if minor:
            continue  # nobody needs to sign again
        title = (f"SWMS changed: sign on again for {job.title}" if old else f"Sign the SWMS for {job.title}")
        body_txt = (f"{sw.title} version {v.version}. Read what changed and sign before you continue."
                    if old else f"{sw.title}. Read and sign before work starts.")
        notify(db, crew, title, body_txt, url=f"/#/job/{job.id}/swms/{sw.id}", urgent=bool(old))
    notify(db, [v.author], f"SWMS approved: {sw.number} v{v.version}", (body.note or "").strip(), url=f"/#/swms/v/{v.id}")
    if custom:
        admins = list(db.scalars(select(User).where(User.role == "admin", User.active.is_(True))))
        notify(db, admins, "New controls or hazards to check", "From SWMS " + sw.number + ": " + "; ".join(custom)[:250],
               url="/#/admin/library")
    audit(db, user.id, "swms.approved", "swms_version", v.id, request, number=sw.number, version=v.version,
          superseded=old.version if old else None, note=body.note, minor=minor)
    db.commit()
    return version_json(db, v, user)


@router.post("/versions/{version_id}/reject")
def reject(version_id: int, body: DecisionIn, request: Request, user: User = Depends(current_user),
           db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    if v.status != "submitted":
        raise HTTPException(409, "This version isn't waiting for approval.")
    why = _can_approve(db, user, v)
    if why:
        raise HTTPException(403, why)
    if not (body.note or "").strip():
        raise HTTPException(400, "Say what needs to change.")
    v.status, v.decision_note, v.submitted_at = "draft", body.note.strip(), None
    for s in v.steps:
        s.reviewed = False if s.changed or v.version == 1 else s.reviewed
    audit(db, user.id, "swms.rejected", "swms_version", v.id, request, note=body.note)
    notify(db, [v.author], f"SWMS sent back: {v.swms.number}", body.note.strip(), url=f"/#/swms/v/{v.id}", urgent=True)
    db.commit()
    return version_json(db, v, user)


@router.delete("/versions/{version_id}")
def discard_draft(version_id: int, request: Request, user: User = Depends(require_role("supervisor")),
                  db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    if v.status != "draft":
        raise HTTPException(409, "Only a draft can be discarded.")
    sw = v.swms
    audit(db, user.id, "swms.draft_discarded", "swms_version", v.id, request, number=sw.number, version=v.version)
    db.delete(v)
    if not sw.current_version_id:
        sw.archived = True
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- revisions ("Job has changed")
class ReviseIn(BaseModel):
    reason: str
    note: str = Field(min_length=3, max_length=2000)
    photo_ids: list[str] = []
    job_id: int | None = None


@router.post("/{swms_id}/revise")
def revise(swms_id: int, body: ReviseIn, request: Request, user: User = Depends(require_role("supervisor")),
           db: DbSession = Depends(get_db)):
    sw = _get_swms(db, swms_id)
    if body.reason not in S.REVISION_REASONS:
        raise HTTPException(400, "Pick the reason for the change.")
    cur = db.get(SwmsVersion, sw.current_version_id) if sw.current_version_id else None
    if not cur:
        raise HTTPException(400, "This SWMS has no approved version to revise yet.")
    existing = S.pending_revision(db, sw)
    if existing:
        return version_json(db, existing, user)
    for fid in body.photo_ids:
        f = db.get(StoredFile, fid)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "A photo hasn't finished uploading.")
    v = SwmsVersion(swms_id=sw.id, version=cur.version + 1, author_id=user.id, status="draft",
                    revision_reason=body.reason, revision_note=body.note.strip(), revision_photo_ids=body.photo_ids,
                    based_on_version_id=cur.id, consulted=[])
    v.swms = sw
    S.copy_header(cur, v)
    S.copy_steps(cur, v, keep_keys=True, reviewed=True)
    db.add(v)
    db.flush()
    audit(db, user.id, "swms.revision_started", "swms", sw.id, request, reason=body.reason, note=body.note,
          job=body.job_id)
    # workers on linked jobs are told the affected steps go on hold once changes are made
    db.commit()
    db.refresh(v)
    return version_json(db, v, user)


class RevisionRequestIn(BaseModel):
    job_id: int | None = None
    note: str = Field(min_length=3, max_length=2000)


@router.post("/{swms_id}/revision-request")
def request_revision(swms_id: int, body: RevisionRequestIn, request: Request, user: User = Depends(current_user),
                     db: DbSession = Depends(get_db)):
    sw = _get_swms(db, swms_id)
    job = job_or_404(db, user, body.job_id) if body.job_id else None
    db.add(SwmsRevisionRequest(swms_id=sw.id, job_id=job.id if job else None, user_id=user.id, note=body.note.strip()))
    audit(db, user.id, "swms.revision_requested", "swms", sw.id, request, note=body.note, job=body.job_id)
    notify(db, _supers(db), f"{user.name} asked for a SWMS revision",
           f"{sw.number} {sw.title}" + (f", {job.title}" if job else "") + f": {body.note.strip()[:200]}",
           url=f"/#/swms/{sw.id}" + (f"?job={job.id}" if job else ""), urgent=True)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- jobs
class LinkIn(BaseModel):
    job_id: int


@router.post("/{swms_id}/jobs")
def link_job(swms_id: int, body: LinkIn, request: Request, user: User = Depends(require_role("supervisor")),
             db: DbSession = Depends(get_db)):
    sw = _get_swms(db, swms_id)
    job = job_or_404(db, user, body.job_id)
    if not db.scalar(select(SwmsJob.id).where(SwmsJob.swms_id == sw.id, SwmsJob.job_id == job.id)):
        db.add(SwmsJob(swms_id=sw.id, job_id=job.id, linked_by=user.id))
        audit(db, user.id, "swms.linked", "swms", sw.id, request, job=job.id)
        if sw.current_version_id:
            v = db.get(SwmsVersion, sw.current_version_id)
            f = db.get(StoredFile, v.pdf_file_id) if v.pdf_file_id else None
            servicem8.queue_push(db, job, f, f"SWMS-{sw.number}-v{v.version}.pdf",
                                 f"SWMS {sw.number} v{v.version} applies to this job.")
            notify(db, S.crew_of(db, job), f"Sign the SWMS for {job.title}", sw.title,
                   url=f"/#/job/{job.id}/swms/{sw.id}")
        db.commit()
    return S.job_swms_status(db, job, user)


@router.delete("/{swms_id}/jobs/{job_id}")
def unlink_job(swms_id: int, job_id: int, request: Request, user: User = Depends(require_role("supervisor")),
               db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    l = db.scalar(select(SwmsJob).where(SwmsJob.swms_id == swms_id, SwmsJob.job_id == job.id))
    if l:
        audit(db, user.id, "swms.unlinked", "swms", swms_id, request, job=job.id)
        db.delete(l)
        db.commit()
    return S.job_swms_status(db, job, user)


@router.get("/for-job/{job_id}")
def for_job(job_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    return S.job_swms_status(db, job, user)


class SignIn(BaseModel):
    job_id: int
    version_id: int
    png: str
    roof_read: bool = False
    lat: float | None = None
    lng: float | None = None


@router.post("/{swms_id}/sign")
def sign(swms_id: int, body: SignIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    sw = _get_swms(db, swms_id)
    job = job_or_404(db, user, body.job_id)
    if not db.scalar(select(SwmsJob.id).where(SwmsJob.swms_id == sw.id, SwmsJob.job_id == job.id)):
        raise HTTPException(400, "This SWMS isn't linked to that job.")
    if not sw.current_version_id:
        raise HTTPException(400, "This SWMS hasn't been approved yet, so it can't be signed.")
    if body.version_id != sw.current_version_id:
        raise HTTPException(409, "A newer version has been approved. Reload and read it before signing.")
    existing = db.scalar(select(SwmsSignOn).where(SwmsSignOn.version_id == sw.current_version_id,
                                                  SwmsSignOn.job_id == job.id, SwmsSignOn.user_id == user.id))
    if existing:
        return S.job_swms_status(db, job, user)
    v = db.get(SwmsVersion, sw.current_version_id)
    if R.applies(v):
        if not R.has_heights_cert(db, user.id):
            raise HTTPException(400, "You need a working at heights certificate on file before you can sign on. "
                                     "Add it under Me, Licences, or ask your supervisor.")
        if not body.roof_read:
            raise HTTPException(400, "Read the roof plan and rescue plan, then tick that you have.")
    task = sw.task_type or job.task_type
    warnings = check_user(db, user, (task.required_licences or []) if task else [])
    f = save_signature(db, body.png, user.id)
    sig = Signature(entity="swms", entity_id=f"{v.id}:{job.id}", user_id=user.id, name=user.name,
                    note="apprentice" if user.is_apprentice else None, signed_at=now(), lat=body.lat, lng=body.lng,
                    file_id=f.id)
    db.add(sig)
    db.flush()
    db.add(SwmsSignOn(version_id=v.id, job_id=job.id, user_id=user.id, name=user.name, licence_warnings=warnings,
                      signature_id=sig.id))
    audit(db, user.id, "swms.signed", "swms_version", v.id, request, job=job.id, licence_warnings=warnings)
    if warnings:
        notify(db, _supers(db), f"Licence warning at SWMS sign-on: {user.name}",
               f"{job.title}: " + "; ".join(warnings), url=f"/#/job/{job.id}", urgent=True)
    db.commit()
    return S.job_swms_status(db, job, user)


# ---------------------------------------------------------------- control photo evidence
class EvidenceIn(BaseModel):
    control_key: str
    photo_id: str | None = None
    override_reason: str | None = None


@router.post("/evidence/{job_id}")
def add_evidence(job_id: int, body: EvidenceIn, request: Request, user: User = Depends(current_user),
                 db: DbSession = Depends(get_db)):
    """A worker adds the photo when the control is put in place. A supervisor can override with a reason."""
    job = job_or_404(db, user, job_id)
    keys = set()
    for sw in S.linked_swms(db, job):
        if sw.current_version_id:
            keys |= S.evidence_keys(db.get(SwmsVersion, sw.current_version_id))
    if body.control_key not in keys:
        raise HTTPException(400, "That control doesn't need a photo on this job.")
    if body.photo_id:
        f = db.get(StoredFile, body.photo_id)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "The photo hasn't finished uploading.")
        db.add(SwmsEvidence(job_id=job.id, control_key=body.control_key, file_id=f.id, user_id=user.id))
        audit(db, user.id, "swms.evidence_photo", "job", job.id, request, control=body.control_key)
    else:
        if not is_super(user):
            raise HTTPException(403, "Only a supervisor can override a missing photo.")
        if not (body.override_reason or "").strip():
            raise HTTPException(400, "Write why the photo can't be taken.")
        db.add(SwmsEvidence(job_id=job.id, control_key=body.control_key, override_reason=body.override_reason.strip(),
                            user_id=user.id))
        audit(db, user.id, "swms.evidence_override", "job", job.id, request, control=body.control_key,
              reason=body.override_reason)
    db.commit()
    return S.job_swms_status(db, job, user)


@router.get("/evidence/{job_id}/{control_key}")
def evidence_photos(job_id: int, control_key: str, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    return [{"url": sign_file_link(e.file_id) if e.file_id else None, "override": e.override_reason,
             "at": e.at.isoformat(), "by": db.get(User, e.user_id).name}
            for e in db.scalars(select(SwmsEvidence).where(SwmsEvidence.job_id == job.id,
                                                           SwmsEvidence.control_key == control_key))]


# ---------------------------------------------------------------- working at heights
class OtherAnchorIn(BaseModel):
    competent_person: str = Field(min_length=2, max_length=120)
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/versions/{version_id}/roof/anchors/{key}/approve")
def approve_other_anchor(version_id: int, key: str, body: OtherAnchorIn, request: Request,
                         user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    """An 'other' anchor blocks the SWMS until a supervisor approves it with a named competent person."""
    v = _get_version(db, user, version_id)
    if v.status != "draft":
        raise HTTPException(409, "Only a draft can be changed.")
    roof = dict(v.roof or {})
    anchors = [dict(a) for a in roof.get("anchors") or []]
    a = next((x for x in anchors if x.get("key") == key), None)
    if not a or a.get("type") != "other":
        raise HTTPException(404, "That 'other' anchor isn't in this SWMS. Save the draft first.")
    if not a.get("other_desc"):
        raise HTTPException(400, "Describe the anchor first.")
    a["other_approval"] = {**R.review_stamp(user), "competent_person": body.competent_person.strip(),
                           "reason": body.reason.strip()}
    roof["anchors"] = anchors
    v.roof = roof
    audit(db, user.id, "swms.roof_anchor_approved", "swms_version", v.id, request, anchor=key,
          competent_person=body.competent_person, reason=body.reason)
    db.commit()
    db.refresh(v)
    return version_json(db, v, user)


@router.post("/signons/{signon_id}/cert-check")
def check_guest_cert(signon_id: int, request: Request, user: User = Depends(require_role("supervisor")),
                     db: DbSession = Depends(get_db)):
    """A supervisor has looked at a guest's working at heights certificate."""
    so = db.get(SwmsSignOn, signon_id)
    if not so or not so.guest_link_id:
        raise HTTPException(404, "Sign-on not found.")
    job = job_or_404(db, user, so.job_id)
    if not so.cert_file_id:
        raise HTTPException(400, "This guest didn't upload a certificate.")
    so.cert_checked_by, so.cert_checked_at = user.id, now()
    audit(db, user.id, "swms.guest_cert_checked", "swms_signon", so.id, request, job=job.id, name=so.name)
    db.commit()
    return S.job_swms_status(db, job, user)


@router.get("/signons/{signon_id}/cert")
def guest_cert(signon_id: int, user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    so = db.get(SwmsSignOn, signon_id)
    if not so or not so.cert_file_id:
        raise HTTPException(404, "No certificate.")
    job_or_404(db, user, so.job_id)
    return {"url": sign_file_link(so.cert_file_id), "name": so.name, "company": so.company,
            "checked_at": so.cert_checked_at.isoformat() if so.cert_checked_at else None}


# ---------------------------------------------------------------- PDF and principal contractor copy
@router.get("/versions/{version_id}/pdf")
def pdf(version_id: int, request: Request, job_id: int | None = None, user: User = Depends(current_user),
        db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    job = job_or_404(db, user, job_id) if job_id else None
    if v.pdf_file_id and not job:
        data = path_for(db.get(StoredFile, v.pdf_file_id)).read_bytes()
    else:
        data = render_pdf(db, v, job)
    audit(db, user.id, "swms.pdf_downloaded", "swms_version", v.id, request, job=job_id)
    db.commit()
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="SWMS-{v.swms.number}-v{v.version}.pdf"'})


class DeliveryIn(BaseModel):
    job_id: int | None = None
    recipient: str = Field(min_length=2, max_length=200)
    method: str = Field(min_length=2, max_length=40)


@router.post("/versions/{version_id}/deliveries")
def record_delivery(version_id: int, body: DeliveryIn, request: Request, user: User = Depends(require_role("supervisor")),
                    db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    if v.status not in ("approved", "superseded"):
        raise HTTPException(400, "Only an approved SWMS can be given to the principal contractor.")
    job = job_or_404(db, user, body.job_id) if body.job_id else None
    d = SwmsDelivery(version_id=v.id, job_id=job.id if job else None, recipient=body.recipient.strip(),
                     method=body.method.strip(), by_user_id=user.id)
    db.add(d)
    audit(db, user.id, "swms.pc_copy", "swms_version", v.id, request, recipient=d.recipient, method=d.method, job=body.job_id)
    db.commit()
    return {"ok": True}


@router.get("/versions/{version_id}/deliveries")
def list_deliveries(version_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = _get_version(db, user, version_id)
    return [{"recipient": d.recipient, "method": d.method, "at": d.at.isoformat(), "job_id": d.job_id,
             "by": db.get(User, d.by_user_id).name}
            for d in db.scalars(select(SwmsDelivery).where(SwmsDelivery.version_id == v.id).order_by(SwmsDelivery.at))]


# ---------------------------------------------------------------- guest sign-on links
class GuestLinkIn(BaseModel):
    job_id: int


def _qr_svg(url: str) -> str:
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


@router.post("/{swms_id}/guest-links")
def make_guest_link(swms_id: int, body: GuestLinkIn, request: Request, user: User = Depends(require_role("supervisor")),
                    db: DbSession = Depends(get_db)):
    sw = _get_swms(db, swms_id)
    job = job_or_404(db, user, body.job_id)
    if not sw.current_version_id:
        raise HTTPException(400, "Approve the SWMS before making a guest link.")
    if not db.scalar(select(SwmsJob.id).where(SwmsJob.swms_id == sw.id, SwmsJob.job_id == job.id)):
        raise HTTPException(400, "Link this SWMS to the job first.")
    tok = new_token()
    days = int(get_setting(db, "guest_link_days") or 14)
    link = SwmsGuestLink(token_hash=token_hash(tok), swms_id=sw.id, job_id=job.id, created_by=user.id,
                         expires_at=now() + timedelta(days=days))
    db.add(link)
    db.flush()
    audit(db, user.id, "swms.guest_link_created", "swms", sw.id, request, job=job.id, link=link.id)
    db.commit()
    url = f"{settings.base_url}/#/guest/{tok}"
    return {"id": link.id, "url": url, "qr_svg": _qr_svg(url), "expires_at": link.expires_at.isoformat()}


@router.get("/{swms_id}/guest-links")
def list_guest_links(swms_id: int, job_id: int, user: User = Depends(require_role("supervisor")),
                     db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, job_id)
    out = []
    for l in db.scalars(select(SwmsGuestLink).where(SwmsGuestLink.swms_id == swms_id, SwmsGuestLink.job_id == job.id)
                        .order_by(SwmsGuestLink.id.desc())):
        n = db.scalar(select(func.count()).select_from(SwmsSignOn).where(SwmsSignOn.guest_link_id == l.id))
        out.append({"id": l.id, "created_at": l.created_at.isoformat(), "expires_at": l.expires_at.isoformat(),
                    "active": S.guest_link_valid(db, l), "cancelled": l.cancelled_at is not None, "signed": n})
    return out


@router.post("/guest-links/{link_id}/cancel")
def cancel_guest_link(link_id: int, request: Request, user: User = Depends(require_role("supervisor")),
                      db: DbSession = Depends(get_db)):
    l = db.get(SwmsGuestLink, link_id)
    if not l:
        raise HTTPException(404, "Link not found.")
    job_or_404(db, user, l.job_id)
    l.cancelled_at = now()
    audit(db, user.id, "swms.guest_link_cancelled", "swms", l.swms_id, request, link=l.id)
    db.commit()
    return {"ok": True}


def _guest_link(db: DbSession, token: str) -> SwmsGuestLink:
    l = db.scalar(select(SwmsGuestLink).where(SwmsGuestLink.token_hash == token_hash(token)))
    if not S.guest_link_valid(db, l):
        raise HTTPException(404, "This sign-on link has expired or been cancelled. Ask the supervisor for a new one.")
    return l


@public.get("/{token}")
def guest_view(token: str, request: Request, db: DbSession = Depends(get_db)):
    """What a guest sees: the current SWMS for one job, and nothing else in the app."""
    limit(request, "guest-view", 60, 600)
    l = _guest_link(db, token)
    sw = db.get(Swms, l.swms_id)
    job = db.get(Job, l.job_id)
    v = db.get(SwmsVersion, sw.current_version_id)
    matrix, effects = get_setting(db, "risk_matrix"), get_setting(db, "control_effects")
    lib = S.library_effects(db, S.version_control_ids(v))
    task = sw.task_type or job.task_type
    return {
        "business": get_setting(db, "letterhead").get("business_name"),
        "number": sw.number, "title": sw.title, "version": v.version, "job": job.title, "address": job.address,
        "statement": get_setting(db, "swms_sign_statement"),
        "needs_licence": bool(task and task.required_licences),
        "high_risk_categories": v.high_risk_categories, "ppe": (v.checklists or {}).get("ppe", []),
        "site_factors": [{"label": label, "value": (v.site_factors or {}).get(k, "")} for k, label in S.SITE_FACTORS],
        "revision": {"note": v.revision_note, "reason": S.REVISION_REASONS.get(v.revision_reason or "", "")}
        if v.revision_reason else None,
        "steps": [{"activity": s.activity, "changed": s.changed, "high_risk": s.high_risk,
                   "hazards": [{"name": h.name, "after": S.hazard_rating(h, matrix, effects, lib)["after"],
                                "controls": [c.text for c in h.controls]} for h in s.hazards]} for s in v.steps],
        "roof": _guest_roof(db, v),
    }


def _guest_roof(db: DbSession, v: SwmsVersion) -> dict | None:
    """What a guest needs from the Working at heights section: the plan, fall controls and rescue plan."""
    r = R.to_json(db, v)
    if not r:
        return None
    lab = R.labels()
    return {"plan_url": r["urls"]["plan"], "markers": r["plan"]["markers"], "lines": r["plan"]["lines"],
            "fall": lab["fall"].get(r["fall"]["level"] or "", ""), "harness": r["harness"],
            "anchors": [f"{lab['anchor_types'].get(a['type'], 'Anchor')}: {a['where']}" for a in r["anchors"]],
            "rescue": {k: r["rescue"][k] for k in ("method", "rescuer", "kit_location", "target_minutes", "call_000",
                                                    "suspension")} if r["harness"] else None}


class GuestSignIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    company: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=6, max_length=40)
    licence_number: str | None = Field(None, max_length=80)
    png: str
    cert_file_id: str | None = Field(None, max_length=36)  # working at heights certificate photo (roof jobs)
    roof_read: bool = False


@public.post("/{token}/cert")
async def guest_cert_upload(token: str, request: Request, file: UploadFile = File(...), db: DbSession = Depends(get_db)):
    """A guest on a roof job photographs their working at heights certificate."""
    limit(request, "guest-cert", 10, 600)
    l = _guest_link(db, token)
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"Photo is over {settings.max_upload_mb} MB.")
    try:
        clean, mime, ext = clean_image(data)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "That file isn't a photo the app can read.")
    f = save_bytes(db, clean, kind="guest_cert", mime=mime, ext=ext, user_id=None)
    audit(db, None, "swms.guest_cert_uploaded", "swms_guest_link", l.id, request, file=f.id)
    db.commit()
    return {"id": f.id}


@public.post("/{token}/sign")
def guest_sign(token: str, body: GuestSignIn, request: Request, db: DbSession = Depends(get_db)):
    limit(request, "guest-sign", 10, 600)
    l = _guest_link(db, token)
    sw = db.get(Swms, l.swms_id)
    job = db.get(Job, l.job_id)
    task = sw.task_type or job.task_type
    if task and task.required_licences and not (body.licence_number or "").strip():
        raise HTTPException(400, "Enter your licence number.")
    v = db.get(SwmsVersion, sw.current_version_id)
    cert = None
    if R.applies(v):
        cert = db.get(StoredFile, body.cert_file_id) if body.cert_file_id else None
        if not cert or cert.kind != "guest_cert" or cert.uploaded_by is not None:
            raise HTTPException(400, "Add a photo of your working at heights certificate.")
        if db.scalar(select(SwmsSignOn.id).where(SwmsSignOn.cert_file_id == cert.id)):
            raise HTTPException(400, "Take a new photo of your certificate.")
        if not body.roof_read:
            raise HTTPException(400, "Read the roof plan and rescue plan, then tick that you have.")
    f = save_signature(db, body.png, None)
    sig = Signature(entity="swms", entity_id=f"{sw.current_version_id}:{job.id}", user_id=None, name=body.name.strip(),
                    note="guest", signed_at=now(), file_id=f.id)
    db.add(sig)
    db.flush()
    db.add(SwmsSignOn(version_id=sw.current_version_id, job_id=job.id, guest_link_id=l.id, name=body.name.strip(),
                      company=body.company.strip(), phone=body.phone.strip(),
                      licence_number=(body.licence_number or "").strip() or None, signature_id=sig.id,
                      cert_file_id=cert.id if cert else None))
    audit(db, None, "swms.guest_signed", "swms_version", sw.current_version_id, request, job=job.id, link=l.id,
          name=body.name, company=body.company)
    creator = db.get(User, l.created_by)
    notify(db, [creator], f"Guest signed the SWMS: {body.name.strip()}",
           f"{body.company.strip()}, {job.title}" + (". Check their working at heights certificate." if cert else ""),
           url=f"/#/job/{job.id}/swms/{sw.id}", urgent=bool(cert))
    db.commit()
    return {"ok": True, "message": "Signed. Show this screen to the supervisor."}


# ---------------------------------------------------------------- settings used by the builder
config_router = APIRouter(tags=["swms"])
SWMS_SETTING_KEYS = ["risk_matrix", "control_effects", "high_risk_categories", "legislation", "swms_sign_statement",
                     "swms_checklist_options"]


@config_router.get("/api/swms-config")
def swms_config(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    d = {k: get_setting(db, k) for k in SWMS_SETTING_KEYS}
    # safety data sheets on file can be ticked in a SWMS
    from ..models import Chemical
    sds = [c.name for c in db.scalars(select(Chemical).where(Chemical.active.is_(True), Chemical.sds_file_id.is_not(None))
                                      .order_by(Chemical.name))]
    d["swms_checklist_options"]["sds"] = sorted(set(d["swms_checklist_options"].get("sds", []) + sds))
    d["site_factors"] = [{"key": k, "label": l} for k, l in S.SITE_FACTORS]
    d["revision_reasons"] = [{"key": k, "label": l} for k, l in S.REVISION_REASONS.items()]
    d["default_monitor"] = S.DEFAULT_MONITOR
    d["author_cannot_approve_swms"] = get_setting(db, "author_cannot_approve_swms")
    d["roof"] = R.labels()
    d["roof_category"] = R.FALL_CATEGORY
    return d


@config_router.get("/api/swms-roof-options")
def roof_options(user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    """Pickers for the Working at heights section: gear and anchors from the register, and who can rescue."""
    from ..models import Equipment
    eq = db.scalars(select(Equipment).where(Equipment.kind.in_(["harness", "anchor"]), Equipment.status != "retired")
                    .order_by(Equipment.name)).all()
    staff = db.scalars(select(User).where(User.active.is_(True)).order_by(User.name)).all()
    it = R.rescuer_item(db)
    return {"gear": [{"id": e.id, "name": e.name, "kind": e.kind, "asset_tag": e.asset_tag, "make_model": e.make_model,
                      "state": R.gear_state(db, e)} for e in eq],
            "rescuers": [{"id": u.id, "name": u.name, "current": R.rescuer_current(db, u.id)} for u in staff],
            "rescuer_item": it.name if it else get_setting(db, "rescuer_competency_item"),
            "rescuer_item_id": it.id if it else None,
            "anchor_min_kn": get_setting(db, "anchor_min_kn")}


@config_router.put("/api/admin/swms-settings")
def put_swms_settings(body: dict, request: Request, admin: User = Depends(require_admin),
                      db: DbSession = Depends(get_db)):
    from ..services.settings_store import set_setting
    changed = {}
    for k, v in body.items():
        if k not in SWMS_SETTING_KEYS:
            raise HTTPException(400, f"Unknown setting {k}.")
        if k == "risk_matrix":
            b = v.get("bands", {})
            try:
                lo, me, hi = int(b["low_max"]), int(b["medium_max"]), int(b["high_max"])
            except (KeyError, TypeError, ValueError):
                raise HTTPException(400, "Set all three band limits.")
            if not (1 <= lo < me < hi < 25):
                raise HTTPException(400, "Band limits must go up: low < medium < high < 25.")
            if len(v.get("likelihood", [])) != 5 or len(v.get("consequence", [])) != 5:
                raise HTTPException(400, "The matrix needs five likelihood and five consequence levels.")
            if v.get("max_after_without_reason") not in ("low", "medium", "high"):
                raise HTTPException(400, "Choose the highest after-controls rating allowed without a reason.")
        if k == "high_risk_categories" and (not isinstance(v, list) or not v):
            raise HTTPException(400, "Keep at least one high-risk category.")
        set_setting(db, k, v)
        changed[k] = v
    audit(db, admin.id, "settings.swms", "settings", None, request, changes=changed)
    db.commit()
    return {k: get_setting(db, k) for k in SWMS_SETTING_KEYS}
