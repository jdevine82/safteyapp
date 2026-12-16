"""Equipment register (test and tag, inspections) and chemical and refrigerant register (SDS, stock)."""
import calendar
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DbSession

from ..audit import audit
from ..config import settings
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (Chemical, ChemicalMovement, CorrectiveAction, Equipment, EquipmentCheck, Job, StoredFile, User,
                      now)
from ..security import sign_file_link
from ..services.notify import notify
from ..services.settings_store import get_setting
from ..services.storage import save_bytes

router = APIRouter(tags=["registers"])


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, calendar.monthrange(d.year + y, m + 1)[1]))


# ---------------------------------------------------------------- documents (SDS PDFs)
@router.post("/api/uploads/document")
async def upload_document(file: UploadFile = File(...), user: User = Depends(require_role("supervisor")),
                          db: DbSession = Depends(get_db)):
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File is over {settings.max_upload_mb} MB.")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "Upload the safety data sheet as a PDF.")
    f = save_bytes(db, data, kind="document", mime="application/pdf", ext=".pdf", user_id=user.id)
    db.commit()
    return {"id": f.id}


# ---------------------------------------------------------------- equipment
def eq_state(e: Equipment, soon_days: int) -> str:
    if e.status != "in_service":
        return e.status
    t = date.today()
    if e.expires_on and e.expires_on < t:
        return "expired"
    if e.next_due and e.next_due < t:
        return "overdue"
    if e.next_due and (e.next_due - t).days <= soon_days:
        return "due_soon"
    if not e.next_due:
        return "not_checked"
    return "ok"


def eq_json(db: DbSession, e: Equipment, full: bool = False) -> dict:
    kinds = get_setting(db, "equipment_kinds")
    holder = db.get(User, e.assigned_to) if e.assigned_to else None
    d = {"id": e.id, "name": e.name, "kind": e.kind, "kind_label": kinds.get(e.kind, {}).get("label", e.kind),
         "check": kinds.get(e.kind, {}).get("check", "inspection"), "asset_tag": e.asset_tag, "serial": e.serial,
         "make_model": e.make_model, "assigned_to": e.assigned_to, "holder": holder.name if holder else None,
         "location": e.location, "interval_months": e.interval_months,
         "next_due": e.next_due.isoformat() if e.next_due else None,
         "expires_on": e.expires_on.isoformat() if e.expires_on else None, "status": e.status, "notes": e.notes,
         "state": eq_state(e, get_setting(db, "equipment_due_soon_days"))}
    if full:
        d["checks"] = [{"id": c.id, "kind": c.kind, "checked_on": c.checked_on.isoformat(), "result": c.result,
                        "tester": c.tester, "tester_licence": c.tester_licence, "tag_colour": c.tag_colour,
                        "next_due": c.next_due.isoformat() if c.next_due else None, "notes": c.notes,
                        "photo": sign_file_link(c.photo_file_id) if c.photo_file_id else None}
                       for c in db.scalars(select(EquipmentCheck).where(EquipmentCheck.equipment_id == e.id)
                                           .order_by(EquipmentCheck.checked_on.desc(), EquipmentCheck.id.desc()))]
    return d


