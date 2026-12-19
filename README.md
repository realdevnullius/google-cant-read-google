# `google-cant-read-google`

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/realdevnullius/google-cant-read-google/blob/main/AI_Mode_Cloud_Batch.ipynb)

Google AI Studio appears to read `https://share.google/aimode/...` links natively--until your URL-grounding balance hits `$0.00` and AI Studio's Cloud Run container hits Google Search's `HTTP 429 /sorry/` CAPTCHA, leaving it blind to the actual replies.

This repo converts batches of **`share.google/aimode/<ID>`** and **`gemini.google.com/share/<ID>`** (`g.co/gemini/share/<ID>`) links into clean multi-turn Markdown (`.md`) and a topic-named `.zip` bundle--**with zero browser extensions (no Tampermonkey, no Web Store add-ons)**--from **any stock browser** (Edge, Chrome, Chromium, Opera, Firefox, Safari, Android, and iOS).

## What v2 Solves

- **Full multi-turn (`0..smstidx`) extraction:** Walks the Lowest Common Ancestor across all `div[data-subtree="aimc"]` / `share-turn-viewer` turns after scrolling lazy containers (fixing single-node `aimc[0]` truncation that dropped follow-up turns `1..N`), and inserts clean turn dividers.
- **Unwraps `google.com/goto?url=CAES...` citations (`0` CAPTCHAs):** Resolves opaque Google AI Mode redirect tokens in parallel via stateless `HTTP 302 Location` headers into canonical source URLs (`rechtspraak.nl`, `github.com`, `arxiv.org`, etc.).
- **Hop-1 `shmd` thread collapsing (`0` CAPTCHAs):** Decodes Base64url + GZIP protobuf metadata in `<1s` to collapse 13 pasted links from the same conversation into just the cumulative head links (`smstidx=max`), isolating branches and warning on gaps.
- **Extension-free Universal Web App (`web_app.py`) + Built-in `$0.00` Smart-Paste Fallback:** Works in every desktop and mobile browser without Tampermonkey or extensions.

---

## Choose Your Deployment Mode (Option A + Option B + `$0.00` Smart-Paste Fallback)

### Option A -- 100% Public Cloud Hosted (Cloud Run / Render / Fly.io / Docker / GitHub Actions / Colab)
Google Search blocks datacenter ASNs (`GCP`, `Azure`, `AWS`) on `www.google.com/search?...&udm=50` (`/sorry/`). In **Option A**, the app routes **only** the deduplicated cumulative `share.google/aimode` head loads through an optional residential/ISP proxy (`RESIDENTIAL_PROXY_URL`) or remote Scraping Browser (`PLAYWRIGHT_CDP_URL`), while Hop-1 `shmd` grouping, `gemini.google.com/share/<ID>`, and `google.com/goto?url=CAES...` citation unwrapping run direct on the cloud IP at `$0.00`:

```bash
docker build -t gcrg-web .
docker run -p 8080:8080   -e WEB_ACCESS_PASSCODE="choose-a-strong-passcode"   -e RESIDENTIAL_PROXY_URL="http://user:pass@proxy-host:port"   gcrg-web
```
*(In GitHub Actions or Colab, add `RESIDENTIAL_PROXY_URL` or `PLAYWRIGHT_CDP_URL` as an optional Repository/Colab Secret.)*

### Option B -- `$0.00/mo` Forever & 100% Private (Self-Hosted Residential Web App or Runner)
Run the exact same web app (or GitHub Actions `runner_mode: self-hosted`) on any home PC, Mac, Mini-PC, or Linux box. Because traffic exits via your own residential ISP IP, Google serves **0 CAPTCHAs** with **0 third-party proxy vendors**. Expose `127.0.0.1:8080` online to your phone/tablet/laptop via **Cloudflare Tunnel** (`cloudflared tunnel --url http://127.0.0.1:8080`) or **Tailscale Funnel**:

```bash
pip install playwright && playwright install chromium
python web_app.py --host 127.0.0.1 --port 8080
```
On first open in your browser, claim your admin passcode inline (stored `scrypt`-hashed on the server; session tokens stay strictly in browser memory), or set `WEB_ACCESS_PASSCODE` in your environment. For purely local loopback use on your own desktop, pass `--host 127.0.0.1 --local-no-auth`.

### Built-In `$0.00` Universal Browser Smart-Paste Fallback (Zero Proxy, Zero Home Server, Zero Extensions)
Even on an unproxied `$0.00` cloud container (or from iOS/Android Safari when away from home):
1. Open `web_app.py`, paste your links, and click **`$0.00` Browser Smart-Paste Mode**.
2. Hop-1 `shmd` collapses your links in `<1s` into cumulative head cards (e.g., 13 links -> 3 head cards).
3. Tap **Open Head Link**, press **Select All -> Copy** (`Ctrl+A` then `Ctrl+C`, or mobile *Select All -> Copy*), and paste into the card.
4. `web_app.py` parses `clipboardData.getData('text/html')` safely inside a detached `DOMParser` (scripts never run), verifies every `shmd` turn prompt (`idx=0..smstidx`) with live green badges, unwraps every `google.com/goto?url=CAES...` citation server-side, and builds your topic-named `.md` + `.zip`!

### CLI Quick Reference (`extract_shares.py`)
```bash
# Residential / local headless (Option B):
python extract_shares.py --input-file links.txt --out-dir exports

# Desktop visible Chrome profile fallback:
python extract_shares.py --input-file links.txt --out-dir exports --headed

# Cloud headless with Option A residential proxy or remote CDP browser:
python extract_shares.py --input-file links.txt --out-dir exports --proxy "http://user:pass@host:port"
```

---

## Make AI Studio Handle Share Links Properly
Paste [`AI_STUDIO_PROMPT.md`](./AI_STUDIO_PROMPT.md) into your AI Studio system instructions or chat so it decodes Hop-1 `shmd` prompts immediately, never fakes unread `/sorry/` answers, and processes every turn from your `.md` export.

## License
- **Code, Web App, Notebook & Workflow (`extract_shares.py`, `web_app.py`, `Dockerfile`, `AI_Mode_Cloud_Batch.ipynb`, `.github/workflows/extract_shares.yml`):** [Sustainable Use License 1.0 (`SUL-1.0`)](./LICENSE) -- free for personal, academic, non-commercial, and **internal company/business use** (including coding workflows with Google AI Studio). Directly monetizing, selling, or offering this tool as a paid/hosted service is explicitly forbidden without prior permission from [`@realdevnullius`](https://github.com/realdevnullius); free non-commercial redistribution must retain [`LICENSE`](./LICENSE) and mark any modifications.
- **Drop-in System Prompt (`AI_STUDIO_PROMPT.md`):** `CC0-1.0` (public domain -- paste freely into system instructions).
