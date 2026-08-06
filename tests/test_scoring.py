from app.models import Enrichment, LeadPayload
from app.scoring import score_lead


def _lead(email="maya@brightloop.io", message=""):
    return LeadPayload(email=email, first_name="Maya", message=message)


def test_icp_fit_lead_scores_100_with_reasons():
    enrichment = Enrichment(
        source="mock", job_title="VP of Revenue Operations", industry="SaaS",
        employee_count=240, tech_keywords=["hubspot"],
    )
    score, reasons = score_lead(_lead(message="we'd like a demo this quarter"),
                                enrichment)
    assert score == 100  # 25 industry + 25 headcount + 20 title + 15 intent + 15 tech
    assert any("Industry match" in r for r in reasons)
    assert any("Decision-maker title" in r for r in reasons)
    assert any("Buying intent" in r for r in reasons)


def test_freemail_unenriched_lead_scores_zero_not_negative():
    score, reasons = score_lead(_lead("riley@gmail.com"), Enrichment(source="none"))
    assert score == 0  # -10 penalty clamped at floor
    assert any("Personal email" in r for r in reasons)


def test_intent_keywords_score_without_any_enrichment():
    score, reasons = score_lead(
        _lead(message="Comparing vendors, need pricing for next quarter"),
        Enrichment(source="none"))
    assert score == 15
    assert any("Buying intent" in r for r in reasons)


def test_out_of_band_headcount_gets_no_headcount_points():
    enrichment = Enrichment(source="mock", industry="Transportation",
                            employee_count=3200)
    score, reasons = score_lead(_lead("dana@hollowaylogistics.com"), enrichment)
    assert score == 0  # nothing qualifies; work email is no longer rewarded
    assert any("outside ICP band" in r for r in reasons)


def test_board_and_c_suite_titles_count_as_decision_makers():
    """Observed live: "Chairperson of the Board" scored zero seniority."""
    for title in ["Chairperson of the Board", "Chairman", "CFO",
                  "Chief Operating Officer", "Managing Director",
                  "Board Member", "General Manager"]:
        _, reasons = score_lead(_lead(), Enrichment(source="mock", job_title=title))
        assert any("Decision-maker title" in r for r in reasons), f"{title} missed"


def test_individual_contributor_titles_are_not_decision_makers():
    for title in ["Software Engineer", "Marketing Coordinator", "Analyst"]:
        _, reasons = score_lead(_lead(), Enrichment(source="mock", job_title=title))
        assert not any("Decision-maker title" in r for r in reasons), f"{title} matched"


def test_mid_title_scores_less_than_senior_title():
    senior = Enrichment(source="mock", job_title="VP Marketing")
    mid = Enrichment(source="mock", job_title="Marketing Manager")
    s_score, _ = score_lead(_lead(), senior)
    m_score, _ = score_lead(_lead(), mid)
    assert s_score > m_score


def test_industry_maps_to_hubspot_enum_or_drops():
    from app.hubspot_client import to_hubspot_industry
    assert to_hubspot_industry("Artificial Intelligence (AI)") == "COMPUTER_SOFTWARE"
    assert to_hubspot_industry("SaaS") == "COMPUTER_SOFTWARE"
    assert to_hubspot_industry("E-commerce") == "RETAIL"
    assert to_hubspot_industry("Underwater Basket Weaving") == ""
    assert to_hubspot_industry("") == ""


def test_new_in_seat_decision_maker_scores_the_trigger():
    """A leader who just changed roles is re-evaluating their stack."""
    fresh = Enrichment(source="mock", job_title="VP of Revenue Operations",
                       months_in_role=3)
    settled = Enrichment(source="mock", job_title="VP of Revenue Operations",
                         months_in_role=48)
    fresh_score, reasons = score_lead(_lead(), fresh)
    settled_score, _ = score_lead(_lead(), settled)
    assert fresh_score == settled_score + 10
    assert any("New in role" in r for r in reasons)


def test_tenure_bonus_needs_a_title():
    """Months-in-role without a known title isn't a decision-maker signal."""
    anonymous = Enrichment(source="mock", months_in_role=2)
    score, reasons = score_lead(_lead(), anonymous)
    assert not any("New in role" in r for r in reasons)


def test_unknown_tenure_is_not_penalised():
    unknown = Enrichment(source="mock", job_title="VP Sales", months_in_role=None)
    score, _ = score_lead(_lead(), unknown)
    assert score == 20   # senior title only, no tenure bonus and no penalty


def test_tech_filter_drops_website_noise():
    from app.enrichment.tech_filter import filter_tech
    raw = ["nginx", "euro", "iphone / mobile compatible", "HubSpot",
           "Google Analytics", "cloudflare network error logging", "Stripe"]
    kept = filter_tech(raw)
    assert kept == ["hubspot", "google analytics", "stripe"]
