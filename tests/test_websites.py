import pytest

from app.models import LeadPayload
from app.websites import WEBSITE_ERROR, normalize_website


@pytest.mark.parametrize("raw, expected", [
    ("", ""),
    ("  ", ""),
    ("contenttorque.com", "https://contenttorque.com"),
    ("WWW.ContentTorque.com", "https://contenttorque.com"),
    ("www.contenttorque.com/pricing?q=1#team", "https://contenttorque.com"),
    ("http://contenttorque.com/about", "https://contenttorque.com"),
    ("https://www.contenttorque.com/", "https://contenttorque.com"),
    ("jobs.lever.co", "https://jobs.lever.co"),
])
def test_normalize_website_accepts_domains_and_urls(raw, expected):
    assert normalize_website(raw) == expected
    assert LeadPayload(email="a@example.com", first_name="A", website=raw).website == expected


@pytest.mark.parametrize("raw", [
    "not a url",
    "javascript:alert(1)",
    "ftp://contenttorque.com",
    "https://",
    "localhost",
    "contenttorque",
    "https://user:pass@contenttorque.com",
    "http://127.0.0.1",
])
def test_normalize_website_rejects_non_domains(raw):
    with pytest.raises(ValueError, match=WEBSITE_ERROR):
        normalize_website(raw)
