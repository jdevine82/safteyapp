"""Small in-memory rate limiter (one app process on one VPS)."""
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

_hits: dict[str, deque] = defaultdict(deque)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


def limit(request: Request, bucket: str, max_hits: int, per_seconds: int) -> None:
    key = f"{bucket}:{client_ip(request)}"
    q = _hits[key]
    t = time.monotonic()
    while q and t - q[0] > per_seconds:
        q.popleft()
    if len(q) >= max_hits:
        raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")
    q.append(t)


def reset() -> None:
    _hits.clear()
