"""SMS through Mobile Message (mobilemessage.com.au), the service the business already uses.

API (checked 16 Dec 2026, mobilemessage.com.au/api-documentation):
POST https://api.mobilemessage.com.au/v1/messages, HTTP Basic auth with the API username
and password from the Mobile Message dashboard (Settings > API), JSON body
{"messages": [{"to", "message", "sender", "custom_ref"}]}.
The credentials are stored encrypted in the secrets table, set by an admin in Settings.
Mobile Message's API is SMS only, so the automated-call layer is not available yet.
"""
import json
import logging
import uuid

import httpx
from sqlalchemy.orm import Session as DbSession

from ..models import Secret
from ..security import decrypt
from .settings_store import get_setting

log = logging.getLogger("sms")
SECRET_NAME = "mobilemessage_credentials"
API_URL = "https://api.mobilemessage.com.au/v1/messages"


def get_credentials(db: DbSession) -> tuple[str, str] | None:
    s = db.get(Secret, SECRET_NAME)
    if not s:
        return None
    raw = decrypt(s.value_enc)
    if not raw:
        return None
    d = json.loads(raw)
    return d["username"], d["password"]


def send_sms(db: DbSession, phones: list[str], text: str, ref: str | None = None,
             transport: httpx.BaseTransport | None = None) -> dict:
    creds = get_credentials(db)
    sender = get_setting(db, "sms_sender")
    phones = [p for p in {(p or "").replace(" ", "") for p in phones} if p]
    if not creds or not sender:
        log.warning("SMS not configured; skipped: %s", text)
        return {"ok": False, "error": "SMS is not set up in Settings."}
    if not phones:
        return {"ok": False, "error": "Nobody has a mobile number saved."}
    body = {"messages": [{"to": p, "message": text[:612], "sender": sender, "custom_ref": (ref or "")[:255]}
                         for p in phones]}
    try:
        with httpx.Client(timeout=20, transport=transport) as c:
            r = c.post(API_URL, json=body, auth=creds, headers={"Idempotency-Key": str(uuid.uuid4())})
        if r.status_code >= 300:
            return {"ok": False, "error": f"Mobile Message error {r.status_code}: {r.text[:200]}"}
        data = r.json()
        sent = sum(1 for x in data.get("results", []) if x.get("status") == "success")
        return {"ok": sent > 0, "sent": sent, "cost": data.get("total_cost")}
    except (httpx.HTTPError, ValueError) as e:
        return {"ok": False, "error": str(e)[:200]}
