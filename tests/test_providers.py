"""Parser tests against captured real-world vendor response shapes."""
from app.enrichment.aiark import AIArkProvider
from app.enrichment.prospeo import ProspeoProvider
from app.models import LeadPayload

AIARK_REVERSE_LOOKUP = {  # shape observed live, incl. literal "None" strings
    "profile": {"first_name": "Patrick", "last_name": "S.",
                "full_name": "Patrick S.", "headline": "Product at Stripe",
                "title": "Product Manager", "summary": "None"},
    "link": {"linkedin": "https://www.linkedin.com/in/example"},
    "location": {"city": "New York City Metropolitan Area",
                 "country": "United States", "state": "None"},
    "industry": "Information Technology & Services",
    "position_groups": [{
        "company": {"name": "Stripe",
                    "url": "https://www.linkedin.com/company/stripe",
                    "employees": {"start": "5001", "end": "10000"}},
    }],
}

AIARK_COMPANY_SEARCH = {
    "content": [{
        "summary": {"name": "Stripe", "industry": "None",
                    "description": "Payments infrastructure.",
                    "founded_year": "2010", "staff": {"total": "8000"}},
        "link": {"linkedin": "https://linkedin.com/company/stripe"},
        "contact": {"phone": {"raw": "+1 888 926 2289", "sanitized": "+18889262289"}},
        "location": {"headquarter": {"city": "San Francisco",
                                     "country": "United States"}},
        "technologies": [{"name": "Stripe", "category": "payment"},
                         {"name": "nginx", "category": "web_server"}],
    }],
}


def _provider():
    return AIArkProvider("test-key", "")


def test_headcount_band_uses_midpoint_not_the_top():
    """Observed live: a 51-200 company was written to the CRM as "200"."""
    from app.enrichment.aiark import _headcount

    assert _headcount(51, 200) == (125, "51-200")
    assert _headcount(1, 10) == (5, "1-10")
    assert _headcount(10001, 50000) == (30000, "10001-50000")
    assert _headcount(None, None) == (None, "")
    assert _headcount(51, None) == (51, "51+")


def test_midpoint_keeps_band_judgements_honest():
    """A 11-50 company must not qualify for a 50-1000 ICP band just because
    the top of its band grazes the floor."""
    from app.enrichment.aiark import _headcount
    from app.models import Enrichment
    from app.scoring import ICP_BAND, score_lead
    from app.models import LeadPayload

    count, band = _headcount(11, 50)
    lead = LeadPayload(email="a@acme.com", first_name="A")
    _, reasons = score_lead(lead, Enrichment(source="mock", employee_count=count,
                                             employee_range=band))
    assert count == 30 and ICP_BAND[0] == 50
    assert any("outside ICP band" in r and "11-50" in r for r in reasons)


def test_aiark_person_parse_handles_none_strings_and_position_groups():
    lead = LeadPayload(email="p@stripe.com", first_name="P", company="Stripe Inc")
    parsed = _provider()._parse_person(AIARK_REVERSE_LOOKUP, lead)
    assert parsed["job_title"] == "Product Manager"
    assert parsed["company_name"] == "Stripe"
    assert parsed["employee_count"] == 7500        # midpoint of 5001-10000
    assert parsed["employee_range"] == "5001-10000"
    assert parsed["industry"] == "Information Technology & Services"
    assert parsed["person_city"] == "New York City Metropolitan Area"
    assert parsed["person_country"] == "United States"
    assert parsed["person_linkedin"] == "https://www.linkedin.com/in/example"


def test_aiark_person_guard_discards_wrong_employer():
    lead = LeadPayload(email="p@stripe.com", first_name="P",
                       company="Quartzlane")  # lead claims a different company
    assert _provider()._parse_person(AIARK_REVERSE_LOOKUP, lead) == {}


def test_aiark_company_parse_cleans_phone_object_and_none_industry():
    parsed = _provider()._parse_company(AIARK_COMPANY_SEARCH)
    assert parsed["phone"] == "+18889262289"
    assert parsed["industry"] == ""            # literal "None" cleaned away
    assert parsed["employee_count"] == 8000
    assert parsed["founded_year"] == 2010
    assert parsed["tech_keywords"] == ["stripe"]  # nginx filtered out
    assert parsed["city"] == "San Francisco"


def test_prospeo_parses_person_and_company(monkeypatch):
    provider = ProspeoProvider("test-key", "https://api.prospeo.io")
    responses = {"/enrich-person": {
        "error": False,
        "person": {"current_job_title": "VP Marketing"},
        "company": {"name": "Quartzlane", "industry": "E-commerce",
                    "employee_count": 85, "founded": 2021,
                    "description": "D2C brand.",
                    "location": {"city": "Portland", "country": "United States"},
                    "technology": [{"name": "Shopify"}, {"name": "euro"}],
                    "linkedin_url": "https://linkedin.com/company/quartzlane"},
    }}
    monkeypatch.setattr(provider, "_post", lambda path, body: responses.get(path, {}))
    lead = LeadPayload(email="j@quartzlane.com", first_name="J", company="Quartzlane")
    result = provider.enrich(lead)
    assert result.job_title == "VP Marketing"
    assert result.employee_count == 85
    assert result.founded_year == 2021
    assert result.tech_keywords == ["shopify"]


def test_prospeo_falls_back_to_company_when_person_mismatches(monkeypatch):
    provider = ProspeoProvider("test-key", "https://api.prospeo.io")
    calls = []

    def fake_post(path, body):
        calls.append(path)
        if path == "/enrich-person":
            return {"person": {"current_job_title": "CFO"},
                    "company": {"name": "Totally Different Corp"}}
        return {"company": {"name": "Quartzlane", "industry": "E-commerce"}}

    monkeypatch.setattr(provider, "_post", fake_post)
    lead = LeadPayload(email="j@quartzlane.com", first_name="J", company="Quartzlane")
    result = provider.enrich(lead)
    assert calls == ["/enrich-person", "/enrich-company"]
    assert result.job_title == ""              # mistrusted person data dropped
    assert result.company_name == "Quartzlane"


def test_domain_scrape_refuses_private_and_reserved_hosts(monkeypatch):
    import socket

    from app.enrichment.domain_scrape import public_https_url

    assert public_https_url("127.0.0.1") is None
    assert public_https_url("169.254.169.254") is None
    assert public_https_url("localhost") is None
    assert public_https_url("contoso.example") is None
    assert public_https_url("metadata.google.internal") is None

    def private_dns(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", private_dns)
    assert public_https_url("secrets.internal.corp") is None

    def public_dns(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", public_dns)
    assert public_https_url("example.org") is None  # reserved documentation host
    assert public_https_url("contoso.com") == "https://contoso.com/"


def test_demo_fixtures_use_reserved_domains_and_say_fictional():
    import json

    from app import config
    from app.dedupe import company_domain

    leads = json.loads((config.FIXTURES_DIR / "leads.json").read_text(encoding="utf-8"))
    enrichment = json.loads((config.FIXTURES_DIR / "enrichment.json").read_text(encoding="utf-8"))
    for lead in leads:
        domain = company_domain(lead["email"], lead["website"])
        if domain:
            assert domain.endswith(".example"), domain
    for domain, record in enrichment.items():
        assert domain.endswith(".example"), domain
        assert "fictional" in record["company_description"].lower()
