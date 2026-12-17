"""Database tables."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


TS = DateTime(timezone=True)

ROLES = ("worker", "supervisor", "admin")
CONTROL_LEVELS = ("eliminate", "substitute", "isolate", "engineer", "administrative", "ppe")


# ---------------------------------------------------------------- people and login
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(20), default="worker")
    is_apprentice: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    must_set_password: Mapped[bool] = mapped_column(Boolean, default=True)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    can_approve_swms: Mapped[bool] = mapped_column(Boolean, default=False)
    can_approve_sogs: Mapped[bool] = mapped_column(Boolean, default=False)
    can_approve_forms: Mapped[bool] = mapped_column(Boolean, default=False)
    sm8_staff_uuid: Mapped[str | None] = mapped_column(String(64), index=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(TS)
    prefs: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)

    @property
    def needs_mfa(self) -> bool:
        return self.role in ("supervisor", "admin")


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf: Mapped[str] = mapped_column(String(64))
    mfa_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    admin_active_at: Mapped[datetime | None] = mapped_column(TS)  # admin pages re-lock when idle
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    last_seen: Mapped[datetime] = mapped_column(TS, default=now)
    expires_at: Mapped[datetime] = mapped_column(TS)
    user_agent: Mapped[str | None] = mapped_column(String(300))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    user: Mapped[User] = relationship()


class LoginToken(Base):
    """One-time tokens for setting or resetting a password."""
    __tablename__ = "login_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(20))  # set_password | reset_password
    expires_at: Mapped[datetime] = mapped_column(TS)
    used_at: Mapped[datetime | None] = mapped_column(TS)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class Notification(Base):
    """In-app notification list; push and email are best-effort copies of these."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str | None] = mapped_column(String(300))
    urgent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    read_at: Mapped[datetime | None] = mapped_column(TS)


# ---------------------------------------------------------------- settings
class Setting(Base):
    """Company settings as key -> JSON value (letterhead, risk bands, limits...)."""
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)


class Secret(Base):
    """Encrypted secrets such as the ServiceM8 API key. Never sent to a phone."""
    __tablename__ = "secrets"
    name: Mapped[str] = mapped_column(String(60), primary_key=True)
    value_enc: Mapped[str] = mapped_column(Text)
    last4: Mapped[str] = mapped_column(String(8))
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)
    last_tested_at: Mapped[datetime | None] = mapped_column(TS)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)


class StoredFile(Base):
    __tablename__ = "files"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    kind: Mapped[str] = mapped_column(String(30))  # photo | signature | pdf | logo | evidence
    rel_path: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    taken_at: Mapped[datetime | None] = mapped_column(TS)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


# ---------------------------------------------------------------- jobs (cached from ServiceM8)
class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    sm8_uuid: Mapped[str | None] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    sm8_uuid: Mapped[str | None] = mapped_column(String(64), unique=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id"))
    title: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="Work Order")
    scheduled_start: Mapped[datetime | None] = mapped_column(TS, index=True)
    task_type_id: Mapped[int | None] = mapped_column(ForeignKey("task_types.id"))
    nearest_hospital: Mapped[str | None] = mapped_column(String(200))
    emergency_contact: Mapped[str | None] = mapped_column(String(200))
    stop_work: Mapped[bool] = mapped_column(Boolean, default=False)
    stop_work_reason: Mapped[str | None] = mapped_column(Text)
    # ServiceM8 job queue the job sits in, and the app user whose queue it is (see Admin, ServiceM8 queues)
    queue_uuid: Mapped[str | None] = mapped_column(String(64), index=True)
    queue_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    synced_at: Mapped[datetime | None] = mapped_column(TS)
    client: Mapped[Client | None] = relationship()
    task_type: Mapped["TaskType | None"] = relationship()
    allocations: Mapped[list["JobAllocation"]] = relationship(cascade="all, delete-orphan")


