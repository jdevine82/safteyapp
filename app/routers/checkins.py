"""Lone-worker check-in timer. Due times are stored in the database and all alert logic
runs on the server (see services/background.py), so a phone with no signal still
triggers an alert when it misses a check-in."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..access import is_super, job_or_404
from ..audit import audit
from ..db import get_db
from ..deps import current_user
from ..models import CheckIn, User, now
from ..services.notify import notify
from ..services.settings_store import get_setting
from .jobs import checkin_json

router = APIRouter(prefix="/api/checkins", tags=["checkins"])


class StartIn(BaseModel):
    job_id: int | None = None
    interval_minutes: int | None = None
    lat: float | None = None
    lng: float | None = None


class OkIn(BaseModel):
    lat: float | None = None
    lng: float | None = None


def _mine(db: DbSession, user: User, cid: int) -> CheckIn:
    c = db.get(CheckIn, cid)
    if not c or c.user_id != user.id or c.ended_at:
        raise HTTPException(404, "No running check-in timer.")
    return c


@router.post("/start")
def start(body: StartIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    job = job_or_404(db, user, body.job_id) if body.job_id else None
    for old in db.scalars(select(CheckIn).where(CheckIn.user_id == user.id, CheckIn.ended_at.is_(None))):
        old.ended_at = now()
    interval = body.interval_minutes or get_setting(db, "checkin")["default_interval_minutes"]
    interval = max(10, min(240, interval))
    c = CheckIn(user_id=user.id, job_id=job.id if job else None, interval_minutes=interval,
                next_due_at=now() + timedelta(minutes=interval), last_lat=body.lat, last_lng=body.lng,
                last_checkin_at=now())
    db.add(c)
    db.flush()
    audit(db, user.id, "checkin.started", "checkin", c.id, request, interval=interval, job=c.job_id)
    db.commit()
    return checkin_json(c)


@router.get("/mine")
def mine(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """My running timer, if any: drives the floating check-in bar shown on every screen."""
    c = db.scalar(select(CheckIn).where(CheckIn.user_id == user.id, CheckIn.ended_at.is_(None))
                  .order_by(CheckIn.id.desc()))
    if not c:
        return None
    return {**checkin_json(c), "job": c.job.title if c.job else None}


@router.post("/{cid}/ok")
def i_am_ok(cid: int, body: OkIn, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    c = _mine(db, user, cid)
    was_alerting = c.alert_state == "alerting"
    c.last_checkin_at = now()
    c.next_due_at = now() + timedelta(minutes=c.interval_minutes)
    if body.lat is not None:
        c.last_lat, c.last_lng = body.lat, body.lng
    if c.alert_state != "none":
        c.alert_state, c.alert_layer, c.alert_started_at = "none", 0, None
    audit(db, user.id, "checkin.ok", "checkin", c.id, request)
    if was_alerting:
        supers = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
        notify(db, supers, f"{user.name} has checked in. They're OK.", url="/#/checkins", urgent=True)
    db.commit()
    return checkin_json(c)


@router.post("/{cid}/end")
def end(cid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    c = _mine(db, user, cid)
    c.ended_at = now()
    c.alert_state = "none"
    audit(db, user.id, "checkin.ended", "checkin", c.id, request)
    db.commit()
    return {"ok": True}


@router.post("/{cid}/acknowledge")
def acknowledge(cid: int, request: Request, user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """'I'm on it': stops the alert layers for a missed check-in."""
    c = db.get(CheckIn, cid)
    if not c or c.alert_state != "alerting":
        raise HTTPException(400, "No alert to acknowledge.")
    c.alert_state, c.acknowledged_by, c.acknowledged_at = "acknowledged", user.id, now()
    audit(db, user.id, "checkin.alert_acknowledged", "checkin", c.id, request)
    others = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
    notify(db, others, f"{user.name} is on it: {c.user.name}'s missed check-in", url="/#/checkins")
    db.commit()
    return {"ok": True}


@router.get("/active")
def active(user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    q = select(CheckIn).where(CheckIn.ended_at.is_(None))
    if not is_super(user):
        q = q.where((CheckIn.user_id == user.id) | (CheckIn.alert_state == "alerting"))
    out = []
    for c in db.scalars(q.order_by(CheckIn.next_due_at)):
        d = checkin_json(c)
        d["user"] = c.user.name
        d["job"] = c.job.title if c.job else None
        d["address"] = c.job.address if c.job else None
        if is_super(user):  # position is shown only to supervisors and admins
            d["last_position"] = [c.last_lat, c.last_lng] if c.last_lat is not None else None
        out.append(d)
    return out
