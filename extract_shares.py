#!/usr/bin/env python3
# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""Batch-extract Google AI Mode (share.google/aimode/<ID>) & Gemini share links to Markdown + 1 ZIP.

v2 Multi-Turn Hardening (FIX-01..FIX-11):
- FIX-01: Multi-turn LCA root selection across querySelectorAll('share-turn-viewer' / 'div[data-subtree="aimc"]').
- FIX-02: Single-turn target_turn_idx extraction during missing-turn backfills (zero 0..k duplication).
- FIX-03: Full prompt & turn-count verification across all turns including head grp[-1] + deep-scroll retry.
- FIX-04: Full whitespace/casefold-normalized root_prompt grouping + explicit branch/fork annotation.
- FIX-05: Preserves g.co/gemini/share/<ID> short-links and resolves Hop-1 redirects without 404 host-rewrites.
- FIX-06: Detects share.google/error dead/expired redirects at Hop 1 without wasting browser sessions.
- FIX-07: Preserves <svg>-only and button-wrapped citation chips + unwraps /goto?url=CAES... & /url?q=... links.
- FIX-08: Rich inline Markdown inside <table> cells, numbered/nested <ol>/<ul> lists, KaTeX math, and collision-proof code fences.
- FIX-09: Progressive step-scroll lazy hydration + isVisibleEl() filter excluding hidden pre-mounted [role="dialog"] drawers.
- FIX-10: $GITHUB_STEP_SUMMARY public-fork privacy guard (--step-summary auto|true|false + REPO_IS_PRIVATE).
- FIX-11: Option D zero-CAPTCHA F12 DevTools Console Paste Script & 1-Click Bookmarklet (bookmarklet.js).
"""

import argparse
import asyncio
import base64
import concurrent.futures
import datetime
import gzip
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

SID_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}$")
GOTO_URL_RE = re.compile(r"https://(?:www\.)?google\.com/goto\?url=[A-Za-z0-9_%+=-]+(?:&[A-Za-z0-9_%+=-]+)*")

SCROLL_AND_MEASURE_JS = r"""async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  function isVisibleEl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.hasAttribute('hidden') || el.getAttribute('aria-hidden') === 'true') return false;
    if (el.closest && el.closest('[hidden], [aria-hidden="true"]')) return false;
    const dlg = el.closest && el.closest('[role="dialog"], dialog, [aria-modal="true"]');
    if (dlg) {
      const dst = window.getComputedStyle(dlg);
      const dr = dlg.getBoundingClientRect();
      if (!dst || dst.display === 'none' || dst.visibility === 'hidden' || parseFloat(dst.opacity || '1') === 0 || dr.width <= 0 || dr.height <= 0) {
        return false;
      }
    }
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  }

  const expandRe = /^(show more|meer weergeven|view more|alles weergeven|expand|lees meer|show all|toon meer)$/i;
  const scrollers = [document.scrollingElement || document.documentElement];
  for (const el of document.querySelectorAll('div, main, section')) {
    const st = window.getComputedStyle(el);
    if (st && (st.overflowY === 'auto' || st.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 120) {
      scrollers.push(el);
    }
  }
  for (const sc of scrollers) {
    try {
      for (const frac of [0.25, 0.5, 0.75, 1.0]) {
        sc.scrollTop = Math.floor(sc.scrollHeight * frac);
        await sleep(80);
      }
    } catch {}
  }
  const turnEls = Array.from(document.querySelectorAll('div[data-subtree="aimc"], share-turn-viewer'));
  for (const t of turnEls) {
    try {
      if (t.scrollIntoView) t.scrollIntoView({ block: 'nearest' });
    } catch {}
  }
  await sleep(90);
  for (const b of document.querySelectorAll('button, [role="button"]')) {
    if (!isVisibleEl(b)) continue;
    const lbl = (b.innerText || b.getAttribute('aria-label') || '').trim();
    if (expandRe.test(lbl)) {
      try { b.click(); } catch {}
    }
  }
  await sleep(80);
  const visTurns = Array.from(document.querySelectorAll('div[data-subtree="aimc"], share-turn-viewer')).filter(isVisibleEl);
  const visibleGotoLinks = Array.from(document.querySelectorAll('a[href*="/goto?url="]'))
    .filter(isVisibleEl)
    .map((a) => a.href);
  const len = (document.body && document.body.innerText) ? document.body.innerText.length : 0;
  return { turns: visTurns.length, len, visibleGotoCount: new Set(visibleGotoLinks).size };
}"""

DOM_TO_MD_JS = r"""(targetTurnIdx = -1) => {
  function isVisibleEl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.hasAttribute('hidden') || el.getAttribute('aria-hidden') === 'true') return false;
    if (el.closest && el.closest('[hidden], [aria-hidden="true"]')) return false;
    const dlg = el.closest && el.closest('[role="dialog"], dialog, [aria-modal="true"]');
    if (dlg) {
      const dst = window.getComputedStyle(dlg);
      const dr = dlg.getBoundingClientRect();
      if (!dst || dst.display === 'none' || dst.visibility === 'hidden' || parseFloat(dst.opacity || '1') === 0 || dr.width <= 0 || dr.height <= 0) {
        return false;
      }
    }
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0 || el.tagName === 'BR' || el.tagName === 'TR';
  }

  function findLCA(nodes) {
    const arr = Array.from(nodes || []).filter(isVisibleEl);
    if (!arr.length) return null;
    if (arr.length === 1) {
      const p = arr[0].parentElement;
      return (p && p !== document.body && ((p.innerText || '').length > (arr[0].innerText || '').length + 60)) ? p : arr[0];
    }
    let cur = arr[0];
    while (cur && cur !== document.documentElement) {
      if (arr.every((n) => cur.contains(n))) return cur;
      cur = cur.parentElement;
    }
    return document.body;
  }

  function makeFence(codeText, ch = '`') {
    const re = ch === '~' ? /~+/g : /`+/g;
    const runs = (codeText || '').match(re) || [];
    let maxLen = 2;
    for (const r of runs) {
      if (r.length > maxLen) maxLen = r.length;
    }
    return ch.repeat(Math.max(3, maxLen + 1));
  }

  function makeInlineCode(txt) {
    const clean = (txt || '').replace(/\r?\n+/g, ' ').trim();
    if (!clean) return '';
    const runs = clean.match(/`+/g) || [];
    let maxLen = 0;
    for (const r of runs) {
      if (r.length > maxLen) maxLen = r.length;
    }
    const ticks = '`'.repeat(maxLen + 1);
    const pad = (clean.startsWith('`') || clean.endsWith('`')) ? ' ' : '';
    return `${ticks}${pad}${clean}${pad}${ticks}`;
  }

  function cleanHref(href) {
    if (!href) return '';
    const trimmed = String(href).trim();
    if (/^(javascript|data|vbscript|mailto):/i.test(trimmed)) return '';
    try {
      const base = (location && location.origin && location.origin !== 'null') ? location.origin : 'https://www.google.com';
      const u = new URL(trimmed, base);
      if (!/^https?:$/i.test(u.protocol)) return '';
      if ((u.hostname === 'www.google.com' || u.hostname === 'google.com') && u.pathname === '/url') {
        return u.searchParams.get('q') || u.searchParams.get('url') || u.href;
      }
      return u.href;
    } catch {
      return '';
    }
  }

  function fallbackLinkLabel(node, href) {
    const lbl = (node.getAttribute('aria-label') || node.getAttribute('title') || node.getAttribute('data-tooltip') || '').trim();
    if (lbl) return lbl.replace(/\s+/g, ' ');
    try {
      const u = new URL(href);
      if ((u.hostname === 'www.google.com' || u.hostname === 'google.com') && u.pathname === '/goto') {
        return 'source';
      }
      return u.hostname.replace(/^www\./i, '') || 'source';
    } catch {
      return 'source';
    }
  }

  const turnSets = [
    document.querySelectorAll('share-turn-viewer'),
    document.querySelectorAll('div[data-subtree="aimc"]'),
    document.querySelectorAll('[data-subtree^="aim"]'),
    document.querySelectorAll('[data-container-id="main-col"]'),
  ];
  let matchedTurns = [];
  for (const s of turnSets) {
    const vis = Array.from(s || []).filter(isVisibleEl);
    if (vis.length > 0) {
      matchedTurns = vis;
      break;
    }
  }

  let root = null;
  if (typeof targetTurnIdx === 'number' && targetTurnIdx >= 0 && matchedTurns.length > targetTurnIdx) {
    root = matchedTurns[targetTurnIdx];
  } else if (matchedTurns.length > 0) {
    root = findLCA(matchedTurns);
  }
  if (!root) {
    root = document.querySelector('main') || document.querySelector('#search') || document.body;
  }

  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'NAV', 'HEADER', 'FOOTER', 'FORM', 'IFRAME']);
  const TURN_SEL = 'div[data-subtree="aimc"], share-turn-viewer';

  function walk(node, ctx) {
    if (!node) return '';
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (SKIP.has(tag)) return '';
    if (!isVisibleEl(node)) return '';
    if (tag === 'BUTTON' && !node.querySelector('a[href]')) return '';

    let tex = node.getAttribute('data-math') || '';
    if (!tex && (tag === 'MATH' || (node.classList && node.classList.contains('katex')))) {
      const ann = node.querySelector('annotation[encoding="application/x-tex"]');
      if (ann && ann.textContent) tex = ann.textContent.trim();
    }
    if (tex) {
      const isDisp = tag === 'DIV' || (node.classList && node.classList.contains('katex-display'));
      return isDisp ? `\n\n$$\n${tex}\n$$\n\n` : `$${tex}$`;
    }

    if (tag === 'BR') return ctx.inTable ? ' <br> ' : '\n';
    if (tag === 'HR') return ctx.inTable ? ' --- ' : '\n\n---\n\n';
    if (tag === 'PRE') {
      const codeEl = node.querySelector('code');
      const cls = (codeEl && codeEl.className) || node.className || '';
      const m = String(cls).match(/language-([a-z0-9_+-]+)/i);
      const safeLang = m ? m[1] : '';
      const rawCode = (node.innerText || node.textContent || '').replace(/\n+$/, '');
      if (ctx.inTable) return makeInlineCode(rawCode);
      const fence = makeFence(rawCode, '`');
      return `\n\n${fence}${safeLang}\n${rawCode}\n${fence}\n\n`;
    }
    if (tag === 'CODE') return makeInlineCode(node.innerText || node.textContent || '');
    if (tag === 'TABLE' && !ctx.inTable) {
      const trs = Array.from(node.querySelectorAll('tr')).filter((tr) => tr.closest('table') === node);
      const rows = trs.map((tr) =>
        Array.from(tr.children)
          .filter((c) => c.tagName.toUpperCase() === 'TH' || c.tagName.toUpperCase() === 'TD')
          .map((td) => {
            let cell = '';
            for (const ch of td.childNodes) cell += walk(ch, { listDepth: 0, inTable: true, root: ctx.root });
            return cell.trim().replace(/\|/g, '\\|').replace(/[\s]{0,}\n+[\s]{0,}/g, ' <br> ');
          })
      ).filter((r) => r.length > 0);
      if (!rows.length) return '';
      const w = Math.max(...rows.map((r) => r.length));
      const pad = (r) => r.concat(Array(w - r.length).fill(''));
      const hdr = pad(rows[0]);
      const out = ['| ' + hdr.join(' | ') + ' |', '| ' + hdr.map(() => '---').join(' | ') + ' |'];
      for (const r of rows.slice(1)) out.push('| ' + pad(r).join(' | ') + ' |');
      return '\n\n' + out.join('\n') + '\n\n';
    }
    if ((tag === 'UL' || tag === 'OL') && !ctx.inTable) {
      const isOl = tag === 'OL';
      const startNum = isOl ? (parseInt(node.getAttribute('start') || '1', 10) || 1) : 1;
      const items = [];
      let idx = 0;
      for (const li of Array.from(node.children)) {
        if (li.tagName.toUpperCase() !== 'LI' || !isVisibleEl(li)) continue;
        const bullet = isOl ? `${startNum + idx}. ` : '- ';
        idx++;
        const indent = '  '.repeat(ctx.listDepth);
        let liTxt = '';
        for (const ch of li.childNodes) liTxt += walk(ch, { listDepth: ctx.listDepth + 1, inTable: false, root: ctx.root });
        const cleaned = liTxt.trim().replace(/\n{3,}/g, '\n\n');
        if (cleaned) items.push(indent + bullet + cleaned.replace(/\n/g, '\n' + indent + '  '));
      }
      if (!items.length) return '';
      return (ctx.listDepth === 0 ? '\n\n' : '\n') + items.join('\n') + (ctx.listDepth === 0 ? '\n\n' : '');
    }

    let inner = '';
    for (const c of node.childNodes) inner += walk(c, ctx);
    if (/^H[1-6]$/.test(tag) && !ctx.inTable) {
      const t = inner.trim().replace(/[\s]{0,}\n+[\s]{0,}/g, ' ');
      return t ? `\n\n${'#'.repeat(Number(tag[1]))} ${t}\n\n` : '';
    }
    if (tag === 'A') {
      const href = cleanHref(node.getAttribute('href') || '');
      const t = inner.trim().replace(/\s+/g, ' ');
      if (!href) return t;
      const lbl = (t || fallbackLinkLabel(node, href)).replace(/\[/g, '\\[').replace(/\]/g, '\\]');
      return `[${lbl}](${href})`;
    }
    if (tag === 'STRONG' || tag === 'B') return inner.trim() ? ` **${inner.trim()}** ` : '';
    if (tag === 'EM' || tag === 'I') return inner.trim() ? ` _${inner.trim()}_ ` : '';
    if (tag === 'BLOCKQUOTE' && !ctx.inTable) return inner.trim() ? `\n\n> ${inner.trim().replace(/\n/g, '\n> ')}\n\n` : '';
    if (!ctx.inTable && node.matches && node.matches(TURN_SEL) && node !== ctx.root) {
      return `\n\n---\n\n${inner.trim()}\n\n`;
    }
    if (!ctx.inTable && (tag === 'P' || tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE')) {
      return inner.trim() ? `\n\n${inner.trim()}\n\n` : '';
    }
    return inner;
  }

  const md = walk(root, { listDepth: 0, inTable: false, root })
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/^(---\n\n)+/, '')
    .trim();
  return { markdown: md, turnCount: matchedTurns.length };
}"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_f12_console_script() -> str:
    here = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    bm_path = os.path.join(here, "bookmarklet.js")
    if os.path.isfile(bm_path):
        with open(bm_path, "r", encoding="utf-8") as f:
            return f.read()
    return (
        "(async function () {\n"
        '  "use strict";\n'
        f"  var scrollFn = ({SCROLL_AND_MEASURE_JS});\n"
        f"  var domFn = ({DOM_TO_MD_JS});\n"
        "  for (var i = 0; i < 5; i++) {\n"
        "    await scrollFn();\n"
        "  }\n"
        "  var res = domFn(-1);\n"
        '  var bodyMd = (res && res.markdown) ? String(res.markdown) : "";\n'
        "  var turnCount = (res && res.turnCount) ? res.turnCount : 0;\n"
        '  var ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + "Z";\n'
        '  var titleSlug = (document.title || "ai_mode_export").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 44) || "ai_mode_export";\n'
        '  var gotoMatches = bodyMd.match(/https:\\/\\/(?:www\\.)?google\\.com\\/goto\\?url=[^\\s)\\]>"]+/g) || [];\n'
        '  var header = "# Google Share In-Tab Export (" + ts + ")\\n"\n'
        '    + "- **Source URL:** " + location.href + "\\n"\n'
        '    + "- **Title:** " + (document.title || "") + "\\n"\n'
        '    + "- **Visible turn containers:** " + turnCount + "\\n"\n'
        '    + "- **Captured `/goto` citations:** " + gotoMatches.length + "\\n\\n---\\n\\n";\n'
        '  var fullMd = header + bodyMd + "\\n";\n'
        '  var fname = titleSlug + "_" + ts + ".md";\n'
        '  var blob = new Blob([fullMd], { type: "text/markdown;charset=utf-8" });\n'
        "  var dlUrl = URL.createObjectURL(blob);\n"
        '  var a = document.createElement("a");\n'
        "  a.href = dlUrl;\n"
        "  a.download = fname;\n"
        "  document.body.appendChild(a);\n"
        "  a.click();\n"
        "  a.remove();\n"
        "  setTimeout(function () { URL.revokeObjectURL(dlUrl); }, 30000);\n"
        '  console.log("[google-cant-read-google] Auto-downloaded " + fname + " (" + fullMd.length + " chars, " + turnCount + " turn container(s), " + gotoMatches.length + " /goto citation(s)).");\n'
        "  return { filename: fname, chars: fullMd.length, turns: turnCount, gotoCitations: gotoMatches.length };\n"
        "})();"
    )


