"""Enrichment waterfall: cache -> providers in cost order -> unenriched.

Provider order: AI-Ark (search calls are credit-cheap) -> Prospeo (1 credit
per domain search) -> domain scrape (free). Unconfigured providers are
skipped; failing providers fall through. Successful results are cached by
domain so retries and demo retakes never re-spend credits. If everything
fails the lead proceeds unenriched -- enrichment must never block a lead.
"""
import logging

from app import config
from app.enrichment import cache
from app.dedupe import company_domain
from app.enrichment.aiark import AIArkProvider
from app.enrichment.base import EnrichmentProvider, ProviderError
from app.enrichment.domain_scrape import DomainScrapeProvider
from app.enrichment.mock import MockProvider
from app.enrichment.prospeo import ProspeoProvider
from app.models import Enrichment, LeadPayload

log = logging.getLogger(__name__)


def build_waterfall() -> list[EnrichmentProvider]:
    if config.MOCK:
        return [MockProvider()]
    providers: list[EnrichmentProvider] = [
        AIArkProvider(config.AIARK_API_KEY, config.AIARK_BASE_URL),
        ProspeoProvider(config.PROSPEO_API_KEY, config.PROSPEO_BASE_URL),
        DomainScrapeProvider(),
    ]
    return [p for p in providers if p.configured]


def enrich_lead(lead: LeadPayload, providers: list[EnrichmentProvider] | None = None) -> Enrichment:
    domain = company_domain(lead.email, lead.website)

    if not config.MOCK:
        cached = cache.get(domain)
        if cached is not None:
            log.info("enrichment cache hit for %s", domain)
            return cached

    for provider in providers if providers is not None else build_waterfall():
        try:
            result = provider.enrich(lead)
        except ProviderError as exc:
            log.warning("provider %s failed: %s", provider.name, exc)
            continue
        except Exception:  # noqa: BLE001 -- schema drift must never block a lead
            log.exception("provider %s raised unexpectedly, skipping", provider.name)
            continue
        if result is not None:
            log.info("enriched %s via %s", lead.email, provider.name)
            if not config.MOCK:
                cache.put(domain, result)
            return result
    log.info("no enrichment available for %s", lead.email)
    return Enrichment(source="none")
