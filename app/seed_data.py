"""Starter hazard and control library, from the spec's starter tables.

These are DRAFT entries for an admin and supervisor to review before real use.
Control levels follow the hierarchy: eliminate, substitute, isolate, engineer,
administrative, ppe. "req" marks controls the rules require; "photo" marks
controls that need a photo as proof.
"""

H = {
    "live": ("Live electrical circuits", "electrical", "Includes circuits fed from more than one source, solar and batteries", [
        ("Isolate, lock out and tag the circuit", "isolate", "req photo"),
        ("Test dead before touching", "isolate", "req"),
        ("Check for solar, battery or a second supply", "administrative", ""),
        ("Insulated tools and RCD protected leads", "engineer", ""),
        ("Second person confirms isolation", "administrative", ""),
    ]),
    "ladder": ("Falls from a ladder", "heights", None, [
        ("Platform ladder at the right height, inspected, on firm level ground", "engineer", ""),
        ("Three points of contact, second person spotting", "administrative", ""),
    ]),
    "roof": ("Working on a roof or a fall of more than 2 m", "heights", "A SWMS is required for a fall risk over 2 m", [
        ("Edge protection or scaffold in place", "engineer", "photo"),
        ("Elevated work platform instead of working from the roof", "substitute", ""),
        ("Harness clipped to a rated anchor (restraint)", "ppe", "photo"),
        ("Skylights and clear sheets covered or barricaded", "engineer", ""),
        ("Tools tied or lifted; area below barricaded", "administrative", ""),
    ]),
    "ceiling": ("Heat and tight access in the ceiling space", "heat", None, [
        ("Isolate power at the meter box and lock it before entering", "isolate", "photo"),
        ("Walk only on joists or crawl boards, with good lighting", "engineer", ""),
        ("Work early in hot weather, with rest and water breaks", "administrative", ""),
        ("Second person outside the ceiling space", "administrative", ""),
    ]),
    "people": ("People in the house or nearby", "people", None, [
        ("Barrier or tape to keep people clear of the work area", "engineer", ""),
        ("Tell occupants where you are working and keep the area clear", "administrative", ""),
    ]),
    "asbestos": ("Asbestos or unknown materials", "asbestos", "Check the age of the building", [
        ("Stop and ask if asbestos is suspected; do not drill or cut", "eliminate", ""),
        ("Check the asbestos register or building age before cutting", "administrative", ""),
    ]),
    "manual": ("Manual handling of heavy units", "manual handling", None, [
        ("Hoist, materials lift or mechanical aid", "engineer", ""),
        ("Two-person lift", "administrative", ""),
    ]),
    "refrigerant": ("Refrigerant under pressure, cold burns and leaks", "refrigerants", None, [
        ("Recover refrigerant with a recovery unit; never vent", "engineer", ""),
        ("Handle refrigerant to the SOG, ARC licence holder only", "administrative", ""),
        ("Gloves and eye protection", "ppe", ""),
    ]),
    "hotwork": ("Brazing and hot work near timber or insulation", "fire", None, [
        ("Heat shield and combustibles moved away", "engineer", ""),
        ("Hot work permit and fire extinguisher at hand", "administrative", ""),
    ]),
    "nitrogen": ("Nitrogen pressure testing", "pressure", None, [
        ("Regulator fitted and pressure limit set", "engineer", ""),
    ]),
    "sharp": ("Sharp sheet metal edges", "cuts", None, [
        ("Cut-resistant gloves and long sleeves", "ppe", ""),
    ]),
    "dust": ("Glasswool and dust", "dust", None, [
        ("P2 mask, gloves and long sleeves", "ppe", ""),
    ]),
    "chem": ("Coil cleaners (caustic or acid) on skin and eyes", "chemicals", None, [
        ("Use a milder, neutral cleaner where it will do the job", "substitute", ""),
        ("Read the cleaner's SDS before use", "administrative", ""),
        ("Gloves, glasses and P2 mask", "ppe", ""),
    ]),
    "water": ("Water near electrics", "electrical", None, [
        ("Isolate the unit and test dead before washing", "isolate", "req"),
        ("Cover the control board and electrical parts; bag kit to catch water", "engineer", ""),
    ]),
    "mould": ("Mould spores and dirty water", "biological", None, [
        ("P2 mask and gloves", "ppe", ""),
    ]),
    "mercury": ("Broken lamps containing mercury", "chemicals", None, [
        ("Old lamps bagged for mercury recycling", "administrative", ""),
        ("Gloves when handling broken lamps", "ppe", ""),
    ]),
    "ewp": ("EWP tip-over or crush against the roof structure", "plant", None, [
        ("Ground checked and outriggers set", "engineer", ""),
        ("Operator holds the right licence (WP for boom 11 m or more)", "administrative", ""),
        ("Harness clipped on in a boom EWP", "ppe", ""),
    ]),
    "below": ("Tools or fittings falling on people below", "falling objects", None, [
        ("Exclusion zone below the work", "isolate", "photo"),
        ("Spotter on the ground", "administrative", ""),
    ]),
    "traffic": ("Forklifts and traffic", "traffic", None, [
        ("Exclusion zone agreed with the site's forklift drivers", "isolate", ""),
        ("Hi-vis clothing", "ppe", ""),
    ]),
    "sunheat": ("Heat stress outdoors or on roofs", "heat", None, [
        ("Shade, water and rest breaks; work early", "administrative", ""),
    ]),
    "services": ("Hidden services when cutting or drilling", "electrical", None, [
        ("Check the framing and ceiling space for services before cutting", "administrative", ""),
        ("Use a cable and pipe detector", "engineer", ""),
    ]),
    "alone": ("Working alone", "lone work", None, [
        ("Start the lone-worker check-in timer", "administrative", ""),
    ]),
    "confined": ("Confined space", "confined space", "Silos, tanks and pits", [
        ("Do the task from outside the space if possible", "eliminate", ""),
        ("Confined space entry permit and trained standby person", "administrative", ""),
    ]),
}

