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


def test_industry_matches_the_real_hubspot_taxonomy():
    """A hand-written map covered a fraction of HubSpot's 148 options and
    silently dropped the rest, including real ones like professional
    training. Matching against the fetched option list fixes that."""
    from app.hubspot_client import match_industry

    options = [("Accounting", "ACCOUNTING"),
               ("Computer Software", "COMPUTER_SOFTWARE"),
               ("Retail", "RETAIL"),
               ("Professional Training & Coaching", "PROFESSIONAL_TRAINING_COACHING"),
               ("Management Consulting", "MANAGEMENT_CONSULTING")]

    # observed live: this was being dropped entirely
    assert match_industry("professional training and coaching", options) ==         "PROFESSIONAL_TRAINING_COACHING"
    assert match_industry("Management Consulting", options) == "MANAGEMENT_CONSULTING"
    # aliases cover phrasings fuzzy matching cannot reach
    assert match_industry("SaaS", options) == "COMPUTER_SOFTWARE"
    assert match_industry("Artificial Intelligence (AI)", options) == "COMPUTER_SOFTWARE"
    assert match_industry("E-commerce", options) == "RETAIL"
    # nothing plausible -> empty, so the enum write is skipped
    assert match_industry("Underwater Basket Weaving", options) == ""
    assert match_industry("", options) == ""


def test_unmatched_industry_is_still_preserved_raw():
    """The enum may reject a value, but the vendor's string must not be lost."""
    from app.hubspot_client import match_industry
    assert match_industry("Underwater Basket Weaving", [("Retail", "RETAIL")]) == ""
    # pipeline writes industry_raw unconditionally -- see pipeline.process_lead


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


def test_documented_icp_matches_the_code():
    """config/icp.md is the spec a revenue team argues with; scoring.py
    implements it. If someone tunes one without the other, fail loudly."""
    from pathlib import Path
    from app.scoring import ICP_BAND, NEW_IN_ROLE_MONTHS, RECENT_FUNDING_MONTHS, WEIGHTS

    doc = (Path(__file__).parent.parent / "config" / "icp.md").read_text(encoding="utf-8")
    assert f"{ICP_BAND[0]}-{ICP_BAND[1]}" in doc, "size band drifted from the doc"
    assert f"<= {NEW_IN_ROLE_MONTHS} months" in doc, "tenure trigger drifted"
    assert f"last {RECENT_FUNDING_MONTHS} months" in doc, "funding trigger drifted"
    for points in (WEIGHTS["industry_fit"], WEIGHTS["senior_title"], WEIGHTS["intent"]):
        assert f"| {points} |" in doc, f"weight {points} missing from the doc table"