class JobAllocation(Base):
    __tablename__ = "job_allocations"
    __table_args__ = (UniqueConstraint("job_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    sm8_uuid: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(10), default="sm8")  # sm8 | joined (picked from search) | manual


class Sm8Outbox(Base):
    """Records waiting to be pushed to ServiceM8 (PDF attachments and notes), with retry."""
    __tablename__ = "sm8_outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    kind: Mapped[str] = mapped_column(String(20))  # attachment | note
    file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    file_name: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    done_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


# ---------------------------------------------------------------- library
class TaskType(Base):
    __tablename__ = "task_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    high_risk: Mapped[bool] = mapped_column(Boolean, default=False)
    needs_roof_screens: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    required_licences: Mapped[list] = mapped_column(JSON, default=list)  # licence kinds checked at SWMS sign-on


class Hazard(Base):
    __tablename__ = "hazards"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60), default="other")
    hint: Mapped[str | None] = mapped_column(String(300))
    # approved | unchecked | rejected | retired | merged
    status: Mapped[str] = mapped_column(String(20), default="approved")
    added_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(20), default="library")  # library | worker | ai
    merged_into: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime | None] = mapped_column(TS, default=now)
    controls: Mapped[list["Control"]] = relationship(back_populates="hazard", order_by="Control.sort")


class TaskTypeHazard(Base):
    __tablename__ = "task_type_hazards"
    __table_args__ = (UniqueConstraint("task_type_id", "hazard_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_type_id: Mapped[int] = mapped_column(ForeignKey("task_types.id", ondelete="CASCADE"))
    hazard_id: Mapped[int] = mapped_column(ForeignKey("hazards.id", ondelete="CASCADE"))
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    required_reason: Mapped[str | None] = mapped_column(String(200))


class Control(Base):
    __tablename__ = "controls"
    id: Mapped[int] = mapped_column(primary_key=True)
    hazard_id: Mapped[int] = mapped_column(ForeignKey("hazards.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(300))
    level: Mapped[str] = mapped_column(String(20), default="administrative")
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    photo_required: Mapped[bool] = mapped_column(Boolean, default=False)
    # typical effect on the risk rating: lowers likelihood, lowers consequence, or neither
    effect: Mapped[str] = mapped_column(String(20), default="likelihood")
    sog_id: Mapped[int | None] = mapped_column(ForeignKey("sogs.id", use_alter=True, name="fk_controls_sog"))
    status: Mapped[str] = mapped_column(String(20), default="approved")  # as Hazard.status
    added_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(20), default="library")  # library | worker | ai
    merged_into: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime | None] = mapped_column(TS, default=now)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    hazard: Mapped[Hazard] = relationship(back_populates="controls")


class SuggestionRecord(Base):
    """Every suggestion shown and what the worker did with it. Used to improve suggestions and for the
    library review queue, never to score workers."""
    __tablename__ = "suggestion_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(TS, default=now)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    context: Mapped[str] = mapped_column(String(30))  # take5 | assistant
    context_id: Mapped[str | None] = mapped_column(String(64))
    item_type: Mapped[str] = mapped_column(String(20))  # hazard | control | task_type | form
    item_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20))  # rule | library | past_job | ai | user
    outcome: Mapped[str] = mapped_column(String(20))  # accepted | rejected | edited | added
    task_type_id: Mapped[int | None] = mapped_column(ForeignKey("task_types.id"))
    text: Mapped[str | None] = mapped_column(String(300))  # wording of an AI or custom item


