"""ICP scoring: transparent weighted rules, 0-100 plus reasons a rep can read.

The spec lives in config/icp.md -- a document the revenue team owns and can
argue with. This file implements it; a test asserts the two agree on the size
band so they cannot silently drift apart.

Rubric (what a RevOps team actually weighs on an inbound form lead):
  +25  industry fit          -- are they the kind of company we sell to
  +25  headcount in band     -- can they afford us / are they big enough
  +20  decision-maker title  -- can this person say yes (+10 manager-level)
  +15  buying intent         -- did the message hand-raise (demo, pricing...)
  +15  stack signals         -- tools we integrate with or displace
  -10  personal email        -- penalty: anonymous/low-commitment submission

Deliberately rules-based rather than a model: the team must be able to
read, audit, and tweak why a lead scored the way it did. Every reason
carries its point value so the alert doubles as a scoring audit.
"""
import re

from app.dedupe import is_free_email
from app.models import Enrichment, LeadPayload

TARGET_INDUSTRY_KEYWORDS = [
    "saas", "software", "technology", "internet", "e-commerce", "ecommerce",
    "retail", "fintech", "information technology",
]
# Word-boundary matching, not substring: "Marketing Coordinator" contains the
# substring "coo", which scored a coordinator as a chief operating officer.
# Short acronyms make naive `in` checks actively wrong here.
SENIOR_TITLE_RE = re.compile(
    r"\b(chief|cxo|ceo|cto|cmo|cro|cfo|coo|cio|chro"
    r"|founder|co-founder|vp|svp|evp|vice president|head of|director"
    r"|president|owner|partner"
    # board-level: observed live as "Chairperson of the Board", which scored
    # zero seniority because the list only knew operating titles
    r"|chair|chairman|chairperson|board member|managing director"
    r"|general manager)\b",
    re.IGNORECASE)
MID_TITLE_RE = re.compile(r"\b(manager|lead|principal|supervisor)\b", re.IGNORECASE)

INTENT_KEYWORDS = ["demo", "pricing", "price", "quote", "trial", "evaluate",
                   "evaluation", "implement", "migrate", "switch", "buy",
                   "purchase", "vendor", "compare", "this quarter", "urgent"]

ICP_BAND = (50, 1000)
NEW_IN_ROLE_MONTHS = 9
RECENT_FUNDING_MONTHS = 12

WEIGHTS = {
    "industry_fit": 25,
    "headcount_fit": 25,
    "senior_title": 20,
    "mid_title": 10,
    "intent": 15,
    "tech_signals": 15,
    "new_in_role": 10,
    "recent_funding": 10,
    "freemail_penalty": -10,
}


def score_lead(lead: LeadPayload, enrichment: Enrichment) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    industry = enrichment.industry.lower()
    if industry and any(k in industry for k in TARGET_INDUSTRY_KEYWORDS):
        score += WEIGHTS["industry_fit"]
        reasons.append(f"Industry match: {enrichment.industry} (+{WEIGHTS['industry_fit']})")

    low, high = ICP_BAND
    if enrichment.employee_count is not None:
        # vendors report a bucket; show the bucket, judge on its midpoint
        shown = (f"{enrichment.employee_range} employees"
                 if enrichment.employee_range
                 else f"{enrichment.employee_count:,} employees")
        if low <= enrichment.employee_count <= high:
            score += WEIGHTS["headcount_fit"]
            reasons.append(f"{shown} — within ICP band {low}-{high:,} "
                           f"(+{WEIGHTS['headcount_fit']})")
        else:
            reasons.append(f"{shown} — outside ICP band {low}-{high:,} (+0)")

    title = enrichment.job_title.lower()
    if title:
        if SENIOR_TITLE_RE.search(title):
            score += WEIGHTS["senior_title"]
            reasons.append(
                f"Decision-maker title: {enrichment.job_title} (+{WEIGHTS['senior_title']})")
        elif MID_TITLE_RE.search(title):
            score += WEIGHTS["mid_title"]
            reasons.append(
                f"Manager-level title: {enrichment.job_title} (+{WEIGHTS['mid_title']})")

    message = lead.message.lower()
    intent_hits = [k for k in INTENT_KEYWORDS if k in message]
    if intent_hits:
        score += WEIGHTS["intent"]
        reasons.append(
            f"Buying intent in message: \"{intent_hits[0]}\" (+{WEIGHTS['intent']})")

    if enrichment.tech_keywords:
        score += WEIGHTS["tech_signals"]
        reasons.append(
            "Stack signals: " + ", ".join(enrichment.tech_keywords[:5])
            + f" (+{WEIGHTS['tech_signals']})")

    # New in seat: a decision-maker who changed roles recently is actively
    # re-evaluating their stack. Scored as a trigger bonus rather than a core
    # dimension -- it can push a strong lead to the top of the queue, and the
    # total is clamped at 100.
    months = enrichment.months_in_role
    if months is not None and months <= NEW_IN_ROLE_MONTHS and title:
        score += WEIGHTS["new_in_role"]
        reasons.append(
            f"New in role ({months} months) - active evaluation window "
            f"(+{WEIGHTS['new_in_role']})")

    # Freshly funded companies are actively spending; the round date comes back
    # in the company lookup we already make.
    since = enrichment.months_since_funding
    if since is not None and since <= RECENT_FUNDING_MONTHS:
        score += WEIGHTS["recent_funding"]
        stage = enrichment.funding_stage or "funding round"
        reasons.append(
            f"Raised {stage} {since} months ago - budget available "
            f"(+{WEIGHTS['recent_funding']})")

    if is_free_email(lead.email):
        score += WEIGHTS["freemail_penalty"]
        reasons.append(f"Personal email domain ({WEIGHTS['freemail_penalty']})")

    return max(0, min(score, 100)), reasons


def buying_signals(enrichment: Enrichment) -> list[str]:
    """Account-level triggers worth a rep's attention, newest first.

    This is the honest, free version of what intent-data vendors sell: facts
    the enrichment call already returned, stated plainly, with no claim to
    know who visited a website.
    """
    signals: list[str] = []
    since = enrichment.months_since_funding
    if since is not None and since <= RECENT_FUNDING_MONTHS:
        amount = (f" (${enrichment.last_funding_amount:,.0f})"
                  if enrichment.last_funding_amount else "")
        signals.append(
            f"Raised {enrichment.funding_stage or 'a round'}{amount} "
            f"{since} months ago - budget cycle likely open")
    elif enrichment.funding_stage:
        signals.append(f"Last raise: {enrichment.funding_stage}"
                       + (f", {since} months ago" if since is not None else ""))

    months = enrichment.months_in_role
    if months is not None and months <= NEW_IN_ROLE_MONTHS and enrichment.job_title:
        signals.append(
            f"Contact is {months} months into the {enrichment.job_title} role - "
            "new leaders re-evaluate their stack")

    if enrichment.tech_keywords:
        signals.append("Stack in use: " + ", ".join(enrichment.tech_keywords[:5]))

    if enrichment.revenue_range:
        signals.append(f"Revenue band: ${enrichment.revenue_range}")

    if enrichment.investors:
        signals.append("Backed by " + ", ".join(enrichment.investors[:4]))
    return signals
