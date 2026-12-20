# `google-cant-read-google`

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/realdevnullius/google-cant-read-google/blob/main/AI_Mode_Cloud_Batch.ipynb)

Yes, really: Google AI Studio cannot reliably read `https://share.google/aimode/...` links from Google's own AI Mode. Once paid URL-grounding isn't carrying the request, AI Studio's datacenter IP slams straight into Google Search's `HTTP 429 /sorry/` CAPTCHA wall and goes blind to the actual answers.

This toolkit turns single links or messy batches of **`share.google/aimode/<ID>`** and **`gemini.google.com/share/<ID>`** (`g.co/gemini/share/<ID>`) links into clean, complete multi-turn Markdown (`.md`) and a `.zip` bundle. No browser extensions, no Tampermonkey, no SaaS middleman.

## What's New in v2

- **Doesn't silently drop turns on long (`18+` turn) threads:** Step-scrolls lazy containers until all turns hydrate, checks every prompt from turn `0` through the final turn, and backfills only the missing turn if Google's page skipped one (instead of duplicating the whole conversation).
- **Handles real-world link messes:** Collapses 15 links from the same thread into one cumulative run via Hop-1 `shmd` metadata (`0` CAPTCHA risk), labels forked conversation branches clearly, keeps `g.co/gemini/share/...` short-links intact instead of rewriting them into `404`s, and catches dead `share.google/error` links upfront.
- **Keeps formatting & citations intact:** Preserves icon-only citation chips, links and `` `code` `` inside tables, numbered/nested lists, math, and nested triple-backtick code blocks--then unwraps opaque `google.com/goto?url=CAES...` redirects into real source URLs.
- **4 ways to run it (nothing removed):** Cloud, home IP, Smart-Paste, or straight from your browser's `F12` console / bookmark bar.

---

## Pick Your Weapon

### 1. Fastest Single-Tab Trick: `F12` Console Paste or Bookmarklet (`$0.00`, zero setup)

Already have the `share.google/aimode` or `gemini.google.com/share` page open in your browser?

1. Copy the contents of [`bookmarklet.js`](./bookmarklet.js) (or double-click [`aimode_cloud_extractor_widget.html`](./aimode_cloud_extractor_widget.html) and hit **Copy F12 DevTools Console Script**).
2. Switch to the open Google share tab, press **`F12`** -> **Console**, paste, and hit **`Enter`**. *(First time in Chrome/Edge? Type `allow pasting` once if it complains.)*
3. It auto-scrolls the whole thread and **auto-downloads the complete `.md` file** straight to your `Downloads` folder (no clipboard size limits or paste cut-offs).

Prefer 1 click next time? Drag the **AI Mode -> .MD** button from `aimode_cloud_extractor_widget.html` (or `web_app.py`) onto your Bookmarks Bar.

### 2. Batch Mode at Home: Self-Hosted Web UI or CLI (`$0.00/mo`)

Run it on your own PC/Mac/Linux box so requests leave from your home ISP IP instead of a cloud datacenter:

```bash
pip install playwright && playwright install chromium

# Local Web UI (loopback, no passcode prompt; add --headed to default to a visible Chrome profile):
python web_app.py --host 127.0.0.1 --port 8080 --local-no-auth

# If port 8080 gives WinError 10013 / port reserved on Windows, pick another port:
python web_app.py --host 127.0.0.1 --port 8765 --local-no-auth

# Or straight from the command line (add --headed if fresh headless Chromium hits /sorry/):
python extract_shares.py --input-file links.txt --out-dir exports --headed
```

Want to use it from your phone while away from home? Run `python web_app.py --host 127.0.0.1 --port 8080` (without `--local-no-auth`), claim a passcode on first load, and expose it over Cloudflare Tunnel or Tailscale Funnel.

### 3. Browser Smart-Paste Mode (`$0.00`, works anywhere, even offline)

If you're on mobile or an unproxied cloud box:

1. Open `web_app.py` (or double-click `aimode_cloud_extractor_widget.html` offline with zero Python installed).
2. Paste a pile of links and click **Smart-Paste Mode**. It collapses duplicates into cumulative head cards in under a second.
3. Open each head link, press **Select All -> Copy** (`Ctrl+A`, `Ctrl+C`), and paste into the card. `web_app.py` converts the clipboard HTML safely, verifies every turn badge, unwraps all `/goto` citation URLs, and hands you a clean `.md` + `.zip`.

### 4. Public Cloud / Docker / GitHub Actions / Colab

Datacenter IPs usually need a residential proxy (`RESIDENTIAL_PROXY_URL`) or remote browser (`PLAYWRIGHT_CDP_URL`) for `share.google/aimode` Hop-2 page loads (Hop-1 grouping, `gemini.google.com/share`, and `/goto` unwrapping still run direct for free):

```bash
docker build -t gcrg-web .
docker run -p 8080:8080 \
  -e WEB_ACCESS_PASSCODE="pick-a-strong-passcode" \
  -e RESIDENTIAL_PROXY_URL="http://user:pass@proxy-host:port" \
  gcrg-web
```

- **Google Colab:** Click **Open in Colab** at the top, paste your links, and hit Play. Because Colab VMs run on GCP datacenter IPs, `share.google/aimode` Hop-2 loads require `RESIDENTIAL_PROXY_URL` or `PLAYWRIGHT_CDP_URL` in Colab Secrets (`key` icon) — otherwise Colab collapses your batch via Hop 1 and gives you a 1-click Option D `F12` Console script button instead of auto-downloading empty CAPTCHA-stub ZIPs.
- **GitHub Actions:** Run the **Extract Google Share Links** workflow manually (`Actions` tab). On public forks, private prompts and URLs are automatically kept out of the public Step Summary.

---

## Teaching AI Studio Not to Hallucinate Unread Links

Drop [`AI_STUDIO_PROMPT.md`](./AI_STUDIO_PROMPT.md) into your AI Studio system instructions (works in both standard AI Studio chat and shell-enabled agents). It stops the model from guessing from prompt titles or CAPTCHA-stub `.md` attachments, enforces honest Hop-1/Hop-2 checks, and steers users to `$0.00` zero-CAPTCHA extraction modes (`F12`/bookmarklet, local residential IP, or Smart-Paste).

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

- **Code, Web App, Bookmarklet/Widget, Notebook & Workflow:** [Sustainable Use License 1.0 (`SUL-1.0`)](./LICENSE) -- free for personal, academic, non-commercial, and internal company/business use. Reselling or offering this tool as a paid/hosted commercial service requires prior permission from [`@realdevnullius`](https://github.com/realdevnullius).
- **`AI_STUDIO_PROMPT.md`:** `CC0-1.0` (public domain).
