"""Form builder (admins build, approvers publish), filling in forms (pre-starts, inspections, toolbox
talks, permits) and the permit issue and close workflow."""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..access import can_see_job, is_super, job_or_404
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (Equipment, FormSubmission, FormTemplate, FormVersion, Incident, Job, JobAllocation, Signature,
                      StoredFile, TaskType, User, now)
from ..security import sign_file_link
from ..services import forms as F
from ..services.notify import notify
from ..services.settings_store import get_setting, next_counter
from .files import save_signature

router = APIRouter(prefix="/api/forms", tags=["forms"])


def _admin(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(403, "Only admins can build or change forms.")


def _supers(db: DbSession) -> list[User]:
    return list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))


def _tpl(db: DbSession, tid: int) -> FormTemplate:
    t = db.get(FormTemplate, tid)
    if not t:
        raise HTTPException(404, "Form not found.")
    return t


def _open_draft(db: DbSession, t: FormTemplate) -> FormVersion | None:
    return db.scalar(select(FormVersion).where(FormVersion.template_id == t.id, FormVersion.status.in_(["draft", "submitted"])))


def _can_see_drafts(user: User) -> bool:
    return user.role == "admin" or user.can_approve_forms


def _can_approve(db: DbSession, user: User, v: FormVersion) -> str | None:
    if not user.can_approve_forms:
        return "You don't have the form approval permission."
    if get_setting(db, "author_cannot_approve_forms") and v.author_id == user.id:
        return "The person who built this form can't approve it. Another approver must check it."
    return None


def template_json(db: DbSession, t: FormTemplate, user: User) -> dict:
    cur = db.get(FormVersion, t.current_version_id) if t.current_version_id else None
    draft = _open_draft(db, t) if _can_see_drafts(user) else None
    tts = {x.id: x.name for x in db.scalars(select(TaskType))}
    return {"id": t.id, "name": t.name, "kind": t.kind, "kind_label": F.KINDS.get(t.kind, t.kind), "description": t.description,
            "task_type_ids": t.task_type_ids or [], "task_types": [tts[i] for i in t.task_type_ids or [] if i in tts],
            "equipment_kinds": t.equipment_kinds or [], "schedule": t.schedule, "on_home": t.on_home,
            "permit_hours": t.permit_hours, "source": t.source, "archived": t.archived,
            "published": bool(cur), "version": cur.version if cur else None, "version_id": cur.id if cur else None,
            "draft": {"id": draft.id, "version": draft.version, "status": draft.status} if draft else None,
            "question_count": len([f for f in (cur.fields if cur else []) if f["type"] != "heading"])}


def version_json(db: DbSession, v: FormVersion, user: User) -> dict:
    t = v.template
    names = {u.id: u.name for u in db.scalars(select(User))}
    editable = v.status == "draft" and user.role == "admin"
    return {"id": v.id, "template": template_json(db, t, user), "version": v.version, "status": v.status,
            "fields": [{**f, "example_photo": sign_file_link(f["example_photo_id"]) if f.get("example_photo_id") else None}
                       for f in v.fields or []],
            "change_note": v.change_note, "author": names.get(v.author_id), "decision_note": v.decision_note,
            "approved_by": names.get(v.approved_by), "approved_at": v.approved_at.isoformat() if v.approved_at else None,
            "versions": [{"id": x.id, "version": x.version, "status": x.status}
                         for x in db.scalars(select(FormVersion).where(FormVersion.template_id == t.id).order_by(FormVersion.version))],
            "can": {"edit": editable, "submit": editable,
                    "approve": v.status == "submitted" and _can_approve(db, user, v) is None,
                    "approve_blocked": _can_approve(db, user, v) if v.status == "submitted" else None}}


