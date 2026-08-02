"""Slack lead alert using Block Kit for readable, scannable messages.

In MOCK mode (or with no webhook configured) alerts are appended to
.state/slack_log.jsonl so demos/tests can assert on them without a workspace.
"""
import json
import logging
from datetime import datetime, timezone

import httpx

from app import config

log = logging.getLogger(__name__)


def _fallback_text(lead, score: int, owner: str) -> str:
    return (f"New lead: {lead.first_name} {lead.last_name} "
            f"({lead.email}) — {score}/100 — owner: {owner or 'unassigned'}")


def _blocks(lead, score: int, reasons: list[str], owner: str,
            contact_id: str, enrichment_source: str) -> list[dict]:
    name = f"{lead.first_name} {lead.last_name}".strip()
    reason_lines = "\n".join(f"• {r}" for r in reasons[:6]) or "• no scoring signals"
    return [
        {"type": "header",
         "text": {"type": "plain_text", "text": f"🚨 New lead: {name} — {score}/100"}},
        {"type": "section", "fields": [
            {"type": "mrkdwn", "text": f"*Company:*\n{lead.company or 'unknown'}"},
            {"type": "mrkdwn", "text": f"*Email:*\n{lead.email}"},
            {"type": "mrkdwn", "text": f"*Owner:*\n{owner or 'unassigned'}"},
            {"type": "mrkdwn", "text": f"*Enriched via:*\n{enrichment_source}"},
        ]},
        {"type": "section",
         "text": {"type": "mrkdwn", "text": f"*Why this score:*\n{reason_lines}"}},
        {"type": "context", "elements": [
            {"type": "mrkdwn",
             "text": f"contact `{contact_id}` · lead-pipeline"},
        ]},
    ]


def send_lead_alert(lead, score: int, reasons: list[str], owner: str,
                    contact_id: str, enrichment_source: str) -> None:
    payload = {
        "text": _fallback_text(lead, score, owner),  # notification preview
        "blocks": _blocks(lead, score, reasons, owner, contact_id, enrichment_source),
    }
    if config.MOCK or not config.SLACK_WEBHOOK_URL:
        config.STATE_DIR.mkdir(exist_ok=True)
        entry = {"ts": datetime.now(timezone.utc).isoformat(),
                 "text": payload["text"]}
        with open(config.STATE_DIR / "slack_log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        log.info("mock slack alert recorded for %s", lead.email)
        return
    resp = httpx.post(config.SLACK_WEBHOOK_URL, json=payload,
                      timeout=config.HTTP_TIMEOUT)
    resp.raise_for_status()
