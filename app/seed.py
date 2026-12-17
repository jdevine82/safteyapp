"""Load the starter library. Safe to run more than once."""
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .models import Control, Hazard, TaskType, TaskTypeHazard
from .seed_data import CONSEQUENCE_CONTROLS, H, TASK_LICENCES, TASK_TYPES


def seed_library(db: DbSession) -> None:
    """Add starter entries that have never been added before. Entries already seeded once are left
    alone, so an admin's renames, retirements and edits in the library editor are not undone."""
    from .services.settings_store import get_setting, set_setting
    seeded: dict = dict(get_setting(db, "library_seeded") or {})  # "h:<seed name>" or "t:<seed name>" -> id
    hazards: dict[str, Hazard | None] = {}
    for key, (name, cat, hint, controls) in H.items():
        if f"h:{name}" in seeded:
            hazards[key] = db.get(Hazard, seeded[f"h:{name}"])
            continue
        h = db.scalar(select(Hazard).where(Hazard.name == name))
        if not h:
            h = Hazard(name=name, category=cat, hint=hint, status="approved")
            db.add(h)
            db.flush()
            for i, (text, level, flags) in enumerate(controls):
                db.add(Control(hazard_id=h.id, text=text, level=level, required="req" in flags,
                               photo_required="photo" in flags, sort=i, status="approved",
                               effect="consequence" if text in CONSEQUENCE_CONTROLS else "likelihood"))
        hazards[key] = h
        seeded[f"h:{name}"] = h.id
    for name, (keywords, high, roof, links) in TASK_TYPES.items():
        if f"t:{name}" in seeded:
            continue
        t = db.scalar(select(TaskType).where(TaskType.name == name))
        if not t:
            t = TaskType(name=name, keywords=keywords, high_risk=high, needs_roof_screens=roof)
            db.add(t)
            db.flush()
            for hkey, reason in links:
                if hazards.get(hkey) is None:
                    continue
                db.add(TaskTypeHazard(task_type_id=t.id, hazard_id=hazards[hkey].id,
                                      required=reason is not None, required_reason=reason))
        if not t.required_licences and TASK_LICENCES.get(name):
            t.required_licences = TASK_LICENCES[name]
        seeded[f"t:{name}"] = t.id
    set_setting(db, "library_seeded", seeded)
    db.commit()
