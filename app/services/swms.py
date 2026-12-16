"""SWMS rules: ratings, validation before approval, copying versions, and what a job needs.

Mandatory items (required hazards and controls for a task type) come from rules here,
not from suggestions, so nothing can remove them.
"""
import hashlib
import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..models import (Control, Job, JobAllocation, Swms, SwmsControl, SwmsEvidence, SwmsGuestLink, SwmsHazard,
                      SwmsJob, SwmsSignOn, SwmsStep, SwmsVersion, TaskType, TaskTypeHazard, User)
from . import roof as R
from .risk import band, band_index, justified_after, score
from .settings_store import get_setting, next_counter

SITE_FACTORS = [
    ("site_conditions", "Site conditions"),
    ("other_trades", "Other trades on site"),
    ("access", "Access and egress"),
    ("weather", "Weather"),
    ("nearby_services", "Nearby services (power, gas, water)"),
    ("emergency_arrangements", "Emergency arrangements"),
    ("nearest_hospital", "Nearest hospital"),
]
CHECKLISTS = ["licences", "sds", "plant", "training", "permits", "ppe"]
REVISION_REASONS = {"new_hazard": "New hazard", "scope_change": "Scope change", "control_not_working": "Control not working",
                    "site_conditions": "Site conditions", "after_incident": "After an incident", "review_due": "Scheduled review",
                    "other": "Other"}
DEFAULT_MONITOR = ("Put in place by the crew before this step starts. The supervisor or leading hand checks them at "
                   "the start of each day and when conditions change. Reviewed after any incident, near miss or change "
                   "to the work.")


def new_number(db: DbSession) -> str:
    return f"BTB-SWMS-{next_counter(db, 'swms'):04d}"


# ---------------------------------------------------------------- ratings
def hazard_rating(h: SwmsHazard | dict, matrix: dict, effects: dict, library_effects: dict) -> dict:
    """Before and after bands, what the ticked controls justify, and whether a reason is needed."""
    g = (lambda k: h[k]) if isinstance(h, dict) else (lambda k: getattr(h, k))
    lb, cb, la, ca = g("likelihood_before"), g("consequence_before"), g("likelihood_after"), g("consequence_after")
    ctls = g("controls")
    cl = []
    for c in ctls:
        cg = (lambda k, c=c: c.get(k)) if isinstance(c, dict) else (lambda k, c=c: getattr(c, k))
        cid = cg("control_id")
        cl.append({"level": cg("level"), "custom": cg("custom") or not cid,
                   "effect": library_effects.get(cid, "likelihood") if cid else "none"})
    jl, jc = justified_after(lb, cb, cl, effects)
    after_band = band(la, ca, matrix)
    reasons = []
    if score(la, ca) < score(jl, jc):
        reasons.append("The after rating is lower than the ticked controls justify.")
    if band_index(after_band) > band_index(matrix.get("max_after_without_reason", "medium")):
        reasons.append(f"The risk is still {after_band} after controls.")
    strong = any(c["level"] in ("eliminate", "substitute", "isolate") for c in cl)
    return {"before": band(lb, cb, matrix), "before_score": score(lb, cb), "after": after_band,
            "after_score": score(la, ca), "justified": [jl, jc], "justified_band": band(jl, jc, matrix),
            "reason_needed": reasons, "needs_stronger": band_index(band(lb, cb, matrix)) >= 2 and not strong}


def library_effects(db: DbSession, control_ids) -> dict:
    ids = [i for i in control_ids if i]
    if not ids:
        return {}
    return {c.id: c.effect for c in db.scalars(select(Control).where(Control.id.in_(ids)))}


def control_sogs(db: DbSession, control_ids) -> dict:
    """Library control id -> the published SOG it points to ("follow SOG: ...")."""
    from ..models import Sog
    ids = [i for i in control_ids if i]
    if not ids:
        return {}
    rows = db.execute(select(Control.id, Sog.id, Sog.number, Sog.title).join(Sog, Sog.id == Control.sog_id)
                      .where(Control.id.in_(ids), Sog.archived.is_(False), Sog.current_version_id.is_not(None))).all()
    return {cid: {"id": sid, "number": num, "title": title} for cid, sid, num, title in rows}


def version_control_ids(v: SwmsVersion) -> list[int]:
    return [c.control_id for s in v.steps for h in s.hazards for c in h.controls if c.control_id]


