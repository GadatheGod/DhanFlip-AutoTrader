"""Local control dashboard for the auto executor.

Serves an auto-refreshing HTML UI + JSON API on 127.0.0.1 only.
Write paths: trading scope, settings edits, dry-run toggle, Dhan credentials
(+ in-place engine restart). Stdlib only (http.server) — no new dependencies.
"""

from __future__ import annotations
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- design system
_CSS = """
:root{
  --bg:#05060f; --bg2:#0a0d1f; --panel:#10142b; --panel2:#161b38; --inset:#0a0d1f;
  --border:#1c2247; --border2:#2a3160;
  --text:#e8eaf6; --muted:#9aa3c7; --faint:#5a628f;
  --accent:#ffb347; --accent2:#5ad0ff; --gold:#ffd76e; --hot:#ff8c42; --violet:#8b7bff;
  --green:#4ade80; --red:#f87171; --amber:#ffd76e; --blue:#5ad0ff;
  --ink-on-gold:#0a0a14;
  --radius:16px;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  font-family:"Inter","Segoe UI",system-ui,-apple-system,sans-serif;
  background:
    radial-gradient(1200px 500px at 80% -10%, rgba(255,179,71,.10), transparent 60%),
    radial-gradient(900px 400px at 10% -10%, rgba(90,208,255,.06), transparent 55%),
    radial-gradient(700px 700px at 50% 120%, rgba(139,123,255,.05), transparent 60%),
    var(--bg);
  color:var(--text); font-size:14px; min-height:100vh;
}
::selection{background:var(--accent);color:#000}
a{color:var(--accent2);text-decoration:none}
a:hover{text-decoration:underline}

/* top nav */
.topnav{
  position:sticky;top:0;z-index:50;display:flex;align-items:center;gap:22px;
  padding:0 26px;height:58px;
  background:rgba(5,6,15,.85);backdrop-filter:blur(10px);
  border-bottom:1px solid var(--border);
}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:16px;letter-spacing:.2px}
.logo{
  width:26px;height:26px;border-radius:50%;display:inline-block;position:relative;
  background:radial-gradient(circle at 50% 50%, #000 32%, var(--accent) 46%, var(--hot) 60%, transparent 72%);
  box-shadow:0 0 16px rgba(255,179,71,.65);
}
.brandsub{color:var(--faint);font-weight:500;font-size:12px;margin-left:2px}
.tabs{display:flex;gap:4px}
.tab{
  color:var(--muted);padding:7px 14px;border-radius:10px;font-weight:600;font-size:13px;
}
.tab:hover{color:var(--text);background:var(--panel)}
.tab.active{
  color:var(--ink-on-gold);background:linear-gradient(90deg,var(--accent),var(--hot));
  font-weight:700;box-shadow:0 2px 12px rgba(255,179,71,.4);
}
.navright{margin-left:auto;display:flex;align-items:center;gap:10px}

/* layout */
.wrap{max-width:1760px;width:100%;margin:0 auto;padding:24px 26px 60px}
.cols2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.cols3{display:grid;grid-template-columns:1fr 1.15fr 1fr;gap:16px}
@media(max-width:1200px){.cols3{grid-template-columns:1fr 1fr}}
@media(max-width:900px){.cols2,.cols3{grid-template-columns:1fr}}
.grid-kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(126px,1fr));gap:10px;margin-bottom:16px}
.card{
  background:linear-gradient(160deg,var(--panel) 0%,var(--bg2) 100%);
  border:1px solid var(--border);border-radius:var(--radius);
  padding:16px 18px;margin-bottom:16px;
  box-shadow:0 4px 18px rgba(0,0,0,.35);
}
.card h3{
  margin:0 0 12px;font-size:12px;font-weight:700;letter-spacing:.9px;
  text-transform:uppercase;color:var(--muted);
  display:flex;align-items:center;gap:8px;
}
.card h3 .hint{font-weight:400;text-transform:none;letter-spacing:0;color:var(--faint);font-size:12px}
.kpi{
  background:linear-gradient(160deg,var(--panel) 0%,var(--bg2) 100%);
  border:1px solid var(--border);border-radius:var(--radius);padding:11px 13px;
}
.kpi .klabel{font-size:10px;letter-spacing:.7px;text-transform:uppercase;color:var(--ink-dim,var(--muted));margin-bottom:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kpi .kvalue{font-size:18px;font-weight:800;font-variant-numeric:tabular-nums;letter-spacing:-.5px}
.ok,.pos{color:var(--green)} .err,.neg{color:var(--red)} .warn{color:var(--amber)} .mut{color:var(--muted)}

/* tables */
table.t{border-collapse:collapse;width:100%;font-size:13px}
table.t th{
  text-align:left;color:var(--faint);font-size:11px;letter-spacing:.7px;text-transform:uppercase;
  padding:7px 10px;border-bottom:1px solid var(--border2);font-weight:600;
}
table.t td{padding:8px 10px;border-bottom:1px solid var(--border);vertical-align:top}
table.t tr:last-child td{border-bottom:none}
table.t tbody tr:hover td,table.t tr:hover td{background:rgba(255,179,71,.05)}
table.t tr.dayhead td{
  background:rgba(255,179,71,.08);color:var(--gold);font-weight:700;
  letter-spacing:.5px;border-bottom:1px solid var(--border2);
}
.num{font-variant-numeric:tabular-nums}
.empty{color:var(--faint);font-style:italic;padding:6px 2px}

/* chips & badges */
.badge{padding:3px 11px;border-radius:999px;font-weight:700;font-size:12px;letter-spacing:.4px}
.badge.live{background:var(--blue);color:var(--bg)}
.badge.dry{background:rgba(255,215,110,.13);color:var(--gold);border:1px solid rgba(255,215,110,.45)}
.chip{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:600}
.chip.ce{background:rgba(74,222,128,.12);color:var(--green);border:1px solid rgba(74,222,128,.35)}
.chip.pe{background:rgba(139,123,255,.12);color:var(--violet);border:1px solid rgba(139,123,255,.35)}
.chip.nifty{background:rgba(90,208,255,.12);color:var(--blue);border:1px solid rgba(90,208,255,.35)}
.chip.sensex{background:rgba(255,179,71,.13);color:var(--accent);border:1px solid rgba(255,179,71,.4)}
.chip.long{background:rgba(74,222,128,.12);color:var(--green)}
.chip.atm{background:rgba(255,213,128,.15);color:#ffd580;border:1px solid rgba(255,213,128,.5)}

/* buttons */
.btn{
  font:inherit;font-size:13px;font-weight:600;cursor:pointer;border-radius:10px;
  padding:8px 16px;border:1px solid var(--border2);background:rgba(10,13,31,.5);color:var(--text);
  transition:filter .12s, transform .05s;
}
.btn:hover{filter:brightness(1.15)} .btn:active{transform:translateY(1px)}
.btn:disabled{opacity:.5;cursor:default}
.btn-primary{
  background:linear-gradient(90deg,var(--accent),var(--hot));border:none;color:var(--ink-on-gold);
  font-weight:700;box-shadow:0 2px 12px rgba(255,179,71,.4);
}
.btn-danger{background:linear-gradient(135deg,#dc2626,#f97316);border:none;color:#fff}
.btn-sm{padding:5px 12px;font-size:12px;border-radius:9px}

/* form fields */
.field{margin-bottom:12px}
.field label{display:block;font-size:12px;color:var(--muted);margin-bottom:5px;font-weight:600}
input[type=text],input[type=password],input[type=number],select{
  font:inherit;font-size:13px;color:var(--text);background:var(--inset);
  border:1px solid var(--border2);border-radius:9px;padding:8px 10px;width:220px;max-width:100%;
}
input:focus,select:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px rgba(255,179,71,.2)}
input[type=checkbox]{accent-color:var(--accent);width:15px;height:15px;cursor:pointer}
.pill{
  display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none;
  background:var(--inset);border:1px solid var(--border2);border-radius:999px;
  padding:7px 16px;margin-right:10px;font-weight:600;
}
.pill:has(input:checked){border-color:var(--accent);background:rgba(255,179,71,.12);color:var(--gold)}
.hint{color:var(--faint);font-size:12px;line-height:1.5}
.msg{font-size:13px;margin-left:10px}
.kv{color:var(--muted)} .kv b{color:var(--text)}
.sysrow{display:flex;justify-content:space-between;align-items:center;gap:10px;
  padding:7px 0;border-bottom:1px solid var(--border);font-size:13px}
.sysrow:last-child{border-bottom:none}
.sysrow .k{color:var(--muted)} .sysrow .v{font-weight:600;font-variant-numeric:tabular-nums;text-align:right}

/* live pipeline strip */
.pipeline{display:flex;align-items:stretch;gap:14px;flex-wrap:wrap}
.stage{
  display:flex;align-items:center;gap:12px;flex:1;min-width:210px;
  background:var(--inset);border:1px solid var(--border);border-radius:13px;padding:12px 16px;
  transition:border-color .2s, box-shadow .2s;
}
.stage .icon{font-size:22px;line-height:1;color:var(--faint);width:26px;text-align:center}
.stage .slabel{font-size:10.5px;letter-spacing:1.2px;text-transform:uppercase;color:var(--faint);font-weight:700}
.stage .sval{font-size:13.5px;font-weight:600;margin-top:2px;font-variant-numeric:tabular-nums}
/* Live stage highlights: each stage lights up in its own colour while working. */
.stage.active{
  border-color:var(--blue);
  background:linear-gradient(135deg,rgba(90,208,255,.20),rgba(90,208,255,.05));
  animation:glowBlue 1.4s ease-in-out infinite;
}
.stage.active .icon{color:var(--blue);animation:spin 1.1s linear infinite}
.stage.idle .icon{color:var(--muted);animation:breathe 2.2s ease-in-out infinite}
@keyframes breathe{0%,100%{opacity:.3;transform:scale(.95)}50%{opacity:.95;transform:scale(1.05)}}
.stage.working{
  border-color:var(--violet);
  background:linear-gradient(135deg,rgba(139,123,255,.22),rgba(139,123,255,.06));
  animation:glowViolet 1.4s ease-in-out infinite;
}
.stage.working .icon{color:var(--violet);animation:pulse 0.9s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:.35;transform:scale(.92)}50%{opacity:1;transform:scale(1.08)}}
@keyframes glowBlue{0%,100%{box-shadow:0 0 8px rgba(90,208,255,.25)}50%{box-shadow:0 0 26px rgba(90,208,255,.65)}}
@keyframes glowViolet{0%,100%{box-shadow:0 0 8px rgba(139,123,255,.25)}50%{box-shadow:0 0 26px rgba(139,123,255,.65)}}
.hb{display:flex;align-items:center;gap:8px;margin-left:auto;align-self:center;
  color:var(--faint);font-size:10.5px;letter-spacing:1.4px;text-transform:uppercase;font-weight:700}
.hb i{width:10px;height:10px;border-radius:50%;background:var(--green);
  box-shadow:0 0 10px var(--green);animation:pulse 1.5s ease-in-out infinite}
.bar{height:5px;background:var(--border);border-radius:3px;overflow:hidden;margin-top:5px}
.bar>i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),var(--hot));
  border-radius:3px;transition:width .6s ease}
.bar>i.hot{background:linear-gradient(90deg,var(--hot),var(--red))}
.stage.yes{
  background:linear-gradient(135deg,var(--accent),var(--hot));border:none;
}
/* Pulse only for the first ~30s after a signal appears, then settle. */
.stage.yes.fresh{animation:sigpulse 1.1s ease-in-out infinite}
.stage.yes .icon,.stage.yes .slabel,.stage.yes .sval{color:var(--ink-on-gold)}
.stage.yes .slabel{opacity:.75}
@keyframes sigpulse{
  0%,100%{transform:scale(1);box-shadow:0 0 12px rgba(255,179,71,.5)}
  50%{transform:scale(1.035);box-shadow:0 0 34px rgba(255,140,66,.95)}
}
.pipearrow{align-self:center;color:var(--faint);font-size:18px}
.sigstrip{width:100%;margin-top:2px}
.card.flash{animation:cardflash 1s ease-in-out infinite}
@keyframes cardflash{
  0%,100%{border-color:var(--border);box-shadow:0 4px 18px rgba(0,0,0,.35)}
  50%{border-color:var(--accent);box-shadow:0 0 34px rgba(255,179,71,.4)}
}
/* Open-positions card: live green glow while any position is open. */
.card.live-pos{
  border-color:rgba(74,222,128,.55);
  background:linear-gradient(135deg,rgba(74,222,128,.10),rgba(74,222,128,.02)),var(--panel);
  animation:glowGreen 1.6s ease-in-out infinite;
}
@keyframes glowGreen{
  0%,100%{box-shadow:0 4px 18px rgba(0,0,0,.35)}
  50%{box-shadow:0 0 26px rgba(74,222,128,.40)}
}
.posdot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--green);
  box-shadow:0 0 8px var(--green);animation:pulse 1.5s ease-in-out infinite;margin-right:7px;vertical-align:middle}
#sigBanner{position:fixed;top:70px;left:50%;transform:translateX(-50%);z-index:150;
  display:flex;flex-direction:column;gap:8px;align-items:center}
.sigalert{
  background:linear-gradient(135deg,var(--accent),var(--hot));color:var(--ink-on-gold);
  font-weight:800;font-size:15px;letter-spacing:.3px;padding:13px 28px;border-radius:14px;
  box-shadow:0 0 44px rgba(255,179,71,.75);animation:sigpulse 0.9s ease-in-out infinite;
  white-space:nowrap;
}

/* toasts */
#toasts{position:fixed;right:18px;bottom:18px;z-index:100;display:flex;flex-direction:column;gap:8px}
.toast{
  min-width:240px;max-width:380px;padding:11px 15px;border-radius:12px;font-size:13px;
  background:var(--panel);border:1px solid var(--border2);box-shadow:0 8px 24px rgba(0,0,0,.5);
  animation:slidein .18s ease-out;
}
.toast.ok{border-left:3px solid var(--green)}
.toast.err{border-left:3px solid var(--red)}
.toast.warn{border-left:3px solid var(--accent)}
@keyframes slidein{from{opacity:0;transform:translateX(20px)}to{opacity:1;transform:none}}

/* restart overlay */
.overlay{
  position:fixed;inset:0;z-index:200;display:flex;flex-direction:column;gap:14px;
  align-items:center;justify-content:center;background:rgba(5,6,15,.94);backdrop-filter:blur(4px);
}
.overlay.hidden{display:none}
.spinner{
  width:42px;height:42px;border-radius:50%;
  border:3px solid var(--border2);border-top-color:var(--accent);
  animation:spin .8s linear infinite;
}
@keyframes spin{to{transform:rotate(360deg)}}
.health-strip,.position-metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:16px}
.health-item{padding:12px 14px;border:1px solid var(--border2);border-radius:12px;background:var(--inset)}
.health-item small{display:block;color:var(--muted);margin-bottom:5px}
.table-scroll,#sigs,#events,#scopeTable,#list,#itbl{overflow-x:auto}
.audit-tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.audit-tabs button[aria-pressed=true]{border-color:var(--blue);color:var(--blue);background:rgba(90,208,255,.1)}
details summary{cursor:pointer;color:var(--blue)}
details .hint{padding:8px 0;max-width:420px}
.position-title{display:flex;justify-content:space-between;gap:12px;margin-bottom:14px}
.position-metrics .kvalue{font-size:20px}
#connectionStatus{font-size:12px;color:var(--muted);margin-bottom:10px}
:focus-visible{outline:2px solid var(--blue);outline-offset:3px}
@media(max-width:900px){.topnav{height:auto;min-height:58px;flex-wrap:wrap;padding:12px;gap:12px}.wrap{padding:16px 12px}.navright{margin-left:0}.tabs{flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
.overlay .otitle{font-size:17px;font-weight:700;color:var(--gold)}
.overlay .osub{color:var(--muted);font-size:13px}
"""

