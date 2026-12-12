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
    assert 'id="remember"' in html
    assert "Remember on this device" in html
    assert "Use your own keys" in html
    assert 'id="prospeo-key"' in html
    assert 'id="aiark-key"' in html
    assert "app.prospeo.io/api" in html
    assert "app.ai-ark.com/settings/api-management/dashboard" in html
    assert 'href="mailto:surajsantlaniwork@gmail.com"' in html
    assert "gtm_demo_key" in html
    assert "localStorage" in html
    assert 'type="text"' in html
    assert 'inputmode="url"' in html
    assert 'type="url"' not in html
    assert 'value="contenttorque.com"' in html
    assert "Try it live" in html
    assert 'href="#demo"' in html
    assert 'href="#walkthrough"' in html
    assert 'id="tab-live"' in html
    assert html.index('id="tab-live"') < html.index('id="tab-sample"')
    assert 'class="shell' in html
    assert "~4–8 s" in html
    assert "&lt; 2 s" in html
    assert "~0.6" in html
    assert "30+" in html
    assert "production" not in html.lower()
    assert "Access key missing or invalid" not in html
    assert "not stored on the server" in html
    assert "padding: 48px 0" not in html
    assert "[hidden] { display: none !important; }" in html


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
    assert 'id="tab-live"' in html
    live = html.split('id="tab-live"', 1)[1].split(">", 1)[0]
    assert 'aria-selected="true"' in live
    sample = client.get("/sample-results", headers={"Accept": "application/json"})
    assert sample.status_code == 200
    payload = sample.json()
    assert payload["label"] == "Real run on 12 December 2026"
    assert payload["summary"]["submissions"] == 3
    assert "real run" in payload["disclaimer"].lower()
    assert "synthetic" in payload["disclaimer"].lower()
    assert "Contoso" not in sample.text
    assert any(row["website"] == "https://contenttorque.com" for row in payload["runs"])
    video = client.get("/walkthrough.mp4")
    assert video.status_code == 200
    assert video.headers["content-type"].startswith("video/mp4")
    assert client.head("/walkthrough.mp4").status_code == 200
    poster = client.get("/walkthrough-poster.png")
    assert poster.status_code == 200
    assert poster.headers["content-type"].startswith("image/png")
    assert "autoplay" not in html


def test_bare_domain_is_normalized_before_the_pipeline(monkeypatch):
    from app.models import PipelineResult

    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.setattr("app.main.check_visitor", lambda client_id: None)
    captured = {}

    def fake(lead):
        captured["website"] = lead.website
        return PipelineResult(status="processed", score=15, enrichment_source="domain_scrape",
                              company_name="Content Torque", writes_applied=False,
                              would_write=["would write: Slack alert for Sample — 15/100"])

    monkeypatch.setattr("app.main.process_lead", fake)
    res = TestClient(app).post(
        "/webhook/lead",
        json={
            "email": "sample.sender@example.com",
            "first_name": "Sample",
            "website": "www.contenttorque.com/pricing",
            "message": "We would like a demo.",
        },
        headers={"Accept": "application/json"},
    )
    assert res.status_code == 200
    assert captured["website"] == "https://contenttorque.com"
    assert res.json()["company_name"] == "Content Torque"


