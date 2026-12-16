"""Learning from past use: starting points, supervisor pins and blocks, and the admin review queue."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DbSession

from ..access import can_see_job
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_admin, require_role
from ..models import (Control, Hazard, Job, SuggestionPin, Take5Control, Take5Hazard, TaskType, TaskTypeHazard,
                      User, now)
from ..services import learning

router = APIRouter(prefix="/api", tags=["learning"])
LEVELS = ("eliminate", "substitute", "isolate", "engineer", "administrative", "ppe")


@router.get("/take5-starting-point")
def take5_starting_point(job_id: int | None = None, task_type_id: int | None = None,
                         user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = db.get(Job, job_id) if job_id else None
    if job and not can_see_job(db, user, job):
        job = None
    return {"starting_point": learning.starting_point(db, user, job, task_type_id)}


# ---------------------------------------------------------------- pins and blocks (supervisors)
class PinIn(BaseModel):
    task_type_id: int
    item_type: str  # hazard | control
    item_id: int
    mode: str  # pin | block | clear


@router.post("/suggestion-pins")
def set_pin(body: PinIn, request: Request, user: User = Depends(require_role("supervisor")),
            db: DbSession = Depends(get_db)):
    if body.item_type not in ("hazard", "control") or body.mode not in ("pin", "block", "clear"):
        raise HTTPException(400, "Choose pin, block or clear for a hazard or control.")
    if not db.get(TaskType, body.task_type_id) or not db.get(Hazard if body.item_type == "hazard" else Control, body.item_id):
        raise HTTPException(404, "Not found.")
    if body.mode == "block":
        req = (db.get(Control, body.item_id).required if body.item_type == "control" else
               db.scalar(select(TaskTypeHazard.required).where(TaskTypeHazard.task_type_id == body.task_type_id,
                                                               TaskTypeHazard.hazard_id == body.item_id)))
        if req:
            raise HTTPException(400, "This one is required by a rule, so it can't be blocked.")
    row = db.scalar(select(SuggestionPin).where(SuggestionPin.task_type_id == body.task_type_id,
                                                SuggestionPin.item_type == body.item_type,
                                                SuggestionPin.item_id == body.item_id))
    if body.mode == "clear":
        if row:
            db.delete(row)
    elif row:
        row.mode, row.by_id, row.at = body.mode, user.id, now()
    else:
        db.add(SuggestionPin(task_type_id=body.task_type_id, item_type=body.item_type, item_id=body.item_id,
                             mode=body.mode, by_id=user.id))
    audit(db, user.id, f"library.{body.mode}", body.item_type, body.item_id, request, task_type_id=body.task_type_id)
    db.commit()
    return {"ok": True}


@router.get("/suggestion-pins")
def list_pins(user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    names = {u.id: u.name for u in db.scalars(select(User))}
    out = []
    for p in db.scalars(select(SuggestionPin).order_by(SuggestionPin.at.desc())):
        it = db.get(Hazard if p.item_type == "hazard" else Control, p.item_id)
        tt = db.get(TaskType, p.task_type_id)
        out.append({"task_type_id": p.task_type_id, "task_type": tt.name if tt else None, "item_type": p.item_type,
                    "item_id": p.item_id, "name": (it.name if p.item_type == "hazard" else it.text) if it else "(deleted)",
                    "mode": p.mode, "by": names.get(p.by_id), "at": p.at.isoformat()})
    return out


# ---------------------------------------------------------------- admin review queue
@router.get("/admin/library-queue")
def library_queue(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    return learning.review_queue(db)


class ReviewIn(BaseModel):
    decision: str  # approve | reject | merge | retire
    text: str | None = None
    level: str | None = None
    merge_into: int | None = None


@router.post("/admin/library-queue/{kind}/{item_id}")
def review_item(kind: str, item_id: int, body: ReviewIn, request: Request, admin: User = Depends(require_admin),
                db: DbSession = Depends(get_db)):
    model = {"control": Control, "hazard": Hazard}.get(kind)
    if not model:
        raise HTTPException(404, "Unknown item type.")
    it = db.get(model, item_id)
    if not it:
        raise HTTPException(404, "Not found.")
    if body.decision == "retire":
        if it.status != "approved":
            raise HTTPException(400, "Only approved library items can be retired.")
        if getattr(it, "required", False):
            raise HTTPException(400, "This control is required by a rule, so it can't be retired.")
        it.status = "retired"
    elif it.status != "unchecked":
        raise HTTPException(404, "Nothing to review.")
    elif body.decision in ("approve", "reject"):
        it.status = "approved" if body.decision == "approve" else "rejected"
        if body.text and body.text.strip():
            if kind == "control":
                it.text = body.text.strip()[:300]
            else:
                it.name = body.text.strip()[:200]
        if body.level and kind == "control":
            if body.level not in LEVELS:
                raise HTTPException(400, "Unknown control level.")
            it.level = body.level
    elif body.decision == "merge":
        target = db.get(model, body.merge_into) if body.merge_into else None
        if not target or target.id == it.id or target.status != "approved":
            raise HTTPException(400, "Pick an approved library item to merge into.")
        if kind == "control" and target.hazard_id != it.hazard_id:
            raise HTTPException(400, "Merge into a control for the same hazard.")
        it.status, it.merged_into = "merged", target.id
        # future suggestions and evidence count against the library item; signed records keep their wording
        if kind == "control":
            db.execute(update(Take5Control).where(Take5Control.control_id == it.id).values(control_id=target.id))
        else:
            db.execute(update(Take5Hazard).where(Take5Hazard.hazard_id == it.id).values(hazard_id=target.id))
            for c in list(it.controls):
                if c.status in ("approved", "unchecked"):
                    c.hazard_id = target.id
    else:
        raise HTTPException(400, "Choose approve, reject, merge or retire.")
    audit(db, admin.id, f"library.{kind}_{body.decision}", kind, it.id, request, merge_into=body.merge_into,
          text=body.text)
    db.commit()
    return {"ok": True}


class LinkIn(BaseModel):
    task_type_id: int
    hazard_id: int
    decision: str  # add | remove


@router.post("/admin/library-links")
def library_link(body: LinkIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    """Make a habit a standard (add a hazard to a task type's suggestions), or retire a stale one."""
    row = db.scalar(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == body.task_type_id,
                                                 TaskTypeHazard.hazard_id == body.hazard_id))
    if body.decision == "add":
        h = db.get(Hazard, body.hazard_id)
        if not h or h.status != "approved" or not db.get(TaskType, body.task_type_id):
            raise HTTPException(400, "Only approved hazards can be added to a task type.")
        if not row:
            db.add(TaskTypeHazard(task_type_id=body.task_type_id, hazard_id=body.hazard_id))
    elif body.decision == "remove":
        if row and row.required:
            raise HTTPException(400, "This hazard is required by a rule for this task type.")
        if row:
            db.delete(row)
    else:
        raise HTTPException(400, "Choose add or remove.")
    audit(db, admin.id, f"library.link_{body.decision}", "task_type", body.task_type_id, request, hazard_id=body.hazard_id)
    db.commit()
    return {"ok": True}
