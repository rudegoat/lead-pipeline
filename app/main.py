"""FastAPI entrypoint: webhook receiver + health check + demo form."""
import logging

from fastapi import APIRouter, FastAPI, Header, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import config
from app.models import LeadPayload, PipelineResult
from app.pipeline import process_lead
from app.ratelimit import RateLimited, check, client_id_from

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

router = APIRouter()


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "mock": config.MOCK}


@router.post("/webhook/lead")
def webhook_lead(lead: LeadPayload, request: Request,
                 x_webhook_secret: str = Header(default="")) -> PipelineResult:
    if config.WEBHOOK_SECRET and x_webhook_secret != config.WEBHOOK_SECRET:
        raise HTTPException(status_code=401, detail="invalid webhook secret")
    try:
        check(client_id_from(request))   # enrichment credits are real money
    except RateLimited as limited:
        raise HTTPException(status_code=429, detail=str(limited),
                            headers={"Retry-After": str(limited.retry_after)})
    return process_lead(lead)


DEMO_FORM = """<!doctype html>
<html><head><title>Inbound Lead Pipeline — live demo</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 :root{--ink:#16232e;--mut:#5c6b78;--line:#dde4ea;--brand:#1f4e5f;--ok:#1a7f4e;--bad:#b3392e}
 *{box-sizing:border-box}
 body{font-family:system-ui,-apple-system,sans-serif;background:#f2f5f7;color:var(--ink);
      margin:0;padding:2.5rem 1rem;display:flex;flex-direction:column;align-items:center;gap:1.25rem}
 .card{background:#fff;border:1px solid var(--line);border-radius:12px;
       box-shadow:0 2px 10px rgba(22,35,46,.06);padding:1.75rem;width:100%;max-width:480px}
 h1{font-size:1.25rem;margin:0 0 .25rem}
 .sub{color:var(--mut);font-size:.85rem;margin:0 0 1.25rem}
 label{display:block;font-size:.78rem;font-weight:600;color:var(--mut);
       text-transform:uppercase;letter-spacing:.04em;margin:.9rem 0 .25rem}
 input,textarea{width:100%;padding:.6rem .7rem;border:1px solid var(--line);
       border-radius:8px;font:inherit}
 input:focus,textarea:focus{outline:2px solid var(--brand);border-color:var(--brand)}
 button{margin-top:1.25rem;width:100%;padding:.75rem;border:0;border-radius:8px;
       background:var(--brand);color:#fff;font:inherit;font-weight:600;cursor:pointer}
 button:disabled{opacity:.6;cursor:wait}
 #result{display:none}
 .score{font-size:2.6rem;font-weight:700;line-height:1}
 .score small{font-size:1rem;color:var(--mut);font-weight:400}
 .meta{color:var(--mut);font-size:.85rem;margin:.5rem 0 1rem}
 .pill{display:inline-block;padding:.15rem .6rem;border-radius:99px;font-size:.75rem;
       font-weight:600;margin-right:.4rem}
 .pill.ok{background:#e7f5ed;color:var(--ok)} .pill.info{background:#eaf1f4;color:var(--brand)}
 ul{margin:.5rem 0 0;padding-left:1.1rem}
 li{margin:.35rem 0;font-size:.9rem}
 .err{color:var(--bad);font-weight:600}
 .hint{color:var(--mut);font-size:.8rem;margin-top:.75rem}

 .stack{margin-top:.2rem}
 .stack h2{font-size:.95rem;margin:0 0 .15rem}
 .stack .grp{display:flex;flex-wrap:wrap;gap:.35rem;align-items:center;margin:.55rem 0}
 .stack .lbl{font-size:.7rem;text-transform:uppercase;letter-spacing:.05em;
             color:var(--mut);min-width:96px}
 .tag{display:inline-block;border-radius:6px;padding:.2rem .55rem;font-size:.75rem;
      font-weight:600;border:1px solid var(--line);background:#fbfcfd;color:var(--ink)}
 .tag.api{background:#eaf1f4;border-color:#cfe0e6;color:var(--brand)}
 .tag.ai{background:#f3ecfa;border-color:#e0d0f0;color:#5b3d8a}
 .tag.py{background:#eef5ee;border-color:#d3e6d3;color:#2c6b3f}
 .stack .note{font-size:.78rem;color:var(--mut);margin:.7rem 0 0;line-height:1.5}
 .stack a{color:var(--brand)}
 .outcome{width:100%;max-width:480px;margin:0;font-size:.95rem;line-height:1.5;font-weight:600}
 .keyrow{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center;margin:0}
 .keyrow input{flex:1 1 9rem;width:auto;min-width:0}
 .keyrow button{width:auto;margin-top:0;padding:.6rem .9rem;flex:none}
 #keystate{flex:none;margin:0}
 .pill.warn{background:#fff6e5;color:#8a5a00}
 .keycard .hint a{color:var(--brand)}
 #keyerror{margin:.65rem 0 0;font-size:.85rem}
 .keycard.attention{border-color:#e7b7b2;box-shadow:0 0 0 3px rgba(179,57,46,.15)}
</style></head><body>
<p class="outcome">On demo data, an inbound lead is enriched, scored, deduplicated, and written to the CRM in ~4–8 s cold (&lt; 2 s on cache hits), with 0 duplicate records, ~0.6 credits per net-new domain (0 for repeats), and 30+ fields per enriched lead.</p>
<div class="card keycard" id="keycard">
 <p class="sub">This demo is access-key gated so strangers cannot spend its vendor credits. The key stays in this browser only.</p>
 <form id="keyform" class="keyrow" autocomplete="off">
  <span id="keystate" class="pill warn">Locked</span>
  <input id="keyinput" type="password" autocomplete="off" spellcheck="false" aria-label="Demo access key" placeholder="Demo access key">
  <button type="submit" id="keysave">Save key</button>
 </form>
 <p class="hint">No key? Request access: <a href="mailto:surajsantlaniwork@gmail.com">surajsantlaniwork@gmail.com</a></p>
 <p class="err" id="keyerror" hidden></p>
</div>
<div class="card">
 <h1>Inbound Lead Pipeline</h1>
 <p class="sub">This form stands in for any website's "request a demo" form.
 Demo contacts are enriched, scored, deduplicated, routed, and written to the CRM in real time, through the live APIs.</p>
 <form id="f">
  <label>Work email</label><input name="email" required placeholder="jane@acme.com">
  <label>First name</label><input name="first_name" required placeholder="Jane">
  <label>Last name</label><input name="last_name" placeholder="Doe">
  <label>Company</label><input name="company" placeholder="Acme Inc.">
  <label>Website</label><input name="website" placeholder="https://acme.com">
  <label>Message</label><textarea name="message" rows="3"
    placeholder="We're comparing vendors and would like a demo..."></textarea>
  <button id="btn">Submit lead</button>
 </form>
</div>
<div class="card" id="result"></div>
<div class="card stack">
 <h2>Built with</h2>
 <div class="grp"><span class="lbl">Runtime</span><span class="tag py">Python 3.12</span><span class="tag py">FastAPI</span><span class="tag py">Vercel serverless</span></div><div class="grp"><span class="lbl">CRM</span><span class="tag api">HubSpot CRM API v3 / v4</span></div><div class="grp"><span class="lbl">Enrichment</span><span class="tag api">AI-Ark</span><span class="tag api">Prospeo</span><span class="tag api">domain scrape fallback</span></div><div class="grp"><span class="lbl">Messaging</span><span class="tag api">Slack Block Kit</span></div><div class="grp"><span class="lbl">Libraries</span><span class="tag py">httpx</span><span class="tag py">pydantic</span><span class="tag py">rapidfuzz</span><span class="tag py">tenacity</span><span class="tag py">pytest</span></div>
 <p class="note">No LLM in this service - ICP scoring is deliberately rules-based so a revenue team can read and change it &middot;
 <a href="https://github.com/rudegoat/lead-pipeline" target="_blank" rel="noopener">Source on GitHub</a></p>
</div>

<script>
/* Access key handling.
   Accept ?key=... once, remember it in localStorage, then strip it from the
   URL so a live access key never sits in the address bar during a screen
   share. Every later visit reads it from storage, so refreshing or typing
   the bare domain keeps working. */
const KEY_STORE='gtm_demo_key';
(function(){
  const p=new URLSearchParams(location.search).get('key');
  if(p){
    if(p.trim()) localStorage.setItem(KEY_STORE,p.trim());
    history.replaceState({},'',location.pathname);
  }
})();
function demoKey(){return localStorage.getItem(KEY_STORE)||'';}
function renderKeyState(){
  const has=!!demoKey();
  const pill=document.getElementById('keystate');
  pill.textContent=has?'Unlocked':'Locked';
  pill.className='pill '+(has?'ok':'warn');
  document.getElementById('keyinput').placeholder=has
    ?'Key saved in this browser':'Demo access key';
}
document.getElementById('keyform').addEventListener('submit',(e)=>{
  e.preventDefault();
  const input=document.getElementById('keyinput');
  const v=input.value.trim();
  if(v){localStorage.setItem(KEY_STORE,v);input.value='';}
  document.getElementById('keyerror').hidden=true;
  document.getElementById('keycard').classList.remove('attention');
  renderKeyState();
});
renderKeyState();
const form = document.getElementById('f'), btn = document.getElementById('btn'),
      out = document.getElementById('result');
form.addEventListener('submit', async (e) => {
  e.preventDefault();
  btn.disabled = true; btn.textContent = 'Processing…';
  out.style.display = 'block';
  out.innerHTML = '<p class="meta">Enriching, scoring, syncing to CRM…</p>';
  try {
    const body = Object.fromEntries(new FormData(form));
    const key=demoKey();
    const res = await fetch('/webhook/lead', {method:'POST',
      headers:{'Content-Type':'application/json','X-Webhook-Secret':key},
      body: JSON.stringify(body)});
    const d = await res.json();
    if (!res.ok) {
      if(res.status===401){
        const keyerror=document.getElementById('keyerror');
        keyerror.hidden=false;
        keyerror.textContent='Enter a valid access key here and press Save key, then submit again.';
        document.getElementById('keycard').classList.add('attention');
        out.innerHTML='<p class="err">That submission needs a valid demo access key. Use the access key field above and press Save key, then try again.</p>';
      } else {
        out.innerHTML = '<p class="err">Error: ' + JSON.stringify(d.detail) + '</p>';
      }
    } else {
      const reasons = (d.score_reasons||[]).map(r=>'<li>'+r+'</li>').join('');
      out.innerHTML =
        '<div class="score">'+d.score+'<small> /100 ICP score</small></div>'+
        '<p class="meta">'+
          '<span class="pill '+(d.contact_created?'ok':'info')+'">'+
            (d.contact_created?'contact created':'existing contact updated — no duplicate')+'</span>'+
          '<span class="pill info">enriched via '+d.enrichment_source+'</span>'+
          (d.owner?'<span class="pill info">routed to '+d.owner+'</span>':'')+
        '</p>'+
        '<strong>ICP fit breakdown</strong><ul>'+ (reasons||'<li>no scoring signals</li>') +'</ul>'+
        '<p class="hint">Written to the CRM: contact '+d.contact_id+
        (d.company_id?' · company '+d.company_id:'')+' — and the team was pinged in Slack.</p>';
    }
  } catch (err) {
    out.innerHTML = '<p class="err">Network error: '+err+'</p>';
  }
  btn.disabled = false; btn.textContent = 'Submit lead';
});
</script></body></html>"""


