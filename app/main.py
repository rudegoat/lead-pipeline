"""FastAPI entrypoint: webhook receiver + health check + demo form."""
import logging

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse

from app import config
from app.models import LeadPayload, PipelineResult
from app.pipeline import process_lead

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="lead-pipeline", version="1.0.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "mock": config.MOCK}


@app.post("/webhook/lead")
def webhook_lead(lead: LeadPayload,
                 x_webhook_secret: str = Header(default="")) -> PipelineResult:
    if config.WEBHOOK_SECRET and x_webhook_secret != config.WEBHOOK_SECRET:
        raise HTTPException(status_code=401, detail="invalid webhook secret")
    return process_lead(lead)


DEMO_FORM = """<!doctype html>
<html><head><title>lead-pipeline demo</title>
<style>
 body{font-family:system-ui;max-width:420px;margin:3rem auto;padding:0 1rem}
 input,textarea{width:100%;padding:.5rem;margin:.25rem 0 .75rem;box-sizing:border-box}
 button{padding:.6rem 1.2rem;cursor:pointer}
 pre{background:#f4f4f4;padding:1rem;overflow-x:auto}
</style></head><body>
<h2>lead-pipeline demo form</h2>
<form id="f">
 <input name="email" placeholder="work email" required>
 <input name="first_name" placeholder="first name" required>
 <input name="last_name" placeholder="last name">
 <input name="company" placeholder="company">
 <input name="website" placeholder="website">
 <textarea name="message" placeholder="message"></textarea>
 <button>Submit lead</button>
</form>
<pre id="out">result appears here</pre>
<script>
document.getElementById('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target));
  const key = new URLSearchParams(location.search).get('key') || '';
  const res = await fetch('/webhook/lead', {method:'POST',
    headers:{'Content-Type':'application/json', 'X-Webhook-Secret': key},
    body: JSON.stringify(body)});
  document.getElementById('out').textContent = JSON.stringify(await res.json(), null, 2);
});
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def demo_form() -> str:
    return DEMO_FORM


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
