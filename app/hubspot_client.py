"""HubSpot CRM client with idempotent upserts, plus an in-memory fake.

Idempotency contract: email is the natural key for contacts, domain for
companies. Re-processing the same payload updates in place -- it must never
create a duplicate. Transient HubSpot errors (429/5xx) retry with
exponential backoff; anything else surfaces to the pipeline's dead-letter
handling.

Auth: HubSpot service keys / private-app tokens both go in the
Authorization: Bearer header.
"""
import itertools
import logging

import httpx
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from rapidfuzz import fuzz

from app import config
from app.dedupe import is_same_company

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}

# HubSpot's company `industry` property is an enumeration of ~148 values and
# rejects anything else, so free-text vendor industries have to be mapped.
# A hand-written map covered a fraction of the taxonomy and silently dropped
# the rest -- "professional training and coaching" is a real HubSpot option
# that we were throwing away. Instead we read the allowed options from the
# property definition and match against them.
#
# Aliases stay for vendor phrasings fuzzy matching cannot reach: "SaaS" has
# no textual similarity to "Computer Software".
INDUSTRY_ALIASES = {
    "saas": "COMPUTER_SOFTWARE",
    "software development": "COMPUTER_SOFTWARE",
    "artificial intelligence": "COMPUTER_SOFTWARE",
    "fintech": "FINANCIAL_SERVICES",
    "e-commerce": "RETAIL",
    "ecommerce": "RETAIL",
    "technology": "INFORMATION_TECHNOLOGY_AND_SERVICES",
    "logistics": "LOGISTICS_AND_SUPPLY_CHAIN",
    "healthcare": "HOSPITAL_HEALTH_CARE",
}
INDUSTRY_MATCH_THRESHOLD = 82


def match_industry(raw: str, options: list[tuple[str, str]]) -> str:
    """Best HubSpot enum value for a vendor industry string, or "" if none fits.

    `options` is [(label, value)] straight from the property definition.
    """
    if not raw:
        return ""
    lowered = raw.lower().strip()
    for alias, value in INDUSTRY_ALIASES.items():
        if alias in lowered:
            return value
    best_value, best_score = "", 0
    for label, value in options:
        score = fuzz.token_sort_ratio(lowered, label.lower())
        if score > best_score:
            best_value, best_score = value, score
    if best_score >= INDUSTRY_MATCH_THRESHOLD:
        return best_value
    log.info("industry %r matched no HubSpot option (best %d); keeping raw only",
             raw, best_score)
    return ""


def _is_retryable(exc: BaseException) -> bool:
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code in RETRYABLE_STATUS
    ) or isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout))