# task type: (keywords, high_risk, roof screens, [(hazard key, required reason or None)])
TASK_TYPES = {
    "Split system installation": (["split", "split system", "aircon", "air con", "reverse cycle", "wall unit", "install split"], False, False,
        [("live", "Required for electrical work"), ("ladder", None), ("manual", None), ("refrigerant", None),
         ("hotwork", None), ("ceiling", None), ("services", None), ("people", None), ("roof", None)]),
    "Light and fan installation": (["light", "fan", "ceiling fan", "downlight", "install light", "install fan"], False, False,
        [("live", "Required for electrical work"), ("ladder", None), ("ceiling", None), ("people", None),
         ("asbestos", None), ("services", None)]),
    "Evaporative cooler service": (["evap", "evaporative", "cooler service", "service cooler", "evap service"], False, True,
        [("live", "Required for electrical work"), ("roof", None), ("water", None), ("ladder", None),
         ("sunheat", None), ("mould", None)]),
    "Evaporative cooler installation": (["install evap", "evaporative install", "new cooler", "cooler install"], True, True,
        [("roof", "Roof work: fall over 2 m"), ("live", "Required for electrical work"), ("manual", None),
         ("services", None), ("sunheat", None), ("ceiling", None)]),
    "Electrical fault finding": (["fault", "fault finding", "tripping", "no power", "rcd", "trip", "power out"], False, False,
        [("live", "Required for electrical work"), ("ladder", None), ("ceiling", None), ("people", None), ("alone", None)]),
    "High bay lights": (["high bay", "highbay", "warehouse lights", "factory lights"], True, False,
        [("ewp", None), ("below", None), ("traffic", None), ("live", "Required for electrical work"),
         ("manual", None), ("mercury", None)]),
    "Ductwork installation": (["duct", "ductwork", "ducting", "flex duct"], False, False,
        [("ceiling", None), ("live", "Required for electrical work"), ("sharp", None), ("dust", None),
         ("asbestos", None), ("alone", None), ("manual", None), ("ladder", None)]),
    "Ducted air conditioner installation": (["ducted", "ducted air", "ducted ac", "ducted system"], False, True,
        [("manual", None), ("ceiling", None), ("live", "Required for electrical work"), ("refrigerant", None),
         ("hotwork", None), ("nitrogen", None), ("roof", None), ("ladder", None)]),
    "Light replacement (like-for-like)": (["replace light", "light replacement", "swap light", "replace fitting", "replace lamp"], False, False,
        [("live", "Required for electrical work"), ("ladder", None), ("ceiling", None), ("mercury", None),
         ("asbestos", None), ("people", None)]),
    "Split system deep clean": (["clean", "deep clean", "coil clean", "split clean", "wash"], False, False,
        [("live", "Required for electrical work"), ("water", None), ("chem", None), ("mould", None),
         ("ladder", None), ("roof", None)]),
}

# Keywords that skip everything and show Call 000 and the incident form.
EMERGENCY_WORDS = ["shock", "electrocuted", "injury", "injured", "fire", "collapse", "unconscious",
                   "bleeding", "fell", "fallen", "burn", "not breathing"]

# Licences checked at SWMS sign-on, by task type (draft, for admin review).
TASK_LICENCES = {
    "Split system installation": ["electrical", "arc"],
    "Light and fan installation": ["electrical"],
    "Evaporative cooler service": ["electrical"],
    "Evaporative cooler installation": ["electrical"],
    "Electrical fault finding": ["electrical"],
    "High bay lights": ["electrical"],
    "Ductwork installation": [],
    "Ducted air conditioner installation": ["electrical", "arc"],
    "Light replacement (like-for-like)": ["electrical"],
    "Split system deep clean": [],
}

# Controls that mainly lower the consequence rather than the likelihood.
CONSEQUENCE_CONTROLS = [
    "Insulated tools and RCD protected leads",
    "Harness clipped to a rated anchor (restraint)",
    "Harness clipped on in a boom EWP",
    "Gloves and eye protection",
    "Gloves, glasses and P2 mask",
    "Cut-resistant gloves and long sleeves",
    "P2 mask, gloves and long sleeves",
    "P2 mask and gloves",
    "Gloves when handling broken lamps",
    "Hi-vis clothing",
    "Hot work permit and fire extinguisher at hand",
]
