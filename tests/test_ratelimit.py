import json

import httpx
import pytest

from app import ratelimit
from app.ratelimit import RateLimited, check, check_visitor, client_id_from


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.delenv("UPSTASH_REDIS_REST_URL", raising=False)
    monkeypatch.delenv("UPSTASH_REDIS_REST_TOKEN", raising=False)
    monkeypatch.delenv("DEMO_RATE_PER_HOUR", raising=False)
    monkeypatch.delenv("DEMO_DAILY_CAP", raising=False)
    ratelimit._hits.clear()
    ratelimit._global["count"] = 0
    ratelimit._global["stamp"] = ""
    yield
    ratelimit._hits.clear()
    ratelimit._global["count"] = 0
    ratelimit._global["stamp"] = ""


def test_hourly_cap_is_per_ip(monkeypatch):
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 2)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 100)
    check("1.1.1.1")
    check("1.1.1.1")
    check("2.2.2.2")
    with pytest.raises(RateLimited) as exc:
        check("1.1.1.1")
    assert exc.value.scope == "hour"
    assert exc.value.retry_after > 0
    assert "2 live runs per hour" in str(exc.value)


def test_daily_cap_is_shared_across_visitors(monkeypatch):
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 100)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 3)
    check("1.1.1.1")
    check("2.2.2.2")
    check("3.3.3.3")
    with pytest.raises(RateLimited) as exc:
        check("4.4.4.4")
    assert exc.value.scope == "day"
    assert "3 live runs across all visitors" in str(exc.value)


def test_hour_window_slides(monkeypatch):
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 1)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 100)
    monkeypatch.setattr(ratelimit, "HOUR_SECONDS", 10)
    monkeypatch.setattr(ratelimit.time, "time", lambda: 1_000.0)
    check("1.2.3.4")
    monkeypatch.setattr(ratelimit.time, "time", lambda: 1_010.0)
    check("1.2.3.4")


def test_rejected_hour_does_not_consume_the_daily_cap(monkeypatch):
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 1)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 2)
    check("1.1.1.1")
    with pytest.raises(RateLimited) as exc:
        check("1.1.1.1")
    assert exc.value.scope == "hour"
    check("2.2.2.2")
    with pytest.raises(RateLimited) as exc:
        check("3.3.3.3")
    assert exc.value.scope == "day"


def test_visitor_budget_does_not_spend_the_owner_daily_cap(monkeypatch):
    monkeypatch.setattr(ratelimit, "byok_hourly_limit", lambda: 2)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 1)
    check_visitor("1.1.1.1")
    check_visitor("1.1.1.1")
    with pytest.raises(RateLimited) as exc:
        check_visitor("1.1.1.1")
    assert exc.value.scope == "hour"
    assert "2 live runs per hour" in str(exc.value)
    check("2.2.2.2")
    with pytest.raises(RateLimited) as daily:
        check("3.3.3.3")
    assert daily.value.scope == "day"


def test_client_id_prefers_forwarded_header():
    class Req:
        headers = {"x-forwarded-for": "203.0.113.9, 70.41.3.18"}
        client = type("C", (), {"host": "10.0.0.1"})()

    assert client_id_from(Req()) == "203.0.113.9"

    class Direct:
        headers: dict = {}
        client = type("C", (), {"host": "10.0.0.1"})()

    assert client_id_from(Direct()) == "10.0.0.1"


def test_upstash_hour_limit_does_not_touch_the_daily_counter(monkeypatch):
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://demo.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "secret-token")
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 5)
    calls = []

    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return [{"result": 0}, {"result": 1}, {"result": 6}, {"result": 1}]

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers, timeout))
        return Resp()

    monkeypatch.setattr(ratelimit.httpx, "post", post)
    with pytest.raises(RateLimited) as exc:
        check("203.0.113.4")
    assert exc.value.scope == "hour"
    assert len(calls) == 1
    assert calls[0][0] == "https://demo.upstash.io/pipeline"
    assert calls[0][2]["Authorization"] == "Bearer secret-token"
    assert "secret-token" not in json.dumps(calls[0][1])


def test_upstash_daily_cap(monkeypatch):
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://demo.upstash.io/")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "secret-token")
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 5)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 40)
    calls = {"n": 0}

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def post(url, json=None, headers=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return Resp([{"result": 0}, {"result": 1}, {"result": 1}, {"result": 1}])
        return Resp([{"result": 41}, {"result": 1}])

    monkeypatch.setattr(ratelimit.httpx, "post", post)
    with pytest.raises(RateLimited) as exc:
        check("203.0.113.8")
    assert exc.value.scope == "day"
    assert calls["n"] == 2


def test_upstash_outage_falls_back_to_memory(monkeypatch):
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://demo.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "secret-token")
    monkeypatch.setattr(ratelimit, "hourly_limit", lambda: 1)
    monkeypatch.setattr(ratelimit, "daily_cap", lambda: 100)

    def post(*args, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(ratelimit.httpx, "post", post)
    check("9.9.9.9")
    with pytest.raises(RateLimited) as exc:
        check("9.9.9.9")
    assert exc.value.scope == "hour"
