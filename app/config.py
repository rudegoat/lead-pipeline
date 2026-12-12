"""Central configuration. Everything comes from environment variables (.env)."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
# On serverless (Vercel) the repo dir is read-only: point these at /tmp via env.
STATE_DIR = Path(os.getenv("STATE_DIR", ROOT / ".state"))
FIXTURES_DIR = ROOT / "fixtures"
DEAD_LETTER_PATH = Path(os.getenv("DEAD_LETTER_PATH", ROOT / "dead_letter.jsonl"))


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes"}


MOCK = _flag("MOCK")


def writes_enabled() -> bool:
    """HubSpot creates/updates and Slack posts. Off unless ENABLE_WRITES=true.

    Enrichment can still run on a keyed, rate-limited live demo. The default
    demo path must not create CRM records or post to Slack.
    """
    return _flag("ENABLE_WRITES")

HUBSPOT_TOKEN = os.getenv("HUBSPOT_TOKEN", "")
PROSPEO_API_KEY = os.getenv("PROSPEO_API_KEY", "")
AIARK_API_KEY = os.getenv("AIARK_API_KEY", "")
AIARK_BASE_URL = os.getenv("AIARK_BASE_URL", "")
AIARK_PERSON_LOOKUP = _flag("AIARK_PERSON_LOOKUP", "true")
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")
# When set, POST /webhook/lead requires this value in the X-Webhook-Secret
# header -- protects the deployed instance's vendor credits from strangers.
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")


def api_docs_enabled() -> bool:
    """Public Swagger, ReDoc, and /openapi.json. Off unless explicitly enabled."""
    return _flag("ENABLE_API_DOCS")


HUBSPOT_BASE_URL = os.getenv("HUBSPOT_BASE_URL", "https://api.hubapi.com")
PROSPEO_BASE_URL = os.getenv("PROSPEO_BASE_URL", "https://api.prospeo.io")

HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "15"))

# Hard cap on a webhook body. Field limits on LeadPayload are the second line.
# This service does not call an LLM, so there is no max_tokens knob to set.
MAX_BODY_BYTES = int(os.getenv("DEMO_MAX_BODY_BYTES", "16384"))

# Visitor provider keys arrive on one request and are never stored. The cap
# rejects an unbounded header before it can reach a log line or a vendor.
MAX_PROVIDER_KEY_CHARS = 256