_COMMON_JS = """
function esc(x){return String(x==null?'':x).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function num(x,d){return x==null?'-':Number(x).toFixed(d==null?2:d)}
function rs(x){return x==null?'-':'\\u20B9'+Number(x).toLocaleString('en-IN',{maximumFractionDigits:0})}
function toast(msg,kind){
  var el=document.createElement('div');el.className='toast '+(kind||'ok');el.textContent=msg;
  document.getElementById('toasts').appendChild(el);
  setTimeout(function(){el.remove()},6000);
}
function tbl(rows,cols){
  if(!rows||!rows.length)return '<div class="empty">none</div>';
  var h='<table class="t"><thead><tr>'+cols.map(function(c){return '<th>'+c[0]+'</th>'}).join('')+'</tr></thead><tbody>';
  rows.forEach(function(r){h+='<tr>'+cols.map(function(c){
    var v=typeof c[1]==='function'?c[1](r):esc(r[c[1]]);return '<td>'+v+'</td>'}).join('')+'</tr>'});
  return h+'</tbody></table>';
}
async function getJSON(u){var r=await fetch(u);if(!r.ok)throw new Error('HTTP '+r.status);return r.json()}
async function postJSON(u,body){
  var r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  var j;try{j=await r.json()}catch(e){throw new Error('HTTP '+r.status)}
  if(!j.ok)throw new Error(j.error||('HTTP '+r.status));return j;
}
function showRestart(){
  var ov=document.getElementById('overlay');if(!ov)return;
  ov.classList.remove('hidden');
  var t0=Date.now();
  (function poll(){
    fetch('/api/state').then(function(){location.reload()}).catch(function(){
      var sub=document.getElementById('osub');
      if(sub&&Date.now()-t0>30000)sub.textContent='Taking longer than expected \\u2014 check the terminal; you can also refresh manually.';
      setTimeout(poll,1500);
    });
  })();
}
"""


