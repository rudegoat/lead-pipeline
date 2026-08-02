"""Credit protection: cached domains must never re-hit providers."""
from app.enrichment import cache, enrich_lead
from app.enrichment.base import EnrichmentProvider
from app.models import Enrichment, LeadPayload


class CountingProvider(EnrichmentProvider):
    name = "counting"

    def __init__(self):
        self.calls = 0

    def enrich(self, lead):
        self.calls += 1
        return Enrichment(source=self.name, industry="SaaS")


def test_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_PATH", tmp_path / "cache.json")
    enrichment = Enrichment(source="aiark", industry="SaaS", employee_count=100)
    cache.put("brightloop.io", enrichment)
    hit = cache.get("brightloop.io")
    assert hit is not None
    assert hit.industry == "SaaS"
    assert cache.get("unknown.com") is None


def test_unenriched_results_are_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_PATH", tmp_path / "cache.json")
    cache.put("brightloop.io", Enrichment(source="none"))
    assert cache.get("brightloop.io") is None


def test_second_lookup_hits_cache_not_provider(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "MOCK", False)
    monkeypatch.setattr(cache, "CACHE_PATH", tmp_path / "cache.json")
    provider = CountingProvider()
    lead = LeadPayload(email="maya@brightloop.io", first_name="Maya")

    first = enrich_lead(lead, providers=[provider])
    second = enrich_lead(lead, providers=[provider])

    assert provider.calls == 1          # second call must be served from cache
    assert first.industry == second.industry == "SaaS"
