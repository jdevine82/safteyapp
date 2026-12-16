"""Competency sign-offs (pass-outs): equipment and procedure items, the questionnaire, the
supervisor's practical check for high-risk items, refresher dates and the register."""
import calendar
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_role
from ..models import (CompetencyAttempt, CompetencyItem, CompetencySignoff, Signature, Sog, SogVersion, StoredFile,
                      User, now)
from ..security import sign_file_link
from ..services.notify import notify
from ..services.settings_store import get_setting
from .files import save_signature

router = APIRouter(prefix="/api/competency", tags=["competency"])


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, calendar.monthrange(d.year + y, m + 1)[1]))


def pass_mark(db: DbSession, item: CompetencyItem) -> int:
    return item.pass_mark or int(get_setting(db, "competency_pass_mark") or 80)


def state_of(so: CompetencySignoff | None) -> str:
    """none | practical_due | needs_practice | current | refresher_due"""
    if not so:
        return "none"
    if so.status in ("practical_due", "needs_practice"):
        return so.status
    if so.refresh_flag or (so.refresh_due and so.refresh_due < date.today()):
        return "refresher_due"
    return "current"


STATE_LABEL = {"none": "Not signed off", "practical_due": "Practical check due", "needs_practice": "Needs more practice",
               "current": "Signed off", "refresher_due": "Refresher due"}


def latest(db: DbSession, item_id: int, user_id: int) -> CompetencySignoff | None:
    return db.scalar(select(CompetencySignoff).where(CompetencySignoff.item_id == item_id, CompetencySignoff.user_id == user_id,
                                                     CompetencySignoff.status != "superseded")
                     .order_by(CompetencySignoff.id.desc()))


def missing_for(db: DbSession, user_ids: list[int], sog_ids: set[int]) -> list[dict]:
    """Crew members without a current sign-off on items linked to these SOGs (SWMS warning)."""
    if not user_ids or not sog_ids:
        return []
    items = db.scalars(select(CompetencyItem).where(CompetencyItem.sog_id.in_(sog_ids), CompetencyItem.active.is_(True))).all()
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(user_ids)))}
    out = []
    for it in items:
        for uid in user_ids:
            st = state_of(latest(db, it.id, uid))
            if st != "current":
                out.append({"user_id": uid, "name": names.get(uid), "item_id": it.id, "item": it.name,
                            "state": st, "label": STATE_LABEL[st]})
    return out


def signoff_json(db: DbSession, so: CompetencySignoff, full: bool = False) -> dict:
    it = db.get(CompetencyItem, so.item_id)
    st = state_of(so)
    d = {"id": so.id, "item_id": it.id, "item": it.name, "risk": it.risk, "user_id": so.user_id,
         "name": db.get(User, so.user_id).name, "status": so.status, "state": st, "label": STATE_LABEL[st],
         "quiz_score": so.quiz_score, "quiz_tries": so.quiz_tries, "quiz_at": so.quiz_at.isoformat() if so.quiz_at else None,
         "signed_off_at": so.signed_off_at.isoformat() if so.signed_off_at else None,
         "supervisor": db.get(User, so.supervisor_id).name if so.supervisor_id else None,
         "refresh_due": so.refresh_due.isoformat() if so.refresh_due else None, "refresh_flag": so.refresh_flag}
    if full:
        sv = db.get(SogVersion, so.sog_version_id) if so.sog_version_id else None
        d.update({"checks": so.checks or [], "note": so.note, "key_points": it.key_points or [],
                  "sog_version": sv.version if sv else None,
                  "photo": sign_file_link(so.photo_id) if so.photo_id else None,
                  "signatures": [{"name": s.name, "note": s.note, "at": s.signed_at.isoformat(), "png": sign_file_link(s.file_id)}
                                 for s in (db.get(Signature, i) for i in (so.worker_signature_id, so.supervisor_signature_id) if i) if s],
                  "statement": get_setting(db, "competency_statement")})
    return d


