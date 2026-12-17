"""Background loop: lone-worker timers, ServiceM8 sync and outbox, reminders.

Runs inside the app process (one process on one VPS). Every due time is read from the
database each pass, so nothing is lost when the server restarts.
"""
import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..db import SessionLocal
from ..models import CheckIn, CorrectiveAction, Incident, JobAllocation, User, now
from . import servicem8
from .notify import notify, send_call
from .settings_store import get_setting, set_setting
from .sms import send_sms

log = logging.getLogger("background")
TICK_SECONDS = 30
SYD = ZoneInfo("Australia/Sydney")


def _on_shift(db, c: CheckIn) -> list[User]:
    """Supervisors, admins, the crew on the same job, and anyone with a job today."""
    from ..routers.jobs import day_bounds
    from ..models import Job
    d0, d1 = day_bounds()
    users = set(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
    users |= set(db.scalars(select(User).join(JobAllocation, JobAllocation.user_id == User.id)
                            .join(Job, Job.id == JobAllocation.job_id)
                            .where(Job.scheduled_start >= d0, Job.scheduled_start < d1, User.active.is_(True))))
    users.discard(c.user)
    return list(users)


def check_lone_workers(db) -> None:
    cfg = get_setting(db, "checkin")
    grace = timedelta(minutes=cfg["grace_minutes"])
    wait = timedelta(minutes=cfg["layer_wait_minutes"])
    t = now()
    for c in db.scalars(select(CheckIn).where(CheckIn.ended_at.is_(None))):
        # "Are you OK?" prompt at each due time
        if t >= c.next_due_at and c.reminder_sent_for != c.next_due_at and c.alert_state == "none":
            notify(db, [c.user], "Are you OK?", "Tap I am OK to check in.", url=f"/#/job/{c.job_id or ''}", urgent=True)
            c.reminder_sent_for = c.next_due_at
        if c.alert_state == "none" and t >= c.next_due_at + grace:
            c.alert_state, c.alert_started_at, c.alert_layer, c.alert_layer_at = "alerting", t, 1, t
            where = f"{c.job.title}, {c.job.address}" if c.job else "no job set"
            pos = f" Last position {c.last_lat:.5f}, {c.last_lng:.5f}." if c.last_lat is not None else " No position."
            notify(db, _on_shift(db, c), f"MISSED CHECK-IN: {c.user.name}",
                   f"{where}. Last check-in {c.last_checkin_at.astimezone(SYD):%-I:%M %p}.{pos} "
                   "Tap I'm on it when you are handling this.", url="/#/checkins", urgent=True)
            log.warning("missed check-in %s user %s", c.id, c.user_id)
        elif c.alert_state == "alerting" and t - c.alert_layer_at >= wait and c.alert_layer < 3:
            c.alert_layer += 1
            c.alert_layer_at = t
            group = _on_shift(db, c)
            text = (f"B2B Safety: {c.user.name} MISSED A CHECK-IN"
                    + (f" at {c.job.address}" if c.job else "") + ". Open the app and tap I'm on it.")
            if c.alert_layer == 2:
                r = send_sms(db, [u.phone for u in group if u.phone], text, ref=f"checkin-{c.id}")
                log.warning("check-in %s SMS layer: %s", c.id, r)
            else:
                send_call([u.phone for u in group if u.phone], text)
    db.commit()


def remind_actions(db) -> None:
    """Once a day: escalate overdue actions to supervisors; remind about insurer deadlines."""
    key = "last_daily_run"
    today = date.today().isoformat()
    if get_setting(db, key) == today:
        return
    supers = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
    for a in db.scalars(select(CorrectiveAction).where(CorrectiveAction.status == "open",
                                                       CorrectiveAction.due_date < date.today())):
        notify(db, [a.owner] if a.owner else [], f"Overdue action: {a.title}", url="/#/actions")
        if not a.escalated_at:
            notify(db, supers, f"Action overdue: {a.title}", f"Owner {a.owner.name if a.owner else 'none'}", url="/#/actions")
            a.escalated_at = now()
    for i in db.scalars(select(Incident).where(Incident.insurer_due_at.is_not(None),
                                               Incident.insurer_notified_at.is_(None))):
        notify(db, supers, f"Notify the insurer about INC-{i.id}",
               f"Due {i.insurer_due_at:%d %b %H:%M} UTC", url=f"/#/incident/{i.id}", urgent=True)
    remind_licences(db)
    remind_swms_reviews(db)
    from ..routers.registers import remind_equipment
    remind_equipment(db)
    from ..routers.competency import remind_refreshers
    remind_refreshers(db)
    set_setting(db, key, today)
    db.commit()


def remind_licences(db) -> None:
    """Licence expiry reminders at the lead times in settings (default 60 and 30 days), to the holder and admins."""
    from ..models import Licence
    from .licences import label
    leads = sorted(get_setting(db, "licence_reminder_days") or [60, 30], reverse=True)
    admins = list(db.scalars(select(User).where(User.role == "admin", User.active.is_(True))))
    today = date.today()
    for l in db.scalars(select(Licence).where(Licence.expires_on.is_not(None))):
        left = (l.expires_on - today).days
        sent = list(l.reminded or [])
        due = [d for d in leads if left <= d and d not in sent]
        if left < 0 and "expired" not in sent:
            due = ["expired"]
        if not due:
            continue
        what = f"{l.user.name}'s {label(db, l.kind)}"
        text = f"expired on {l.expires_on:%-d %b %Y}" if left < 0 else f"expires on {l.expires_on:%-d %b %Y} ({left} days)"
        notify(db, [l.user], f"Your {label(db, l.kind)} {text}", "Renew it and add the new card in the app.",
               url="/#/me/licences", email=True)
        notify(db, admins, f"Licence {('expired' if left < 0 else 'expiring')}: {what}", text, url="/#/licences")
        l.reminded = sent + due


def remind_swms_reviews(db) -> None:
    from ..models import Swms
    supers = list(db.scalars(select(User).where(User.role.in_(["supervisor", "admin"]), User.active.is_(True))))
    for sw in db.scalars(select(Swms).where(Swms.archived.is_(False), Swms.current_version_id.is_not(None),
                                            Swms.review_due <= date.today(), Swms.review_flag.is_(None))):
        sw.review_flag = f"Scheduled review was due {sw.review_due:%-d %b %Y}"
        notify(db, supers, f"SWMS review due: {sw.number}", sw.title, url=f"/#/swms/{sw.id}")


def sm8_tick(db) -> None:
    from ..config import settings
    last = get_setting(db, "sm8_last_sync") or {}
    at = last.get("at")
    due = not at or datetime.fromisoformat(at) < now() - timedelta(minutes=settings.servicem8_sync_minutes)
    if due and servicem8.get_key(db):
        result = servicem8.sync(db)
        set_setting(db, "sm8_last_sync", {"at": now().isoformat(), **result})
        db.commit()
    servicem8.process_outbox(db)


def run_once() -> None:
    for fn in (check_lone_workers, remind_actions, sm8_tick):
        db = SessionLocal()
        try:
            fn(db)
        except Exception:  # noqa: BLE001 - one failing job must not stop the others
            log.exception("background %s failed", fn.__name__)
            db.rollback()
        finally:
            db.close()


async def loop() -> None:
    while True:
        await asyncio.to_thread(run_once)
        await asyncio.sleep(TICK_SECONDS)
