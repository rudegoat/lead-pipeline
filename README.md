# lead-pipeline

[![ci](https://github.com/rudegoat/lead-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/rudegoat/lead-pipeline/actions/workflows/ci.yml)

Inbound lead automation, live demo on demo data against real APIs: webhook → person + company enrichment waterfall → intent-aware ICP scoring → dedupe → idempotent CRM upsert → owner routing → Slack alert.

> 🌐 **Live demo instance on demo data:** [lead-pipeline-one.vercel.app](https://lead-pipeline-one.vercel.app) — `/health` and the sample-results tab are public. Sample rows are a real homepage scrape from 12 December 2026; the sender on those rows is synthetic. A live run accepts a bare domain. Leave the access key blank to read the public homepage only, send your own Prospeo or AI-Ark key, or use a demo access key for the server's provider accounts. HubSpot creates and Slack posts stay off unless `ENABLE_WRITES=true`.
>
> 🎥 **2-minute demo:** _Loom link coming soon_

## The problem

Inbound leads land in a CRM raw: no firmographics, no score, duplicated on every resubmission, and routed by whoever notices first. Reps research and de-duplicate instead of selling, and pipeline reporting sits on dirty data.

This service turns a form submission into a scored, enriched, deduplicated, owner-assigned CRM record with a Slack alert — in seconds, unattended, from a serverless deployment.

## Architecture

```mermaid
flowchart TD
    A["Website form<br/>POST /webhook/lead + secret"] --> RL{"Auth + rate limit"}
    RL -->|"401 / 429"| STOP["Rejected"]
    RL -->|ok| CACHE{"Domain already enriched?"}

    CACHE -->|"cache hit - 0 credits"| SCORE
    CACHE -->|miss| W1

    subgraph WF ["Enrichment waterfall - first success wins"]
        direction TB
        W1["1. AI-Ark<br/>person lookup + company search"] -->|"no match"| W2
        W2["2. Prospeo<br/>enrich-person / enrich-company"] -->|"no match"| W3
        W3["3. Domain scrape<br/>free fallback"] -->|"nothing found"| W4["Proceed unenriched"]
    end

    W1 & W2 & W3 & W4 --> GUARD{"Trust guard<br/>does the matched employer<br/>match the lead's company?"}
    GUARD -->|no| DROP["Discard person data,<br/>keep company data"]
    GUARD -->|yes| SCORE
    DROP --> SCORE

    SCORE["ICP scoring<br/>fit, authority, intent, triggers"] --> WRITE{"ENABLE_WRITES?"}
    WRITE -->|no, the default| PREVIEW["would-write preview<br/>no CRM record, no Slack post"]
    WRITE -->|yes| DD{"Dedupe<br/>email, then domain,<br/>then fuzzy company name"}
    DD --> UP["Idempotent upsert<br/>contact + company + score + signals"]
    UP --> ROUTE["Round-robin owner<br/>on first creation only"]
    ROUTE --> SLACK["Slack alert with score breakdown"]
    UP -.->|"permanent failure"| DL[("dead_letter.jsonl")]
```

The ICP itself is a document the revenue team can argue with — [config/icp.md](config/icp.md) — and a test fails the build if the code and the doc disagree on the size band or trigger windows.

## Design decisions

- **Idempotency is the contract.** Email is the natural key for contacts, domain for companies. Re-running the same payload updates in place — never duplicates. Empty values are dropped on update so a sparse resubmission can't blank enriched fields.
- **Vendor data is probabilistic — validate before writing.** A lookup for `patrick@stripe.com` returned a Stripe *product manager* named Patrick, not the CEO. Both adapters carry a **trust guard**: person data is discarded unless the matched employer fuzzy-matches the lead's stated company.
- **Headcount is a band, not a number.** Vendors return `{start: 51, end: 200}`. Reading `end` inflated every company to the top of its bucket — a 51-200 company was written as "200". We now store the band verbatim and score on its midpoint, so an 11-50 company can't qualify for a 50-1000 ICP just because its ceiling grazes the floor.
- **Enums are read, not guessed.** HubSpot's `industry` accepts 148 specific values and rejects everything else. A hand-written map covered 17 and silently dropped the rest. The allowed options are now fetched from the property definition and matched against, with the vendor's raw string preserved alongside.
- **Buying signals over invented intent.** Funding stage, round dates, investors and revenue band come back in a call we already make. A raise inside 12 months scores a trigger; an older one is written as context. Website-visitor and research "intent" are deliberately **not** simulated — fabricating them would make every other number here untrustworthy.
- **Triggers, not just fit.** A decision-maker under 9 months in role is re-evaluating their stack. Scored as a bonus that can push a strong lead to the top, never manufacture a good one.
- **Enrichment never blocks a lead.** Providers are adapters tried in cost order; unconfigured ones are skipped, failures fall through, worst case the lead lands unenriched. Rate limits (429) retry with exponential backoff.
- **Credits are a budget.** Successful enrichments cache by domain — retries, demos and duplicate submissions cost zero.
- **Scoring is auditable.** Every reason carries its point value, and score plus reasons are written to bootstrapped CRM properties so reps can sort a contact list by fit.
- **No lead is silently lost.** Transient errors retry with backoff; permanent failures append the full payload to a dead-letter log for replay.

## Quickstart (mock mode — zero keys, zero accounts)

```bash
git clone https://github.com/rudegoat/lead-pipeline
cd lead-pipeline
python -m venv .venv && . .venv/Scripts/activate   # Windows; use bin/activate elsewhere
pip install -r requirements.txt
pytest -q                                          # offline; no API keys
MOCK=true python -m app.main                       # demo on bundled fixture data
```

Open http://127.0.0.1:8000 → submit the form → the result card shows enrichment source, score with reasons, dedupe outcome and owner. Mock Slack alerts land in `.state/slack_log.jsonl`. The mock fixtures in `fixtures/leads.json` are fictional companies on `.example` domains. The public sample (`fixtures/sample_results.json`) is a real homepage scrape.

## Real mode / deploy your own

```bash
cp .env.example .env   # fill in your keys
python -m app.main     # local
npx vercel deploy      # or your own serverless host
```

| Variable | Purpose |
|---|---|
| `HUBSPOT_TOKEN` | Service key: contacts + companies read/write, plus schema write for the custom properties |
| `AIARK_API_KEY` | Enrichment provider #1 (person + company) |
| `PROSPEO_API_KEY` | Enrichment provider #2 |
| `SLACK_WEBHOOK_URL` | Lead alerts |
| `WEBHOOK_SECRET` | Gates the webhook; the demo page stores it per browser |
| `MOCK` | `true` = fixtures only, no network, no keys |
| `ENABLE_API_DOCS` | `true` exposes `/docs`, `/redoc`, and `/openapi.json`; hidden when unset |
| `ENABLE_WRITES` | `true` allows HubSpot creates/updates and Slack posts. Off by default |
| `DEMO_RATE_PER_HOUR` | Demo-access-key runs per IP per hour. Default 5. These use the server's provider keys |
| `DEMO_DAILY_CAP` | Demo-access-key runs per UTC day across all visitors. Default 40 |
| `DEMO_BYOK_RATE_PER_HOUR` | Own-key runs, and homepage-only runs with no key, per IP per hour. Default 20. They do not use the server's provider keys |
| `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN` | Optional shared counters. Without them, each serverless instance counts in memory |
| `DEMO_MAX_BODY_BYTES` | Max webhook body. Default 16384. Visitor provider keys are capped at 256 characters. There is no LLM call, so there is no max-token setting |
| `STATE_DIR` / `DEAD_LETTER_PATH` | Override for read-only filesystems (`/tmp` on Vercel) |

Custom properties bootstrap themselves on the first run with `ENABLE_WRITES=true` — no manual CRM setup. With writes off, that bootstrap does not run.

## What lands in the CRM

**Contact:** job title, city, state, country, LinkedIn URL and headline, months in current role, role start date, company name, lead status, ICP score, scoring reasons, enrichment source.

**Company:** name, domain, industry (enum + raw), employee count and band, description, city, state, country, founded year, LinkedIn page, phone, funding stage, last funding date, months since raise, revenue band, key investors, buying signals, account ICP score.

## Tests

90 tests, concentrated on the failures that show up against live APIs:

- **Dedupe:** naming variants match, different companies don't, legal suffixes strip only at word end.
- **Idempotency:** same payload twice → one contact, one company, same IDs; owners don't reshuffle.
- **Scoring:** board-level and C-suite titles count; individual-contributor titles don't (word-boundary matching, after "Marketing Coordinator" once matched "coo"); tenure and funding triggers fire only inside their windows; unknown data is never penalised.
- **Provider parsing:** pinned to captured live responses — `"None"` strings, phone objects, headcount bands, wrong-person guards, Prospeo's 400-as-no-match.
- **Failure paths:** CRM outage → dead letter with full payload; unenrichable lead still reaches the CRM; cached domains never re-hit providers.
- **Spec drift:** the ICP doc and the code must agree.

## Observed metrics (live demo instance on demo data)

- End-to-end processing: **~4–8 s** cold, **< 2 s** on cache hits.
- Duplicate records across repeated submissions: **0**.
- Enrichment spend: **~0.6 credits per net-new domain, 0 for repeats**.
- Fields written per enriched lead: **30+** across contact and company.
- Rate limiting: a demo access key allows 5 live runs per IP per hour and 40 per UTC day across all visitors. An own-key run, or a homepage-only run with no key, allows 20 per IP per hour and does not spend that daily cap. 429 with `Retry-After`. In-memory per instance unless Upstash Redis is configured.

## Tools and APIs used

| Layer | What |
|---|---|
| CRM | HubSpot CRM API v3 and v4 — objects, search, associations, property definitions |
| Enrichment | AI-Ark (person reverse-lookup, company search), Prospeo (enrich-person, enrich-company) |
| Fallback | Direct HTTP fetch of the company's own site, no vendor |
| Messaging | Slack Incoming Webhooks (Block Kit) |
| Key libraries | httpx, pydantic, rapidfuzz (fuzzy company matching), tenacity (retry with backoff), python-dotenv |
| Language / runtime | Python 3.11+, FastAPI, Uvicorn |
| Hosting | Vercel serverless functions |
| CI | GitHub Actions (tests on push, scheduled health check) |
| Testing | pytest — full suite runs offline with no API keys |

No LLM is used in this repo — scoring is deliberately rules-based so a revenue
team can read, audit and change it.

## License

MIT