def test_invalid_website_is_a_friendly_422(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    called = []
    monkeypatch.setattr("app.main.process_lead", lambda lead: called.append(lead))
    res = TestClient(app).post(
        "/webhook/lead",
        json={"email": "sample.sender@example.com", "first_name": "Sample", "website": "not a url"},
        headers={"Accept": "application/json"},
    )
    assert res.status_code == 422
    assert res.json()["detail"] == "Enter a domain like contenttorque.com, or a full URL."
    assert called == []
    assert "traceback" not in res.text.lower()


def test_missing_key_scrapes_without_owner_keys(monkeypatch, caplog, tmp_path):
    from app.enrichment import cache
    from app.models import Enrichment

    monkeypatch.setattr(cache, "CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(config, "PROSPEO_API_KEY", "owner-prospeo-secret")
    monkeypatch.setattr(config, "AIARK_API_KEY", "owner-aiark-secret")
    monkeypatch.setattr("app.main.check_visitor", lambda client_id: None)
    seen = []

    class Spy:
        name = "spy"

        def __init__(self, api_key, base_url=""):
            seen.append(api_key)
            self.api_key = api_key

        @property
        def configured(self):
            return bool(self.api_key)

        def enrich(self, lead):
            raise AssertionError("owner provider was called")

    monkeypatch.setattr("app.enrichment.AIArkProvider", Spy)
    monkeypatch.setattr("app.enrichment.ProspeoProvider", Spy)
    monkeypatch.setattr(
        "app.enrichment.DomainScrapeProvider.enrich",
        lambda self, lead: Enrichment(
            source="domain_scrape",
            company_name="Content Torque",
            company_description="From the homepage.",
        ),
    )
    res = TestClient(app).post(
        "/webhook/lead",
        json={"email": "sample.sender@example.com", "first_name": "Sample", "website": "contenttorque.com"},
        headers={"Accept": "application/json"},
    )
    assert res.status_code == 200
    assert res.json()["enrichment_source"] == "domain_scrape"
    assert "owner-prospeo-secret" not in seen
    assert "owner-aiark-secret" not in seen
    assert "owner-prospeo-secret" not in res.text


def test_visitor_keys_replace_owner_keys_and_are_not_logged(monkeypatch, caplog, tmp_path):
    import logging

    from app.enrichment import cache
    from app.models import Enrichment

    monkeypatch.setattr(cache, "CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(config, "PROSPEO_API_KEY", "owner-prospeo-secret")
    monkeypatch.setattr(config, "AIARK_API_KEY", "owner-aiark-secret")
    monkeypatch.setattr("app.main.check_visitor", lambda client_id: None)
    seen = []

    class Spy:
        name = "spy"

        def __init__(self, api_key, base_url=""):
            seen.append(api_key)
            self.api_key = api_key

        @property
        def configured(self):
            return bool(self.api_key)

        def enrich(self, lead):
            from app.enrichment.base import ProviderError
            raise ProviderError(f"vendor rejected {self.api_key}")

    monkeypatch.setattr("app.enrichment.AIArkProvider", Spy)
    monkeypatch.setattr("app.enrichment.ProspeoProvider", Spy)
    monkeypatch.setattr(
        "app.enrichment.DomainScrapeProvider.enrich",
        lambda self, lead: Enrichment(source="domain_scrape", company_name="Content Torque"),
    )
    secret = "visitor-prospeo-SHOULD-NOT-LOG"
    with caplog.at_level(logging.WARNING):
        res = TestClient(app).post(
            "/webhook/lead",
            json={
                "email": "sample.sender@example.com",
                "first_name": "Sample",
                "website": "contenttorque.com",
                "provider_keys": {"prospeo": secret},
            },
            headers={"Accept": "application/json", "X-Webhook-Secret": "sekrit"},
        )
    assert res.status_code == 200
    assert secret in seen
    assert "owner-prospeo-secret" not in seen
    assert secret not in res.text
    assert secret not in caplog.text
    assert "[redacted]" in caplog.text


def test_own_key_header_wins_and_a_long_key_is_rejected(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "sekrit")
    monkeypatch.setattr("app.main.check", lambda client_id: (_ for _ in ()).throw(AssertionError("owner budget")))
    monkeypatch.setattr("app.main.process_lead", lambda lead: (_ for _ in ()).throw(AssertionError("ran")))
    huge = "k" * 300
    res = TestClient(app).post(
        "/webhook/lead",
        json={"email": "sample.sender@example.com", "first_name": "Sample"},
        headers={"X-Prospeo-Key": huge, "Accept": "application/json"},
    )
    assert res.status_code == 422
    assert huge not in res.text
    assert "Paste the key only" in res.json()["detail"]
