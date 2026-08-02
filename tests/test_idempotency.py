"""The core promise: re-processing the same lead never duplicates records."""
from app.hubspot_client import FakeHubSpot
from app.models import LeadPayload
from app.pipeline import process_lead
from app.routing import RoundRobin


def _router(tmp_path):
    return RoundRobin(state_path=tmp_path / "rr.json")


def _lead(**overrides):
    base = dict(email="maya.torres@brightloop.io", first_name="Maya",
                last_name="Torres", company="BrightLoop Inc.",
                website="https://brightloop.io")
    base.update(overrides)
    return LeadPayload(**base)


def test_same_lead_twice_creates_one_contact_one_company(tmp_path):
    crm = FakeHubSpot()
    r1 = process_lead(_lead(), crm=crm, router=_router(tmp_path))
    r2 = process_lead(_lead(company="BRIGHTLOOP, Inc"), crm=crm, router=_router(tmp_path))

    assert r1.status == r2.status == "processed"
    assert r1.contact_created is True
    assert r2.contact_created is False
    assert len(crm.contacts) == 1
    assert len(crm.companies) == 1
    assert r1.contact_id == r2.contact_id


def test_owner_assigned_once_and_reported_on_repeat(tmp_path):
    crm = FakeHubSpot()
    router = _router(tmp_path)
    r1 = process_lead(_lead(), crm=crm, router=router)
    r2 = process_lead(_lead(), crm=crm, router=router)
    assert r1.owner != ""
    assert r2.owner == r1.owner  # repeat reports the existing owner...
    assert crm.owner_assignments[r1.contact_id] == r1.owner  # ...without reassigning


def test_round_robin_rotates_across_new_leads(tmp_path):
    crm = FakeHubSpot(owners=["a@t.com", "b@t.com"])
    router = _router(tmp_path)
    r1 = process_lead(_lead(email="one@brightloop.io"), crm=crm, router=router)
    r2 = process_lead(_lead(email="two@quartzlane.com", company="Quartzlane",
                            website="https://quartzlane.com"), crm=crm, router=router)
    assert {r1.owner, r2.owner} == {"a@t.com", "b@t.com"}
