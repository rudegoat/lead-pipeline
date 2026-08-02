"""Prospeo enrichment adapter (prospeo.io/api-docs, X-KEY auth).

Uses the current v2 endpoints (the old /domain-search is deprecated):
1. /enrich-person from the lead's email (1 credit when matched) -- returns
   both person title and company facts in one call. Guarded against
   wrong-person matches like the AI-Ark adapter.
2. /enrich-company by domain (1 credit when matched) as fallback.

No charge when nothing matches, and re-enriching the same record within
90 days is free -- which stacks with our local cache.
"""
import httpx

from app import config
from app.dedupe import company_domain, is_same_company
from app.enrichment.base import EnrichmentProvider, ProviderError
from app.enrichment.tech_filter import filter_tech
from app.models import Enrichment, LeadPayload


def _to_int(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


class ProspeoProvider(EnrichmentProvider):
    name = "prospeo"

    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _post(self, path: str, body: dict) -> dict:
        try:
            resp = httpx.post(
                f"{self.base_url}{path}",
                headers={"X-KEY": self.api_key, "Content-Type": "application/json"},
                json=body,
                timeout=config.HTTP_TIMEOUT,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if "NO_MATCH" in exc.response.text:
                return {}  # Prospeo reports "no match" as a 400 -- normal outcome
            raise ProviderError(f"{exc} | body: {exc.response.text[:200]}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc
        data = resp.json()
        if data.get("error"):
            return {}  # no match is a normal outcome
        return data

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        if not domain:
            return None

        data = self._post("/enrich-person", {"data": {"email": lead.email}})
        person = data.get("person") or {}
        company = data.get("company") or {}

        # Trust guard: discard a person match whose employer isn't the
        # lead's company; fall back to straight company enrichment.
        if lead.company and company.get("name") and not is_same_company(
                lead.company, company["name"]):
            person, company = {}, {}

        if not company:
            data = self._post("/enrich-company",
                              {"data": {"company_website": domain}})
            company = data.get("company") or {}

        if not person and not company:
            return None

        location = company.get("location") or {}
        technologies = [
            t.get("name", "") if isinstance(t, dict) else str(t)
            for t in (company.get("technology") or [])
        ]
        return Enrichment(
            source=self.name,
            job_title=person.get("current_job_title", "") or "",
            company_name=company.get("name", "") or "",
            industry=company.get("industry", "") or "",
            employee_count=_to_int(company.get("employee_count")),
            company_description=(company.get("description", "") or "")[:500],
            tech_keywords=filter_tech(technologies),
            city=location.get("city", "") or "",
            country=location.get("country", "") or "",
            founded_year=_to_int(company.get("founded")),
            linkedin_url=company.get("linkedin_url", "") or "",
        )
