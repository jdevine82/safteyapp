"""Keyword matching for the home-screen task box, plus phrases learned from past use. AI comes after this."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..models import Job, TaskType
from ..seed_data import EMERGENCY_WORDS

_word = re.compile(r"[a-z0-9]+")


def words(text: str) -> list[str]:
    return _word.findall((text or "").lower())


def is_emergency(text: str) -> bool:
    w = set(words(text))
    return any(e in w or (" " in e and e in (text or "").lower()) for e in EMERGENCY_WORDS)


def match_task_types(db: DbSession, text: str, limit: int = 3) -> list[tuple[TaskType, float]]:
    from .learning import phrase_scores
    learned = phrase_scores(db, text)
    low = " " + " ".join(words(text)) + " "
    scored = []
    for t in db.scalars(select(TaskType).where(TaskType.active.is_(True))):
        score = learned.get(t.id, 0.0)
        for kw in t.keywords or []:
            k = " " + " ".join(words(kw)) + " "
            if k.strip() and k in low:
                score += 2 + len(k.split())  # longer phrases count more
        name_words = set(words(t.name)) - {"and", "system", "installation", "like", "for"}
        score += sum(1 for w in name_words if f" {w} " in low)
        if score:
            scored.append((t, score))
    scored.sort(key=lambda x: -x[1])
    return scored[:limit]


def match_jobs(text: str, jobs: list[Job]) -> list[Job]:
    """Find jobs whose street address, number or title appears in the text."""
    said = set(words(text))
    hits = []
    for j in jobs:
        street_part = (j.address or "").split(",")[0]
        names = [w for w in words(street_part) if len(w) > 2 and not w.isdigit()
                 and w not in {"street", "road", "avenue", "drive", "lane", "place", "court", "highway"}]
        if names and names[0] in said:
            hits.append(j)
        elif j.job_number and j.job_number.lower() in said:
            hits.append(j)
    return hits


def needs(task: TaskType | None, has_swms: bool = False) -> dict:
    """Coded rules for what a job needs (spec: Which forms a job needs)."""
    out = {"take5": True, "swms_required": False, "reasons": []}
    if task and task.high_risk:
        out["swms_required"] = True
        out["reasons"].append(f"{task.name} is high-risk construction work, so a SWMS is required.")
    elif task and task.needs_roof_screens:
        out["swms_required"] = True
        out["reasons"].append(f"{task.name} involves a roof or a fall of more than 2 m, so a SWMS with a "
                              "working at heights plan is required.")
    if has_swms:
        out["take5"] = False
        out["swms_required"] = False
        out["reasons"] = ["A SWMS is in place, so a Take 5 isn't needed. The SWMS sign-on takes its place."]
    return out
