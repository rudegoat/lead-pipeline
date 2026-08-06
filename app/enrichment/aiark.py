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


def _headcount(start, end) -> tuple[int | None, str]:
    """Turn a vendor size band into (point estimate, readable range).

    Vendors report headcount as a bucket, not a number: {start: 51, end: 200}.
    Taking `end` inflates every company to the top of its band -- a 51-200
    company was being written to the CRM as "200". The midpoint is the honest
    point estimate, and the range string is kept so nobody mistakes an
    estimate for a headcount.
    """
    lo, hi = _to_int(start), _to_int(end)
    if lo is None and hi is None:
        return None, ""
    if lo is not None and hi is not None:
        return (lo + hi) // 2, f"{lo}-{hi}"
    known = lo if lo is not None else hi
    return known, f"{known}+" if lo is not None else f"<{known}"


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

        headcount, band = _headcount(employees.get("start"), employees.get("end"))
        return {
            "job_title": title,
            "company_name": org_name,
            "industry": _clean(data.get("industry")),
            "employee_count": headcount,
            "employee_range": band,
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
        # staff.total is the bottom of the band, not a real total -- prefer the
        # explicit range when present
        staff = summary.get("staff") or {}
        staff_range = staff.get("range") or {}
        headcount, band = _headcount(staff_range.get("start"), staff_range.get("end"))
        if headcount is None:
            headcount = _to_int(staff.get("total"))
        financial = company.get("financial") or {}
        funding = financial.get("funding") or {}
        rounds = funding.get("rounds") or []
        last_round = rounds[0] if rounds else {}
        last_date = _clean(last_round.get("announced_at")) or _clean(funding.get("date"))
        months_since = None
        if last_date:
            try:
                raised = datetime.strptime(last_date[:10], "%Y-%m-%d")
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                months_since = max(0, (now.year - raised.year) * 12 + now.month - raised.month)
            except ValueError:
                months_since = None
        revenue = ((financial.get("revenue") or {}).get("annual") or {})

        return {
            "company_name": _clean(summary.get("name")),
            "industry": _clean(summary.get("industry")),
            "employee_count": headcount,
            "employee_range": band,
            "funding_stage": _clean(funding.get("type")).replace("_", " ").title(),
            "funding_total": _to_int(funding.get("total_amount")),
            "last_funding_date": last_date[:10] if last_date else "",
            "last_funding_amount": _to_int(funding.get("last_amount")),
            "months_since_funding": months_since,
            "revenue_range": _clean(revenue.get("amount")),
            "investors": [str(i) for i in (last_round.get("investors") or [])][:6],
            "company_description": _clean(summary.get("description"))[:500],
            "tech_keywords": filter_tech(technologies),
            "city": _clean(headquarter.get("city")),
            "state": _clean(headquarter.get("state")),
            "country": _clean(headquarter.get("country")),
            "founded_year": _to_int(summary.get("founded_year")),
            "linkedin_url": _clean(link.get("linkedin")),
            "phone": _clean(phone),
        }
