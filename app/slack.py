"""Slack lead alert. In MOCK mode alerts are appended to .state/slack_log.jsonl
so demos/tests can assert on them without a workspace."""
import json
import logging
from datetime import datetime, timezone

import httpx

from app import config

log = logging.getLogger(__name__)


def send_lead_alert(lead, score: int, reasons: list[str], owner: str,
                    contact_id: str, enrichment_source: str) -> None:
    text = (
        f":rotating_light: *New lead: {lead.first_name} {lead.last_name}* "
        f"({lead.email})\n"
        f"*Company:* {lead.company or 'unknown'}  |  *Score:* {score}/100  |  "
        f"*Owner:* {owner or 'unassigned'}\n"
        f"*Why:* {'; '.join(reasons[:4])}\n"
        f"*Enriched via:* {enrichment_source}  |  *Contact:* {contact_id}"
    )
    if config.MOCK or not config.SLACK_WEBHOOK_URL:
        config.STATE_DIR.mkdir(exist_ok=True)
        entry = {"ts": datetime.now(timezone.utc).isoformat(), "text": text}
        with open(config.STATE_DIR / "slack_log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        log.info("mock slack alert recorded for %s", lead.email)
        return
    resp = httpx.post(config.SLACK_WEBHOOK_URL, json={"text": text},
                      timeout=config.HTTP_TIMEOUT)
    resp.raise_for_status()
