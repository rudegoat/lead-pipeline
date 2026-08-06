# ICP — who we sell to

The same fictional scenario used across this portfolio.

We sell **Vantage**, a sales-engagement platform for B2B outbound teams:
multichannel sequencing, call recording and AI coaching for ramping SDRs, and
pipeline analytics that tie activity to revenue.

This document is the spec. [app/scoring.py](../app/scoring.py) implements it,
and a test asserts the two agree on the size band so they cannot drift apart.

## Scoring rubric

An inbound lead is scored 0-100 across fit, authority, intent, and triggers.
Every point awarded is reported with its reason, so a rep can audit any score.

| Signal | Points | Why it matters |
|---|---|---|
| Industry fit | 25 | B2B software, tech, e-commerce, fintech — where our playbooks apply |
| Headcount 50-1000 | 25 | Big enough to run outbound, small enough to buy without a 12-month procurement cycle |
| Decision-maker title | 20 | C-suite, VP, Head of, Director, founder, board level — can say yes |
| Manager-level title | 10 | Influences the decision but rarely owns the budget |
| Buying intent in the message | 15 | "demo", "pricing", "comparing vendors" — they raised their hand |
| Stack signals | 15 | Tools we integrate with or displace (CRM, analytics, payments) |
| **Trigger: new in role (<= 9 months)** | +10 | A new leader re-evaluates their stack in their first quarter |
| **Trigger: raised in last 12 months** | +10 | Budget cycle is open |
| Personal email domain | -10 | Anonymous, low-commitment submission |

Total is clamped to 0-100. Triggers are bonuses on purpose: they can push a
strong lead to the top of the queue but cannot manufacture a good one.

## Why these thresholds

- **50-1000 employees.** Below 50 there is rarely a dedicated outbound team to
  sell into. Above 1000 the motion becomes enterprise procurement, which is a
  different sales cycle than this product is priced for.
- **9 months for "new in role."** Long enough to cover a first quarter and the
  budget cycle that follows it; short enough that it still means "recently".
- **12 months for funding.** A raise older than a year is context, not a
  trigger — the money has already been allocated.

## What deliberately scores nothing

- **A work email address.** Early versions rewarded it, which is close to
  meaningless: everyone filling in a B2B form has a work email. It is now only
  a penalty in reverse — a personal address costs points.
- **Company size alone, without industry.** A 500-person logistics firm is not
  a better fit than a 200-person SaaS company just for being bigger.
