"""Starter competency items. Draft content for the business to check: the questions are NOT approved,
so workers can't take them until a supervisor or admin reads and approves them. Added once by name;
never overwrites an item the business has edited."""
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .models import CompetencyItem


def q(text, options, answer, why):
    return {"q": text, "options": options, "answer": answer, "why": why, "photo_id": None}


ITEMS = [
    {"name": "Isolation, lock-out and proving dead", "risk": "high", "refresher_months": 12,
     "key_points": ["Identify every supply to the work, including solar, batteries and backfeeds",
                    "Isolate and apply your personal lock and danger tag",
                    "Prove the tester on a known live source",
                    "Test dead between all conductors and to earth",
                    "Prove the tester again after testing",
                    "Only the person who fitted a lock removes it"],
     "questions": [
         q("When must you prove your voltage tester works?", ["Only at the start of the day", "Before and after testing dead", "Only if it looks damaged"], 1,
           "A tester can fail between tests. Proving it before and after shows the dead reading was real."),
         q("Who removes your personal lock?", ["Any supervisor", "The client", "Only you"], 2,
           "Your lock protects you. Removal by anyone else follows the formal lock removal procedure."),
         q("A circuit is isolated at the board. What next before touching it?", ["Start work", "Lock, tag and test dead", "Ask the client if it's off"], 1,
           "Isolation alone isn't proof. Lock and tag it, then test dead at the point of work."),
         q("Which supplies can backfeed a circuit you've isolated?", ["Solar inverter or battery", "A second circuit or supply", "Both of these"], 2,
           "Check for every source of supply, including solar, batteries, generators and shared neutrals."),
         q("Your tester shows dead but you weren't able to prove it first. What do you do?", ["Carry on", "Get a working tester and re-test", "Touch it with the back of your hand"], 1,
           "A reading from an unproven tester means nothing. Stop and re-test with a proven tester."),
     ]},
    {"name": "Rescue from height", "risk": "high", "refresher_months": 12,
     "key_points": ["Know where the rescue kit is and check it before roof work starts",
                    "Raise the alarm and call 000 straight away",
                    "Reach the person without becoming a second casualty (use the planned access and anchor)",
                    "Get a suspended person down within minutes using the rescue kit",
                    "Help a suspended person take weight off the leg straps while you work",
                    "Give first aid once down, and take the harness out of service"],
     "questions": [
         q("A worker is hanging in their harness. How long do you have?", ["About an hour", "Only minutes", "Until the ambulance arrives"], 1,
           "Suspension trauma can cause loss of consciousness within minutes. The plan must get them down fast."),
         q("Who can be the rescuer on a harness job?", ["Anyone on site", "A person signed off for rescue from height who is on the job", "The client"], 1,
           "The rescuer named in the SWMS must be on site and signed off for rescue."),
         q("What do you do first when someone falls?", ["Climb up without the kit", "Raise the alarm, call 000 and get the rescue kit", "Wait for the supervisor"], 1,
           "Call for help and get the kit, then reach them using the planned access so you don't fall too."),
         q("Once the person is down and seems fine, you:", ["Let them go back to work", "Give first aid and still call 000", "Send them home"], 1,
           "Injuries after a fall or suspension aren't always obvious. Get them checked."),
     ]},
    {"name": "Harness and lanyard use", "risk": "high", "refresher_months": 12,
     "key_points": ["Check the harness and lanyard tags are in date in the equipment register",
                    "Inspect webbing, stitching and hardware before use",
                    "Fit and adjust the harness correctly",
                    "Connect only to a rated anchor",
                    "Rescue plan in place and a second person on site"],
     "questions": [
         q("Before using a harness, what must you check?", ["Its inspection is in date and it has no damage", "It's the right colour", "Nothing if it was used yesterday"], 0,
           "Out-of-date or damaged gear must be tagged out and not used."),
         q("What can you connect your lanyard to?", ["Any pipe or gutter", "A rated anchor point", "A ladder"], 1,
           "Only an anchor rated for fall arrest will hold a fall."),
         q("Can you work alone in a harness?", ["Yes", "No, someone who can rescue you must be on site", "Only for short jobs"], 1,
           "Suspension can injure within minutes. A rescuer must be on site with the rescue plan."),
         q("A harness has caught a fall. What happens to it?", ["Keep using it", "Take it out of service", "Wash it"], 1,
           "Gear that has arrested a fall is retired."),
         q("When does the rescue plan need to be ready?", ["Before anyone goes up", "After a fall", "Only on commercial jobs"], 0,
           "The rescue plan is in place before work starts."),
     ]},
    {"name": "EWP or scissor lift operation", "risk": "high", "refresher_months": 24,
     "key_points": ["Check the pre-start and logbook", "Check ground conditions and overhead power lines",
                    "Wear a harness in a boom-type EWP", "Know the emergency lowering controls",
                    "Ground spotter in place"],
     "questions": [
         q("What licence is needed for a boom-type EWP over 11 metres?", ["None", "High risk work licence (WP)", "Driver licence"], 1,
           "Boom EWPs with a reach of 11 metres or more need a WP high risk work licence. Check the rules for the unit you use."),
         q("Before using an EWP, you check:", ["The pre-start, ground and overhead hazards", "Only the fuel", "Nothing if it's hired"], 0,
           "Soft ground and overhead lines cause most EWP incidents."),
         q("In a boom-type EWP you wear:", ["A harness attached to the basket anchor", "No harness", "A harness tied to the building"], 0,
           "Attach only to the basket's anchor point."),
         q("Who should know the emergency lowering controls?", ["The ground spotter", "Only the operator", "Nobody"], 0,
           "If the operator is hurt, the person on the ground brings the basket down."),
     ]},
    {"name": "Refrigerant recovery and charging", "risk": "high", "refresher_months": 24,
     "key_points": ["Hold a current ARC refrigerant handling licence", "Wear gloves and eye protection",
                    "Use rated hoses and a recovery cylinder that isn't overfilled",
                    "Check the refrigerant type and its flammability class", "Log the amount in the chemical register"],
     "questions": [
         q("What licence is needed to recover or charge refrigerant?", ["None", "ARC refrigerant handling licence", "White card"], 1,
           "Refrigerant handling needs a licence from the Australian Refrigeration Council."),
         q("R32 is:", ["Non-flammable", "Mildly flammable (A2L)", "Toxic"], 1,
           "R32 is A2L, so keep ignition sources away and ventilate."),
         q("A recovery cylinder should be filled to no more than:", ["100%", "About 80% by weight", "Whatever fits"], 1,
           "Overfilled cylinders can rupture as liquid expands."),
         q("Refrigerant on the skin can cause:", ["Cold burns", "Nothing", "A rash only"], 0,
           "Liquid refrigerant flashes off and freezes skin. Wear gloves and glasses."),
         q("After charging, you record the amount:", ["In the chemical register movement log", "Nowhere", "On the unit only"], 0,
           "Records show what was used, recovered and where."),
     ]},
    {"name": "Brazing and hot work", "risk": "high", "refresher_months": 24,
     "key_points": ["Hot work permit issued", "Extinguisher and heat shield in place", "Check cylinders, regulators and flashback arrestors",
                    "Purge with nitrogen", "Fire watch after finishing"],
     "questions": [
         q("Before brazing near timber or insulation, you need:", ["A hot work permit, extinguisher and heat shield", "Nothing", "Only gloves"], 0,
           "Hot work near combustibles is a common cause of fires in roofs and walls."),
         q("Flashback arrestors are fitted:", ["On both oxygen and fuel gas lines", "Only on oxygen", "Not needed"], 0,
           "They stop a flame travelling back into the hose and cylinder."),
         q("After finishing brazing, you:", ["Leave straight away", "Watch for smouldering for the set time", "Spray water everywhere"], 1,
           "Fires can start well after work stops. Stay for the fire watch."),
         q("Why purge with nitrogen while brazing?", ["Stops oxide scale forming inside the pipe", "Makes it faster", "It's not needed"], 0,
           "Scale inside the pipe damages compressors and valves."),
     ]},
    {"name": "Ladder use", "risk": "low", "refresher_months": 24,
     "key_points": ["Inspect the ladder before use", "Set up on firm, level ground at the right angle", "Keep three points of contact"],
     "questions": [
         q("A ladder's inspection tag is out of date. You:", ["Use it carefully", "Tag it out and use another", "Fix it yourself"], 1, "Only use gear that is in date."),
         q("On a ladder, keep:", ["Three points of contact", "One hand free at all times", "Both feet on the top rung"], 0, "Three points of contact stops most falls."),
         q("Can you stand on the top two steps of a step ladder?", ["Yes", "No"], 1, "Use a taller ladder or a platform ladder."),
     ]},
    {"name": "Split system deep clean (coil cleaner)", "risk": "low", "refresher_months": 24,
     "key_points": ["Isolate the unit and test dead", "Read the cleaner's SDS", "Cover the control board", "Gloves, glasses and a P2 mask"],
     "questions": [
         q("Before washing an indoor unit, you:", ["Isolate and test dead", "Turn it to fan mode", "Unplug the remote"], 0, "Water and live parts don't mix."),
         q("Where do you find the cleaner's hazards and first aid?", ["Its SDS in the chemical register", "On the client's fridge", "Nowhere"], 0, "The SDS has the hazards, PPE and first aid."),
         q("Which PPE for coil cleaner spray?", ["Gloves, glasses and a P2 mask", "None", "Earplugs only"], 0, "Coil cleaners can burn skin and eyes."),
     ]},
]


def seed_competency(db: DbSession) -> int:
    added = 0
    for spec in ITEMS:
        if db.scalar(select(CompetencyItem.id).where(CompetencyItem.name == spec["name"])):
            continue
        db.add(CompetencyItem(name=spec["name"], risk=spec["risk"], key_points=spec["key_points"],
                              questions=spec["questions"], refresher_months=spec["refresher_months"]))
        added += 1
    db.commit()
    return added
