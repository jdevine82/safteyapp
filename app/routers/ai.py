"""AI suggestions: "Suggest from photo" on the Take 5, and AI considerations for the home-screen box.

The library and coded rules always come first. AI only adds suggestions, each labelled as AI and
never pre-ticked, and it can never remove a rule-based requirement.
"""
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..access import can_see_job
from ..audit import audit
from ..db import get_db
from ..deps import current_user
from ..models import Control, FormTemplate, Hazard, Job, TaskType, TaskTypeHazard, User
from ..services import ai
from ..services.matching import is_emergency
from ..services.storage import clean_image

router = APIRouter(prefix="/api/ai", tags=["ai"])

SYSTEM_BASE = (
    "You help tradespeople at Border to Border, an electrical and HVAC contractor in New South Wales, Australia, "
    "think through site safety before work starts. Your suggestions are an aid only: the worker checks the site, "
    "ticks what applies and signs. Use plain Australian English, short phrases a tradesperson would use. "
    "Prefer the company's own library entries (given with ids) over new wording, and only invent a new item when "
    "nothing in the library fits. Never describe people, faces, names, addresses or anything identifying. "
    "Follow NSW WHS practice: isolate and prove dead before electrical work, strongest controls first "
    "(eliminate, substitute, isolate, engineering, procedures, PPE)."
)


def _library_for(db: DbSession, task: TaskType | None, limit: int = 60) -> tuple[list[Hazard], set[int]]:
    hz = db.scalars(select(Hazard).where(Hazard.status == "approved").order_by(Hazard.name)).all()
    linked = set()
    if task:
        linked = {l.hazard_id for l in db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == task.id))}
    hz = sorted(hz, key=lambda h: (h.id not in linked, h.name))[:limit]
    return hz, linked


def _library_text(hazards: list[Hazard], linked: set[int], with_controls: bool) -> str:
    lines = []
    for h in hazards:
        tag = " (usual for this task)" if h.id in linked else ""
        lines.append(f"- hazard {h.id}: {h.name}{tag}")
        if with_controls and h.id in linked:
            for c in h.controls:
                if c.status == "approved":
                    lines.append(f"    - control {c.id}: {c.text}")
    return "\n".join(lines)


def _match_name(hazards: list[Hazard], name: str) -> Hazard | None:
    low = name.strip().lower()
    for h in hazards:
        if h.name.strip().lower() == low:
            return h
    return None


