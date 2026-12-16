LEVELS = ["low", "medium", "high"]


def worst(levels: list[str]) -> str:
    idx = max((LEVELS.index(l) for l in levels if l in LEVELS), default=0)
    return LEVELS[idx]


def at_or_above(level: str, threshold: str) -> bool:
    return LEVELS.index(level) >= LEVELS.index(threshold)


# ---------------------------------------------------------------- 5 x 5 matrix (SWMS)
BANDS = ["low", "medium", "high", "extreme"]
LEVEL_ORDER = ["eliminate", "substitute", "isolate", "engineer", "administrative", "ppe"]
STRONG_LEVELS = {"eliminate", "substitute", "isolate"}


def score(likelihood: int, consequence: int) -> int:
    return max(1, min(5, likelihood)) * max(1, min(5, consequence))


def band(likelihood: int, consequence: int, matrix: dict) -> str:
    s = score(likelihood, consequence)
    b = matrix["bands"]
    if s <= b["low_max"]:
        return "low"
    if s <= b["medium_max"]:
        return "medium"
    if s <= b["high_max"]:
        return "high"
    return "extreme"


def band_index(name: str) -> int:
    return BANDS.index(name) if name in BANDS else 0


def justified_after(likelihood: int, consequence: int, controls: list[dict], effects: dict) -> tuple[int, int]:
    """The after-controls rating that the ticked library controls justify.

    controls: [{"level": ..., "effect": "likelihood"|"consequence"|"none", "custom": bool}]
    Removing or isolating a hazard lowers the rating more than procedures or PPE, and
    procedures plus PPE together can lower it by at most `admin_ppe_cap` steps, so a sign
    alone can't take a high risk to low. Custom controls have no library effect.
    """
    red = {"likelihood": 0, "consequence": 0}
    soft = {"likelihood": 0, "consequence": 0}
    for c in controls:
        if c.get("custom"):
            continue
        eff = c.get("effect") or "likelihood"
        if eff not in red:
            continue
        n = int(effects.get(c.get("level"), 0))
        if c.get("level") in ("administrative", "ppe"):
            soft[eff] += n
        else:
            red[eff] += n
    cap = int(effects.get("admin_ppe_cap", 1))
    li = max(1, likelihood - red["likelihood"] - min(cap, soft["likelihood"]))
    co = max(1, consequence - red["consequence"] - min(cap, soft["consequence"]))
    return li, co