def _shell(title, active, navright, body, script):
    tabs = ""
    for key, href, label in (
        ("home", "/", "Overview"),
        ("week", "/week", "Week signals"),
        ("inspect", "/inspect", "Inspector"),
        ("settings", "/settings", "Settings"),
    ):
        cls = "tab active" if key == active else "tab"
        tabs += f'<a class="{cls}" href="{href}">{label}</a>'
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{_CSS}</style></head><body>
<nav class="topnav">
  <div class="brand"><span class="logo"></span>DhanFlip<span class="brandsub">auto-executor</span></div>
  <div class="tabs">{tabs}</div>
  <div class="navright">{navright}</div>
</nav>
<main class="wrap">{body}</main>
<div id="toasts"></div>
<div id="overlay" class="overlay hidden"><div class="spinner"></div>
<div class="otitle">Restarting engine&hellip;</div><div class="osub" id="osub">Reconnecting in a moment</div></div>
<script>{_COMMON_JS}{script}</script>
</body></html>"""


# ------------------------------------------------------------------- overview
PAGE_BODY = """
<div id="sigBanner"></div>
<div id="alertbar"></div>
<div id="connectionStatus" role="status">Connecting to engine…</div>
<section id="healthStrip" class="health-strip" aria-label="Engine health"></section>
<div class="cols3">
  <section class="card">
    <h3>Trading scope <span class="hint">checked = trades live signals</span></h3>
    <div style="margin:0 0 10px">
      <button class="btn" id="scopePause" onclick="toggleScopePause()">&#10074;&#10074; Pause auto-refresh</button>
      <button class="btn btn-primary" id="scopeApply" onclick="applyScope()" style="margin-left:8px">Apply selection</button>
    </div>
    <div id="scope"></div>
    <div id="scopeTable" style="margin-top:14px"></div>
  </section>
  <section class="card">
    <h3>Dhan connection <span class="hint">token expires daily &mdash; refresh here</span></h3>
    <div id="connstat" class="hint" style="margin-bottom:10px"></div>
    <div class="field"><label>Client ID</label>
      <input type="text" id="cClientId" placeholder="Dhan client ID" autocomplete="off"></div>
    <div class="field"><label>Access token
      <a href="javascript:void(0)" id="tokEye" onclick="toggleTok()" style="margin-left:8px;font-size:11px">show</a></label>
      <input type="password" id="cToken" placeholder="current token loaded — paste to replace" autocomplete="new-password"></div>
    <button class="btn btn-primary" id="credBtn" onclick="saveCreds()">Save &amp; restart</button>
    <span id="credMsg" class="msg"></span>
    <div class="hint" style="margin-top:10px">Saved to <b>.env</b> (0600) and validated against Dhan
    when possible. The engine restarts itself in place after saving.</div>
  </section>
  <section class="card">
    <h3>System health</h3>
    <div id="sys"></div>
  </section>
</div>
<section class="card pipeline" id="pipe">
  <div class="stage" id="stFetch">
    <span class="icon">&#10227;</span>
    <div><div class="slabel">1 &middot; Fetch from Dhan</div><div class="sval" id="vFetch">&hellip;</div></div>
  </div>
  <div class="pipearrow">&#10142;</div>
  <div class="stage" id="stProc">
    <span class="icon">&#9881;</span>
    <div><div class="slabel">2 &middot; Process bars</div><div class="sval" id="vProc">&hellip;</div></div>
  </div>
  <div class="pipearrow">&#10142;</div>
  <div class="stage" id="stSig">
    <span class="icon">&#9889;</span>
    <div><div class="slabel">3 &middot; Signal</div><div class="sval" id="vSig">&hellip;</div></div>
  </div>
  <div class="hb" id="heartbeat">awaiting engine</div>
  <div class="sigstrip hint" id="sigInfo"></div>
</section>
<section class="grid-kpi" id="kpis"></section>
<section class="card" id="posCard"><h3>Open positions <span class="hint" id="posCount"></span></h3><div id="pos"></div></section>
<section class="card"><h3>Signals that fire orders <span class="hint">LIVE ATM candidates only — the full journal is under Week signals</span></h3><div id="sigs"></div></section>
<section class="card"><h3>Signal audit <span class="hint">today · latest 200 journal entries</span></h3>
  <div id="auditTabs" class="audit-tabs"></div><div id="audit" class="table-scroll"></div>
  <p class="hint">Accepted = executed. Rejected = executor decision, not a rejected strategy flip. Historical does not prove a missed live window. Flip-filter details are available in <a href="/inspect">Inspector</a>; full live rejection telemetry is not yet recorded.</p>
</section>
<section class="card"><h3>Exit history <span class="hint">latest 40 closed journal trades</span></h3>
  <div id="exits" class="table-scroll"></div>
  <p class="hint">Journal exit prices are estimates, not verified broker fills. Trigger price, exit reason and slippage are not recorded in this journal; exit events appear below.</p>
</section>
<section class="card"><h3>Events <span class="hint">newest first</span></h3><div id="events"></div></section>
"""

PAGE_JS = """
function kpi(label,value,cls){return '<div class="kpi"><div class="klabel">'+esc(label)+'</div><div class="kvalue '+(cls||'')+'">'+value+'</div></div>'}
function idxChip(x){return '<span class="chip '+esc(String(x||'').toLowerCase())+'">'+esc(x)+'</span>'}
function dirChip(x){return '<span class="chip long">'+esc(x)+'</span>'}
function fmtUptime(sec){if(sec==null)return '-';var h=Math.floor(sec/3600),m=Math.floor(sec%3600/60);
 return h?(h+'h '+m+'m'):(m+'m '+(sec%60)+'s')}
