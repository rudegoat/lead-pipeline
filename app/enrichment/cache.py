"""Domain-keyed enrichment cache.

Enrichment data changes slowly; vendor credits are finite. Every successful
provider result is cached by company domain, so re-processing a lead (retries,
demo retakes, duplicate submissions) costs zero credits.
"""
import json

from app import config
from app.models import Enrichment

CACHE_PATH = config.STATE_DIR / "enrichment_cache.json"


def _load() -> dict:
    if CACHE_PATH.exists():
        try:
            return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def get(domain: str) -> Enrichment | None:
    if not domain:
        return None
    record = _load().get(domain)
    return Enrichment(**record) if record else None


def put(domain: str, enrichment: Enrichment) -> None:
    if not domain or enrichment.source == "none":
        return
    cache = _load()
    cache[domain] = enrichment.model_dump()
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")
