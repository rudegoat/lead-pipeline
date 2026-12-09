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
from app.ratelimit import RateLimited, check, client_id_from, daily_cap, hourly_limit

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

router = APIRouter()
_TEMPLATES = Path(__file__).resolve().parent / "templates"
_STATIC = config.ROOT / "static"
_SAMPLE_RESULTS = config.FIXTURES_DIR / "sample_results.json"


def _render(name: str) -> str:
    raw = (_TEMPLATES / name).read_text(encoding="utf-8")
    return (raw
            .replace("__HOURLY_LIMIT__", str(hourly_limit()))
            .replace("__DAILY_CAP__", str(daily_cap())))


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


@router.post("/webhook/lead")
async def webhook_lead(request: Request) -> PipelineResult:
    # The key is checked before the body is parsed. A missing or wrong key
    # is 401 even when the JSON is garbage, so validation is not an oracle
    # and a bad payload cannot reach a paid API.
    if config.WEBHOOK_SECRET and not _secret_ok(request.headers.get("x-webhook-secret", "")):
        raise HTTPException(status_code=401, detail="invalid webhook secret")

    declared = request.headers.get("content-length", "")
    if declared.strip().isdigit() and int(declared) > config.MAX_BODY_BYTES:
        raise HTTPException(
            status_code=413,
            detail="That submission is too large for this demo.",
        )

    try:
        check(client_id_from(request))
    except RateLimited as limited:
        raise HTTPException(
            status_code=429,
            detail=str(limited),
            headers={"Retry-After": str(limited.retry_after)},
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
    try:
        lead = LeadPayload.model_validate(payload)
    except ValidationError:
        raise HTTPException(
            status_code=422,
            detail=("Check the work email and first name, then try again. "
                    "Company, website, and message have length limits."),
        )
    return process_lead(lead)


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
