"""Rate limits for live demo runs.

A shared demo key can still burn enrichment credits. Two caps apply to every
request that passes the key check:

- DEMO_RATE_PER_HOUR (default 5): sliding window, per client IP
- DEMO_DAILY_CAP (default 40): one bucket for all visitors, reset at UTC midnight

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
    def __init__(self, retry_after: int, scope: str):
        self.retry_after = max(1, int(retry_after))
        self.scope = scope
        if scope == "day":
            cap = daily_cap()
            noun = "live run" if cap == 1 else "live runs"
            message = (
                f"Today's demo capacity is used up "
                f"({cap} {noun} across all visitors). "
                f"It resets tomorrow."
            )
        else:
            cap = hourly_limit()
            noun = "live run" if cap == 1 else "live runs"
            message = (
                f"This demo allows {cap} {noun} per hour "
                f"from your network. Try again later."
            )
        super().__init__(message)


def hourly_limit() -> int:
    return _env_int("DEMO_RATE_PER_HOUR", 5)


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


def _check_redis(client_id: str) -> None:
    now_ms = int(time.time() * 1000)
    window_start = now_ms - (HOUR_SECONDS * 1000)
    key = f"rl:ip:{_safe_id(client_id)}"
    member = f"{now_ms}-{os.urandom(3).hex()}"
    _removed, _added, count, _ttl = _pipeline([
        ["ZREMRANGEBYSCORE", key, "-inf", str(window_start)],
        ["ZADD", key, str(now_ms), member],
        ["ZCARD", key],
        ["EXPIRE", key, str(HOUR_SECONDS * 2)],
    ])
    if int(count) > hourly_limit():
        raise RateLimited(HOUR_SECONDS, "hour")

    day_key = f"rl:day:{_today()}"
    day_count, _expiry = _pipeline([
        ["INCR", day_key],
        ["EXPIRE", day_key, "172800"],
    ])
    if int(day_count) > daily_cap():
        raise RateLimited(_seconds_until_utc_midnight(), "day")


def _prune(now: float) -> None:
    stale = [key for key, hits in _hits.items()
             if not hits or now - hits[-1] >= HOUR_SECONDS]
    for key in stale:
        del _hits[key]


def _check_memory(client_id: str) -> None:
    now = time.time()
    today = _today()
    per_hour = hourly_limit()
    per_day = daily_cap()
    with _lock:
        hits = _hits[client_id]
        while hits and now - hits[0] >= HOUR_SECONDS:
            hits.popleft()
        if len(hits) >= per_hour:
            retry = int(HOUR_SECONDS - (now - hits[0])) + 1
            raise RateLimited(max(retry, 1), "hour")

        if _global["stamp"] != today:
            _global["stamp"] = today
            _global["count"] = 0
        if _global["count"] >= per_day:
            raise RateLimited(_seconds_until_utc_midnight(), "day")

        hits.append(now)
        _global["count"] += 1
        if len(_hits) > 4096:
            _prune(now)


def check(client_id: str) -> None:
    """Raise RateLimited if this caller is over the hourly or daily ceiling."""
    if _upstash_configured():
        try:
            _check_redis(client_id)
            return
        except RateLimited:
            raise
        except Exception:
            log.warning(
                "shared rate-limit store unreachable; using in-memory counters "
                "on this instance")
    _check_memory(client_id)


def client_id_from(request) -> str:
    """Prefer the real client IP behind Vercel's proxy."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return getattr(getattr(request, "client", None), "host", "") or "unknown"