# ---------------------------------------------------------------- building forms
@router.get("/meta")
def meta(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return {"field_types": F.FIELD_TYPES, "kinds": F.KINDS,
            "task_types": [{"id": t.id, "name": t.name} for t in db.scalars(select(TaskType).where(TaskType.active.is_(True)).order_by(TaskType.name))],
            "equipment_kinds": {k: v["label"] for k, v in (get_setting(db, "equipment_kinds") or {}).items()}}


@router.get("/templates")
def list_templates(kind: str | None = None, status: str = "published", equipment_kind: str | None = None,
                   user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    out = []
    for t in db.scalars(select(FormTemplate).where(FormTemplate.archived.is_(False)).order_by(FormTemplate.kind, FormTemplate.name)):
        if kind and t.kind != kind:
            continue
        if equipment_kind and equipment_kind not in (t.equipment_kinds or []):
            continue
        j = template_json(db, t, user)
        if status == "published" and not j["published"]:
            continue
        if status == "draft" and not j["draft"]:
            continue
        out.append(j)
    return out


class NewTemplate(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    kind: str = "form"
    description: str = ""
    copy_from: int | None = None


@router.post("/templates")
def create_template(body: NewTemplate, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    if body.kind not in F.KINDS:
        raise HTTPException(400, "Unknown form kind.")
    fields = []
    t = FormTemplate(name=body.name.strip(), kind=body.kind, description=body.description, created_by=user.id)
    if body.copy_from:
        src = _tpl(db, body.copy_from)
        sv = db.get(FormVersion, src.current_version_id) if src.current_version_id else _open_draft(db, src)
        fields = list(sv.fields) if sv else []
        t.task_type_ids, t.equipment_kinds, t.schedule, t.permit_hours = src.task_type_ids, src.equipment_kinds, src.schedule, src.permit_hours
        t.kind = src.kind if body.kind == "form" else body.kind
    db.add(t)
    db.flush()
    v = FormVersion(template_id=t.id, version=1, fields=fields, author_id=user.id)
    db.add(v)
    db.flush()
    audit(db, user.id, "form.created", "form_template", t.id, request, copy_from=body.copy_from)
    db.commit()
    return {"id": t.id, "version_id": v.id}


@router.get("/templates/{tid}")
def get_template(tid: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return template_json(db, _tpl(db, tid), user)


class TemplateSettings(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    kind: str
    description: str = ""
    task_type_ids: list[int] = []
    equipment_kinds: list[str] = []
    schedule: str = "none"
    on_home: bool = False
    permit_hours: int = Field(8, ge=1, le=72)


@router.put("/templates/{tid}")
def edit_template(tid: int, body: TemplateSettings, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    t = _tpl(db, tid)
    if body.kind not in F.KINDS or body.schedule not in ("none", "daily", "weekly"):
        raise HTTPException(400, "Check the kind and repeat schedule.")
    if t.current_version_id and body.kind != t.kind and (t.kind == "permit" or body.kind == "permit"):
        raise HTTPException(400, "A published form can't be switched to or from a permit. Copy it instead.")
    t.name, t.kind, t.description = body.name.strip(), body.kind, body.description
    t.task_type_ids = [i for i in body.task_type_ids if db.get(TaskType, i)]
    t.equipment_kinds = body.equipment_kinds
    t.schedule, t.on_home, t.permit_hours = body.schedule, body.on_home, body.permit_hours
    audit(db, user.id, "form.settings", "form_template", t.id, request)
    db.commit()
    return template_json(db, t, user)


@router.get("/versions/{vid}")
def get_version(vid: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = db.get(FormVersion, vid)
    if not v or (v.status in ("draft", "submitted") and not _can_see_drafts(user)):
        raise HTTPException(404, "Form not found.")
    return version_json(db, v, user)


class SaveFields(BaseModel):
    fields: list[dict]
    change_note: str | None = None


@router.put("/versions/{vid}")
def save_version(vid: int, body: SaveFields, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    v = db.get(FormVersion, vid)
    if not v or v.status != "draft":
        raise HTTPException(400, "Only a draft can be changed.")
    v.fields = F.clean_fields(body.fields) if body.fields else []
    v.change_note = body.change_note
    db.commit()
    return version_json(db, v, user)


@router.post("/versions/{vid}/submit")
def submit_version(vid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    v = db.get(FormVersion, vid)
    if not v or v.status != "draft":
        raise HTTPException(400, "Only a draft can be sent for approval.")
    F.clean_fields(v.fields or [])
    if v.version > 1 and not (v.change_note or "").strip():
        raise HTTPException(400, "Say what changed in this version.")
    v.status, v.submitted_at = "submitted", now()
    approvers = list(db.scalars(select(User).where(User.can_approve_forms.is_(True), User.active.is_(True))))
    notify(db, approvers, f"Form to approve: {v.template.name}", f"Version {v.version}", url=f"/#/form-builder/v/{v.id}")
    audit(db, user.id, "form.submitted", "form_version", v.id, request)
    db.commit()
    return version_json(db, v, user)


class Decision(BaseModel):
    note: str | None = None


@router.post("/versions/{vid}/approve")
def approve_version(vid: int, body: Decision, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = db.get(FormVersion, vid)
    if not v or v.status != "submitted":
        raise HTTPException(400, "This form isn't waiting for approval.")
    why = _can_approve(db, user, v)
    if why:
        raise HTTPException(403, why)
    t = v.template
    if t.current_version_id:
        db.get(FormVersion, t.current_version_id).status = "superseded"
    v.status, v.approved_by, v.approved_at, v.decision_note = "published", user.id, now(), body.note
    t.current_version_id = v.id
    audit(db, user.id, "form.published", "form_version", v.id, request)
    db.commit()
    return version_json(db, v, user)


@router.post("/versions/{vid}/reject")
def reject_version(vid: int, body: Decision, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    v = db.get(FormVersion, vid)
    if not v or v.status != "submitted" or not user.can_approve_forms:
        raise HTTPException(403, "You can't send this form back.")
    if not (body.note or "").strip():
        raise HTTPException(400, "Say what needs to change.")
    v.status, v.decision_note = "draft", body.note
    if v.author_id:
        notify(db, [db.get(User, v.author_id)], f"Form sent back: {v.template.name}", body.note, url=f"/#/form-builder/v/{v.id}")
    audit(db, user.id, "form.rejected", "form_version", v.id, request)
    db.commit()
    return version_json(db, v, user)


@router.delete("/versions/{vid}")
def discard_version(vid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    v = db.get(FormVersion, vid)
    if not v or v.status != "draft":
        raise HTTPException(400, "Only a draft can be discarded.")
    t = v.template
    db.delete(v)
    db.flush()
    if not t.current_version_id and not db.scalar(select(FormVersion.id).where(FormVersion.template_id == t.id)):
        db.delete(t)
    audit(db, user.id, "form.draft_discarded", "form_template", t.id, request)
    db.commit()
    return {"ok": True}


@router.post("/templates/{tid}/revise")
def revise(tid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    t = _tpl(db, tid)
    if _open_draft(db, t):
        raise HTTPException(400, "There is already a draft of this form.")
    cur = db.get(FormVersion, t.current_version_id) if t.current_version_id else None
    if not cur:
        raise HTTPException(400, "This form hasn't been published yet.")
    v = FormVersion(template_id=t.id, version=cur.version + 1, fields=list(cur.fields), author_id=user.id)
    db.add(v)
    db.flush()
    audit(db, user.id, "form.revision_started", "form_version", v.id, request)
    db.commit()
    return {"version_id": v.id}


@router.post("/templates/{tid}/archive")
def archive(tid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    _admin(user)
    t = _tpl(db, tid)
    t.archived = True
    audit(db, user.id, "form.archived", "form_template", t.id, request)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- filling in
@router.get("/templates/{tid}/start")
def start(tid: int, job_id: int | None = None, equipment_id: int | None = None,
          user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    t = _tpl(db, tid)
    if not t.current_version_id or t.archived:
        raise HTTPException(400, "This form isn't published yet.")
    v = db.get(FormVersion, t.current_version_id)
    job = job_or_404(db, user, job_id)
    eq = db.get(Equipment, equipment_id) if equipment_id else None
    ctx = {"job": {"id": job.id, "title": job.title, "address": job.address} if job else None,
           "equipment": {"id": eq.id, "name": eq.name, "asset_tag": eq.asset_tag, "status": eq.status} if eq else None}
    if t.kind == "toolbox":
        last = F.last_submission(db, t.id)
        since = last.created_at if last else now() - timedelta(days=30)
        ctx["incidents_since_last"] = [{"id": i.id, "kind": i.kind, "description": i.description[:200],
                                        "at": i.occurred_at.isoformat()}
                                       for i in db.scalars(select(Incident).where(Incident.created_at >= since)
                                                           .order_by(Incident.occurred_at.desc()).limit(20))]
        ctx["last_talk"] = last.created_at.isoformat() if last else None
    return {"template": template_json(db, t, user), "version_id": v.id,
            "fields": version_json(db, v, user)["fields"], "context": ctx}


class SubmitIn(BaseModel):
    template_id: int
    version_id: int
    job_id: int | None = None
    equipment_id: int | None = None
    answers: dict = {}
    lat: float | None = None
    lng: float | None = None


@router.post("/submit")
def submit(body: SubmitIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    t = _tpl(db, body.template_id)
    if t.current_version_id != body.version_id:
        raise HTTPException(409, "This form has been updated. Reload it and fill in the new version.")
    v = db.get(FormVersion, body.version_id)
    job = job_or_404(db, user, body.job_id)
    eq = db.get(Equipment, body.equipment_id) if body.equipment_id else None
    if body.equipment_id and not eq:
        raise HTTPException(400, "Equipment not found.")
    answers, flagged, actions = F.process_answers(db, t, v.fields, body.answers, user, body.job_id,
                                                lambda png, uid: save_signature(db, png, uid))
    if eq is None:  # an equipment question can stand in for the form's equipment
        for f in v.fields:
            if f["type"] == "equipment" and answers.get(f["key"]):
                eq = db.get(Equipment, answers[f["key"]])
                break
    oos = answers.pop("__out_of_service", False)
    sub = FormSubmission(number=next_counter(db, "form"), template_id=t.id, version_id=v.id, job_id=job.id if job else None,
                         equipment_id=eq.id if eq else None, user_id=user.id, answers=answers, flagged=flagged,
                         status="requested" if t.kind == "permit" else "submitted", lat=body.lat, lng=body.lng,
                         letterhead=get_setting(db, "letterhead"))
    db.add(sub)
    db.flush()
    for f in v.fields:  # tie this form's signatures to it
        a = answers.get(f["key"])
        ids = [a["signature_id"]] if f["type"] == "signature" and a else [x["signature_id"] for x in a or []] if f["type"] == "attendees" else []
        for i in ids:
            db.get(Signature, i).entity_id = str(sub.id)
    created = F.create_actions(db, sub, actions, user)
    if oos and eq and eq.status == "in_service":
        eq.status = "out_of_service"
        eq.notes = ((eq.notes or "") + f"\nTaken out of service by {user.name} on form F-{sub.number}: " + "; ".join(flagged)).strip()
    url = f"/#/form/{sub.id}"
    if t.kind == "permit":
        notify(db, _supers(db), f"Permit requested: {t.name}", f"{user.name}" + (f", {job.title}" if job else ""), url=url, urgent=True)
    elif flagged:
        notify(db, _supers(db), f"{t.name}: problem reported by {user.name}", "; ".join(flagged)[:250], url=url,
               urgent=bool(oos))
    audit(db, user.id, "form.filled", "form_submission", sub.id, request, template=t.id, flagged=len(flagged), actions=created)
    db.commit()
    return submission_json(db, sub, user)


def _can_see(db: DbSession, user: User, sub: FormSubmission) -> bool:
    if is_super(user) or sub.user_id == user.id:
        return True
    if sub.job_id:
        job = db.get(Job, sub.job_id)
        return bool(job and can_see_job(db, user, job))
    return sub.template.kind == "toolbox" and any(a.get("user_id") == user.id for f in sub.version.fields
                                                  if f["type"] == "attendees" for a in sub.answers.get(f["key"], []))


def submission_json(db: DbSession, sub: FormSubmission, user: User, full: bool = True) -> dict:
    t = sub.template
    names = {u.id: u.name for u in db.scalars(select(User))}
    job = db.get(Job, sub.job_id) if sub.job_id else None
    eq = db.get(Equipment, sub.equipment_id) if sub.equipment_id else None
    d = {"id": sub.id, "number": sub.number, "template_id": t.id, "name": t.name, "kind": t.kind, "kind_label": F.KINDS.get(t.kind),
         "version": sub.version.version, "user": names.get(sub.user_id), "user_id": sub.user_id,
         "created_at": sub.created_at.isoformat(), "status": sub.status, "flagged": sub.flagged or [],
         "job": {"id": job.id, "title": job.title, "address": job.address} if job else None,
         "equipment": {"id": eq.id, "name": eq.name, "asset_tag": eq.asset_tag} if eq else None}
    if t.kind == "permit":
        d["permit"] = {"state": F.permit_state(sub), "issued_by": names.get(sub.issued_by),
                       "issued_at": sub.issued_at.isoformat() if sub.issued_at else None,
                       "valid_to": sub.valid_to.isoformat() if sub.valid_to else None, "issue_note": sub.issue_note,
                       "closed_by": names.get(sub.closed_by), "closed_at": sub.closed_at.isoformat() if sub.closed_at else None,
                       "close_note": sub.close_note, "hours": t.permit_hours}
        st = d["permit"]["state"]
        d["can"] = {"issue": st == "requested" and is_super(user) and (sub.user_id != user.id or not get_setting(db, "permit_issuer_not_requester")),
                    "close": st in ("active", "expired") and (is_super(user) or sub.user_id == user.id),
                    "cancel": st == "requested" and (is_super(user) or sub.user_id == user.id)}
    if not full:
        return d
    sig_ids = []
    rows = []
    for f in sub.version.fields:
        k = f["key"]
        if f["type"] == "heading":
            rows.append({"type": "heading", "label": f["label"]})
            continue
        if k not in sub.answers:
            continue
        a = sub.answers[k]
        r = {"type": f["type"], "label": f["label"], "value": a}
        if f["type"] == "yesno" and a == "no":
            r["photos"] = [sign_file_link(p) for p in sub.answers.get(k + "__photos", [])]
            r["note"] = sub.answers.get(k + "__note")
        if f["type"] == "photo":
            r["photos"] = [sign_file_link(p) for p in a]
        if f["type"] == "signature":
            sig_ids.append(a["signature_id"])
            r["value"] = a["name"]
        if f["type"] == "equipment":
            e = db.get(Equipment, a)
            r["value"] = f"{e.name} ({e.asset_tag})" if e and e.asset_tag else (e.name if e else "-")
        if f["type"] == "worker":
            r["value"] = names.get(a, "-")
        if f["type"] == "attendees":
            r["value"] = [x["name"] for x in a]
            sig_ids += [x["signature_id"] for x in a]
        if f["type"] == "actions":
            r["value"] = [{**x, "owner": names.get(x.get("owner_id"))} for x in a]
        rows.append(r)
    sigs = [db.get(Signature, i) for i in sig_ids]
    for s in db.scalars(select(Signature).where(Signature.entity == "permit", Signature.entity_id == str(sub.id))):
        sigs.append(s)
    d["answers"] = rows
    d["signatures"] = [{"name": s.name, "note": s.note, "at": s.signed_at.isoformat(), "png": sign_file_link(s.file_id)} for s in sigs if s]
    return d


@router.get("/submissions")
def list_submissions(template_id: int | None = None, job_id: int | None = None, kind: str | None = None,
                     no_job: bool = False, flagged: bool = False, limit: int = 100,
                     user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = select(FormSubmission).join(FormTemplate, FormTemplate.id == FormSubmission.template_id).order_by(FormSubmission.id.desc())
    if template_id:
        q = q.where(FormSubmission.template_id == template_id)
    if job_id:
        job_or_404(db, user, job_id)
        q = q.where(FormSubmission.job_id == job_id)
    if no_job:
        q = q.where(FormSubmission.job_id.is_(None))
    if kind:
        q = q.where(FormTemplate.kind == kind)
    if not is_super(user) and not job_id:
        mine_jobs = select(JobAllocation.job_id).where(JobAllocation.user_id == user.id)
        q = q.where((FormSubmission.user_id == user.id) | FormSubmission.job_id.in_(mine_jobs))
    out = []
    for s in db.scalars(q.limit(min(limit, 500))):
        if flagged and not s.flagged:
            continue
        out.append(submission_json(db, s, user, full=False))
    return out


@router.get("/submissions/{sid}")
def get_submission(sid: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    sub = db.get(FormSubmission, sid)
    if not sub or not _can_see(db, user, sub):
        raise HTTPException(404, "Form not found.")
    return submission_json(db, sub, user)


@router.get("/submissions/{sid}/pdf")
def submission_pdf(sid: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    sub = db.get(FormSubmission, sid)
    if not sub or not _can_see(db, user, sub):
        raise HTTPException(404, "Form not found.")
    return Response(render_pdf(db, sub), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="F-{sub.number}.pdf"'})


def render_pdf(db: DbSession, sub: FormSubmission) -> bytes:
    from ..services.pdf import form_pdf
    d = submission_json(db, sub, db.get(User, sub.user_id))
    lh = sub.letterhead or get_setting(db, "letterhead")
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    files = {}
    for k, val in sub.answers.items():
        if k.endswith("__photos") or (isinstance(val, list) and val and isinstance(val[0], str)):
            for p in val:
                f = db.get(StoredFile, p)
                if f:
                    files.setdefault(k.replace("__photos", ""), []).append(f)
    sigs = []
    for s in db.scalars(select(Signature).where(Signature.entity.in_(["form", "permit"]), Signature.entity_id == str(sub.id))
                        .order_by(Signature.id)):
        sigs.append((s, db.get(StoredFile, s.file_id)))
    return form_pdf(d, sub.version.fields, files, sigs, lh, logo)


# ---------------------------------------------------------------- permits
class PermitAction(BaseModel):
    note: str | None = Field(None, max_length=2000)
    png: str | None = None
    hours: int | None = Field(None, ge=1, le=72)


def _permit(db: DbSession, sid: int) -> FormSubmission:
    sub = db.get(FormSubmission, sid)
    if not sub or sub.template.kind != "permit":
        raise HTTPException(404, "Permit not found.")
    return sub


def _sign(db: DbSession, sub: FormSubmission, user: User, png: str | None, role: str):
    if not png:
        raise HTTPException(400, "Sign first.")
    f = save_signature(db, png, user.id)
    db.add(Signature(entity="permit", entity_id=str(sub.id), user_id=user.id, name=user.name, note=role, signed_at=now(), file_id=f.id))


@router.post("/submissions/{sid}/issue")
def issue(sid: int, body: PermitAction, request: Request, user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    sub = _permit(db, sid)
    if F.permit_state(sub) != "requested":
        raise HTTPException(400, "This permit isn't waiting to be issued.")
    if sub.user_id == user.id and get_setting(db, "permit_issuer_not_requester"):
        raise HTTPException(403, "You can't issue a permit you asked for. Another supervisor must issue it.")
    _sign(db, sub, user, body.png, "issuer")
    hours = body.hours or sub.template.permit_hours
    sub.status, sub.issued_by, sub.issued_at = "issued", user.id, now()
    sub.valid_to, sub.issue_note = now() + timedelta(hours=hours), body.note
    notify(db, [db.get(User, sub.user_id)], f"Permit issued: {sub.template.name}",
           f"Valid for {hours} hours. Close it when the work is finished.", url=f"/#/form/{sub.id}", urgent=True)
    audit(db, user.id, "permit.issued", "form_submission", sub.id, request, hours=hours)
    db.commit()
    return submission_json(db, sub, user)


@router.post("/submissions/{sid}/close")
def close(sid: int, body: PermitAction, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    sub = _permit(db, sid)
    if F.permit_state(sub) not in ("active", "expired"):
        raise HTTPException(400, "Only an issued permit can be closed.")
    if not (is_super(user) or sub.user_id == user.id):
        raise HTTPException(403, "Only the person who holds the permit or a supervisor can close it.")
    if not (body.note or "").strip():
        raise HTTPException(400, "Say how the work area was left (e.g. isolation removed, fire watch done).")
    _sign(db, sub, user, body.png, "closed")
    sub.status, sub.closed_by, sub.closed_at, sub.close_note = "closed", user.id, now(), body.note
    if sub.issued_by and sub.issued_by != user.id:
        notify(db, [db.get(User, sub.issued_by)], f"Permit closed: {sub.template.name}", body.note, url=f"/#/form/{sub.id}")
    audit(db, user.id, "permit.closed", "form_submission", sub.id, request)
    db.commit()
    return submission_json(db, sub, user)


@router.post("/submissions/{sid}/cancel")
def cancel(sid: int, body: PermitAction, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    sub = _permit(db, sid)
    if F.permit_state(sub) != "requested" or not (is_super(user) or sub.user_id == user.id):
        raise HTTPException(400, "Only a permit waiting to be issued can be cancelled.")
    sub.status, sub.close_note, sub.closed_by, sub.closed_at = "cancelled", body.note, user.id, now()
    audit(db, user.id, "permit.cancelled", "form_submission", sub.id, request)
    db.commit()
    return submission_json(db, sub, user)


@router.get("/permits")
def permits(state: str = "open", user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = (select(FormSubmission).join(FormTemplate, FormTemplate.id == FormSubmission.template_id)
         .where(FormTemplate.kind == "permit").order_by(FormSubmission.id.desc()))
    if not is_super(user):
        q = q.where(FormSubmission.user_id == user.id)
    out = []
    for s in db.scalars(q.limit(300)):
        st = F.permit_state(s)
        if state == "open" and st not in ("requested", "active", "expired"):
            continue
        out.append(submission_json(db, s, user, full=False))
    return out


# ---------------------------------------------------------------- what's due (home and jobs)
def scheduled_due(db: DbSession, user: User) -> list[dict]:
    """Repeating forms on the home screen that this person hasn't done this day or week."""
    out = []
    today = date.today()
    for t in db.scalars(select(FormTemplate).where(FormTemplate.archived.is_(False), FormTemplate.on_home.is_(True),
                                                   FormTemplate.schedule.in_(["daily", "weekly"]),
                                                   FormTemplate.current_version_id.is_not(None))):
        start = today if t.schedule == "daily" else today - timedelta(days=today.weekday())
        since = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc) - timedelta(hours=11)
        done = db.scalar(select(FormSubmission.id).where(FormSubmission.template_id == t.id, FormSubmission.user_id == user.id,
                                                         FormSubmission.created_at >= since))
        if not done:
            out.append({"template_id": t.id, "name": t.name, "schedule": t.schedule})
    return out


def job_forms(db: DbSession, job: Job) -> list[dict]:
    """Forms the job's task type needs, and whether one has been done on this job."""
    if not job.task_type_id:
        return []
    out = []
    for t in db.scalars(select(FormTemplate).where(FormTemplate.archived.is_(False), FormTemplate.current_version_id.is_not(None))):
        if job.task_type_id not in (t.task_type_ids or []):
            continue
        last = F.last_submission(db, t.id, job_id=job.id)
        st = "missing"
        if last:
            st = F.permit_state(last) if t.kind == "permit" else "done"
        out.append({"template_id": t.id, "name": t.name, "kind": t.kind, "state": st, "submission_id": last.id if last else None})
    return out
