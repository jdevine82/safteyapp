"""Working at heights section of a SWMS: roof details and plan, fall prevention and anchors, rescue plan.

Stored as JSON on the SWMS version (SwmsVersion.roof). It switches on when the task type needs the roof
screens or the SWMS ticks "fall of more than 2 metres". Everything here feeds the SWMS PDF, and the
blocking rules below stop the SWMS being submitted (problems) or the job starting (job_blockers).
"""
import io
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..models import CompetencyItem, Equipment, Licence, SwmsVersion, User, new_uuid, now
from .settings_store import get_setting

FALL_CATEGORY = "Risk of a person falling more than 2 metres"

BUILDING_TYPES = {"house": "House", "unit": "Townhouse or unit block", "commercial": "Commercial (shop, office)",
                  "industrial": "Industrial (factory, warehouse)", "other": "Other"}
MATERIALS = {"metal": "Metal sheet", "tile": "Tile", "fibro": "Fibro or fibre cement (may contain asbestos)",
             "flat": "Concrete or membrane (flat)", "clear": "Polycarbonate or clear sheeting", "unknown": "Not sure"}
PITCHES = {"flat": "Flat or nearly flat", "low": "Low (up to 15°)", "medium": "Medium (15° to 26°)",
           "steep": "Steep (over 26°)"}
SKYLIGHTS = {"none": "None", "yes": "Yes", "unsure": "Not sure"}
EXISTING = {"none": "None", "anchors": "Anchor points", "static_line": "Static line or rail system",
            "guardrail": "Guardrails or parapet", "unknown": "Not sure"}
ASBESTOS = {"none_found": "Register checked: no asbestos on the roof", "present": "Asbestos on or near the roof",
            "no_register": "No register available: treat as asbestos"}
# Best first (hierarchy of control for falls)
FALL_LEVELS = {"guardrail": "Edge protection or scaffold", "platform": "Work platform (EWP or mobile scaffold)",
               "restraint": "Restraint: harness stops you reaching the edge",
               "arrest": "Fall arrest: harness catches a fall"}
FALL_ORDER = list(FALL_LEVELS)
LOWER_REASONS = {"no_edge_fix": "Edge protection can't be fixed to this roof", "no_access": "No room or access for scaffold or an EWP",
                 "short_task": "Short task: setting up edge protection takes more risk than the task",
                 "ground": "Ground won't take an EWP or scaffold (slope, soft, garden)",
                 "client": "Client or site won't allow it", "other": "Other"}
ANCHOR_TYPES = {"existing": "Existing anchor on the roof", "temporary": "Temporary roof anchor",
                "ridge_line": "Line over the ridge to a far-side anchor", "sling": "Sling around the structure",
                "other": "Other"}
MARKERS = {"access": "Access point", "anchor": "Anchor point", "skylight": "Skylight or clear sheet",
           "nogo": "No-go zone", "rescue": "Rescue point"}
LINES = {"rope": "Rope line", "ridge": "Ridge line to far-side anchor"}
PLAN_SOURCES = {"photo": "Photo of the roof", "satellite": "Satellite view (screenshot)", "hand_drawn": "Hand-drawn plan"}
SURFACE = {"skylights": "Skylights and clear sheets covered or barricaded",
           "weather": "Wind and wet checked; we stop if it gets unsafe",
           "asbestos": "Asbestos register checked",
           "tools": "Tools tied off or carried in a bag",
           "below": "Area below barricaded"}
DEFAULT_CALL_000 = ("1. Call 000 and say a worker has fallen or is hanging in a harness.\n"
                    "2. Give the site address and the nearest cross street.\n"
                    "3. Send someone to the street to meet the ambulance.\n"
                    "4. Tell the supervisor.")
DEFAULT_SUSPENSION = ("A person hanging in a harness can lose consciousness within minutes (suspension trauma). "
                      "Get them down as fast as possible. While they are still hanging, help them take weight off "
                      "the leg straps (stand in a foot loop or on a ladder rung, lift their knees). Once down, give "
                      "normal first aid and call 000 even if they seem fine.")
TREE_WORDS = ("tree", "branch", "gutter", "downpipe", "fence", "vent pipe", "tv antenna", "antenna")


def _s(x, n=300) -> str:
    return str(x or "").strip()[:n]


def _num(x, lo=0.0, hi=1000.0):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, v))


