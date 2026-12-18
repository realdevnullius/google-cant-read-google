# Google AI Mode & Gemini Share Link Batch Extractor (`$0.00` · Cloud · No Install)

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/realdevnullius/google-cant-read-google/blob/main/AI_Mode_Cloud_Batch.ipynb)

Google AI Studio appears to read `https://share.google/aimode/...` links natively—until you notice you were quietly paying API URL-grounding credits for it. The moment your prepay balance hits `$0.00` (or free-tier grounding stops), AI Studio's Cloud Run container hits Google Search's `HTTP 429 /sorry/` CAPTCHA and goes blind to the actual replies.

This repo converts batches of **`share.google/aimode/<ID>`** and **`gemini.google.com/share/<ID>`** (`g.co/gemini/share/<ID>`) links into clean Markdown (`.md`) and a topic-named `.zip` bundle in the cloud at **$0.00**, without routing your chats through third-party scraper proxies.

## What It Actually Solves

- **Zero missed replies across fresh chats & branches:** Decodes Hop-1 `shmd` (Base64url + GZIP protobuf) first (`0` CAPTCHA risk) to read every link's exact turn prompt (`Field 1.1`), root prompt (`Field 1.5`, with turn-`0` fallback), and 0-based turn index (`smstidx`).
- **Any paste order (even glued text without spaces):** Accepts raw WhatsApp/Telegram dumps (`0..12`, `12..0`, interleaved threads, or clipboard text where spaces got stripped around URLs). Isolates branched turns (duplicate `smstidx`), warns on missing intermediate `smstidx` links, auto-expands *"Show more" / "Meer weergeven"*, and backfills any earlier turn missing from the head page.
- **Real topic filenames + 1-ZIP mobile export:** Names every `.md`, `.zip`, and GitHub Actions artifact after the actual first-thread prompt slug + UTC timestamp (never generic `download.txt` or static overwrite names), and includes a mobile native `Share / Save` button in Colab for Android/iOS browsers.
- **Preserves structure:** Unwraps `/url?q=` links, keeps code blocks and Markdown tables intact.

---

## Two No-Install Cloud Ways to Run It

### Option A — Google Colab -> Direct `.zip` Download (Plus Optional Google Drive Sync)
1. Click **Open in Colab** above (tip: click **Copy to Drive** once if you want your own saved copy of `AI_Mode_Cloud_Batch.ipynb`).
2. Paste your raw links or chat dump into `RAW_CHAT_OR_LINKS` and press **`▶` Play**.
3. When finished (~90s on first run, ~25s on repeat runs in the same session), your `<topic_slug>_<timestamp>.zip` auto-downloads and **Save / Share `.zip` & `.md`** buttons render below the cell. *(Optional: check `SAVE_TO_GOOGLE_DRIVE` to also write directly into `MyDrive/AI_Mode_Exports`; if browser cookie/popup shields block `drive.mount()`, the notebook automatically falls back to direct download instead of crashing.)*
4. Unzip (or tap **Combined Markdown**) and attach `<topic_slug>_<timestamp>.md` in **Google AI Studio** (or pick it from **Google Drive -> `AI_Mode_Exports`** if Drive sync was enabled).

### Option B — GitHub Actions (Best on Mobile / Background Run With Screen Locked)
1. Fork this repo (private fork recommended if your links are sensitive).
2. Open **Actions** -> **Extract Google Share Links** -> **Run workflow** -> paste links -> **Run**.
3. Download the `<topic_slug>_<timestamp>` `.zip` artifact (~90s later) and upload the `.md` to AI Studio. *(Never commits your chat output to the repo.)*

### Option C — Local CLI (Optional)
```bash
pip install playwright && playwright install chromium
python extract_shares.py --input-file links.txt --out-dir exports
```

---

## Minimum Requirements & Device / Browser / App Matrix

**Minimum requirements:** A Google account (for Colab) or GitHub account (for Actions) and a real web browser. `0` local installs, `0` paid API keys.

| Platform / Browser / App | Status | Practical Notes |
| :--- | :--- | :--- |
| **Windows / Mac / Linux / Chromebook** | **Supported** | Fastest setup; Colab + AI Studio Google Drive picker both work out of the box. |
| **Android (Chrome / Edge)** | **Supported** | 1) Save the `.ipynb` to Drive once on PC so you only paste links on mobile.<br>2) Keep screen awake during the ~90s Colab run (locking drops the WebSocket), or use **Option B (GitHub Actions)** with your screen locked.<br>3) Use the rendered **Mobile Share / Save `.zip`** button or the **Google Drive app** -> **`+` -> Upload file** in AI Studio. |
| **iPad / iPhone (Safari / Chrome)** | **Partial / Quirky** | Turn **off** *Settings -> Safari -> Block Pop-ups* (otherwise `drive.mount()` silently fails). iOS suspends background Safari tabs after ~30s; **GitHub mobile app + Option B** is smoother on iPhone. |
| **Chrome & Edge** | **Recommended** | Full support for Colab sandbox + Google Drive OAuth popups. |
| **Firefox** | **Supported** | Keep Enhanced Tracking Protection off *Strict* for `colab.research.google.com`. |
| **Brave / Tor / Mullvad / Incognito** | **Needs Tweak** | Blocking third-party cookies breaks `drive.mount()` and AI Studio's Drive picker. Either drop **Brave Shields** on Colab & AI Studio, or uncheck `SAVE_TO_GOOGLE_DRIVE` and use the inline `.zip` download button. |
| **Official Google Drive & GitHub Apps** | **Supported** | Drive app grabs exported `.md`/`.zip` files instantly; GitHub mobile app triggers Option B with your phone locked. |
| **WhatsApp / Telegram / Gmail In-App Browsers & Unofficial "Colab" Apps** | **NOT Supported** | Google blocks OAuth (`403 disallowed_useragent`) inside embedded WebViews, and **Google has no official Colab mobile app** (avoid Play Store/App Store clones). Always tap **`⋮ -> Open in Chrome`**. |

*(Note: ~1 in 10 cloud VMs may occasionally hit Google `/sorry/` CAPTCHA on huge batches. The script flags it explicitly instead of silently truncating; in Colab click `Runtime -> Disconnect and delete runtime` for a fresh VM IP.)*

## Make AI Studio Handle Share Links Properly

Paste [`AI_STUDIO_PROMPT.md`](./AI_STUDIO_PROMPT.md) into your AI Studio system instructions or chat so it decodes Hop-1 `shmd` prompts immediately, never fakes unread `/sorry/` answers, and processes every turn from your `.md` export.

## License

- **Code, Notebook & Workflow (`extract_shares.py`, `AI_Mode_Cloud_Batch.ipynb`, `.github/workflows/extract_shares.yml`):** [Sustainable Use License 1.0 (`SUL-1.0`)](./LICENSE) — free for personal, academic, non-commercial, and **internal company/business use** (including coding workflows with Google AI Studio). Directly monetizing, selling, or offering this tool as a paid/hosted service is explicitly forbidden without prior permission from [`@realdevnullius`](https://github.com/realdevnullius); free non-commercial redistribution must retain [`LICENSE`](./LICENSE) and mark any modifications.
- **Drop-in System Prompt (`AI_STUDIO_PROMPT.md`):** `CC0-1.0` (public domain — paste freely into system instructions).
