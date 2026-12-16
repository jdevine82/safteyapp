"""Hazard library snapshot (also cached on the phone for the offline Take 5)."""
import hashlib
import json

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession

from ..db import get_db
from ..deps import current_user
from ..models import Control, Hazard, Take5, Take5Control, Take5Hazard, TaskType, TaskTypeHazard, User

router = APIRouter(prefix="/api/library", tags=["library"])
LEVEL_ORDER = ["eliminate", "substitute", "isolate", "engineer", "administrative", "ppe"]


def build_library(db: DbSession, user: User) -> dict:
    visible = or_(Hazard.status == "approved", Hazard.added_by == user.id)
    hazards = db.scalars(select(Hazard).where(visible, Hazard.status != "rejected").order_by(Hazard.name)).all()
    ctl_visible = or_(Control.status == "approved", Control.added_by == user.id)

    # usage evidence: for each task type, how many Take 5s used each hazard / control
    t5_per_type = dict(db.execute(select(Take5.task_type_id, func.count()).group_by(Take5.task_type_id)).all())
    hz_use = {(tt, hid): n for tt, hid, n in db.execute(
        select(Take5.task_type_id, Take5Hazard.hazard_id, func.count(func.distinct(Take5.id)))
        .join(Take5Hazard, Take5Hazard.take5_id == Take5.id).where(Take5Hazard.hazard_id.is_not(None))
        .group_by(Take5.task_type_id, Take5Hazard.hazard_id)).all()}
    ctl_use = {(tt, cid): n for tt, cid, n in db.execute(
        select(Take5.task_type_id, Take5Control.control_id, func.count(func.distinct(Take5.id)))
        .join(Take5Hazard, Take5Hazard.take5_id == Take5.id)
        .join(Take5Control, Take5Control.take5_hazard_id == Take5Hazard.id)
        .where(Take5Control.control_id.is_not(None))
        .group_by(Take5.task_type_id, Take5Control.control_id)).all()}

    from ..models import Sog, SogVersion
    hz_sogs: dict = {}
    for sg, sv in db.execute(select(Sog, SogVersion).join(SogVersion, SogVersion.id == Sog.current_version_id)
                             .where(Sog.archived.is_(False))).all():
        for hid in sv.hazard_ids or []:
            hz_sogs.setdefault(hid, []).append({"id": sg.id, "title": sg.title})
    out_h = []
    for h in hazards:
        ctls = [c for c in db.scalars(select(Control).where(Control.hazard_id == h.id, ctl_visible,
                                                            Control.status != "rejected"))]
        ctls.sort(key=lambda c: (LEVEL_ORDER.index(c.level) if c.level in LEVEL_ORDER else 9, c.sort))
        out_h.append({"id": h.id, "name": h.name, "category": h.category, "hint": h.hint, "sogs": hz_sogs.get(h.id, []),
                      "unchecked": h.status != "approved",
                      "controls": [{"id": c.id, "text": c.text, "level": c.level, "required": c.required,
                                    "photo_required": c.photo_required, "effect": c.effect, "sog_id": c.sog_id,
                                    "unchecked": c.status != "approved"}
                                   for c in ctls]})
    out_t = []
    for t in db.scalars(select(TaskType).where(TaskType.active.is_(True)).order_by(TaskType.name)):
        links = db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == t.id)
                           .order_by(TaskTypeHazard.id)).all()
        total = t5_per_type.get(t.id, 0)
        out_t.append({"id": t.id, "name": t.name, "keywords": t.keywords, "high_risk": t.high_risk,
                      "needs_roof_screens": t.needs_roof_screens, "jobs_count": total,
                      "required_licences": t.required_licences or [],
                      "hazards": [{"hazard_id": l.hazard_id, "required": l.required, "reason": l.required_reason,
                                   "used": hz_use.get((t.id, l.hazard_id), 0)} for l in links],
                      "control_use": {str(cid): n for (tt, cid), n in ctl_use.items() if tt == t.id}})
    data = {"task_types": out_t, "hazards": out_h}
    data["version"] = hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]
    return data


@router.get("")
def library(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return build_library(db, user)