def _int(x, lo=0, hi=100000):
    try:
        return max(lo, min(hi, int(x)))
    except (TypeError, ValueError):
        return None


def _pick(x, options: dict):
    return x if x in options else None


def _date(x):
    try:
        return date.fromisoformat(str(x)[:10]).isoformat() if x else None
    except ValueError:
        return None


def _pt(p):
    try:
        return [max(0.0, min(1.0, round(float(p[0]), 4))), max(0.0, min(1.0, round(float(p[1]), 4)))]
    except (TypeError, ValueError, IndexError):
        return None


# ---------------------------------------------------------------- when it applies
def applies(v: SwmsVersion) -> bool:
    task = v.swms.task_type if v.swms else None
    return bool((task and task.needs_roof_screens) or FALL_CATEGORY in (v.high_risk_categories or []))


def data(v: SwmsVersion) -> dict:
    return v.roof or {}


def uses_harness(r: dict) -> bool:
    return (r.get("fall") or {}).get("level") in ("restraint", "arrest")


def asbestos_check_needed(r: dict) -> bool:
    return (r.get("details") or {}).get("material") in ("fibro", "unknown")


# ---------------------------------------------------------------- saving
def clean(body: dict, old: dict) -> dict:
    """Sanitise what the phone sent. Fields only the server sets (supervisor approval of an 'other'
    anchor, the approver's roof review) are kept from the stored copy, never taken from the phone."""
    body = body or {}
    d = body.get("details") or {}
    details = {"building": _pick(d.get("building"), BUILDING_TYPES), "material": _pick(d.get("material"), MATERIALS),
               "pitch": _pick(d.get("pitch"), PITCHES), "edge_height_m": _num(d.get("edge_height_m"), 0, 200),
               "skylights": _pick(d.get("skylights"), SKYLIGHTS), "existing": _pick(d.get("existing"), EXISTING),
               "asbestos": _pick(d.get("asbestos"), ASBESTOS), "asbestos_note": _s(d.get("asbestos_note"), 1000),
               "notes": _s(d.get("notes"), 2000)}
    ph = body.get("photos") or {}
    photos = {k: [_s(i, 36) for i in (ph.get(k) or []) if i][:8] for k in ("ground", "access")}
    p = body.get("plan") or {}
    markers = []
    for m in (p.get("markers") or [])[:60]:
        pt = _pt([m.get("x"), m.get("y")])
        if pt and m.get("t") in MARKERS:
            markers.append({"t": m["t"], "x": pt[0], "y": pt[1], "n": _s(m.get("n"), 80)})
    lines = []
    for ln in (p.get("lines") or [])[:10]:
        pts = [q for q in (_pt(x) for x in (ln.get("pts") or [])[:30]) if q]
        if ln.get("t") in LINES and len(pts) >= 2:
            lines.append({"t": ln["t"], "pts": pts})
    plan = {"source": _pick(p.get("source"), PLAN_SOURCES), "file_id": _s(p.get("file_id"), 36) or None,
            "markers": markers, "lines": lines}
    f = body.get("fall") or {}
    fall = {"level": _pick(f.get("level"), FALL_LEVELS), "lower_reason": _pick(f.get("lower_reason"), LOWER_REASONS),
            "lower_note": _s(f.get("lower_note"), 1000), "arrest_reason": _s(f.get("arrest_reason"), 1000)}
    old_anchors = {a.get("key"): a for a in (old.get("anchors") or [])}
    anchors = []
    for a in (body.get("anchors") or [])[:12]:
        key = _s(a.get("key"), 36) or new_uuid()
        na = {"key": key, "type": _pick(a.get("type"), ANCHOR_TYPES), "where": _s(a.get("where"), 200),
              "rating_kn": _num(a.get("rating_kn"), 0, 100), "persons": _int(a.get("persons"), 1, 10) or 1,
              "tag": _s(a.get("tag"), 80), "inspected_on": _date(a.get("inspected_on")),
              "make_model": _s(a.get("make_model"), 160), "installer": _s(a.get("installer"), 160),
              "equipment_id": _int(a.get("equipment_id"), 1), "structure": _s(a.get("structure"), 300),
              "checked_by": _s(a.get("checked_by"), 120), "far_anchor": _s(a.get("far_anchor"), 300),
              "not_tree": bool(a.get("not_tree")), "other_desc": _s(a.get("other_desc"), 500)}
        prev = old_anchors.get(key) or {}
        if prev.get("other_approval") and prev.get("type") == na["type"] == "other" \
                and prev.get("other_desc") == na["other_desc"]:
            na["other_approval"] = prev["other_approval"]
        anchors.append(na)
    fa = body.get("first_anchor") or {}
    first_anchor = {"method": _s(fa.get("method"), 1000), "protection": _s(fa.get("protection"), 1000)}
    gear = [i for i in (_int(x, 1) for x in (body.get("gear") or [])[:12]) if i]
    sf = body.get("surface") or {}
    surface = {k: sf.get(k) if sf.get(k) in ("yes", "na") else None for k in SURFACE}
    rs = body.get("rescue") or {}
    rescue = {"method": _s(rs.get("method"), 2000), "rescuer_id": _int(rs.get("rescuer_id"), 1),
              "kit_location": _s(rs.get("kit_location"), 300), "target_minutes": _int(rs.get("target_minutes"), 1, 120),
              "call_000": _s(rs.get("call_000") or DEFAULT_CALL_000, 2000),
              "suspension": _s(rs.get("suspension") or DEFAULT_SUSPENSION, 2000)}
    out = {"details": details, "photos": photos, "plan": plan, "fall": fall, "anchors": anchors,
           "first_anchor": first_anchor, "gear": gear, "surface": surface, "rescue": rescue}
    if old.get("review"):
        out["review"] = old["review"]
    return out