class HubSpotClient:
    def __init__(self, token: str, base_url: str = config.HUBSPOT_BASE_URL):
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=config.HTTP_TIMEOUT,
        )

    @retry(
        retry=retry_if_exception(_is_retryable),
        wait=wait_exponential(multiplier=1, max=30),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def _request(self, method: str, path: str, **kwargs) -> dict:
        resp = self._client.request(method, path, **kwargs)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # surface HubSpot's validation detail so dead letters are actionable
            exc.args = (f"{exc.args[0] if exc.args else exc} | body: {resp.text[:300]}",)
            raise
        return resp.json() if resp.content else {}

    # -- custom properties ---------------------------------------------------
    CUSTOM_PROPERTIES = [
        {"name": "icp_score", "label": "ICP Score", "type": "number",
         "fieldType": "number"},
        {"name": "icp_reasons", "label": "ICP Score Reasons", "type": "string",
         "fieldType": "textarea"},
        {"name": "enrichment_source", "label": "Enrichment Source",
         "type": "string", "fieldType": "text"},
        {"name": "linkedin_headline", "label": "LinkedIn Headline",
         "type": "string", "fieldType": "text"},
        {"name": "months_in_role", "label": "Months in Current Role",
         "type": "number", "fieldType": "number"},
        {"name": "role_start_date", "label": "Current Role Started",
         "type": "string", "fieldType": "text"},
    ]

    COMPANY_PROPERTIES = [
        {"name": "employee_range", "label": "Employee Range (vendor band)",
         "type": "string", "fieldType": "text"},
        {"name": "industry_raw", "label": "Industry (as reported by vendor)",
         "type": "string", "fieldType": "text"},
        {"name": "buying_signals", "label": "Buying Signals",
         "type": "string", "fieldType": "textarea"},
        {"name": "funding_stage", "label": "Funding Stage",
         "type": "string", "fieldType": "text"},
        {"name": "last_funding_date", "label": "Last Funding Date",
         "type": "string", "fieldType": "text"},
        {"name": "months_since_funding", "label": "Months Since Last Raise",
         "type": "number", "fieldType": "number"},
        {"name": "revenue_range", "label": "Revenue Range (vendor band)",
         "type": "string", "fieldType": "text"},
        {"name": "key_investors", "label": "Key Investors",
         "type": "string", "fieldType": "text"},
        {"name": "account_icp_score", "label": "Account ICP Score",
         "type": "number", "fieldType": "number"},
    ]

    _industry_options: list[tuple[str, str]] | None = None

    def industry_options(self) -> list[tuple[str, str]]:
        """Allowed values for the enum `industry` property, fetched once."""
        if self._industry_options is None:
            try:
                data = self._request("GET", "/crm/v3/properties/companies/industry")
                self._industry_options = [(o["label"], o["value"])
                                          for o in data.get("options", [])]
                log.info("loaded %d HubSpot industry options",
                         len(self._industry_options))
            except httpx.HTTPError as exc:
                log.warning("could not load industry options: %s", exc)
                self._industry_options = []
        return self._industry_options

    def ensure_custom_properties(self) -> None:
        """Idempotent bootstrap: create the lead_pipeline property group and
        score properties on contacts if missing. 409 (already exists) is fine."""
        for path, body in [
            ("/crm/v3/properties/contacts/groups",
             {"name": "lead_pipeline", "label": "Lead Pipeline"}),
            *[("/crm/v3/properties/contacts", {**p, "groupName": "lead_pipeline"})
              for p in self.CUSTOM_PROPERTIES],
            ("/crm/v3/properties/companies/groups",
             {"name": "lead_pipeline", "label": "Lead Pipeline"}),
            *[("/crm/v3/properties/companies", {**p, "groupName": "lead_pipeline"})
              for p in self.COMPANY_PROPERTIES],
        ]:
            try:
                self._request("POST", path, json=body)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 409:
                    raise
        log.info("custom properties ensured")

    # -- contacts -----------------------------------------------------------
    def find_contact_by_email(self, email: str) -> str | None:
        data = self._request(
            "POST",
            "/crm/v3/objects/contacts/search",
            json={
                "filterGroups": [{"filters": [
                    {"propertyName": "email", "operator": "EQ", "value": email}
                ]}],
                "limit": 1,
            },
        )
        results = data.get("results", [])
        return results[0]["id"] if results else None

    def upsert_contact(self, email: str, properties: dict) -> tuple[str, bool]:
        """Returns (contact_id, created). Empty values are dropped so a
        sparse re-submission never blanks previously enriched fields."""
        existing = self.find_contact_by_email(email)
        props = {"email": email,
                 **{k: v for k, v in properties.items() if v not in ("", None)}}
        if existing:
            self._request("PATCH", f"/crm/v3/objects/contacts/{existing}",
                          json={"properties": props})
            return existing, False
        data = self._request("POST", "/crm/v3/objects/contacts",
                             json={"properties": props})
        return data["id"], True

    # -- companies ----------------------------------------------------------
    def find_company(self, domain: str, name: str) -> str | None:
        """Match by domain first (strong key), then fuzzy name match."""
        if domain:
            data = self._request(
                "POST",
                "/crm/v3/objects/companies/search",
                json={
                    "filterGroups": [{"filters": [
                        {"propertyName": "domain", "operator": "EQ", "value": domain}
                    ]}],
                    "limit": 1,
                },
            )
            results = data.get("results", [])
            if results:
                return results[0]["id"]
        if name:
            data = self._request(
                "POST",
                "/crm/v3/objects/companies/search",
                json={"query": name, "properties": ["name"], "limit": 10},
            )
            for candidate in data.get("results", []):
                if is_same_company(candidate["properties"].get("name", ""), name):
                    return candidate["id"]
        return None

    def upsert_company(self, domain: str, name: str, properties: dict) -> tuple[str, bool]:
        existing = self.find_company(domain, name)
        props = {"domain": domain, "name": name, **properties}
        props = {k: v for k, v in props.items() if v}
        if existing:
            self._request("PATCH", f"/crm/v3/objects/companies/{existing}",
                          json={"properties": props})
            return existing, False
        data = self._request("POST", "/crm/v3/objects/companies",
                             json={"properties": props})
        return data["id"], True

    def associate_contact_company(self, contact_id: str, company_id: str) -> None:
        self._request(
            "PUT",
            f"/crm/v4/objects/contacts/{contact_id}/associations/default/companies/{company_id}",
        )

    # -- owners --------------------------------------------------------------
    def list_owner_emails(self) -> list[str]:
        data = self._request("GET", "/crm/v3/owners", params={"limit": 100})
        return [o.get("email", "") for o in data.get("results", []) if o.get("email")]

    def assign_owner(self, contact_id: str, owner_email: str) -> None:
        # hubspot_owner_id expects the owner's numeric id; resolve from email.
        data = self._request("GET", "/crm/v3/owners", params={"email": owner_email})
        results = data.get("results", [])
        if not results:
            log.warning("owner %s not found in HubSpot, skipping assignment", owner_email)
            return
        self._request("PATCH", f"/crm/v3/objects/contacts/{contact_id}",
                      json={"properties": {"hubspot_owner_id": results[0]["id"]}})

    def get_contact_owner(self, contact_id: str) -> str:
        """Email of the contact's current owner, or '' if unowned."""
        data = self._request("GET", f"/crm/v3/objects/contacts/{contact_id}",
                             params={"properties": "hubspot_owner_id"})
        owner_id = (data.get("properties") or {}).get("hubspot_owner_id")
        if not owner_id:
            return ""
        try:
            return self._request("GET", f"/crm/v3/owners/{owner_id}").get("email", "")
        except httpx.HTTPStatusError:
            return ""


class FakeHubSpot:
    """In-memory drop-in for MOCK mode and tests. Same interface, no network."""

    def __init__(self, owners: list[str] | None = None):
        self.custom_properties_ensured = False
        self.contacts: dict[str, dict] = {}   # id -> {email, properties}
        self.companies: dict[str, dict] = {}  # id -> {domain, name, properties}
        self.associations: list[tuple[str, str]] = []
        self.owner_assignments: dict[str, str] = {}
        self.owners = owners or ["alex@example-team.com", "sam@example-team.com"]
        self._ids = itertools.count(1)

    def ensure_custom_properties(self) -> None:
        self.custom_properties_ensured = True

    def find_contact_by_email(self, email: str) -> str | None:
        for cid, c in self.contacts.items():
            if c["email"].lower() == email.lower():
                return cid
        return None

    def upsert_contact(self, email: str, properties: dict) -> tuple[str, bool]:
        existing = self.find_contact_by_email(email)
        if existing:
            self.contacts[existing]["properties"].update(properties)
            return existing, False
        cid = f"contact-{next(self._ids)}"
        self.contacts[cid] = {"email": email, "properties": dict(properties)}
        return cid, True

    def find_company(self, domain: str, name: str) -> str | None:
        for coid, c in self.companies.items():
            if domain and c["domain"] == domain:
                return coid
        for coid, c in self.companies.items():
            if name and is_same_company(c["name"], name):
                return coid
        return None

    def upsert_company(self, domain: str, name: str, properties: dict) -> tuple[str, bool]:
        existing = self.find_company(domain, name)
        if existing:
            self.companies[existing]["properties"].update(properties)
            return existing, False
        coid = f"company-{next(self._ids)}"
        self.companies[coid] = {"domain": domain, "name": name,
                                "properties": dict(properties)}
        return coid, True

    def associate_contact_company(self, contact_id: str, company_id: str) -> None:
        pair = (contact_id, company_id)
        if pair not in self.associations:
            self.associations.append(pair)

    def list_owner_emails(self) -> list[str]:
        return list(self.owners)

    def assign_owner(self, contact_id: str, owner_email: str) -> None:
        self.owner_assignments[contact_id] = owner_email

    def get_contact_owner(self, contact_id: str) -> str:
        return self.owner_assignments.get(contact_id, "")
