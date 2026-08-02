"""ICP scoring: transparent weighted rules, 0-100 plus human-readable reasons.

Deliberately rules-based rather than a model: revenue teams need to be able
to read, audit, and tweak why a lead scored the way it did.
"""
from app.dedupe import is_free_email
from app.models import Enrichment, LeadPayload

TARGET_INDUSTRY_KEYWORDS = [
    "saas", "software", "technology", "internet", "e-commerce", "ecommerce",
    "retail", "fintech", "information technology",
]
SENIOR_TITLE_KEYWORDS = ["chief", "cxo", "ceo", "cto", "cmo", "cro", "founder",
                         "vp", "vice president", "head of", "director"]
MID_TITLE_KEYWORDS = ["manager", "lead", "principal"]

WEIGHTS = {
    "work_email": 15,
    "industry_fit": 25,
    "headcount_fit": 25,      # 50-1000 employees
    "senior_title": 20,
    "mid_title": 10,
    "tech_signals": 15,
}


def score_lead(lead: LeadPayload, enrichment: Enrichment) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    if not is_free_email(lead.email):
        score += WEIGHTS["work_email"]
        reasons.append("work email domain")
    else:
        reasons.append("free email provider (no points)")

    industry = enrichment.industry.lower()
    if industry and any(k in industry for k in TARGET_INDUSTRY_KEYWORDS):
        score += WEIGHTS["industry_fit"]
        reasons.append(f"target industry: {enrichment.industry}")

    if enrichment.employee_count is not None:
        if 50 <= enrichment.employee_count <= 1000:
            score += WEIGHTS["headcount_fit"]
            reasons.append(f"headcount in ICP band ({enrichment.employee_count})")
        else:
            reasons.append(f"headcount outside ICP band ({enrichment.employee_count})")

    title = enrichment.job_title.lower()
    if title:
        if any(k in title for k in SENIOR_TITLE_KEYWORDS):
            score += WEIGHTS["senior_title"]
            reasons.append(f"senior title: {enrichment.job_title}")
        elif any(k in title for k in MID_TITLE_KEYWORDS):
            score += WEIGHTS["mid_title"]
            reasons.append(f"mid-level title: {enrichment.job_title}")

    if enrichment.tech_keywords:
        score += WEIGHTS["tech_signals"]
        reasons.append("relevant tech signals: " + ", ".join(enrichment.tech_keywords[:5]))

    return min(score, 100), reasons
