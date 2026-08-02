from app.models import Enrichment, LeadPayload
from app.scoring import score_lead


def _lead(email="maya@brightloop.io"):
    return LeadPayload(email=email, first_name="Maya")


def test_icp_fit_lead_scores_high_with_reasons():
    enrichment = Enrichment(
        source="mock", job_title="VP of Revenue Operations", industry="SaaS",
        employee_count=240, tech_keywords=["hubspot"],
    )
    score, reasons = score_lead(_lead(), enrichment)
    assert score == 100  # 15 email + 25 industry + 25 headcount + 20 title + 15 tech
    assert any("target industry" in r for r in reasons)
    assert any("senior title" in r for r in reasons)


def test_freemail_unenriched_lead_scores_zero():
    score, reasons = score_lead(_lead("riley@gmail.com"), Enrichment(source="none"))
    assert score == 0
    assert any("free email" in r for r in reasons)


def test_out_of_band_headcount_gets_no_headcount_points():
    enrichment = Enrichment(source="mock", industry="Transportation",
                            employee_count=3200)
    score, reasons = score_lead(_lead("dana@hollowaylogistics.com"), enrichment)
    assert score == 15  # work email only
    assert any("outside ICP band" in r for r in reasons)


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
