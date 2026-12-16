"""Form builder rules: field types, checking a template, checking and storing answers."""
import re
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..models import CorrectiveAction, Equipment, FormSubmission, FormTemplate, Signature, StoredFile, User, now
from .risk import band
from .settings_store import get_setting

FIELD_TYPES = {
    "heading": "Heading or instructions",
    "yesno": "Yes, No or N/A",
    "tick": "Tick",
    "text": "Short text",
    "textarea": "Long text",
    "number": "Number",
    "date": "Date",
    "choice": "Dropdown",
    "photo": "Photo",
    "signature": "Signature",
    "equipment": "Pick a piece of equipment",
    "worker": "Pick a worker",
    "hazard_rating": "Rate a hazard (likelihood and consequence)",
    "attendees": "Attendees sign on (toolbox talks)",
    "actions": "Actions arising (go to the corrective actions register)",
}
KINDS = {"form": "Form", "prestart": "Pre-start check", "inspection": "Inspection", "toolbox": "Toolbox talk",
         "permit": "Permit to work"}
KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")


def slug(label: str, taken: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (label or "q").lower()).strip("_")[:30] or "q"
    k, i = base, 2
    while k in taken:
        k, i = f"{base}_{i}", i + 1
    return k


def clean_fields(fields: list[dict]) -> list[dict]:
    """Check a template's questions; give every question a stable key."""
    out, taken = [], set()
    for f in fields:
        t = f.get("type")
        if t not in FIELD_TYPES:
            raise HTTPException(400, f"Unknown answer type: {t}")
        label = (f.get("label") or "").strip()
        if not label:
            raise HTTPException(400, "Every question needs some text.")
        key = f.get("key") if f.get("key") and KEY_RE.match(f["key"]) and f["key"] not in taken else slug(label, taken)
        taken.add(key)
        g = {"key": key, "type": t, "label": label[:500], "help": (f.get("help") or "").strip()[:1000],
             "required": bool(f.get("required")) and t != "heading"}
        if t == "choice":
            opts = [o.strip() for o in f.get("options") or [] if o and o.strip()]
            if len(opts) < 2:
                raise HTTPException(400, f'"{label}" needs at least two choices.')
            g["options"] = opts
        if f.get("example_photo_id"):
            g["example_photo_id"] = f["example_photo_id"]
        si = f.get("show_if") or {}
        if si.get("key"):
            if si["key"] not in taken - {key}:
                raise HTTPException(400, f'"{label}" can only depend on a question above it.')
            g["show_if"] = {"key": si["key"], "equals": str(si.get("equals", ""))}
        if t == "yesno":
            on = f.get("on_no") or {}
            g["on_no"] = {"photo": bool(on.get("photo")), "action": bool(on.get("action")),
                          "out_of_service": bool(on.get("out_of_service"))}
        out.append(g)
    if not [f for f in out if f["type"] != "heading"]:
        raise HTTPException(400, "Add at least one question.")
    return out


