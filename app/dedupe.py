"""Company/contact matching helpers.

The hard part of CRM dedupe is that "Acme Inc.", "ACME, Inc" and "acme"
are the same company. We normalize aggressively, then fuzzy-match.
"""
import re

from rapidfuzz import fuzz

# Legal suffixes stripped before comparison, longest-first so "co" doesn't
# eat the start of "corp".
_LEGAL_SUFFIXES = [
    "incorporated", "corporation", "limited", "company", "gmbh & co kg",
    "sarl", "s a r l", "pty ltd", "pvt ltd", "corp", "inc", "llc", "llp",
    "ltd", "plc", "gmbh", "sas", "bv", "ab", "oy", "kk", "co", "sa", "ag",
]

FREE_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com",
    "icloud.com", "proton.me", "protonmail.com", "gmx.com", "mail.com",
    "yandex.com", "zoho.com", "live.com", "msn.com",
}

FUZZY_MATCH_THRESHOLD = 90


def normalize_company(name: str) -> str:
    s = name.lower().strip()
    s = re.sub(r"[^\w\s]", " ", s)          # punctuation -> space
    s = re.sub(r"\s+", " ", s).strip()
    for suffix in _LEGAL_SUFFIXES:
        if s.endswith(" " + suffix):
            s = s[: -len(suffix) - 1].strip()
            break
    return s


def is_same_company(a: str, b: str) -> bool:
    na, nb = normalize_company(a), normalize_company(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    return fuzz.token_sort_ratio(na, nb) >= FUZZY_MATCH_THRESHOLD


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower().strip()


def is_free_email(email: str) -> bool:
    return email_domain(email) in FREE_EMAIL_DOMAINS


def domain_from_website(website: str) -> str:
    s = website.strip().lower()
    s = re.sub(r"^https?://", "", s)
    s = re.sub(r"^www\.", "", s)
    return s.split("/")[0].split("?")[0]


def company_domain(email: str, website: str) -> str:
    """Best domain for a lead: explicit website wins, else work-email domain."""
    if website:
        return domain_from_website(website)
    if not is_free_email(email):
        return email_domain(email)
    return ""