class SuggestionPin(Base):
    """A supervisor pins a hazard or control to the top for a task type, or blocks it from being offered."""
    __tablename__ = "suggestion_pins"
    __table_args__ = (UniqueConstraint("task_type_id", "item_type", "item_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_type_id: Mapped[int] = mapped_column(ForeignKey("task_types.id", ondelete="CASCADE"), index=True)
    item_type: Mapped[str] = mapped_column(String(20))  # hazard | control
    item_id: Mapped[int] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(10))  # pin | block
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(TS, default=now)


class TaskPhrase(Base):
    """Words workers use for a task ("swap a fan"), learned from what they picked, so the
    home-screen box matches them next time."""
    __tablename__ = "task_phrases"
    __table_args__ = (UniqueConstraint("phrase", "task_type_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    phrase: Mapped[str] = mapped_column(String(300), index=True)
    task_type_id: Mapped[int] = mapped_column(ForeignKey("task_types.id", ondelete="CASCADE"))
    count: Mapped[int] = mapped_column(Integer, default=1)
    users: Mapped[list] = mapped_column(JSON, default=list)
    last_used: Mapped[datetime] = mapped_column(TS, default=now)


class AiCall(Base):
    """Counts every Claude API call, with tokens and estimated cost, for limits and the usage page."""
    __tablename__ = "ai_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(TS, default=now, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    model: Mapped[str] = mapped_column(String(60))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    purpose: Mapped[str | None] = mapped_column(String(30))  # photo | assistant | test
    error: Mapped[str | None] = mapped_column(String(300))


# ---------------------------------------------------------------- Take 5
class Take5(Base):
    __tablename__ = "take5s"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)  # made on the phone
    number: Mapped[int | None] = mapped_column(Integer, unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), index=True)
    location_text: Mapped[str | None] = mapped_column(String(300))
    task_type_id: Mapped[int | None] = mapped_column(ForeignKey("task_types.id"))
    task_text: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    signed_at: Mapped[datetime | None] = mapped_column(TS)  # phone clock
    received_at: Mapped[datetime] = mapped_column(TS, default=now)  # server clock
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float)
    what_is_different: Mapped[str | None] = mapped_column(Text)
    swms_or_permit_applies: Mapped[str | None] = mapped_column(String(20))  # no | yes | unsure
    decision: Mapped[str] = mapped_column(String(20))  # proceed | stop
    residual_risk: Mapped[str] = mapped_column(String(10))  # low | medium | high
    # submitted | awaiting_supervisor | part_complete | closed
    status: Mapped[str] = mapped_column(String(30), default="submitted")
    supervisor_ack_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    supervisor_ack_at: Mapped[datetime | None] = mapped_column(TS)
    supervisor_ack_note: Mapped[str | None] = mapped_column(Text)
    needs_cosign: Mapped[bool] = mapped_column(Boolean, default=False)
    cosigned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cosigned_at: Mapped[datetime | None] = mapped_column(TS)
    completed_offline: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    flagged_copy: Mapped[bool] = mapped_column(Boolean, default=False)
    letterhead: Mapped[dict] = mapped_column(JSON, default=dict)  # snapshot at submit
    pdf_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    user: Mapped[User] = relationship(foreign_keys=[user_id])
    job: Mapped[Job | None] = relationship()
    task_type: Mapped[TaskType | None] = relationship()
    hazards: Mapped[list["Take5Hazard"]] = relationship(cascade="all, delete-orphan", order_by="Take5Hazard.sort")
    photos: Mapped[list["Take5Photo"]] = relationship(cascade="all, delete-orphan")


class Take5Hazard(Base):
    __tablename__ = "take5_hazards"
    id: Mapped[int] = mapped_column(primary_key=True)
    take5_id: Mapped[str] = mapped_column(ForeignKey("take5s.id", ondelete="CASCADE"), index=True)
    hazard_id: Mapped[int | None] = mapped_column(ForeignKey("hazards.id"))
    name: Mapped[str] = mapped_column(String(200))
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(20))  # rule | library | past_job | ai | user
    residual_risk: Mapped[str] = mapped_column(String(10), default="low")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    controls: Mapped[list["Take5Control"]] = relationship(cascade="all, delete-orphan", order_by="Take5Control.sort")


class Take5Control(Base):
    __tablename__ = "take5_controls"
    id: Mapped[int] = mapped_column(primary_key=True)
    take5_hazard_id: Mapped[int] = mapped_column(ForeignKey("take5_hazards.id", ondelete="CASCADE"), index=True)
    control_id: Mapped[int | None] = mapped_column(ForeignKey("controls.id"))
    text: Mapped[str] = mapped_column(String(300))  # wording as signed
    level: Mapped[str] = mapped_column(String(20), default="administrative")
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(20))
    photo_required: Mapped[bool] = mapped_column(Boolean, default=False)
    photo_later: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Take5Photo(Base):
    __tablename__ = "take5_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    take5_id: Mapped[str] = mapped_column(ForeignKey("take5s.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id"))
    take5_control_id: Mapped[int | None] = mapped_column(ForeignKey("take5_controls.id"))
    kind: Mapped[str] = mapped_column(String(20), default="area")  # area | control


class Signature(Base):
    __tablename__ = "signatures"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(30), index=True)  # take5 | incident ...
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(120))  # e.g. "apprentice", "supervisor co-sign"
    signed_at: Mapped[datetime] = mapped_column(TS)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id"))