# ---------------------------------------------------------------- checks
def gear_state(db: DbSession, eq: Equipment | None) -> str:
    from ..routers.registers import eq_state
    if not eq:
        return "missing"
    return eq_state(eq, int(get_setting(db, "equipment_due_soon_days") or 14))


GEAR_OK = ("ok", "due_soon")


def rescuer_item(db: DbSession) -> CompetencyItem | None:
    name = get_setting(db, "rescuer_competency_item")
    return db.scalar(select(CompetencyItem).where(CompetencyItem.name == name, CompetencyItem.active.is_(True)))


def rescuer_current(db: DbSession, user_id: int | None) -> bool:
    from ..routers.competency import latest, state_of
    it = rescuer_item(db)
    return bool(user_id and it and state_of(latest(db, it.id, user_id)) == "current")


def anchor_problems(db: DbSession, a: dict, n: int, level: str | None) -> list[str]:
    name = f"Anchor {n}" + (f" ({a['where'][:40]})" if a.get("where") else "")
    p = []
    t = a.get("type")
    if not t:
        return [f"{name}: pick the anchor type."]
    if not a.get("where"):
        p.append(f"{name}: say where it is.")
    mins = get_setting(db, "anchor_min_kn") or {}
    need = mins.get(level or "restraint")
    if not a.get("rating_kn"):
        p.append(f"{name}: enter the rated strength from its label. An anchor with no rating can't be used.")
    elif need and a["rating_kn"] < float(need):
        p.append(f"{name}: rated {a['rating_kn']:g} kN, but {FALL_LEVELS.get(level, level).split(':')[0].lower()} "
                 f"needs at least {need} kN per person.")
    if t == "existing":
        if not a.get("tag"):
            p.append(f"{name}: enter the anchor's tag or ID.")
        if not a.get("inspected_on"):
            p.append(f"{name}: enter the date on its inspection tag.")
        else:
            months = int(get_setting(db, "anchor_inspection_months") or 12)
            d = date.fromisoformat(a["inspected_on"])
            age = (date.today().year - d.year) * 12 + date.today().month - d.month - (1 if date.today().day < d.day else 0)
            if age >= months:
                p.append(f"{name}: its inspection is out of date (more than {months} months). Don't use it.")
    elif t == "temporary":
        if a.get("equipment_id"):
            eq = db.get(Equipment, a["equipment_id"])
            st = gear_state(db, eq)
            if st not in GEAR_OK:
                p.append(f"{name}: {eq.name if eq else 'that anchor'} is {st.replace('_', ' ')} in the equipment register.")
        elif not a.get("make_model"):
            p.append(f"{name}: enter the make and model, or pick it from the equipment register.")
        if not a.get("installer"):
            p.append(f"{name}: say who installs it.")
    elif t in ("ridge_line", "sling"):
        if not a.get("structure"):
            p.append(f"{name}: name the structural member it's attached to (e.g. rafter, roof beam, steel column).")
        if not a.get("checked_by"):
            p.append(f"{name}: name the competent person who checked that member.")
        if t == "ridge_line" and not a.get("far_anchor"):
            p.append(f"{name}: say what the line is tied to on the far side.")
        text = " ".join(a.get(k) or "" for k in ("structure", "far_anchor", "where")).lower()
        if any(w in text for w in TREE_WORDS):
            p.append(f"{name}: never anchor to a tree, gutter, downpipe, fence, vent pipe or antenna.")
        if not a.get("not_tree"):
            p.append(f"{name}: tick that it isn't a tree, gutter, downpipe, fence, vent pipe or antenna.")
    elif t == "other":
        if not a.get("other_desc"):
            p.append(f"{name}: describe the anchor.")
        if not a.get("other_approval"):
            p.append(f"{name}: an 'other' anchor needs a supervisor to approve it with a named competent person.")
    return p


