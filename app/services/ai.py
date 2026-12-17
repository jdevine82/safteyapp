"""Claude API calls, with limits and cost tracking.

Rules that keep AI an aid and never the decision-maker:
- Only the server calls Claude, with a key stored encrypted in the database.
- Every call is counted (AiCall) with its tokens and an estimated cost.
- A per-person daily limit, a company daily limit and a monthly spend limit apply. Over a limit,
  or if Claude is unreachable, callers get AiUnavailable and fall back to the library alone.
- Photos are re-encoded first, which strips EXIF data including GPS. Client names and addresses
  are never sent.
"""
from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone
from typing import TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession

from ..models import AiCall, Secret, User
from ..security import decrypt
from .settings_store import get_setting

log = logging.getLogger(__name__)
SECRET_NAME = "anthropic_api_key"
SYD = ZoneInfo("Australia/Sydney")
T = TypeVar("T", bound=BaseModel)

# US$ per million tokens (input, output), from Anthropic's published prices (checked 2026-12).
# Used only for the estimate on the usage page; the real bill is in the Claude Console.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
MODEL_LABELS = {
    "claude-opus-5-5": "Claude Opus 5.5 (best suggestions)",
    "claude-sonnet-5-5": "Claude Sonnet 5.5 (about half the cost)",
    "claude-haiku-5-5": "Claude Haiku 5.5 (cheapest, simpler suggestions)",
}
# Models that accept the server-side refusal fallback (re-runs a declined request on another model).
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

DISCLAIMER = ("AI suggestions can miss hazards or get them wrong. Check the site yourself. "
              "You and your supervisor are responsible for the Take 5 and SWMS.")


class AiUnavailable(Exception):
    """AI can't be used right now; the reason is safe to show to the worker."""


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
    return round(input_tokens / 1e6 * pin + output_tokens / 1e6 * pout, 6)


def get_key(db: DbSession) -> str | None:
    s = db.get(Secret, SECRET_NAME)
    return decrypt(s.value_enc) if s else None


def _bounds():
    t = datetime.now(SYD)
    day0 = t.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    month0 = t.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return day0, month0


def usage(db: DbSession, user: User | None = None) -> dict:
    day0, month0 = _bounds()
    out = {
        "calls_today": db.scalar(select(func.count()).select_from(AiCall).where(AiCall.at >= day0)) or 0,
        "spend_month": float(db.scalar(select(func.coalesce(func.sum(AiCall.cost_usd), 0.0)).where(AiCall.at >= month0)) or 0),
    }
    if user is not None:
        out["mine_today"] = db.scalar(select(func.count()).select_from(AiCall).where(
            AiCall.at >= day0, AiCall.user_id == user.id,
            or_(AiCall.purpose.is_(None), AiCall.purpose != "test"))) or 0
    return out


def status(db: DbSession, user: User) -> dict:
    """Whether AI can be used by this person now, and if not, why (shown on the phone)."""
    if not get_setting(db, "ai_enabled"):
        return {"available": False, "reason": "AI suggestions are turned off in Admin settings."}
    if not db.get(Secret, SECRET_NAME):
        return {"available": False, "reason": "AI isn't set up yet. An admin adds the Claude API key in Admin settings."}
    u = usage(db, user)
    if u["spend_month"] >= float(get_setting(db, "ai_monthly_limit_usd") or 0):
        return {"available": False, "reason": "This month's AI spend limit has been reached. Library suggestions still work."}
    if u["calls_today"] >= int(get_setting(db, "ai_daily_limit") or 0):
        return {"available": False, "reason": "Today's AI limit for the company has been reached. Library suggestions still work."}
    left = int(get_setting(db, "ai_user_daily_limit") or 0) - u["mine_today"]
    if left <= 0:
        return {"available": False, "reason": "You've used today's AI suggestions. Library suggestions still work."}
    return {"available": True, "left_today": left}


def _send(api_key: str, model: str, system: str, content: list, schema: type[T], max_tokens: int):
    """One Claude call with a structured (JSON schema) answer. Returns (parsed, input_tokens, output_tokens).
    Kept separate so tests can replace it."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, timeout=45.0, max_retries=1)
    kwargs = dict(model=model, max_tokens=max_tokens, system=system,
                  messages=[{"role": "user", "content": content}],
                  output_format=schema, output_config={"effort": "low"})
    if model in FALLBACK_MODELS:
        r = client.beta.messages.parse(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    else:
        r = client.messages.parse(**kwargs)
    if r.stop_reason == "refusal":
        raise AiUnavailable("The AI declined this request. Use the library suggestions.")
    if r.stop_reason == "max_tokens" or r.parsed_output is None:
        raise AiUnavailable("The AI answer was incomplete. Use the library suggestions.")
    return r.parsed_output, r.usage.input_tokens, r.usage.output_tokens


def ask(db: DbSession, user: User | None, purpose: str, system: str, content: list, schema: type[T],
        max_tokens: int = 4000, check_limits: bool = True) -> T:
    """Call Claude for a structured answer. Raises AiUnavailable with a readable reason."""
    if check_limits and user is not None:
        st = status(db, user)
        if not st["available"]:
            raise AiUnavailable(st["reason"])
    key = get_key(db)
    if not key:
        raise AiUnavailable("AI isn't set up yet. An admin adds the Claude API key in Admin settings.")
    model = get_setting(db, "ai_model") or "claude-opus-5-5"
    call = AiCall(user_id=user.id if user else None, model=model, purpose=purpose)
    db.add(call)
    try:
        parsed, tin, tout = _send(key, model, system, content, schema, max_tokens)
    except AiUnavailable as e:
        call.ok, call.error = False, str(e)[:300]
        db.commit()
        raise
    except Exception as e:  # noqa: BLE001 - any SDK or network failure falls back to the library
        log.warning("Claude call failed: %s", e)
        call.ok, call.error = False, f"{type(e).__name__}: {e}"[:300]
        db.commit()
        name = type(e).__name__
        if name == "AuthenticationError":
            raise AiUnavailable("The Claude API key was rejected. An admin needs to check it in Admin settings.")
        raise AiUnavailable("The AI service didn't answer. Use the library suggestions.")
    call.input_tokens, call.output_tokens = tin, tout
    call.cost_usd = cost_usd(model, tin, tout)
    db.commit()
    return parsed


def image_block(jpeg: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(jpeg).decode()}}
