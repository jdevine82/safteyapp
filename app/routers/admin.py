"""Admin: company settings, ServiceM8 key, server and usage page, audit log, library queue."""
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..audit import audit
from ..config import settings
from ..db import get_db
from ..deps import require_admin
from ..models import AiCall, AuditLog, Job, Secret, Sm8Outbox, StoredFile, User, now
from ..security import encrypt
from ..services import ai, servicem8, sms
from ..services.pdf import sample_pdf
from ..services.settings_store import get_setting, set_setting
from ..services.storage import clean_png, save_bytes

router = APIRouter(prefix="/api/admin", tags=["admin"])
SYD = ZoneInfo("Australia/Sydney")


class LetterheadIn(BaseModel):
    business_name: str
    tagline: str | None = None
    address: str = ""
    phone: str = ""
    abn: str = ""
    licence_numbers: str = ""


class OtherSettingsIn(BaseModel):
    author_cannot_approve_swms: bool | None = None
    author_cannot_approve_sogs: bool | None = None
    swms_review_months: int | None = None
    licence_reminder_days: list[int] | None = None
    ai_enabled: bool | None = None
    ai_model: str | None = None
    ai_daily_limit: int | None = None
    ai_user_daily_limit: int | None = None
    ai_monthly_limit_usd: float | None = None
    learning_min_jobs: int | None = None
    learning_min_workers: int | None = None
    residual_needs_supervisor: str | None = None
    checkin_default_interval_minutes: int | None = None
    checkin_grace_minutes: int | None = None
    checkin_layer_wait_minutes: int | None = None


class KeyIn(BaseModel):
    api_key: str