var prevCandIds=null;
var scopeBusyUntil=0;
var lastScopeKey='';
var scopePaused=false;
var candSeen={};  // signal id -> first-seen ms, drives the 30s celebration pulse
var auditTab='All',auditRows=[];
function selectAudit(tab){auditTab=tab;renderAudit()}
function renderAudit(){
 var tabs=['All','Accepted','Rejected','Expired','Candidate','Historical'];
 document.getElementById('auditTabs').innerHTML=tabs.map(function(t){
  var count=auditRows.filter(function(r){return t==='All'||r.audit_category===t}).length;
  return '<button class="btn btn-sm" aria-pressed="'+(auditTab===t)+'" onclick="selectAudit(\\''+t+'\\')">'+t+' ('+count+')</button>';
 }).join('');
 document.getElementById('audit').innerHTML=tbl(auditRows.filter(function(r){return auditTab==='All'||r.audit_category===auditTab}),[
  ['Time (IST)',function(r){return esc((r.signal_time||'').slice(11,19))}],
  ['Contract','symbol'],['Decision','audit_category'],['Setup','setup'],
  ['Entry ref',function(r){return num(r.reference_entry)}],
  ['Details',function(r){return '<details><summary>View decision</summary><div class="hint">'+esc(r.trade_remark)+'<br>Journal status: '+esc(r.signal_status)+'<br>Target: '+num(r.target)+' · SL: '+num(r.sl)+'</div></details>'}]
 ]);
}
function health(s){
 function item(label,value,cls){return '<div class="health-item"><small>'+esc(label)+'</small><b class="'+(cls||'mut')+'">'+esc(value)+'</b></div>'}
 var age=s.last_scan?Math.max(0,Math.round((Date.parse(s.time)-Date.parse(s.last_scan))/1000)):null;
 var stale=s.market_open&&(age==null||age>Math.max(90,3*(s.poll_seconds||30)));
 document.getElementById('healthStrip').innerHTML=
  item('Execution mode',s.dry_run?'DRY RUN · simulated':'LIVE · real orders',s.dry_run?'warn':'')+
  item('Scanner',s.scanner_error?'Error':s.scanning?'Scanning':s.market_open?'Waiting':'Market closed',s.scanner_error?'err':'')+
  item('Last scan',age==null?'Not recorded':age+'s ago',stale?'warn':'')+
  item('Fresh contracts',(s.fresh||0)+' / '+(s.contracts_total||0),s.market_open&&s.fresh<s.contracts_total?'warn':'')+
  item('Quote feed',s.feed_connected?'Connected':'Disconnected',s.market_open&&!s.feed_connected?'warn':'')+
  item('Token valid until',s.token_validity||'Unknown',s.token_set?'':'warn')+
  item('Incomplete candles','Not yet measured');
}
function toggleScopePause(){
  scopePaused=!scopePaused;
  var b=document.getElementById('scopePause');
  if(b)b.innerHTML=scopePaused?'&#9654; Resume auto-refresh':'&#10074;&#10074; Pause auto-refresh';
  toast(scopePaused?'Auto-refresh PAUSED — set the checkboxes, then press Apply':'Auto-refresh resumed','ok');
}
function applyScope(){
  var want=Array.from(document.querySelectorAll('#scope input:checked')).map(function(c){return c.dataset.idx});
  if(!want.length){toast('Select at least one index','err');return;}
  scopeBusyUntil=Date.now()+6000;
  postJSON('/api/indices',{indices:want})
    .then(function(j){toast('Trading scope: '+(j.indices||[]).join(', '),'ok')})
    .catch(function(e){toast('Scope failed: '+e.message,'err')});
}
function flashSignals(list){
 var host=document.getElementById('sigBanner');if(!host)return;
 list.forEach(function(r){
  var el=document.createElement('div');el.className='sigalert';
  el.textContent='\u26a1 NEW SIGNAL \u2014 '+(r.index||'')+' '+(r.symbol||'')+' '+(r.direction||'')+
   '  bar '+(r.signal_time||'').slice(11,16)+'  ~'+num(r.reference_entry);
  host.appendChild(el);
  setTimeout(function(){el.remove()},15000);
 });
 var pipe=document.getElementById('pipe');
 if(pipe){pipe.classList.add('flash');setTimeout(function(){pipe.classList.remove('flash')},15000);}
}
function nextScanText(s){
 if(!s.last_scan)return 'waiting for first scan\u2026';
 var ls=Date.parse(s.last_scan);if(isNaN(ls))return '-';
 var poll=Number(s.poll_seconds)||30;
 var left=Math.round(poll-(Date.now()-ls)/1000);
 return left>0?('next scan in '+left+'s'):'scan running\u2026';
}
function pipeline(s){
 var cands=(s.latest_signals||[]).filter(function(r){return r.signal_status==='CANDIDATE'});
 var fetching=!!s.scanning;
 var f=document.getElementById('stFetch'),p=document.getElementById('stProc'),g=document.getElementById('stSig');
 if(!f)return;
 f.className='stage'+(fetching?' active':(s.market_open?' idle':''));
 document.getElementById('vFetch').textContent=fetching?
  ('fetching '+ (s.processed||0)+' / '+(s.contracts_total||'?')+' contracts'):
  (s.market_open?nextScanText(s):'idle \u00b7 market closed');
 p.className='stage'+(fetching&&(s.processed>0)?' working':'');
 document.getElementById('vProc').textContent=fetching&&s.processed?
  ('indicators + filters \u00b7 fresh '+(s.fresh||0)):
  ((s.fresh||0)+' / '+(s.contracts_total||0)+' contracts with fresh data');
 if(cands.length){
  var fresh=0;
  cands.forEach(function(r){
    if(!candSeen[r.id]){candSeen[r.id]=Date.now();fresh=1;}
    else if(Date.now()-candSeen[r.id]<30000)fresh=1;
  });
  g.className='stage yes'+(fresh?' fresh':'');
  var c0=cands[0];
  document.getElementById('vSig').textContent='YES \u00b7 '+(c0.direction||'');
  document.getElementById('sigInfo').innerHTML=idxChip(c0.index)+'&nbsp;<b>'+esc(c0.symbol)+
   '</b> ['+esc(c0.type)+' '+esc(c0.strike)+'] &middot; entry ~'+num(c0.reference_entry)+
   ' &middot; TGT '+num(c0.target)+' &middot; SL '+num(c0.sl)+
   ' &middot; bar '+(c0.signal_time||'').slice(11,16)+' IST &middot; '+cands.length+' active';
 }else{
  g.className='stage';
  document.getElementById('vSig').textContent='NO';
  document.getElementById('sigInfo').innerHTML='<span class="hint">watching '+
   (s.contracts_monitored||0)+' contracts &middot; SuperTrend(4,10) flip + EMA50/200 + VWAP filters &middot; ATM only</span>';
 }
 var ids=cands.map(function(r){return r.id});
 if(prevCandIds){
  var freshIds=ids.filter(function(x){return prevCandIds.indexOf(x)<0});
  if(freshIds.length)flashSignals(cands.filter(function(r){return freshIds.indexOf(r.id)>=0}));
 }
 prevCandIds=ids;
}
async function refresh(){
 if(scopePaused)return;  // frozen UI while the user re-picks the trading scope
 try{
  var s=await getJSON('/api/state');
  document.getElementById('connectionStatus').textContent='Dashboard connected · updated '+(s.time||'').slice(11,19)+' IST';
  document.getElementById('heartbeat').textContent='engine responding';
  health(s);
  var m=document.getElementById('mode');
  m.textContent=s.dry_run?'DRY-RUN':'LIVE';m.className='badge '+(s.dry_run?'dry':'live');
  document.getElementById('modeBtn').textContent=s.dry_run?'Switch to LIVE':'Back to DRY-RUN';
  pipeline(s);
  document.getElementById('alertbar').innerHTML=s.scanner_error?
    '<div class="card" style="border-color:rgba(248,113,113,.5)"><span class="err"><b>scanner:</b> '+esc(s.scanner_error)+'</span></div>':'';
  var t=s.today_summary||{};
  var pnl=(t.realized_pnl_journal_inr==null?0:t.realized_pnl_journal_inr);
  var spots=s.spots||{},atms=s.atms||{},cbi=s.contracts_by_index||{};
  var act=s.trading_indices||[];
  var mainIdx=s.index,mainSpot=spots[s.index],mainAtm=atms[s.index];
  if(mainSpot==null){ // scope may exclude the default index — follow whichever has a spot
    for(var kx in spots){if(spots[kx]!=null){mainIdx=kx;mainSpot=spots[kx];mainAtm=atms[kx];break;}}
  }
  if(mainSpot==null){mainSpot=s.spot;mainAtm=s.atm;}
  // More than one index in scope: show a Spot+ATM pair per index.
  var spotAtm='';
  if(act.length>1){
    act.forEach(function(ix){
      spotAtm+=kpi('Spot ('+esc(ix)+')',esc(spots[ix]==null?'-':spots[ix]))+
        kpi('ATM ('+esc(ix)+')',esc(atms[ix]==null?'-':atms[ix]));
    });
  }else{
    spotAtm=kpi('Spot',esc(mainSpot==null?'-':mainSpot))+
      kpi('ATM ('+esc(mainIdx)+')',esc(mainAtm==null?'-':mainAtm));
  }
  var tok=s.token_validity?esc(String(s.token_validity).slice(0,16)):'-';
  var ipOk=s.orders_allowed===true,ipBad=s.orders_allowed===false;
  document.getElementById('kpis').innerHTML=
    spotAtm+
    kpi('Available',s.available?rs(s.available.rupees):'-')+
    kpi('P&L today','<span class="'+(pnl>=0?'pos':'neg')+'">'+rs(pnl)+'</span>')+
    kpi('Trades today',esc(t.trades==null?0:t.trades))+
    kpi('Signals today',esc(s.signals_today==null?0:s.signals_today))+
    kpi('Contracts watched',esc(s.contracts_monitored||0))+
    kpi('API calls today',esc(s.api_calls_today||0))+
    kpi('Token valid till','<span style="font-size:15px">'+tok+'</span>')+
    kpi('Orders from IP',ipOk?'<span class="pos" style="font-size:16px">&#10003; allowed</span>':(ipBad?'<span class="err" style="font-size:16px">&#10007; blocked</span>':'<span class="mut">?</span>'))+
    kpi('Market',s.market_open?'<span class="pos" style="font-size:16px">OPEN</span>':'<span class="mut" style="font-size:16px">CLOSED</span>')+
    kpi('Last scan','<span style="font-size:15px">'+esc((s.last_scan||'-').slice(11,19)||s.last_scan||'-')+'</span>');
  // Only rebuild the checkboxes when the server state actually changed, and
  // never while a click is in flight — the 3s innerHTML rebuild otherwise
  // snaps the user's selection back and races the POST (scope "not sticking").
  var scopeKey=act.join(',')+'|'+(s.scan_symbols||[]).join(',');
  if(Date.now()>scopeBusyUntil && scopeKey!==lastScopeKey){
    lastScopeKey=scopeKey;
    document.getElementById('scope').innerHTML=(s.scan_symbols||[]).map(function(x){
      return '<label class="pill"><input type="checkbox" data-idx="'+esc(x)+'" '+(act.indexOf(x)>=0?'checked':'')+'> '+esc(x)+'</label>'}).join('');
    document.querySelectorAll('#scope input').forEach(function(cb){
      cb.addEventListener('change',function(){
       var want=Array.from(document.querySelectorAll('#scope input:checked')).map(function(c){return c.dataset.idx});
       if(!want.length){cb.checked=true;toast('At least one index must stay enabled','err');return;}
       scopeBusyUntil=Date.now()+6000;
       postJSON('/api/indices',{indices:want})
        .then(function(j){
          var got=(j.indices||[]).map(String);
          document.querySelectorAll('#scope input').forEach(function(c){
            c.checked=got.indexOf(c.dataset.idx)>=0;});
          toast('Trading scope: '+j.indices.join(', '),'ok');
        })
        .catch(function(e){scopeBusyUntil=0;lastScopeKey='';cb.checked=!cb.checked;toast('Scope failed: '+e.message,'err')});
      });});
  }
  document.getElementById('scopeTable').innerHTML=tbl((s.scan_symbols||[]).map(function(x){
    return {index:x,spot:spots[x],atm:atms[x],contracts:cbi[x]||0,traded:act.indexOf(x)>=0?'yes':'no'};}),
   [['index',function(r){return idxChip(r.index)},true],
    ['spot',function(r){return r.spot==null?'-':r.spot},true],
    ['atm',function(r){return r.atm==null?'-':r.atm},true],
    ['contracts','contracts'],['trades','traded']]);
  document.getElementById('connstat').innerHTML=
    'Client: <b class="kv">'+esc(s.client_id||'not set')+'</b> &nbsp;&middot;&nbsp; Token: '+
    (s.token_set?'<span class="ok">&#10003; set</span>':'<span class="err">&#10007; missing</span>')+
    (s.token_validity?' (till '+esc(String(s.token_validity).slice(0,16))+')':'')+
    ' &nbsp;&middot;&nbsp; IP orders: '+(ipOk?'<span class="ok">&#10003; allowed</span>':(ipBad?'<span class="err">&#10007; blocked</span>':'<span class="mut">unknown</span>'))+
    (s.detected_ip?' <span class="hint">('+esc(s.detected_ip)+')</span>':'');
  var api=s.api_by_category||{};
  var feed=s.feed_connected?('<span class="ok">&#10003; live'+(s.last_feed_packet?' &middot; '+esc(String(s.last_feed_packet).slice(11,19))+'Z':'')+'</span>'):'<span class="warn">&#9675; off</span>';
  // Dhan v2 published rate limits per category (docs: dhanhq.co).
  var LIM={data:['5/sec','100,000/day',100000],quote:['1/sec','',null],
           chain:['1 per 3 sec','10 scrips/8 sec',null],orders:['10/sec','7,000/day',7000]};
  var limRows=Object.keys(LIM).map(function(k){
   var used=Number(api[k]||0),L=LIM[k],cap=L[2];
   var pct=cap?Math.min(100,100*used/cap):0;
   return '<div class="sysrow"><span class="k">'+esc(k)+' <span class="hint">limit '+L[0]+(L[1]?' &middot; '+L[1]:'')+'</span></span>'+
    '<span class="v">'+used.toLocaleString('en-IN')+(cap?' <span class="hint">/ '+cap.toLocaleString('en-IN')+'</span>':'')+
    (cap?'<div class="bar" style="width:130px"><i class="'+(pct>80?'hot':'')+'" style="width:'+pct.toFixed(2)+'%"></i></div>':'')+
    '</span></div>';
  }).join('');
  document.getElementById('sys').innerHTML=
    '<div class="sysrow"><span class="k">Market session</span><span class="v">'+(s.market_open?'<span class="pos">OPEN</span>':'<span class="mut">CLOSED</span>')+'</span></div>'+
    '<div class="sysrow"><span class="k">Quote feed (WebSocket)</span><span class="v">'+feed+'</span></div>'+
    '<div class="sysrow"><span class="k">Engine uptime</span><span class="v">'+fmtUptime(s.uptime_seconds)+'</span></div>'+
    '<div class="sysrow"><span class="k">Scanner errors (last scan)</span><span class="v">'+(s.scanner_errors?'<span class="err">'+s.scanner_errors+'</span>':'<span class="ok">0</span>')+'</span></div>'+
    '<div class="sysrow"><span class="k">API calls today (total)</span><span class="v">'+esc(s.api_calls_today||0)+'</span></div>'+
    limRows+
    '<div class="sysrow"><span class="k">Mode</span><span class="v">'+(s.dry_run?'<span class="warn">DRY-RUN</span>':'<span class="err">LIVE</span>')+'</span></div>';
   document.getElementById('pos').innerHTML=(s.open_positions||[]).map(function(r){
    return '<div class="position-title"><b>'+esc(r.symbol||r.contract)+'</b><span class="badge '+(r.dry_run?'dry':'live')+'">'+(r.dry_run?'DRY RUN':'LIVE')+' · qty '+esc(r.qty)+'</span></div>'+
     '<div class="position-metrics">'+kpi('Entry estimate',num(r.entry_estimate))+kpi('Current premium',num(r.last_price))+
     kpi('Unrealized P&L',rs(r.unrealized_pnl),r.unrealized_pnl==null?'mut':r.unrealized_pnl>=0?'pos':'neg')+
     kpi('Stop loss',num(r.sl))+kpi('Target',num(r.target))+
     kpi('Points above SL',r.last_price==null||r.sl==null?'-':num(r.last_price-r.sl))+
     kpi('Points to target',r.last_price==null||r.target==null?'-':num(r.target-r.last_price))+'</div>'+
     '<p class="hint">Opened '+esc(r.opened_at)+' · Mark cache age: '+(r.mark_cache_age_seconds==null?'unavailable':num(r.mark_cache_age_seconds,1)+'s')+
     ' · Exchange quote age: unavailable</p>';
   }).join('')||'<div class="empty">No open position. Waiting for an eligible signal.</div>';
  var posN=(s.open_positions||[]).length;
  var pc=document.getElementById('posCard');
  if(pc)pc.className='card'+(posN?' live-pos':'');
  var pcnt=document.getElementById('posCount');
  if(pcnt)pcnt.textContent=posN?posN+' live'+(s.dry_run?' · paper':' · real'):'';
  var sigRows=s.latest_signals||[];
  document.getElementById('sigs').innerHTML=sigRows.length?tbl(sigRows,[
    ['signal time',function(r){var t=r.signal_time||'';return t.slice(0,10)+' '+t.slice(11,16)}],
    ['contract',function(r){return (r.is_atm?'<span class="chip atm">ATM</span> ':'')+esc(r.symbol||'')+' ['+(r.type||'')+' '+esc(r.strike)+', exp '+(r.expiry||'')+', sec '+(r.security_id||'')+']'}],
    ['index',function(r){return idxChip(r.index)},true],
    ['dir',function(r){return dirChip(r.direction)},true],
    ['status','signal_status'],['rec','recommendation'],
    ['entry~',function(r){return num(r.reference_entry)},true],
    ['tgt',function(r){return num(r.target)},true],
    ['sl',function(r){return num(r.sl)},true],
    ['remark',function(r){return esc(r.trade_remark||'')}]])
    :'<div class="empty">No order-firing signal right now. The engine trades only a LIVE ATM candidate — historical/replayed signals are listed under Week signals.</div>';
   document.getElementById('events').innerHTML=tbl(s.events,[
     ['time',function(r){return (r.time||'').slice(11,19)}],['outcome','outcome']]);
   // Keep expanded audit details intact across background refreshes.
   var nextAudit=s.signal_audit||[];
   if(JSON.stringify(nextAudit)!==JSON.stringify(auditRows)||!document.getElementById('auditTabs').children.length){
    auditRows=nextAudit;renderAudit();
   }
   document.getElementById('exits').innerHTML=tbl(s.exit_history,[
    ['Exit (IST)',function(r){return esc((r.exit_time||'').replace('T',' ').slice(0,19))}],
    ['Contract','contract'],['Entry',function(r){return num(r.entry)}],
    ['Exit estimate',function(r){return num(r.exit_price)}],
    ['P&L estimate',function(r){var p=r.exit_price==null?null:(r.exit_price-r.entry)*r.lots*r.lot_size;return '<span class="'+(p==null?'mut':p>=0?'pos':'neg')+'">'+rs(p)+'</span>'}],
    ['Trigger / slippage',function(){return '<span class="mut">Not recorded</span>'}]
   ]);
  }catch(e){
   document.getElementById('heartbeat').textContent='connection lost';
   document.getElementById('connectionStatus').innerHTML='<span class="err">Dashboard update failed — displayed values may be stale. '+esc(e.message)+'</span>';
  }
}
async function toggleMode(){
 try{
  var s=await getJSON('/api/state');
  var toLive=s.dry_run;var confirm=null;
  if(toLive){
   confirm=prompt('WARNING: LIVE mode places REAL-MONEY orders on Dhan.\\n\\nType LIVE to confirm:');
   if(confirm===null)return;
  }else{
   if(!confirm('Switch back to DRY-RUN?'))return;
  }
  await postJSON('/api/dry_run',{dry_run:!toLive,confirm:confirm});
  toast(toLive?'LIVE mode enabled — real money':'Back to DRY-RUN',toLive?'warn':'ok');
  refresh();
 }catch(e){toast('Mode switch failed: '+e.message,'err')}
}
function toggleTok(){
 var t=document.getElementById('cToken'),e=document.getElementById('tokEye');
 if(t.type==='password'){t.type='text';e.textContent='hide';}else{t.type='password';e.textContent='show';}
}
async function loadCreds(){
 try{
  var j=await getJSON('/api/credentials');
  var ci=document.getElementById('cClientId'),tk=document.getElementById('cToken');
  if(ci&&!ci.value)ci.value=j.client_id||'';
  if(tk&&!tk.value)tk.value=j.token||'';
 }catch(e){}
}
async function saveCreds(){
 var cid=document.getElementById('cClientId').value.trim();
 var tok=document.getElementById('cToken').value.trim();
 if(!cid&&!tok){toast('Enter a client ID and/or token first','err');return}
 if(!confirm('Save credentials and restart the engine?'))return;
 var btn=document.getElementById('credBtn');btn.disabled=true;btn.textContent='Saving…';
 try{
  var j=await postJSON('/api/credentials',{client_id:cid,token:tok,restart:true});
  if(j.warning)toast(j.warning,'warn');
  if(j.restarting){showRestart();return;}
  toast('Saved (no restart configured)','ok');refresh();
 }catch(e){toast('Failed: '+e.message,'err')}
 finally{btn.disabled=false;btn.textContent='Save & restart'}
}
loadCreds();refresh();setInterval(refresh,3000);
"""


# ---------------------------------------------------------------- week signals
WEEK_BODY = """
<section class="card">
  <h3>Signals this week <span class="hint" id="hdr">loading&hellip;</span></h3>
  <div id="list"><div class="empty">loading...</div></div>
   <div class="hint" style="margin-top:12px">Signal times are candle-close times (IST).
   Each option premium chart is evaluated independently. Source: signal journal (SQLite).</div>
