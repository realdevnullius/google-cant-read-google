# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""Extension-free Universal Web App for google-cant-read-google (v2).

Works in every stock browser (Edge, Chrome, Chromium, Opera, Firefox, Safari, Android, iOS)
with zero browser extensions, combining all 4 extraction modes:
  - Option A (Public Cloud): Headless extraction via RESIDENTIAL_PROXY_URL or PLAYWRIGHT_CDP_URL.
  - Option B ($0.00 Self-Hosted Residential): Direct headless extraction via home IP + Cloudflare Tunnel / Tailscale Funnel.
  - Option C ($0.00 Universal Browser Smart-Paste): Hop-1 shmd collapses pasted links into head cards (<1s);
    user copies the opened head page ( or pastes F12 Console output ) into an inert DOMParser -> Markdown + server-side
    google.com/goto?url=CAES... unwrapping -> .md + .zip download / native mobile share.
  - Option D ($0.00 Zero-CAPTCHA In-Tab F12 DevTools Console Script & 1-Click Bookmarklet): Runs directly inside an
    open share.google/aimode or gemini.google.com/share tab, auto-scrolls all lazy turns, and auto-downloads the complete .md file (zero clipboard cut-offs).
"""
import argparse, asyncio, hashlib, hmac, http.server, json, os, re, secrets, shutil, sys, tempfile, threading, time, urllib.parse
import extract_shares as core

JOB_ID_RE = re.compile(r"^[a-f0-9]{24}$")
MAX_BODY_BYTES = 12 * 1024 * 1024
JOB_TTL_SEC = 1800
MAX_JOBS = 25

EXPORT_ROOT = os.path.realpath(tempfile.mkdtemp(prefix="gcrg_web_exports_"))
AUTH_STORE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".gcrg_auth_v1.json")
SESSION_SECRET = secrets.token_bytes(32)
TOKEN_TTL_SEC = 12 * 3600

_LOCK = threading.Lock()
_HEADED_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_LOCAL_NO_AUTH = False
_ALLOW_HEADED = False
_DEFAULT_HEADED = False


def _detect_mode() -> dict:
    cdp = (os.environ.get("PLAYWRIGHT_CDP_URL") or "").strip()
    prx = (os.environ.get("RESIDENTIAL_PROXY_URL") or "").strip()
    if cdp:
        return {"code": "option_a_cdp", "label": "Option A: Cloud Remote Browser (CDP)", "endpoint": core.redact_url(cdp)}
    if prx:
        return {"code": "option_a_proxy", "label": "Option A: Cloud + Residential Proxy (aimode-only)", "endpoint": core.redact_url(prx)}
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
    with _LOCK:
        if _env_passcode() or _load_claimed_auth():
            return False
        salt_hex = secrets.token_hex(16)
        payload = {"version": 1, "salt": salt_hex, "hash": _hash_passcode(new_pw, salt_hex), "claimed_at": int(time.time())}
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
    return {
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
        "preview_markdown": combined_text,
    }


def _new_job_dir() -> str:
    d = os.path.realpath(tempfile.mkdtemp(prefix="job_", dir=EXPORT_ROOT))
    if not d.startswith(EXPORT_ROOT + os.sep):
        raise RuntimeError("Invalid export directory")
    return d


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
        <button id="btnAuto" type="button" class="primary">Auto Extract (Option A / Option B Headless)</button>
        <button id="btnInspect" type="button">Option C: $0.00 Browser Smart-Paste Mode</button>
        <label style="display:inline-flex;align-items:center;gap:6px;margin:0;font-weight:400;font-size:13px;color:var(--muted)">
          <input id="chkForce" type="checkbox"> Separate every link (skip smstidx grouping)
        </label>
        <label id="headedWrap" class="hidden" style="display:inline-flex;align-items:center;gap:6px;margin:0;font-weight:400;font-size:13px;color:var(--muted)">
          <input id="chkHeaded" type="checkbox"> Visible Chrome window (persistent profile)
        </label>
      </div>
      <div id="mainStatus" class="status"></div>
    </section>

    <section class="card">
      <label>Option D: $0.00 Zero-CAPTCHA In-Tab F12 DevTools Console Paste &amp; 1-Click Bookmarklet</label>
      <p class="hint">Already viewing a <code>share.google/aimode</code> or <code>gemini.google.com/share</code> page in your browser? Run Option D right inside that tab (auto-scrolls all 18+ lazy turns, preserves tables/code/citations, and <b>auto-downloads the complete <code>.md</code> file</b> straight to your Downloads folder with zero clipboard cut-offs):</p>
      <div class="row">
        <button id="btnCopyF12" type="button" class="primary">Copy F12 DevTools Console Script</button>
        <a id="bookmarkletAnchor" class="btn" href="#">Drag to Bookmarks Bar: AI Mode &rarr; .MD</a>
        <button id="btnCopyBm" type="button">Copy Bookmarklet URL</button>
      </div>
      <div id="optDStatus" class="hint" style="margin-top:8px">F12 Console how-to: open the share link tab &rarr; press <code>F12</code> (or <code>Ctrl+Shift+J</code> / <code>Cmd+Option+J</code>) &rarr; Console &rarr; Paste &rarr; press <code>Enter</code>. <i>(First time in Chrome/Edge? Type <code>allow pasting</code> once if prompted.)</i></div>
    </section>

    <section id="smartPasteSection" class="card hidden">
      <h2 style="margin:0 0 6px;font-size:16px">2. Option C: Smart-Paste Cumulative Head Threads ($0.00, Zero Extensions)</h2>
      <p class="hint" style="margin-bottom:14px">Hop-1 <code>shmd</code> collapsed your links into cumulative head cards below. For each live thread: tap <b>Open Head Link</b>, then either press <b>Select All &rarr; Copy</b> (<code>Ctrl+A</code> then <code>Ctrl+C</code>) and paste below — or click <b>Load Downloaded .md File</b> to import an F12 auto-downloaded <code>.md</code> without using the clipboard.</p>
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

  async function copyTextSafe(txt) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(txt);
      return;
    }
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
    const TURN_SEL = 'div[data-subtree="aimc"], share-turn-viewer';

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
        if ((u.hostname === "www.google.com" || u.hostname === "google.com") && u.pathname === "/url") {
          return u.searchParams.get("q") || u.searchParams.get("url") || u.href;
        }
        return u.href;
      } catch { return ""; }
    }

    function fallbackLabel(n, href) {
      const lbl = (n.getAttribute("aria-label") || n.getAttribute("title") || n.getAttribute("data-tooltip") || "").trim();
      if (lbl) return lbl.replace(/\s+/g, " ");
      try {
        const u = new URL(href);
        if ((u.hostname === "www.google.com" || u.hostname === "google.com") && u.pathname === "/goto") return "source";
        return u.hostname.replace(/^www\./i, "") || "source";
      } catch { return "source"; }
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
      doc.querySelectorAll('[data-subtree^="aim"]'),
    ];
    let root = null;
    for (const s of turnSets) {
      if (s && s.length > 0) { root = findLCA(s); break; }
    }
    if (!root) root = doc.body || doc.documentElement;

    function walk(n, ctx) {
      if (!n) return "";
      if (n.nodeType === Node.TEXT_NODE) return n.nodeValue || "";
      if (n.nodeType !== Node.ELEMENT_NODE) return "";
      const tag = n.tagName.toUpperCase();
      if (SKIP.has(tag) || isHiddenInClipboard(n)) return "";
      if (tag === "BUTTON" && !n.querySelector("a[href]")) return "";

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
        const rawCode = (n.textContent || "").replace(/\n+$/, "");
        if (ctx.inTable) return makeInlineCode(rawCode);
        const fence = makeFence(rawCode);
        return "\n\n" + fence + (m ? m[1] : "") + "\n" + rawCode + "\n" + fence + "\n\n";
      }
      if (tag === "CODE") return makeInlineCode(n.textContent || "");
      if (tag === "TABLE" && !ctx.inTable) {
        const trs = Array.from(n.querySelectorAll("tr")).filter(tr => tr.closest("table") === n);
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
        const hdr = pad(rows[0]);
        const out = ["| " + hdr.join(" | ") + " |", "| " + hdr.map(() => "---").join(" | ") + " |"];
        for (const r of rows.slice(1)) out.push("| " + pad(r).join(" | ") + " |");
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
      for (const c of n.childNodes) inner += walk(c, ctx);
      if (/^H[1-6]$/.test(tag) && !ctx.inTable) {
        const t = inner.trim().replace(/[\s]{0,}\n+[\s]{0,}/g, " ");
        return t ? "\n\n" + "#".repeat(Number(tag[1])) + " " + t + "\n\n" : "";
      }
      if (tag === "A") {
        const href = cleanHref(n.getAttribute("href") || "");
        const t = inner.trim().replace(/\s+/g, " ");
        if (!href) return t;
        const lbl = (t || fallbackLabel(n, href)).replace(/\[/g, "\\[").replace(/\]/g, "\\]");
        return "[" + lbl + "](" + href + ")";
      }
      if (tag === "STRONG" || tag === "B") return inner.trim() ? " **" + inner.trim() + "** " : "";
      if (tag === "EM" || tag === "I") return inner.trim() ? " _" + inner.trim() + "_ " : "";
      if (tag === "BLOCKQUOTE" && !ctx.inTable) return inner.trim() ? "\n\n> " + inner.trim().replace(/\n/g, "\n> ") + "\n\n" : "";
      if (!ctx.inTable && n.matches && n.matches(TURN_SEL) && n !== ctx.root) {
        return "\n\n---\n\n" + inner.trim() + "\n\n";
      }
      if (!ctx.inTable && (tag === "P" || tag === "DIV" || tag === "SECTION" || tag === "ARTICLE")) return inner.trim() ? "\n\n" + inner.trim() + "\n\n" : "";
      return inner;
    }
    return walk(root, { listDepth: 0, inTable: false, root }).replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").replace(/^(---\n\n)+/, "").trim();
  }

  async function loadClientTools() {
    try {
      const r = await fetch("/api/client-tools", { headers: authHeaders() });
      if (!r.ok) return;
      const d = await r.json();
      f12ScriptText = d.f12_script || "";
      bookmarkletUriText = d.bookmarklet_uri || "";
      if (bookmarkletUriText) {
        $("bookmarkletAnchor").setAttribute("href", bookmarkletUriText);
      }
    } catch {}
  }

  $("bookmarkletAnchor").addEventListener("click", ev => {
    ev.preventDefault();
    $("optDStatus").textContent = "Tip: Drag that button onto your browser's Bookmarks Bar (or click 'Copy Bookmarklet URL' / 'Copy F12 DevTools Console Script'), then click/paste it while viewing an open share.google or gemini.google.com tab!";
  });

  $("btnCopyF12").onclick = async () => {
    if (!f12ScriptText) await loadClientTools();
    if (!f12ScriptText) return;
    await copyTextSafe(f12ScriptText);
    $("btnCopyF12").textContent = "Copied F12 Console Script!";
    setTimeout(() => { $("btnCopyF12").textContent = "Copy F12 DevTools Console Script"; }, 2200);
  };

  $("btnCopyBm").onclick = async () => {
    if (!bookmarkletUriText) await loadClientTools();
    if (!bookmarkletUriText) return;
    await copyTextSafe(bookmarkletUriText);
    $("btnCopyBm").textContent = "Copied Bookmarklet URL!";
    setTimeout(() => { $("btnCopyBm").textContent = "Copy Bookmarklet URL"; }, 2200);
  };

  async function initStatus() {
    const r = await fetch("/api/status");
    const st = await r.json();
    $("modeBadge").textContent = st.mode.label;
    if (st.allow_headed) {
      $("headedWrap").classList.remove("hidden");
      $("chkHeaded").checked = Boolean(st.default_headed);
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
      : "Enter your server passcode to access headless extraction and /goto citation unwrapping.";
    $("authBtn").textContent = needsClaim ? "Claim Passcode & Unlock" : "Unlock";
    $("authForm").onsubmit = async ev => {
      ev.preventDefault();
      $("authMsg").textContent = "";
      const pw = $("authInput").value;
      const ep = needsClaim ? "/api/auth/claim" : "/api/auth/login";
      const resp = await fetch(ep, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({passcode: pw})
      });
      const data = await resp.json();
      if (!resp.ok) {
        $("authMsg").textContent = data.error || "Authentication failed.";
        return;
      }
      authToken = data.token;
      $("authInput").value = "";
      $("authCard").classList.add("hidden");
      $("appMain").classList.remove("hidden");
      await loadClientTools();
    };
  }

  function cardKeyFor(grp) {
    const head = grp[grp.length - 1];
    return String(head.sid || "") + ":" + String(head.smstidx == null ? -1 : head.smstidx) + ":" + String(head.branch_number || 1);
  }

  function renderSmartPasteCards(metas, groups) {
    currentMetas = metas;
    currentGroups = groups;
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
        deadNote.textContent = "Hop-1 detected share.google/error (" + (head.error_location || "expired") + "). This dead link is recorded automatically — no paste needed.";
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
      fileInput.accept = ".md,.txt,.markdown";
      fileInput.className = "hidden";
      const loadBtn = document.createElement("button");
      loadBtn.type = "button";
      loadBtn.textContent = "Load Downloaded .md File";
      loadBtn.onclick = () => fileInput.click();
      fileInput.onchange = async () => {
        const f = fileInput.files && fileInput.files[0];
        if (!f) return;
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
      ta.placeholder = "2. Click here and press Paste (Ctrl+V) after copying the opened page (Ctrl+A -> Ctrl+C) or running the Option D F12 Console Script...";
      const stat = document.createElement("div");
      stat.className = "hint";

      function evaluateTurns(md) {
        threadMdStore[cardKey] = md;
        const norm = md.toLowerCase().replace(/[^a-z0-9\u00c0-\u024f]+/g, " ");
        let hits = 0;
        pillEls.forEach(({item, el}) => {
          const probe = (item.turn_prompt || "").toLowerCase().replace(/[^a-z0-9\u00c0-\u024f]+/g, " ").trim().slice(0, 38);
          const ok = !probe || norm.includes(probe);
          el.classList.toggle("hit", ok);
          if (ok) hits++;
        });
        const gotoCount = (md.match(/https:\/\/(?:www\.)?google\.com\/goto\?url=/g) || []).length;
        stat.textContent = "Captured " + md.length.toLocaleString() + " chars Markdown | Verified " + hits + "/" + grp.length + " turn prompt(s) | " + gotoCount + " /goto citation(s) queued for unwrap.";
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
    if (!r.ok) throw new Error("Download expired or unauthorized");
    return await r.blob();
  }

  $("btnDlZip").onclick = async () => {
    const b = await fetchDownloadBlob("zip");
    const u = URL.createObjectURL(b);
    const a = document.createElement("a");
    a.href = u; a.download = currentResult.zip_name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(u), 30000);
  };
  $("btnDlMd").onclick = async () => {
    const b = await fetchDownloadBlob("md");
    const u = URL.createObjectURL(b);
    const a = document.createElement("a");
    a.href = u; a.download = currentResult.md_name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(u), 30000);
  };
  $("btnShare").onclick = async () => {
    const b = await fetchDownloadBlob("zip");
    const f = new File([b], currentResult.zip_name, {type: "application/zip"});
    if (navigator.canShare && navigator.canShare({files: [f]})) {
      await navigator.share({files: [f], title: currentResult.zip_name});
    }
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
    const resp = await fetch("/api/inspect", {
      method: "POST",
      headers: authHeaders({"Content-Type": "application/json"}),
      body: JSON.stringify({raw_text: $("linksBox").value, force_every_link: $("chkForce").checked})
    });
    const data = await resp.json();
    if (!resp.ok) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = data.error || "Inspection failed.";
      return;
    }
    $("mainStatus").textContent = "Collapsed " + data.metas.length + " link(s) into " + data.groups.length + " thread/branch card(s).";
    renderSmartPasteCards(data.metas, data.groups);
  };

  $("btnAuto").onclick = async () => {
    $("btnAuto").disabled = true;
    $("mainStatus").className = "status";
    const useHeaded = !$("headedWrap").classList.contains("hidden") && $("chkHeaded").checked;
    $("mainStatus").textContent = useHeaded
      ? "Running Hop-1 shmd grouping + visible Chrome (persistent profile)..."
      : "Running Hop-1 shmd grouping + headless Playwright extraction...";
    try {
      const resp = await fetch("/api/extract", {
        method: "POST",
        headers: authHeaders({"Content-Type": "application/json"}),
        body: JSON.stringify({raw_text: $("linksBox").value, force_every_link: $("chkForce").checked, headed: useHeaded})
      });
      const data = await resp.json();
      if (!resp.ok) {
        $("mainStatus").className = "status err";
        $("mainStatus").textContent = data.error || "Extraction failed.";
        return;
      }
      if (data.all_captcha_blocked) {
        currentResult = null;
        $("resultSection").classList.add("hidden");
        $("mainStatus").className = "status err";
        $("mainStatus").textContent =
          "Hop-2 answer bodies were blocked by Google /sorry/ CAPTCHA on all " + (data.live_threads || data.captcha_threads.length) +
          " live thread(s) from this browser context. No empty stub bundle was presented for download. " +
          "Try Option D (F12 Console / Bookmarklet in your open browser tab), Option B with visible Chrome (--headed), Option C Smart-Paste below, or Option A (RESIDENTIAL_PROXY_URL / PLAYWRIGHT_CDP_URL).";
        if (data.metas && data.groups) renderSmartPasteCards(data.metas, data.groups);
      } else if (data.captcha_threads && data.captcha_threads.length > 0) {
        showResult(data);
        $("mainStatus").className = "status err";
        $("mainStatus").textContent =
          "Datacenter IP or fresh headless context hit Google /sorry/ on thread(s) " + data.captcha_threads.join(", ") +
          ". Complete those thread(s) via Option D (F12 Console / Bookmarklet), Option B (--headed), Option C Smart-Paste below, or Option A (RESIDENTIAL_PROXY_URL / PLAYWRIGHT_CDP_URL).";
        if (data.metas && data.groups) renderSmartPasteCards(data.metas, data.groups);
      } else {
        showResult(data);
        $("mainStatus").textContent = "Done! Extracted " + data.clean_count + "/" + (data.live_threads || data.total_threads) + " live thread(s) cleanly.";
      }
    } finally {
      $("btnAuto").disabled = false;
    }
  };

  $("btnFinalize").onclick = async () => {
    const pasted = currentGroups.map(grp => (threadMdStore[cardKeyFor(grp)] || "").trim());
    if (pasted.some(x => !x)) {
      $("mainStatus").className = "status err";
      $("mainStatus").textContent = "Paste each live thread card before building the bundle.";
      return;
    }
    $("btnFinalize").disabled = true;
    try {
      const resp = await fetch("/api/finalize-paste", {
        method: "POST",
        headers: authHeaders({"Content-Type": "application/json"}),
        body: JSON.stringify({metas: currentMetas, groups: currentGroups, pasted_markdowns: pasted})
      });
      const data = await resp.json();
      if (!resp.ok) {
        $("mainStatus").className = "status err";
        $("mainStatus").textContent = data.error || "Failed to build bundle.";
        return;
      }
      showResult(data);
      $("mainStatus").className = "status";
      $("mainStatus").textContent = "Smart-Paste bundle built and " + data.unwrapped_goto_count + " /goto citation(s) unwrapped!";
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
    server_version = "gcrg-web/2.0"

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
            self._send_json(200, {"ok": True, "metas": metas, "groups": groups})
            return

        if path == "/api/extract":
            if not self._require_auth():
                return
            body = self._read_json()
            if body is None:
                return
            raw_text = str(body.get("raw_text") or "")
            force = bool(body.get("force_every_link"))
            use_headed = bool(body.get("headed", _DEFAULT_HEADED)) if _ALLOW_HEADED else False
            job_dir = _new_job_dir()
            try:
                if use_headed:
                    with _HEADED_LOCK:
                        res = asyncio.run(core.run_batch_to_dir(raw_text, job_dir, force_every_link=force, headed=True))
                else:
                    res = asyncio.run(core.run_batch_to_dir(raw_text, job_dir, force_every_link=force, headed=False))
            except RuntimeError as exc:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json(503, {"error": str(exc)})
                return
            if not res:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json(400, {"error": "No valid share.google/aimode or gemini.google.com/share links found."})
                return
            out = _register_bundle(res)
            if res.get("captcha_threads"):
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
                        if cand_url.startswith("https://gemini.google.com/share/") and core.SID_RE.match(cand_url.rsplit("/", 1)[-1]):
                            url = cand_url
                        elif short_host == "g.co":
                            url = f"https://g.co/gemini/share/{sid}"
                        else:
                            url = f"https://gemini.google.com/share/{sid}"
                        orig_url = f"https://g.co/gemini/share/{sid}" if short_host == "g.co" else url
                    else:
                        url = f"https://share.google/aimode/{sid}"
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
    global _LOCAL_NO_AUTH, _ALLOW_HEADED, _DEFAULT_HEADED
    ap = argparse.ArgumentParser(description="Run universal extension-free web UI for google-cant-read-google.")
    ap.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"), help="Bind host (default 0.0.0.0 for Docker/Cloud Run; use 127.0.0.1 for local/tunnel).")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")), help="Bind port (default 8080; use 8765 or 0 if busy/reserved).")
    ap.add_argument("--local-no-auth", action="store_true", help="Disable passcode prompt ONLY when bound strictly to 127.0.0.1 or ::1.")
    ap.add_argument("--headed", action="store_true", help="Default to visible Chrome/Chromium with persistent profile (local desktop use).")
    args = ap.parse_args()
    if args.local_no_auth:
        if args.host not in ("127.0.0.1", "::1"):
            print("Refusing --local-no-auth on non-loopback host. Bind --host 127.0.0.1 or use passcode auth.", file=sys.stderr)
            return 2
        _LOCAL_NO_AUTH = True
    _DEFAULT_HEADED = bool(args.headed)
    _ALLOW_HEADED = bool(args.headed or args.local_no_auth)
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
    print(f"[google-cant-read-google web v2] Listening on http://{args.host}:{bound_port} | {mode['label']} | auth={_auth_state()} | headed={_DEFAULT_HEADED}")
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
