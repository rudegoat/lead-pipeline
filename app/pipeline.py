"""Pipeline orchestration: enrich -> score -> upsert (dedupe) -> route -> alert.

Failure philosophy:
- transient API errors retry inside the HubSpot client (backoff);
- anything that still fails lands the full payload in dead_letter.jsonl with
  the error, so no lead is ever silently lost;
- enrichment failure is NOT an error -- the lead proceeds unenriched.
"""
import json
import logging
from datetime import datetime, timezone

from app import config
from app.dedupe import company_domain
from app.enrichment import enrich_lead
from app.hubspot_client import FakeHubSpot, HubSpotClient, match_industry
from app.models import LeadPayload, PipelineResult
from app.routing import RoundRobin
from app.scoring import buying_signals, score_lead
from app.slack import send_lead_alert
from app.visitor_keys import redact

log = logging.getLogger(__name__)

_crm = None


def get_crm():
    """Process-wide CRM client (fake in MOCK mode). Custom score properties
    are bootstrapped once per process, idempotently."""
    global _crm
    if _crm is None:
        _crm = FakeHubSpot() if config.MOCK else HubSpotClient(config.HUBSPOT_TOKEN)
        _crm.ensure_custom_properties()
    return _crm


def dead_letter(payload: dict, error: str) -> None:
    safe_error = redact(error)
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "error": safe_error,
        "payload": payload,
    }
    config.DEAD_LETTER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(config.DEAD_LETTER_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    log.error("dead-lettered lead %s: %s", payload.get("email"), safe_error)


def _would_write(lead: LeadPayload, enrichment, score: int) -> list[str]:
    """Human-readable preview of the external writes a live run skipped."""
    company_name = enrichment.company_name or lead.company
    domain = company_domain(lead.email, lead.website)
    title = enrichment.job_title or "no title on file"
    lines = [
        f"would write: HubSpot contact upsert for {lead.email} "
        f"({title}, score {score}, source {enrichment.source})",
    ]
    if company_name or domain:
        who = company_name or domain
        where = f" ({domain})" if domain and domain not in who else ""
        staff = ""
        if enrichment.employee_count is not None:
            shown = enrichment.employee_range or f"{enrichment.employee_count}"
            staff = f", {shown} employees"
        industry = f", {enrichment.industry}" if enrichment.industry else ""
        lines.append(
            f"would write: HubSpot company upsert for {who}{where}{industry}{staff}")
    name = f"{lead.first_name} {lead.last_name}".strip() or lead.email
    lines.append(f"would write: Slack alert for {name} — {score}/100")
    return lines


def _seen(enrichment) -> dict:
    return {
        "company_name": enrichment.company_name,
        "company_description": enrichment.company_description,
        "tech_keywords": list(enrichment.tech_keywords),
    }


def _external_writes_allowed(crm) -> bool:
    """Injected clients and MOCK stay local. Real HubSpot/Slack need the flag."""
    if crm is not None or config.MOCK:
        return True
    return config.writes_enabled()


def process_lead(lead: LeadPayload, crm=None, router: RoundRobin | None = None) -> PipelineResult:
    enrichment = enrich_lead(lead)          # never raises; worst case source="none"
    score, reasons = score_lead(lead, enrichment)

    if not _external_writes_allowed(crm):
        return PipelineResult(
            status="processed",
            score=score,
            score_reasons=reasons,
            enrichment_source=enrichment.source,
            writes_applied=False,
            would_write=_would_write(lead, enrichment, score),
            **_seen(enrichment),
        )

    crm = crm or get_crm()
    router = router or RoundRobin()
    signals = buying_signals(enrichment)

    try:
        company_name = enrichment.company_name or lead.company
        domain = company_domain(lead.email, lead.website)

        company_id, company_created = "", False
        if company_name or domain:
            company_id, company_created = crm.upsert_company(
                domain,
                company_name or domain,
                {
                    "industry": match_industry(
                        enrichment.industry,
                        crm.industry_options() if hasattr(crm, "industry_options") else []),
                    "industry_raw": enrichment.industry,
                    "numberofemployees": enrichment.employee_count,
                    "employee_range": enrichment.employee_range,
                    "description": enrichment.company_description,
                    "city": enrichment.city,
                    "state": enrichment.state,
                    "country": enrichment.country,
                    "founded_year": enrichment.founded_year,
                    "linkedin_company_page": enrichment.linkedin_url,
                    "phone": enrichment.phone,
                    "funding_stage": enrichment.funding_stage,
                    "last_funding_date": enrichment.last_funding_date,
                    "months_since_funding": enrichment.months_since_funding,
                    "revenue_range": enrichment.revenue_range,
                    "key_investors": ", ".join(enrichment.investors),
                    "buying_signals": "\n".join(f"• {s}" for s in signals),
                    "account_icp_score": score,
                },
            )

        contact_id, contact_created = crm.upsert_contact(
            lead.email,
            {
                "firstname": lead.first_name,
                "lastname": lead.last_name,
                "jobtitle": enrichment.job_title,
                "company": company_name,
                "city": enrichment.person_city,
                "state": enrichment.person_state,
                "country": enrichment.person_country,
                "linkedinbio": enrichment.person_linkedin,
                "linkedin_headline": enrichment.person_headline,
                "months_in_role": enrichment.months_in_role,
                "role_start_date": enrichment.role_start_date,
                "hs_lead_status": "NEW",
                "website": lead.website,
                "icp_score": score,
                "icp_reasons": "\n".join(f"• {r}" for r in reasons),
                "enrichment_source": enrichment.source,
            },
        )
        if company_id:
            crm.associate_contact_company(contact_id, company_id)

        if contact_created:
            owner = router.next_owner(crm.list_owner_emails())
            if owner:
                crm.assign_owner(contact_id, owner)
        else:  # repeat submission: report the existing owner, don't reshuffle
            owner = crm.get_contact_owner(contact_id)

        send_lead_alert(lead, score, reasons, owner, contact_id, enrichment.source)

        return PipelineResult(
            status="processed",
            contact_id=contact_id,
            company_id=company_id,
            contact_created=contact_created,
            company_created=company_created,
            score=score,
            score_reasons=reasons,
            owner=owner,
            enrichment_source=enrichment.source,
            # Mock and injected in-memory clients never reach HubSpot or Slack.
            writes_applied=not config.MOCK,
            **_seen(enrichment),
        )
    except Exception as exc:  # noqa: BLE001 -- boundary: nothing may escape unlogged
        dead_letter(lead.model_dump(), f"{type(exc).__name__}: {exc}")
        return PipelineResult(status="dead_letter", score=score,
                              enrichment_source=enrichment.source,
                              error=str(exc),
                              **_seen(enrichment))