</section>
"""

WEEK_JS = """
async function load(){
 try{
  var s=await getJSON('/api/week');
  document.getElementById('hdr').textContent='week of '+s.week_start+'  ·  '+s.count+' signals';
  if(!s.signals.length){document.getElementById('list').innerHTML='<div class="empty">no signals yet this week</div>';return}
  var h='<table class="t"><thead><tr><th>time (IST)</th><th>index</th><th>contract</th><th>dir</th><th>status</th><th>entry~</th><th>target</th><th>SL</th></tr></thead><tbody>';
  var day='';
  s.signals.forEach(function(r){
   var d=(r.signal_time||'').slice(0,10);
   if(d!==day){day=d;h+='<tr class="dayhead"><td colspan="8">'+esc(d)+'</td></tr>'}
   h+='<tr><td class="num">'+esc((r.signal_time||'').slice(11,16))+'</td>'+
     '<td><span class="chip '+esc(String(r.index||'').toLowerCase())+'">'+esc(r.index)+'</span></td>'+
     '<td>'+esc(r.symbol)+' <span class="chip '+((r.type||'')==='CE'?'ce':'pe')+'">'+esc(r.type)+' '+esc(r.strike)+'</span></td>'+
     '<td>'+esc(r.direction)+'</td><td>'+esc(r.status)+'</td>'+
     '<td class="num">'+num(r.reference_entry)+'</td><td class="num">'+num(r.target)+'</td><td class="num">'+num(r.sl)+'</td></tr>';
  });
  document.getElementById('list').innerHTML=h+'</tbody></table>';
 }catch(e){document.getElementById('list').innerHTML='<span class="err">failed: '+esc(e.message)+'</span>'}
}
load();setInterval(load,10000);
"""


# ------------------------------------------------------------------- settings
SETTINGS_BODY = """
<section class="card">
  <h3>Settings editor <span class="hint">whitelisted fields only</span></h3>
  <div id="cfg"><div class="empty">loading...</div></div>
  <button class="btn btn-primary" onclick="save()" style="margin-top:8px">Save changes</button>
  <span id="msg" class="msg"></span>
  <div class="hint" style="margin-top:12px">Changes apply immediately (next scan) and persist across
  restarts in <b>config/dashboard_overrides.yaml</b>. Non-editable settings live in
  <b>config/settings.yaml</b>.</div>