# ---------------------------------------------------------------- rules and validation
def required_items(db: DbSession, task: TaskType | None) -> list[dict]:
    """Hazards (and their required controls) that the rules say must be in the SWMS."""
    if not task:
        return []
    out = []
    for link in db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == task.id,
                                                        TaskTypeHazard.required.is_(True))):
        ctls = db.scalars(select(Control).where(Control.hazard_id == link.hazard_id, Control.required.is_(True),
                                                Control.status == "approved")).all()
        from ..models import Hazard
        hz = db.get(Hazard, link.hazard_id)
        out.append({"hazard_id": link.hazard_id, "name": hz.name if hz else "?", "reason": link.required_reason,
                    "controls": [{"id": c.id, "text": c.text} for c in ctls]})
    return out


def problems(db: DbSession, v: SwmsVersion) -> list[str]:
    """Everything stopping this version from being submitted for approval. Empty means ready."""
    p = []
    sw = v.swms
    matrix, effects = get_setting(db, "risk_matrix"), get_setting(db, "control_effects")
    lib = library_effects(db, version_control_ids(v))
    if not (sw.title or "").strip():
        p.append("Give the SWMS a title.")
    if not v.site.strip():
        p.append("Fill in the project or site.")
    if not v.job_task.strip():
        p.append("Describe the job task.")
    for key, label in SITE_FACTORS:
        if not str((v.site_factors or {}).get(key) or "").strip():
            p.append(f"Site-specific factors: fill in {label.lower()}.")
    if not v.steps:
        p.append("Add at least one job step.")
    task = sw.task_type
    any_high = any(s.high_risk for s in v.steps) or bool(task and task.high_risk)
    if any_high and not v.high_risk_categories:
        p.append("Tick the high-risk construction work that applies.")
    for i, s in enumerate(v.steps, 1):
        name = f"Step {i} ({s.activity[:40] or 'no name'})"
        if not s.activity.strip():
            p.append(f"Step {i}: name the activity.")
        if not s.hazards:
            p.append(f"{name}: add at least one hazard.")
        for h in s.hazards:
            if not h.controls:
                p.append(f"{name}, {h.name}: add at least one control.")
            if not h.responsible.strip():
                p.append(f"{name}, {h.name}: say who is responsible.")
            if not h.monitor.strip():
                p.append(f"{name}, {h.name}: say how the controls are implemented, monitored and reviewed.")
            r = hazard_rating(h, matrix, effects, lib)
            if r["reason_needed"] and not (h.after_reason or "").strip():
                p.append(f"{name}, {h.name}: give a reason for the after-controls rating. {r['reason_needed'][0]}")
        if not s.reviewed:
            p.append(f"{name}: open it, read it and tick Reviewed.")
    # coded rules: required hazards and controls can't be removed
    present_h = {h.hazard_id for s in v.steps for h in s.hazards if h.hazard_id}
    present_c = {c.control_id for s in v.steps for h in s.hazards for c in h.controls if c.control_id}
    for item in required_items(db, task):
        if item["hazard_id"] not in present_h:
            p.append(f"Required by the rules: add the hazard \"{item['name']}\" ({item['reason'] or 'required'}).")
            continue
        for c in item["controls"]:
            if c["id"] not in present_c:
                p.append(f"Required by the rules: tick the control \"{c['text']}\" for {item['name']}.")
    if not v.consulted:
        p.append("Record who was consulted when preparing this SWMS.")
    p += R.problems(db, v)
    return p


# ---------------------------------------------------------------- content in and out
def step_hash(s: SwmsStep | dict) -> str:
    """Content fingerprint of a step, ignoring review ticks, used to find what changed in a revision."""
    def g(o, k):
        return o.get(k) if isinstance(o, dict) else getattr(o, k)
    data = {"a": g(s, "activity"), "hr": bool(g(s, "high_risk")), "h": [
        {"id": g(h, "hazard_id"), "n": g(h, "name"), "r": [g(h, k) for k in ("likelihood_before", "consequence_before",
                                                                             "likelihood_after", "consequence_after")],
         "why": g(h, "after_reason") or "", "who": g(h, "responsible"), "m": g(h, "monitor"),
         "c": [{"id": g(c, "control_id"), "t": g(c, "text"), "l": g(c, "level"), "i": g(c, "implement") or "",
                "p": bool(g(c, "photo_required")), "pt": g(c, "photo_timing")} for c in g(h, "controls")]}
        for h in g(s, "hazards")]}
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def copy_steps(src: SwmsVersion, dst: SwmsVersion, keep_keys: bool, reviewed: bool, source: str | None = None) -> None:
    for s in src.steps:
        ns = SwmsStep(activity=s.activity, high_risk=s.high_risk, reviewed=reviewed, changed=False,
                      source=source or s.source, sort=s.sort)
        if keep_keys:
            ns.key = s.key
        for h in s.hazards:
            nh = SwmsHazard(hazard_id=h.hazard_id, name=h.name, custom=h.custom, likelihood_before=h.likelihood_before,
                            consequence_before=h.consequence_before, likelihood_after=h.likelihood_after,
                            consequence_after=h.consequence_after, after_reason=h.after_reason,
                            responsible=h.responsible, monitor=h.monitor, sort=h.sort)
            for c in h.controls:
                nc = SwmsControl(control_id=c.control_id, text=c.text, level=c.level, custom=c.custom,
                                 implement=c.implement, photo_required=c.photo_required, photo_timing=c.photo_timing,
                                 sort=c.sort)
                if keep_keys:
                    nc.key = c.key
                nh.controls.append(nc)
            ns.hazards.append(nh)
        dst.steps.append(ns)