@router.get("/api/equipment/kinds")
def equipment_kinds(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return [{"key": k, **v} for k, v in get_setting(db, "equipment_kinds").items()]


@router.get("/api/equipment")
def list_equipment(q: str | None = None, filter: str = "all", user: User = Depends(current_user),
                   db: DbSession = Depends(get_db)):
    """Everyone can see the register (so a worker can check a tag); filter: all | attention | mine | retired."""
    query = select(Equipment).order_by(Equipment.next_due.asc().nulls_first(), Equipment.name)
    if filter != "retired":
        query = query.where(Equipment.status != "retired")
    else:
        query = query.where(Equipment.status == "retired")
    if filter == "mine":
        query = query.where(Equipment.assigned_to == user.id)
    if q:
        like = f"%{q}%"
        query = query.where(or_(Equipment.name.ilike(like), Equipment.asset_tag.ilike(like),
                                Equipment.serial.ilike(like), Equipment.location.ilike(like)))
    items = [eq_json(db, e) for e in db.scalars(query.limit(500))]
    if filter == "attention":
        items = [i for i in items if i["state"] in ("overdue", "due_soon", "expired", "out_of_service", "not_checked")]
    return items


class EquipmentIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    kind: str
    asset_tag: str | None = Field(None, max_length=60)
    serial: str | None = Field(None, max_length=80)
    make_model: str | None = Field(None, max_length=160)
    assigned_to: int | None = None
    location: str | None = Field(None, max_length=160)
    interval_months: int | None = None
    next_due: date | None = None
    expires_on: date | None = None
    notes: str | None = None


def _apply_eq(db: DbSession, e: Equipment, body: EquipmentIn) -> None:
    kinds = get_setting(db, "equipment_kinds")
    if body.kind not in kinds:
        raise HTTPException(400, "Choose the kind of equipment.")
    tag = (body.asset_tag or "").strip() or None
    if tag and db.scalar(select(Equipment.id).where(Equipment.asset_tag == tag, Equipment.id != (e.id or 0))):
        raise HTTPException(400, f"Asset tag {tag} is already used.")
    e.name, e.kind, e.asset_tag = body.name.strip(), body.kind, tag
    e.serial, e.make_model, e.location, e.notes = body.serial, body.make_model, body.location, body.notes
    e.assigned_to = body.assigned_to
    e.interval_months = max(1, min(60, body.interval_months or kinds[body.kind]["months"]))
    e.expires_on = body.expires_on
    if body.next_due is not None:
        e.next_due = body.next_due


@router.post("/api/equipment")
def add_equipment(body: EquipmentIn, request: Request, user: User = Depends(require_role("supervisor")),
                  db: DbSession = Depends(get_db)):
    e = Equipment()
    _apply_eq(db, e, body)
    db.add(e)
    db.flush()
    audit(db, user.id, "equipment.added", "equipment", e.id, request, name=e.name, tag=e.asset_tag)
    db.commit()
    return eq_json(db, e, full=True)


@router.get("/api/equipment/{eq_id}")
def get_equipment(eq_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    e = db.get(Equipment, eq_id)
    if not e:
        raise HTTPException(404, "Not found.")
    return eq_json(db, e, full=True)


@router.put("/api/equipment/{eq_id}")
def edit_equipment(eq_id: int, body: EquipmentIn, request: Request, user: User = Depends(require_role("supervisor")),
                   db: DbSession = Depends(get_db)):
    e = db.get(Equipment, eq_id)
    if not e:
        raise HTTPException(404, "Not found.")
    _apply_eq(db, e, body)
    audit(db, user.id, "equipment.updated", "equipment", e.id, request, changes=body.model_dump(mode="json"))
    db.commit()
    return eq_json(db, e, full=True)


class StatusIn(BaseModel):
    status: str
    note: str | None = None


@router.post("/api/equipment/{eq_id}/status")
def set_status(eq_id: int, body: StatusIn, request: Request, user: User = Depends(current_user),
               db: DbSession = Depends(get_db)):
    """Anyone can take faulty gear out of service; only supervisors put it back or retire it."""
    e = db.get(Equipment, eq_id)
    if not e:
        raise HTTPException(404, "Not found.")
    if body.status not in ("in_service", "out_of_service", "retired"):
        raise HTTPException(400, "Unknown status.")
    if body.status != "out_of_service" and user.role not in ("supervisor", "admin"):
        raise HTTPException(403, "Only a supervisor can put equipment back in service or retire it.")
    if body.status == "out_of_service" and not (body.note or "").strip():
        raise HTTPException(400, "Say what is wrong with it.")
    was = e.status
    e.status = body.status
    if body.note:
        e.notes = ((e.notes or "") + f"\n{now():%d %b %Y} {user.name}: {body.note.strip()}").strip()
    audit(db, user.id, "equipment.status", "equipment", e.id, request, before=was, after=e.status, note=body.note)
    if body.status == "out_of_service":
        supers = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
        notify(db, supers, f"Out of service: {e.name}" + (f" ({e.asset_tag})" if e.asset_tag else ""),
               f"{user.name}: {body.note.strip()}", url=f"/#/equipment/{e.id}")
    db.commit()
    return eq_json(db, e, full=True)


class CheckIn_(BaseModel):
    kind: str = "test_tag"
    checked_on: date
    result: str
    tester: str = Field(min_length=2, max_length=120)
    tester_licence: str | None = None
    tag_colour: str | None = None
    next_due: date | None = None
    notes: str | None = None
    photo_id: str | None = None


@router.post("/api/equipment/{eq_id}/checks")
def record_check(eq_id: int, body: CheckIn_, request: Request, user: User = Depends(require_role("supervisor")),
                 db: DbSession = Depends(get_db)):
    e = db.get(Equipment, eq_id)
    if not e:
        raise HTTPException(404, "Not found.")
    if body.result not in ("pass", "fail"):
        raise HTTPException(400, "Choose pass or fail.")
    if body.kind not in ("test_tag", "inspection"):
        raise HTTPException(400, "Unknown check type.")
    if body.checked_on > date.today():
        raise HTTPException(400, "The check date can't be in the future.")
    if body.photo_id:
        f = db.get(StoredFile, body.photo_id)
        if not f or f.uploaded_by != user.id:
            raise HTTPException(400, "The photo hasn't finished uploading.")
    nd = body.next_due or (add_months(body.checked_on, e.interval_months) if body.result == "pass" else None)
    c = EquipmentCheck(equipment_id=e.id, kind=body.kind, checked_on=body.checked_on, result=body.result,
                       tester=body.tester.strip(), tester_licence=body.tester_licence, tag_colour=body.tag_colour,
                       next_due=nd, notes=body.notes, photo_file_id=body.photo_id, user_id=user.id)
    db.add(c)
    if body.result == "pass":
        e.next_due = nd
        if e.status == "out_of_service":
            e.status = "in_service"
    else:
        e.status = "out_of_service"
        db.add(CorrectiveAction(title=f"Repair or replace {e.name}" + (f" ({e.asset_tag})" if e.asset_tag else ""),
                                detail=f"Failed {body.kind.replace('_', ' ')} on {body.checked_on:%d %b %Y}: {body.notes or ''}",
                                owner_id=user.id, due_date=date.today() + timedelta(days=7), source_type="equipment",
                                source_id=str(e.id), created_by=user.id))
    e.reminded_for = None
    audit(db, user.id, "equipment.checked", "equipment", e.id, request, result=body.result, kind=body.kind,
          next_due=str(nd) if nd else None)
    db.commit()
    return eq_json(db, e, full=True)


def remind_equipment(db: DbSession) -> None:
    """Daily: tell supervisors about equipment overdue or due soon (once per due date)."""
    soon = get_setting(db, "equipment_due_soon_days")
    due = [e for e in db.scalars(select(Equipment).where(Equipment.status == "in_service", Equipment.next_due.is_not(None),
                                                         Equipment.next_due <= date.today() + timedelta(days=soon)))
           if e.reminded_for != e.next_due]
    if not due:
        return
    supers = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
    over = [e for e in due if e.next_due < date.today()]
    notify(db, supers, f"Equipment checks: {len(over)} overdue, {len(due) - len(over)} due soon",
           ", ".join(f"{e.name}{' (' + e.asset_tag + ')' if e.asset_tag else ''}" for e in due)[:300],
           url="/#/equipment?filter=attention")
    for e in due:
        holder = db.get(User, e.assigned_to) if e.assigned_to else None
        if holder:
            notify(db, [holder], f"{e.name} is due for its check", f"Due {e.next_due:%-d %b %Y}", url=f"/#/equipment/{e.id}")
        e.reminded_for = e.next_due


# ---------------------------------------------------------------- chemicals and refrigerants
def chem_json(db: DbSession, c: Chemical, full: bool = False) -> dict:
    max_age = get_setting(db, "sds_max_age_years")
    old = bool(c.sds_issued_on and (date.today() - c.sds_issued_on).days > 365 * max_age)
    d = {"id": c.id, "name": c.name, "kind": c.kind, "manufacturer": c.manufacturer, "hazards": c.hazards,
         "handling": c.handling, "first_aid": c.first_aid, "unit": c.unit, "quantity": round(c.quantity, 3),
         "location": c.location, "active": c.active,
         "sds": sign_file_link(c.sds_file_id, ttl_seconds=3600) if c.sds_file_id else None,
         "sds_issued_on": c.sds_issued_on.isoformat() if c.sds_issued_on else None,
         "sds_problem": "No safety data sheet" if not c.sds_file_id else
         (f"SDS is more than {max_age} years old; get the current one" if old else None)}
    if full:
        names = {u.id: u.name for u in db.scalars(select(User))}
        d["movements"] = [{"change": m.change, "reason": m.reason, "note": m.note, "at": m.at.isoformat(),
                           "by": names.get(m.user_id), "job": db.get(Job, m.job_id).title if m.job_id else None}
                          for m in db.scalars(select(ChemicalMovement).where(ChemicalMovement.chemical_id == c.id)
                                              .order_by(ChemicalMovement.at.desc()).limit(100))]
    return d


@router.get("/api/chemicals")
def list_chemicals(q: str | None = None, include_inactive: bool = False, user: User = Depends(current_user),
                   db: DbSession = Depends(get_db)):
    query = select(Chemical).order_by(Chemical.kind, Chemical.name)
    if not include_inactive:
        query = query.where(Chemical.active.is_(True))
    if q:
        like = f"%{q}%"
        query = query.where(or_(Chemical.name.ilike(like), Chemical.manufacturer.ilike(like)))
    return [chem_json(db, c) for c in db.scalars(query)]


class ChemicalIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    kind: str = "chemical"
    manufacturer: str | None = None
    hazards: str | None = None
    handling: str | None = None
    first_aid: str | None = None
    sds_file_id: str | None = None
    sds_issued_on: date | None = None
    unit: str = "kg"
    location: str | None = None
    active: bool = True


def _apply_chem(db: DbSession, c: Chemical, body: ChemicalIn, user: User) -> None:
    if body.kind not in ("refrigerant", "chemical", "gas"):
        raise HTTPException(400, "Choose refrigerant, chemical or gas.")
    if body.sds_file_id and body.sds_file_id != c.sds_file_id:
        f = db.get(StoredFile, body.sds_file_id)
        if not f or f.uploaded_by != user.id or f.mime != "application/pdf":
            raise HTTPException(400, "The SDS hasn't finished uploading.")
        c.sds_file_id = f.id
    for k in ("name", "kind", "manufacturer", "hazards", "handling", "first_aid", "sds_issued_on", "unit",
              "location", "active"):
        setattr(c, k, getattr(body, k))
    c.name = c.name.strip()


@router.post("/api/chemicals")
def add_chemical(body: ChemicalIn, request: Request, user: User = Depends(require_role("supervisor")),
                 db: DbSession = Depends(get_db)):
    c = Chemical()
    _apply_chem(db, c, body, user)
    db.add(c)
    db.flush()
    audit(db, user.id, "chemical.added", "chemical", c.id, request, name=c.name)
    db.commit()
    return chem_json(db, c, full=True)


@router.get("/api/chemicals/{chem_id}")
def get_chemical(chem_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    c = db.get(Chemical, chem_id)
    if not c:
        raise HTTPException(404, "Not found.")
    return chem_json(db, c, full=True)


@router.put("/api/chemicals/{chem_id}")
def edit_chemical(chem_id: int, body: ChemicalIn, request: Request, user: User = Depends(require_role("supervisor")),
                  db: DbSession = Depends(get_db)):
    c = db.get(Chemical, chem_id)
    if not c:
        raise HTTPException(404, "Not found.")
    _apply_chem(db, c, body, user)
    audit(db, user.id, "chemical.updated", "chemical", c.id, request, changes=body.model_dump(mode="json"))
    db.commit()
    return chem_json(db, c, full=True)


class MovementIn(BaseModel):
    change: float
    reason: str
    job_id: int | None = None
    note: str | None = None


@router.post("/api/chemicals/{chem_id}/movements")
def add_movement(chem_id: int, body: MovementIn, request: Request, user: User = Depends(current_user),
                 db: DbSession = Depends(get_db)):
    """Any staff member can log refrigerant or chemical used, recovered or bought."""
    c = db.get(Chemical, chem_id)
    if not c:
        raise HTTPException(404, "Not found.")
    if body.reason not in ("purchased", "used", "recovered", "returned", "stocktake"):
        raise HTTPException(400, "Choose why the amount changed.")
    if body.change == 0 and body.reason != "stocktake":
        raise HTTPException(400, "Enter the amount.")
    change = body.change
    if body.reason == "stocktake":
        change = body.change - c.quantity  # stocktake enters the counted total
    elif body.reason == "used":
        change = -abs(body.change)
    elif body.reason in ("purchased", "recovered", "returned"):
        change = abs(body.change)
    if body.job_id and not db.get(Job, body.job_id):
        raise HTTPException(400, "Unknown job.")
    db.add(ChemicalMovement(chemical_id=c.id, change=change, reason=body.reason, job_id=body.job_id, note=body.note,
                            user_id=user.id))
    c.quantity = round(c.quantity + change, 3)
    audit(db, user.id, "chemical.movement", "chemical", c.id, request, change=change, reason=body.reason, job=body.job_id)
    db.commit()
    return chem_json(db, c, full=True)
