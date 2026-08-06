"""AI-Ark enrichment adapter (docs.ai-ark.com, X-TOKEN auth).

Two endpoints, tried in order:
1. Reverse People Lookup (~0.5 credits when matched) -- person title plus
   their current employer, from the lead's email. Guarded: if the matched
   person's employer doesn't fuzzy-match the lead's stated company, the
   person data is discarded (email->person matching is fallible).
2. Company Search by domain (~0.1 credits) -- fills company fields the
   person lookup missed.

Quirks handled: empty fields arrive as the literal string "None"; phone is
an object; free-tier rate limits trip fast (429 -> exponential backoff);
person data lives under profile/position_groups.
"""
from datetime import datetime, timezone

import httpx
from tenacity import (retry, retry_if_exception, stop_after_attempt,
                      wait_exponential)

from app import config
from app.dedupe import company_domain, is_same_company
from app.enrichment.base import EnrichmentProvider, ProviderError
from app.enrichment.tech_filter import filter_tech
from app.models import Enrichment, LeadPayload


def _clean(value) -> str:
    return "" if value is None or value == "None" else str(value)


def _to_int(value) -> int | None:
    try:
        return int(value) if value not in (None, "None", "") else None
    except (TypeError, ValueError):
        return None


def _is_rate_limit(exc: BaseException) -> bool:
    return (isinstance(exc, httpx.HTTPStatusError)
            and exc.response.status_code == 429)


class AIArkProvider(EnrichmentProvider):
    name = "aiark"

    def __init__(self, api_key: str, base_url: str):
        self.api_key = api_key
        self.base_url = (base_url or "https://api.ai-ark.com/api/developer-portal").rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @retry(retry=retry_if_exception(_is_rate_limit),
           wait=wait_exponential(multiplier=10, max=90),
           stop=stop_after_attempt(4), reraise=True)
    def _post_once(self, path: str, body: dict) -> httpx.Response:
        resp = httpx.post(
            f"{self.base_url}{path}",
            headers={"X-TOKEN": self.api_key, "Content-Type": "application/json"},
            json=body,
            timeout=config.HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        return resp

    def _post(self, path: str, body: dict) -> dict:
        try:
            return self._post_once(path, body).json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return {}  # no match is a normal outcome, not a failure
            raise ProviderError(f"{exc} | body: {exc.response.text[:200]}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(str(exc)) from exc

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        if not domain:
            return None

        person: dict = {}
        if config.AIARK_PERSON_LOOKUP:
            try:
                person = self._parse_person(
                    self._post("/v1/people/reverse-lookup", {"search": lead.email}),
                    lead)
            except ProviderError:
                person = {}  # person lookup is best-effort; company data still valuable

        # Always fetch company facts (city, founded, description, phone...)
        # -- the search call is ~0.1 credits and person lookups never carry
        # the full firmographic set.
        company = self._parse_company(
            self._post("/v1/companies", {
                "account": {"domain": {"any": {"include": [domain]}}},
                "page": 0,
                "size": 1,
            }))

        merged = {**company, **{k: v for k, v in person.items() if v}}
        if not merged:
            return None
        return Enrichment(source=self.name, **merged)

    # -- parsers -------------------------------------------------------------
    def _parse_person(self, data: dict, lead: LeadPayload) -> dict:
        profile = data.get("profile") or {}
        title = _clean(profile.get("title")) or _clean(profile.get("headline"))
        if not title:
            return {}

        groups = data.get("position_groups") or []
        org = (groups[0].get("company") if groups else {}) or {}
        org_name = _clean(org.get("name"))

        # Trust guard: email->person matching is fallible. If the matched
        # person's employer clearly isn't the lead's company, discard.
        if lead.company and org_name and not is_same_company(lead.company, org_name):
            return {}

        employees = org.get("employees") or {}
        location = data.get("location") or {}
        link = data.get("link") or {}

        # Role start date -> months in seat. A decision-maker who changed roles
        # recently is re-evaluating their stack; it's one of the strongest
        # buying triggers in B2B, and it's sitting in the payload for free.
        tenure = ((data.get("statistics") or {}).get("experience") or {}).get("tenure") or {}
        role_start = _clean(tenure.get("title")) or _clean((groups[0].get("date") or {}).get("start")
                                                           if groups else "")
        months = None
        if role_start:
            try:
                started = datetime.strptime(role_start[:10], "%Y-%m-%d")
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                months = max(0, (now.year - started.year) * 12 + now.month - started.month)
            except ValueError:
                months = None

        return {
            "job_title": title,
            "company_name": org_name,
            "industry": _clean(data.get("industry")),
            "employee_count": _to_int(employees.get("end")) or _to_int(employees.get("start")),
            "linkedin_url": _clean(org.get("url")),
            "person_city": _clean(location.get("city")) or _clean(location.get("short")),
            "person_state": _clean(location.get("state")),
            "person_country": _clean(location.get("country")),
            "person_linkedin": _clean(link.get("linkedin")),
            "person_headline": _clean(profile.get("headline")),
            "role_start_date": role_start[:10] if role_start else "",
            "months_in_role": months,
        }

    def _parse_company(self, data: dict) -> dict:
        results = data.get("companies") or data.get("results") or data.get("content") or []
        if isinstance(results, dict):
            results = results.get("content", [])
        if not results:
            return {}
        company = results[0]
        summary = company.get("summary") or {}
        link = company.get("link") or {}
        contact = company.get("contact") or {}
        headquarter = (company.get("location") or {}).get("headquarter") or {}
        phone = contact.get("phone", "")
        if isinstance(phone, dict):  # ships as {"raw": ..., "sanitized": ...}
            phone = phone.get("sanitized") or phone.get("raw") or ""
        technologies = [
            t.get("name", "") if isinstance(t, dict) else str(t)
            for t in (company.get("technologies") or [])
        ]
        return {
            "company_name": _clean(summary.get("name")),
            "industry": _clean(summary.get("industry")),
            "employee_count": _to_int((summary.get("staff") or {}).get("total")),
            "company_description": _clean(summary.get("description"))[:500],
            "tech_keywords": filter_tech(technologies),
            "city": _clean(headquarter.get("city")),
            "country": _clean(headquarter.get("country")),
            "founded_year": _to_int(summary.get("founded_year")),
            "linkedin_url": _clean(link.get("linkedin")),
            "phone": _clean(phone),
        }
