"""Last-resort enrichment: scrape the company's own homepage.

Costs nothing and needs no vendor account, which makes it the safety net
when paid providers are out of credits. Pulls <title>, meta description,
and looks for well-known GTM/martech tool mentions as tech signals.
"""
import re

import httpx

from app import config
from app.dedupe import company_domain
from app.enrichment.base import EnrichmentProvider, ProviderError
from app.models import Enrichment, LeadPayload

TECH_SIGNALS = [
    "hubspot", "salesforce", "marketo", "segment", "intercom", "drift",
    "zendesk", "stripe", "shopify", "klaviyo", "amplitude", "mixpanel",
]

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_META_DESC_RE = re.compile(
    r'<meta[^>]+(?:name=["\']description["\']|property=["\']og:description["\'])'
    r'[^>]+content=["\'](.*?)["\']',
    re.IGNORECASE | re.DOTALL,
)


class DomainScrapeProvider(EnrichmentProvider):
    name = "domain_scrape"

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        if not domain:
            return None
        try:
            resp = httpx.get(
                f"https://{domain}",
                timeout=config.HTTP_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": "lead-pipeline/1.0 (+enrichment fallback)"},
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc

        html = resp.text[:200_000]
        title_m = _TITLE_RE.search(html)
        desc_m = _META_DESC_RE.search(html)
        lowered = html.lower()
        signals = [t for t in TECH_SIGNALS if t in lowered]

        description = (desc_m.group(1) if desc_m else "").strip()
        page_title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""
        if not (page_title or description or signals):
            return None
        return Enrichment(
            source=self.name,
            company_name=page_title.split("|")[0].split("-")[0].strip()[:100],
            company_description=description[:500],
            tech_keywords=signals,
        )