</section>
"""

SETTINGS_JS = """
var LABELS={'':'Scanner / session','strategy':'Strategy (Nifty/Sensex Flip 2026)','execution':'Execution'};
async function load(){
 try{
  var s=await getJSON('/api/settings');
  var ed=s.editable_settings||{};
  var h='';
  for(const group of Object.keys(ed)){
   var vals=ed[group]||{};if(!Object.keys(vals).length)continue;
   h+='<h3 style="margin:18px 0 8px;font-size:12px;letter-spacing:.9px;text-transform:uppercase;color:var(--muted)">'+esc(LABELS[group]||group)+'</h3>';
   h+='<table class="t"><tbody>';
   for(const [k,v] of Object.entries(vals)){
    var attrs=' data-group="'+esc(group)+'" data-key="'+esc(k)+'"';var inp;
    if(typeof v==='boolean')inp='<input type="checkbox"'+attrs+(v?' checked':'')+' style="width:auto">';
    else if(typeof v==='number')inp='<input type="number"'+attrs+' value="'+v+'" step="any">';
    else inp='<input type="text"'+attrs+' value="'+esc(v)+'">';
    h+='<tr><td class="kv" style="width:45%">'+esc(k)+'</td><td>'+inp+'</td></tr>';}
   h+='</tbody></table>';}
  document.getElementById('cfg').innerHTML=h;
 }catch(e){document.getElementById('cfg').innerHTML='<span class="err">failed to load: '+esc(e.message)+'</span>'}
}
async function save(){
 var settings={};
 document.querySelectorAll('#cfg input[data-key]').forEach(function(inp){
  var group=inp.dataset.group,key=inp.dataset.key,v;
  if(inp.type==='checkbox')v=inp.checked;
  else if(inp.type==='number'){v=parseFloat(inp.value);if(isNaN(v))return;}
  else v=inp.value;
  (settings[group]=settings[group]||{})[key]=v;
 });
 try{
  var r=await postJSON('/api/settings',{settings:settings});
  toast('Saved '+(r.applied||[]).length+' field(s)','ok');
  load();
 }catch(e){toast('FAILED: '+e.message,'err')}
}
load();
"""


# ------------------------------------------------------------------ inspector
INSPECT_BODY = """
<section class="card">
   <h3>Indicator inspector <span class="hint">compare with your Dhan 3-minute chart</span></h3>
  <div style="display:flex;gap:14px;flex-wrap:wrap;align-items:end;margin-bottom:14px">
    <div class="field" style="margin:0"><label>Contract</label>
      <select id="ckey" style="width:340px"></select></div>
    <div class="field" style="margin:0"><label>Date (IST)</label>
      <input type="date" id="cdate" style="width:160px"></div>
    <button class="btn btn-primary" onclick="load()">Load bars</button>
    <span id="imsg" class="msg"></span>
  </div>
  <div id="imeta" class="hint" style="margin-bottom:10px"></div>
  <div id="itbl"><div class="empty">pick a contract and date, then Load bars</div></div>
  <div class="hint" style="margin-top:12px">
     Times are bar <b>start</b> in IST. A 09:18 candle confirms at 09:21.
    Indicator values are recomputed from the same archived candles + code path the live scanner
    uses. <span class="ok">&#10003;</span> = filter passed, <span class="err">&#10007;</span> = failed,
    &ndash; = filter inactive. Gold row = signal fired; cyan edge = SuperTrend flipped this bar.
  </div>
