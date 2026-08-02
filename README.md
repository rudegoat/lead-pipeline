# lead-pipeline

[![ci](https://github.com/rudegoat/lead-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/rudegoat/lead-pipeline/actions/workflows/ci.yml)

Inbound lead automation, deployed and live: webhook → person + company enrichment waterfall → intent-aware ICP scoring → dedupe → idempotent CRM upsert → owner routing → Slack alert.

> 🌐 **Live instance:** [lead-pipeline-one.vercel.app](https://lead-pipeline-one.vercel.app) — `/health` is public; the demo form requires an access key (vendor credits are gated).
>
> 🎥 **2-minute demo:** _Loom link coming soon_

## The problem

Inbound leads from a website form typically land in a CRM raw: no firmographics, no score, duplicated on every resubmission, and routed by whoever notices first. Reps research and de-duplicate instead of selling, and pipeline reporting sits on dirty data.

This service turns a form submission into a scored, enriched, deduplicated, owner-assigned CRM record with a Slack alert — in seconds, unattended, from a serverless deployment.

## Architecture

```mermaid
flowchart LR
    A[Any website form\nPOST /webhook/lead\n+ secret header] --> C{Cache hit?}
    C -->|yes, 0 credits| S[ICP scoring]
    C -->|no| B{Enrichment waterfall}
    B -->|1. person + company| K[AI-Ark\nreverse-lookup + search]
    B -->|2. person + company| P[Prospeo\nenrich-person / company]
    B -->|3. free fallback| D[Domain scrape]
    B -->|all fail| U[Proceed unenriched]
    B --> S
    S --> DD{Dedupe\nemail + domain + fuzzy name}
    DD --> E[Idempotent upsert\ncontact + company + score props]
    E --> F[Round-robin routing\nfirst contact only]
    F --> G[Slack Block Kit alert]
    E -. permanent failure .-> X[(dead_letter.jsonl)]
```

## Design decisions

- **Idempotency is the contract.** Email is the natural key for contacts, domain for companies. Re-running the same payload updates in place — never duplicates (verified by tests and in production). Empty values are dropped on update so sparse re-submissions can't blank enriched fields.
- **Vendor data is probabilistic — validate before writing.** Email→person matching is fallible (a lookup for `patrick@stripe.com` returned a Stripe *product manager* named Patrick, not the CEO). Both adapters carry a **trust guard**: person data is discarded unless the matched employer fuzzy-matches the lead's stated company.
- **Enrichment never blocks a lead.** Providers are adapters tried in cost order; unconfigured ones are skipped, failures fall through, worst case the lead lands unenriched. Free-tier rate limits (429) retry with exponential backoff.
- **Credits are a budget.** Successful enrichments are cached by domain — retries, demos, and duplicate submissions cost zero. Observed cost: ~0.6 credits per net-new domain, 0 thereafter.
- **Real-world CRM quirks are handled, not hidden:** HubSpot's `industry` is an enum (free-text 400s → mapped, unmapped dropped), AI-Ark ships `"None"` strings and phone objects, Prospeo signals no-match as an HTTP 400. Parser tests are pinned to captured live response shapes.
- **Scoring is auditable.** Weighted rules with the point value in every reason — fit (industry + headcount), authority (title), intent (hand-raise language in the message), stack signals, freemail penalty. Score and reasons are written to bootstrapped custom CRM properties (`icp_score`, `icp_reasons`, `enrichment_source`), so reps can sort a contact list by score.
- **No lead is silently lost.** Transient CRM errors retry with backoff; permanent failures append the full payload to a dead-letter log for replay.
- **The deployed instance is gated.** The code is open; the running instance requires `X-Webhook-Secret`, so strangers can't spend its vendor credits or spam its CRM.

## Quickstart (mock mode — zero keys, zero accounts)

```bash
git clone https://github.com/rudegoat/lead-pipeline
cd lead-pipeline
python -m venv .venv && . .venv/Scripts/activate   # Windows; use bin/activate on mac/linux
pip install -r requirements.txt
pytest -q                                          # 28 tests, all offline
MOCK=true python -m app.main                       # demo on bundled fixture data
```

Open http://127.0.0.1:8000 → submit the form → the result card shows enrichment source, score with reasons, dedupe outcome, and owner. Mock Slack alerts land in `.state/slack_log.jsonl`. All fixture data is invented.

## Real mode / deploy your own

```bash
cp .env.example .env   # fill in your keys
python -m app.main     # local
npx vercel deploy      # or your own serverless instance
```

| Variable | Purpose |
|---|---|
| `HUBSPOT_TOKEN` | HubSpot service key (contacts/companies/deals/owners + schema write for score properties) |
| `AIARK_API_KEY` | Enrichment provider #1 (person + company) |
| `PROSPEO_API_KEY` | Enrichment provider #2 |
| `SLACK_WEBHOOK_URL` | Incoming webhook for lead alerts |
| `WEBHOOK_SECRET` | Gates the deployed webhook; demo form passes it via `?key=` |
| `MOCK` | `true` = fixtures only, no network, no keys |
| `STATE_DIR` / `DEAD_LETTER_PATH` | Override for read-only filesystems (`/tmp` on Vercel) |

Custom score properties bootstrap themselves on first run — no manual HubSpot setup.

## Tests

The suite concentrates on what actually breaks in production:

- **Dedupe:** naming variants match ("BrightLoop Inc." = "BRIGHTLOOP, Inc"), different companies don't, legal suffixes strip only at word end.
- **Idempotency:** same payload twice → one contact, one company, same IDs; owners don't reshuffle on resubmission.
- **Provider parsing:** pinned to captured live responses — `"None"` strings, phone objects, position_groups, wrong-person guards, Prospeo's 400-as-no-match.
- **Failure paths:** CRM outage → dead letter with full payload; unenrichable lead still reaches the CRM; cached domains never re-hit providers.

## Observed metrics (production instance)

- End-to-end lead processing: **~4–8 s** with cold enrichment, **< 2 s** on cache hits.
- Duplicate records across repeated submissions of the same lead: **0** (email + domain + fuzzy-name dedupe).
- Enrichment spend: **~0.6 credits per net-new domain, 0 for repeats** (domain cache + vendors' free re-enrich windows).
- Fields written per enriched lead: **14** across contact + company (title, location, LinkedIn, firmographics, score + audit trail).

## License

MIT
