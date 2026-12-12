"""Normalize a company website to https://host.

The demo form accepts a bare domain, a www host, or a full URL. Callers
that only need a domain (enrichment, dedupe) get the host with no path.
"""
import re

WEBSITE_ERROR = "Enter a domain like contenttorque.com, or a full URL."

_HOST = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)


def normalize_website(raw: str | None) -> str:
    """Return '' or 'https://host'. Raise ValueError with WEBSITE_ERROR.

    Accepts contenttorque.com, www.contenttorque.com, and
    https://www.contenttorque.com/pricing?q=1. Adds https://, drops a
    leading www, and strips the path, query, and fragment. Rejects
    missing hosts, other schemes, and anything that is not a domain.
    """
    text = (raw or "").strip()
    if not text:
        return ""
    if any(ch.isspace() for ch in text) or "@" in text:
        raise ValueError(WEBSITE_ERROR)
    body = text
    if "://" in body:
        scheme, rest = body.split("://", 1)
        if scheme.lower() not in {"http", "https"} or not rest:
            raise ValueError(WEBSITE_ERROR)
        body = rest
    host = body.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    host = host.strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or ":" in host or _HOST.fullmatch(host) is None:
        raise ValueError(WEBSITE_ERROR)
    return f"https://{host}"
