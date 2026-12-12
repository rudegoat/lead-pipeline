"""Rate limits for live demo runs.

Two budgets:

- Owner (demo access key, server env keys): DEMO_RATE_PER_HOUR (default 5)
  per IP, and DEMO_DAILY_CAP (default 40) shared by every owner-key run.
- Visitor (their own provider keys, or a homepage scrape with no key):
  DEMO_BYOK_RATE_PER_HOUR (default 20) per IP. No shared daily cap, because
  those runs do not spend the owner's vendor credits.

When UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN are both set, the
counters live in Upstash Redis so serverless instances share them. Otherwise
each instance keeps its own in-memory counters. On serverless that means the
real ceiling is (limit x live instances) until Redis is configured. That is
enough to stop a stuck script on one instance, and it is not a multi-tenant
control. The fallback is intentional: a Redis outage must not fail open with
no limit at all.
"""
import logging
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock

import httpx

log = logging.getLogger(__name__)

HOUR_SECONDS = 3600

_hits: dict[str, deque] = defaultdict(deque)
_global = {"stamp": "", "count": 0}
_lock = Lock()


class RateLimited(Exception):
    def __init__(self, retry_after: int, scope: str, cap: int | None = None):
        self.retry_after = max(1, int(retry_after))
        self.scope = scope
        if scope == "day":
            shown = daily_cap() if cap is None else cap
            noun = "live run" if shown == 1 else "live runs"
            message = (
                f"Today's demo capacity is used up "
                f"({shown} {noun} across all visitors). "
                f"It resets tomorrow."
            )
        else:
            shown = hourly_limit() if cap is None else cap
            noun = "live run" if shown == 1 else "live runs"
            message = (
                f"This demo allows {shown} {noun} per hour "
                f"from your network. Try again later."
            )
        super().__init__(message)


def hourly_limit() -> int:
    return _env_int("DEMO_RATE_PER_HOUR", 5)


def byok_hourly_limit() -> int:
    """Own-key and homepage-only runs. The owner is not paying for these."""
    return _env_int("DEMO_BYOK_RATE_PER_HOUR", 20)


def daily_cap() -> int:
    return _env_int("DEMO_DAILY_CAP", 40)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _seconds_until_utc_midnight() -> int:
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))


def _safe_id(client_id: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ".:_-" else "_" for ch in client_id)
    return (cleaned or "unknown")[:80]


def _upstash_configured() -> bool:
    return bool(_redis_url() and _redis_token())


def _redis_url() -> str:
    return os.getenv("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")


def _redis_token() -> str:
    return os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()


def _pipeline(commands: list) -> list:
    # The token stays in the header. It is never written into the command list
    # or the exception text below.
    response = httpx.post(
        f"{_redis_url()}/pipeline",
        headers={"Authorization": f"Bearer {_redis_token()}"},
        json=commands,
        timeout=2.0,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list) or len(data) != len(commands):
        raise RuntimeError("unexpected rate-limit store response")
    results = []
    for item in data:
        if not isinstance(item, dict) or "result" not in item:
            raise RuntimeError("rate-limit store command failed")
        results.append(item["result"])
    return results


def _hour_cap(scope: str) -> int:
    return byok_hourly_limit() if scope == "visitor" else hourly_limit()


def _check_redis(client_id: str, scope: str) -> None:
    now_ms = int(time.time() * 1000)
    window_start = now_ms - (HOUR_SECONDS * 1000)
    prefix = "rl:visitor:ip" if scope == "visitor" else "rl:ip"
    key = f"{prefix}:{_safe_id(client_id)}"
    member = f"{now_ms}-{os.urandom(3).hex()}"
    per_hour = _hour_cap(scope)
    _removed, _added, count, _ttl = _pipeline([
        ["ZREMRANGEBYSCORE", key, "-inf", str(window_start)],
        ["ZADD", key, str(now_ms), member],
        ["ZCARD", key],
        ["EXPIRE", key, str(HOUR_SECONDS * 2)],
    ])
    if int(count) > per_hour:
        raise RateLimited(HOUR_SECONDS, "hour", cap=per_hour)
    if scope == "visitor":
        return

    day_key = f"rl:day:{_today()}"
    per_day = daily_cap()
    day_count, _expiry = _pipeline([
        ["INCR", day_key],
        ["EXPIRE", day_key, "172800"],
    ])
    if int(day_count) > per_day:
        raise RateLimited(_seconds_until_utc_midnight(), "day", cap=per_day)


def _prune(now: float) -> None:
    stale = [key for key, hits in _hits.items()
             if not hits or now - hits[-1] >= HOUR_SECONDS]
    for key in stale:
        del _hits[key]


def _check_memory(client_id: str, scope: str) -> None:
    now = time.time()
    today = _today()
    per_hour = _hour_cap(scope)
    per_day = None if scope == "visitor" else daily_cap()
    bucket = f"{scope}:{client_id}"
    with _lock:
        hits = _hits[bucket]
        while hits and now - hits[0] >= HOUR_SECONDS:
            hits.popleft()
        if len(hits) >= per_hour:
            retry = int(HOUR_SECONDS - (now - hits[0])) + 1
            raise RateLimited(max(retry, 1), "hour", cap=per_hour)

        if per_day is not None:
            if _global["stamp"] != today:
                _global["stamp"] = today
                _global["count"] = 0
            if _global["count"] >= per_day:
                raise RateLimited(_seconds_until_utc_midnight(), "day", cap=per_day)

        hits.append(now)
        if per_day is not None:
            _global["count"] += 1
        if len(_hits) > 4096:
            _prune(now)


def _enforce(client_id: str, scope: str) -> None:
    if _upstash_configured():
        try:
            _check_redis(client_id, scope)
            return
        except RateLimited:
            raise
        except Exception:
            log.warning(
                "shared rate-limit store unreachable; using in-memory counters "
                "on this instance")
    _check_memory(client_id, scope)


def check(client_id: str) -> None:
    """Owner budget: demo access key, server env keys."""
    _enforce(client_id, "owner")


def check_visitor(client_id: str) -> None:
    """Own-key or homepage-only budget. Does not touch the owner daily cap."""
    _enforce(client_id, "visitor")


def client_id_from(request) -> str:
    """Prefer the real client IP behind Vercel's proxy."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return getattr(getattr(request, "client", None), "host", "") or "unknown"
