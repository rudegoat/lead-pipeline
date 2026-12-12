"""Enrichment waterfall: cache -> providers in cost order -> unenriched.

Provider order: AI-Ark (search calls are credit-cheap) -> Prospeo (1 credit
per domain search) -> domain scrape (free). Unconfigured providers are
skipped; failing providers fall through. Successful results are cached by
domain so retries and demo retakes never re-spend credits. If everything
fails the lead proceeds unenriched -- enrichment must never block a lead.

A request that brings its own keys, or that runs the homepage scrape with
no key, never reads the server's provider keys. Its cache entry is keyed
separately so one caller's paid result is not served to another caller.
"""
import hashlib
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
from app.visitor_keys import current_visitor_keys, redact

log = logging.getLogger(__name__)


def _cache_domain(domain: str) -> str:
    visitor = current_visitor_keys()
    if visitor is None or not domain:
        return domain
    digest = hashlib.sha256(
        f"{visitor.prospeo}\n{visitor.aiark}".encode("utf-8")
    ).hexdigest()[:16]
    return f"visitor:{digest}:{domain}"


def build_waterfall() -> list[EnrichmentProvider]:
    if config.MOCK:
        return [MockProvider()]
    visitor = current_visitor_keys()
    if visitor is not None:
        aiark_key, prospeo_key = visitor.aiark, visitor.prospeo
    else:
        aiark_key, prospeo_key = config.AIARK_API_KEY, config.PROSPEO_API_KEY
    providers: list[EnrichmentProvider] = [
        AIArkProvider(aiark_key, config.AIARK_BASE_URL),
        ProspeoProvider(prospeo_key, config.PROSPEO_BASE_URL),
        DomainScrapeProvider(),
    ]
    return [p for p in providers if p.configured]


def enrich_lead(lead: LeadPayload, providers: list[EnrichmentProvider] | None = None) -> Enrichment:
    domain = company_domain(lead.email, lead.website)
    stored = _cache_domain(domain)

    if not config.MOCK:
        cached = cache.get(stored)
        if cached is not None:
            log.info("enrichment cache hit for %s", domain)
            return cached

    for provider in providers if providers is not None else build_waterfall():
        try:
            result = provider.enrich(lead)
        except ProviderError as exc:
            log.warning("provider %s failed: %s", provider.name, redact(str(exc)))
            continue
        except Exception as exc:  # noqa: BLE001 -- schema drift must never block a lead
            log.warning(
                "provider %s raised %s: %s",
                provider.name, type(exc).__name__, redact(str(exc)))
            continue
        if result is not None:
            log.info("enriched %s via %s", lead.email, provider.name)
            if not config.MOCK:
                cache.put(stored, result)
            return result
    log.info("no enrichment available for %s", lead.email)
    return Enrichment(source="none")
