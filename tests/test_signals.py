"""Account-level buying signals: the free, honest version of intent data."""
from app.models import Enrichment, LeadPayload
from app.scoring import RECENT_FUNDING_MONTHS, buying_signals, score_lead


def _lead():
    return LeadPayload(email="maya@brightloop.io", first_name="Maya")


def test_recent_raise_is_a_signal_and_scores():
    fresh = Enrichment(source="mock", funding_stage="Series D",
                       last_funding_amount=150_000_000, months_since_funding=4)
    signals = buying_signals(fresh)
    assert any("Raised Series D" in s and "budget cycle" in s for s in signals)

    stale = Enrichment(source="mock", funding_stage="Series D",
                       months_since_funding=40)
    assert score_lead(_lead(), fresh)[0] == score_lead(_lead(), stale)[0] + 10


def test_old_raise_is_context_not_a_trigger():
    stale = Enrichment(source="mock", funding_stage="Seed", months_since_funding=60)
    signals = buying_signals(stale)
    assert any("Last raise: Seed" in s for s in signals)
    assert not any("budget cycle" in s for s in signals)
    _, reasons = score_lead(_lead(), stale)
    assert not any("budget available" in r for r in reasons)


def test_funding_boundary_is_inclusive():
    edge = Enrichment(source="mock", funding_stage="Series A",
                      months_since_funding=RECENT_FUNDING_MONTHS)
    assert any("budget cycle" in s for s in buying_signals(edge))


def test_unknown_funding_produces_no_funding_signal():
    blank = Enrichment(source="mock")
    assert not any("Raised" in s or "Last raise" in s for s in buying_signals(blank))
    _, reasons = score_lead(_lead(), blank)
    assert not any("budget" in r for r in reasons)


def test_signals_cover_stack_revenue_and_investors():
    rich = Enrichment(source="mock", tech_keywords=["hubspot", "segment"],
                      revenue_range="100000000-500000000",
                      investors=["Sequoia Capital", "Y Combinator"])
    signals = buying_signals(rich)
    assert any("Stack in use" in s for s in signals)
    assert any("Revenue band" in s for s in signals)
    assert any("Sequoia Capital" in s for s in signals)


def test_new_in_seat_appears_as_an_account_signal():
    fresh = Enrichment(source="mock", job_title="VP Revenue Operations",
                       months_in_role=2)
    assert any("2 months into the VP Revenue Operations role" in s
               for s in buying_signals(fresh))
