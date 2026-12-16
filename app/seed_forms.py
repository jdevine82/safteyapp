"""Starter forms: toolbox talk, pre-starts, permits and a site inspection. Each one arrives as a draft
waiting for approval, so an approver reads it (and changes anything that doesn't match how
Border to Border works) before anyone can fill it in. Added once by name; never overwrites."""
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .models import FormTemplate, FormVersion, now
from .services.forms import clean_fields

SOURCE = "Starter template written for Border to Border (draft). Check it against your own forms before approving."


def H(label, help=""):
    return {"type": "heading", "label": label, "help": help}


def YN(label, photo=True, action=True, oos=False, required=True, help=""):
    return {"type": "yesno", "label": label, "required": required, "help": help,
            "on_no": {"photo": photo, "action": action, "out_of_service": oos}}


def T(t, label, required=False, help="", **kw):
    return {"type": t, "label": label, "required": required, "help": help, **kw}


SIGN = T("signature", "Sign", True)

TEMPLATES = [
    {"name": "Toolbox talk", "kind": "toolbox", "schedule": "none",
     "description": "Replaces the paper attendance sheet. Everyone who attends signs on the phone.",
     "fields": [
         H("Talk"),
         T("text", "Topic", True, "e.g. Working in ceiling spaces in summer"),
         T("textarea", "What was discussed", True),
         T("textarea", "SOGs or hazards covered", False, "Name any SOG or hazard so people can find it later"),
         T("textarea", "Incidents and near misses since the last talk", False,
           "The app lists recent ones above the form. Note what was learned."),
         T("textarea", "Questions or concerns raised by the crew"),
         H("Who attended"),
         T("attendees", "Attendees", True),
         H("Actions arising"),
         T("actions", "Actions", False, "Each action goes to the corrective actions register with an owner and due date."),
         T("signature", "Person running the talk signs", True)]},
    {"name": "Vehicle pre-start", "kind": "prestart", "schedule": "daily", "on_home": True,
     "description": "Daily check of the ute or van before driving.",
     "fields": [
         T("text", "Registration", True), T("number", "Odometer (km)"),
         YN("Tyres look OK (tread, pressure, no damage)"), YN("Lights and indicators work"), YN("Brakes feel normal"),
         YN("Windscreen, wipers and mirrors OK"), YN("Load and ladders restrained"),
         YN("First aid kit and fire extinguisher on board"), YN("No warning lights on the dash"),
         T("textarea", "Anything else to report"), SIGN]},
    {"name": "Ladder pre-use check", "kind": "prestart", "equipment_kinds": ["ladder"],
     "description": "Before using a ladder. A No takes the ladder out of service.",
     "fields": [
         T("equipment", "Ladder", True),
         YN("Feet and non-slip pads in good condition", oos=True), YN("Rungs or steps not bent, cracked or loose", oos=True),
         YN("Stiles straight and undamaged", oos=True), YN("Spreaders or locking bars work", oos=True),
         YN("Load rating label readable (industrial rated)", oos=True), YN("Non-conductive ladder for electrical work", oos=True),
         SIGN]},
    {"name": "EWP pre-start", "kind": "prestart", "equipment_kinds": ["ewp"],
     "description": "Before using an elevated work platform or scissor lift.",
     "fields": [
         T("equipment", "EWP", True),
         YN("Logbook checked and service in date", oos=True), YN("Daily inspection done (hydraulics, tyres, guards)", oos=True),
         YN("Emergency lowering tested and understood by the ground person", oos=True),
         YN("Ground firm and level; outriggers on pads"), YN("Overhead power lines identified and clear by the safe distance"),
         YN("Harness worn and attached to the basket anchor (boom type)"),
         T("worker", "Ground spotter", True), SIGN]},
    {"name": "Power tool and lead pre-use check", "kind": "prestart", "equipment_kinds": ["power_tool", "lead", "rcd"],
     "description": "Quick visual check before use. A No takes the item out of service.",
     "fields": [
         T("equipment", "Tool, lead or RCD", True),
         YN("Test and tag in date", oos=True), YN("Cord, plug and casing undamaged", oos=True),
         YN("Guards fitted and working", oos=True), YN("Plugged into a tested RCD", oos=False), SIGN]},
    {"name": "Hot work permit", "kind": "permit", "permit_hours": 4,
     "description": "Brazing, soldering, grinding or anything with flame or sparks near combustibles.",
     "fields": [
         T("text", "Exact location of the work", True), T("textarea", "Work to be done", True),
         YN("Combustibles removed or covered (timber, insulation, dust)", action=False),
         YN("Fire extinguisher at the work area", action=False), YN("Heat shield or fire blanket in place", action=False),
         YN("Gas cylinders, regulators and flashback arrestors checked", action=False),
         YN("Smoke detectors covered or isolated (and uncovered after)", action=False, required=False),
         T("worker", "Fire watch person", True),
         T("number", "Fire watch after work finishes (minutes)", True), SIGN]},
    {"name": "Confined space entry permit", "kind": "permit", "permit_hours": 8,
     "description": "Entry into a confined space, e.g. a silo, tank or pit. Workers need confined space training.",
     "fields": [
         T("text", "Confined space (name and location)", True), T("textarea", "Work to be done", True),
         H("Atmosphere", "Test before entry and at the intervals your risk assessment sets."),
         T("number", "Oxygen (%)", True), T("number", "Flammable gas (% LEL)", True), T("number", "Toxic gas (ppm, name it below)"),
         T("text", "Gas detector used (make and serial)", True),
         YN("All plant, services and inlets isolated and locked out", action=False),
         YN("Ventilation in place", action=False), YN("Communication between entrant and standby agreed", action=False),
         YN("Rescue equipment and plan at the entry", action=False),
         T("worker", "Standby person (stays outside)", True), SIGN]},
    {"name": "Working at heights permit", "kind": "permit", "permit_hours": 8,
     "description": "Work where a person could fall more than 2 metres.",
     "fields": [
         T("text", "Location of the work", True),
         T("choice", "Main fall control", True, options=["Edge protection or guardrails", "Scaffold", "EWP", "Harness and anchors", "Other"]),
         YN("Anchors rated and inspected", action=False, required=False,
            help="Answer if harnesses are used"),
         YN("Harnesses and lanyards in date", action=False, required=False),
         YN("Rescue plan in place and a rescuer on site", action=False),
         YN("Exclusion zone set up below", action=False), YN("Weather checked (wind, rain, heat)", action=False),
         T("hazard_rating", "Fall risk after controls", True), SIGN]},
    {"name": "Isolation and lock-out permit", "kind": "permit", "permit_hours": 12,
     "description": "Isolation, lock-out and tag-out before work on electrical or mechanical plant.",
     "fields": [
         T("textarea", "Points of isolation (board, circuit, valve)", True),
         YN("Every source of supply identified (including solar, batteries, backfeeds)", action=False),
         YN("Personal locks and danger tags fitted", action=False),
         YN("Tester proved, tested dead, tester proved again", action=False),
         YN("Stored energy released (capacitors, pressure, springs)", action=False),
         YN("Client or site contact told about the isolation", action=False), SIGN]},
    {"name": "Energised electrical work permit", "kind": "permit", "permit_hours": 2,
     "description": "Only when the work can't be done de-energised, such as testing and fault finding.",
     "fields": [
         H("Why it must be live", "NSW law limits work on energised equipment. Check the Managing electrical risks "
                                  "code of practice before approving this template."),
         T("textarea", "Why the work can't be done de-energised", True),
         YN("Risk assessment done for this work", action=False),
         T("worker", "Safety observer (trained in rescue and CPR)", True),
         YN("Insulated tools and arc-rated PPE in use", action=False), YN("Test equipment rated for the installation (CAT rating)", action=False),
         YN("Barriers and an exclusion zone set up", action=False), YN("Means of isolation known and nearby", action=False),
         SIGN]},
    {"name": "Site inspection", "kind": "inspection", "schedule": "weekly",
     "description": "Supervisor's walk-around on a job.",
     "fields": [
         YN("Housekeeping and access OK"), YN("PPE being worn"), YN("Ladders and plant in date"),
         YN("SWMS signed by everyone on site"), YN("First aid kit and emergency details on site"),
         T("hazard_rating", "Highest remaining risk seen"), T("photo", "Photos"), T("actions", "Actions"), SIGN]},
]


def seed_forms(db: DbSession) -> int:
    added = 0
    for spec in TEMPLATES:
        if db.scalar(select(FormTemplate.id).where(FormTemplate.name == spec["name"])):
            continue
        t = FormTemplate(name=spec["name"], kind=spec["kind"], description=spec.get("description", ""),
                         equipment_kinds=spec.get("equipment_kinds", []), schedule=spec.get("schedule", "none"),
                         on_home=spec.get("on_home", False), permit_hours=spec.get("permit_hours", 8), source=SOURCE)
        db.add(t)
        db.flush()
        db.add(FormVersion(template_id=t.id, version=1, fields=clean_fields(spec["fields"]), status="submitted",
                           submitted_at=now(), change_note="Starter template"))
        added += 1
    db.commit()
    return added
