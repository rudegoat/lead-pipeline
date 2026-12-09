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
    assert blocked.json()["detail"] == "rate limited (burst), retry in 17s"
