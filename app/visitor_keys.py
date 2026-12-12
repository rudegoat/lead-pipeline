"""Provider keys supplied by the caller for a single request.

They override the server's env keys for that request only. Nothing here
is written to disk, and log lines run through redact() before they go out.
"""
from contextvars import ContextVar
from dataclasses import dataclass

from app import config

_current: ContextVar["VisitorKeys | None"] = ContextVar("visitor_keys", default=None)


@dataclass(frozen=True)
class VisitorKeys:
    prospeo: str = ""
    aiark: str = ""

    def any(self) -> bool:
        return bool(self.prospeo or self.aiark)


def current_visitor_keys() -> VisitorKeys | None:
    return _current.get()


def set_visitor_keys(keys: VisitorKeys):
    return _current.set(keys)


def reset_visitor_keys(token) -> None:
    _current.reset(token)


def redact(text: str) -> str:
    """Remove known secrets from a log line. The replacement is fixed."""
    cleaned = text or ""
    secrets: list[str] = []
    visitor = current_visitor_keys()
    if visitor is not None:
        secrets.extend([visitor.prospeo, visitor.aiark])
    secrets.extend([
        config.PROSPEO_API_KEY,
        config.AIARK_API_KEY,
        config.HUBSPOT_TOKEN,
        config.WEBHOOK_SECRET,
        config.SLACK_WEBHOOK_URL,
    ])
    for secret in secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned[:300]
