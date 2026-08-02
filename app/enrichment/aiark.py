"""AI-Ark enrichment adapter.

AI-Ark's endpoint layout is configured via env (AIARK_BASE_URL) so the
adapter can be wired to their current API docs without a code change.
While AIARK_BASE_URL is unset the provider reports itself unconfigured and
the waterfall skips it.

TODO: confirm request/response shape against AI-Ark's API docs and tighten
_parse accordingly.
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
        self.base_url = base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        if not domain:
            return None
        try:
            resp = httpx.post(
                f"{self.base_url}/enrich",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"email": lead.email, "domain": domain},
                timeout=config.HTTP_TIMEOUT,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc
        return self._parse(resp.json())

    def _parse(self, data: dict) -> Enrichment | None:
        person = data.get("person") or {}
        org = data.get("company") or data.get("organization") or {}
        if not person and not org:
            return None
        raw_count = org.get("employee_count") or org.get("size")
        try:
            employee_count = int(raw_count) if raw_count is not None else None
        except (TypeError, ValueError):
            employee_count = None
        return Enrichment(
            source=self.name,
            job_title=person.get("title", "") or "",
            seniority=person.get("seniority", "") or "",
            company_name=org.get("name", "") or "",
            industry=org.get("industry", "") or "",
            employee_count=employee_count,
            company_description=org.get("description", "") or "",
        )