def copy_header(src: SwmsVersion, dst: SwmsVersion) -> None:
    for k in ("site", "principal_contractor", "job_task", "checklists", "high_risk_categories", "site_factors", "roof"):
        setattr(dst, k, json.loads(json.dumps(getattr(src, k))) if isinstance(getattr(src, k), (dict, list))
                else getattr(src, k))
    if dst.roof:
        dst.roof = {k: v for k, v in dst.roof.items() if k != "review"}  # the approver reviews each version


def copy_roof_for_new_site(v: SwmsVersion) -> None:
    """Copying a SWMS to another job: keep the approach (fall control, rescue method), drop what is
    specific to that roof (photos, plan, anchors, surface checks, roof details)."""
    r = dict(v.roof or {})
    for k in ("photos", "plan", "anchors", "surface", "details", "review"):
        r.pop(k, None)
    v.roof = r


def prefill_from_task(db: DbSession, v: SwmsVersion, task: TaskType) -> None:
    """Library first: one step for the task with its usual hazards; required controls ticked."""
    from ..models import Hazard
    links = db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.task_type_id == task.id)
                       .order_by(TaskTypeHazard.required.desc(), TaskTypeHazard.id)).all()
    matrix, effects = get_setting(db, "risk_matrix"), get_setting(db, "control_effects")
    prep = SwmsStep(activity="Arrive, check the site and set up", sort=0, source="library")
    main = SwmsStep(activity=task.name, sort=1, source="library", high_risk=task.high_risk or task.needs_roof_screens)
    finish = SwmsStep(activity="Test, commission, clean up and hand over", sort=2, source="library")
    for i, link in enumerate(links):
        hz = db.get(Hazard, link.hazard_id)
        if not hz or hz.status != "approved":
            continue
        ctls = [c for c in hz.controls if c.status == "approved" and (c.required or c.level in ("eliminate", "substitute", "isolate", "engineer"))]
        h = SwmsHazard(hazard_id=hz.id, name=hz.name, sort=i, likelihood_before=3, consequence_before=4,
                       responsible="Leading hand", monitor=DEFAULT_MONITOR)
        for j, c in enumerate(ctls):
            h.controls.append(SwmsControl(control_id=c.id, text=c.text, level=c.level, photo_required=c.photo_required,
                                          sort=j))
        jl, jc = justified_after(3, 4, [{"level": c.level, "effect": c.effect} for c in ctls], effects)
        h.likelihood_after, h.consequence_after = jl, jc
        main.hazards.append(h)
    v.steps.extend([prep, main, finish])
    v.checklists = {k: [] for k in CHECKLISTS}
    kinds = get_setting(db, "licence_kinds")
    v.checklists["licences"] = [kinds[k]["label"] for k in (task.required_licences or []) if k in kinds]
    v.checklists["ppe"] = ["Safety boots", "Safety glasses", "Gloves"]
    cats = []
    if task.needs_roof_screens or task.high_risk:
        cats.append("Risk of a person falling more than 2 metres")
    v.high_risk_categories = cats