# ---------------------------------------------------------------- status
@router.get("/status")
def ai_status(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return {**ai.status(db, user), "disclaimer": ai.DISCLAIMER}


# ---------------------------------------------------------------- photo suggestions
class PhotoHazard(BaseModel):
    library_hazard_id: int | None
    name: str
    seen_in_photo: str
    confidence: Literal["high", "medium", "low"]
    suggested_control: str
    library_control_ids: list[int]


class PhotoAnswer(BaseModel):
    photo_usable: bool
    task_type_id: int | None = None  # only asked for when the worker hasn't picked the task
    hazards: list[PhotoHazard]
    note: str


@router.post("/photo-hazards")
async def photo_hazards(request: Request, files: list[UploadFile] = File(...), task_type_id: int | None = Form(None),
                        task_text: str | None = Form(None), user: User = Depends(current_user),
                        db: DbSession = Depends(get_db)):
    """Suggest hazards visible in the work-area photos. The photos are re-encoded (EXIF and GPS
    removed), sent to Claude and not stored by this call."""
    if not files:
        raise HTTPException(400, "Take a photo first.")
    images = []
    for f in files[:3]:
        data = await f.read()
        if len(data) > 15 * 1024 * 1024:
            raise HTTPException(400, "That photo is too large.")
        try:
            jpeg, _, _ = clean_image(data, max_edge=1280)
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "That file isn't a photo the app can read.")
        images.append(ai.image_block(jpeg))
    task = db.get(TaskType, task_type_id) if task_type_id else None
    hazards, linked = _library_for(db, task)
    types = [] if task else db.scalars(select(TaskType).where(TaskType.active.is_(True)).order_by(TaskType.name)).all()
    prompt = (
        f"Task: {task.name if task else 'not chosen yet'}.\n"
        + ("Task types (id: name). Set task_type_id to the one this photo most likely shows, or null if none "
           "fits or you can't tell:\n" + "\n".join(f"- {t.id}: {t.name}" for t in types) + "\n" if types else
           "Set task_type_id to null.\n")
        + (f"Worker's note about the task: {task_text.strip()[:200]}\n" if task_text and task_text.strip() else "")
        + "\nCompany hazard library (use these ids where one fits):\n" + _library_text(hazards, linked, True)
        + "\n\nLook at the photo(s) of the work area. List up to 8 hazards you can actually see, or that are very "
          "likely given what you can see and the task. For each: the library hazard id if one fits (else null) and "
          "its name, what in the photo shows it, your confidence, one practical control, and the ids of library "
          "controls that fit (empty if none). Don't list hazards with no visual sign unless the task makes them "
          "near certain. If the photo is too dark, blurry or doesn't show a work area, set photo_usable to false. "
          "Use note for one short sentence the worker should know (or leave it empty)."
    )
    try:
        ans = ai.ask(db, user, "photo", SYSTEM_BASE, [*images, {"type": "text", "text": prompt}], PhotoAnswer)
    except ai.AiUnavailable as e:
        return {"ok": False, "reason": str(e), "items": [], "disclaimer": ai.DISCLAIMER}

    by_id = {h.id: h for h in hazards}
    items, seen = [], set()
    for s in ans.hazards[:8]:
        h = by_id.get(s.library_hazard_id) if s.library_hazard_id else None
        h = h or _match_name(hazards, s.name)
        key = h.id if h else s.name.strip().lower()
        if not s.name.strip() or key in seen:
            continue
        seen.add(key)
        ctl_ids = []
        if h:
            ok = {c.id for c in h.controls if c.status == "approved"}
            ctl_ids = [cid for cid in s.library_control_ids if cid in ok]
        items.append({"hazard_id": h.id if h else None, "name": h.name if h else s.name.strip()[:200],
                      "in_library": bool(h), "seen": s.seen_in_photo.strip()[:300], "confidence": s.confidence,
                      "control_text": s.suggested_control.strip()[:300], "control_ids": ctl_ids})
    audit(db, user.id, "ai.photo_suggestions", "task_type", str(task_type_id) if task_type_id else None, request,
          photos=len(images), suggested=[i["name"] for i in items])
    db.commit()
    guess = None
    if not task and ans.task_type_id:
        t = db.get(TaskType, ans.task_type_id)
        if t and t.active:
            guess = {"id": t.id, "name": t.name, "high_risk": t.high_risk}
    return {"ok": True, "photo_usable": ans.photo_usable, "note": ans.note.strip()[:300], "items": items,
            "task_type": guess,
            "disclaimer": ai.DISCLAIMER}


# ---------------------------------------------------------------- home-screen assistant
class AssistHazard(BaseModel):
    library_hazard_id: int | None
    name: str
    why: str


class AssistForm(BaseModel):
    form_id: int
    why: str


class AssistAnswer(BaseModel):
    task_type_id: int | None
    extra_hazards: list[AssistHazard]
    points_to_record: list[str]
    forms: list[AssistForm]
    follow_up_questions: list[str]


class AssistIn(BaseModel):
    text: str
    task_type_id: int | None = None
    job_id: int | None = None
    answers: list[dict] = []  # [{question, answer}] from follow-up questions