@router.get("/settings")
def get_settings(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    key = db.get(Secret, servicem8.SECRET_NAME)
    aikey = db.get(Secret, ai.SECRET_NAME)
    return {
        "letterhead": get_setting(db, "letterhead"),
        "servicem8": {"connected": bool(key), "last4": key.last4 if key else None,
                      "last_tested_at": key.last_tested_at.isoformat() if key and key.last_tested_at else None,
                      "last_test_ok": key.last_test_ok if key else None,
                      "last_sync": get_setting(db, "sm8_last_sync"),
                      "outbox_pending": db.scalar(select(func.count()).select_from(Sm8Outbox).where(Sm8Outbox.done_at.is_(None)))},
        "ai": {"connected": bool(aikey), "last4": aikey.last4 if aikey else None,
               "last_tested_at": aikey.last_tested_at.isoformat() if aikey and aikey.last_tested_at else None,
               "last_test_ok": aikey.last_test_ok if aikey else None,
               "models": [{"id": k, "label": v} for k, v in ai.MODEL_LABELS.items()]},
        "sms": {"configured": bool(db.get(Secret, sms.SECRET_NAME)), "sender": get_setting(db, "sms_sender")},
        "other": {"author_cannot_approve_swms": get_setting(db, "author_cannot_approve_swms"),
                  "author_cannot_approve_sogs": get_setting(db, "author_cannot_approve_sogs"),
                  "swms_review_months": get_setting(db, "swms_review_months"),
                  "licence_reminder_days": get_setting(db, "licence_reminder_days"),
                  "ai_enabled": get_setting(db, "ai_enabled"),
                  "ai_model": get_setting(db, "ai_model"),
                  "ai_daily_limit": get_setting(db, "ai_daily_limit"),
                  "ai_user_daily_limit": get_setting(db, "ai_user_daily_limit"),
                  "ai_monthly_limit_usd": get_setting(db, "ai_monthly_limit_usd"),
                  "learning_min_jobs": get_setting(db, "learning_min_jobs"),
                  "learning_min_workers": get_setting(db, "learning_min_workers"),
                  "residual_needs_supervisor": get_setting(db, "risk")["residual_needs_supervisor"],
                  "checkin_default_interval_minutes": get_setting(db, "checkin")["default_interval_minutes"],
                  "checkin_grace_minutes": get_setting(db, "checkin")["grace_minutes"],
                  "checkin_layer_wait_minutes": get_setting(db, "checkin")["layer_wait_minutes"]},
    }


@router.put("/letterhead")
def put_letterhead(body: LetterheadIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    lh = get_setting(db, "letterhead")
    before = dict(lh)
    lh.update({k: (v or "").strip() for k, v in body.model_dump().items() if v is not None})
    set_setting(db, "letterhead", lh)
    audit(db, admin.id, "settings.letterhead", "settings", "letterhead", request, before=before, after=lh)
    db.commit()
    return lh


@router.post("/logo")
async def upload_logo(request: Request, file: UploadFile = File(...), admin: User = Depends(require_admin),
                      db: DbSession = Depends(get_db)):
    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(400, "Logo must be under 5 MB.")
    try:
        png = clean_png(data)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Upload a PNG or JPG logo.")
    f = save_bytes(db, png, kind="logo", mime="image/png", ext=".png", user_id=admin.id)
    lh = get_setting(db, "letterhead")
    lh["logo_file_id"] = f.id
    set_setting(db, "letterhead", lh)
    audit(db, admin.id, "settings.logo", "file", f.id, request)
    db.commit()
    return lh


@router.delete("/logo")
def remove_logo(request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    lh = get_setting(db, "letterhead")
    lh["logo_file_id"] = None
    set_setting(db, "letterhead", lh)
    audit(db, admin.id, "settings.logo_removed", "settings", "letterhead", request)
    db.commit()
    return lh


@router.post("/letterhead/preview")
def preview(body: LetterheadIn, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    lh = get_setting(db, "letterhead")
    lh.update(body.model_dump(exclude_none=True))
    logo = db.get(StoredFile, lh["logo_file_id"]) if lh.get("logo_file_id") else None
    return Response(sample_pdf(lh, logo), media_type="application/pdf")


@router.put("/other-settings")
def put_other(body: OtherSettingsIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    ch = body.model_dump(exclude_none=True)
    if "residual_needs_supervisor" in ch:
        if ch["residual_needs_supervisor"] not in ("medium", "high"):
            raise HTTPException(400, "Choose medium or high.")
        r = get_setting(db, "risk")
        r["residual_needs_supervisor"] = ch.pop("residual_needs_supervisor")
        set_setting(db, "risk", r)
    ci_limits = {"checkin_default_interval_minutes": ("default_interval_minutes", 10, 240),
                 "checkin_grace_minutes": ("grace_minutes", 1, 60),
                 "checkin_layer_wait_minutes": ("layer_wait_minutes", 1, 30)}
    if any(k in ch for k in ci_limits):
        c = get_setting(db, "checkin")
        for k, (key, lo, hi) in ci_limits.items():
            if k in ch:
                c[key] = max(lo, min(hi, int(ch.pop(k))))
        set_setting(db, "checkin", c)
    if "ai_model" in ch and ch["ai_model"] not in ai.MODEL_LABELS:
        raise HTTPException(400, "Choose one of the listed models.")
    for k in ("ai_daily_limit", "ai_user_daily_limit", "learning_min_jobs", "learning_min_workers"):
        if k in ch:
            ch[k] = max(0 if k.startswith("ai_") else 1, min(10000, int(ch[k])))
    if "ai_monthly_limit_usd" in ch:
        ch["ai_monthly_limit_usd"] = max(0.0, float(ch["ai_monthly_limit_usd"]))
    for k, v in ch.items():
        set_setting(db, k, v)
    audit(db, admin.id, "settings.other", "settings", None, request, changes=body.model_dump(exclude_none=True))
    db.commit()
    return get_settings(admin, db)["other"]


# ---------------------------------------------------------------- ServiceM8 key
@router.put("/servicem8-key")
def put_key(body: KeyIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    key = body.api_key.strip()
    if len(key) < 10:
        raise HTTPException(400, "That doesn't look like a ServiceM8 API key.")
    s = db.get(Secret, servicem8.SECRET_NAME)
    action = "servicem8.key_replaced" if s else "servicem8.key_added"
    if not s:
        s = Secret(name=servicem8.SECRET_NAME, value_enc="", last4="")
        db.add(s)
    s.value_enc = encrypt(key)
    s.last4 = key[-4:]
    s.last_tested_at = None
    s.last_test_ok = None
    audit(db, admin.id, action, "secret", servicem8.SECRET_NAME, request, last4=key[-4:])
    db.commit()
    return {"connected": True, "last4": s.last4}


@router.delete("/servicem8-key")
def delete_key(request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    s = db.get(Secret, servicem8.SECRET_NAME)
    if s:
        db.delete(s)
        audit(db, admin.id, "servicem8.key_removed", "secret", servicem8.SECRET_NAME, request)
        db.commit()
    return {"connected": False}


@router.post("/servicem8-test")
def test_key(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    s = db.get(Secret, servicem8.SECRET_NAME)
    key = servicem8.get_key(db)
    if not s or not key:
        raise HTTPException(400, "Save a ServiceM8 API key first.")
    c = servicem8.Sm8(key)
    try:
        c.test()
        ok, msg = True, "Connected to ServiceM8."
    except Exception as e:  # noqa: BLE001
        ok, msg = False, str(e)[:200]
    finally:
        c.close()
    s.last_tested_at = now()
    s.last_test_ok = ok
    db.commit()
    return {"ok": ok, "message": msg}


@router.post("/servicem8-sync")
def sync_now(request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    result = servicem8.sync(db)
    set_setting(db, "sm8_last_sync", {"at": now().isoformat(), **result})
    audit(db, admin.id, "servicem8.sync", None, None, request, result=result)
    db.commit()
    return result


@router.get("/servicem8-queues")
def get_queues(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    """ServiceM8 job queues and whose queue each is (matched by name unless Admin chose)."""
    queues = get_setting(db, "sm8_queues") or []
    chosen = get_setting(db, "sm8_queue_users") or {}
    owners = servicem8.match_queues(db, queues)
    counts = dict(db.execute(select(Job.queue_uuid, func.count()).where(Job.queue_uuid.is_not(None))
                             .group_by(Job.queue_uuid)).all())
    users = [{"id": u.id, "name": u.name} for u in db.scalars(select(User).where(User.active.is_(True)).order_by(User.name))]
    return {"queues": [{**q, "user_id": owners.get(q["uuid"]), "chosen": q["uuid"] in chosen,
                        "jobs": counts.get(q["uuid"], 0)} for q in queues], "users": users}


class QueueUserIn(BaseModel):
    queue_uuid: str
    user_id: int | None = None
    auto: bool = False  # true: forget Admin's choice and match by name again


@router.put("/servicem8-queues")
def put_queue(body: QueueUserIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    queues = {q["uuid"] for q in get_setting(db, "sm8_queues") or []}
    if body.queue_uuid not in queues:
        raise HTTPException(404, "Queue not found. Sync jobs first.")
    if body.user_id is not None and not db.get(User, body.user_id):
        raise HTTPException(400, "Unknown person.")
    chosen = dict(get_setting(db, "sm8_queue_users") or {})
    if body.auto:
        chosen.pop(body.queue_uuid, None)
    else:
        chosen[body.queue_uuid] = body.user_id
    set_setting(db, "sm8_queue_users", chosen)
    db.flush()
    servicem8.apply_queue_users(db)
    audit(db, admin.id, "servicem8.queue_owner", "sm8_queue", body.queue_uuid, request,
          owner_user_id=body.user_id, auto=body.auto)
    db.commit()
    return get_queues(admin, db)


# ---------------------------------------------------------------- Claude (AI) key
@router.put("/ai-key")
def put_ai_key(body: KeyIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    key = body.api_key.strip()
    if not key.startswith("sk-ant-") or len(key) < 20:
        raise HTTPException(400, "That doesn't look like a Claude API key. It starts with sk-ant-.")
    s = db.get(Secret, ai.SECRET_NAME)
    action = "ai.key_replaced" if s else "ai.key_added"
    if not s:
        s = Secret(name=ai.SECRET_NAME, value_enc="", last4="")
        db.add(s)
    s.value_enc = encrypt(key)
    s.last4 = key[-4:]
    s.last_tested_at = None
    s.last_test_ok = None
    audit(db, admin.id, action, "secret", ai.SECRET_NAME, request, last4=key[-4:])
    db.commit()
    return {"connected": True, "last4": s.last4}


@router.delete("/ai-key")
def delete_ai_key(request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    s = db.get(Secret, ai.SECRET_NAME)
    if s:
        db.delete(s)
        audit(db, admin.id, "ai.key_removed", "secret", ai.SECRET_NAME, request)
        db.commit()
    return {"connected": False}


class _Pong(BaseModel):
    ok: bool


@router.post("/ai-test")
def test_ai_key(request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    s = db.get(Secret, ai.SECRET_NAME)
    if not s:
        raise HTTPException(400, "Save a Claude API key first.")
    try:
        ai.ask(db, admin, "test", "Reply with ok true.", [{"type": "text", "text": "Connection test."}], _Pong,
               max_tokens=1000, check_limits=False)
        ok, msg = True, f"Connected to Claude ({get_setting(db, 'ai_model')})."
    except ai.AiUnavailable as e:
        ok, msg = False, str(e)
    s.last_tested_at = now()
    s.last_test_ok = ok
    audit(db, admin.id, "ai.key_tested", "secret", ai.SECRET_NAME, request, ok=ok)
    db.commit()
    return {"ok": ok, "message": msg}


# ---------------------------------------------------------------- server and usage
def _level(pct: float | None) -> str:
    if pct is None:
        return "unknown"
    return "red" if pct >= 90 else "amber" if pct >= 80 else "ok"


@router.get("/server")
def server(admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    stats, stats_error = None, None
    try:
        stats = json.loads(settings.server_stats_file.read_text())
    except FileNotFoundError:
        stats_error = "The server stats script hasn't run yet (see deploy/server-stats.sh)."
    except (OSError, ValueError) as e:
        stats_error = f"Couldn't read server stats: {e}"
    checks = {}
    if stats:
        checks = {"disk": _level(stats.get("disk_used_pct")), "memory": _level(stats.get("mem_used_pct"))}
        b = stats.get("last_backup_at")
        if b:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(b)
            checks["backup"] = "red" if age > timedelta(hours=48) else "amber" if age > timedelta(hours=26) else "ok"
        if not stats.get("last_backup_offsite", True):
            checks["backup"] = "amber"
        cd = stats.get("cert_days_left")
        if cd is not None:
            checks["certificate"] = "red" if cd < 7 else "amber" if cd < 20 else "ok"
    worst = "red" if "red" in checks.values() else "amber" if "amber" in checks.values() else "ok"

    t = datetime.now(SYD)
    day0 = t.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    month0 = t.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    calls_today = db.scalar(select(func.count()).select_from(AiCall).where(AiCall.at >= day0))
    calls_month = db.scalar(select(func.count()).select_from(AiCall).where(AiCall.at >= month0))
    failed_month = db.scalar(select(func.count()).select_from(AiCall).where(AiCall.at >= month0, AiCall.ok.is_(False)))
    spend = db.scalar(select(func.coalesce(func.sum(AiCall.cost_usd), 0.0)).where(AiCall.at >= month0))
    return {"status": "unknown" if not stats else worst, "stats": stats, "stats_error": stats_error, "checks": checks,
            "ai": {"calls_today": calls_today, "daily_limit": get_setting(db, "ai_daily_limit"),
                   "calls_month": calls_month, "failed_month": failed_month,
                   "spend_month_usd_estimate": round(float(spend), 2),
                   "monthly_limit_usd": get_setting(db, "ai_monthly_limit_usd"),
                   "user_daily_limit": get_setting(db, "ai_user_daily_limit"),
                   "model": get_setting(db, "ai_model"), "enabled": get_setting(db, "ai_enabled"),
                   "key_saved": bool(db.get(Secret, ai.SECRET_NAME)),
                   "by_purpose": {p or "other": n for p, n in db.execute(
                       select(AiCall.purpose, func.count()).where(AiCall.at >= month0).group_by(AiCall.purpose))},
                   "console_billing_url": "https://console.anthropic.com/settings/billing"}}


# ---------------------------------------------------------------- audit log
@router.get("/audit")
def audit_list(limit: int = 100, before_id: int | None = None, action: str | None = None,
               admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500))
    if before_id:
        q = q.where(AuditLog.id < before_id)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    names = {u.id: u.name for u in db.scalars(select(User))}
    return [{"id": a.id, "at": a.at.isoformat(), "who": names.get(a.user_id, "system"), "action": a.action,
             "entity": a.entity, "entity_id": a.entity_id, "detail": a.detail} for a in db.scalars(q)]


# ---------------------------------------------------------------- SMS (Mobile Message)
class SmsIn(BaseModel):
    username: str
    password: str
    sender: str


@router.put("/sms")
def put_sms(body: SmsIn, request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    if not body.username.strip() or not body.password.strip() or not body.sender.strip():
        raise HTTPException(400, "Enter the API username, password and sender ID.")
    s = db.get(Secret, sms.SECRET_NAME)
    if not s:
        s = Secret(name=sms.SECRET_NAME, value_enc="", last4="")
        db.add(s)
    s.value_enc = encrypt(json.dumps({"username": body.username.strip(), "password": body.password.strip()}))
    s.last4 = body.password.strip()[-4:]
    set_setting(db, "sms_sender", body.sender.strip())
    audit(db, admin.id, "sms.credentials_saved", "secret", sms.SECRET_NAME, request)
    db.commit()
    return {"configured": True, "sender": body.sender.strip()}


@router.delete("/sms")
def delete_sms(request: Request, admin: User = Depends(require_admin), db: DbSession = Depends(get_db)):
    s = db.get(Secret, sms.SECRET_NAME)
    if s:
        db.delete(s)
        audit(db, admin.id, "sms.credentials_removed", "secret", sms.SECRET_NAME, request)
        db.commit()
    return {"configured": False}


class SmsTestIn(BaseModel):
    phone: str | None = None  # defaults to the admin's own mobile


@router.post("/sms-test")
def test_sms(request: Request, body: SmsTestIn | None = None, admin: User = Depends(require_admin),
             db: DbSession = Depends(get_db)):
    phone = re.sub(r"[\s()-]", "", (body.phone if body and body.phone else admin.phone) or "")
    if not phone:
        raise HTTPException(400, "Type a mobile number to send the test to.")
    if not re.fullmatch(r"(\+?61|0)4\d{8}", phone):
        raise HTTPException(400, "That doesn't look like an Australian mobile number (04xx xxx xxx).")
    r = sms.send_sms(db, [phone], "Test from Border to Border Safety. SMS alerts are working.", ref="test")
    audit(db, admin.id, "sms.test", None, None, request, ok=r.get("ok"), to_last3=phone[-3:])
    db.commit()
    return r


# ---------------------------------------------------------------- public branding (login screen)
public = APIRouter(tags=["branding"])


@public.get("/api/branding")
def branding(db: DbSession = Depends(get_db)):
    from ..security import sign_file_link
    lh = get_setting(db, "letterhead")
    return {"business_name": lh.get("business_name"), "tagline": lh.get("tagline"),
            "logo": sign_file_link(lh["logo_file_id"], ttl_seconds=86400) if lh.get("logo_file_id") else None}