def apply_content(db: DbSession, v: SwmsVersion, body: dict, base: SwmsVersion | None) -> None:
    """Replace a draft's content with what the phone sent (the builder saves the whole draft)."""
    for k in ("site", "principal_contractor", "job_task"):
        if k in body and body[k] is not None:
            setattr(v, k, str(body[k])[:5000])
    if "checklists" in body and body["checklists"] is not None:
        v.checklists = {k: [str(x)[:120] for x in (body["checklists"].get(k) or [])][:40] for k in CHECKLISTS}
    if "high_risk_categories" in body and body["high_risk_categories"] is not None:
        v.high_risk_categories = [str(x)[:200] for x in body["high_risk_categories"]][:30]
    if "site_factors" in body and body["site_factors"] is not None:
        v.site_factors = {k: str(body["site_factors"].get(k) or "")[:2000] for k, _ in SITE_FACTORS}
    if "consulted" in body and body["consulted"] is not None:
        v.consulted = [{"name": str(c.get("name") or "")[:120], "when": str(c.get("when") or "")[:40],
                        "comment": str(c.get("comment") or "")[:1000]} for c in body["consulted"] if c.get("name")][:50]
    if "steps" not in body or body["steps"] is None:
        return
    base_hashes = {s.key: step_hash(s) for s in base.steps} if base else {}
    v.steps.clear()
    db.flush()
    for i, s in enumerate(body["steps"][:60]):
        ns = SwmsStep(activity=str(s.get("activity") or "")[:300], high_risk=bool(s.get("high_risk")),
                      reviewed=bool(s.get("reviewed")), source=str(s.get("source") or "new")[:20], sort=i)
        if s.get("key"):
            ns.key = str(s["key"])[:36]
        for j, h in enumerate((s.get("hazards") or [])[:30]):
            def r(k, default=3):
                try:
                    return max(1, min(5, int(h.get(k, default))))
                except (TypeError, ValueError):
                    return default
            nh = SwmsHazard(hazard_id=h.get("hazard_id"), name=str(h.get("name") or "")[:200], custom=bool(h.get("custom")),
                            likelihood_before=r("likelihood_before"), consequence_before=r("consequence_before"),
                            likelihood_after=r("likelihood_after"), consequence_after=r("consequence_after"),
                            after_reason=(str(h.get("after_reason") or "").strip() or None),
                            responsible=str(h.get("responsible") or "")[:120], monitor=str(h.get("monitor") or "")[:2000],
                            sort=j)
            for k, c in enumerate((h.get("controls") or [])[:30]):
                timing = c.get("photo_timing") if c.get("photo_timing") in ("before_start", "before_step", "during") else "before_start"
                nc = SwmsControl(control_id=c.get("control_id"), text=str(c.get("text") or "")[:300],
                                 level=c.get("level") if c.get("level") in ("eliminate", "substitute", "isolate", "engineer", "administrative", "ppe") else "administrative",
                                 custom=bool(c.get("custom")) or not c.get("control_id"),
                                 implement=str(c.get("implement") or "")[:1000], photo_required=bool(c.get("photo_required")),
                                 photo_timing=timing, sort=k)
                if c.get("key"):
                    nc.key = str(c["key"])[:36]
                nh.controls.append(nc)
            ns.hazards.append(nh)
        if base:
            ns.changed = base_hashes.get(ns.key) != step_hash(ns)
        v.steps.append(ns)


# ---------------------------------------------------------------- jobs
def linked_swms(db: DbSession, job: Job) -> list[Swms]:
    return [l.swms for l in db.scalars(select(SwmsJob).where(SwmsJob.job_id == job.id)) if not l.swms.archived]


def pending_revision(db: DbSession, sw: Swms) -> SwmsVersion | None:
    q = select(SwmsVersion).where(SwmsVersion.swms_id == sw.id, SwmsVersion.status.in_(["draft", "submitted"]))
    if sw.current_version_id:
        cur = db.get(SwmsVersion, sw.current_version_id)
        q = q.where(SwmsVersion.version > cur.version)
    return db.scalars(q.order_by(SwmsVersion.version.desc())).first()


def evidence_status(db: DbSession, job: Job, v: SwmsVersion) -> list[dict]:
    have = {}
    for e in db.scalars(select(SwmsEvidence).where(SwmsEvidence.job_id == job.id)):
        have.setdefault(e.control_key, []).append(e)
    out = []
    for si, s in enumerate(v.steps, 1):
        for h in s.hazards:
            for c in h.controls:
                if not c.photo_required:
                    continue
                ev = have.get(c.key, [])
                out.append({"control_key": c.key, "text": c.text, "hazard": h.name, "step": si, "activity": s.activity,
                            "timing": c.photo_timing, "photos": [e.file_id for e in ev if e.file_id],
                            "override": next((e.override_reason for e in ev if e.override_reason), None),
                            "done": bool(ev)})
    for item in R.evidence_items(v):  # roof anchor photos, due before roof work starts
        ev = have.get(item["control_key"], [])
        out.append({**item, "photos": [e.file_id for e in ev if e.file_id],
                    "override": next((e.override_reason for e in ev if e.override_reason), None), "done": bool(ev)})
    return out


