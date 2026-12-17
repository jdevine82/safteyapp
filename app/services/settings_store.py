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
    # 5 x 5 risk matrix for SWMS. PLACEHOLDER bands and wording until the bands from the
    # Border to Border SWMS template are confirmed. Score = likelihood x consequence.
    "risk_matrix": {
        "likelihood": [
            {"letter": "E", "label": "Rare", "text": "Could happen only in exceptional circumstances"},
            {"letter": "D", "label": "Unlikely", "text": "Could happen but not expected"},
            {"letter": "C", "label": "Possible", "text": "Might happen at some time"},
            {"letter": "B", "label": "Likely", "text": "Will probably happen on most jobs"},
            {"letter": "A", "label": "Almost certain", "text": "Expected to happen"},
        ],
        "consequence": [
            {"label": "Minor", "people": "First aid only", "business": "Damage under $1,000 (placeholder)"},
            {"label": "Moderate", "people": "Medical treatment, no lost time", "business": "$1,000 to $10,000 (placeholder)"},
            {"label": "Major", "people": "Lost time injury", "business": "$10,000 to $50,000 (placeholder)"},
            {"label": "Severe", "people": "Serious injury or illness, hospital", "business": "$50,000 to $250,000 (placeholder)"},
            {"label": "Catastrophic", "people": "Death or permanent disability", "business": "Over $250,000 (placeholder)"},
        ],
        "bands": {"low_max": 4, "medium_max": 9, "high_max": 16},
        # highest after-controls band allowed without a written reason for the approver
        "max_after_without_reason": "medium",
    },
    # how far each control level lowers the rating (placeholders to set with the business)
    "control_effects": {"eliminate": 4, "substitute": 2, "isolate": 2, "engineer": 1,
                        "administrative": 1, "ppe": 1, "admin_ppe_cap": 1},
    # High-risk construction work categories, stored here so they can change with the regulation.
    # Wording to be confirmed against the WHS Regulation 2025.
    "high_risk_categories": [
        "Risk of a person falling more than 2 metres",
        "Work on or near energised electrical installations or services",
        "Work on a telecommunication tower",
        "Demolition of an element of a structure that is load-bearing",
        "Work likely to involve disturbing asbestos",
        "Temporary load-bearing support for structural alterations or repairs",
        "Work in or near a confined space",
        "Work in or near a shaft or trench deeper than 1.5 metres, or a tunnel",
        "Use of explosives",
        "Work on or near pressurised gas distribution mains or piping",
        "Work on or near chemical, fuel or refrigerant lines",
        "Work in an area that may have a contaminated or flammable atmosphere",
        "Tilt-up or precast concrete",
        "Work on, in or adjacent to a road, railway, shipping lane or other traffic corridor in use",
        "Work in an area with movement of powered mobile plant",
        "Work in areas with artificial extremes of temperature",
        "Work in or near water or other liquid with a risk of drowning",
        "Diving work",
    ],
    "legislation": {
        "act": "Work Health and Safety Act 2011 (NSW)",
        "regulation": "Work Health and Safety Regulation 2025 (NSW)",
        "risk_standard": "AS/NZS ISO 31000 Risk management (to confirm)",
    },
    "swms_checklist_options": {
        "ppe": ["Safety boots", "Hard hat", "Safety glasses", "Hearing protection", "Gloves", "Hi-vis clothing",
                "P2 mask", "Harness", "Sun protection", "Insulated gloves"],
        "licences": ["Electrical licence", "ARC refrigerant handling licence", "White card (general construction)",
                     "Working at heights", "EWP licence (WP)", "Forklift licence (LF)", "Confined space", "First aid"],
        "permits": ["Hot work", "Confined space entry", "Working at heights", "Isolation and lock-out tag-out",
                    "Energised electrical work"],
        "training": ["Site induction", "Ladder safety", "Asbestos awareness", "Manual handling"],
        "sds": [],
        "plant": ["Ladder", "Scissor lift", "Boom EWP", "Scaffold", "Power tools", "Brazing kit", "Vacuum pump",
                  "Recovery unit", "Nitrogen cylinder"],
    },
    "swms_sign_statement": (
        "I have been consulted on this SWMS, I have read and understood it, I hold the qualifications and "
        "licences needed for my part of the work, and I will stop work if the controls are not applied."),
    # Licence kinds for the register and their usual expiry rule
    "licence_kinds": {
        "electrical": {"label": "Electrical licence", "expires": True},
        "arc": {"label": "ARC refrigerant handling licence", "expires": True},
        "white_card": {"label": "White card (general construction induction)", "expires": False},
        "heights": {"label": "Working at heights certificate", "expires": False},
        "ewp": {"label": "EWP licence (WP)", "expires": True},
        "forklift": {"label": "Forklift licence (LF)", "expires": True},
        "confined": {"label": "Confined space", "expires": True},
        "first_aid": {"label": "First aid", "expires": True},
        "driver": {"label": "Driver licence", "expires": True},
        "other": {"label": "Other", "expires": True},
    },
    "author_cannot_approve_swms": False,
    "swms_review_months": 12,
    "licence_reminder_days": [60, 30],
    "guest_link_days": 14,
    # Equipment kinds and default check intervals. Test and tag on construction sites is every
    # 3 months under AS/NZS 3760 (to confirm); ladders and harnesses are inspected by the user and
    # periodically by a competent person (interval to confirm with the business).
    "equipment_kinds": {
        "power_tool": {"label": "Power tool", "check": "test_tag", "months": 3},
        "lead": {"label": "Extension lead or power board", "check": "test_tag", "months": 3},
        "rcd": {"label": "Portable RCD", "check": "test_tag", "months": 3},
        "ladder": {"label": "Ladder", "check": "inspection", "months": 6},
        "harness": {"label": "Harness or lanyard", "check": "inspection", "months": 6},
        "anchor": {"label": "Portable roof anchor", "check": "inspection", "months": 12},
        "ewp": {"label": "EWP or scissor lift", "check": "inspection", "months": 12},
        "gas": {"label": "Gas cylinder or regulator", "check": "inspection", "months": 12},
        "test_instrument": {"label": "Test instrument (calibration)", "check": "inspection", "months": 12},
        "other": {"label": "Other", "check": "inspection", "months": 12},
    },
    "equipment_due_soon_days": 14,
    "sds_max_age_years": 5,
    # SOGs and competency sign-offs (placeholders to confirm with the business)
    "author_cannot_approve_sogs": False,
    "sog_ack_statement": "I have read this SOG and will follow it. If I can't follow it on a job, I will stop and talk to my supervisor.",
    "competency_pass_mark": 100,
    "competency_statement": "I understand the hazards and how to use this safely.",
    "competency_reminder_days": [30],
    # form builder and permits
    "author_cannot_approve_forms": False,
    "permit_issuer_not_requester": True,
    # working at heights (placeholders to confirm with the business). Minimum anchor ratings per person
    # follow the usual AS/NZS 1891.4 figures: 12 kN restraint, 15 kN fall arrest.
    "anchor_min_kn": {"restraint": 12, "arrest": 15},
    "anchor_inspection_months": 12,
    "rescuer_competency_item": "Rescue from height",
    # AI (Claude). The key itself is an encrypted Secret, never a setting.
    "ai_enabled": True,
    "ai_model": "claude-opus-5-5",
    "ai_daily_limit": 100,  # whole company, per day
    "ai_user_daily_limit": 20,  # each person, per day
    "ai_monthly_limit_usd": 30,  # PLACEHOLDER until Jason confirms
    # learning from past use: a habit becomes a candidate for the library at this many jobs and workers
    "learning_min_jobs": 5,
    "learning_min_workers": 2,
    "learning_stale_months": 12,
    "checkin": {
        "default_interval_minutes": 60,
        "grace_minutes": 5,
        "layer_wait_minutes": 2,
    },
    "incident_retention_years": 5,
    "quick_take5_seconds": 20,  # a Take 5 identical to the last one, done faster than this, is flagged
    "alert_emails": True,
    "sms_sender": None,
    "sm8_queues": [],        # [{uuid, name}] from the last ServiceM8 sync
    "sm8_queue_users": {},   # {queue_uuid: user_id or null}; Admin's choices, override name matching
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