def problems(db: DbSession, v: SwmsVersion) -> list[str]:
    """Blocking rules for the Working at heights section. Empty when it's complete."""
    if not applies(v):
        return []
    r = data(v)
    p = []
    pre = "Working at heights: "
    d = r.get("details") or {}
    for k, label in (("building", "building type"), ("material", "roof material"), ("pitch", "roof pitch"),
                     ("skylights", "skylights or clear sheets"), ("existing", "existing anchors or rails")):
        if not d.get(k):
            p.append(f"{pre}answer {label}.")
    if d.get("edge_height_m") is None:
        p.append(f"{pre}enter the edge height in metres.")
    if asbestos_check_needed(r):
        if not d.get("asbestos"):
            p.append(f"{pre}the roof may contain asbestos. Answer the asbestos check.")
        elif d["asbestos"] in ("present", "no_register") and not d.get("asbestos_note"):
            p.append(f"{pre}say how you'll avoid disturbing asbestos (no walking on fibro, no drilling or cutting).")
    ph = r.get("photos") or {}
    if not ph.get("ground"):
        p.append(f"{pre}add a photo of the roof from the ground.")
    if not ph.get("access"):
        p.append(f"{pre}add a photo of the access point.")
    plan = r.get("plan") or {}
    harness = uses_harness(r)
    anchors = r.get("anchors") or []
    if not plan.get("file_id"):
        p.append(f"{pre}add the roof plan (a roof photo, a satellite screenshot or a photo of a hand-drawn plan).")
    elif plan.get("source") != "hand_drawn":
        kinds = [m["t"] for m in plan.get("markers") or []]
        if "access" not in kinds:
            p.append(f"{pre}mark the access point on the roof plan.")
        if harness and "anchor" not in kinds:
            p.append(f"{pre}mark the anchor points on the roof plan.")
        if harness and any(a.get("type") == "ridge_line" for a in anchors) and \
                not any(ln["t"] == "ridge" for ln in plan.get("lines") or []):
            p.append(f"{pre}draw the ridge line and its far-side anchor on the roof plan.")
        if (r.get("fall") or {}).get("level") == "arrest" and "rescue" not in kinds:
            p.append(f"{pre}mark the rescue point on the roof plan.")
    f = r.get("fall") or {}
    level = f.get("level")
    if not level:
        p.append(f"{pre}pick how falls are prevented.")
    else:
        if level != "guardrail":
            if not f.get("lower_reason"):
                p.append(f"{pre}say why edge protection or scaffold can't be used.")
            if not f.get("lower_note"):
                p.append(f"{pre}add a note explaining the reason.")
        if level == "arrest" and not f.get("arrest_reason"):
            p.append(f"{pre}fall arrest is only allowed when restraint isn't practical. Say why.")
    if harness:
        if not anchors:
            p.append(f"{pre}add the anchor points.")
        for i, a in enumerate(anchors, 1):
            p += [pre + x for x in anchor_problems(db, a, i, level)]
        fa = r.get("first_anchor") or {}
        if not fa.get("method"):
            p.append(f"{pre}say how the first anchor is installed.")
        if not fa.get("protection"):
            p.append(f"{pre}say how the person installing the first anchor is protected from a fall.")
        gear = r.get("gear") or []
        if not gear:
            p.append(f"{pre}pick the harnesses and lanyards from the equipment register.")
        for gid in gear:
            eq = db.get(Equipment, gid)
            st = gear_state(db, eq)
            if st not in GEAR_OK:
                p.append(f"{pre}{eq.name if eq else 'gear #' + str(gid)} is {st.replace('_', ' ')}. Pick gear that's in date.")
        rs = r.get("rescue") or {}
        if not rs.get("method"):
            p.append(f"{pre}rescue plan: say how a fallen worker would be reached and brought down.")
        if not rs.get("rescuer_id"):
            p.append(f"{pre}rescue plan: name the rescuer.")
        elif not rescuer_current(db, rs["rescuer_id"]):
            it = rescuer_item(db)
            u = db.get(User, rs["rescuer_id"])
            p.append(f"{pre}rescue plan: {u.name if u else 'the rescuer'} doesn't have a current sign-off for "
                     f"\"{it.name if it else get_setting(db, 'rescuer_competency_item')}\". Pick someone who does.")
        if not rs.get("kit_location"):
            p.append(f"{pre}rescue plan: say where the rescue kit is.")
        if not rs.get("target_minutes"):
            p.append(f"{pre}rescue plan: set the target rescue time in minutes.")
    sf = r.get("surface") or {}
    for k, label in SURFACE.items():
        if not sf.get(k):
            p.append(f"{pre}roof surface check: answer \"{label}\".")
    if harness and (sf.get("skylights") == "na") and d.get("skylights") in ("yes", "unsure"):
        p.append(f"{pre}the roof has skylights, so covering or barricading them can't be N/A.")
    return p


