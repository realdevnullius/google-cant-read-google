# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""Extension-free Universal Web App for google-cant-read-google (v2).

Works in every stock browser (Edge, Chrome, Chromium, Opera, Firefox, Safari, Android, iOS)
with zero browser extensions, combining all extraction modes:
  - Local Real Browser (--attach-browser): Attaches over local CDP to installed Microsoft Edge / Chrome (contexts[0] persistent cookies).
  - Option A (Public Cloud): Headless extraction via RESIDENTIAL_PROXY_URL or PLAYWRIGHT_CDP_URL.
  - Option B ($0.00 Self-Hosted Residential): Direct extraction via home IP + Cloudflare Tunnel / Tailscale Funnel (async job polling prevents 100s HTTP 524 timeouts).
  - Option C ($0.00 Universal Browser Smart-Paste & .mhtml/.html Import): Hop-1 shmd collapses pasted links into head cards (<1s);
    converts pasted HTML or saved .md/.mhtml/.html files + unwraps google.*/goto?url=CAES... citations -> .md + .zip download / mobile share.
  - Option D ($0.00 Zero-CAPTCHA In-Tab F12 Console / Snippet / Bookmarklet & www.google.com Batch Modal).
"""
import argparse, asyncio, base64, hashlib, hmac, http.server, inspect, json, os, re, secrets, shutil, sys, tempfile, threading, time, urllib.parse
import extract_shares as core

JOB_ID_RE = re.compile(r"^[a-f0-9]{24}$")
MAX_BODY_BYTES = 20 * 1024 * 1024
JOB_TTL_SEC = 1800
MAX_JOBS = 25
MAX_ASYNC_TASKS = 40

EXPORT_ROOT = os.path.realpath(tempfile.mkdtemp(prefix="gcrg_web_exports_"))


def _fallback_auth_store_path() -> str:
    fb_dir = os.path.join(tempfile.gettempdir(), "gcrg_data")
    os.makedirs(fb_dir, mode=0o700, exist_ok=True)
    return os.path.join(fb_dir, ".gcrg_auth_v1.json")


def _resolve_auth_store_path(base_dir: str | None = None, env_data_dir: str | None = None) -> str:
    data_dir = (env_data_dir if env_data_dir is not None else os.environ.get("GCRG_DATA_DIR", "")).strip()
    if data_dir:
        try:
            os.makedirs(data_dir, mode=0o700, exist_ok=True)
            if os.access(data_dir, os.W_OK):
                return os.path.join(data_dir, ".gcrg_auth_v1.json")
        except OSError:
            pass
    here = base_dir if base_dir is not None else os.path.dirname(os.path.abspath(__file__))
    cand = os.path.join(here, ".gcrg_auth_v1.json")
    if os.path.isfile(cand) and os.access(cand, os.R_OK):
        return cand
    if os.path.isdir(here) and os.access(here, os.W_OK):
        return cand
    return _fallback_auth_store_path()


AUTH_STORE_PATH = _resolve_auth_store_path()
SESSION_SECRET = secrets.token_bytes(32)
TOKEN_TTL_SEC = 12 * 3600

_LOCK = threading.Lock()
_HEADED_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_ASYNC_TASKS: dict[str, dict] = {}
_LOCAL_NO_AUTH = False
_ALLOW_HEADED = False
_DEFAULT_HEADED = False
_DEFAULT_ATTACH_BROWSER = False
_CDP_PORT = 9222


def _detect_mode() -> dict:
    cdp = (os.environ.get("PLAYWRIGHT_CDP_URL") or "").strip()
    prx = (os.environ.get("RESIDENTIAL_PROXY_URL") or "").strip()
    if cdp:
        return {"code": "option_a_cdp", "label": "Option A: Cloud Remote Browser (CDP)", "endpoint": core.redact_url(cdp)}
    if prx:
        return {"code": "option_a_proxy", "label": "Option A: Cloud + Residential Proxy (aimode-only)", "endpoint": core.redact_url(prx)}
    if _DEFAULT_ATTACH_BROWSER:
        return {"code": "local_attach_cdp", "label": f"Local Real Edge/Chrome CDP (127.0.0.1:{_CDP_PORT})", "endpoint": f"http://127.0.0.1:{_CDP_PORT}"}
    return {"code": "option_b_or_paste", "label": "Option B: Direct Residential IP + Option C/D ($0.00)", "endpoint": "direct"}


def _env_passcode() -> str:
    return (os.environ.get("WEB_ACCESS_PASSCODE") or "").strip()


def _load_claimed_auth() -> dict | None:
    if not os.path.isfile(AUTH_STORE_PATH):
        return None
    try:
        with open(AUTH_STORE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("salt") and d.get("hash"):
            return d
    except Exception:
        pass
    return None


def _auth_state() -> str:
    if _LOCAL_NO_AUTH:
        return "local_no_auth"
    if _env_passcode():
        return "configured_env"
    if _load_claimed_auth():
        return "claimed_file"
    return "needs_claim"


def _hash_passcode(passcode: str, salt_hex: str) -> str:
    dk = hashlib.scrypt(passcode.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=16384, r=8, p=1, dklen=32)
    return dk.hex()


def _verify_passcode(candidate: str) -> bool:
    if not candidate:
        return False
    env_pw = _env_passcode()
    if env_pw:
        return hmac.compare_digest(candidate.encode("utf-8"), env_pw.encode("utf-8"))
    claimed = _load_claimed_auth()
    if not claimed:
        return False
    cand_hash = _hash_passcode(candidate, claimed["salt"])
    return hmac.compare_digest(cand_hash, claimed["hash"])


def _claim_passcode(new_pw: str) -> bool:
    global AUTH_STORE_PATH
    with _LOCK:
        if _env_passcode() or _load_claimed_auth():
            return False
        salt_hex = secrets.token_hex(16)
        payload = {"version": 1, "salt": salt_hex, "hash": _hash_passcode(new_pw, salt_hex), "claimed_at": int(time.time())}
        try:
            fd = os.open(AUTH_STORE_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        except OSError:
            AUTH_STORE_PATH = _fallback_auth_store_path()
            fd = os.open(AUTH_STORE_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        return True


def _issue_token() -> str:
    exp = str(int(time.time()) + TOKEN_TTL_SEC)
    nonce = secrets.token_hex(12)
    msg = f"{exp}.{nonce}".encode("ascii")
    sig = hmac.new(SESSION_SECRET, msg, hashlib.sha256).hexdigest()
    return f"{exp}.{nonce}.{sig}"


def _verify_token(auth_header: str) -> bool:
    if _LOCAL_NO_AUTH:
        return True
    if not auth_header or not auth_header.startswith("Bearer "):
        return False
    tok = auth_header[7:].strip()
    parts = tok.split(".")
    if len(parts) != 3 or not parts[0].isdigit():
        return False
    if int(parts[0]) < int(time.time()):
        return False
    expected = hmac.new(SESSION_SECRET, f"{parts[0]}.{parts[1]}".encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(parts[2], expected)


def _prune_jobs_locked() -> None:
    now = time.time()
    expired = [jid for jid, j in _JOBS.items() if now - j["created"] > JOB_TTL_SEC]
    for jid in expired:
        info = _JOBS.pop(jid, None)
        if info and os.path.isdir(info["dir"]):
            shutil.rmtree(info["dir"], ignore_errors=True)
    while len(_JOBS) > MAX_JOBS:
        oldest = min(_JOBS, key=lambda k: _JOBS[k]["created"])
        info = _JOBS.pop(oldest, None)
        if info and os.path.isdir(info["dir"]):
            shutil.rmtree(info["dir"], ignore_errors=True)

    expired_tasks = [tid for tid, t in _ASYNC_TASKS.items() if now - t["created"] > JOB_TTL_SEC]
    for tid in expired_tasks:
        _ASYNC_TASKS.pop(tid, None)
    while len(_ASYNC_TASKS) > MAX_ASYNC_TASKS:
        done_ids = [tid for tid, t in _ASYNC_TASKS.items() if t["status"] != "running"]
        pool = done_ids or list(_ASYNC_TASKS.keys())
        oldest_t = min(pool, key=lambda k: _ASYNC_TASKS[k]["created"])
        _ASYNC_TASKS.pop(oldest_t, None)


def _register_bundle(res: dict) -> dict:
    jid = secrets.token_hex(12)
    with open(res["combined_path"], "r", encoding="utf-8") as f:
        combined_text = f.read()
    with _LOCK:
        _JOBS[jid] = {
            "created": time.time(),
            "dir": os.path.dirname(res["combined_path"]),
            "md_path": res["combined_path"],
            "md_name": res["combined_name"],
            "zip_path": res["zip_path"],
            "zip_name": res["zip_name"],
        }
        _prune_jobs_locked()
    out = {
        "job_id": jid,
        "md_name": res["combined_name"],
        "zip_name": res["zip_name"],
        "unwrapped_goto_count": res.get("unwrapped_goto_count", 0),
        "dead_count": res.get("dead_count", 0),
        "captcha_threads": res.get("captcha_threads", []),
        "live_threads": res.get("live_threads", res.get("total_threads", 0)),
        "clean_count": res.get("clean_count", 0),
        "total_threads": res.get("total_threads", 0),
        "all_captcha_blocked": bool(res.get("all_captcha_blocked", False)),
        "hop1_blocked_count": int(res.get("hop1_blocked_count", 0)),
        "preview_markdown": combined_text,
    }
    if res.get("captcha_threads"):
        if "metas" in res and "groups" in res:
            out["metas"] = res["metas"]
            out["groups"] = res["groups"]
        if "clean_thread_markdowns" in res:
            out["clean_thread_markdowns"] = res["clean_thread_markdowns"]
    return out


def _new_job_dir() -> str:
    d = os.path.realpath(tempfile.mkdtemp(prefix="job_", dir=EXPORT_ROOT))
    if not d.startswith(EXPORT_ROOT + os.sep):
        raise RuntimeError("Invalid export directory")
    return d


def _invoke_core_batch(
    raw_text: str,
    job_dir: str,
    force: bool,
    use_headed: bool,
    use_attach: bool,
    status_cb=None,
) -> dict | None:
    fn = core.run_batch_to_dir
    kw: dict = {"force_every_link": force, "headed": use_headed}
    try:
        sig_target = fn.side_effect if callable(getattr(fn, "side_effect", None)) else fn
        params = inspect.signature(sig_target).parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except Exception:
        params, has_varkw = {}, False
    if has_varkw or "attach_browser" in params:
        kw["attach_browser"] = use_attach
    if has_varkw or "cdp_port" in params:
        kw["cdp_port"] = _CDP_PORT
    if status_cb is not None and (has_varkw or "status_cb" in params):
        kw["status_cb"] = status_cb

    if use_headed or use_attach:
        with _HEADED_LOCK:
            return asyncio.run(fn(raw_text, job_dir, **kw))
    return asyncio.run(fn(raw_text, job_dir, **kw))


def _start_async_extract_task(raw_text: str, force: bool, use_headed: bool, use_attach: bool) -> str:
    tid = secrets.token_hex(12)
    with _LOCK:
        _prune_jobs_locked()
        _ASYNC_TASKS[tid] = {
            "created": time.time(),
            "status": "running",
            "phase": "starting",
            "message": "Starting Hop-1 link inspection...",
            "waiting_human_action": False,
            "result": None,
            "error": None,
            "http_code": 200,
        }

    def _status_cb(phase: str, message: str) -> None:
        with _LOCK:
            t = _ASYNC_TASKS.get(tid)
            if t is not None:
                t["phase"] = phase
                t["message"] = message
                t["waiting_human_action"] = phase == "waiting_human_action"

    def _worker() -> None:
        job_dir = _new_job_dir()
        try:
            res = _invoke_core_batch(raw_text, job_dir, force, use_headed, use_attach, status_cb=_status_cb)
            if not res:
                shutil.rmtree(job_dir, ignore_errors=True)
                with _LOCK:
                    t = _ASYNC_TASKS.get(tid)
                    if t is not None:
                        t["status"] = "error"
                        t["http_code"] = 400
                        t["error"] = "No valid share.google/aimode or gemini.google.com/share links found."
                return
            out = _register_bundle(res)
            if res.get("captcha_threads") and "metas" not in out:
                metas, groups = core.inspect_and_group_links(raw_text, force_every_link=force)
                out["metas"] = metas
                out["groups"] = groups
            with _LOCK:
                t = _ASYNC_TASKS.get(tid)
                if t is not None:
                    t["status"] = "done"
                    t["phase"] = "done"
                    t["waiting_human_action"] = False
                    t["result"] = out
                    t["http_code"] = 200
        except (RuntimeError, ValueError) as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            with _LOCK:
                t = _ASYNC_TASKS.get(tid)
                if t is not None:
                    t["status"] = "error"
                    t["waiting_human_action"] = False
                    t["http_code"] = 503 if isinstance(exc, RuntimeError) else 400
                    t["error"] = str(exc)
        except Exception as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            with _LOCK:
                t = _ASYNC_TASKS.get(tid)
                if t is not None:
                    t["status"] = "error"
                    t["waiting_human_action"] = False
                    t["http_code"] = 500
                    t["error"] = f"Extraction error: {exc}"

    threading.Thread(target=_worker, daemon=True).start()
    return tid


INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>google-cant-read-google v2 | Universal Share Extractor</title>
<style>
:root{--bg:#0b1120;--panel:#111827;--border:#1f2937;--txt:#f3f4f6;--muted:#9ca3af;--acc:#10b981;--acc-fg:#052e16;--warn:#f59e0b;--err:#ef4444}
*{box-sizing:border-box}
body{margin:0;min-height:100dvh;background:var(--bg);color:var(--txt);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:20px 16px 48px}
header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;border-bottom:1px solid var(--border);padding-bottom:14px;margin-bottom:18px}
h1{font-size:19px;margin:0;letter-spacing:-.01em}
.badge{font-size:12px;padding:4px 10px;border:1px solid #065f46;background:#064e3b;color:#a7f3d0;border-radius:4px;font-family:ui-monospace,monospace}
.card{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:16px;margin-bottom:16px}
label{display:block;font-weight:600;margin-bottom:6px;font-size:14px}
textarea,input[type=password],input[type=text]{width:100%;background:#030712;color:var(--txt);border:1px solid #374151;border-radius:6px;padding:10px 12px;font-size:15px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
textarea:focus,input:focus{outline:2px solid var(--acc);border-color:transparent}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-top:12px}
button,.btn{appearance:none;border:1px solid #374151;background:#1f2937;color:var(--txt);padding:9px 14px;border-radius:6px;font-size:13.5px;font-weight:600;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:6px}
button.primary,.btn.primary{background:var(--acc);color:var(--acc-fg);border-color:var(--acc)}
button:disabled{opacity:.5;cursor:not-allowed}
.hint{color:var(--muted);font-size:13px;margin:6px 0 0}
.status{margin-top:10px;font-size:13px;color:#cbd5e1;white-space:pre-wrap}
.status.err{color:#fca5a5}
.status.warn{color:#fcd34d}
.pills{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.pill{font-size:12px;padding:3px 8px;border-radius:4px;border:1px solid #374151;background:#030712;color:var(--muted);font-family:ui-monospace,monospace}
.pill.hit{border-color:#059669;background:#064e3b;color:#d1fae5}
.pill.dead{border-color:#dc2626;background:#450a0a;color:#fecaca}
.paste-zone{margin-top:8px;min-height:86px}
.hidden{display:none!important}
pre.preview{max-height:320px;overflow:auto;background:#030712;border:1px solid #1f2937;padding:12px;border-radius:6px;font-size:12.5px;white-space:pre-wrap;word-break:break-word}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>google-cant-read-google <span style="font-size:13px;color:var(--acc);font-family:ui-monospace,monospace">v2</span></h1>
      <div class="hint">Extension-free batch extractor for <code>share.google/aimode</code> &amp; <code>gemini.google.com/share</code> (<code>g.co/gemini/share</code>)</div>
    </div>
    <div id="modeBadge" class="badge">Checking server mode...</div>
  </header>

  <section id="authCard" class="card hidden">
    <h2 id="authTitle" style="margin:0 0 8px;font-size:16px">Unlock Extractor</h2>
    <p id="authDesc" class="hint" style="margin-bottom:12px"></p>
    <form id="authForm">
      <input id="authInput" type="password" autocomplete="current-password" placeholder="Enter server passcode (min 8 chars)" required minlength="8">
      <div class="row">
        <button id="authBtn" type="submit" class="primary">Unlock</button>
      </div>
      <div id="authMsg" class="status err"></div>
    </form>
  </section>

  <main id="appMain" class="hidden">
    <section class="card">
      <label for="linksBox">1. Paste Google AI Mode or Gemini Share Links (or raw WhatsApp / Telegram dump)</label>
      <textarea id="linksBox" rows="5" placeholder="https://share.google/aimode/... or https://gemini.google.com/share/... or https://g.co/gemini/share/..."></textarea>
      <div class="row">
        <button id="btnAuto" type="button" class="primary">Auto Extract Batch</button>
        <button id="btnInspect" type="button">Option C: $0.00 Browser Smart-Paste / File Mode</button>
        <label style="display:inline-flex;align-items:center;gap:6px;margin:0;font-weight:400;font-size:13px;color:var(--muted)">
          <input id="chkForce" type="checkbox"> Separate every link (skip smstidx grouping)
        </label>
        <label id="attachWrap" class="hidden" style="display:inline-flex;align-items:center;gap:6px;margin:0;font-weight:400;font-size:13px;color:#a7f3d0">
          <input id="chkAttach" type="checkbox"> Real Edge/Chrome CDP (persistent cookies, recommended)
        </label>
        <label id="headedWrap" class="hidden" style="display:inline-flex;align-items:center;gap:6px;margin:0;font-weight:400;font-size:13px;color:var(--muted)">
          <input id="chkHeaded" type="checkbox"> Visible Playwright window (--headed)
        </label>
      </div>
      <div id="mainStatus" class="status"></div>
    </section>

    <section class="card">
      <label>Option D: $0.00 Zero-CAPTCHA In-Tab F12 Console / DevTools Snippet / Bookmarklet &amp; Same-Origin Batch Modal</label>
      <p class="hint">Run Option D inside an open <code>share.google/aimode</code> or <code>gemini.google.com/share</code> tab to auto-scroll &amp; download its <code>.md</code> — <b>or</b> run it on <code>https://www.google.com</code> (or <code>google.nl</code>) to open the <b>Same-Origin Multi-Link Batch Modal</b> using your live browser cookies:</p>
      <div class="row">
        <button id="btnCopyF12" type="button" class="primary">Copy F12 Console / DevTools Snippet Script</button>
        <a id="bookmarkletAnchor" class="btn" href="#">Drag to Bookmarks Bar: AI Mode &rarr; .MD</a>
        <button id="btnCopyBm" type="button">Copy Bookmarklet URL</button>
      </div>
      <div id="optDStatus" class="hint" style="margin-top:8px">Tip: Save once in Edge/Chrome DevTools (<code>F12</code> &rarr; <b>Sources</b> &rarr; <b>Snippets</b> &rarr; <b>+ New snippet</b>) and run anytime with <code>Ctrl+Enter</code> — no size limits and no repeat <code>allow pasting</code> prompt.</div>
    </section>

    <section id="smartPasteSection" class="card hidden">
      <h2 style="margin:0 0 6px;font-size:16px">2. Option C: Smart-Paste or Load .md / .mhtml / .html Head Threads ($0.00, Zero Extensions)</h2>
      <p class="hint" style="margin-bottom:14px">Hop-1 <code>shmd</code> collapsed your links into cumulative head cards below. Clean threads from partial runs are pre-filled automatically. For any remaining thread: open its head link and either press <b>Select All &rarr; Copy</b> (<code>Ctrl+A</code>, <code>Ctrl+C</code>) and paste below, or click <b>Load .md / .mhtml / .html File</b>.</p>
      <div id="threadCards"></div>
      <div class="row">
        <button id="btnFinalize" type="button" class="primary">Build Topic .md + .zip &amp; Unwrap /goto Citations</button>
      </div>
    </section>

    <section id="resultSection" class="card hidden">
      <h2 style="margin:0 0 6px;font-size:16px">Export Ready</h2>
      <div id="resultSummary" class="hint" style="margin-bottom:12px"></div>
      <div class="row">
        <button id="btnDlZip" type="button" class="primary">Download .zip Bundle</button>
        <button id="btnDlMd" type="button">Download Combined .md</button>
        <button id="btnShare" type="button" class="hidden">Share / Save File (Mobile)</button>
        <button id="btnCopyMd" type="button">Copy Combined Markdown</button>
      </div>
      <pre id="mdPreview" class="preview"></pre>
    </section>
  </main>
</div>

<script>
(() => {
  let authToken = "";
  let currentGroups = [];
  let currentMetas = [];
  let currentResult = null;
  let f12ScriptText = "";
  let bookmarkletUriText = "";
  const threadMdStore = {};

  const $ = id => document.getElementById(id);
  function authHeaders(extra) {
    const h = Object.assign({}, extra || {});
    if (authToken) h["Authorization"] = "Bearer " + authToken;
    return h;
  }

  async function safeJsonFetch(url, opts) {
    const resp = await fetch(url, opts);
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = { error: "Server returned HTTP " + resp.status + " (non-JSON response)." };
    }
    return { resp, data };
  }

  function isGoogleHost(host) {
    return /^(?:www\.)?google\.(?:com|[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})$/i.test(String(host || ""));
  }

  function decodeHtmlEntities(str) {
    if (!str) return "";
    return String(str).replace(/&(?:#x([0-9a-fA-F]+)|#(\d+)|(quot|apos|amp|lt|gt));/gi, (m, hex, dec, named) => {
      if (hex) { const cp = parseInt(hex, 16); return cp > 0 ? String.fromCodePoint(cp) : m; }
      if (dec) { const cp = parseInt(dec, 10); return cp > 0 ? String.fromCodePoint(cp) : m; }
      const low = String(named || "").toLowerCase();
      if (low === "quot") return '"';
      if (low === "apos") return "'";
      if (low === "lt") return "<";
      if (low === "gt") return ">";
      if (low === "amp") return "&";
      return m;
    });
  }

  async function copyTextSafe(txt) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(txt);
        return;
      }
    } catch {}
    const ta = document.createElement("textarea");
    ta.value = txt;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }

  function makeFence(codeText) {
    const runs = (codeText || "").match(/`+/g) || [];
    let maxLen = 2;
    for (const r of runs) if (r.length > maxLen) maxLen = r.length;
    return "`".repeat(Math.max(3, maxLen + 1));
  }

  function makeInlineCode(txt) {
    const clean = (txt || "").replace(/\r?\n+/g, " ").trim();
    if (!clean) return "";
    const runs = clean.match(/`+/g) || [];
    let maxLen = 0;
    for (const r of runs) if (r.length > maxLen) maxLen = r.length;
    const ticks = "`".repeat(maxLen + 1);
    const pad = (clean.startsWith("`") || clean.endsWith("`")) ? " " : "";
    return ticks + pad + clean + pad + ticks;
  }

  function htmlClipboardToMarkdown(rawHtml) {
    const doc = new DOMParser().parseFromString(rawHtml || "", "text/html");
    const SKIP = new Set(["SCRIPT","STYLE","NOSCRIPT","SVG","PATH","NAV","HEADER","FOOTER","FORM","IFRAME","OBJECT"]);
    const TURN_SEL = 'share-turn-viewer, div[data-subtree="aimc"], .CKgc1d, .Eltaeb, [data-xid="aim-mars-turn-root"]';
    const CHROME_NOISE_RE = /^(?:Shared\s*\/\s*\d+\s*files?|Use code with caution\.?)$/i;
    const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

    const citeMap = Object.create(null);
    function scanJson(val, activeId) {
      if (!val) return;
      if (Array.isArray(val)) {
        const ids = [], urls = [], titles = [];
        for (const it of val) {
          if (typeof it === "string") {
            const s = it.trim();
            if (UUID_RE.test(s)) ids.push(s.toLowerCase());
            else if (/^https?:\/\//i.test(s)) urls.push(s);
            else if (s.length > 1 && s.length < 180 && !/^[0-9a-f-]{20,}$/i.test(s)) titles.push(s);
          }
        }
        let best = urls.find(u => { try { const p = new URL(u); return !(isGoogleHost(p.hostname) && p.pathname === "/goto"); } catch { return false; } }) || urls[0] || "";
        const bind = ids.length ? ids : (activeId ? [activeId] : []);
        if (best && bind.length) for (const id of bind) if (!citeMap[id]) citeMap[id] = { url: best, title: titles[0] || "" };
        for (const it of val) if (it && typeof it === "object") scanJson(it, ids[0] || activeId || "");
      } else if (typeof val === "object") {
        let objId = "";
        for (const [k, v] of Object.entries(val)) {
          if (UUID_RE.test(k)) scanJson(v, k.toLowerCase());
          else if (typeof v === "string" && UUID_RE.test(v.trim())) objId = v.trim().toLowerCase();
        }
        const cu = val.url || val.uri || val.href || "";
        const uid = objId || activeId;
        if (uid && typeof cu === "string" && /^https?:\/\//i.test(cu) && !citeMap[uid]) citeMap[uid] = { url: cu, title: typeof val.title === "string" ? val.title : "" };
        for (const [k, v] of Object.entries(val)) if (v && typeof v === "object" && !UUID_RE.test(k)) scanJson(v, uid);
      }
    }
    try {
      const tw = doc.createTreeWalker(doc, 128, null);
      let cm;
      while ((cm = tw.nextNode())) {
        const m = (cm.nodeValue || "").match(/^\s*TgQPHd\|([\s\S]+)$/);
        if (!m) continue;
        const dec = decodeHtmlEntities(m[1].trim());
        try { scanJson(JSON.parse(dec), ""); } catch {}
      }
    } catch {}

    function isHiddenInClipboard(el) {
      if (!el || el.nodeType !== 1) return false;
      if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") return true;
      const inlineStyle = (el.getAttribute("style") || "").toLowerCase();
      if (/display\s*:\s*none|visibility\s*:\s*hidden/.test(inlineStyle)) return true;
      return false;
    }

    function cleanHref(href) {
      if (!href) return "";
      const t = href.trim();
      if (/^(javascript|data|vbscript|mailto):/i.test(t)) return "";
      try {
        const u = new URL(t, "https://www.google.com");
        if (!/^https?:$/i.test(u.protocol)) return "";
        if (isGoogleHost(u.hostname) && u.pathname === "/url") {
          const target = u.searchParams.get("q") || u.searchParams.get("url") || "";
          if (/^https?:\/\//i.test(target)) return target;
          return u.href;
        }
        return u.href;
      } catch { return ""; }
    }

    function fallbackLabel(n, href, entry) {
      if (entry && entry.title) return entry.title.replace(/\s+/g, " ").trim();
      const lbl = (n.getAttribute("aria-label") || n.getAttribute("title") || n.getAttribute("data-tooltip") || "").trim();
      if (lbl) return lbl.replace(/\s+/g, " ");
      try {
        const u = new URL(href);
        if (isGoogleHost(u.hostname) && (u.pathname === "/goto" || u.pathname === "/url")) return "source";
        return u.hostname.replace(/^www\./i, "") || "source";
      } catch { return "source"; }
    }

    function getUuid(n) {
      if (!n || !n.getAttribute) return "";
      const d = (n.getAttribute("data-uuid") || n.getAttribute("data-cid") || "").trim();
      if (UUID_RE.test(d)) return d.toLowerCase();
      const anc = n.closest && n.closest("[data-uuid]");
      if (anc && UUID_RE.test((anc.getAttribute("data-uuid") || "").trim())) return anc.getAttribute("data-uuid").trim().toLowerCase();
      return "";
    }

    function findLCA(nodes) {
      const arr = Array.from(nodes || []).filter(el => !isHiddenInClipboard(el));
      if (!arr.length) return null;
      if (arr.length === 1) return arr[0].parentElement && arr[0].parentElement !== doc.body ? arr[0].parentElement : arr[0];
      let cur = arr[0];
      while (cur && cur !== doc.documentElement) {
        if (arr.every(n => cur.contains(n))) return cur;
        cur = cur.parentElement;
      }
      return doc.body || doc.documentElement;
    }

    const turnSets = [
      doc.querySelectorAll("share-turn-viewer"),
      doc.querySelectorAll('div[data-subtree="aimc"]'),
      doc.querySelectorAll('.CKgc1d, [data-xid="pJN44d"] .Eltaeb, .Eltaeb'),
      doc.querySelectorAll('[data-subtree^="aim"]'),
    ];
    let root = null;
    for (const s of turnSets) {
      const vis = Array.from(s || []).filter(el => !isHiddenInClipboard(el));
      const leaf = vis.filter(el => !vis.some(o => o !== el && el.contains(o)));
      if (leaf.length > 0) { root = findLCA(leaf); break; }
    }
    if (!root) root = doc.body || doc.documentElement;

    function walk(n, ctx) {
      if (!n) return "";
      if (n.nodeType === Node.TEXT_NODE) return n.nodeValue || "";
      if (n.nodeType !== Node.ELEMENT_NODE) return "";
      const tag = n.tagName.toUpperCase();
      if (SKIP.has(tag) || isHiddenInClipboard(n)) return "";
      if ((tag === "DIV" || tag === "SPAN") && !n.querySelector("pre, code, table, a[href]") && CHROME_NOISE_RE.test((n.textContent || "").trim())) return "";
      const uid = getUuid(n);
      const cEntry = uid ? citeMap[uid] : null;
      if (tag === "BUTTON" && !n.querySelector("a[href]") && !cEntry) return "";

      let tex = n.getAttribute("data-math") || "";
      if (!tex && (tag === "MATH" || (n.classList && n.classList.contains("katex")))) {
        const ann = n.querySelector('annotation[encoding="application/x-tex"]');
        if (ann && ann.textContent) tex = ann.textContent.trim();
      }
      if (tex) return (tag === "DIV" || (n.classList && n.classList.contains("katex-display"))) ? "\n\n$$\n" + tex + "\n$$\n\n" : "$" + tex + "$";

      if (tag === "BR") return ctx.inTable ? " <br> " : "\n";
      if (tag === "HR") return ctx.inTable ? " --- " : "\n\n---\n\n";
      if (tag === "PRE") {
        const c = n.querySelector("code");
        const m = ((c && c.className) || "").match(/language-([a-z0-9_+-]+)/i);
        let rawCode = ((c || n).textContent || "").replace(/\n+$/, "").replace(/\nUse code with caution\.?\s*$/i, "");
        if (ctx.inTable) return makeInlineCode(rawCode);
        const fence = makeFence(rawCode);
        return "\n\n" + fence + (m ? m[1] : "") + "\n" + rawCode + "\n" + fence + "\n\n";
      }
      if (tag === "CODE") return makeInlineCode(n.textContent || "");
      if (tag === "TABLE" && !ctx.inTable) {
        const trs = Array.from(n.querySelectorAll("tr")).filter(tr => tr.closest("table") === n);
        const hasTh = trs.length > 0 && Array.from(trs[0].children).some(c => c.tagName && c.tagName.toUpperCase() === "TH");
        const rows = trs.map(tr =>
          Array.from(tr.children)
            .filter(c => c.tagName.toUpperCase() === "TH" || c.tagName.toUpperCase() === "TD")
            .map(td => {
              let cell = "";
              for (const ch of td.childNodes) cell += walk(ch, { listDepth: 0, inTable: true, root: ctx.root });
              return cell.trim().replace(/\|/g, "\\|").replace(/[\s]{0,}\n+[\s]{0,}/g, " <br> ");
            })
        ).filter(r => r.length > 0);
        if (!rows.length) return "";
        const w = Math.max(...rows.map(r => r.length));
        const pad = r => r.concat(Array(w - r.length).fill(""));
        const out = [];
        if (rows.length === 1 && !hasTh) {
          const sh = Array.from({length: w}, (_, i) => "Col " + (i + 1));
          out.push("| " + sh.join(" | ") + " |", "| " + sh.map(() => "---").join(" | ") + " |", "| " + pad(rows[0]).join(" | ") + " |");
        } else {
          const hdr = pad(rows[0]);
          out.push("| " + hdr.join(" | ") + " |", "| " + hdr.map(() => "---").join(" | ") + " |");
          for (const r of rows.slice(1)) out.push("| " + pad(r).join(" | ") + " |");
        }
        return "\n\n" + out.join("\n") + "\n\n";
      }
      if ((tag === "UL" || tag === "OL") && !ctx.inTable) {
        const isOl = tag === "OL";
        const startNum = isOl ? (parseInt(n.getAttribute("start") || "1", 10) || 1) : 1;
        const items = [];
        let idx = 0;
        for (const li of Array.from(n.children)) {
          if (li.tagName.toUpperCase() !== "LI" || isHiddenInClipboard(li)) continue;
          const bullet = isOl ? (startNum + idx) + ". " : "- ";
          idx++;
          const indent = "  ".repeat(ctx.listDepth);
          let liTxt = "";
          for (const ch of li.childNodes) liTxt += walk(ch, { listDepth: ctx.listDepth + 1, inTable: false, root: ctx.root });
          const cleaned = liTxt.trim().replace(/\n{3,}/g, "\n\n");
          if (cleaned) items.push(indent + bullet + cleaned.replace(/\n/g, "\n" + indent + "  "));
        }
        if (!items.length) return "";
        return (ctx.listDepth === 0 ? "\n\n" : "\n") + items.join("\n") + (ctx.listDepth === 0 ? "\n\n" : "");
      }

      let inner = "";
      for (const c of n.childNodes) {
        const chunk = walk(c, ctx);
        if (chunk && inner && !/[\s(\[{"'`]$/.test(inner) && /^\[[^\]]+\]\(https?:\/\//.test(chunk) && c.nodeType === 1 && ((c.classList && c.classList.contains("WBgIic")) || getUuid(c))) {
          inner += " " + chunk;
        } else {
          inner += chunk;
        }
      }
      let hLevel = /^H[1-6]$/.test(tag) ? Number(tag[1]) : (n.getAttribute("role") === "heading" ? (parseInt(n.getAttribute("aria-level") || "3", 10) || 3) : 0);
      if (hLevel < 0 || hLevel > 6) hLevel = 3;
      if (hLevel > 0 && !ctx.inTable) {
        const t = inner.trim().replace(/[\s]{0,}\n+[\s]{0,}/g, " ");
        if (!t) return "";
        return ctx.listDepth > 0 ? ("**" + t + "**\n") : ("\n\n" + "#".repeat(hLevel) + " " + t + "\n\n");
      }
      if (tag === "A") {
        const rawHref = cleanHref(n.getAttribute("href") || "");
        const href = (cEntry && cEntry.url && (!rawHref || rawHref.includes("/goto?url="))) ? cEntry.url : rawHref;
        const t = inner.trim().replace(/\s+/g, " ");
        if (!href) return t;
        const lbl = (t || fallbackLabel(n, href, cEntry)).replace(/\[/g, "\\[").replace(/\]/g, "\\]");
        return "[" + lbl + "](" + href + ")";
      }
      if (cEntry && cEntry.url && ((n.classList && n.classList.contains("WBgIic")) || n.hasAttribute("data-uuid")) && !n.querySelector("a[href]")) {
        const lbl = (inner.trim() || fallbackLabel(n, cEntry.url, cEntry)).replace(/\[/g, "\\[").replace(/\]/g, "\\]");
        return "[" + lbl + "](" + cEntry.url + ")";
      }
      if (tag === "STRONG" || tag === "B") return inner.trim() ? " **" + inner.trim() + "** " : "";
      if (tag === "EM" || tag === "I") return inner.trim() ? " _" + inner.trim() + "_ " : "";
      if (tag === "BLOCKQUOTE" && !ctx.inTable) return inner.trim() ? "\n\n> " + inner.trim().replace(/\n/g, "\n> ") + "\n\n" : "";
      if (!ctx.inTable && n.matches && n.matches(TURN_SEL) && n !== ctx.root) {
        return inner.trim() ? "\n\n---\n\n" + inner.trim() + "\n\n" : "";
      }
      if (!ctx.inTable && (tag === "P" || tag === "DIV" || tag === "SECTION" || tag === "ARTICLE")) return inner.trim() ? "\n\n" + inner.trim() + "\n\n" : "";
      return inner;
    }
    return walk(root, { listDepth: 0, inTable: false, root })
      .replace(/^\s*(?:Shared\s*\/\s*\d+\s*files?|Use code with caution\.?)\s*$/gim, "")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim()
      .replace(/^(?:---\n+)+/, "")
      .trim();
  }

  async function loadClientTools() {
    try {
      const { resp, data } = await safeJsonFetch("/api/client-tools", { headers: authHeaders() });
      if (!resp.ok) return;
      f12ScriptText = data.f12_script || "";
      bookmarkletUriText = data.bookmarklet_uri || "";
      if (bookmarkletUriText) {
        $("bookmarkletAnchor").setAttribute("href", bookmarkletUriText);
      }
    } catch {}
  }

  $("bookmarkletAnchor").addEventListener("click", ev => {
    ev.preventDefault();
    $("optDStatus").textContent = "Tip: Drag that button onto your Bookmarks Bar (or save the copied F12 script as a DevTools Snippet under Sources -> Snippets), then run it on an open share tab or on https://www.google.com for batch mode!";
  });

  $("btnCopyF12").onclick = async () => {
    if (!f12ScriptText) await loadClientTools();
    if (!f12ScriptText) return;
    await copyTextSafe(f12ScriptText);
    $("btnCopyF12").textContent = "Copied F12 / Snippet Script!";
    setTimeout(() => { $("btnCopyF12").textContent = "Copy F12 Console / DevTools Snippet Script"; }, 2200);
  };

  $("btnCopyBm").onclick = async () => {
    if (!bookmarkletUriText) await loadClientTools();
    if (!bookmarkletUriText) return;
    await copyTextSafe(bookmarkletUriText);
    $("btnCopyBm").textContent = "Copied Bookmarklet URL!";
    setTimeout(() => { $("btnCopyBm").textContent = "Copy Bookmarklet URL"; }, 2200);
  };

  $("chkAttach").addEventListener("change", () => {
    if ($("chkAttach").checked) $("chkHeaded").checked = false;
  });
  $("chkHeaded").addEventListener("change", () => {
    if ($("chkHeaded").checked) $("chkAttach").checked = false;
  });

  async function initStatus() {
    try {
      const { resp, data: st } = await safeJsonFetch("/api/status");
      if (!resp.ok) {
        $("modeBadge").textContent = "Server status error";
        return;
      }
      $("modeBadge").textContent = st.mode.label;
      if (st.allow_headed) {
        $("attachWrap").classList.remove("hidden");
        $("headedWrap").classList.remove("hidden");
        $("chkAttach").checked = Boolean(st.default_attach_browser);
        $("chkHeaded").checked = Boolean(st.default_headed && !st.default_attach_browser);
      }
      if (st.auth_state === "local_no_auth") {
        $("authCard").classList.add("hidden");
        $("appMain").classList.remove("hidden");
        await loadClientTools();
        return;
      }
      $("authCard").classList.remove("hidden");
      const needsClaim = st.auth_state === "needs_claim";
      $("authTitle").textContent = needsClaim ? "First-Run Setup: Claim Server Passcode" : "Unlock Extractor";
      $("authDesc").textContent = needsClaim
        ? "Set an admin passcode (8+ characters) to protect this server before sharing or exposing a tunnel. You can also set WEB_ACCESS_PASSCODE in your environment."
        : "Enter your server passcode to access batch extraction and /goto citation unwrapping.";
      $("authBtn").textContent = needsClaim ? "Claim Passcode & Unlock" : "Unlock";
      $("authForm").onsubmit = async ev => {
        ev.preventDefault();
        $("authMsg").textContent = "";
        try {
          const pw = $("authInput").value;
          const ep = needsClaim ? "/api/auth/claim" : "/api/auth/login";
          const { resp: aResp, data } = await safeJsonFetch(ep, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({passcode: pw})
          });
          if (!aResp.ok) {
            $("authMsg").textContent = data.error || "Authentication failed.";
            return;
          }
          authToken = data.token;
          $("authInput").value = "";
          $("authCard").classList.add("hidden");
          $("appMain").classList.remove("hidden");
          await loadClientTools();
        } catch (err) {
          $("authMsg").textContent = "Network error while authenticating: " + err.message;
        }
      };
    } catch (err) {
      $("modeBadge").textContent = "Connection error";
    }
  }

  function cardKeyFor(grp) {
    const head = grp[grp.length - 1];
    return String(head.sid || "") + ":" + String(head.smstidx == null ? -1 : head.smstidx) + ":" + String(head.branch_number || 1);
  }

  function normalizeUnicodeProbe(s) {
    return String(s || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
  }

  function renderSmartPasteCards(metas, groups, prefilledCleanMds) {
    currentMetas = metas;
    currentGroups = groups;
    if (Array.isArray(prefilledCleanMds) && prefilledCleanMds.length === groups.length) {
      groups.forEach((grp, idx) => {
        if (prefilledCleanMds[idx] && prefilledCleanMds[idx].trim()) {
          threadMdStore[cardKeyFor(grp)] = prefilledCleanMds[idx];
        }
      });
    }
    const host = $("threadCards");
    host.replaceChildren();
    groups.forEach((grp, idx) => {
      const head = grp[grp.length - 1];
      const cardKey = cardKeyFor(grp);
      const box = document.createElement("div");
      box.className = "card";
      box.style.marginBottom = "12px";

      const branchLabel = (head.branch_total && head.branch_total > 1)
        ? " [Branch " + head.branch_number + "/" + head.branch_total + "]"
        : "";

      const title = document.createElement("div");
      title.style.fontWeight = "700";
      if (head.dead_error) {
        title.textContent = "Thread " + (idx + 1) + " [DEAD / EXPIRED LINK]: " + (head.original_url || head.url);
        box.appendChild(title);
        const deadNote = document.createElement("div");
        deadNote.className = "status err";
        deadNote.textContent = "Hop-1 detected share.google/error (" + (head.error_location || "expired") + "). Recorded automatically — no paste needed.";
        box.appendChild(deadNote);
        threadMdStore[cardKey] = "> **[DEAD / EXPIRED SHARE LINK]** `" + (head.original_url || head.url) + "` redirected to `share.google/error`.\n";
        host.appendChild(box);
        return;
      }

      title.textContent = "Thread " + (idx + 1) + branchLabel + " (" + grp.length + " link(s), head smstidx=" + head.smstidx + "): " + ((head.root_prompt || head.sid).slice(0, 100));
      box.appendChild(title);

      const pills = document.createElement("div");
      pills.className = "pills";
      const pillEls = grp.map(item => {
        const p = document.createElement("span");
        p.className = "pill";
        p.textContent = "idx=" + item.smstidx + ": " + ((item.turn_prompt || item.sid).slice(0, 34));
        pills.appendChild(p);
        return {item, el: p};
      });
      box.appendChild(pills);

      const act = document.createElement("div");
      act.className = "row";
      const openLink = document.createElement("a");
      openLink.className = "btn primary";
      openLink.href = head.original_url || head.url;
      openLink.target = "_blank";
      openLink.rel = "noopener noreferrer";
      openLink.textContent = "1. Open Head Link (" + head.sid + ")";
      act.appendChild(openLink);

      const fileInput = document.createElement("input");
      fileInput.type = "file";
      fileInput.accept = ".md,.txt,.markdown,.mhtml,.mht,.html,.htm";
      fileInput.className = "hidden";
      const loadBtn = document.createElement("button");
      loadBtn.type = "button";
      loadBtn.textContent = "Load .md / .mhtml / .html File";
      loadBtn.onclick = () => fileInput.click();
      fileInput.onchange = async () => {
        const f = fileInput.files && fileInput.files[0];
        if (!f) return;
        const lowName = f.name.toLowerCase();
        if (lowName.endsWith(".mhtml") || lowName.endsWith(".mht") || lowName.endsWith(".html") || lowName.endsWith(".htm")) {
          stat.textContent = "Parsing saved " + f.name + "...";
          try {
            const buf = await f.arrayBuffer();
            const bytes = new Uint8Array(buf);
            let bin = "";
            for (let i = 0; i < bytes.length; i += 8192) {
              bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
            }
            const { resp, data } = await safeJsonFetch("/api/parse-file", {
              method: "POST",
              headers: authHeaders({"Content-Type": "application/json"}),
              body: JSON.stringify({ filename: f.name, content_b64: btoa(bin) })
            });
            if (!resp.ok) {
              stat.textContent = "Failed to parse file: " + (data.error || resp.status);
              return;
            }
            const parsedMd = data.markdown || (data.html ? htmlClipboardToMarkdown(data.html) : "");
            ta.value = parsedMd;
            evaluateTurns(parsedMd);
          } catch (err) {
            stat.textContent = "Error reading file: " + err.message;
          }
          return;
        }
        const txt = await f.text();
        ta.value = txt;
        evaluateTurns(txt);
      };
      act.appendChild(loadBtn);
      act.appendChild(fileInput);
      box.appendChild(act);

      const ta = document.createElement("textarea");
      ta.className = "paste-zone";
      ta.rows = 4;
      ta.placeholder = "2. Click here and press Paste (Ctrl+V) after copying the opened page (Ctrl+A -> Ctrl+C) or load an Option D .md / saved .mhtml file...";
      const stat = document.createElement("div");
      stat.className = "hint";

      function evaluateTurns(md) {
        threadMdStore[cardKey] = md;
        const norm = " " + normalizeUnicodeProbe(md) + " ";
        let hits = 0;
        pillEls.forEach(({item, el}) => {
          const isAimode = item.kind !== "gemini";
          const probe = isAimode ? normalizeUnicodeProbe(item.turn_prompt || "").slice(0, 38) : "";
          const ok = Boolean(md.trim()) && (!probe || norm.includes(probe));
          el.classList.toggle("hit", ok);
          if (ok) hits++;
        });
        const gotoCount = (md.match(/https:\/\/(?:www\.)?google\.[a-z.]+\/(?:goto\?url=|url\?(?:q|url)=CAES)/gi) || []).length;
        const expectedTotalTurns = (head.kind !== "gemini" && head.smstidx >= 0) ? (head.smstidx + 1) : 1;
        const hdrMatch = md.match(/Visible turn containers:\*\*\s*(\d+)/i);
        const sepTurns = (md.match(/(?:^|\n)---\n/g) || []).length + (md.trim() ? 1 : 0);
        const approxTurns = hdrMatch ? parseInt(hdrMatch[1], 10) : sepTurns;
        let msg = "Captured " + md.length.toLocaleString() + " chars Markdown | Verified " + hits + "/" + grp.length + " pasted link prompt(s) | " + gotoCount + " /goto citation(s) queued for unwrap.";
        if (expectedTotalTurns > grp.length && approxTurns > 0 && approxTurns < expectedTotalTurns) {
          msg += " [Note: head smstidx=" + head.smstidx + " expects " + expectedTotalTurns + " turns (0.." + head.smstidx + "), ~" + approxTurns + " turn blocks detected — ensure earlier turns were scrolled before copying.]";
        }
        stat.textContent = msg;
      }

      ta.addEventListener("paste", ev => {
        const dt = ev.clipboardData;
        if (!dt) return;
        const rawHtml = dt.getData("text/html");
        if (rawHtml && rawHtml.trim().length > 40) {
          ev.preventDefault();
          const md = htmlClipboardToMarkdown(rawHtml);
          ta.value = md;
          evaluateTurns(md);
        } else {
          setTimeout(() => evaluateTurns(ta.value), 20);
        }
      });
      ta.addEventListener("input", () => evaluateTurns(ta.value));
      if (threadMdStore[cardKey]) {
        ta.value = threadMdStore[cardKey];
        evaluateTurns(threadMdStore[cardKey]);
      }
      box.appendChild(ta);
      box.appendChild(stat);
      host.appendChild(box);
    });
    $("smartPasteSection").classList.remove("hidden");
  }

  function showResult(res) {
    currentResult = res;
    $("resultSection").classList.remove("hidden");
    $("resultSummary").textContent =
      "File: " + res.zip_name + " | Clean threads: " + res.clean_count + "/" + res.total_threads +
      " | Dead links: " + (res.dead_count || 0) +
      " | Unwrapped /goto citations: " + res.unwrapped_goto_count;
    $("mdPreview").textContent = res.preview_markdown || "";
    if (navigator.canShare) $("btnShare").classList.remove("hidden");
  }

  async function fetchDownloadBlob(kind) {
    const r = await fetch("/api/download/" + encodeURIComponent(currentResult.job_id) + "/" + kind, {
      headers: authHeaders()
    });
    if (!r.ok) throw new Error("Download expired or unauthorized (HTTP " + r.status + ")");
    return await r.blob();
  }

  $("btnDlZip").onclick = async () => {
    try {
      const b = await fetchDownloadBlob("zip");
      const u = URL.createObjectURL(b);
      const a = document.createElement("a");
      a.href = u; a.download = currentResult.zip_name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 30000);
    } catch (err) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = err.message;
    }
  };
  $("btnDlMd").onclick = async () => {
    try {
      const b = await fetchDownloadBlob("md");
      const u = URL.createObjectURL(b);
      const a = document.createElement("a");
      a.href = u; a.download = currentResult.md_name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 30000);
    } catch (err) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = err.message;
    }
  };
  $("btnShare").onclick = async () => {
    try {
      const b = await fetchDownloadBlob("zip");
      const f = new File([b], currentResult.zip_name, {type: "application/zip"});
      if (navigator.canShare && navigator.canShare({files: [f]})) {
        await navigator.share({files: [f], title: currentResult.zip_name});
      }
    } catch {}
  };
  $("btnCopyMd").onclick = async () => {
    if (!currentResult) return;
    await copyTextSafe(currentResult.preview_markdown || "");
    $("btnCopyMd").textContent = "Copied!";
    setTimeout(() => { $("btnCopyMd").textContent = "Copy Combined Markdown"; }, 1800);
  };

  $("btnInspect").onclick = async () => {
    $("mainStatus").className = "status";
    $("mainStatus").textContent = "Running Hop-1 shmd inspection (0 CAPTCHA risk)...";
    try {
      const { resp, data } = await safeJsonFetch("/api/inspect", {
        method: "POST",
        headers: authHeaders({"Content-Type": "application/json"}),
        body: JSON.stringify({raw_text: $("linksBox").value, force_every_link: $("chkForce").checked})
      });
      if (!resp.ok) {
        $("mainStatus").className = "status err";
        $("mainStatus").textContent = data.error || "Inspection failed.";
        return;
      }
      const hop1Note = data.hop1_blocked_count ? (" (" + data.hop1_blocked_count + " link(s) hit Hop-1 rate-limit)") : "";
      $("mainStatus").textContent = "Collapsed " + data.metas.length + " link(s) into " + data.groups.length + " thread/branch card(s)" + hop1Note + ".";
      renderSmartPasteCards(data.metas, data.groups, null);
    } catch (err) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = "Network error during Hop-1 inspection: " + err.message;
    }
  };

  function handleExtractCompletion(data) {
    if (data.all_captcha_blocked) {
      currentResult = null;
      $("resultSection").classList.add("hidden");
      $("mainStatus").className = "status err";
      $("mainStatus").textContent =
        "Hop-2 answer bodies were blocked by Google /sorry/ or soft-block on all " + (data.live_threads || data.captcha_threads.length) +
        " live thread(s). No empty stub bundle was presented for download. " +
        "Use 'Real Edge/Chrome CDP' (--attach-browser), Option D (F12 / Snippet on www.google.com for batch mode), Option C Smart-Paste below, or Option A (RESIDENTIAL_PROXY_URL / PLAYWRIGHT_CDP_URL).";
      if (data.metas && data.groups) renderSmartPasteCards(data.metas, data.groups, data.clean_thread_markdowns);
    } else if (data.captcha_threads && data.captcha_threads.length > 0) {
      showResult(data);
      $("mainStatus").className = "status warn";
      $("mainStatus").textContent =
        "Extracted " + data.clean_count + "/" + data.live_threads + " live thread(s) cleanly (pre-filled below!), while thread(s) " + data.captcha_threads.join(", ") +
        " hit Google /sorry/ or soft-block. Paste or load only the remaining blocked thread(s) below and click Build!";
      if (data.metas && data.groups) renderSmartPasteCards(data.metas, data.groups, data.clean_thread_markdowns);
    } else {
      showResult(data);
      $("mainStatus").className = "status";
      $("mainStatus").textContent = "Done! Extracted " + data.clean_count + "/" + (data.live_threads || data.total_threads) + " live thread(s) cleanly.";
    }
  }

  $("btnAuto").onclick = async () => {
    $("btnAuto").disabled = true;
    $("mainStatus").className = "status";
    const allowDesktop = !$("headedWrap").classList.contains("hidden");
    const useAttach = allowDesktop && $("chkAttach").checked;
    const useHeaded = allowDesktop && !useAttach && $("chkHeaded").checked;
    $("mainStatus").textContent = useAttach
      ? "Starting Hop-1 grouping + attaching to real desktop Edge/Chrome over local CDP..."
      : (useHeaded
        ? "Starting Hop-1 grouping + visible Playwright browser..."
        : "Starting Hop-1 grouping + background Playwright extraction...");
    try {
      const { resp, data } = await safeJsonFetch("/api/extract", {
        method: "POST",
        headers: authHeaders({"Content-Type": "application/json"}),
        body: JSON.stringify({
          raw_text: $("linksBox").value,
          force_every_link: $("chkForce").checked,
          headed: useHeaded,
          attach_browser: useAttach,
          async: true
        })
      });
      if (!resp.ok) {
        $("mainStatus").className = "status err";
        $("mainStatus").textContent = data.error || "Extraction failed.";
        return;
      }
      if (!data.async || !data.task_id) {
        handleExtractCompletion(data);
        return;
      }
      const taskId = data.task_id;
      while (true) {
        await new Promise(r => setTimeout(r, 1100));
        const { resp: pResp, data: st } = await safeJsonFetch("/api/jobs/" + encodeURIComponent(taskId), {
          headers: authHeaders()
        });
        if (!pResp.ok) {
          $("mainStatus").className = "status err";
          $("mainStatus").textContent = st.error || "Background job failed.";
          return;
        }
        if (st.status === "running") {
          $("mainStatus").className = st.waiting_human_action ? "status warn" : "status";
          $("mainStatus").textContent = (st.waiting_human_action ? "[ACTION NEEDED] " : "[Running] ") + (st.message || "Extracting...");
          continue;
        }
        if (st.status === "error") {
          $("mainStatus").className = "status err";
          $("mainStatus").textContent = st.error || "Extraction failed.";
          return;
        }
        if (st.status === "done" && st.result) {
          handleExtractCompletion(st.result);
          return;
        }
      }
    } catch (err) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = "Network error during extraction: " + err.message;
    } finally {
      $("btnAuto").disabled = false;
    }
  };

  $("btnFinalize").onclick = async () => {
    const pasted = currentGroups.map(grp => (threadMdStore[cardKeyFor(grp)] || "").trim());
    if (pasted.some(x => !x)) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = "Complete every live thread card before building the bundle.";
      return;
    }
    $("btnFinalize").disabled = true;
    try {
      const { resp, data } = await safeJsonFetch("/api/finalize-paste", {
        method: "POST",
        headers: authHeaders({"Content-Type": "application/json"}),
        body: JSON.stringify({metas: currentMetas, groups: currentGroups, pasted_markdowns: pasted})
      });
      if (!resp.ok) {
        $("mainStatus").className = "status err";
        $("mainStatus").textContent = data.error || "Failed to build bundle.";
        return;
      }
      showResult(data);
      $("mainStatus").className = "status";
      $("mainStatus").textContent = "Bundle built and " + data.unwrapped_goto_count + " /goto citation(s) unwrapped!";
    } catch (err) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = "Network error while finalizing bundle: " + err.message;
    } finally {
      $("btnFinalize").disabled = false;
    }
  };

  initStatus();
})();
</script>
</body>
</html>
"""