def item_json(db: DbSession, it: CompetencyItem, user: User, full: bool = False) -> dict:
    sog = db.get(Sog, it.sog_id) if it.sog_id else None
    mine = latest(db, it.id, user.id)
    st = state_of(mine)
    d = {"id": it.id, "name": it.name, "risk": it.risk, "sog": {"id": sog.id, "number": sog.number, "title": sog.title} if sog else None,
         "video_url": it.video_url, "refresher_months": it.refresher_months, "pass_mark": pass_mark(db, it),
         "pass_mark_custom": it.pass_mark, "active": it.active, "question_count": len(it.questions or []),
         "questions_ready": bool(it.questions) and bool(it.questions_approved_at),
         "my_state": st, "my_label": STATE_LABEL[st], "my_signoff": signoff_json(db, mine) if mine else None}
    if full:
        d["key_points"] = it.key_points or []
        sup = is_super(user)
        d["questions"] = [{"q": q["q"], "options": q["options"], "photo": sign_file_link(q["photo_id"]) if q.get("photo_id") else None,
                           **({"answer": q["answer"], "why": q.get("why", ""), "photo_id": q.get("photo_id")} if sup else {})}
                          for q in it.questions or []]
        d["questions_approved_by"] = db.get(User, it.questions_approved_by).name if it.questions_approved_by else None
        d["attempts"] = [{"score": a.score, "passed": a.passed, "at": a.created_at.isoformat()} for a in
                         db.scalars(select(CompetencyAttempt).where(CompetencyAttempt.item_id == it.id, CompetencyAttempt.user_id == user.id)
                                    .order_by(CompetencyAttempt.id.desc()).limit(10))]
    return d


def _item(db: DbSession, item_id: int) -> CompetencyItem:
    it = db.get(CompetencyItem, item_id)
    if not it:
        raise HTTPException(404, "Item not found.")
    return it