def build_bookmarklet_uri() -> str:
    raw = get_f12_console_script()
    lines = [ln for ln in raw.splitlines() if not ln.strip().startswith("//")]
    one_line = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if "/*" in one_line or "*/" in one_line:
        raise ValueError("Block comment token detected in bookmarklet source")
    return "javascript:" + urllib.parse.quote(one_line, safe="();,:=+!~*'()")


def normalize_prompt_key(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().casefold()


def redact_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    try:
        p = urllib.parse.urlsplit(raw_url)
        host = p.hostname or ""
        port = f":{p.port}" if p.port else ""
        auth = "***@" if (p.username or p.password) else ""
        q = "?***" if p.query else ""
        return f"{p.scheme}://{auth}{host}{port}{p.path}{q}"
    except Exception:
        return "<redacted>"


def parse_proxy_config(raw_proxy: str) -> dict | None:
    if not raw_proxy or not raw_proxy.strip():
        return None
    p = urllib.parse.urlsplit(raw_proxy.strip())
    if p.scheme not in ("http", "https", "socks5", "socks5h") or not p.hostname:
        raise ValueError("Proxy URL must start with http://, https://, or socks5://")
    port = f":{p.port}" if p.port else ""
    cfg = {"server": f"{p.scheme}://{p.hostname}{port}"}
    if p.username:
        cfg["username"] = urllib.parse.unquote(p.username)
    if p.password:
        cfg["password"] = urllib.parse.unquote(p.password)
    return cfg


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val, shift = 0, 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
    return val, pos


def _parse_pb_bytes(buf: bytes) -> dict[int, list[bytes]]:
    pos, out = 0, {}
    while pos < len(buf):
        tag, pos = _read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            _, pos = _read_varint(buf, pos)
        elif wire == 2:
            ln, pos = _read_varint(buf, pos)
            out.setdefault(field, []).append(buf[pos : pos + ln])
            pos += ln
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        else:
            break
    return out


def _hop1_location_with_status(target_url: str) -> tuple[int, str]:
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(target_url, headers={"User-Agent": "curl/8.5.0"})
    try:
        resp = opener.open(req, timeout=12)
        return getattr(resp, "status", 200), ""
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location", "") if e.code in (301, 302, 303, 307, 308) else ""
        return e.code, loc
    except Exception:
        return 0, ""


def _hop1_location(sid: str) -> str:
    if not SID_RE.match(sid):
        return ""
    _, loc = _hop1_location_with_status(f"https://www.google.com/share.google?q=aimode/{sid}")
    return loc


def _is_dead_share_location(status_code: int, loc: str) -> bool:
    if status_code in (404, 410):
        return True
    if not loc:
        return False
    try:
        p = urllib.parse.urlsplit(loc)
        host = (p.hostname or "").lower()
        path = (p.path or "").lower().rstrip("/")
        if host.endswith("share.google") and (path == "/error" or path.startswith("/error/")):
            return True
        if path == "/error" and "smstidx=" not in (p.query or ""):
            return True
    except Exception:
        pass
    return False


def _resolve_single_goto(goto_url: str) -> tuple[str, str]:
    try:
        p = urllib.parse.urlsplit(goto_url)
        if p.scheme != "https" or p.hostname not in ("www.google.com", "google.com") or p.path != "/goto":
            return goto_url, goto_url
        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(goto_url, headers={"User-Agent": "curl/8.5.0"})
        opener.open(req, timeout=10)
        return goto_url, goto_url
    except urllib.error.HTTPError as e:
        loc = (e.headers.get("Location") or "").strip() if e.code in (301, 302, 303, 307, 308) else ""
        if loc and loc.startswith(("https://", "http://")) and "/sorry/" not in loc:
            return goto_url, loc
        return goto_url, goto_url
    except Exception:
        return goto_url, goto_url


def unwrap_google_goto_links(markdown_text: str) -> tuple[str, int]:
    matches = sorted(set(GOTO_URL_RE.findall(markdown_text or "")))
    if not matches:
        return markdown_text, 0
    resolved: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(matches))) as pool:
        for src, dst in pool.map(_resolve_single_goto, matches):
            if dst and dst != src:
                resolved[src] = dst
    out = markdown_text
    for src in sorted(resolved, key=len, reverse=True):
        out = out.replace(src, resolved[src])
    return out, len(resolved)