# ---------------------------------------------------------------- incidents and actions
class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # near_miss | injury | damage | hazard
    quick_form: Mapped[bool] = mapped_column(Boolean, default=False)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), index=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    occurred_at: Mapped[datetime] = mapped_column(TS)
    description: Mapped[str] = mapped_column(Text)
    people_involved: Mapped[str | None] = mapped_column(Text)
    notifiable: Mapped[str] = mapped_column(String(10), default="no")  # yes | unsure | no
    stop_work: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | investigating | closed
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    safework_called_by: Mapped[str | None] = mapped_column(String(120))
    safework_called_at: Mapped[datetime | None] = mapped_column(TS)
    safework_reference: Mapped[str | None] = mapped_column(String(120))
    insurer_due_at: Mapped[datetime | None] = mapped_column(TS)
    insurer_notified_at: Mapped[datetime | None] = mapped_column(TS)
    in_injury_register: Mapped[bool] = mapped_column(Boolean, default=False)
    cause: Mapped[str | None] = mapped_column(Text)
    witnesses: Mapped[str | None] = mapped_column(Text)
    what_changed: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    retain_until: Mapped[date | None] = mapped_column(Date)
    reporter: Mapped[User] = relationship()
    job: Mapped[Job | None] = relationship()
    photos: Mapped[list["IncidentPhoto"]] = relationship(cascade="all, delete-orphan")


class IncidentPhoto(Base):
    __tablename__ = "incident_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id"))


class CorrectiveAction(Base):
    __tablename__ = "corrective_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | done
    source_type: Mapped[str | None] = mapped_column(String(30))  # incident | take5 | manual
    source_id: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    done_at: Mapped[datetime | None] = mapped_column(TS)
    done_note: Mapped[str | None] = mapped_column(Text)
    escalated_at: Mapped[datetime | None] = mapped_column(TS)
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])


# ---------------------------------------------------------------- lone work
class CheckIn(Base):
    """A lone-worker check-in timer. Due times live here so they survive restarts."""
    __tablename__ = "checkins"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    started_at: Mapped[datetime] = mapped_column(TS, default=now)
    next_due_at: Mapped[datetime] = mapped_column(TS, index=True)
    last_checkin_at: Mapped[datetime | None] = mapped_column(TS)
    last_lat: Mapped[float | None] = mapped_column(Float)
    last_lng: Mapped[float | None] = mapped_column(Float)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    reminder_sent_for: Mapped[datetime | None] = mapped_column(TS)
    # none | alerting | acknowledged
    alert_state: Mapped[str] = mapped_column(String(20), default="none")
    alert_started_at: Mapped[datetime | None] = mapped_column(TS)
    alert_layer: Mapped[int] = mapped_column(Integer, default=0)  # 1 push, 2 sms, 3 call
    alert_layer_at: Mapped[datetime | None] = mapped_column(TS)
    acknowledged_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(TS)
    user: Mapped[User] = relationship(foreign_keys=[user_id])
    job: Mapped[Job | None] = relationship()


