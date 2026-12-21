# `google-cant-read-google`

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/realdevnullius/google-cant-read-google/blob/main/AI_Mode_Cloud_Batch.ipynb)

Google AI Studio cannot reliably read `https://share.google/aimode/...` links from Google's own AI Mode. When built-in URL grounding does not carry the request, AI Studio's datacenter IP hits Google Search's `HTTP 429 /sorry/` CAPTCHA wall and cannot see the actual replies.

This toolkit converts single links or messy batches of **`share.google/aimode/<ID>`** and **`gemini.google.com/share/<ID>`** (`g.co/gemini/share/<ID>`) links into structured multi-turn Markdown (`.md`) and a `.zip` bundle — **zero browser extensions, zero Tampermonkey, zero manual per-link Print-to-PDF chores**.

## Key Capabilities

- **True batch deduplication via Hop-1 `shmd`:** Collapses 10–30 links from the same conversation into one cumulative head link (`0..smstidx`), separates forked conversation branches (`[Branch k/N]`), preserves opaque `g.co/gemini/share/<ID>` tokens without `404` rewrites, and flags dead `share.google/error` links upfront.
- **Real desktop Edge/Chrome CDP attach (`--attach-browser`):** Fresh headless Chromium (`HeadlessChrome`) is frequently challenged by `/sorry/` even on residential IPs. `--attach-browser` launches or attaches to your real installed **Microsoft Edge** or **Google Chrome** on `127.0.0.1:9222` with a dedicated persistent profile (`contexts[0]`), keeping cookies across batches.
- **Zero-Python Same-Origin Batch Modal on `www.google.com` (`bookmarklet.js`):** Run [`bookmarklet.js`](./bookmarklet.js) (best saved once as a DevTools Snippet) on an open share tab for instant 1-tab `.md` download, **or** run it on `https://www.google.com` / `google.nl` to open an in-browser multi-link batch modal that steps through your links using your live Google cookies.
- **Hardened late-2026 AI Mode DOM & citation fidelity:** Pierces open Shadow DOM and `display: contents` wrappers, incrementally harvests virtualized turns as they scroll so unmounted top turns are not lost, resolves `<!--TgQPHd|...-->` HTML-comment citation UUIDs (`.WBgIic`) directly to canonical URLs, unwraps `google.<cctld>/goto?url=CAES...` redirects with polite pacing + local cache, and obeys `www.google.com` Trusted Types CSP.

---

## Pick Your Workflow

### 1. Local Batch Mode on Windows / macOS / Linux (`$0.00`, Recommended for 5–30+ Links)

Use `--attach-browser` so Playwright attaches over local CDP to your genuine installed **Microsoft Edge** (preinstalled on Windows 10/11) or **Google Chrome** with persistent cookies:

```bash
pip install playwright && playwright install chromium

# Local Web UI with Real Edge/Chrome CDP attach (use --port 8765 if 8080 is reserved on Windows):
python web_app.py --host 127.0.0.1 --port 8765 --local-no-auth --attach-browser

# Or straight from the CLI:
python extract_shares.py --input-file links.txt --out-dir exports --attach-browser

# Convert saved .mhtml / .html webpage archives offline:
python extract_shares.py --from-file saved_thread.mhtml --out-dir exports
```

> **Note on first run:** With `--attach-browser`, Edge/Chrome opens with a dedicated non-default profile directory (required by Chromium 136+ for `--remote-debugging-port`). If Google shows a one-time cookie consent banner or verification checkbox in that visible window, click through once (`120s` interactive wait) — your cookies persist automatically for future batches.

