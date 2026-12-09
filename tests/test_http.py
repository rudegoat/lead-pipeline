"""HTTP surface: demo page, browser 404s, and docs that stay off unless asked."""
from pathlib import Path

from fastapi.testclient import TestClient

from app import config
from app.main import app, create_app
from app.ratelimit import RateLimited


def test_health_stays_public_json():
    res = TestClient(app).get("/health", headers={"Accept": "text/html"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/json")
    assert res.json()["status"] == "ok"
    assert "mock" in res.json()


def test_browser_404_is_html_and_api_404_is_json():
    client = TestClient(app)
    browser = client.get(
        "/no-such-page",
        headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
    )
    assert browser.status_code == 404
    assert "text/html" in browser.headers["content-type"]
    assert "Page not found" in browser.text
    assert 'href="/"' in browser.text
    assert not browser.text.lstrip().startswith("{")

    for accept in ("application/json", "*/*", "application/json, text/html"):
        api = client.get("/no-such-page", headers={"Accept": accept})
        assert api.status_code == 404, accept
        assert api.json() == {"detail": "Not Found"}, accept


def test_public_docs_hidden_unless_enabled(monkeypatch):
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    hidden = TestClient(create_app())
    for path in ("/docs", "/redoc", "/openapi.json"):
        res = hidden.get(path, headers={"Accept": "application/json"})
        assert res.status_code == 404, path
        assert res.json() == {"detail": "Not Found"}
    browser_docs = hidden.get("/docs", headers={"Accept": "text/html"})
    assert browser_docs.status_code == 404
    assert "Page not found" in browser_docs.text

    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    opened = TestClient(create_app())
    spec = opened.get("/openapi.json")
    assert spec.status_code == 200
    assert spec.json()["info"]["title"] == "lead-pipeline"
    assert opened.get("/docs").status_code == 200
    assert opened.get("/redoc").status_code == 200


def test_homepage_states_demo_outcome_and_key_field():
    html = TestClient(app).get("/").text
    assert "prompt(" not in html
    assert 'id="keyinput"' in html
    assert 'id="keysave"' in html
    assert "Save key" in html
    assert "No key? Request access:" in html
    assert 'href="mailto:surajsantlaniwork@gmail.com"' in html
    assert "gtm_demo_key" in html
    assert "localStorage" in html
    assert ">Locked<" in html
    assert "Unlocked" in html
    assert "demo data" in html.lower()
    assert "~4–8 s" in html
    assert "&lt; 2 s" in html
    assert "0 duplicate records" in html
    assert "~0.6 credits" in html
    assert "30+" in html
    assert "production" not in html.lower()
    assert "Access key missing or invalid" not in html
    assert "access key field above" in html


def test_readme_does_not_overclaim_production():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8").lower()
    for phrase in (
        "production instance",
        "real customers",
        "nightly in production",
        "in production",
    ):
        assert phrase not in readme
    assert "live demo instance on demo data" in readme


def test_auth_and_rate_limit_responses_unchanged(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    client = TestClient(app)
    denied = client.post(
        "/webhook/lead",
        json={"email": "jane@acme.com", "first_name": "Jane"},
        headers={"Accept": "text/html", "X-Webhook-Secret": "nope"},
    )
    assert denied.status_code == 401
    assert denied.headers["content-type"].startswith("application/json")
    assert denied.json() == {"detail": "invalid webhook secret"}

    def limited(client_id: str) -> None:
        raise RateLimited(retry_after=17, scope="burst")

    monkeypatch.setattr("app.main.check", limited)
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "")
    blocked = client.post(
        "/webhook/lead",
        json={"email": "jane@acme.com", "first_name": "Jane"},
        headers={"Accept": "text/html"},
    )
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "17"
    detail = blocked.json()["detail"]
    assert isinstance(detail, str)
    assert "live runs" in detail
    assert "traceback" not in detail.lower()
    assert "{" not in detail


def test_invalid_body_is_rejected_before_parsing_when_the_key_is_wrong(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    calls = []
    monkeypatch.setattr("app.main.check", lambda client_id: calls.append(client_id))
    denied = TestClient(app).post(
        "/webhook/lead",
        content=b"this is not json",
        headers={"Content-Type": "application/json", "X-Webhook-Secret": "nope"},
    )
    assert denied.status_code == 401
    assert denied.json() == {"detail": "invalid webhook secret"}
    assert calls == []


def test_valid_key_with_a_bad_body_is_a_friendly_422(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.setattr("app.main.check", lambda client_id: None)
    bad = TestClient(app).post(
        "/webhook/lead",
        content=b"{",
        headers={"Content-Type": "application/json", "X-Webhook-Secret": "sekrit"},
    )
    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert isinstance(detail, str)
    assert "email" in detail.lower()
    assert "traceback" not in detail.lower()


def test_oversized_body_is_rejected(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.setattr("app.main.check", lambda client_id: None)
    huge = b'{"email":"a@contoso.example","first_name":"A","message":"' + (b"x" * 20_000) + b'"}'
    blocked = TestClient(app).post(
        "/webhook/lead",
        content=huge,
        headers={"Content-Type": "application/json", "X-Webhook-Secret": "sekrit"},
    )
    assert blocked.status_code == 413
    assert "too large" in blocked.json()["detail"]


def test_live_run_does_not_write_unless_enabled(monkeypatch):
    from app.models import Enrichment

    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.delenv("ENABLE_WRITES", raising=False)
    monkeypatch.setattr("app.main.check", lambda client_id: None)
    monkeypatch.setattr("app.pipeline.enrich_lead", lambda lead: Enrichment(source="none"))

    def forbid(*args, **kwargs):
        raise AssertionError("external write attempted")

    monkeypatch.setattr("app.pipeline.get_crm", forbid)
    monkeypatch.setattr("app.pipeline.send_lead_alert", forbid)
    monkeypatch.setattr("app.slack.httpx.post", forbid)
    res = TestClient(app).post(
        "/webhook/lead",
        json={"email": "maya.torres@contoso.example", "first_name": "Maya", "company": "Contoso"},
        headers={"X-Webhook-Secret": "sekrit", "Accept": "application/json"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["writes_applied"] is False
    assert body["contact_id"] == ""
    assert any(line.startswith("would write:") for line in body["would_write"])
    joined = " ".join(body["would_write"]).lower()
    assert "hubspot" in joined and "slack" in joined


def test_sample_results_are_public_and_walkthrough_is_served():
    client = TestClient(app)
    html = client.get("/").text
    assert "https://github.com/rudegoat/lead-pipeline" in html
    assert 'href="https://gtm-hub-bice.vercel.app"' in html
    assert "All projects" in html
    assert "https://in.linkedin.com/in/freelancersuraj" in html
    assert "https://github.com/rudegoat" in html
    assert "Built by Suraj Santlani" in html
    assert 'id="walkthrough"' in html
    assert "/walkthrough.mp4" in html
    assert "preload=\"metadata\"" in html
    assert "playsinline" in html
    assert "controls" in html
    assert 'id="tab-sample"' in html
    assert 'aria-selected="true"' in html
    sample = client.get("/sample-results", headers={"Accept": "application/json"})
    assert sample.status_code == 200
    payload = sample.json()
    assert payload["summary"]["submissions"] == 6
    assert payload["summary"]["contacts"] == 5
    assert "fictional" in payload["disclaimer"].lower() or "sample" in payload["disclaimer"].lower()
    video = client.get("/walkthrough.mp4")
    assert video.status_code == 200
    assert video.headers["content-type"].startswith("video/mp4")
    assert client.head("/walkthrough.mp4").status_code == 200
    poster = client.get("/walkthrough-poster.png")
    assert poster.status_code == 200
    assert poster.headers["content-type"].startswith("image/png")
    assert "autoplay" not in html