def make_slug(text: str, fallback: str = "share_export", max_len: int = 44) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", (text or "").strip()).strip("_")
    return s[:max_len].strip("_") or fallback


def decode_shmd_prompts(shmd: str) -> tuple[str, str]:
    if not shmd:
        return "", ""
    try:
        raw = gzip.decompress(base64.urlsafe_b64decode(shmd + "=" * (-len(shmd) % 4)))
        inner = _parse_pb_bytes(_parse_pb_bytes(raw).get(1, [b""])[0])
        turn_p = inner.get(1, [b""])[0].decode("utf-8", "replace").strip()
        root_p = inner.get(5, [b""])[0].decode("utf-8", "replace").strip() or turn_p
        return turn_p, root_p
    except Exception:
        return "", ""


def inspect_target(kind: str, raw_sid: str) -> dict:
    if not SID_RE.match(raw_sid):
        raise ValueError(f"Invalid share ID: {raw_sid!r}")
    if kind in ("gemini", "gemini_short"):
        short_host = kind == "gemini_short"
        orig_url = f"https://g.co/gemini/share/{raw_sid}" if short_host else f"https://gemini.google.com/share/{raw_sid}"
        eff_url = orig_url
        dead = False
        if short_host:
            code, loc = _hop1_location_with_status(orig_url)
            if code in (404, 410) or _is_dead_share_location(code, loc):
                dead = True
            elif loc and loc.startswith("https://gemini.google.com/share/"):
                eff_url = loc
        return {
            "kind": "gemini",
            "short_host": "g.co" if short_host else "gemini.google.com",
            "sid": raw_sid,
            "url": eff_url,
            "original_url": orig_url,
            "smstidx": -1,
            "turn_prompt": f"gemini:{raw_sid}",
            "root_prompt": f"gemini:{raw_sid}",
            "dead_error": dead,
        }

    sid = raw_sid
    code, loc = _hop1_location_with_status(f"https://www.google.com/share.google?q=aimode/{sid}")
    if (not loc or "smstidx=" not in loc) and len(raw_sid) > 17:
        code_trim, loc_trim = _hop1_location_with_status(f"https://www.google.com/share.google?q=aimode/{raw_sid[:17]}")
        if loc_trim and ("smstidx=" in loc_trim or "shmd=" in loc_trim):
            sid, code, loc = raw_sid[:17], code_trim, loc_trim
    url = f"https://share.google/aimode/{sid}"
    if _is_dead_share_location(code, loc):
        return {
            "kind": "aimode",
            "sid": sid,
            "url": url,
            "smstidx": -1,
            "turn_prompt": "",
            "root_prompt": "",
            "dead_error": True,
            "error_location": loc or f"HTTP {code}",
        }
    if not loc:
        return {"kind": "aimode", "sid": sid, "url": url, "smstidx": -1, "turn_prompt": "", "root_prompt": "", "dead_error": False}
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    idx_raw = (qs.get("smstidx") or ["-1"])[0]
    idx = int(idx_raw) if idx_raw.lstrip("-").isdigit() else -1
    turn_p = (qs.get("q") or [""])[0].strip()
    root_p = turn_p
    shmd = (qs.get("shmd") or [""])[0]
    if shmd:
        t_dec, r_dec = decode_shmd_prompts(shmd)
        turn_p = t_dec or turn_p
        root_p = r_dec or turn_p or root_p
    return {
        "kind": "aimode",
        "sid": sid,
        "url": url,
        "smstidx": idx,
        "turn_prompt": turn_p,
        "root_prompt": root_p or sid,
        "dead_error": False,
    }