@router.post("/assistant")
def assistant_ai(body: AssistIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """AI considerations on top of the rule and library cards from /api/assistant."""
    text = body.text.strip()[:500]
    if not text:
        raise HTTPException(400, "Say what you're about to do.")
    if is_emergency(text):
        return {"ok": False, "emergency": True}
    task = db.get(TaskType, body.task_type_id) if body.task_type_id else None
    job = db.get(Job, body.job_id) if body.job_id else None
    if job and not can_see_job(db, user, job):
        job = None
    hazards, linked = _library_for(db, task)
    types = db.scalars(select(TaskType).where(TaskType.active.is_(True)).order_by(TaskType.name)).all()
    forms = [f for f in db.scalars(select(FormTemplate).where(FormTemplate.archived.is_(False),
                                                               FormTemplate.current_version_id.is_not(None)))]
    qa = "\n".join(f"Q: {a.get('question', '')[:200]}\nA: {a.get('answer', '')[:200]}" for a in body.answers[:2])
    prompt = (
        f"The worker said: \"{text}\"\n" + (f"{qa}\n" if qa else "")
        + f"\nTask type matched by the app: {f'{task.id}: {task.name}' if task else 'none'}\n"
        + (f"ServiceM8 job description: {(job.description or job.title or '')[:400]}\n" if job else "")
        + "\nTask types (id: name):\n" + "\n".join(f"- {t.id}: {t.name}" for t in types)
        + "\n\nCompany hazard library:\n" + _library_text(hazards, linked, False)
        + "\n\nForms in the app (id: name, kind):\n" + "\n".join(f"- {f.id}: {f.name} ({f.kind})" for f in forms)
        + "\n\nThe app has already applied its coded rules (SWMS for high-risk work, live-work permit, licences). "
          "Add what a careful supervisor would also think about for this job:\n"
          "- task_type_id: the best task type id, or null if none fits. Keep the app's match unless it is clearly wrong.\n"
          "- extra_hazards: up to 5 hazards this description suggests that aren't usual for the task (library id if one fits).\n"
          "- points_to_record: up to 5 short things to note or check on the Take 5, specific to what they said.\n"
          "- forms: forms from the list that apply, with a short reason (empty if none).\n"
          "- follow_up_questions: at most 2 short yes/no questions only if the answer would change the controls "
          "(for example 'Is the circuit isolated or live?'). Empty if not needed."
          + (" They have already answered your questions, so don't ask more." if qa else "")
    )
    try:
        ans = ai.ask(db, user, "assistant", SYSTEM_BASE, [{"type": "text", "text": prompt}], AssistAnswer, max_tokens=3000)
    except ai.AiUnavailable as e:
        return {"ok": False, "reason": str(e)}

    by_id = {h.id: h for h in hazards}
    type_ids = {t.id: t for t in types}
    form_ids = {f.id: f for f in forms}
    hz_out, seen = [], set()
    for s in ans.extra_hazards[:5]:
        h = by_id.get(s.library_hazard_id) if s.library_hazard_id else None
        h = h or _match_name(hazards, s.name)
        key = h.id if h else s.name.strip().lower()
        if not s.name.strip() or key in seen:
            continue
        seen.add(key)
        hz_out.append({"hazard_id": h.id if h else None, "name": h.name if h else s.name.strip()[:200],
                       "in_library": bool(h), "why": s.why.strip()[:300]})
    suggested_task = type_ids.get(ans.task_type_id) if ans.task_type_id else None
    out = {"ok": True, "disclaimer": ai.DISCLAIMER,
           "task_type": {"id": suggested_task.id, "name": suggested_task.name, "high_risk": suggested_task.high_risk}
           if suggested_task and (not task or suggested_task.id != task.id) else None,
           "hazards": hz_out,
           "points": [p.strip()[:300] for p in ans.points_to_record[:5] if p.strip()],
           "forms": [{"id": f.form_id, "name": form_ids[f.form_id].name, "why": f.why.strip()[:300]}
                     for f in ans.forms[:3] if f.form_id in form_ids],
           "questions": [] if body.answers else [q.strip()[:200] for q in ans.follow_up_questions[:2] if q.strip()]}
    audit(db, user.id, "assistant.ai", None, None, request, text=text, answers=body.answers[:2],
          suggested={k: out[k] for k in ("task_type", "hazards", "points", "forms", "questions")})
    db.commit()
    return out
