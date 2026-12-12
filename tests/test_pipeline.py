import json

from app import config
from app.hubspot_client import FakeHubSpot
from app.models import LeadPayload
from app.pipeline import dead_letter, process_lead
from app.routing import RoundRobin


def _load_fixture_leads():
    raw = json.loads((config.FIXTURES_DIR / "leads.json").read_text(encoding="utf-8"))
    return [LeadPayload(**item) for item in raw]


def test_full_fixture_run_processes_everything(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MOCK", True)
    crm = FakeHubSpot()
    router = RoundRobin(state_path=tmp_path / "rr.json")

    results = [process_lead(lead, crm=crm, router=router)
               for lead in _load_fixture_leads()]

    assert all(r.status == "processed" for r in results)
    # 6 fixture submissions include 1 duplicate -> 5 unique contacts
    assert len(crm.contacts) == 5
    # freemail lead with no company creates no company record
    assert len(crm.companies) == 4


def test_unenrichable_lead_still_reaches_crm(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MOCK", True)
    crm = FakeHubSpot()
    lead = LeadPayload(email="riley@gmail.com", first_name="Riley")
    result = process_lead(lead, crm=crm, router=RoundRobin(state_path=tmp_path / "rr.json"))
    assert result.status == "processed"
    assert result.enrichment_source == "none"
    assert len(crm.contacts) == 1


def test_crm_failure_lands_in_dead_letter(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MOCK", True)
    monkeypatch.setattr(config, "DEAD_LETTER_PATH", tmp_path / "dl.jsonl")

    class BrokenCRM(FakeHubSpot):
        def upsert_contact(self, email, properties):
            raise RuntimeError("simulated CRM outage")

    lead = LeadPayload(email="maya.torres@brightloop.io", first_name="Maya")
    result = process_lead(lead, crm=BrokenCRM(),
                          router=RoundRobin(state_path=tmp_path / "rr.json"))

    assert result.status == "dead_letter"
    entries = [json.loads(line) for line in
               (tmp_path / "dl.jsonl").read_text().splitlines()]
    assert entries[0]["payload"]["email"] == "maya.torres@brightloop.io"
    assert "simulated CRM outage" in entries[0]["error"]


def test_sample_results_match_a_fresh_pipeline_run(tmp_path, monkeypatch):
    """The committed sample is the pipeline's own output, not a hand-written score."""
    monkeypatch.setattr(config, "MOCK", True)
    saved = json.loads((config.FIXTURES_DIR / "scoring_sample.json").read_text(encoding="utf-8"))
    leads = json.loads((config.FIXTURES_DIR / "leads.json").read_text(encoding="utf-8"))
    crm = FakeHubSpot()
    router = RoundRobin(state_path=tmp_path / "rr.json")
    fresh = [process_lead(LeadPayload(**item), crm=crm, router=router) for item in leads]

    assert saved["summary"] == {
        "submissions": len(leads),
        "contacts": len(crm.contacts),
        "companies": len(crm.companies),
        "duplicates": sum(1 for result in fresh if not result.contact_created),
    }
    assert saved["summary"]["duplicates"] == 1
    assert len(crm.contacts) == saved["summary"]["contacts"]
    for row, result in zip(saved["runs"], fresh, strict=True):
        assert row["score"] == result.score
        assert row["score_reasons"] == result.score_reasons
        assert row["contact_created"] is result.contact_created
        assert row["company_created"] is result.company_created
        assert row["contact_id"] == result.contact_id
        assert row["company_id"] == result.company_id
        assert row["owner"] == result.owner
        assert row["enrichment_source"] == result.enrichment_source
        points = 0
        for reason in result.score_reasons:
            points += int(reason.rsplit("(", 1)[-1].rstrip(")"))
        assert result.score == max(0, min(points, 100))


def test_full_enrichment_maps_at_least_30_fields(tmp_path, monkeypatch):
    """The documented '30+' figure is the full contact + company write map."""
    from app.models import Enrichment

    monkeypatch.setattr(config, "MOCK", True)
    full = Enrichment(
        source="mock", job_title="VP of Revenue Operations",
        company_name="Contoso", industry="SaaS", employee_count=240,
        employee_range="201-500", company_description="Fictional sample company.",
        tech_keywords=["hubspot"], city="Austin", state="TX",
        country="United States", founded_year=2019,
        linkedin_url="https://example.com/company", phone="+15550100",
        funding_stage="Series B", last_funding_date="2026-06-01",
        last_funding_amount=20_000_000, months_since_funding=4,
        revenue_range="10M-50M", investors=["Example Capital"],
        person_city="Austin", person_state="TX", person_country="United States",
        person_linkedin="https://example.com/in/maya",
        person_headline="VP Revenue Operations", role_start_date="2026-08-01",
        months_in_role=3,
    )
    monkeypatch.setattr("app.pipeline.enrich_lead", lambda lead: full)
    crm = FakeHubSpot()
    lead = LeadPayload(email="maya.torres@contoso.example", first_name="Maya",
                       last_name="Torres", company="Contoso",
                       website="https://contoso.example",
                       message="We would like a demo this quarter.")
    process_lead(lead, crm=crm, router=RoundRobin(state_path=tmp_path / "rr.json"))
    contact = next(iter(crm.contacts.values()))
    company = next(iter(crm.companies.values()))
    contact_props = {k: v for k, v in contact["properties"].items() if v not in ("", None)}
    contact_props["email"] = contact["email"]
    company_props = {"domain": company["domain"], "name": company["name"],
                     **company["properties"]}
    company_props = {k: v for k, v in company_props.items() if v}
    assert len(contact_props) + len(company_props) >= 30


def test_default_path_previews_writes_without_crm(monkeypatch):
    from app.models import Enrichment

    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.delenv("ENABLE_WRITES", raising=False)
    monkeypatch.setattr("app.pipeline.enrich_lead",
                        lambda lead: Enrichment(source="none"))

    def forbid(*args, **kwargs):
        raise AssertionError("external write path was used")

    monkeypatch.setattr("app.pipeline.get_crm", forbid)
    monkeypatch.setattr("app.pipeline.send_lead_alert", forbid)
    lead = LeadPayload(email="maya.torres@contoso.example", first_name="Maya",
                       company="Contoso")
    result = process_lead(lead)
    assert result.writes_applied is False
    assert result.contact_id == ""
    assert result.would_write
    assert all(line.startswith("would write:") for line in result.would_write)
    assert any("Slack" in line for line in result.would_write)
    assert any("HubSpot contact" in line for line in result.would_write)


def test_dead_letter_appends(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEAD_LETTER_PATH", tmp_path / "dl.jsonl")
    dead_letter({"email": "a@b.com"}, "boom")
    dead_letter({"email": "c@d.com"}, "boom2")
    assert len((tmp_path / "dl.jsonl").read_text().splitlines()) == 2


def test_public_sample_scores_come_from_the_scorer():
    """The page fixture is a saved scrape, re-scored rather than hand-written."""
    from app.models import Enrichment
    from app.scoring import score_lead

    saved = json.loads((config.FIXTURES_DIR / "sample_results.json").read_text(encoding="utf-8"))
    assert saved["label"] == "Real run on 12 December 2026"
    assert saved["runs"]
    for row in saved["runs"]:
        lead = LeadPayload(
            email=row["email"],
            first_name=row["first_name"],
            last_name=row.get("last_name", ""),
            website=row["website"],
            message=row["message"],
        )
        enrichment = Enrichment(**row["enrichment"])
        score, reasons = score_lead(lead, enrichment)
        assert score == row["score"]
        assert reasons == row["score_reasons"]
        assert enrichment.source == "domain_scrape"
        assert row["sender"] == "synthetic"
        assert row["email"].endswith("@example.com")
        assert row["company_description"]
