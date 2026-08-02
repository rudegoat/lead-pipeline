"""Fixture-backed provider used when MOCK=true (demos, CI, tests)."""
import json

from app import config
from app.dedupe import company_domain
from app.enrichment.base import EnrichmentProvider
from app.models import Enrichment, LeadPayload


class MockProvider(EnrichmentProvider):
    name = "mock"

    def __init__(self) -> None:
        path = config.FIXTURES_DIR / "enrichment.json"
        self._by_domain: dict = json.loads(path.read_text(encoding="utf-8"))

    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        domain = company_domain(lead.email, lead.website)
        record = self._by_domain.get(domain)
        if record is None:
            return None
        return Enrichment(source=self.name, **record)
