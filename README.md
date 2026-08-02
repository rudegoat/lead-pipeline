# lead-pipeline

[![ci](https://github.com/rudegoat/lead-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/rudegoat/lead-pipeline/actions/workflows/ci.yml)

Inbound lead automation: webhook → enrichment waterfall → ICP scoring → dedupe → idempotent CRM upsert → owner routing → Slack alert.

> 🎥 **2-minute demo:** _Loom link coming soon_

## The problem

Inbound leads from a website form typically land in a CRM raw: no firmographics, no score, duplicated on every resubmission, and routed by whoever notices first. Reps waste time researching and de-duplicating instead of selling, and marketing can't trust pipeline data built on dirty records.

This service turns a form submission into a scored, enriched, deduplicated, owner-assigned CRM record with a Slack alert — in seconds, unattended.

## Architecture

```mermaid
flowchart LR
    A[Form / webhook\nPOST /webhook/lead] --> B{Enrichment waterfall}
    B -->|1| P[Prospeo]
    B -->|2| K[AI-Ark]
    B -->|3| S[Domain scrape]
    B -->|all fail| U[Proceed unenriched]
    B --> C[ICP scoring\n0-100 + reasons]
    C --> D{Dedupe\nemail + domain + fuzzy name}
    D --> E[Idempotent upsert\nHubSpot contact + company]
    E --> F[Round-robin\nowner routing]
    F --> G[Slack alert]
    E -. permanent failure .-> X[(dead_letter.jsonl)]
```

## Design decisions

- **Idempotency is the contract.** Email is the natural key for contacts, domain for companies. Re-running the same payload updates in place — verified by tests, never duplicates.
- **Enrichment never blocks a lead.** Providers are adapters tried in order (Prospeo → AI-Ark → scraping the company's own homepage). Unconfigured providers are skipped; failing providers fall through; worst case the lead lands unenriched.
- **Dedupe handles the real-world mess.** "BrightLoop Inc.", "BRIGHTLOOP, Inc" and "brightloop" are one company: legal-suffix stripping + punctuation normalization + fuzzy matching (rapidfuzz, threshold 90).
- **Transparent scoring.** Weighted rules with human-readable reasons in every alert — a RevOps teammate can audit and tweak weights in one file ([app/scoring.py](app/scoring.py)).
- **No lead is silently lost.** Transient CRM errors retry with exponential backoff; permanent failures append the full payload to `dead_letter.jsonl` for replay.
- **Repeat submissions don't reshuffle ownership.** Round-robin assignment fires only on first contact creation.

## Quickstart (mock mode — zero keys, zero accounts)

```bash
git clone https://github.com/rudegoat/lead-pipeline
cd lead-pipeline
python -m venv .venv && . .venv/Scripts/activate   # Windows; use bin/activate on mac/linux
pip install -r requirements.txt
pytest -q                                          # green suite
```

Run the API on bundled fixture data (all invented companies):

```bash
MOCK=true python -m app.main
```

Open http://127.0.0.1:8000 → submit the demo form → the JSON result shows enrichment source, score with reasons, dedupe outcome, and owner. Mock Slack alerts are written to `.state/slack_log.jsonl`.

## Real mode

```bash
cp .env.example .env   # then fill in your keys
python -m app.main
```

| Variable | Purpose |
|---|---|
| `HUBSPOT_TOKEN` | HubSpot service key (scopes: contacts, companies, deals R/W, owners R) |
| `PROSPEO_API_KEY` | Enrichment provider #1 (optional) |
| `AIARK_API_KEY` + `AIARK_BASE_URL` | Enrichment provider #2 (optional) |
| `SLACK_WEBHOOK_URL` | Incoming webhook for lead alerts |
| `MOCK` | `true` = fixtures only, no network |

Missing enrichment keys are fine — the waterfall degrades gracefully down to homepage scraping. That's a feature: vendor credits running out must never stop lead flow.

## Tests

The suite concentrates on the logic that actually breaks in production:

- **Dedupe:** naming variants match, different companies don't, suffixes only strip at word end.
- **Idempotency:** same payload twice → one contact, one company, same IDs.
- **Routing:** owners rotate across new leads; repeat submissions keep their owner.
- **Failure paths:** CRM outage → dead letter with full payload; unenrichable lead still reaches the CRM.

## Metrics

_Populated after first production-style run — processing volume, latency, duplicate rate across re-runs._

## License

MIT