# ================================================================ phase 2a: SWMS and licences
class Licence(Base):
    """Licence and ticket register (electrical, white card, working at heights, ARC ...)."""
    __tablename__ = "licences"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40))  # key from LICENCE_KINDS setting
    number: Mapped[str | None] = mapped_column(String(80))
    issued_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)  # None = no expiry (e.g. working at heights)
    card_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(TS)
    reminded: Mapped[list] = mapped_column(JSON, default=list)  # reminder lead days already sent
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class Swms(Base):
    """A SWMS 'family'. Content lives in versions; a published version is never edited."""
    __tablename__ = "swms"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)  # BTB-SWMS-0001
    title: Mapped[str] = mapped_column(String(200))
    task_type_id: Mapped[int | None] = mapped_column(ForeignKey("task_types.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    current_version_id: Mapped[int | None] = mapped_column(ForeignKey("swms_versions.id", use_alter=True, name="fk_swms_current_version"))
    review_due: Mapped[date | None] = mapped_column(Date)
    review_flag: Mapped[str | None] = mapped_column(Text)  # why a review is needed (incident, near miss ...)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    task_type: Mapped[TaskType | None] = relationship()


class SwmsVersion(Base):
    __tablename__ = "swms_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    swms_id: Mapped[int] = mapped_column(ForeignKey("swms.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    # draft | submitted | approved | superseded | rejected (rejected goes back to draft)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)
    # header block (template): project or site, principal contractor, job task
    site: Mapped[str] = mapped_column(String(300), default="")
    principal_contractor: Mapped[str] = mapped_column(String(200), default="")
    job_task: Mapped[str] = mapped_column(Text, default="")
    # checklists: {"licences": [...], "sds": [...], "plant": [...], "training": [...], "permits": [...], "ppe": [...]}
    checklists: Mapped[dict] = mapped_column(JSON, default=dict)
    high_risk_categories: Mapped[list] = mapped_column(JSON, default=list)
    # site-specific factors: site_conditions, other_trades, access, weather, nearby_services,
    # emergency_arrangements, nearest_hospital
    site_factors: Mapped[dict] = mapped_column(JSON, default=dict)
    consulted: Mapped[list] = mapped_column(JSON, default=list)  # [{"name":..., "when":..., "comment":...}]
    # revision details
    revision_reason: Mapped[str | None] = mapped_column(String(40))
    revision_note: Mapped[str | None] = mapped_column(Text)
    revision_photo_ids: Mapped[list] = mapped_column(JSON, default=list)
    based_on_version_id: Mapped[int | None] = mapped_column(ForeignKey("swms_versions.id"))
    copied_from_swms_id: Mapped[int | None] = mapped_column(ForeignKey("swms.id"))
    # approval
    submitted_at: Mapped[datetime | None] = mapped_column(TS)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    decision_note: Mapped[str | None] = mapped_column(Text)
    # minor change (typo, wording): the approver ticks it and earlier sign-ons carry over
    minor: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    letterhead: Mapped[dict] = mapped_column(JSON, default=dict)  # snapshot at approval
    pdf_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    # Working at heights section (roof details and plan, fall controls, anchors, rescue plan); see services/roof.py
    roof: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    swms: Mapped[Swms] = relationship(foreign_keys=[swms_id])
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    steps: Mapped[list["SwmsStep"]] = relationship(cascade="all, delete-orphan", order_by="SwmsStep.sort")


class SwmsStep(Base):
    __tablename__ = "swms_steps"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("swms_versions.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(36), default=new_uuid)  # stable across versions, for "what changed"
    sort: Mapped[int] = mapped_column(Integer, default=0)
    activity: Mapped[str] = mapped_column(String(300))
    high_risk: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    changed: Mapped[bool] = mapped_column(Boolean, default=False)  # changed or added in this revision
    source: Mapped[str] = mapped_column(String(20), default="new")  # new | copied | library | ai
    hazards: Mapped[list["SwmsHazard"]] = relationship(cascade="all, delete-orphan", order_by="SwmsHazard.sort")


class SwmsHazard(Base):
    __tablename__ = "swms_hazards"
    id: Mapped[int] = mapped_column(primary_key=True)
    step_id: Mapped[int] = mapped_column(ForeignKey("swms_steps.id", ondelete="CASCADE"), index=True)
    hazard_id: Mapped[int | None] = mapped_column(ForeignKey("hazards.id"))
    name: Mapped[str] = mapped_column(String(200))
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    likelihood_before: Mapped[int] = mapped_column(Integer, default=3)
    consequence_before: Mapped[int] = mapped_column(Integer, default=3)
    likelihood_after: Mapped[int] = mapped_column(Integer, default=3)
    consequence_after: Mapped[int] = mapped_column(Integer, default=3)
    after_reason: Mapped[str | None] = mapped_column(Text)  # needed when after < what controls justify, or still high
    responsible: Mapped[str] = mapped_column(String(120), default="")
    monitor: Mapped[str] = mapped_column(Text, default="")  # how the controls are monitored and reviewed
    sort: Mapped[int] = mapped_column(Integer, default=0)
    controls: Mapped[list["SwmsControl"]] = relationship(cascade="all, delete-orphan", order_by="SwmsControl.sort")


class SwmsControl(Base):
    __tablename__ = "swms_controls"
    id: Mapped[int] = mapped_column(primary_key=True)
    swms_hazard_id: Mapped[int] = mapped_column(ForeignKey("swms_hazards.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(36), default=new_uuid)
    control_id: Mapped[int | None] = mapped_column(ForeignKey("controls.id"))
    text: Mapped[str] = mapped_column(String(300))
    level: Mapped[str] = mapped_column(String(20), default="administrative")
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    implement: Mapped[str] = mapped_column(Text, default="")  # how it is put in place
    photo_required: Mapped[bool] = mapped_column(Boolean, default=False)
    photo_timing: Mapped[str] = mapped_column(String(20), default="before_start")  # before_start | before_step | during
    sort: Mapped[int] = mapped_column(Integer, default=0)


class SwmsJob(Base):
    """Which SWMS applies to which job. The job always uses the SWMS's current approved version."""
    __tablename__ = "swms_jobs"
    __table_args__ = (UniqueConstraint("swms_id", "job_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    swms_id: Mapped[int] = mapped_column(ForeignKey("swms.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    linked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    linked_at: Mapped[datetime] = mapped_column(TS, default=now)
    swms: Mapped[Swms] = relationship()


class SwmsSignOn(Base):
    __tablename__ = "swms_signons"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("swms_versions.id"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    guest_link_id: Mapped[int | None] = mapped_column(ForeignKey("swms_guest_links.id"))
    name: Mapped[str] = mapped_column(String(120))
    company: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40))
    licence_number: Mapped[str | None] = mapped_column(String(80))
    licence_warnings: Mapped[list] = mapped_column(JSON, default=list)
    signature_id: Mapped[int] = mapped_column(ForeignKey("signatures.id"))
    signed_at: Mapped[datetime] = mapped_column(TS, default=now)
    # guests on a roof job upload their working at heights certificate; a supervisor checks it
    cert_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    cert_checked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cert_checked_at: Mapped[datetime | None] = mapped_column(TS)


class SwmsGuestLink(Base):
    __tablename__ = "swms_guest_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    swms_id: Mapped[int] = mapped_column(ForeignKey("swms.id"))
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    expires_at: Mapped[datetime] = mapped_column(TS)
    cancelled_at: Mapped[datetime | None] = mapped_column(TS)


class SwmsEvidence(Base):
    """Photo proof that a 'photo required' SWMS control is in place on a job, or a supervisor override."""
    __tablename__ = "swms_evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    control_key: Mapped[str] = mapped_column(String(36), index=True)  # SwmsControl.key (stable across versions)
    file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    override_reason: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(TS, default=now)


class SwmsRevisionRequest(Base):
    """A worker asks for a revision; the supervisor is told."""
    __tablename__ = "swms_revision_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    swms_id: Mapped[int] = mapped_column(ForeignKey("swms.id"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(TS, default=now)
    closed_at: Mapped[datetime | None] = mapped_column(TS)


class SwmsDelivery(Base):
    """Principal contractor copy: who received it and when."""
    __tablename__ = "swms_deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("swms_versions.id"))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    recipient: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(String(40))  # email | printed | shown on phone | other
    by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(TS, default=now)


# ================================================================ phase 2b: equipment and chemical registers
class Equipment(Base):
    """Equipment register: power tools, leads and RCDs (test and tag), ladders, harnesses, EWPs."""
    __tablename__ = "equipment"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30), default="power_tool")
    asset_tag: Mapped[str | None] = mapped_column(String(60), unique=True)
    serial: Mapped[str | None] = mapped_column(String(80))
    make_model: Mapped[str | None] = mapped_column(String(160))
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    location: Mapped[str | None] = mapped_column(String(160))  # e.g. "Ute 2", "Workshop"
    interval_months: Mapped[int] = mapped_column(Integer, default=3)
    next_due: Mapped[date | None] = mapped_column(Date, index=True)
    expires_on: Mapped[date | None] = mapped_column(Date)  # end of service life (e.g. harness, lanyard)
    status: Mapped[str] = mapped_column(String(20), default="in_service")  # in_service | out_of_service | retired
    notes: Mapped[str | None] = mapped_column(Text)
    reminded_for: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class EquipmentCheck(Base):
    """A test and tag result or an inspection."""
    __tablename__ = "equipment_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="test_tag")  # test_tag | inspection
    checked_on: Mapped[date] = mapped_column(Date)
    result: Mapped[str] = mapped_column(String(10))  # pass | fail
    tester: Mapped[str] = mapped_column(String(120))
    tester_licence: Mapped[str | None] = mapped_column(String(80))
    tag_colour: Mapped[str | None] = mapped_column(String(20))
    next_due: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    photo_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class Chemical(Base):
    """Chemical and refrigerant register with the safety data sheet."""
    __tablename__ = "chemicals"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="chemical")  # refrigerant | chemical | gas
    manufacturer: Mapped[str | None] = mapped_column(String(160))
    hazards: Mapped[str | None] = mapped_column(Text)  # e.g. corrosive, flammable (A2L)
    handling: Mapped[str | None] = mapped_column(Text)  # PPE and handling notes
    first_aid: Mapped[str | None] = mapped_column(Text)
    sds_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    sds_issued_on: Mapped[date | None] = mapped_column(Date)
    unit: Mapped[str] = mapped_column(String(20), default="kg")
    quantity: Mapped[float] = mapped_column(Float, default=0.0)
    location: Mapped[str | None] = mapped_column(String(160))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class ChemicalMovement(Base):
    """Stock in and out (refrigerant recovered, charged, bought). Quantity on the chemical is the running total."""
    __tablename__ = "chemical_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    chemical_id: Mapped[int] = mapped_column(ForeignKey("chemicals.id", ondelete="CASCADE"), index=True)
    change: Mapped[float] = mapped_column(Float)  # + in, - out
    reason: Mapped[str] = mapped_column(String(30))  # purchased | used | recovered | returned | stocktake
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"))
    note: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(TS, default=now)


# ---------------------------------------------------------------- SOGs (standard operating guidelines)
class Sog(Base):
    __tablename__ = "sogs"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)  # BTB-SOG-001
    title: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    current_version_id: Mapped[int | None] = mapped_column(ForeignKey("sog_versions.id", use_alter=True, name="fk_sogs_current_version"))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class SogVersion(Base):
    __tablename__ = "sog_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    sog_id: Mapped[int] = mapped_column(ForeignKey("sogs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | submitted | published | superseded
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)
    purpose: Mapped[str] = mapped_column(Text, default="")
    scope: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSON, default=list)  # [{"text":..., "warning":...}]
    ppe: Mapped[list] = mapped_column(JSON, default=list)
    equipment: Mapped[list] = mapped_column(JSON, default=list)
    hazard_ids: Mapped[list] = mapped_column(JSON, default=list)
    control_ids: Mapped[list] = mapped_column(JSON, default=list)  # library controls that say "follow this SOG"
    references: Mapped[str] = mapped_column(Text, default="")
    change_note: Mapped[str | None] = mapped_column(Text)
    # material change: everyone must re-acknowledge and linked competency sign-offs need a refresher
    material: Mapped[bool] = mapped_column(Boolean, default=True)
    effective_date: Mapped[date | None] = mapped_column(Date)
    submitted_at: Mapped[datetime | None] = mapped_column(TS)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    decision_note: Mapped[str | None] = mapped_column(Text)
    sog: Mapped[Sog] = relationship(foreign_keys=[sog_id])