def parse_links(raw_text: str) -> list[tuple[str, str]]:
    spaced = re.sub(r"(?=https?://)", " ", raw_text or "")
    pat = re.compile(
        r"https?://(?:www\.)?(?:"
        r"share\.google/aimode/(?P<aimode>[A-Za-z0-9_-]{6,80})"
        r"|gemini\.google\.com/share/(?P<gemini>[A-Za-z0-9_-]{6,80})"
        r"|g\.co/gemini/share/(?P<gemini_short>[A-Za-z0-9_-]{6,80})"
        r")"
    )
    seen, out = set(), []
    for m in pat.finditer(spaced):
        if m.group("aimode") == "PASTE_LINKS_HERE":
            continue
        if m.group("aimode"):
            item = ("aimode", m.group("aimode"))
        elif m.group("gemini_short"):
            item = ("gemini_short", m.group("gemini_short"))
        else:
            item = ("gemini", m.group("gemini"))
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def inspect_and_group_links(raw_text: str, force_every_link: bool = False) -> tuple[list[dict], list[list[dict]]]:
    targets = parse_links(raw_text)
    if not targets:
        return [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
        metas = list(pool.map(lambda t: inspect_target(t[0], t[1]), targets))

    groups: list[list[dict]] = []
    group_branch_nums: list[int] = []
    root_branch_counts: dict[str, int] = {}

    for m in metas:
        if m.get("dead_error"):
            groups.append([dict(m)])
            group_branch_nums.append(1)
            continue
        if force_every_link:
            groups.append([dict(m, forced_separate=True)])
            group_branch_nums.append(1)
            continue
        placed = False
        norm_root = normalize_prompt_key(m.get("root_prompt", ""))
        if m["kind"] == "aimode" and m["smstidx"] >= 0 and norm_root:
            for grp in groups:
                if (
                    not grp[0].get("dead_error")
                    and grp[0]["kind"] == "aimode"
                    and grp[0]["smstidx"] >= 0
                    and normalize_prompt_key(grp[0].get("root_prompt", "")) == norm_root
                    and all(x["smstidx"] != m["smstidx"] for x in grp)
                ):
                    grp.append(dict(m))
                    placed = True
                    break
        if not placed:
            b_num = 1
            item_copy = dict(m)
            if norm_root and m["kind"] == "aimode" and m["smstidx"] >= 0:
                b_num = root_branch_counts.get(norm_root, 0) + 1
                root_branch_counts[norm_root] = b_num
                item_copy = dict(item_copy, branch_number=b_num, fork_smstidx=m["smstidx"] if b_num > 1 else None)
            groups.append([item_copy])
            group_branch_nums.append(b_num)

    if not force_every_link:
        root_totals: dict[str, int] = {}
        for grp in groups:
            if len(grp) > 1 and all(x["smstidx"] >= 0 for x in grp):
                grp.sort(key=lambda x: x["smstidx"])
            nr = normalize_prompt_key(grp[0].get("root_prompt", ""))
            if grp[0]["kind"] == "aimode" and not grp[0].get("dead_error") and nr:
                root_totals[nr] = root_totals.get(nr, 0) + 1

        for grp, b_idx in zip(groups, group_branch_nums):
            nr = normalize_prompt_key(grp[0].get("root_prompt", ""))
            total_b = root_totals.get(nr, 1)
            if total_b > 1:
                for item in grp:
                    item["branch_number"] = b_idx
                    item["branch_total"] = total_b

    return metas, groups


def _prompt_matches_markdown(turn_prompt: str, norm_md: str) -> bool:
    probe = re.sub(r"\W+", " ", turn_prompt or "", flags=re.UNICODE).strip().lower()[:42]
    return (not probe) or (probe in norm_md)


async def render_markdown(
    context,
    item: dict,
    headed: bool = False,
    target_turn_idx: int | None = None,
    extra_scroll_rounds: int = 0,
) -> tuple[bool, str, int]:
    if item.get("dead_error"):
        reason = item.get("error_location") or "share.google/error"
        return (
            False,
            f"> **[DEAD / EXPIRED SHARE LINK]** `{item['url']}` redirected to `{reason}` at Hop 1 (link expired, deleted, or invalid).\n",
            0,
        )
    page = await context.new_page()
    try:
        await page.goto(item["url"], wait_until="domcontentloaded", timeout=45000)
        for txt in ("Accept all", "Alles accepteren", "I agree", "Akkoord", "Reject all", "Alles afwijzen"):
            btn = page.locator(f"button:has-text('{txt}')").first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(1200)
                break
        if "share.google/error" in page.url:
            return (
                False,
                f"> **[DEAD / EXPIRED SHARE LINK]** `{item['url']}` resolved to `{page.url}` (expired or revoked share link).\n",
                0,
            )
        if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
            if headed:
                print(f"  [ACTION] Solve CAPTCHA in opened browser window for {item['sid']} (waiting up to 120s)...")
                for _ in range(60):
                    await page.wait_for_timeout(2000)
                    if "/sorry/" not in page.url and await page.locator("form#captcha-form").count() == 0:
                        break
            if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
                return (
                    False,
                    f"> CAPTCHA (`/sorry/`) hit on `{item['url']}` -- configure Option A (`RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL`), Option B (self-hosted residential), Smart-Paste, or Option D F12 Console / Bookmarklet.\n",
                    0,
                )
        try:
            await page.wait_for_selector(
                'div[data-subtree="aimc"], share-turn-viewer, [data-container-id="main-col"], main, #search',
                timeout=25000,
            )
        except Exception:
            pass
        expected_turns = (item.get("smstidx", -1) + 1) if item.get("smstidx", -1) >= 0 else 1
        stable, prev_sig = 0, (-1, -1)
        max_rounds = 25 + max(0, extra_scroll_rounds)
        for _ in range(max_rounds):
            await page.wait_for_timeout(1100)
            m = await page.evaluate(SCROLL_AND_MEASURE_JS)
            sig = (int(m.get("turns", 0)), int(m.get("len", 0)))
            if sig[1] > 200 and sig == prev_sig and (sig[0] >= expected_turns or stable >= 3):
                stable += 1
                if stable >= 3:
                    break
            else:
                stable = 0
            prev_sig = sig
        await page.wait_for_timeout(450)
        arg_idx = target_turn_idx if (target_turn_idx is not None and target_turn_idx >= 0) else -1
        dom_res = await page.evaluate(DOM_TO_MD_JS, arg_idx)
        if isinstance(dom_res, dict):
            return True, str(dom_res.get("markdown") or ""), int(dom_res.get("turnCount") or 0)
        return True, str(dom_res or ""), 0
    finally:
        await page.close()


def format_thread_markdown(
    idx: int,
    grp: list[dict],
    head_md: str,
    backfills: list[str] | None = None,
    unverified_turns: list[int] | None = None,
) -> str:
    head = grp[-1]
    if head.get("dead_error"):
        return (
            f"## Thread {idx} [DEAD / EXPIRED LINK]: {head['sid']}\n"
            f"- **Link:** {head.get('original_url') or head['url']}\n"
            f"- **Status:** Expired or invalid (`{head.get('error_location') or 'share.google/error'}`)\n\n"
            f"{(head_md or '').strip()}\n"
        )
    present = {x["smstidx"] for x in grp if x["smstidx"] >= 0}
    missing = [i for i in range(head["smstidx"] + 1) if i not in present] if (head["smstidx"] > 0 and not head.get("forced_separate")) else []
    branch_total = int(head.get("branch_total") or 1)
    branch_num = int(head.get("branch_number") or 1)
    branch_badge = f" [Branch {branch_num}/{branch_total}]" if branch_total > 1 else ""
    fork_note = (
        f"- **Fork / Branch detected:** Branch `{branch_num}` of `{branch_total}` sharing the same root prompt.\n"
        if branch_total > 1
        else ""
    )
    gap_warn = (
        f"- **Note (`smstidx` gap in pasted links):** No separate link was pasted for 0-based turn(s) `{missing}` (`0..{head['smstidx']}` = {head['smstidx'] + 1} turns). Cumulative head extraction covers intermediate turns present on the head page.\n"
        if missing
        else ""
    )
    unver_warn = (
        f"- **Warning (unverified turn prompt(s) in DOM):** Turn index(es) `{unverified_turns}` could not be text-matched after deep scroll + backfill; inspect lazy turns manually.\n"
        if unverified_turns
        else ""
    )
    hdr = (
        f"## Thread {idx}{branch_badge}: {(head['root_prompt'] or head['sid'])[:140]}\n"
        f"- **Head link (`smstidx={head['smstidx']}`):** {head.get('original_url') or head['url']}\n"
        f"- **Pasted links ({len(grp)}):** "
        + ", ".join(f"`{x['sid']}` (idx={x['smstidx']})" for x in grp)
        + "\n"
        + fork_note
        + gap_warn
        + unver_warn
        + "\n"
    )
    bf = ("\n---\n".join(backfills) + "\n---\n") if backfills else ""
    return hdr + bf + (head_md or "").strip() + "\n"


def should_write_detailed_step_summary(mode: str | None = None, repo_is_private_env: str | None = None) -> tuple[bool, bool]:
    """Returns (write_any_summary, include_private_thread_titles)."""
    eff_mode = (mode or os.environ.get("WRITE_STEP_SUMMARY") or "auto").strip().lower()
    if eff_mode in ("false", "0", "no", "off"):
        return False, False
    is_priv = (repo_is_private_env if repo_is_private_env is not None else os.environ.get("REPO_IS_PRIVATE", "")).strip().lower() == "true"
    if eff_mode in ("true", "1", "yes", "always"):
        return True, True
    # "auto": write summary, but ONLY include private prompts/URLs when repository is strictly private
    return True, is_priv


def write_export_bundle(
    out_dir: str,
    metas: list[dict],
    groups: list[list[dict]],
    thread_markdowns: list[str],
    unwrap_goto: bool = True,
    step_summary_mode: str = "auto",
    captcha_threads: list[int] | None = None,
) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    live_groups = [g for g in groups if not g[-1].get("dead_error")]
    lead_source = (live_groups[0][0] if live_groups else groups[0][0])
    lead_slug = make_slug(lead_source.get("root_prompt") or lead_source.get("sid") or "share_export")
    dead_count = sum(1 for m in metas if m.get("dead_error"))
    captcha_count = len(captcha_threads or [])
    cap_suffix = f" | CAPTCHA-blocked threads: {captcha_count}" if captcha_count > 0 else ""
    sections = [
        f"# Google Share Batch Export ({ts} UTC)\n\n"
        f"Links pasted: {len(metas)} | Distinct threads/branches: {len(groups)} | Dead/expired links: {dead_count}{cap_suffix}\n"
    ]
    written_md_paths: list[str] = []
    total_unwrapped = 0
    for idx, (grp, raw_full_md) in enumerate(zip(groups, thread_markdowns), 1):
        full_md = raw_full_md
        if unwrap_goto:
            full_md, n_unw = unwrap_google_goto_links(full_md)
            total_unwrapped += n_unw
        head = grp[-1]
        slug = make_slug(head.get("root_prompt") or head["sid"], f"thread_{idx:02d}")
        per_path = os.path.join(out_dir, f"thread_{idx:02d}_{slug}_{ts}.md")
        with open(per_path, "w", encoding="utf-8") as f:
            f.write(full_md)
        written_md_paths.append(per_path)
        sections.append(full_md)
    combined_name = f"{lead_slug}_{ts}.md" if len(groups) == 1 else f"{lead_slug}_plus_{len(groups) - 1}_more_{ts}.md"
    combined_path = os.path.join(out_dir, combined_name)
    with open(combined_path, "w", encoding="utf-8") as f:
        f.write("\n\n================================================================================\n\n".join(sections))
    zip_base = combined_name[:-3]
    zip_path = os.path.join(out_dir, f"{zip_base}.zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(combined_path, arcname=os.path.basename(combined_path))
        if len(written_md_paths) > 1:
            for p in written_md_paths:
                zf.write(p, arcname=os.path.basename(p))
    do_write_sum, include_private_details = should_write_detailed_step_summary(step_summary_mode)
    public_safe_artifact = zip_base if include_private_details else f"share_export_{ts}"
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"artifact_name={public_safe_artifact}\n")
            f.write(f"combined_md={combined_path}\n")
            f.write(f"zip_path={zip_path}\n")
    gh_sum = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_sum and do_write_sum:
        with open(gh_sum, "a", encoding="utf-8") as f:
            f.write(f"### Google Share Export (`{public_safe_artifact}`)\n")
            sum_cap = f" | **CAPTCHA-blocked:** {captcha_count}" if captcha_count > 0 else ""
            f.write(f"- **Links pasted:** {len(metas)} | **Threads/branches:** {len(groups)} | **Dead links:** {dead_count}{sum_cap} | **Unwrapped `/goto` citations:** {total_unwrapped}\n")
            if captcha_count > 0:
                f.write(
                    f"- **Warning:** Google `/sorry/` CAPTCHA blocked {captcha_count} thread(s) on this runner IP. "
                    "Configure `RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL`, use `runner_mode: self-hosted`, or extract locally / via `bookmarklet.js`.\n"
                )
            if include_private_details:
                for i, grp in enumerate(groups, 1):
                    h = grp[-1]
                    f.write(f"  - Thread {i}: `smstidx={h['smstidx']}` — {(h.get('root_prompt') or h['sid'])[:80]}\n")
            else:
                f.write("- _Thread prompts & share URLs omitted from public Step Summary (`WRITE_STEP_SUMMARY=auto` public-fork privacy guard). Download the ZIP artifact above._\n")
    return {
        "combined_path": combined_path,
        "combined_name": combined_name,
        "zip_path": zip_path,
        "zip_name": os.path.basename(zip_path),
        "artifact_name": zip_base,
        "thread_paths": written_md_paths,
        "unwrapped_goto_count": total_unwrapped,
        "dead_count": dead_count,
    }


def _default_profile_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
    return os.path.join(base, "google-cant-read-google", "pw-profile")


async def run_batch_to_dir(
    raw_text: str,
    out_dir: str,
    force_every_link: bool = False,
    headed: bool = False,
    user_data_dir: str = "",
    proxy_url: str = "",
    cdp_url: str = "",
    unwrap_goto: bool = True,
    step_summary_mode: str = "auto",
) -> dict | None:
    print("[1/3] Hop-1 inspection of pasted link(s) (0 CAPTCHA risk)...")
    metas, groups = inspect_and_group_links(raw_text, force_every_link=force_every_link)
    if not metas:
        print("No share.google/aimode or gemini.google.com/share links found.", file=sys.stderr)
        return None
    for m in metas:
        status_tag = " [DEAD: share.google/error]" if m.get("dead_error") else ""
        print(f"  - {m['kind']}:{m['sid']}{status_tag} | smstidx={m['smstidx']} | prompt={m['turn_prompt'][:70]!r}")
    print(f"[2/3] Detected {len(groups)} distinct thread(s) / branch(es).")

    eff_cdp = (cdp_url or os.environ.get("PLAYWRIGHT_CDP_URL") or "").strip()
    eff_proxy_raw = (proxy_url or os.environ.get("RESIDENTIAL_PROXY_URL") or "").strip()
    proxy_cfg = parse_proxy_config(eff_proxy_raw) if eff_proxy_raw else None
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

    thread_mds: list[str] = []
    captcha_threads: list[int] = []

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && playwright install chromium "
            "(or use $0.00 Browser Smart-Paste / Option D F12 Console Paste)."
        ) from exc

    async with async_playwright() as p:
        direct_browser = None
        direct_ctx = None
        aimode_remote_browser = None
        aimode_ctx = None
        try:
            if headed:
                prof = user_data_dir or _default_profile_dir()
                os.makedirs(prof, exist_ok=True)
                launch_kw = dict(
                    user_data_dir=prof,
                    headless=False,
                    viewport={"width": 1440, "height": 900},
                    args=["--disable-blink-features=AutomationControlled"],
                )
                if proxy_cfg:
                    launch_kw["proxy"] = proxy_cfg
                try:
                    direct_ctx = await p.chromium.launch_persistent_context(channel="chrome", **launch_kw)
                    print("[Browser] Using installed Chrome (headed persistent profile)")
                except Exception:
                    direct_ctx = await p.chromium.launch_persistent_context(**launch_kw)
                    print("[Browser] Using Playwright Chromium (headed persistent profile)")
                aimode_ctx = direct_ctx
            else:
                direct_browser = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
                direct_ctx = await direct_browser.new_context(viewport={"width": 1440, "height": 900}, user_agent=ua)
                if eff_cdp:
                    print(f"[Option A] Connecting remote browser for share.google/aimode via CDP ({redact_url(eff_cdp)})")
                    if eff_cdp.startswith(("ws://", "wss://")) and "playwright" in eff_cdp.lower():
                        aimode_remote_browser = await p.chromium.connect(eff_cdp)
                    else:
                        aimode_remote_browser = await p.chromium.connect_over_cdp(eff_cdp)
                    aimode_ctx = await aimode_remote_browser.new_context(viewport={"width": 1440, "height": 900}, user_agent=ua)
                elif proxy_cfg:
                    print(f"[Option A] Routing share.google/aimode Hop-2 loads via residential proxy ({redact_url(eff_proxy_raw)})")
                    aimode_ctx = await direct_browser.new_context(
                        viewport={"width": 1440, "height": 900},
                        user_agent=ua,
                        proxy=proxy_cfg,
                    )
                else:
                    print("[Option B / Direct] Rendering via direct residential/host IP")
                    aimode_ctx = direct_ctx

            for idx, grp in enumerate(groups, 1):
                head = grp[-1]
                if head.get("dead_error"):
                    _, dead_md, _ = await render_markdown(direct_ctx, head, headed=headed)
                    thread_mds.append(format_thread_markdown(idx, grp, dead_md))
                    continue

                ctx = aimode_ctx if head["kind"] == "aimode" else direct_ctx
                print(f"[3/3] Rendering thread {idx}/{len(groups)}: {head['url']} (smstidx={head['smstidx']}, covers {len(grp)} link(s))...")
                ok, head_md, turn_cnt = await render_markdown(ctx, head, headed=headed)
                expected_turns = (head["smstidx"] + 1) if head["smstidx"] >= 0 else 1

                # FIX-03: Verify final turn grp[-1] prompt & expected turn count; retry with extra scroll rounds if truncated
                norm_md = re.sub(r"\W+", " ", head_md, flags=re.UNICODE).lower()
                if ok and head["kind"] == "aimode" and (
                    not _prompt_matches_markdown(head.get("turn_prompt", ""), norm_md)
                    or (head["smstidx"] >= 0 and turn_cnt > 0 and turn_cnt < expected_turns)
                ):
                    print(f"  [RETRY] Head turn smstidx={head['smstidx']} incomplete ({turn_cnt}/{expected_turns} turns); running deep-scroll retry...")
                    ok2, head_md2, turn_cnt2 = await render_markdown(ctx, head, headed=headed, extra_scroll_rounds=15)
                    if ok2 and len(head_md2) >= len(head_md):
                        ok, head_md, turn_cnt = ok2, head_md2, turn_cnt2
                        norm_md = re.sub(r"\W+", " ", head_md, flags=re.UNICODE).lower()

                if ok:
                    print(f"  [OK] Extracted {len(head_md):,} chars ({turn_cnt} turn container(s)) from {head['sid']} (smstidx={head['smstidx']})")
                else:
                    captcha_threads.append(idx)
                    print(f"  [WARN] CAPTCHA (/sorry/) or block on {head['sid']}")

                backfills: list[str] = []
                unverified: list[int] = []
                if ok:
                    for earlier in grp[:-1]:
                        if not _prompt_matches_markdown(earlier.get("turn_prompt", ""), norm_md):
                            print(f"  -> Backfilling single turn smstidx={earlier['smstidx']} ({earlier['sid']})...")
                            ok_sub, sub_md, _ = await render_markdown(
                                ctx,
                                earlier,
                                headed=headed,
                                target_turn_idx=earlier["smstidx"] if earlier["smstidx"] >= 0 else None,
                            )
                            if ok_sub and sub_md.strip():
                                backfills.append(
                                    f"### Backfilled Turn `smstidx={earlier['smstidx']}` (`{earlier['url']}`)\n"
                                    f"**Prompt:** {earlier['turn_prompt']}\n\n{sub_md}\n"
                                )
                            else:
                                unverified.append(earlier["smstidx"])
                    if not _prompt_matches_markdown(head.get("turn_prompt", ""), norm_md):
                        unverified.append(head["smstidx"])

                thread_mds.append(format_thread_markdown(idx, grp, head_md, backfills, unverified_turns=unverified or None))
        finally:
            for obj in (aimode_ctx if aimode_ctx is not direct_ctx else None, direct_ctx, aimode_remote_browser, direct_browser):
                if obj is not None:
                    try:
                        await obj.close()
                    except Exception:
                        pass

    res = write_export_bundle(
        out_dir,
        metas,
        groups,
        thread_mds,
        unwrap_goto=unwrap_goto,
        step_summary_mode=step_summary_mode,
        captcha_threads=captcha_threads,
    )
    live_threads = sum(1 for g in groups if not g[-1].get("dead_error"))
    clean_count = max(0, live_threads - len(captcha_threads))
    all_captcha_blocked = live_threads > 0 and len(captcha_threads) == live_threads
    res["captcha_threads"] = captcha_threads
    res["live_threads"] = live_threads
    res["clean_count"] = clean_count
    res["total_threads"] = len(groups)
    res["all_captcha_blocked"] = all_captcha_blocked
    res["groups"] = groups
    print(
        f"DONE ({res['clean_count']}/{live_threads} live threads clean, {len(captcha_threads)} CAPTCHA, "
        f"{res['dead_count']} dead, {res['unwrapped_goto_count']} /goto citations unwrapped) -> {res['combined_path']} | ZIP -> {res['zip_path']}"
    )
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Batch-extract Google AI Mode & Gemini share links to Markdown + ZIP.")
    ap.add_argument("--input-file", default="", help="Path to text file with links (else reads SHARE_LINKS_RAW env or stdin).")
    ap.add_argument("--out-dir", default="exports", help="Output folder for Markdown and ZIP files.")
    ap.add_argument("--force-every-link", action="store_true", help="Render every link without smstidx thread grouping.")
    ap.add_argument("--headed", action="store_true", help="Use visible Chrome/Chromium with persistent profile (local desktop fallback).")
    ap.add_argument("--user-data-dir", default="", help="Custom Chromium profile directory when using --headed.")
    ap.add_argument("--proxy", default="", help="Option A residential/ISP proxy URL for share.google/aimode (else RESIDENTIAL_PROXY_URL).")
    ap.add_argument("--cdp-url", default="", help="Option A remote Scraping Browser CDP/WS endpoint (else PLAYWRIGHT_CDP_URL).")
    ap.add_argument("--no-unwrap-goto", action="store_true", help="Skip unwrapping google.com/goto?url=CAES... redirect links.")
    ap.add_argument("--step-summary", default=os.environ.get("WRITE_STEP_SUMMARY", "auto"), choices=["auto", "true", "false"], help="GitHub Step Summary privacy mode.")
    ap.add_argument("--allow-captcha-stub", action="store_true", help="Exit 0 even if every live thread was blocked by Google /sorry/ CAPTCHA.")
    ap.add_argument("--print-f12-script", action="store_true", help="Print the Option D F12 DevTools Console JavaScript extractor and exit.")
    ap.add_argument("--print-bookmarklet", action="store_true", help="Print the Option D javascript:... bookmarklet URI and exit.")
    args = ap.parse_args()
    if args.print_f12_script:
        print(get_f12_console_script())
        return 0
    if args.print_bookmarklet:
        print(build_bookmarklet_uri())
        return 0
    if args.input_file:
        with open(args.input_file, "r", encoding="utf-8") as f:
            raw = f.read()
    elif os.environ.get("SHARE_LINKS_RAW"):
        raw = os.environ["SHARE_LINKS_RAW"]
    else:
        raw = sys.stdin.read()
    res = asyncio.run(
        run_batch_to_dir(
            raw,
            args.out_dir,
            force_every_link=args.force_every_link,
            headed=args.headed,
            user_data_dir=args.user_data_dir,
            proxy_url=args.proxy,
            cdp_url=args.cdp_url,
            unwrap_goto=not args.no_unwrap_goto,
            step_summary_mode=args.step_summary,
        )
    )
    if not res:
        return 1
    if res.get("all_captcha_blocked") and not args.allow_captcha_stub:
        print(
            "[ERROR] All live thread(s) were blocked by Google /sorry/ CAPTCHA on Hop 2 — only stub error Markdown was written.\n"
            "Use one of these paths instead:\n"
            "  - Option B (home/residential IP): run locally (add --headed if challenged) and leave --force-every-link OFF.\n"
            "  - Option D ($0.00, fastest): open each cumulative head link in your browser and paste bookmarklet.js into F12 -> Console.\n"
            "  - Option C ($0.00 Smart-Paste): use web_app.py or offline aimode_cloud_extractor_widget.html.\n"
            "  - Option A (cloud IP): set RESIDENTIAL_PROXY_URL or PLAYWRIGHT_CDP_URL.\n"
            "(Pass --allow-captcha-stub to exit 0 anyway.)",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
