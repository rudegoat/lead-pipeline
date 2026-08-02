"""Best-effort rate limiting for the deployed demo instances.

Why this exists: the demo key is shared, and every gated endpoint spends
something real -- vendor enrichment credits, Claude tokens, CRM writes. A
loop against a public URL is the cheapest way to burn a month of credits.

Honest limitation: this is per-instance in-memory state. On serverless,
concurrent instances each keep their own counters, so the true ceiling is
(limit x live instances). That is fine for protecting a demo from a stuck
script or a curious visitor, and deliberately not enough for a real
multi-tenant API -- that needs a shared store (Upstash Redis, Vercel KV).
Documented rather than hidden, because pretending otherwise is worse.
"""
import os
import time
from collections import defaultdict, deque
from threading import Lock

WINDOW_SECONDS = int(os.getenv("RATE_WINDOW_SECONDS", "60"))
MAX_PER_WINDOW = int(os.getenv("RATE_MAX_PER_WINDOW", "10"))
MAX_PER_DAY = int(os.getenv("RATE_MAX_PER_DAY", "200"))

_hits: dict[str, deque] = defaultdict(deque)
_daily: dict[str, int] = defaultdict(int)
_day_stamp = [time.strftime("%Y-%m-%d")]
_lock = Lock()


class RateLimited(Exception):
    def __init__(self, retry_after: int, scope: str):
        self.retry_after = retry_after
        self.scope = scope
        super().__init__(f"rate limited ({scope}), retry in {retry_after}s")


def check(client_id: str) -> None:
    """Raise RateLimited if this caller is over either ceiling."""
    now = time.time()
    today = time.strftime("%Y-%m-%d")
    with _lock:
        if today != _day_stamp[0]:          # new day, reset the daily ceiling
            _day_stamp[0] = today
            _daily.clear()

        if _daily[client_id] >= MAX_PER_DAY:
            raise RateLimited(3600, "daily")

        window = _hits[client_id]
        while window and now - window[0] > WINDOW_SECONDS:
            window.popleft()
        if len(window) >= MAX_PER_WINDOW:
            raise RateLimited(int(WINDOW_SECONDS - (now - window[0])) + 1, "burst")

        window.append(now)
        _daily[client_id] += 1


def client_id_from(request) -> str:
    """Prefer the real client IP behind Vercel's proxy."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return getattr(getattr(request, "client", None), "host", "") or "unknown"
