"""Prospeo enrichment adapter.

Uses Prospeo's domain-search endpoint to pull company facts for the lead's
domain. Response parsing is deliberately defensive (nested .get chains):
if Prospeo changes their schema we degrade to partial/empty enrichment
instead of crashing the pipeline.

NOTE: verify endpoint + response shape against https://prospeo.io/api docs
for your plan; adjust _parse below if your payload differs.
"""
import httpx

from app import config
from app.dedupe import company_domain
from app.enrichment.base import EnrichmentProvider, ProviderError
from app.models import Enrichment, LeadPayload


class ProspeoProvider(EnrichmentProvider):
    name = "prospeo"

    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        if not domain:
            return None
        try:
            resp = httpx.post(
                f"{self.base_url}/domain-search",
                headers={"X-KEY": self.api_key, "Content-Type": "application/json"},
                json={"company": domain, "limit": 1},
                timeout=config.HTTP_TIMEOUT,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc

        data = resp.json()
        if data.get("error"):
            raise ProviderError(str(data.get("message", "prospeo error flag set")))
        return self._parse(data)

    def _parse(self, data: dict) -> Enrichment | None:
        org = (data.get("response") or {}).get("organization") or {}
        if not org:
            return None
        raw_size = org.get("size") or org.get("employee_count")
        try:
            employee_count = int(str(raw_size).split("-")[0]) if raw_size else None
        except ValueError:
            employee_count = None
        return Enrichment(
            source=self.name,
            company_name=org.get("name", "") or "",
            industry=org.get("industry", "") or "",
            employee_count=employee_count,
            company_description=org.get("description", "") or "",
        )
