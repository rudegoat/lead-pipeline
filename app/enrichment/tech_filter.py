"""Curated tech-signal filter.

Vendors return builtwith-style website technographics ("nginx", "iphone /
mobile compatible", "euro") that mean nothing to a rep. Only stack signals
a GTM team would actually act on survive the filter.
"""

RELEVANT_TECH = {
    # CRM / sales
    "hubspot", "salesforce", "pipedrive", "outreach", "salesloft", "gong",
    "apollo", "zoominfo",
    # marketing / messaging
    "marketo", "pardot", "klaviyo", "braze", "mailchimp", "intercom",
    "drift", "customer.io", "iterable",
    # analytics / data
    "segment", "amplitude", "mixpanel", "google analytics", "snowflake",
    "looker", "tableau", "heap",
    # commerce / payments
    "stripe", "shopify", "chargebee", "recurly", "paddle",
    # support
    "zendesk", "freshdesk", "front",
}


def filter_tech(raw: list[str]) -> list[str]:
    kept = []
    for item in raw:
        lowered = str(item).lower().strip()
        if any(known in lowered for known in RELEVANT_TECH):
            kept.append(lowered)
    return kept[:8]