class SogAck(Base):
    __tablename__ = "sog_acks"
    __table_args__ = (UniqueConstraint("version_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("sog_versions.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    acknowledged_at: Mapped[datetime] = mapped_column(TS, default=now)


# ---------------------------------------------------------------- competency sign-offs (pass-outs)
class CompetencyItem(Base):
    __tablename__ = "competency_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    sog_id: Mapped[int | None] = mapped_column(ForeignKey("sogs.id"))
    risk: Mapped[str] = mapped_column(String(10), default="low")  # low | high
    key_points: Mapped[list] = mapped_column(JSON, default=list)  # ["Isolate at the board", ...]
    video_url: Mapped[str | None] = mapped_column(String(500))
    # [{"q":..., "options":[...], "answer": 0, "why":..., "photo_id": null}]
    questions: Mapped[list] = mapped_column(JSON, default=list)
    questions_approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    questions_approved_at: Mapped[datetime | None] = mapped_column(TS)
    pass_mark: Mapped[int | None] = mapped_column(Integer)  # percent; None = the business default
    refresher_months: Mapped[int] = mapped_column(Integer, default=24)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class CompetencyAttempt(Base):
    __tablename__ = "competency_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("competency_items.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    answers: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[int] = mapped_column(Integer)  # percent
    passed: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


class CompetencySignoff(Base):
    __tablename__ = "competency_signoffs"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("competency_items.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # practical_due (high risk, quiz passed) | competent | needs_practice | superseded
    status: Mapped[str] = mapped_column(String(20), default="practical_due")
    sog_version_id: Mapped[int | None] = mapped_column(ForeignKey("sog_versions.id"))
    quiz_score: Mapped[int | None] = mapped_column(Integer)
    quiz_tries: Mapped[int] = mapped_column(Integer, default=1)
    quiz_at: Mapped[datetime | None] = mapped_column(TS)
    supervisor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    checks: Mapped[list] = mapped_column(JSON, default=list)  # [{"point":..., "told": true, "showed": true}]
    photo_id: Mapped[str | None] = mapped_column(ForeignKey("files.id"))
    note: Mapped[str | None] = mapped_column(Text)
    worker_signature_id: Mapped[int | None] = mapped_column(ForeignKey("signatures.id"))
    supervisor_signature_id: Mapped[int | None] = mapped_column(ForeignKey("signatures.id"))
    signed_off_at: Mapped[datetime | None] = mapped_column(TS)
    refresh_due: Mapped[date | None] = mapped_column(Date)
    refresh_flag: Mapped[str | None] = mapped_column(Text)  # e.g. "SOG changed (version 2)"
    reminded: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)


# ================================================================ phase 2d: form builder, pre-starts, toolbox talks, permits
class FormTemplate(Base):
    """A form built in the app (pre-start, inspection, toolbox talk, permit ...). Content lives in versions."""
    __tablename__ = "form_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="form")  # form | prestart | inspection | toolbox | permit
    description: Mapped[str] = mapped_column(Text, default="")
    task_type_ids: Mapped[list] = mapped_column(JSON, default=list)  # jobs of these task types need this form
    equipment_kinds: Mapped[list] = mapped_column(JSON, default=list)  # offered on equipment of these kinds
    schedule: Mapped[str] = mapped_column(String(10), default="none")  # none | daily | weekly
    on_home: Mapped[bool] = mapped_column(Boolean, default=False)
    permit_hours: Mapped[int] = mapped_column(Integer, default=8)  # how long an issued permit stays valid
    source: Mapped[str | None] = mapped_column(String(200))  # e.g. starter template attribution
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    current_version_id: Mapped[int | None] = mapped_column(ForeignKey("form_versions.id", use_alter=True, name="fk_form_templates_current_version"))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class FormVersion(Base):
    __tablename__ = "form_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("form_templates.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | submitted | published | superseded
    # [{"key","type","label","help","required","options":[...],"show_if":{"key","equals"},"on_no":{"photo","action","out_of_service"}}]
    fields: Mapped[list] = mapped_column(JSON, default=list)
    change_note: Mapped[str | None] = mapped_column(Text)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    updated_at: Mapped[datetime] = mapped_column(TS, default=now, onupdate=now)
    submitted_at: Mapped[datetime | None] = mapped_column(TS)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    decision_note: Mapped[str | None] = mapped_column(Text)
    template: Mapped[FormTemplate] = relationship(foreign_keys=[template_id])


class FormSubmission(Base):
    """A completed form. Keeps the version it was filled in on."""
    __tablename__ = "form_submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[int] = mapped_column(Integer, unique=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("form_templates.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("form_versions.id"))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), index=True)
    equipment_id: Mapped[int | None] = mapped_column(ForeignKey("equipment.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    answers: Mapped[dict] = mapped_column(JSON, default=dict)
    flagged: Mapped[list] = mapped_column(JSON, default=list)  # labels answered No / failed
    # submitted | requested (permit) | issued (permit) | closed (permit) | cancelled
    status: Mapped[str] = mapped_column(String(20), default="submitted")
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(TS, default=now)
    # permits
    issued_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    issued_at: Mapped[datetime | None] = mapped_column(TS)
    valid_to: Mapped[datetime | None] = mapped_column(TS)
    issue_note: Mapped[str | None] = mapped_column(Text)
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(TS)
    close_note: Mapped[str | None] = mapped_column(Text)
    letterhead: Mapped[dict] = mapped_column(JSON, default=dict)
    template: Mapped[FormTemplate] = relationship()
    version: Mapped[FormVersion] = relationship()
    user: Mapped[User] = relationship(foreign_keys=[user_id])