</section>
"""

INSPECT_JS = """
function yn(v){return v===true?'<span class="ok">&#10003;</span>':(v===false?'<span class="err">&#10007;</span>':'<span class="mut">&ndash;</span>')}
async function loadContracts(){
 try{
  var j=await getJSON('/api/contracts');
  var sel=document.getElementById('ckey'),byIdx={};
  (j.contracts||[]).forEach(function(c){(byIdx[c.index]=byIdx[c.index]||[]).push(c)});
  var h='';
  Object.keys(byIdx).sort().forEach(function(ix){
   h+='<optgroup label="'+esc(ix)+'">';
   byIdx[ix].forEach(function(c){
    h+='<option value="'+esc(c.key)+'">'+esc(c.symbol)+' &mdash; '+esc(c.type)+' '+esc(c.strike)+'</option>'});
   h+='</optgroup>'});
  sel.innerHTML=h||'<option value="">(no contracts discovered yet)</option>';
 }catch(e){document.getElementById('imsg').textContent='contracts failed: '+e.message}
}
async function load(){
 var key=document.getElementById('ckey').value;
 var date=document.getElementById('cdate').value;
 var msg=document.getElementById('imsg');msg.textContent='';
 if(!key){msg.textContent='no contract selected';return}
 try{
  var r=await fetch('/api/inspect?key='+encodeURIComponent(key)+'&date='+encodeURIComponent(date));
  var j=await r.json();
  if(!j.ok){msg.innerHTML='<span class="err">'+esc(j.error||('HTTP '+r.status))+'</span>';
   document.getElementById('itbl').innerHTML='';return}
  var cf=j.config,ct=j.contract;
  document.getElementById('imeta').innerHTML=
   '<b class="kv">'+esc(ct.symbol)+'</b> ['+esc(ct.type)+' '+esc(ct.strike)+', exp '+esc(ct.expiry)+
   ', sec '+esc(ct.security_id)+', lot '+esc(ct.lot_size)+'] &nbsp;&middot;&nbsp; '+
   'SuperTrend('+esc(cf.factor)+','+esc(cf.atr_period)+') &middot; EMA'+esc(cf.ema50_length)+'/'+esc(cf.ema200_length)+
   ' &middot; filters: E200 '+(cf.use_ema200_filter?'&#10003;':'&ndash;')+
   ' VWAP '+(cf.use_vwap_at_flip?'&#10003;':'&ndash;')+
   ' STpx '+(cf.use_st_proximity_filter?'&#10003; '+esc(cf.st_proximity_atr_mult)+'&times;ATR':'&ndash')+
   ' &middot; skip first '+esc(cf.skip_first_n)+' bar(s) &middot; extended '+esc(cf.extend_candles)+' bars'+
   ' &middot; '+j.bars.length+' bars';
  var h='<table class="t"><thead><tr><th>bar</th><th>O</th><th>H</th><th>L</th><th>C</th><th>Vol</th>'+
   '<th>EMA50</th><th>EMA200</th><th>VWAP</th><th>ATR</th><th>ST</th><th>dir</th><th>flip</th>'+
   '<th>&gt;E50</th><th>&gt;VWAP</th><th>&gt;E200</th><th>STpx</th><th>verdict</th></tr></thead><tbody>';
  j.bars.forEach(function(b){
   var cls=b.signal?' style="background:rgba(255,179,71,.14)"':(b.flip?' style="box-shadow:inset 3px 0 0 var(--accent2)"':'');
   h+='<tr'+cls+'><td class="num">'+esc(b.t)+'</td>'+
    '<td class="num">'+num(b.o)+'</td><td class="num">'+num(b.h)+'</td><td class="num">'+num(b.l)+'</td><td class="num"><b>'+num(b.c)+'</b></td>'+
    '<td class="num">'+esc(b.v)+'</td>'+
    '<td class="num">'+num(b.ema50)+'</td><td class="num">'+num(b.ema200)+'</td><td class="num">'+num(b.vwap)+'</td>'+
    '<td class="num">'+num(b.atr)+'</td><td class="num">'+num(b.st)+'</td>'+
    '<td>'+(b.dir===1?'<span class="ok">&#9650;</span>':(b.dir===-1?'<span class="err">&#9660;</span>':'&ndash;'))+'</td>'+
    '<td>'+(b.flip?'<span class="chip nifty">FLIP</span>':'')+'</td>'+
    '<td>'+yn(b.e50)+'</td><td>'+yn(b.vwapok)+'</td><td>'+yn(b.e200)+'</td><td>'+yn(b.stpx)+'</td>'+
    '<td>'+(b.signal?'<span class="chip sensex">'+esc(b.signal)+'</span>':(b.reject?'<span class="hint">'+esc(b.reject)+'</span>':''))+'</td></tr>'});
  document.getElementById('itbl').innerHTML=h+'</tbody></table>';
 }catch(e){msg.innerHTML='<span class="err">'+esc(e.message)+'</span>'}
}
(function(){
 var d=new Date();d.setMinutes(d.getMinutes()-d.getTimezoneOffset());
 document.getElementById('cdate').value=d.toISOString().slice(0,10);
 loadContracts();
})();
"""


# -------------------------------------------------------------------- server
class _Handler(BaseHTTPRequestHandler):
    executor = None

    def _host_ok(self):
        # DNS-rebinding guard: only serve requests that name localhost.
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def do_GET(self):
        if not self._host_ok():
            self.send_error(403, "Host header must be localhost")
            return
        if self.path == "/":
            self._send(
                200,
                "text/html; charset=utf-8",
                _shell(
                    "DhanFlip — Overview",
                    "home",
                    '<span id="mode" class="badge"></span>'
                    '<button id="modeBtn" class="btn btn-sm" onclick="toggleMode()"></button>',
                    PAGE_BODY,
                    PAGE_JS,
                ).encode(),
            )
        elif self.path == "/settings":
            self._send(
                200,
                "text/html; charset=utf-8",
                _shell(
                    "DhanFlip — Settings", "settings", "", SETTINGS_BODY, SETTINGS_JS
                ).encode(),
            )
        elif self.path == "/week":
            self._send(
                200,
                "text/html; charset=utf-8",
                _shell(
                    "DhanFlip — Week Signals", "week", "", WEEK_BODY, WEEK_JS
                ).encode(),
            )
        elif self.path == "/inspect":
            self._send(
                200,
                "text/html; charset=utf-8",
                _shell(
                    "DhanFlip — Inspector", "inspect", "", INSPECT_BODY, INSPECT_JS
                ).encode(),
            )
        elif self.path == "/api/contracts":
            try:
                self._reply(
                    200, {"ok": True, "contracts": self.executor.monitored_contracts()}
                )
            except Exception as e:
                self._reply(500, {"ok": False, "error": str(e)[:200]})
        elif self.path.startswith("/api/inspect"):
            from urllib.parse import parse_qs, urlparse

            q = parse_qs(urlparse(self.path).query)
            key = (q.get("key") or [""])[0]
            day = (q.get("date") or [""])[0] or None
            try:
                self._reply(
                    200, {"ok": True, **self.executor.inspect_contract(key, day)}
                )
            except Exception as e:
                self._reply(400, {"ok": False, "error": str(e)[:200]})
        elif self.path == "/api/week":
            try:
                from datetime import datetime, timedelta

                from .bars import IST

                now = datetime.now(IST)
                monday = (now - timedelta(days=now.weekday())).date().isoformat()
                sigs = self.executor.week_signals()
                self._send(
                    200,
                    "application/json",
                    json.dumps(
                        {"week_start": monday, "count": len(sigs), "signals": sigs}
                    ).encode(),
                )
            except Exception as e:
                self._send(
                    500,
                    "application/json",
                    json.dumps({"error": str(e)[:200]}).encode(),
                )
        elif self.path == "/api/settings":
            try:
                body = json.dumps(self.executor.settings_snapshot()).encode()
                self._send(200, "application/json", body)
            except Exception as e:
                self._send(
                    500,
                    "application/json",
                    json.dumps({"error": str(e)[:200]}).encode(),
                )
        elif self.path == "/api/credentials":
            # Explicit fetch for the dashboard form (Host-guarded like everything
            # else). Separate from /api/state so the token is never included in
            # the 3-second polling response.
            try:
                from .config import secrets

                client, token = secrets()
                self._reply(
                    200, {"ok": True, "client_id": client or "", "token": token or ""}
                )
            except Exception as e:
                self._send(
                    500,
                    "application/json",
                    json.dumps({"error": str(e)[:200]}).encode(),
                )
        elif self.path == "/api/state":
            try:
                body = json.dumps(self.executor.dashboard_state()).encode()
                self._send(200, "application/json", body)
            except Exception as e:
                self._send(
                    500,
                    "application/json",
                    json.dumps({"error": str(e)[:200]}).encode(),
                )
        else:
            self.send_error(404)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _reply(self, code, obj):
        self._send(code, "application/json", json.dumps(obj).encode())

    def do_POST(self):
        # Write paths: trading scope, settings edits, dry-run toggle, credentials.
        # Server is bound to 127.0.0.1 + Host check: this PC only.
        if not self._host_ok():
            self.send_error(403, "Host header must be localhost")
            return
        if self.path not in (
            "/api/indices",
            "/api/settings",
            "/api/dry_run",
            "/api/credentials",
        ):
            self.send_error(404)
            return
        try:
            data = self._read_json()
        except ValueError:
            self._reply(400, {"ok": False, "error": "invalid JSON"})
            return
        try:
            if self.path == "/api/indices":
                self.executor._event(
                    "INFO", "scope POST raw: " + json.dumps(data.get("indices"))
                )
                self._reply(
                    200,
                    {
                        "ok": True,
                        "indices": self.executor.set_trading_indices(
                            data.get("indices") or []
                        ),
                    },
                )
            elif self.path == "/api/settings":
                applied = self.executor.apply_dashboard_edits(
                    data.get("settings") or {}
                )
                self._reply(200, {"ok": True, "applied": applied})
            elif self.path == "/api/dry_run":
                self._reply(
                    200,
                    {
                        "ok": True,
                        "dry_run": self.executor.set_dry_run(
                            bool(data.get("dry_run")), data.get("confirm")
                        ),
                    },
                )
            elif self.path == "/api/credentials":
                result = self.executor.save_credentials(
                    client_id=data.get("client_id"),
                    token=data.get("token"),
                    validate=bool(data.get("validate", True)),
                    restart=bool(data.get("restart", True)),
                )
                self._reply(200, {"ok": True, **result})
        except Exception as e:
            self._reply(400, {"ok": False, "error": str(e)[:300]})

    def _send(self, code, ctype, body):
        # Clients (the dashboard's 3s poller) routinely cancel in-flight
        # requests on refresh/navigation — a vanished socket is normal here,
        # not an error. Swallow it so the console stays clean.
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def log_message(self, *args):
        pass


class Dashboard:
    """Binds 127.0.0.1 only — never reachable from the network."""

    def __init__(self, executor, port=8767):
        self.executor = executor
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self.httpd.daemon_threads = True
        _Handler.executor = executor
        self.port = self.httpd.server_address[1]
        self._thread = None

    def start(self):
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True, name="DhanFlipDashboard"
        )
        self._thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# Kept importable for tests that referenced the old module-level page names.
PAGE = _shell("DhanFlip — Overview", "home", "", PAGE_BODY, PAGE_JS)
WEEK_PAGE = _shell("DhanFlip — Week Signals", "week", "", WEEK_BODY, WEEK_JS)
SETTINGS_PAGE = _shell(
    "DhanFlip — Settings", "settings", "", SETTINGS_BODY, SETTINGS_JS
)
