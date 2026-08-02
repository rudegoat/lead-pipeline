"""ICP scoring: transparent weighted rules, 0-100 plus reasons a rep can read.

Deliberately rules-based rather than a model: revenue teams need to be able
to read, audit, and tweak why a lead scored the way it did. Every reason
carries its point value so the alert doubles as a scoring audit.
"""
from app.dedupe import is_free_email
from app.models import Enrichment, LeadPayload

TARGET_INDUSTRY_KEYWORDS = [
    "saas", "software", "technology", "internet", "e-commerce", "ecommerce",
    "retail", "fintech", "information technology",
]
SENIOR_TITLE_KEYWORDS = ["chief", "cxo", "ceo", "cto", "cmo", "cro", "founder",
                         "vp", "vice president", "head of", "director",
                         "president", "owner"]
MID_TITLE_KEYWORDS = ["manager", "lead", "principal"]

ICP_BAND = (50, 1000)

WEIGHTS = {
    "work_email": 15,
    "industry_fit": 25,
    "headcount_fit": 25,
    "senior_title": 20,
    "mid_title": 10,
    "tech_signals": 15,
}


def score_lead(lead: LeadPayload, enrichment: Enrichment) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    if not is_free_email(lead.email):
        score += WEIGHTS["work_email"]
        reasons.append(f"Work-domain email (+{WEIGHTS['work_email']})")
    else:
        reasons.append("Personal email domain (+0)")

    industry = enrichment.industry.lower()
    if industry and any(k in industry for k in TARGET_INDUSTRY_KEYWORDS):
        score += WEIGHTS["industry_fit"]
        reasons.append(f"Industry match: {enrichment.industry} (+{WEIGHTS['industry_fit']})")

    low, high = ICP_BAND
    if enrichment.employee_count is not None:
        if low <= enrichment.employee_count <= high:
            score += WEIGHTS["headcount_fit"]
            reasons.append(
                f"Headcount {enrichment.employee_count:,} within ICP band "
                f"{low}-{high:,} (+{WEIGHTS['headcount_fit']})")
        else:
            reasons.append(
                f"Headcount {enrichment.employee_count:,} outside ICP band "
                f"{low}-{high:,} (+0)")

    title = enrichment.job_title.lower()
    if title:
        if any(k in title for k in SENIOR_TITLE_KEYWORDS):
            score += WEIGHTS["senior_title"]
            reasons.append(
                f"Decision-maker title: {enrichment.job_title} (+{WEIGHTS['senior_title']})")
        elif any(k in title for k in MID_TITLE_KEYWORDS):
            score += WEIGHTS["mid_title"]
            reasons.append(
                f"Manager-level title: {enrichment.job_title} (+{WEIGHTS['mid_title']})")

    if enrichment.tech_keywords:
        score += WEIGHTS["tech_signals"]
        reasons.append(
            "Stack signals: " + ", ".join(enrichment.tech_keywords[:5])
            + f" (+{WEIGHTS['tech_signals']})")

    return min(score, 100), reasons
