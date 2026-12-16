"""Hazard library snapshot (also cached on the phone for the offline Take 5)."""
import hashlib
import json

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.orm import Session as DbSession

from ..db import get_db
from ..deps import current_user
from ..models import Control, Hazard, TaskType, TaskTypeHazard, User
from ..services.learning import GONE, pins, usage_by_task_type

router = APIRouter(prefix="/api/library", tags=["library"])
LEVEL_ORDER = ["eliminate", "substitute", "isolate", "engineer", "administrative", "ppe"]


def build_library(db: DbSession, user: User) -> dict:
    """Hazards and controls, and for each task type its suggestions in order: required by rules,
    pinned by a supervisor, then approved entries ranked by how often and how recently similar
    jobs used them. Blocked items are left out. Unchecked items are only shown to whoever added them."""
    visible = or_(Hazard.status == "approved", Hazard.added_by == user.id)
    hazards = db.scalars(select(Hazard).where(visible, Hazard.status.notin_(GONE)).order_by(Hazard.name)).all()
    ctl_visible = or_(Control.status == "approved", Control.added_by == user.id)
    use = usage_by_task_type(db)
    pin = pins(db)

    from ..models import Sog, SogVersion
    hz_sogs: dict = {}
    for sg, sv in db.execute(select(Sog, SogVersion).join(SogVersion, SogVersion.id == Sog.current_version_id)
                             .where(Sog.archived.is_(False))).all():
        for hid in sv.hazard_ids or []:
            hz_sogs.setdefault(hid, []).append({"id": sg.id, "title": sg.title})
    out_h = []
    approved_ids = set()
    for h in hazards:
        if h.status == "approved":
            approved_ids.add(h.id)
        ctls = [c for c in db.scalars(select(Control).where(Control.hazard_id == h.id, ctl_visible,
                                                            Control.status.notin_(GONE)))]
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
        u = use.get(t.id, {"total": 0, "hz_used": {}, "ctl_used": {}, "hz_score": {}, "ctl_score": {}})
        p = pin[t.id] if t.id in pin else {"hazard": {}, "control": {}}
        items = [{"hazard_id": l.hazard_id, "required": l.required, "reason": l.required_reason, "learned": False}
                 for l in links]
        linked = {l.hazard_id for l in links}
        # learned: approved hazards that workers keep adding for this task type
        for hid, n in u["hz_used"].items():
            if hid not in linked and hid in approved_ids and n >= 2:
                items.append({"hazard_id": hid, "required": False, "reason": None, "learned": True})
        out_items = []
        for it in items:
            mode = p["hazard"].get(it["hazard_id"])
            if mode == "block" and not it["required"]:
                continue
            out_items.append({**it, "pinned": mode == "pin", "used": u["hz_used"].get(it["hazard_id"], 0),
                              "score": round(u["hz_score"].get(it["hazard_id"], 0.0), 3)})
        out_items.sort(key=lambda x: (not x["required"], not x["pinned"], -x["score"]))
        out_t.append({"id": t.id, "name": t.name, "keywords": t.keywords, "high_risk": t.high_risk,
                      "needs_roof_screens": t.needs_roof_screens, "jobs_count": u["total"],
                      "required_licences": t.required_licences or [], "hazards": out_items,
                      "control_use": {str(cid): n for cid, n in u["ctl_used"].items()},
                      "control_score": {str(cid): round(v, 3) for cid, v in u["ctl_score"].items()},
                      "control_pins": {str(cid): m for cid, m in p["control"].items()},
                      "hazard_blocks": [hid for hid, m in p["hazard"].items() if m == "block"]})
    data = {"task_types": out_t, "hazards": out_h}
    data["version"] = hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]
    return data


@router.get("")
def library(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return build_library(db, user)