# ---------------------------------------------------------------- items
@router.get("/items")
def items(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = select(CompetencyItem).order_by(CompetencyItem.name)
    if not is_super(user):
        q = q.where(CompetencyItem.active.is_(True))
    return [item_json(db, it, user) for it in db.scalars(q)]


@router.get("/items/{item_id}")
def get_item(item_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return item_json(db, _item(db, item_id), user, full=True)


class Question(BaseModel):
    q: str = Field(min_length=3, max_length=500)
    options: list[str] = Field(min_length=2, max_length=6)
    answer: int
    why: str = Field("", max_length=1000)
    photo_id: str | None = None


class ItemIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    sog_id: int | None = None
    risk: str = "low"
    key_points: list[str] = []
    video_url: str | None = Field(None, max_length=500)
    questions: list[Question] = []
    pass_mark: int | None = Field(None, ge=1, le=100)
    refresher_months: int = Field(24, ge=1, le=120)
    active: bool = True


def _apply(db: DbSession, it: CompetencyItem, body: ItemIn, user: User) -> None:
    if body.risk not in ("low", "high"):
        raise HTTPException(400, "Risk must be low or high.")
    if (body.risk != it.risk or body.pass_mark != it.pass_mark) and it.id and user.role != "admin":
        raise HTTPException(403, "Only an admin can change the risk level or pass mark.")
    if not it.id and user.role != "admin" and (body.risk != "low" or body.pass_mark):
        raise HTTPException(403, "Only an admin can set the risk level or pass mark.")
    if body.sog_id and not db.get(Sog, body.sog_id):
        raise HTTPException(400, "SOG not found.")
    if body.video_url and not body.video_url.startswith("https://"):
        raise HTTPException(400, "The video link must start with https://")
    for q in body.questions:
        if not 0 <= q.answer < len(q.options):
            raise HTTPException(400, f"Pick the right answer for: {q.q}")
        if q.photo_id and not db.get(StoredFile, q.photo_id):
            raise HTTPException(400, "Question photo not found.")
    new_q = [q.model_dump() for q in body.questions]
    if new_q != (it.questions or []):
        it.questions = new_q
        it.questions_approved_by = it.questions_approved_at = None  # changed questions are checked again
    it.name, it.sog_id, it.risk = body.name.strip(), body.sog_id, body.risk
    it.key_points = [k.strip() for k in body.key_points if k.strip()]
    it.video_url, it.pass_mark, it.refresher_months, it.active = body.video_url or None, body.pass_mark, body.refresher_months, body.active
    if it.risk == "high" and not it.key_points:
        raise HTTPException(400, "A high-risk item needs key points for the practical check.")


@router.post("/items")
def add_item(body: ItemIn, request: Request, user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    it = CompetencyItem()
    _apply(db, it, body, user)
    db.add(it)
    db.flush()
    audit(db, user.id, "competency.item_added", "competency_item", it.id, request)
    db.commit()
    return item_json(db, it, user, full=True)


@router.put("/items/{item_id}")
def edit_item(item_id: int, body: ItemIn, request: Request, user: User = Depends(require_role("supervisor")),
              db: DbSession = Depends(get_db)):
    it = _item(db, item_id)
    _apply(db, it, body, user)
    audit(db, user.id, "competency.item_changed", "competency_item", it.id, request)
    db.commit()
    return item_json(db, it, user, full=True)


@router.post("/items/{item_id}/approve-questions")
def approve_questions(item_id: int, request: Request, user: User = Depends(require_role("supervisor")),
                      db: DbSession = Depends(get_db)):
    it = _item(db, item_id)
    if not it.questions:
        raise HTTPException(400, "Add questions first.")
    it.questions_approved_by, it.questions_approved_at = user.id, now()
    audit(db, user.id, "competency.questions_approved", "competency_item", it.id, request)
    db.commit()
    return item_json(db, it, user, full=True)


# ---------------------------------------------------------------- questionnaire
class AttemptIn(BaseModel):
    answers: list[int]


@router.post("/items/{item_id}/attempt")
def attempt(item_id: int, body: AttemptIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    it = _item(db, item_id)
    if not it.active or not it.questions or not it.questions_approved_at:
        raise HTTPException(400, "The questions for this item haven't been approved yet.")
    if len(body.answers) != len(it.questions):
        raise HTTPException(400, "Answer every question.")
    results = []
    for q, a in zip(it.questions, body.answers):
        results.append({"correct": a == q["answer"], "answer": q["answer"], "why": q.get("why", "")})
    score = round(100 * sum(r["correct"] for r in results) / len(results))
    passed = score >= pass_mark(db, it)
    db.add(CompetencyAttempt(item_id=it.id, user_id=user.id, answers=body.answers, score=score, passed=passed))
    db.flush()
    tries = len(db.scalars(select(CompetencyAttempt.id).where(CompetencyAttempt.item_id == it.id,
                                                             CompetencyAttempt.user_id == user.id)).all())
    signoff = None
    if passed:
        prev = latest(db, it.id, user.id)
        if prev and prev.status in ("practical_due", "needs_practice"):
            prev.status = "superseded"
        sog = db.get(Sog, it.sog_id) if it.sog_id else None
        so = CompetencySignoff(item_id=it.id, user_id=user.id, quiz_score=score, quiz_tries=tries, quiz_at=now(),
                               sog_version_id=sog.current_version_id if sog else None)
        if it.risk == "low":  # passing the questionnaire is the sign-off
            if prev and prev.status == "competent":
                prev.status = "superseded"
            so.status, so.signed_off_at = "competent", now()
            so.refresh_due = add_months(date.today(), it.refresher_months)
        else:
            so.status = "practical_due"
            supers = [u for u in db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True)))
                      if u.id != user.id]
            notify(db, supers, f"Practical check needed: {user.name}", f"{it.name}: questionnaire passed ({score}%).",
                   url="/#/competency/to-do")
        db.add(so)
        db.flush()
        signoff = signoff_json(db, so)
    audit(db, user.id, "competency.attempt", "competency_item", it.id, request, score=score, passed=passed)
    db.commit()
    return {"score": score, "passed": passed, "pass_mark": pass_mark(db, it), "tries": tries, "results": results,
            "signoff": signoff}


# ---------------------------------------------------------------- practical check and sign-off
@router.get("/to-do")
def to_do(user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    rows = db.scalars(select(CompetencySignoff).where(CompetencySignoff.status.in_(["practical_due", "needs_practice"]),
                                                      CompetencySignoff.user_id != user.id).order_by(CompetencySignoff.id))
    return [signoff_json(db, so) for so in rows]


@router.get("/signoffs/{so_id}")
def get_signoff(so_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    so = db.get(CompetencySignoff, so_id)
    if not so or (so.user_id != user.id and not is_super(user)):
        raise HTTPException(404, "Sign-off not found.")
    return signoff_json(db, so, full=True)


class Check(BaseModel):
    point: str
    told: bool = False
    showed: bool = False


class PracticalIn(BaseModel):
    checks: list[Check]
    result: str  # competent | needs_practice
    note: str | None = Field(None, max_length=4000)
    photo_id: str | None = None
    worker_png: str | None = None
    supervisor_png: str | None = None


@router.post("/signoffs/{so_id}/practical")
def practical(so_id: int, body: PracticalIn, request: Request, user: User = Depends(require_role("supervisor")),
              db: DbSession = Depends(get_db)):
    so = db.get(CompetencySignoff, so_id)
    if not so or so.status not in ("practical_due", "needs_practice"):
        raise HTTPException(404, "There is no practical check waiting here.")
    if so.user_id == user.id:
        raise HTTPException(403, "You can't sign off your own competency. Ask another supervisor.")
    it = db.get(CompetencyItem, so.item_id)
    worker = db.get(User, so.user_id)
    if body.result not in ("competent", "needs_practice"):
        raise HTTPException(400, "Choose Competent or Needs more practice.")
    points = it.key_points or []
    given = {c.point: c for c in body.checks}
    if body.result == "competent":
        missing = [p for p in points if not (given.get(p) and given[p].told and given[p].showed)]
        if missing:
            raise HTTPException(400, "Tick Told and Showed for every key point first: " + "; ".join(missing))
        if not body.worker_png or not body.supervisor_png:
            raise HTTPException(400, "Both the worker and the supervisor need to sign.")
    if body.photo_id and not db.get(StoredFile, body.photo_id):
        raise HTTPException(400, "Photo not found.")
    so.checks = [{"point": p, "told": bool(given.get(p) and given[p].told), "showed": bool(given.get(p) and given[p].showed)}
                 for p in points]
    so.note, so.photo_id, so.supervisor_id = body.note, body.photo_id, user.id
    if body.result == "competent":
        wf = save_signature(db, body.worker_png, worker.id)
        sf = save_signature(db, body.supervisor_png, user.id)
        ws = Signature(entity="competency", entity_id=str(so.id), user_id=worker.id, name=worker.name, signed_at=now(), file_id=wf.id)
        ss = Signature(entity="competency", entity_id=str(so.id), user_id=user.id, name=user.name, note="supervisor",
                       signed_at=now(), file_id=sf.id)
        db.add_all([ws, ss])
        db.flush()
        for old in db.scalars(select(CompetencySignoff).where(CompetencySignoff.item_id == it.id, CompetencySignoff.user_id == worker.id,
                                                              CompetencySignoff.status == "competent")):
            old.status = "superseded"
        so.status, so.signed_off_at = "competent", now()
        so.worker_signature_id, so.supervisor_signature_id = ws.id, ss.id
        so.refresh_due, so.refresh_flag = add_months(date.today(), it.refresher_months), None
        notify(db, [worker], f"Signed off: {it.name}", f"Refresher due {so.refresh_due:%-d %b %Y}.", url="/#/me/competency")
    else:
        so.status = "needs_practice"
        notify(db, [worker], f"More practice needed: {it.name}", body.note or "", url="/#/me/competency")
    audit(db, user.id, "competency.practical", "competency_signoff", so.id, request, result=body.result)
    db.commit()
    return signoff_json(db, so, full=True)


# ---------------------------------------------------------------- views
@router.get("/mine")
def mine(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    return person(user.id, user, db)


@router.get("/people/{user_id}")
def person(user_id: int, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    if user_id != user.id and not is_super(user):
        raise HTTPException(403, "You can only see your own sign-offs.")
    rows = db.scalars(select(CompetencySignoff).where(CompetencySignoff.user_id == user_id,
                                                      CompetencySignoff.status != "superseded").order_by(CompetencySignoff.id.desc()))
    return [signoff_json(db, so) for so in rows]


@router.get("/register")
def register(user: User = Depends(require_role("supervisor")), db: DbSession = Depends(get_db)):
    """Staff by item, to find training gaps (not to rank people)."""
    staff = list(db.scalars(select(User).where(User.active.is_(True)).order_by(User.name)))
    its = list(db.scalars(select(CompetencyItem).where(CompetencyItem.active.is_(True)).order_by(CompetencyItem.name)))
    cells = {}
    for it in its:
        for u in staff:
            so = latest(db, it.id, u.id)
            st = state_of(so)
            cells[f"{u.id}:{it.id}"] = {"state": st, "label": STATE_LABEL[st], "signoff_id": so.id if so else None,
                                        "refresh_due": so.refresh_due.isoformat() if so and so.refresh_due else None}
    return {"staff": [{"id": u.id, "name": u.name} for u in staff], "items": [{"id": i.id, "name": i.name, "risk": i.risk} for i in its],
            "cells": cells}


def remind_refreshers(db: DbSession) -> None:
    """Daily: tell the worker and supervisors when a refresher is coming up or overdue (once per lead time)."""
    leads = sorted(get_setting(db, "competency_reminder_days") or [30], reverse=True)
    supers = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
    today = date.today()
    for so in db.scalars(select(CompetencySignoff).where(CompetencySignoff.status == "competent",
                                                         CompetencySignoff.refresh_due.is_not(None))):
        left = (so.refresh_due - today).days
        sent = list(so.reminded or [])
        due = [d for d in leads if left <= d and d not in sent]
        if left < 0 and "overdue" not in sent:
            due = ["overdue"]
        if not due:
            continue
        it, w = db.get(CompetencyItem, so.item_id), db.get(User, so.user_id)
        when = f"was due {so.refresh_due:%-d %b %Y}" if left < 0 else f"is due {so.refresh_due:%-d %b %Y}"
        notify(db, [w], f"Refresher {when}: {it.name}", "Redo the questions in the app.", url=f"/#/competency/{it.id}")
        notify(db, supers, f"Competency refresher {when}: {w.name}", it.name, url="/#/competency/register")
        so.reminded = sent + due
