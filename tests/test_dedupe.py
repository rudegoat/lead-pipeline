from app.dedupe import (
    company_domain,
    domain_from_website,
    is_free_email,
    is_same_company,
    normalize_company,
)


def test_normalize_strips_legal_suffixes_and_punctuation():
    assert normalize_company("Acme Inc.") == "acme"
    assert normalize_company("ACME, Inc") == "acme"
    assert normalize_company("acme") == "acme"
    assert normalize_company("Müller GmbH") == normalize_company("Müller")


def test_same_company_across_naming_variants():
    assert is_same_company("Acme Inc.", "ACME, Inc")
    assert is_same_company("BrightLoop Inc.", "BRIGHTLOOP, Inc")
    assert is_same_company("Holloway Logistics LLC", "Holloway Logistics")


def test_different_companies_do_not_match():
    assert not is_same_company("Acme Inc.", "Apex Inc.")
    assert not is_same_company("BrightLoop", "BrightPath")
    assert not is_same_company("", "Acme")


def test_suffix_only_stripped_at_end():
    # "co" appears inside the name and must not be stripped from the middle
    assert normalize_company("Coca Cola Co") == "coca cola"
    assert "co" in normalize_company("Cortex Systems")


def test_free_email_detection():
    assert is_free_email("someone@gmail.com")
    assert not is_free_email("maya@brightloop.io")


def test_company_domain_prefers_website_then_work_email():
    assert company_domain("x@gmail.com", "https://www.acme.com/pricing") == "acme.com"
    assert company_domain("maya@brightloop.io", "") == "brightloop.io"
    assert company_domain("x@gmail.com", "") == ""
    assert domain_from_website("http://Sub.Acme.co.uk/a?b=1") == "sub.acme.co.uk"
