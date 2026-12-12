"""FastAPI entrypoint: webhook receiver + health check + demo page."""
import hmac
import json
import logging
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import config
from app.models import LeadPayload, PipelineResult
from app.pipeline import process_lead
from app.ratelimit import (RateLimited, byok_hourly_limit, check, check_visitor,
                           client_id_from, daily_cap, hourly_limit)
from app.visitor_keys import VisitorKeys, reset_visitor_keys, set_visitor_keys
from app.websites import WEBSITE_ERROR

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
# httpx logs the request line at INFO and can include headers at DEBUG.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

router = APIRouter()
_TEMPLATES = Path(__file__).resolve().parent / "templates"
_STATIC = config.ROOT / "static"
_SAMPLE_RESULTS = config.FIXTURES_DIR / "sample_results.json"


def _render(name: str) -> str:
    raw = (_TEMPLATES / name).read_text(encoding="utf-8")
    return (raw
            .replace("__HOURLY_LIMIT__", str(hourly_limit()))
            .replace("__DAILY_CAP__", str(daily_cap()))
            .replace("__BYOK_LIMIT__", str(byok_hourly_limit())))


def _secret_ok(provided: str) -> bool:
    expected = config.WEBHOOK_SECRET
    if not expected:
        return True
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "mock": config.MOCK}


@router.get("/sample-results")
def sample_results() -> dict:
    """Saved output of one pipeline run. No key, no vendor calls."""
    if not _SAMPLE_RESULTS.is_file():
        raise HTTPException(status_code=404, detail="Sample results are not available.")
    return json.loads(_SAMPLE_RESULTS.read_text(encoding="utf-8"))


def _static_file(name: str, media_type: str):
    path = _STATIC / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(path, media_type=media_type)


@router.get("/walkthrough.mp4")
def walkthrough_video():
    return _static_file("walkthrough.mp4", "video/mp4")


@router.head("/walkthrough.mp4", include_in_schema=False)
def walkthrough_video_head():
    return _static_file("walkthrough.mp4", "video/mp4")


@router.get("/walkthrough-poster.png")
def walkthrough_poster():
    return _static_file("walkthrough-poster.png", "image/png")


def _read_key(raw: str) -> str:
    """A provider key from a header or body. Never echoed back."""
    text = (raw or "").strip()
    if not text:
        return ""
    if len(text) > config.MAX_PROVIDER_KEY_CHARS or any(ch in text for ch in "\r\n\x00"):
        raise HTTPException(
            status_code=422,
            detail="That API key could not be read. Paste the key only.",
        )
    return text


def _keys_from_headers(request: Request) -> VisitorKeys:
    return VisitorKeys(
        prospeo=_read_key(request.headers.get("x-prospeo-key", "")),
        aiark=_read_key(request.headers.get("x-aiark-key", "")),
    )


def _authorize(request: Request) -> tuple[str, VisitorKeys]:
    """Choose owner keys or the caller's keys before the body is parsed.

    Owner mode uses the server's env keys. It runs for a valid demo access
    key, and for local development when no access key is configured.

    Visitor mode never reads those env keys. It runs when the caller sends
    a Prospeo or AI-Ark key, and when the access key is left off so the run
    can scrape the public homepage only. A wrong access key is rejected
    here, before the body is read, unless the caller also sent their own key.
    """
    visitor = _keys_from_headers(request)
    provided = request.headers.get("x-webhook-secret")
    supplied = bool(provided)
    secret_configured = bool(config.WEBHOOK_SECRET)

    if supplied and not visitor.any() and not _secret_ok(provided or ""):
        raise HTTPException(status_code=401, detail="invalid webhook secret")

    owner_allowed = (not secret_configured) or (supplied and _secret_ok(provided or ""))
    if visitor.any() or not owner_allowed:
        return "visitor", visitor
    return "owner", VisitorKeys()


def _keys_from_body(payload: dict, visitor: VisitorKeys) -> VisitorKeys:
    """Own keys may also arrive in provider_keys. They are removed here."""
    extra = payload.pop("provider_keys", None)
    payload.pop("prospeo_api_key", None)
    payload.pop("aiark_api_key", None)
    if visitor.any() or not isinstance(extra, dict):
        return visitor
    return VisitorKeys(
        prospeo=_read_key(str(extra.get("prospeo") or "")),
        aiark=_read_key(str(extra.get("aiark") or "")),
    )


@router.post("/webhook/lead")
async def webhook_lead(request: Request) -> PipelineResult:
    # A wrong demo key is rejected before the body is parsed, so a bad
    # payload cannot reach a paid API and validation is not an oracle.
    mode, visitor = _authorize(request)

    declared = request.headers.get("content-length", "")
    if declared.strip().isdigit() and int(declared) > config.MAX_BODY_BYTES:
        raise HTTPException(
            status_code=413,
            detail="That submission is too large for this demo.",
        )

    raw = await request.body()
    if len(raw) > config.MAX_BODY_BYTES:
        raise HTTPException(
            status_code=413,
            detail="That submission is too large for this demo.",
        )
    try:
        payload = json.loads(raw.decode("utf-8") if raw else "null")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(
            status_code=422,
            detail="That submission could not be read. Send an email and a first name.",
        )
    if isinstance(payload, dict):
        visitor = _keys_from_body(payload, visitor)
        if visitor.any():
            mode = "visitor"
    try:
        lead = LeadPayload.model_validate(payload)
    except ValidationError as exc:
        website = any("website" in err.get("loc", ()) for err in exc.errors())
        detail = WEBSITE_ERROR if website else (
            "Check the work email and first name, then try again. "
            "Company, website, and message have length limits."
        )
        raise HTTPException(status_code=422, detail=detail)

    try:
        if mode == "visitor":
            check_visitor(client_id_from(request))
        else:
            check(client_id_from(request))
    except RateLimited as limited:
        raise HTTPException(
            status_code=429,
            detail=str(limited),
            headers={"Retry-After": str(limited.retry_after)},
        )

    token = set_visitor_keys(visitor) if mode == "visitor" else None
    try:
        return process_lead(lead)
    finally:
        if token is not None:
            reset_visitor_keys(token)


def _prefers_html(request: Request) -> bool:
    """True for a browser navigation, false for an API client.

    Browsers list text/html first. curl, httpx, and the page's fetch()
    send application/json or */*, and those keep the JSON error body.
    """
    accept = request.headers.get("accept", "")
    for part in accept.split(","):
        media = part.split(";", 1)[0].strip().lower()
        if media == "text/html":
            return True
        if media in {"application/json", "*/*"}:
            return False
    return False


async def html_or_json_http_error(request: Request, exc: StarletteHTTPException):
    """HTML 404 for browser routes. Every other HTTP error stays JSON."""
    if exc.status_code == 404 and _prefers_html(request):
        return HTMLResponse(_render("not_found.html"), status_code=404)
    return await http_exception_handler(request, exc)


@router.get("/", response_class=HTMLResponse)
def demo_form() -> str:
    return _render("demo.html")


def create_app() -> FastAPI:
    """Build the ASGI app. Public docs stay off unless ENABLE_API_DOCS is set."""
    docs_kwargs = {} if config.api_docs_enabled() else {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }
    application = FastAPI(title="lead-pipeline", version="1.0.0", **docs_kwargs)
    application.include_router(router)
    application.add_exception_handler(StarletteHTTPException, html_or_json_http_error)
    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
