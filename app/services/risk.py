LEVELS = ["low", "medium", "high"]


def worst(levels: list[str]) -> str:
    idx = max((LEVELS.index(l) for l in levels if l in LEVELS), default=0)
    return LEVELS[idx]


def at_or_above(level: str, threshold: str) -> bool:
    return LEVELS.index(level) >= LEVELS.index(threshold)