def needs_review(v: SwmsVersion) -> bool:
    """The approver must confirm they reviewed any roof job without edge protection, scaffold or a platform."""
    return applies(v) and uses_harness(data(v))


# ---------------------------------------------------------------- job level
def has_heights_cert(db: DbSession, user_id: int) -> bool:
    return bool(db.scalar(select(Licence.id).where(Licence.user_id == user_id, Licence.kind == "heights")))


def evidence_key(anchor_key: str) -> str:
    """Fits SwmsEvidence.control_key (36 characters): 'roof' + the anchor key without dashes."""
    return "roof" + str(anchor_key).replace("-", "")[:32]


def evidence_items(v: SwmsVersion) -> list[dict]:
    """Anchor photos, due before roof work starts (same rules as control photos)."""
    if not applies(v) or not uses_harness(data(v)):
        return []
    return [{"control_key": evidence_key(a["key"]), "text": f"Anchor {i}: {ANCHOR_TYPES.get(a.get('type'), 'anchor')}"
             + (f", {a['where']}" if a.get("where") else ""), "hazard": "Working at heights", "step": 0,
             "activity": "Roof anchors", "timing": "before_start"} for i, a in enumerate(data(v).get("anchors") or [], 1)]


def job_section(db: DbSession, v: SwmsVersion, crew_ids: list[int], signons: list) -> dict | None:
    """Roof status for one job: certificates, who's on a harness, and what blocks the job."""
    if not applies(v):
        return None
    r = data(v)
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(crew_ids)))} if crew_ids else {}
    people = [{"user_id": uid, "name": names.get(uid), "cert": has_heights_cert(db, uid)} for uid in crew_ids]
    guests = [{"signon_id": s.id, "name": s.name, "company": s.company, "cert": bool(s.cert_file_id),
               "checked": bool(s.cert_checked_at)} for s in signons if s.guest_link_id]
    blockers = []
    harness = uses_harness(r)
    if harness:
        if len(crew_ids) + len(guests) < 2:
            blockers.append("Nobody works alone in a harness. At least two people must be on this job.")
        rid = (r.get("rescue") or {}).get("rescuer_id")
        if rid and rid not in crew_ids:
            u = db.get(User, rid)
            blockers.append(f"The rescuer in the plan ({u.name if u else 'unknown'}) isn't on this job's crew.")
        elif rid and not rescuer_current(db, rid):
            blockers.append("The rescuer's competency sign-off is no longer current.")
        for gid in r.get("gear") or []:
            eq = db.get(Equipment, gid)
            st = gear_state(db, eq)
            if st not in GEAR_OK:
                blockers.append(f"{eq.name if eq else 'Harness gear'} is now {st.replace('_', ' ')}. Swap it before roof work.")
    for g in guests:
        if not g["checked"]:
            blockers.append(f"A supervisor needs to check {g['name']}'s working at heights certificate.")
    missing = [x["name"] for x in people if not x["cert"]]
    if missing:
        blockers.append("No working at heights certificate on file for " + ", ".join(missing) + ".")
    return {"harness": harness, "people": people, "guests": guests, "blockers": blockers,
            "fall_level": FALL_LEVELS.get((r.get("fall") or {}).get("level"), "")}


