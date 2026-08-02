"""AI-Ark enrichment adapter.

Uses the Company Search API (docs.ai-ark.com): POST /v1/companies filtered
by domain, X-TOKEN auth. Search calls don't consume email-export credits,
which makes this the cheapest paid provider in the waterfall -- it runs
before Prospeo on purpose.
"""
import httpx

from app import config
from app.dedupe import company_domain
from app.enrichment.base import EnrichmentProvider, ProviderError
from app.models import Enrichment, LeadPayload


class AIArkProvider(EnrichmentProvider):
    name = "aiark"

    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = (base_url or "https://api.ai-ark.com/api/developer-portal").rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        if not domain:
            return None
        try:
            resp = httpx.post(
                f"{self.base_url}/v1/companies",
                headers={"X-TOKEN": self.api_key,
                         "Content-Type": "application/json"},
                json={
                    "account": {"domain": {"any": {"include": [domain]}}},
                    "page": 0,
                    "size": 1,
                },
                timeout=config.HTTP_TIMEOUT,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc
        return self._parse(resp.json())

    def _parse(self, data: dict) -> Enrichment | None:
        results = data.get("companies") or data.get("results") or data.get("content") or []
        if isinstance(results, dict):
            results = results.get("content", [])
        if not results:
            return None
        company = results[0]
        summary = company.get("summary") or {}
        staff = summary.get("staff") or {}
        try:
            employee_count = int(staff.get("total")) if staff.get("total") is not None else None
        except (TypeError, ValueError):
            employee_count = None
        technologies = [
            t.get("name", "") if isinstance(t, dict) else str(t)
            for t in (company.get("technologies") or [])
        ]
        technologies = [t for t in technologies if t]
        return Enrichment(
            source=self.name,
            company_name=summary.get("name", "") or "",
            industry=summary.get("industry", "") or "",
            employee_count=employee_count,
            company_description=(summary.get("description", "") or "")[:500],
            tech_keywords=[str(t).lower() for t in technologies[:10]],
        )
