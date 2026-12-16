"""Company settings with defaults. Values are editable by admins and logged."""
from copy import deepcopy

from sqlalchemy.orm import Session as DbSession

from ..models import Setting

DEFAULTS: dict = {
    "letterhead": {
        "business_name": "Border to Border",
        "tagline": "We make it happen",
        "address": "",
        "phone": "",
        "abn": "",
        "licence_numbers": "",
        "logo_file_id": None,
    },
    # Placeholder bands until Jason sends the bands from the SWMS template.
    "risk": {
        "residual_needs_supervisor": "high",  # this level or above needs a supervisor to acknowledge
    },
    "author_cannot_approve_swms": True,
    "swms_review_months": 12,
    "licence_reminder_days": [60, 30],
    "ai_daily_limit": 100,
    "ai_monthly_limit_usd": 30,
    "checkin": {
        "default_interval_minutes": 60,
        "grace_minutes": 5,
        "layer_wait_minutes": 2,
    },
    "incident_retention_years": 5,
    "quick_take5_seconds": 20,  # a Take 5 identical to the last one, done faster than this, is flagged
    "alert_emails": True,
    "sms_sender": None,
}


def get_setting(db: DbSession, key: str):
    row = db.get(Setting, key)
    default = deepcopy(DEFAULTS.get(key))
    if row is None:
        return default
    if isinstance(default, dict) and isinstance(row.value, dict):
        default.update(row.value)
        return default
    return row.value


def set_setting(db: DbSession, key: str, value) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def next_counter(db: DbSession, name: str) -> int:
    """Simple counter stored in settings, locked for update (used for Take 5 numbers)."""
    from sqlalchemy import select
    key = f"counter:{name}"
    row = db.execute(select(Setting).where(Setting.key == key).with_for_update()).scalar_one_or_none()
    if row is None:
        row = Setting(key=key, value=1)
        db.add(row)
        db.flush()
        return 1
    row.value = int(row.value) + 1
    db.flush()
    return row.value