def _as_str(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    return "" if v is None else str(v)


def visible(f: dict, answers: dict) -> bool:
    si = f.get("show_if")
    return not si or _as_str(answers.get(si["key"])) == si["equals"]


def _empty(v) -> bool:
    return v is None or v == "" or v == [] or v is False


def process_answers(db: DbSession, tpl: FormTemplate, fields: list[dict], raw: dict, user: User,
                    job_id: int | None, save_sig) -> tuple[dict, list[str], list[dict]]:
    """Check answers against the version's questions. Returns (answers to store, flagged labels,
    actions to create). Signatures are saved here (save_sig(png, user_id) -> StoredFile)."""
    errors, answers, flagged, actions = [], {}, [], []
    for f in fields:
        k, t, label = f["key"], f["type"], f["label"]
        if t == "heading":
            continue
        if not visible(f, raw):
            continue
        v = raw.get(k)
        if f.get("required") and _empty(v):
            errors.append(f"Answer: {label}")
            continue
        if _empty(v) and t not in ("yesno",):
            continue
        if t == "yesno":
            if v not in ("yes", "no", "na", None, ""):
                errors.append(f"Choose Yes, No or N/A: {label}")
                continue
            if not v:
                continue
            answers[k] = v
            if v == "no":
                flagged.append(label)
                photos = [p for p in raw.get(k + "__photos") or [] if isinstance(p, str)]
                note = (raw.get(k + "__note") or "").strip()[:2000]
                on = f.get("on_no") or {}
                if on.get("photo") and not photos:
                    errors.append(f"Take a photo of the problem: {label}")
                for p in photos:
                    if not db.get(StoredFile, p):
                        errors.append("A photo didn't upload. Try again.")
                answers[k + "__photos"], answers[k + "__note"] = photos, note
                if on.get("action"):
                    actions.append({"title": f"{tpl.name}: {label}", "detail": note or None, "owner_id": None, "due_date": None,
                                    "auto": True})
                if on.get("out_of_service"):
                    answers.setdefault("__out_of_service", True)
        elif t == "tick":
            answers[k] = bool(v)
        elif t in ("text", "textarea"):
            answers[k] = str(v).strip()[: 300 if t == "text" else 8000]
        elif t == "number":
            try:
                answers[k] = float(v)
            except (TypeError, ValueError):
                errors.append(f"Enter a number: {label}")
        elif t == "date":
            try:
                answers[k] = date.fromisoformat(str(v)).isoformat()
            except ValueError:
                errors.append(f"Enter a date: {label}")
        elif t == "choice":
            if v not in f.get("options", []):
                errors.append(f"Pick one of the choices: {label}")
            else:
                answers[k] = v
        elif t == "photo":
            ids = [p for p in (v if isinstance(v, list) else [v]) if isinstance(p, str)]
            if not all(db.get(StoredFile, p) for p in ids):
                errors.append("A photo didn't upload. Try again.")
            answers[k] = ids
        elif t == "signature":
            if not isinstance(v, str) or not v.startswith("data:image/png"):
                errors.append(f"Sign: {label}")
                continue
            sf = save_sig(v, user.id)
            sig = Signature(entity="form", entity_id="pending", user_id=user.id, name=user.name, signed_at=now(), file_id=sf.id)
            db.add(sig)
            db.flush()
            answers[k] = {"signature_id": sig.id, "name": user.name}
        elif t == "equipment":
            e = db.get(Equipment, int(v)) if str(v).isdigit() else None
            if not e:
                errors.append(f"Pick the equipment: {label}")
            else:
                answers[k] = e.id
                if e.status != "in_service" or (e.next_due and e.next_due < date.today()) or (e.expires_on and e.expires_on < date.today()):
                    flagged.append(f"{label}: {e.name} is out of service or out of date")
        elif t == "worker":
            u = db.get(User, int(v)) if str(v).isdigit() else None
            if not u:
                errors.append(f"Pick the worker: {label}")
            else:
                answers[k] = u.id
        elif t == "hazard_rating":
            try:
                lk, c = int(v["l"]), int(v["c"])
                assert 1 <= lk <= 5 and 1 <= c <= 5
            except Exception:  # noqa: BLE001
                errors.append(f"Rate the hazard: {label}")
                continue
            b = band(lk, c, get_setting(db, "risk_matrix"))
            answers[k] = {"l": lk, "c": c, "band": b}
            if b in ("high", "extreme"):
                flagged.append(f"{label}: rated {b}")
        elif t == "attendees":
            rows = []
            for a in v if isinstance(v, list) else []:
                name = (a.get("name") or "").strip()
                uid = a.get("user_id")
                if uid:
                    u = db.get(User, int(uid))
                    name = u.name if u else name
                if not name:
                    continue
                if not str(a.get("png") or "").startswith("data:image/png"):
                    errors.append(f"{name} needs to sign.")
                    continue
                sf = save_sig(a["png"], uid)
                sig = Signature(entity="form", entity_id="pending", user_id=uid, name=name, note="attendee", signed_at=now(), file_id=sf.id)
                db.add(sig)
                db.flush()
                rows.append({"user_id": uid, "name": name, "signature_id": sig.id})
            if f.get("required") and not rows:
                errors.append(f"At least one person signs: {label}")
            answers[k] = rows
        elif t == "actions":
            rows = []
            for a in v if isinstance(v, list) else []:
                title = (a.get("title") or "").strip()
                if not title:
                    continue
                due = None
                if a.get("due_date"):
                    try:
                        due = date.fromisoformat(a["due_date"])
                    except ValueError:
                        errors.append(f"Due date isn't valid: {title}")
                owner = int(a["owner_id"]) if a.get("owner_id") else None
                rows.append({"title": title[:300], "owner_id": owner, "due_date": due.isoformat() if due else None})
                actions.append({"title": title[:300], "detail": f"From {tpl.name}", "owner_id": owner, "due_date": due})
            answers[k] = rows
    if errors:
        raise HTTPException(400, " ".join(errors[:6]))
    return answers, flagged, actions


def create_actions(db: DbSession, sub: FormSubmission, actions: list[dict], user: User) -> list[int]:
    ids = []
    for a in actions:
        ca = CorrectiveAction(title=a["title"], detail=a.get("detail"), owner_id=a.get("owner_id"), due_date=a.get("due_date"),
                              source_type="form", source_id=str(sub.id), job_id=sub.job_id, created_by=user.id)
        db.add(ca)
        db.flush()
        ids.append(ca.id)
    return ids


def permit_state(sub: FormSubmission) -> str:
    """requested | active | expired | closed | cancelled"""
    if sub.status == "issued":
        return "expired" if sub.valid_to and sub.valid_to < now() else "active"
    return sub.status


def last_submission(db: DbSession, template_id: int, **where) -> FormSubmission | None:
    q = select(FormSubmission).where(FormSubmission.template_id == template_id)
    for k, v in where.items():
        q = q.where(getattr(FormSubmission, k) == v)
    return db.scalar(q.order_by(FormSubmission.id.desc()))
