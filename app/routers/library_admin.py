"""Admin library editor: add, edit and retire task types, hazards, controls and task-hazard links.

Nothing is hard-deleted: past Take 5s and SWMS store the wording they were signed with, and a
retired hazard or control (or an inactive task) just stops appearing in new suggestions."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..audit import audit
from ..db import get_db
from ..deps import require_admin
from ..models import Control, Hazard, Sog, TaskType, TaskTypeHazard, User
from ..services.settings_store import get_setting
from .library import LEVEL_ORDER

router = APIRouter(prefix="/api/admin/library-editor", tags=["library-editor"])
EFFECTS = ["likelihood", "consequence", "none"]
EDITABLE = ("approved", "retired")  # statuses the editor shows; unchecked items live in the review queue


def _task(t: TaskType, links: list[TaskTypeHazard]) -> dict:
    return {"id": t.id, "name": t.name, "keywords": t.keywords or [], "high_risk": t.high_risk,
            "needs_roof_screens": t.needs_roof_screens, "active": t.active,
            "required_licences": t.required_licences or [],
            "hazards": [{"hazard_id": l.hazard_id, "required": l.required, "reason": l.required_reason} for l in links]}


def _control(c: Control) -> dict:
    return {"id": c.id, "text": c.text, "level": c.level, "required": c.required, "photo_required": c.photo_required,
            "effect": c.effect, "sog_id": c.sog_id, "status": c.status, "sort": c.sort}


def _hazard(db: DbSession, h: Hazard) -> dict:
    ctls = db.scalars(select(Control).where(Control.hazard_id == h.id, Control.status.in_(EDITABLE))
                      .order_by(Control.sort, Control.id)).all()
    return {"id": h.id, "name": h.name, "category": h.category, "hint": h.hint, "status": h.status,
            "controls": [_control(c) for c in ctls]}


@router.get("")
def editor(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    links: dict[int, list] = {}
    for l in db.scalars(select(TaskTypeHazard).order_by(TaskTypeHazard.id)):
        links.setdefault(l.task_type_id, []).append(l)
    hazards = db.scalars(select(Hazard).where(Hazard.status.in_(EDITABLE)).order_by(Hazard.name)).all()
    cats = sorted({h.category for h in hazards if h.category})
    kinds = get_setting(db, "licence_kinds") or {}
    return {
        "task_types": [_task(t, links.get(t.id, [])) for t in db.scalars(select(TaskType).order_by(TaskType.name))],
        "hazards": [_hazard(db, h) for h in hazards],
        "categories": cats, "levels": LEVEL_ORDER, "effects": EFFECTS,
        "licence_kinds": [{"key": k, "label": v.get("label", k)} for k, v in kinds.items()],
        "sogs": [{"id": s.id, "title": f"{s.number} {s.title}"}
                 for s in db.scalars(select(Sog).where(Sog.archived.is_(False)).order_by(Sog.number))],
    }


# ---------------------------------------------------------------- task types
class TaskIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    keywords: list[str] = []
    high_risk: bool = False
    needs_roof_screens: bool = False
    required_licences: list[str] = []
    active: bool = True


def _check_task(db: DbSession, body: TaskIn, tid: int | None) -> None:
    name = body.name.strip()
    other = db.scalar(select(TaskType).where(func.lower(TaskType.name) == name.lower()))
    if other and other.id != tid:
        raise HTTPException(400, "There is already a task with that name.")
    kinds = get_setting(db, "licence_kinds") or {}
    bad = [k for k in body.required_licences if k not in kinds]
    if bad:
        raise HTTPException(400, f"Unknown licence: {bad[0]}")


def _apply_task(t: TaskType, body: TaskIn) -> None:
    t.name = body.name.strip()
    t.keywords = [k.strip().lower() for k in body.keywords if k.strip()][:40]
    t.high_risk, t.needs_roof_screens, t.active = body.high_risk, body.needs_roof_screens, body.active
    t.required_licences = list(dict.fromkeys(body.required_licences))


@router.post("/task-types")
def add_task(body: TaskIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    _check_task(db, body, None)
    t = TaskType()
    _apply_task(t, body)
    db.add(t)
    db.flush()
    audit(db, admin.id, "library.task_added", "task_type", t.id, request, name=t.name)
    db.commit()
    return _task(t, [])


@router.put("/task-types/{tid}")
def edit_task(tid: int, body: TaskIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    t = db.get(TaskType, tid)
    if not t:
        raise HTTPException(404, "Task not found.")
    _check_task(db, body, tid)
    before = _task(t, [])
    _apply_task(t, body)
    after = _task(t, [])
    audit(db, admin.id, "library.task_edited", "task_type", t.id, request,
          changed={k: [before[k], after[k]] for k in after if before[k] != after[k]})
    db.commit()
    return _task(t, db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == t.id)
                               .order_by(TaskTypeHazard.id)).all())


class LinkIn(BaseModel):
    hazard_id: int
    required: bool = False
    reason: str | None = Field(default=None, max_length=200)


@router.put("/task-types/{tid}/hazards")
def set_links(tid: int, body: list[LinkIn], request: Request, admin: User = Depends(require_admin),
              db: DbSession = Depends(get_db)):
    """Replace the hazards that go with a task (in this order). Required ones are always added to its Take 5."""
    t = db.get(TaskType, tid)
    if not t:
        raise HTTPException(404, "Task not found.")
    ids = [l.hazard_id for l in body]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "A hazard is listed twice.")
    found = set(db.scalars(select(Hazard.id).where(Hazard.id.in_(ids), Hazard.status == "approved"))) if ids else set()
    if set(ids) - found:
        raise HTTPException(400, "Only approved hazards can be linked to a task.")
    for l in body:
        if l.required and not (l.reason or "").strip():
            raise HTTPException(400, "Say why a required hazard is required (it's shown to the worker).")
    old = db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == tid)).all()
    before = sorted((o.hazard_id, o.required) for o in old)
    for o in old:
        db.delete(o)
    db.flush()
    links = []
    for l in body:
        x = TaskTypeHazard(task_type_id=tid, hazard_id=l.hazard_id, required=l.required,
                           required_reason=((l.reason or "").strip() or None) if l.required else None)
        db.add(x)
        links.append(x)
    db.flush()
    audit(db, admin.id, "library.task_links_set", "task_type", tid, request,
          before=before, after=sorted((l.hazard_id, l.required) for l in body))
    db.commit()
    return _task(t, links)


# ---------------------------------------------------------------- hazards
class HazardIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    category: str = Field(default="other", max_length=60)
    hint: str | None = Field(default=None, max_length=300)
    status: str = "approved"


def _check_hazard(db: DbSession, body: HazardIn, hid: int | None) -> None:
    if body.status not in EDITABLE:
        raise HTTPException(400, "Status must be approved or retired.")
    other = db.scalar(select(Hazard).where(func.lower(Hazard.name) == body.name.strip().lower(),
                                           Hazard.status.in_(EDITABLE + ("unchecked",))))
    if other and other.id != hid:
        raise HTTPException(400, "There is already a hazard with that name.")


@router.post("/hazards")
def add_hazard(body: HazardIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    _check_hazard(db, body, None)
    h = Hazard(name=body.name.strip(), category=(body.category.strip().lower() or "other"),
               hint=(body.hint or "").strip() or None, status=body.status, added_by=admin.id, source="library")
    db.add(h)
    db.flush()
    audit(db, admin.id, "library.hazard_added", "hazard", h.id, request, name=h.name)
    db.commit()
    return _hazard(db, h)


@router.put("/hazards/{hid}")
def edit_hazard(hid: int, body: HazardIn, request: Request, admin: User = Depends(require_admin),
                db: DbSession = Depends(get_db)):
    h = db.get(Hazard, hid)
    if not h or h.status not in EDITABLE:
        raise HTTPException(404, "Hazard not found.")
    _check_hazard(db, body, hid)
    before = {"name": h.name, "category": h.category, "hint": h.hint, "status": h.status}
    h.name, h.category = body.name.strip(), body.category.strip().lower() or "other"
    h.hint, h.status = (body.hint or "").strip() or None, body.status
    after = {"name": h.name, "category": h.category, "hint": h.hint, "status": h.status}
    action = "library.hazard_retired" if before["status"] == "approved" and h.status == "retired" else \
        "library.hazard_restored" if before["status"] == "retired" and h.status == "approved" else "library.hazard_edited"
    audit(db, admin.id, action, "hazard", h.id, request,
          changed={k: [before[k], after[k]] for k in after if before[k] != after[k]})
    db.commit()
    return _hazard(db, h)


# ---------------------------------------------------------------- controls
class ControlIn(BaseModel):
    text: str = Field(min_length=2, max_length=300)
    level: str = "administrative"
    required: bool = False
    photo_required: bool = False
    effect: str = "likelihood"
    sog_id: int | None = None
    status: str = "approved"


def _check_control(db: DbSession, body: ControlIn) -> None:
    if body.level not in LEVEL_ORDER:
        raise HTTPException(400, "Unknown control level.")
    if body.effect not in EFFECTS:
        raise HTTPException(400, "Unknown effect.")
    if body.status not in EDITABLE:
        raise HTTPException(400, "Status must be approved or retired.")
    if body.sog_id is not None and not db.get(Sog, body.sog_id):
        raise HTTPException(400, "Unknown SOG.")


@router.post("/hazards/{hid}/controls")
def add_control(hid: int, body: ControlIn, request: Request, admin: User = Depends(require_admin),
                db: DbSession = Depends(get_db)):
    h = db.get(Hazard, hid)
    if not h or h.status not in EDITABLE:
        raise HTTPException(404, "Hazard not found.")
    _check_control(db, body)
    last = db.scalar(select(func.max(Control.sort)).where(Control.hazard_id == hid))
    c = Control(hazard_id=hid, text=body.text.strip(), level=body.level, required=body.required,
                photo_required=body.photo_required, effect=body.effect, sog_id=body.sog_id, status=body.status,
                added_by=admin.id, source="library", sort=(last or 0) + 1)
    db.add(c)
    db.flush()
    audit(db, admin.id, "library.control_added", "control", c.id, request, hazard_id=hid, text=c.text)
    db.commit()
    return _hazard(db, h)


@router.put("/controls/{cid}")
def edit_control(cid: int, body: ControlIn, request: Request, admin: User = Depends(require_admin),
                 db: DbSession = Depends(get_db)):
    c = db.get(Control, cid)
    if not c or c.status not in EDITABLE:
        raise HTTPException(404, "Control not found.")
    _check_control(db, body)
    before = _control(c)
    c.text, c.level, c.required, c.photo_required = body.text.strip(), body.level, body.required, body.photo_required
    c.effect, c.sog_id, c.status = body.effect, body.sog_id, body.status
    after = _control(c)
    audit(db, admin.id, "library.control_edited", "control", c.id, request,
          changed={k: [before[k], after[k]] for k in after if before[k] != after[k]})
    db.commit()
    return _hazard(db, db.get(Hazard, c.hazard_id))


@router.put("/hazards/{hid}/control-order")
def order_controls(hid: int, body: list[int], request: Request, admin: User = Depends(require_admin),
                   db: DbSession = Depends(get_db)):
    h = db.get(Hazard, hid)
    if not h:
        raise HTTPException(404, "Hazard not found.")
    ctls = {c.id: c for c in db.scalars(select(Control).where(Control.hazard_id == hid))}
    if set(body) - ctls.keys():
        raise HTTPException(400, "That control isn't on this hazard.")
    for i, cid in enumerate(body):
        ctls[cid].sort = i
    audit(db, admin.id, "library.controls_reordered", "hazard", hid, request, order=body)
    db.commit()
    return _hazard(db, h)
