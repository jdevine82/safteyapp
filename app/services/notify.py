"""Notifications: an in-app list, plus web push and email as best-effort copies.

SMS (the second alert layer) goes through Mobile Message, see sms.py. Automated
phone calls (the third layer) need a voice provider that isn't chosen yet, so that
layer is logged and skipped; see send_call().
"""
import json
import logging
import smtplib
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..config import settings
from ..models import Notification, PushSubscription, User

log = logging.getLogger("notify")
_pool = ThreadPoolExecutor(max_workers=4)


def notify(db: DbSession, users: list[User], title: str, body: str = "", url: str | None = None,
           urgent: bool = False, email: bool = False) -> None:
    """Store a notification for each user and send push (and optionally email) after this call.
    The caller commits."""
    seen = set()
    for u in users:
        if u is None or u.id in seen or not u.active:
            continue
        seen.add(u.id)
        db.add(Notification(user_id=u.id, title=title, body=body, url=url, urgent=urgent))
        subs = db.scalars(select(PushSubscription).where(PushSubscription.user_id == u.id)).all()
        payload = json.dumps({"title": title, "body": body, "url": url or "/", "urgent": urgent})
        for s in subs:
            _pool.submit(_send_push, s.endpoint, s.p256dh, s.auth, payload)
        if email and u.email:
            _pool.submit(send_email, u.email, title, f"{body}\n\n{settings.base_url}{url or '/'}")


def _send_push(endpoint: str, p256dh: str, auth: str, payload: str) -> None:
    if not settings.vapid_private_key:
        return
    try:
        from pywebpush import WebPushException, webpush
        webpush(subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                data=payload, vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": settings.vapid_subject}, timeout=10)
    except Exception as e:  # noqa: BLE001 - delivery is best effort
        log.warning("push failed: %s", e)
        if "410" in str(e) or "404" in str(e):
            from ..db import SessionLocal
            with SessionLocal() as db:
                sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint))
                if sub:
                    db.delete(sub)
                    db.commit()


def send_email(to: str, subject: str, text: str) -> bool:
    if not settings.smtp_host or not settings.smtp_from:
        log.info("email not configured; skipped: %s", subject)
        return False
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as s:
            s.starttls()
            if settings.smtp_user:
                s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("email failed: %s", e)
        return False


def send_call(phones: list[str], text: str) -> bool:
    """Automated phone call layer. Mobile Message is SMS only, so no voice provider is set up yet."""
    log.warning("call layer not configured (no voice provider): %s -> %s", phones, text)
    return False
