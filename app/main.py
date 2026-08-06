"""FastAPI entrypoint: webhook receiver + health check + demo form."""
import logging

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

from app import config
from app.models import LeadPayload, PipelineResult
from app.pipeline import process_lead
from app.ratelimit import RateLimited, check, client_id_from

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="lead-pipeline", version="1.0.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "mock": config.MOCK}


@app.post("/webhook/lead")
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
</style></head><body>
<div class="card">
 <h1>Inbound Lead Pipeline</h1>
 <p class="sub">This form stands in for any website's "request a demo" form.
 Submissions are enriched, scored, deduplicated, routed, and written to the CRM in real time.</p>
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
  if(p){localStorage.setItem(KEY_STORE,p);history.replaceState({},'',location.pathname);}
})();
function demoKey(){return localStorage.getItem(KEY_STORE)||'';}
function promptForKey(){
  const k=prompt('Demo access key (stored in this browser only):','');
  if(k){localStorage.setItem(KEY_STORE,k.trim());location.reload();}
}
function keyBanner(){
  if(demoKey())return;
  const b=document.createElement('div');
  b.style.cssText='background:#fff6e5;border:1px solid #f0c775;border-radius:10px;'+
    'padding:.9rem 1.1rem;max-width:880px;width:100%;font-size:.88rem;color:#6b4e00';
  b.innerHTML='This demo is access-key gated so strangers cannot spend its vendor credits. '+
    '<button style="margin-left:.6rem;padding:.35rem .8rem;border:0;border-radius:6px;'+
    'background:#1f4e5f;color:#fff;font:inherit;font-weight:600;cursor:pointer" '+
    'onclick="promptForKey()">Enter key</button>';
  document.body.insertBefore(b,document.body.firstChild);
}
document.addEventListener('DOMContentLoaded',keyBanner);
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
      out.innerHTML = '<p class="err">' + (res.status===401
        ? 'Access key missing or invalid — this demo instance only accepts authorized submissions.'
        : 'Error: ' + JSON.stringify(d.detail)) + '</p>';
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
        '<p class="hint">Now live in the CRM: contact '+d.contact_id+
        (d.company_id?' · company '+d.company_id:'')+' — and the team was pinged in Slack.</p>';
    }
  } catch (err) {
    out.innerHTML = '<p class="err">Network error: '+err+'</p>';
  }
  btn.disabled = false; btn.textContent = 'Submit lead';
});
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def demo_form() -> str:
    return DEMO_FORM


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
