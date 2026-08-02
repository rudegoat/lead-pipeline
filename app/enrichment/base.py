from abc import ABC, abstractmethod

from app.models import Enrichment, LeadPayload


class ProviderError(Exception):
    """Any provider failure. Waterfall catches this and moves on."""


class EnrichmentProvider(ABC):
    name: str = "base"

    @property
    def configured(self) -> bool:
        """False -> the waterfall skips this provider entirely."""
        return True

    @abstractmethod
    def enrich(self, lead: LeadPayload) -> Enrichment | None:
        """Return normalized enrichment, or None if nothing found.

        Raise ProviderError on API failure so the waterfall can fall through.
        """
