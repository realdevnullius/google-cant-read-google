# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""Batch-extract Google AI Mode (share.google/aimode/<ID>) & Gemini share links to Markdown + 1 ZIP.

Supports:
- Option A (Public Cloud): --proxy / RESIDENTIAL_PROXY_URL or --cdp-url / PLAYWRIGHT_CDP_URL
  (routes ONLY deduplicated share.google/aimode Hop-2 loads through proxy/CDP; Hop-1 shmd,
  gemini.google.com/share, and google.com/goto citation unwrapping run direct at $0.00).
- Option B (Self-Hosted / Residential): direct headless or --headed persistent Chrome profile.
"""
import argparse, asyncio, base64, concurrent.futures, datetime, gzip, os, re, sys, urllib.error, urllib.parse, urllib.request, zipfile

SID_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}$")
GOTO_URL_RE = re.compile(r"https://(?:www\.)?google\.com/goto\?url=[A-Za-z0-9_%+-]+(?:&[A-Za-z0-9_=%+-]*)?")

SCROLL_AND_MEASURE_JS = r"""async () => {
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
      sc.scrollTop = sc.scrollHeight;
      await new Promise(r => setTimeout(r, 120));
      sc.scrollTop = 0;
    } catch {}
  }
  window.scrollTo(0, document.body ? document.body.scrollHeight : 0);
  await new Promise(r => setTimeout(r, 120));
  window.scrollTo(0, 0);
  for (const b of document.querySelectorAll('button, [role="button"]')) {
    const lbl = (b.innerText || b.getAttribute('aria-label') || '').trim();
    if (expandRe.test(lbl)) {
      try { b.click(); } catch {}
    }
  }
  const turns = document.querySelectorAll('div[data-subtree="aimc"], share-turn-viewer').length;
  const len = (document.body && document.body.innerText) ? document.body.innerText.length : 0;
  return { turns, len };
}"""

DOM_TO_MD_JS = r"""() => {
  function findLCA(nodes) {
    const arr = Array.from(nodes || []).filter(Boolean);
    if (!arr.length) return null;
    if (arr.length === 1) return arr[0];
    let cur = arr[0];
    while (cur && cur !== document.documentElement) {
      if (arr.every(n => cur.contains(n))) return cur;
      cur = cur.parentElement;
    }
    return document.body;
  }
  const turnSets = [
    document.querySelectorAll('share-turn-viewer'),
    document.querySelectorAll('[data-container-id="main-col"]'),
    document.querySelectorAll('div[data-subtree="aimc"]'),
    document.querySelectorAll('[data-subtree^="aim"]'),
  ];
  let root = null;
  for (const s of turnSets) {
    if (s && s.length > 1) { root = findLCA(s); break; }
  }
  if (!root) {
    for (const s of turnSets) {
      if (s && s.length === 1) {
        const p = s[0].parentElement;
        root = (p && p !== document.body && (p.innerText || '').length > (s[0].innerText || '').length + 80) ? p : s[0];
        break;
      }
    }
  }
  if (!root) {
    root = document.querySelector('main') || document.querySelector('#search') || document.body;
  }
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'BUTTON', 'NAV', 'HEADER', 'FOOTER', 'FORM']);
  const TURN_SEL = 'div[data-subtree="aimc"], share-turn-viewer';
  function cleanHref(href) {
    if (!href) return '';
    const trimmed = href.trim();
    if (/^(javascript|data|vbscript):/i.test(trimmed)) return '';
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
  function walk(node) {
    if (!node) return '';
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (SKIP.has(tag)) return '';
    if (node.getAttribute('aria-hidden') === 'true') return '';
    const st = window.getComputedStyle(node);
    if (st && (st.display === 'none' || st.visibility === 'hidden')) return '';
    if (tag === 'BR') return '\n';
    if (tag === 'HR') return '\n\n---\n\n';
    if (tag === 'PRE') {
      const codeEl = node.querySelector('code');
      const cls = (codeEl && codeEl.className) || '';
      const m = cls.match(/language-([a-z0-9_+-]+)/i);
      const safeLang = m ? m[1] : '';
      return `\n\n\`\`\`${safeLang}\n${(node.innerText || '').replace(/\n+$/, '')}\n\`\`\`\n\n`;
    }
    if (tag === 'CODE') return `\`${(node.innerText || '').trim()}\``;
    if (tag === 'TABLE') {
      const rows = Array.from(node.querySelectorAll('tr')).map(tr =>
        Array.from(tr.querySelectorAll('th,td')).map(td =>
          (td.innerText || '').trim().replace(/\|/g, '\\|').replace(/\s*\n+\s*/g, ' <br> ')
        )
      ).filter(r => r.length > 0);
      if (!rows.length) return '';
      const w = Math.max(...rows.map(r => r.length));
      const pad = r => r.concat(Array(w - r.length).fill(''));
      const hdr = pad(rows[0]);
      const out = ['| ' + hdr.join(' | ') + ' |', '| ' + hdr.map(() => '---').join(' | ') + ' |'];
      for (const r of rows.slice(1)) out.push('| ' + pad(r).join(' | ') + ' |');
      return '\n\n' + out.join('\n') + '\n\n';
    }
    let inner = '';
    for (const c of node.childNodes) inner += walk(c);
    if (/^H[1-6]$/.test(tag)) {
      const t = inner.trim().replace(/\s*\n+\s*/g, ' ');
      return t ? `\n\n${'#'.repeat(Number(tag[1]))} ${t}\n\n` : '';
    }
    if (tag === 'A') {
      const href = cleanHref(node.getAttribute('href') || '');
      const t = inner.trim().replace(/\s+/g, ' ');
      if (!t && !href) return '';
      if (!href) return t;
      return `[${t || href}](${href})`;
    }
    if (tag === 'STRONG' || tag === 'B') return inner.trim() ? ` **${inner.trim()}** ` : '';
    if (tag === 'EM' || tag === 'I') return inner.trim() ? ` *${inner.trim()}* ` : '';
    if (tag === 'LI') return `\n- ${inner.trim().replace(/\n+/g, '\n  ')}`;
    if (tag === 'UL' || tag === 'OL') return `\n${inner}\n`;
    if (tag === 'BLOCKQUOTE') return `\n\n> ${inner.trim().replace(/\n/g, '\n> ')}\n\n`;
    if (node.matches && node.matches(TURN_SEL) && node !== root) {
      return `\n\n---\n\n${inner.trim()}\n\n`;
    }
    if (tag === 'P' || tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE') return `\n\n${inner.trim()}\n\n`;
    return inner;
  }
  return walk(root).replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').replace(/^(---\n\n)+/, '').trim();
}"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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


def _hop1_location(sid: str) -> str:
    if not SID_RE.match(sid):
        return ""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(
        f"https://www.google.com/share.google?q=aimode/{sid}",
        headers={"User-Agent": "curl/8.5.0"},
    )
    try:
        opener.open(req, timeout=12)
        return ""
    except urllib.error.HTTPError as e:
        return e.headers.get("Location", "") if e.code in (301, 302, 303, 307, 308) else ""
    except Exception:
        return ""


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


def inspect_target(kind: str, raw_sid: str) -> dict:
    if not SID_RE.match(raw_sid):
        raise ValueError(f"Invalid share ID: {raw_sid!r}")
    if kind == "gemini":
        url = f"https://gemini.google.com/share/{raw_sid}"
        return {"kind": "gemini", "sid": raw_sid, "url": url, "smstidx": -1, "turn_prompt": f"gemini:{raw_sid}", "root_prompt": f"gemini:{raw_sid}"}
    sid = raw_sid
    loc = _hop1_location(sid)
    if (not loc or "smstidx=" not in loc) and len(raw_sid) > 17:
        loc_trim = _hop1_location(raw_sid[:17])
        if loc_trim and ("smstidx=" in loc_trim or "shmd=" in loc_trim):
            sid, loc = raw_sid[:17], loc_trim
    url = f"https://share.google/aimode/{sid}"
    if not loc:
        return {"kind": "aimode", "sid": sid, "url": url, "smstidx": -1, "turn_prompt": "", "root_prompt": ""}
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    idx_raw = (qs.get("smstidx") or ["-1"])[0]
    idx = int(idx_raw) if idx_raw.lstrip("-").isdigit() else -1
    turn_p = (qs.get("q") or [""])[0].strip()
    root_p = turn_p
    shmd = (qs.get("shmd") or [""])[0]
    if shmd:
        try:
            raw = gzip.decompress(base64.urlsafe_b64decode(shmd + "=" * (-len(shmd) % 4)))
            inner = _parse_pb_bytes(_parse_pb_bytes(raw).get(1, [b""])[0])
            turn_p = inner.get(1, [b""])[0].decode("utf-8", "replace").strip() or turn_p
            root_p = inner.get(5, [b""])[0].decode("utf-8", "replace").strip() or turn_p or root_p
        except Exception:
            pass
    return {"kind": "aimode", "sid": sid, "url": url, "smstidx": idx, "turn_prompt": turn_p, "root_prompt": root_p or sid}


def parse_links(raw_text: str) -> list[tuple[str, str]]:
    spaced = re.sub(r"(?=https?://)", " ", raw_text or "")
    pat = re.compile(
        r"https?://(?:www\.)?(?:"
        r"share\.google/aimode/(?P<aimode>[A-Za-z0-9_-]{6,80})"
        r"|(?:gemini\.google\.com|g\.co/gemini)/share/(?P<gemini>[A-Za-z0-9_-]{6,80})"
        r")"
    )
    seen, out = set(), []
    for m in pat.finditer(spaced):
        if m.group("aimode") == "PASTE_LINKS_HERE":
            continue
        item = ("aimode", m.group("aimode")) if m.group("aimode") else ("gemini", m.group("gemini"))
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
    for m in metas:
        placed = False
        if not force_every_link and m["kind"] == "aimode" and m["smstidx"] >= 0 and m["root_prompt"]:
            for grp in groups:
                if (
                    grp[0]["kind"] == "aimode"
                    and grp[0]["smstidx"] >= 0
                    and grp[0]["root_prompt"][:120] == m["root_prompt"][:120]
                    and all(x["smstidx"] != m["smstidx"] for x in grp)
                ):
                    grp.append(m)
                    placed = True
                    break
        if not placed:
            groups.append([m])
    for grp in groups:
        if len(grp) > 1 and all(x["smstidx"] >= 0 for x in grp):
            grp.sort(key=lambda x: x["smstidx"])
    return metas, groups


async def render_markdown(context, item: dict, headed: bool = False) -> tuple[bool, str]:
    page = await context.new_page()
    try:
        await page.goto(item["url"], wait_until="domcontentloaded", timeout=45000)
        for txt in ("Accept all", "Alles accepteren", "I agree", "Akkoord", "Reject all", "Alles afwijzen"):
            btn = page.locator(f"button:has-text('{txt}')").first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(1200)
                break
        if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
            if headed:
                print(f"  [ACTION] Solve CAPTCHA in opened browser window for {item['sid']} (waiting up to 120s)...")
                for _ in range(60):
                    await page.wait_for_timeout(2000)
                    if "/sorry/" not in page.url and await page.locator("form#captcha-form").count() == 0:
                        break
            if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
                return False, f"> CAPTCHA (`/sorry/`) hit on `{item['url']}` -- configure Option A (`RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL`), Option B (self-hosted residential), or use Smart-Paste in `web_app.py`.\n"
        try:
            await page.wait_for_selector('div[data-subtree="aimc"], share-turn-viewer, [data-container-id="main-col"], main, #search', timeout=25000)
        except Exception:
            pass
        expected_turns = (item.get("smstidx", -1) + 1) if item.get("smstidx", -1) >= 0 else 1
        stable, prev_sig = 0, (-1, -1)
        for _ in range(25):
            await page.wait_for_timeout(1300)
            m = await page.evaluate(SCROLL_AND_MEASURE_JS)
            sig = (int(m.get("turns", 0)), int(m.get("len", 0)))
            if sig[1] > 200 and sig == prev_sig and (sig[0] >= expected_turns or stable >= 2):
                stable += 1
                if stable >= 3:
                    break
            else:
                stable = 0
            prev_sig = sig
        await page.wait_for_timeout(450)
        return True, await page.evaluate(DOM_TO_MD_JS)
    finally:
        await page.close()


def format_thread_markdown(idx: int, grp: list[dict], head_md: str, backfills: list[str] | None = None) -> str:
    head = grp[-1]
    present = {x["smstidx"] for x in grp if x["smstidx"] >= 0}
    missing = [i for i in range(head["smstidx"] + 1) if i not in present] if head["smstidx"] > 0 else []
    gap_warn = (
        f"- **Note (`smstidx` gap in pasted links):** No separate link was pasted for 0-based turn(s) `{missing}` (`0..{head['smstidx']}` = {head['smstidx'] + 1} turns). Cumulative head extraction covers intermediate turns present on the head page.\n"
        if missing
        else ""
    )
    hdr = (
        f"## Thread {idx}: {(head['root_prompt'] or head['sid'])[:120]}\n"
        f"- **Head link (`smstidx={head['smstidx']}`):** {head['url']}\n"
        f"- **Pasted links ({len(grp)}):** "
        + ", ".join(f"`{x['sid']}` (idx={x['smstidx']})" for x in grp)
        + "\n"
        + gap_warn
        + "\n"
    )
    bf = ("\n---\n".join(backfills) + "\n---\n") if backfills else ""
    return hdr + bf + (head_md or "").strip() + "\n"


def write_export_bundle(
    out_dir: str,
    metas: list[dict],
    groups: list[list[dict]],
    thread_markdowns: list[str],
    unwrap_goto: bool = True,
) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    lead_slug = make_slug(groups[0][0]["root_prompt"] or groups[0][0]["sid"])
    sections = [
        f"# Google Share Batch Export ({ts} UTC)\n\nLinks pasted: {len(metas)} | Distinct threads/branches: {len(groups)}\n"
    ]
    written_md_paths: list[str] = []
    total_unwrapped = 0
    for idx, (grp, raw_full_md) in enumerate(zip(groups, thread_markdowns), 1):
        full_md = raw_full_md
        if unwrap_goto:
            full_md, n_unw = unwrap_google_goto_links(full_md)
            total_unwrapped += n_unw
        head = grp[-1]
        slug = make_slug(head["root_prompt"] or head["sid"], f"thread_{idx:02d}")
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
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"artifact_name={zip_base}\n")
            f.write(f"combined_md={combined_path}\n")
            f.write(f"zip_path={zip_path}\n")
    return {
        "combined_path": combined_path,
        "combined_name": combined_name,
        "zip_path": zip_path,
        "zip_name": os.path.basename(zip_path),
        "artifact_name": zip_base,
        "thread_paths": written_md_paths,
        "unwrapped_goto_count": total_unwrapped,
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
) -> dict | None:
    print("[1/3] Hop-1 inspection of pasted link(s) (0 CAPTCHA risk)...")
    metas, groups = inspect_and_group_links(raw_text, force_every_link=force_every_link)
    if not metas:
        print("No share.google/aimode or gemini.google.com/share links found.", file=sys.stderr)
        return None
    for m in metas:
        print(f"  - {m['kind']}:{m['sid']} | smstidx={m['smstidx']} | prompt={m['turn_prompt'][:70]!r}")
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
        raise RuntimeError("Playwright is not installed. Run: pip install playwright && playwright install chromium (or use $0.00 Browser Smart-Paste Mode).") from exc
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
                ctx = aimode_ctx if head["kind"] == "aimode" else direct_ctx
                print(f"[3/3] Rendering thread {idx}/{len(groups)}: {head['url']} (smstidx={head['smstidx']}, covers {len(grp)} link(s))...")
                ok, head_md = await render_markdown(ctx, head, headed=headed)
                if ok:
                    print(f"  [OK] Extracted {len(head_md):,} chars from {head['sid']} (smstidx={head['smstidx']})")
                else:
                    captcha_threads.append(idx)
                    print(f"  [WARN] CAPTCHA (/sorry/) blocked {head['sid']}")
                norm_md = re.sub(r"\W+", " ", head_md, flags=re.UNICODE).lower()
                backfills: list[str] = []
                if ok:
                    for earlier in grp[:-1]:
                        probe = re.sub(r"\W+", " ", earlier["turn_prompt"], flags=re.UNICODE).strip().lower()[:42]
                        if probe and probe not in norm_md:
                            print(f"  -> Backfilling turn smstidx={earlier['smstidx']} ({earlier['sid']})...")
                            ok_sub, sub_md = await render_markdown(ctx, earlier, headed=headed)
                            if ok_sub and sub_md.strip() != head_md.strip():
                                backfills.append(
                                    f"### Backfilled Turn `smstidx={earlier['smstidx']}` (`{earlier['url']}`)\n"
                                    f"**Prompt:** {earlier['turn_prompt']}\n\n{sub_md}\n"
                                )
                thread_mds.append(format_thread_markdown(idx, grp, head_md, backfills))
        finally:
            for obj in (aimode_ctx if aimode_ctx is not direct_ctx else None, direct_ctx, aimode_remote_browser, direct_browser):
                if obj is not None:
                    try:
                        await obj.close()
                    except Exception:
                        pass

    res = write_export_bundle(out_dir, metas, groups, thread_mds, unwrap_goto=unwrap_goto)
    res["captcha_threads"] = captcha_threads
    res["clean_count"] = len(groups) - len(captcha_threads)
    res["total_threads"] = len(groups)
    print(
        f"DONE ({res['clean_count']}/{len(groups)} threads clean, {len(captcha_threads)} CAPTCHA, "
        f"{res['unwrapped_goto_count']} /goto citations unwrapped) -> {res['combined_path']} | ZIP -> {res['zip_path']}"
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
    args = ap.parse_args()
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
        )
    )
    return 0 if res else 1


if __name__ == "__main__":
    raise SystemExit(main())
