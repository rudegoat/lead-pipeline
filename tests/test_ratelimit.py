import pytest

from app import ratelimit
from app.ratelimit import RateLimited, check, client_id_from


@pytest.fixture(autouse=True)
def clean_state():
    ratelimit._hits.clear()
    ratelimit._daily.clear()
    yield
    ratelimit._hits.clear()
    ratelimit._daily.clear()


def test_burst_limit_trips_then_reports_retry_after(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_PER_WINDOW", 3)
    for _ in range(3):
        check("1.2.3.4")
    with pytest.raises(RateLimited) as exc:
        check("1.2.3.4")
    assert exc.value.scope == "burst"
    assert exc.value.retry_after > 0


def test_limits_are_per_client(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_PER_WINDOW", 2)
    check("1.1.1.1")
    check("1.1.1.1")
    check("2.2.2.2")          # a different caller is unaffected
    with pytest.raises(RateLimited):
        check("1.1.1.1")


def test_window_slides(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_PER_WINDOW", 2)
    monkeypatch.setattr(ratelimit, "WINDOW_SECONDS", 0)   # everything is already stale
    for _ in range(5):
        check("1.2.3.4")      # no burst error: old hits fall out of the window


def test_daily_ceiling_outranks_the_window(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_PER_WINDOW", 100)
    monkeypatch.setattr(ratelimit, "MAX_PER_DAY", 4)
    for _ in range(4):
        check("9.9.9.9")
    with pytest.raises(RateLimited) as exc:
        check("9.9.9.9")
    assert exc.value.scope == "daily"


def test_client_id_prefers_forwarded_header():
    class Req:
        headers = {"x-forwarded-for": "203.0.113.9, 70.41.3.18"}
        client = type("C", (), {"host": "10.0.0.1"})()

    assert client_id_from(Req()) == "203.0.113.9"

    class Direct:
        headers: dict = {}
        client = type("C", (), {"host": "10.0.0.1"})()

    assert client_id_from(Direct()) == "10.0.0.1"