# ---------------------------------------------------------------- display
def labels() -> dict:
    return {"building": BUILDING_TYPES, "material": MATERIALS, "pitch": PITCHES, "skylights": SKYLIGHTS,
            "existing": EXISTING, "asbestos": ASBESTOS, "fall": FALL_LEVELS, "fall_order": FALL_ORDER,
            "lower_reasons": LOWER_REASONS, "anchor_types": ANCHOR_TYPES, "markers": MARKERS, "lines": LINES,
            "plan_sources": PLAN_SOURCES, "surface": SURFACE, "call_000": DEFAULT_CALL_000,
            "suspension": DEFAULT_SUSPENSION}


def to_json(db: DbSession, v: SwmsVersion) -> dict | None:
    from ..security import sign_file_link
    if not applies(v):
        return None
    r = clean(data(v), data(v)) if v.roof else clean({}, {})
    r["review"] = data(v).get("review")
    for a, raw in zip(r["anchors"], data(v).get("anchors") or []):
        if raw.get("other_approval"):
            a["other_approval"] = raw["other_approval"]
    r["urls"] = {"plan": sign_file_link(r["plan"]["file_id"]) if r["plan"]["file_id"] else None,
                 "ground": [sign_file_link(i) for i in r["photos"]["ground"]],
                 "access": [sign_file_link(i) for i in r["photos"]["access"]]}
    gear = []
    for gid in r["gear"]:
        eq = db.get(Equipment, gid)
        gear.append({"id": gid, "name": eq.name if eq else "?", "asset_tag": eq.asset_tag if eq else None,
                     "state": gear_state(db, eq)})
    r["gear_detail"] = gear
    rid = r["rescue"]["rescuer_id"]
    u = db.get(User, rid) if rid else None
    r["rescue"]["rescuer"] = u.name if u else None
    r["rescue"]["rescuer_current"] = rescuer_current(db, rid) if rid else False
    r["harness"] = uses_harness(r)
    r["asbestos_check"] = asbestos_check_needed(r)
    return r


MARK_COLOURS = {"access": (22, 128, 61), "anchor": (29, 78, 216), "skylight": (202, 138, 4), "nogo": (220, 38, 38),
                "rescue": (147, 51, 234)}
LINE_COLOURS = {"rope": (29, 78, 216), "ridge": (234, 88, 12)}
MARK_LETTER = {"access": "A", "anchor": "N", "skylight": "S", "nogo": "X", "rescue": "R"}


def render_plan(path: str, plan: dict, max_px: int = 1400) -> bytes:
    """The plan image with its markers and lines drawn on, for the PDF."""
    from PIL import Image as PImage, ImageDraw, ImageFont
    im = PImage.open(path).convert("RGB")
    im.thumbnail((max_px, max_px))
    w, h = im.size
    dr = ImageDraw.Draw(im)
    lw = max(3, w // 200)
    for ln in plan.get("lines") or []:
        pts = [(x * w, y * h) for x, y in ln["pts"]]
        dr.line(pts, fill=LINE_COLOURS.get(ln["t"], (0, 0, 0)), width=lw)
    r = max(10, w // 60)
    try:
        font = ImageFont.load_default(size=int(r * 1.3))
    except TypeError:
        font = ImageFont.load_default()
    counts = {}
    for m in plan.get("markers") or []:
        counts[m["t"]] = counts.get(m["t"], 0) + 1
        x, y = m["x"] * w, m["y"] * h
        dr.ellipse([x - r, y - r, x + r, y + r], fill=MARK_COLOURS.get(m["t"], (0, 0, 0)), outline=(255, 255, 255),
                   width=max(2, lw // 2))
        label = MARK_LETTER.get(m["t"], "?") + (str(counts[m["t"]]) if m["t"] == "anchor" else "")
        dr.text((x, y), label, fill=(255, 255, 255), font=font, anchor="mm")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def review_stamp(user: User) -> dict:
    return {"by_id": user.id, "by": user.name, "at": now().isoformat()}
