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


def test_dead_letter_appends(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEAD_LETTER_PATH", tmp_path / "dl.jsonl")
    dead_letter({"email": "a@b.com"}, "boom")
    dead_letter({"email": "c@d.com"}, "boom2")
    assert len((tmp_path / "dl.jsonl").read_text().splitlines()) == 2