def evidence_keys(v: SwmsVersion) -> set[str]:
    keys = {c.key for s in v.steps for h in s.hazards for c in h.controls if c.photo_required}
    return keys | {i["control_key"] for i in R.evidence_items(v)}


def job_swms_status(db: DbSession, job: Job, user: User | None = None) -> dict:
    """What the SWMS side of a job needs: sign-ons, photos due, revisions waiting."""
    items = []
    crew_ids = [a.user_id for a in job.allocations]
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(crew_ids)))} if crew_ids else {}
    for sw in linked_swms(db, job):
        cur = db.get(SwmsVersion, sw.current_version_id) if sw.current_version_id else None
        rev = pending_revision(db, sw)
        d = {"swms_id": sw.id, "number": sw.number, "title": sw.title, "approved": bool(cur),
             "version": cur.version if cur else None, "version_id": cur.id if cur else None,
             "pending": {"version_id": rev.id, "version": rev.version, "status": rev.status,
                         "steps_on_hold": [i for i, s in enumerate(rev.steps, 1) if s.changed]} if rev and cur else None,
             "review_due": sw.review_due.isoformat() if sw.review_due else None,
             "review_flag": sw.review_flag}
        if cur:
            signed = db.scalars(select(SwmsSignOn).where(SwmsSignOn.version_id == cur.id,
                                                         SwmsSignOn.job_id == job.id)).all()
            staff_signed = {s.user_id for s in signed if s.user_id}
            d["crew"] = [{"user_id": uid, "name": names.get(uid), "signed": uid in staff_signed} for uid in crew_ids]
            d["guests"] = [{"name": s.name, "company": s.company} for s in signed if s.guest_link_id]
            d["all_signed"] = all(uid in staff_signed for uid in crew_ids)
            d["signed_count"] = sum(1 for uid in crew_ids if uid in staff_signed)
            d["i_signed"] = bool(user and user.id in staff_signed)
            ev = evidence_status(db, job, cur)
            d["photos"] = ev
            d["blocked_by_photos"] = [e for e in ev if e["timing"] == "before_start" and not e["done"]]
            d["steps_on_hold_for_photos"] = sorted({e["step"] for e in ev if e["timing"] == "before_step" and not e["done"]})
            prev = db.scalars(select(SwmsSignOn).join(SwmsVersion, SwmsVersion.id == SwmsSignOn.version_id)
                              .where(SwmsVersion.swms_id == sw.id, SwmsSignOn.job_id == job.id,
                                     SwmsSignOn.user_id == (user.id if user else -1),
                                     SwmsSignOn.version_id != cur.id)).first()
            d["resign"] = bool(prev) and not d["i_signed"]
            d["roof"] = R.job_section(db, cur, crew_ids, signed)
            if user and d["roof"]:
                d["roof"]["i_have_cert"] = R.has_heights_cert(db, user.id)
            if user and user.role in ("supervisor", "admin"):
                from ..routers.competency import missing_for
                sog_ids = {x["id"] for x in control_sogs(db, version_control_ids(cur)).values()}
                d["competency_warnings"] = missing_for(db, crew_ids, sog_ids)
        items.append(d)
    approved = [i for i in items if i["approved"]]
    ready = bool(approved) and all(i["all_signed"] and not i["blocked_by_photos"]
                                   and not (i.get("roof") or {}).get("blockers") for i in approved)
    return {"items": items, "has_swms": bool(approved), "ready": ready}


def guest_link_valid(db: DbSession, link: SwmsGuestLink | None) -> bool:
    from ..models import now
    if not link or link.cancelled_at or link.expires_at < now():
        return False
    job = db.get(Job, link.job_id)
    if job and (job.status or "").lower() in ("completed", "invoiced", "archived"):
        return False  # the link expires when the job closes
    return True


def crew_of(db: DbSession, job: Job) -> list[User]:
    return list(db.scalars(select(User).join(JobAllocation, JobAllocation.user_id == User.id)
                           .where(JobAllocation.job_id == job.id, User.active.is_(True))))


def review_due_date(db: DbSession) -> date:
    months = int(get_setting(db, "swms_review_months") or 12)
    t = date.today()
    y, m = divmod(t.month - 1 + months, 12)
    import calendar
    day = min(t.day, calendar.monthrange(t.year + y, m + 1)[1])
    return date(t.year + y, m + 1, day)
