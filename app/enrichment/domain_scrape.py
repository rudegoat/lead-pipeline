"""Last-resort enrichment: scrape the company's own homepage.

Costs nothing and needs no vendor account, which makes it the safety net
when paid providers are out of credits. Pulls <title>, meta description,
and looks for well-known GTM/martech tool mentions as tech signals.

The website field is caller-controlled, so this only fetches public https
hosts. Private, loopback, link-local, and raw-IP targets are refused.
"""
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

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


_BLOCKED_SUFFIXES = (
    ".local", ".localhost", ".internal", ".example", ".invalid", ".test",
    ".home", ".lan", ".example.com", ".example.org", ".example.net",
)
_BLOCKED_HOSTS = {"localhost", "0.0.0.0", "example.com", "example.org", "example.net"}
_MAX_HTML_BYTES = 200_000
_MAX_REDIRECTS = 2


def public_https_url(host: str) -> str | None:
    """https URL for a public hostname, or None when the target is not safe."""
    name = (host or "").strip().lower().rstrip(".")
    if not name or any(ch in name for ch in "/\\@:?#[]"):
        return None
    if name in _BLOCKED_HOSTS or name.endswith(_BLOCKED_SUFFIXES):
        return None
    try:
        ipaddress.ip_address(name)
        return None
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return None
    if not infos:
        return None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            return None
    return f"https://{name}/"


class DomainScrapeProvider(EnrichmentProvider):
    name = "domain_scrape"

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        url = public_https_url(domain)
        if url is None:
            return None
        try:
            resp = self._fetch(url)
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc
        if resp is None:
            return None

        html = resp.text[:_MAX_HTML_BYTES]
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

    def _fetch(self, url: str) -> httpx.Response | None:
        headers = {"User-Agent": "lead-pipeline/1.0 (+enrichment fallback)"}
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            host = urlparse(current).hostname or ""
            if urlparse(current).scheme != "https" or public_https_url(host) is None:
                return None
            resp = httpx.get(
                current,
                timeout=config.HTTP_TIMEOUT,
                follow_redirects=False,
                headers=headers,
            )
            if resp.status_code in {301, 302, 303, 307, 308}:
                location = resp.headers.get("location", "")
                if not location:
                    return None
                current = urljoin(current, location)
                continue
            resp.raise_for_status()
            return resp
        return None
