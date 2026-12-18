#!/usr/bin/env python3
# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""Batch-extract Google AI Mode (share.google/aimode/<ID>) & Gemini share links to Markdown + 1 ZIP."""

import argparse, asyncio, base64, datetime, gzip, os, re, sys, urllib.parse, urllib.request, zipfile
from playwright.async_api import async_playwright

DOM_TO_MD_JS = r"""() => {
  const root =
    document.querySelector('div[data-subtree="aimc"]') ||
    document.querySelector('share-turn-viewer') ||
    document.querySelector('[data-container-id="main-col"]') ||
    document.querySelector('main') ||
    document.querySelector('#search') ||
    document.body;
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'BUTTON', 'NAV', 'HEADER', 'FOOTER', 'FORM']);
  function cleanHref(href) {
    if (!href) return '';
    try {
      const u = new URL(href, location.origin);
      if ((u.hostname === 'www.google.com' || u.hostname === 'google.com') && u.pathname === '/url') {
        return u.searchParams.get('q') || u.searchParams.get('url') || href;
      }
      return u.href;
    } catch {
      return href;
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
      const lang = ((codeEl && codeEl.className) || '').replace(/^.*language-([a-z0-9_+-]+).*$/i, '$1');
      const safeLang = lang && lang !== (codeEl && codeEl.className) ? lang : '';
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
      if (!t) return '';
      if (!href || href.startsWith('javascript:') || href.startsWith('#')) return t;
      return `[${t}](${href})`;
    }
    if (tag === 'STRONG' || tag === 'B') return inner.trim() ? ` **${inner.trim()}** ` : '';
    if (tag === 'EM' || tag === 'I') return inner.trim() ? ` *${inner.trim()}* ` : '';
    if (tag === 'LI') return `\n- ${inner.trim().replace(/\n+/g, '\n  ')}`;
    if (tag === 'UL' || tag === 'OL') return `\n${inner}\n`;
    if (tag === 'BLOCKQUOTE') return `\n\n> ${inner.trim().replace(/\n/g, '\n> ')}\n\n`;
    if (tag === 'P' || tag === 'DIV' || tag === 'SECTION' || tag === 'ARTICLE') return `\n\n${inner.trim()}\n\n`;
    return inner;
  }
  return walk(root).replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
}"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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


def make_slug(text: str, fallback: str = "share_export", max_len: int = 44) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", (text or "").strip()).strip("_")
    return (s[:max_len].strip("_") or fallback)


def inspect_target(kind: str, raw_sid: str) -> dict:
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
    spaced = re.sub(r"(?=https?://)", " ", raw_text)
    pat = re.compile(
        r"https?://(?:www\.)?(?:"
        r"share\.google/aimode/(?P<aimode>[A-Za-z0-9_-]+)"
        r"|(?:gemini\.google\.com|g\.co/gemini)/share/(?P<gemini>[A-Za-z0-9_-]+)"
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


async def render_markdown(context, item: dict) -> tuple[bool, str]:
    page = await context.new_page()
    try:
        await page.goto(item["url"], wait_until="domcontentloaded", timeout=45000)
        for txt in ("Accept all", "Alles accepteren", "I agree", "Akkoord"):
            btn = page.locator(f"button:has-text('{txt}')").first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(1200)
                break
        if "/sorry/" in page.url or await page.locator("form#captcha-form").count() > 0:
            return False, f"> CAPTCHA (`/sorry/`) hit on `{item['url']}` — rerun on a fresh VM IP or open locally.\n"
        try:
            await page.wait_for_selector('div[data-subtree="aimc"], share-turn-viewer, [data-container-id="main-col"], main, #search', timeout=25000)
        except Exception:
            pass
        stable, prev = 0, -1
        for _ in range(25):
            await page.wait_for_timeout(1500)
            cur = await page.evaluate("() => (document.body && document.body.innerText ? document.body.innerText.length : 0)")
            if cur > 200 and cur == prev:
                stable += 1
                if stable >= 3:
                    break
            else:
                stable = 0
            prev = cur
        await page.evaluate("""() => {
          const root = document.querySelector('div[data-subtree="aimc"]') || document.body;
          for (const b of root.querySelectorAll('button, [role="button"]')) {
            const lbl = (b.innerText || b.getAttribute('aria-label') || '').trim().toLowerCase();
            if (/^(show more|meer weergeven|view more|alles weergeven|expand|lees meer)$/.test(lbl)) {
              try { b.click(); } catch {}
            }
          }
        }""")
        await page.wait_for_timeout(600)
        return True, await page.evaluate(DOM_TO_MD_JS)
    finally:
        await page.close()


async def run_batch_to_dir(raw_text: str, out_dir: str, force_every_link: bool = False) -> dict | None:
    targets = parse_links(raw_text)
    if not targets:
        print("No share.google/aimode or gemini.google.com/share links found.", file=sys.stderr)
        return None
    os.makedirs(out_dir, exist_ok=True)
    print(f"[1/3] Hop-1 inspection of {len(targets)} unique link(s) (0 CAPTCHA risk)...")
    metas = [inspect_target(k, s) for k, s in targets]
    for m in metas:
        print(f"  - {m['kind']}:{m['sid']} | smstidx={m['smstidx']} | prompt={m['turn_prompt'][:70]!r}")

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

    print(f"[2/3] Detected {len(groups)} distinct thread(s) / branch(es).")
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    lead_slug = make_slug(groups[0][0]["root_prompt"] or groups[0][0]["sid"])
    sections = [f"# Google Share Batch Export ({ts} UTC)\n\nLinks pasted: {len(metas)} | Distinct threads/branches: {len(groups)}\n"]
    written_md_paths: list[str] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        ctx = await browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        )
        for idx, grp in enumerate(groups, 1):
            head = grp[-1]
            print(f"[3/3] Rendering thread {idx}/{len(groups)}: {head['url']} (smstidx={head['smstidx']})...")
            ok, head_md = await render_markdown(ctx, head)
            norm_md = re.sub(r"\s+", " ", head_md).lower()
            backfills = []
            for earlier in grp[:-1]:
                probe = re.sub(r"\s+", " ", earlier["turn_prompt"]).strip().lower()[:42]
                if not ok or (probe and probe not in norm_md):
                    print(f"  -> Backfilling turn smstidx={earlier['smstidx']} ({earlier['sid']})...")
                    _, sub_md = await render_markdown(ctx, earlier)
                    backfills.append(f"### Backfilled Turn `smstidx={earlier['smstidx']}` (`{earlier['url']}`)\n**Prompt:** {earlier['turn_prompt']}\n\n{sub_md}\n")

            present = {x["smstidx"] for x in grp if x["smstidx"] >= 0}
            missing = [i for i in range(head["smstidx"] + 1) if i not in present] if head["smstidx"] > 0 else []
            gap_warn = (
                f"- **Note (`smstidx` gap in pasted links):** No separate link was pasted for 0-based turn(s) `{missing}` (`0..{head['smstidx']}` = {head['smstidx'] + 1} turns). Verify those intermediate turns appear below.\n"
                if missing else ""
            )
            hdr = (
                f"## Thread {idx}: {head['root_prompt'][:120]}\n"
                f"- **Head link (`smstidx={head['smstidx']}`):** {head['url']}\n"
                f"- **Pasted links ({len(grp)}):** " + ", ".join(f"`{x['sid']}` (idx={x['smstidx']})" for x in grp) + "\n"
                + gap_warn + "\n"
            )
            full_md = hdr + ("\n---\n".join(backfills) + "\n---\n" if backfills else "") + head_md + "\n"
            slug = make_slug(head["root_prompt"] or head["sid"], f"thread_{idx:02d}")
            per_path = os.path.join(out_dir, f"thread_{idx:02d}_{slug}_{ts}.md")
            with open(per_path, "w", encoding="utf-8") as f:
                f.write(full_md)
            written_md_paths.append(per_path)
            sections.append(full_md)
        await browser.close()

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

    print(f"DONE -> {combined_path} | ZIP -> {zip_path}")
    return {"combined_path": combined_path, "zip_path": zip_path, "artifact_name": zip_base, "thread_paths": written_md_paths}


def main() -> int:
    ap = argparse.ArgumentParser(description="Batch-extract Google AI Mode & Gemini share links to Markdown + ZIP.")
    ap.add_argument("--input-file", default="", help="Path to text file with links (else reads SHARE_LINKS_RAW env or stdin).")
    ap.add_argument("--out-dir", default="exports", help="Output folder for Markdown and ZIP files.")
    ap.add_argument("--force-every-link", action="store_true", help="Render every link without smstidx thread grouping.")
    args = ap.parse_args()
    if args.input_file:
        with open(args.input_file, "r", encoding="utf-8") as f:
            raw = f.read()
    elif os.environ.get("SHARE_LINKS_RAW"):
        raw = os.environ["SHARE_LINKS_RAW"]
    else:
        raw = sys.stdin.read()
    res = asyncio.run(run_batch_to_dir(raw, args.out_dir, args.force_every_link))
    return 0 if res else 1


if __name__ == "__main__":
    raise SystemExit(main())
