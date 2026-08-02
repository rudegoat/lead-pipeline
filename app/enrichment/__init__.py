"""Enrichment waterfall: try providers in order, first success wins.

Provider order: Prospeo -> AI-Ark -> domain scrape. Providers that are not
configured (missing key) are skipped silently; providers that error are
logged and skipped. If everything fails the lead proceeds unenriched --
enrichment must never block a lead from reaching the CRM.
"""
import logging

from app import config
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
        ProspeoProvider(config.PROSPEO_API_KEY, config.PROSPEO_BASE_URL),
        AIArkProvider(config.AIARK_API_KEY, config.AIARK_BASE_URL),
        DomainScrapeProvider(),
    ]
    return [p for p in providers if p.configured]


def enrich_lead(lead: LeadPayload, providers: list[EnrichmentProvider] | None = None) -> Enrichment:
    for provider in providers if providers is not None else build_waterfall():
        try:
            result = provider.enrich(lead)
        except ProviderError as exc:
            log.warning("provider %s failed: %s", provider.name, exc)
            continue
        if result is not None:
            log.info("enriched %s via %s", lead.email, provider.name)
            return result
    log.info("no enrichment available for %s", lead.email)
    return Enrichment(source="none")