Want remote phone access to your home PC? Run `python web_app.py --host 127.0.0.1 --port 8765 --attach-browser` (without `--local-no-auth`), claim a passcode on first load, and expose it via Cloudflare Tunnel or Tailscale Funnel (`web_app.py` uses async background job polling so multi-thread batches never hit Cloudflare's 100s `HTTP 524` timeout).

### 2. Zero-Python Browser Mode: DevTools Snippet / `F12` Console / Bookmarklet (`$0.00`)

1. Copy [`bookmarklet.js`](./bookmarklet.js) (or open [`aimode_cloud_extractor_widget.html`](./aimode_cloud_extractor_widget.html) and click **Copy F12 Console / DevTools Snippet Script**).
2. **Recommended one-time setup in Edge / Chrome:** Press **`F12`** -> **Sources** -> **Snippets** -> **+ New snippet**, paste the script, and press **`Ctrl+S`**. *(Unlike bookmarklets, DevTools Snippets have no URL-length ceilings and never re-prompt `allow pasting`.)*
3. Press **`Ctrl+Enter`** to run the snippet:
   - **On an open `share.google/aimode` or `gemini.google.com/share` tab:** Auto-scrolls and harvests all turns, then **auto-downloads `<topic>_<timestamp>.md`**.
   - **On `https://www.google.com` (or `https://www.google.nl`):** Opens the **Same-Origin Batch Modal** — paste 10–30 `share.google/aimode` links (allow popups on `www.google.com` if prompted), and one helper tab steps through your batch, collapses duplicate `smstidx` turns, and downloads 1 combined `.md`. *(Note: cross-origin `gemini.google.com/share` links cannot be read from `www.google.com`; run the snippet on `gemini.google.com` or use `--attach-browser` for mixed batches.)*

### 3. Browser Smart-Paste & `.mhtml` / `.html` Loader (`$0.00`, Works Offline)

1. Open `web_app.py` (or double-click [`aimode_cloud_extractor_widget.html`](./aimode_cloud_extractor_widget.html) offline with zero Python).
2. In `web_app.py`, paste your links and click **Option C: Browser Smart-Paste / File Mode** to collapse duplicates into head cards in `<1s`.
3. For each head card (clean threads from partial runs are already pre-filled!), either copy-paste the opened page (`Ctrl+A`, `Ctrl+C`, `Ctrl+V`) or load an Option D `.md` / saved `.mhtml` / `.html` file, then click **Build Topic `.md` + `.zip`**.

### 4. Public Cloud / Docker / GitHub Actions / Colab

Unproxied cloud/datacenter IPs (GCP, Azure, AWS) almost always hit Google `/sorry/` on `share.google/aimode` Hop-2 page loads unless `RESIDENTIAL_PROXY_URL` or `PLAYWRIGHT_CDP_URL` is configured (Hop-1 `shmd` grouping and `gemini.google.com/share` work direct):

```bash
docker build -t gcrg-web .
docker run -p 8080:8080 \
  -e WEB_ACCESS_PASSCODE="pick-a-strong-passcode" \
  -e RESIDENTIAL_PROXY_URL="http://user:pass@proxy-host:port" \
  gcrg-web
```

- **Google Colab:** Click **Open in Colab** above. Without `RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL` in Colab Secrets, Colab performs Hop-1 `shmd` thread collapsing and displays a recovery panel with your deduplicated head links + 1-click Option D script (never auto-downloading empty CAPTCHA-stub ZIPs).
- **GitHub Actions:** Run **Extract Google Share Links** (`Actions` tab) with `RESIDENTIAL_PROXY_URL` / `PLAYWRIGHT_CDP_URL` secrets or `runner_mode: self-hosted`. Public forks automatically redact prompts/URLs from `$GITHUB_STEP_SUMMARY`.

---

## Teaching AI Studio Not to Hallucinate Unread Links

Paste [`AI_STUDIO_PROMPT.md`](./AI_STUDIO_PROMPT.md) into Google AI Studio System Instructions (or coding agents). It prevents guessing from prompt titles or CAPTCHA-stub headings, enforces capability-aware Hop-1/Hop-2 checks, and directs users to working `$0.00` extraction modes.

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

- **Code, Web App, Bookmarklet/Widget, Notebook & Workflow:** [Sustainable Use License 1.0 (`SUL-1.0`)](./LICENSE) -- free for personal, academic, non-commercial, and internal company/business use. Reselling or offering this tool as a paid/hosted commercial service requires prior permission from [`@realdevnullius`](https://github.com/realdevnullius).
- **`AI_STUDIO_PROMPT.md`:** `CC0-1.0` (public domain).