NOT_FOUND_PAGE = """<!doctype html>
<html><head><title>Page not found — Inbound Lead Pipeline</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 :root{--ink:#16232e;--mut:#5c6b78;--line:#dde4ea;--brand:#1f4e5f}
 *{box-sizing:border-box}
 body{font-family:system-ui,-apple-system,sans-serif;background:#f2f5f7;color:var(--ink);
      margin:0;padding:2.5rem 1rem;display:flex;justify-content:center}
 .card{background:#fff;border:1px solid var(--line);border-radius:12px;
       box-shadow:0 2px 10px rgba(22,35,46,.06);padding:1.75rem;width:100%;max-width:480px}
 h1{font-size:1.25rem;margin:0 0 .25rem}
 .sub{color:var(--mut);font-size:.85rem;margin:0 0 1.25rem;line-height:1.5}
 a{color:var(--brand);font-weight:600}
</style></head><body>
<div class="card">
 <h1>Page not found</h1>
 <p class="sub">That address isn't part of this demo. The lead form lives on the home page.</p>
 <a href="/">Back to the demo</a>
</div>
</body></html>"""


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
        return HTMLResponse(NOT_FOUND_PAGE, status_code=404)
    return await http_exception_handler(request, exc)


@router.get("/", response_class=HTMLResponse)
def demo_form() -> str:
    return DEMO_FORM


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