class WebHandler(http.server.BaseHTTPRequestHandler):
    server_version = "gcrg-web/2.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("[web] %s - %s\n" % (self.address_string(), fmt % args))

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'",
        )

    def _send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(code)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict | None:
        try:
            ln = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            ln = 0
        if ln <= 0 or ln > MAX_BODY_BYTES:
            self._send_json(413 if ln > MAX_BODY_BYTES else 400, {"error": "Invalid payload size."})
            return None
        try:
            return json.loads(self.rfile.read(ln).decode("utf-8"))
        except Exception:
            self._send_json(400, {"error": "Malformed JSON."})
            return None

    def _require_auth(self) -> bool:
        if _verify_token(self.headers.get("Authorization") or ""):
            return True
        self._send_json(401, {"error": "Unauthorized. Unlock with your server passcode first."})
        return False

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if path == "/" or path == "/index.html":
            raw = INDEX_HTML.encode("utf-8")
            self.send_response(200)
            self._send_security_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path == "/api/status":
            self._send_json(
                200,
                {
                    "ok": True,
                    "auth_state": _auth_state(),
                    "mode": _detect_mode(),
                    "allow_headed": _ALLOW_HEADED,
                    "default_headed": _DEFAULT_HEADED,
                    "default_attach_browser": _DEFAULT_ATTACH_BROWSER,
                    "cdp_port": _CDP_PORT,
                },
            )
            return
        if path == "/api/client-tools":
            if not self._require_auth():
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "f12_script": core.get_f12_console_script(),
                    "bookmarklet_uri": core.build_bookmarklet_uri(),
                },
            )
            return
        m_task = re.match(r"^/api/jobs/([a-f0-9]{24})$", path)
        if m_task:
            if not self._require_auth():
                return
            tid = m_task.group(1)
            with _LOCK:
                _prune_jobs_locked()
                task = dict(_ASYNC_TASKS[tid]) if tid in _ASYNC_TASKS else None
            if not task:
                self._send_json(404, {"error": "Task not found or expired."})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "task_id": tid,
                    "status": task["status"],
                    "phase": task["phase"],
                    "message": task["message"],
                    "waiting_human_action": task["waiting_human_action"],
                    "result": task["result"],
                    "error": task["error"],
                    "http_code": task["http_code"],
                },
            )
            return
        m = re.match(r"^/api/download/([a-f0-9]{24})/(zip|md)$", path)
        if m:
            if not self._require_auth():
                return
            jid, kind = m.group(1), m.group(2)
            with _LOCK:
                _prune_jobs_locked()
                job = _JOBS.get(jid)
            if not job:
                self._send_json(404, {"error": "Export not found or expired."})
                return
            fpath = os.path.realpath(job["zip_path"] if kind == "zip" else job["md_path"])
            fname = job["zip_name"] if kind == "zip" else job["md_name"]
            if not fpath.startswith(EXPORT_ROOT + os.sep) or not os.path.isfile(fpath):
                self._send_json(404, {"error": "File unavailable."})
                return
            with open(fpath, "rb") as f:
                data = f.read()
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", fname)
            self.send_response(200)
            self._send_security_headers()
            self.send_header("Content-Type", "application/zip" if kind == "zip" else "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._send_json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/auth/claim":
            body = self._read_json()
            if body is None:
                return
            pw = str(body.get("passcode") or "")
            if len(pw) < 8 or len(pw) > 200:
                self._send_json(400, {"error": "Passcode must be between 8 and 200 characters."})
                return
            if not _claim_passcode(pw):
                self._send_json(403, {"error": "Server passcode has already been claimed or set via WEB_ACCESS_PASSCODE."})
                return
            self._send_json(200, {"ok": True, "token": _issue_token()})
            return

        if path == "/api/auth/login":
            body = self._read_json()
            if body is None:
                return
            pw = str(body.get("passcode") or "")
            if not _verify_passcode(pw):
                time.sleep(0.35)
                self._send_json(401, {"error": "Invalid passcode."})
                return
            self._send_json(200, {"ok": True, "token": _issue_token()})
            return

        if path == "/api/inspect":
            if not self._require_auth():
                return
            body = self._read_json()
            if body is None:
                return
            raw_text = str(body.get("raw_text") or "")
            force = bool(body.get("force_every_link"))
            metas, groups = core.inspect_and_group_links(raw_text, force_every_link=force)
            if not metas:
                self._send_json(400, {"error": "No valid share.google/aimode or gemini.google.com/share links found."})
                return
            hop1_blocked = sum(1 for m in metas if m.get("hop1_blocked"))
            self._send_json(200, {"ok": True, "metas": metas, "groups": groups, "hop1_blocked_count": hop1_blocked})
            return

        if path == "/api/parse-file":
            if not self._require_auth():
                return
            body = self._read_json()
            if body is None:
                return
            fname = str(body.get("filename") or "upload.mhtml")
            b64 = str(body.get("content_b64") or "")
            try:
                raw_bytes = base64.b64decode(b64, validate=False)
            except Exception:
                self._send_json(400, {"error": "Invalid base64 file content."})
                return
            html_txt, src_url = core.extract_html_from_mhtml_or_html(raw_bytes, filename=fname)
            if not html_txt.strip():
                self._send_json(400, {"error": "No HTML document found inside uploaded file."})
                return
            md_txt = ""
            turns = 0
            try:
                md_txt, turns = asyncio.run(core.convert_single_saved_html_to_markdown(html_txt, unwrap_goto=False))
            except Exception:
                md_txt = ""
            self._send_json(
                200,
                {
                    "ok": True,
                    "markdown": md_txt,
                    "html": "" if md_txt else html_txt,
                    "turns": turns,
                    "source_url": src_url,
                },
            )
            return

        if path == "/api/extract":
            if not self._require_auth():
                return
            body = self._read_json()
            if body is None:
                return
            raw_text = str(body.get("raw_text") or "")
            force = bool(body.get("force_every_link"))
            use_attach = bool(body.get("attach_browser", _DEFAULT_ATTACH_BROWSER)) if _ALLOW_HEADED else False
            use_headed = (bool(body.get("headed", _DEFAULT_HEADED)) and not use_attach) if _ALLOW_HEADED else False
            if bool(body.get("async")):
                tid = _start_async_extract_task(raw_text, force, use_headed, use_attach)
                self._send_json(202, {"ok": True, "async": True, "task_id": tid, "status": "running"})
                return

            job_dir = _new_job_dir()
            try:
                res = _invoke_core_batch(raw_text, job_dir, force, use_headed, use_attach)
            except RuntimeError as exc:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json(503, {"error": str(exc)})
                return
            except ValueError as exc:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json(400, {"error": str(exc)})
                return
            except Exception as exc:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json(500, {"error": f"Extraction error: {exc}"})
                return
            if not res:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json(400, {"error": "No valid share.google/aimode or gemini.google.com/share links found."})
                return
            out = _register_bundle(res)
            if res.get("captcha_threads") and "metas" not in out:
                metas, groups = core.inspect_and_group_links(raw_text, force_every_link=force)
                out["metas"] = metas
                out["groups"] = groups
            self._send_json(200, out)
            return

        if path == "/api/finalize-paste":
            if not self._require_auth():
                return
            body = self._read_json()
            if body is None:
                return
            groups = body.get("groups")
            metas = body.get("metas")
            pasted = body.get("pasted_markdowns")
            if not isinstance(groups, list) or not isinstance(metas, list) or not isinstance(pasted, list) or not groups or len(groups) != len(pasted):
                self._send_json(400, {"error": "Mismatched groups and pasted markdown list."})
                return
            sanitized_groups: list[list[dict]] = []
            thread_mds: list[str] = []
            for idx, (grp, md) in enumerate(zip(groups, pasted), 1):
                if not isinstance(grp, list) or not grp or not isinstance(md, str) or not md.strip():
                    self._send_json(400, {"error": f"Thread {idx} is empty."})
                    return
                clean_grp = []
                for item in grp:
                    sid = str(item.get("sid") or "")
                    kind = "gemini" if item.get("kind") == "gemini" else "aimode"
                    if not core.SID_RE.match(sid):
                        self._send_json(400, {"error": "Invalid share ID in group metadata."})
                        return
                    short_host = str(item.get("short_host") or "")
                    if kind == "gemini":
                        # FIX-05: Never rewrite opaque g.co/gemini/share/<ID> tokens to 404 gemini.google.com URLs
                        cand_url = str(item.get("url") or "")
                        if re.match(r"^https://gemini\.google\.com/(?:u/\d+/)?share/[A-Za-z0-9_-]{6,80}$", cand_url):
                            url = cand_url
                        elif short_host == "g.co":
                            url = f"https://g.co/gemini/share/{sid}"
                        else:
                            url = f"https://gemini.google.com/share/{sid}"
                        orig_url = f"https://g.co/gemini/share/{sid}" if short_host == "g.co" else url
                    else:
                        cand_url = str(item.get("url") or "")
                        try:
                            p_cand = urllib.parse.urlsplit(cand_url)
                            is_direct_udm50 = p_cand.scheme in ("http", "https") and bool(core.GOOGLE_HOST_RE.match(p_cand.hostname or "")) and p_cand.path == "/search"
                        except Exception:
                            is_direct_udm50 = False
                        url = cand_url if is_direct_udm50 else f"https://share.google/aimode/{sid}"
                        orig_url = url
                    clean_grp.append({
                        "kind": kind,
                        "short_host": short_host,
                        "sid": sid,
                        "url": url,
                        "original_url": orig_url,
                        "smstidx": int(item.get("smstidx", -1)),
                        "turn_prompt": str(item.get("turn_prompt") or "")[:500],
                        "root_prompt": str(item.get("root_prompt") or "")[:500],
                        "dead_error": bool(item.get("dead_error")),
                        "error_location": str(item.get("error_location") or "")[:200],
                        "branch_number": int(item.get("branch_number") or 1),
                        "branch_total": int(item.get("branch_total") or 1),
                    })
                sanitized_groups.append(clean_grp)
                thread_mds.append(core.format_thread_markdown(idx, clean_grp, md))
            job_dir = _new_job_dir()
            res = core.write_export_bundle(job_dir, metas, sanitized_groups, thread_mds, unwrap_goto=True)
            live_cnt = sum(1 for g in sanitized_groups if not g[-1].get("dead_error"))
            res["live_threads"] = live_cnt
            res["clean_count"] = live_cnt
            res["total_threads"] = len(sanitized_groups)
            res["captcha_threads"] = []
            self._send_json(200, _register_bundle(res))
            return

        self._send_json(404, {"error": "Not found."})


def main() -> int:
    global _LOCAL_NO_AUTH, _ALLOW_HEADED, _DEFAULT_HEADED, _DEFAULT_ATTACH_BROWSER, _CDP_PORT
    ap = argparse.ArgumentParser(description="Run universal extension-free web UI for google-cant-read-google.")
    ap.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"), help="Bind host (default 0.0.0.0 for Docker/Cloud Run; use 127.0.0.1 for local/tunnel).")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")), help="Bind port (default 8080; use 8765 or 0 if busy/reserved).")
    ap.add_argument("--local-no-auth", action="store_true", help="Disable passcode prompt ONLY when bound strictly to 127.0.0.1 or ::1.")
    ap.add_argument("--attach-browser", action="store_true", help="Default to attaching to real installed Microsoft Edge / Chrome over local CDP (recommended on desktop).")
    ap.add_argument("--cdp-port", type=int, default=int(os.environ.get("GCRG_CDP_PORT", "9222")), help="Local CDP port for --attach-browser (default 9222).")
    ap.add_argument("--headed", action="store_true", help="Default to visible Edge/Chrome/Chromium with Playwright persistent profile.")
    args = ap.parse_args()
    if args.local_no_auth:
        if args.host not in ("127.0.0.1", "::1"):
            print("Refusing --local-no-auth on non-loopback host. Bind --host 127.0.0.1 or use passcode auth.", file=sys.stderr)
            return 2
        _LOCAL_NO_AUTH = True
    if (args.headed or args.attach_browser) and args.host not in ("127.0.0.1", "::1", "localhost"):
        print(
            "[WARN] Interactive desktop browser mode (--headed / --attach-browser) enabled on a non-loopback host. Ensure a strong server passcode is set.",
            file=sys.stderr,
        )
    _DEFAULT_ATTACH_BROWSER = bool(args.attach_browser)
    _DEFAULT_HEADED = bool(args.headed and not args.attach_browser)
    _CDP_PORT = int(args.cdp_port)
    _ALLOW_HEADED = bool(args.headed or args.attach_browser or args.local_no_auth)
    try:
        srv = http.server.ThreadingHTTPServer((args.host, args.port), WebHandler)
    except OSError as exc:
        print(
            f"[ERROR] Could not bind http://{args.host}:{args.port} ({exc}).\n"
            f"Port {args.port} may already be in use or reserved (e.g., Windows WinError 10013 / Hyper-V / WSL2).\n"
            "Try another port (e.g., --port 8765, --port 18080, or --port 0 to auto-pick a free port).\n"
            f"Windows check: netstat -ano | findstr :{args.port}  &&  netsh int ipv4 show excludedportrange protocol=tcp",
            file=sys.stderr,
        )
        return 2
    bound_port = srv.server_address[1]
    mode = _detect_mode()
    print(
        f"[google-cant-read-google web v2] Listening on http://{args.host}:{bound_port} | {mode['label']} "
        f"| auth={_auth_state()} | attach_browser={_DEFAULT_ATTACH_BROWSER} | headed={_DEFAULT_HEADED}"
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        shutil.rmtree(EXPORT_ROOT, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
