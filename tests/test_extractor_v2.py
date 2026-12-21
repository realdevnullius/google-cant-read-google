# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""End-to-end regression suite for google-cant-read-google v2 (FIX-01..FIX-11 + Options A/B/C/D)."""

import asyncio
import base64
import contextlib
import gzip
import http.server
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import extract_shares as core
import web_app


def _has_playwright_chromium() -> bool:
    if importlib.util.find_spec("playwright") is None:
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            return os.path.isfile(p.chromium.executable_path)
    except Exception:
        return False


_HAS_PLAYWRIGHT = _has_playwright_chromium()


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_bytes_field(field_no: int, data: bytes) -> bytes:
    return _varint((field_no << 3) | 2) + _varint(len(data)) + data


def make_shmd(turn_prompt: str, root_prompt: str = "") -> str:
    inner = _pb_bytes_field(1, turn_prompt.encode("utf-8"))
    if root_prompt:
        inner += _pb_bytes_field(5, root_prompt.encode("utf-8"))
    outer = _pb_bytes_field(1, inner)
    gz = gzip.compress(outer)
    return base64.urlsafe_b64encode(gz).decode("ascii").rstrip("=")


class TestExtractorV2(unittest.TestCase):
    def test_fix04_normalized_root_prompt_and_branch_detection(self):
        long_prefix = "A" * 135
        sh_a0 = make_shmd(long_prefix + " question alpha", "")
        sh_a1 = make_shmd("Follow up 1", long_prefix + "   QUESTION   ALPHA\n")
        sh_a1_fork = make_shmd("Forked follow up 1", long_prefix + " question alpha")
        sh_b0 = make_shmd(long_prefix + " question beta", "")

        table = {
            "https://www.google.com/share.google?q=aimode/sidA000": (301, f"https://www.google.com/search?udm=50&smstidx=0&shmd={sh_a0}"),
            "https://www.google.com/share.google?q=aimode/sidA001": (301, f"https://www.google.com/search?udm=50&smstidx=1&shmd={sh_a1}"),
            "https://www.google.com/share.google?q=aimode/sidAFK1": (301, f"https://www.google.com/search?udm=50&smstidx=1&shmd={sh_a1_fork}"),
            "https://www.google.com/share.google?q=aimode/sidB000": (301, f"https://www.google.com/search?udm=50&smstidx=0&shmd={sh_b0}"),
        }
        with mock.patch.object(core, "_hop1_location_with_status", side_effect=lambda u: table.get(u, (0, ""))):
            raw = (
                "https://share.google/aimode/sidA000 "
                "https://share.google/aimode/sidA001 "
                "https://share.google/aimode/sidAFK1 "
                "https://share.google/aimode/sidB000"
            )
            metas, groups = core.inspect_and_group_links(raw)
            self.assertEqual(len(metas), 4)
            # Distinct >120-char suffix (alpha vs beta) MUST NOT merge, while whitespace/case difference merges,
            # and duplicate smstidx=1 creates Branch 2/2!
            self.assertEqual(len(groups), 3)
            self.assertEqual([x["sid"] for x in groups[0]], ["sidA000", "sidA001"])
            self.assertEqual(groups[0][-1]["branch_number"], 1)
            self.assertEqual(groups[0][-1]["branch_total"], 2)
            self.assertEqual([x["sid"] for x in groups[1]], ["sidAFK1"])
            self.assertEqual(groups[1][-1]["branch_number"], 2)
            self.assertEqual(groups[1][-1]["branch_total"], 2)
            md = core.format_thread_markdown(2, groups[1], "Reply body")
            self.assertIn("[Branch 2/2]", md)

    def test_fix05_and_fix06_gco_shortlink_and_dead_share_error(self):
        table = {
            "https://g.co/gemini/share/opaqueShort77": (302, "https://gemini.google.com/share/realHex123456"),
            "https://g.co/gemini/share/offlineShort88": (0, ""),
            "https://www.google.com/share.google?q=aimode/deadLink99": (302, "https://share.google/error?reason=expired"),
        }
        with mock.patch.object(core, "_hop1_location_with_status", side_effect=lambda u: table.get(u, (0, ""))):
            metas, groups = core.inspect_and_group_links(
                "https://g.co/gemini/share/opaqueShort77 "
                "https://g.co/gemini/share/offlineShort88 "
                "https://share.google/aimode/deadLink99"
            )
            self.assertEqual(metas[0]["url"], "https://gemini.google.com/share/realHex123456")
            self.assertEqual(metas[0]["original_url"], "https://g.co/gemini/share/opaqueShort77")
            # When offline, MUST keep g.co URL instead of rewriting to 404 gemini.google.com/share/offlineShort88
            self.assertEqual(metas[1]["url"], "https://g.co/gemini/share/offlineShort88")
            self.assertTrue(metas[2]["dead_error"])
            dead_md = core.format_thread_markdown(3, groups[2], "> dead")
            self.assertIn("DEAD / EXPIRED LINK", dead_md)

    def test_fix10_step_summary_public_fork_guard(self):
        tmp = tempfile.mkdtemp()
        try:
            sum_file = os.path.join(tmp, "summary.md")
            grp = [{"kind": "aimode", "sid": "abc1234", "url": "https://share.google/aimode/abc1234", "smstidx": 0, "turn_prompt": "TOP_SECRET_PROMPT", "root_prompt": "TOP_SECRET_PROMPT"}]
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": sum_file, "REPO_IS_PRIVATE": "false"}):
                core.write_export_bundle(tmp, grp, [grp], ["## Thread 1\nSecret body"], unwrap_goto=False, step_summary_mode="auto")
            with open(sum_file, "r", encoding="utf-8") as _f: txt_pub = _f.read()
            self.assertNotIn("TOP_SECRET_PROMPT", txt_pub)
            self.assertIn("public-fork privacy guard", txt_pub)

            sum_priv = os.path.join(tmp, "summary_priv.md")
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": sum_priv, "REPO_IS_PRIVATE": "true"}):
                core.write_export_bundle(tmp, grp, [grp], ["## Thread 1\nSecret body"], unwrap_goto=False, step_summary_mode="auto")
            with open(sum_priv, "r", encoding="utf-8") as _f: txt_priv = _f.read()
            self.assertIn("TOP_SECRET_PROMPT", txt_priv)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_fix11_f12_script_and_bookmarklet_uri_no_block_comments(self):
        f12 = core.get_f12_console_script()
        uri = core.build_bookmarklet_uri()
        self.assertTrue(uri.startswith("javascript:"))
        self.assertNotIn("/*", f12)
        self.assertNotIn("*/", f12)
        self.assertNotIn("/*", urllib.parse.unquote(uri))
        self.assertNotIn("*/", urllib.parse.unquote(uri))

    def test_options_b_c_d_web_app_live_http_endpoints(self):
        old_no_auth = web_app._LOCAL_NO_AUTH
        web_app._LOCAL_NO_AUTH = True
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web_app.WebHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
            self.assertTrue(st["ok"])
            self.assertEqual(st["auth_state"], "local_no_auth")

            tools = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/client-tools", timeout=5).read())
            self.assertTrue(tools["bookmarklet_uri"].startswith("javascript:"))
            self.assertIn("hydrateAllTurns", tools["f12_script"])

            # Verify FIX-05 inside /api/finalize-paste preserves g.co short-link when unresolved
            payload = {
                "metas": [{"kind": "gemini", "short_host": "g.co", "sid": "shortTok99", "smstidx": -1}],
                "groups": [[{"kind": "gemini", "short_host": "g.co", "sid": "shortTok99", "url": "https://g.co/gemini/share/shortTok99", "smstidx": -1, "turn_prompt": "Hi", "root_prompt": "Hi"}]],
                "pasted_markdowns": ["Extracted smart-paste markdown"],
            }
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/finalize-paste",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            res = json.loads(urllib.request.urlopen(req, timeout=5).read())
            self.assertIn("https://g.co/gemini/share/shortTok99", res["preview_markdown"])
            zip_bytes = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/download/{res['job_id']}/zip", timeout=5).read()
            self.assertTrue(zip_bytes.startswith(b"PK\x03\x04"))
        finally:
            srv.shutdown()
            srv.server_close()
            web_app._LOCAL_NO_AUTH = old_no_auth

    def test_force_every_link_no_bogus_branch_badges_or_gap_notes(self):
        root = "Vraag 1 — Rechtspraak 2025-2026 onder de Wet vereenvoudiging bewijsrecht"
        table = {
            f"https://www.google.com/share.google?q=aimode/forceSid{i}": (
                301,
                f"https://www.google.com/search?udm=50&smstidx={idx}&shmd={make_shmd(f'Turn {idx}', '' if idx == 0 else root)}",
            )
            for i, idx in enumerate([0, 1, 2, 3, 5])
        }
        # Ensure turn 0 carries the same root prompt text
        table["https://www.google.com/share.google?q=aimode/forceSid0"] = (
            301,
            f"https://www.google.com/search?udm=50&smstidx=0&shmd={make_shmd(root, '')}",
        )
        with mock.patch.object(core, "_hop1_location_with_status", side_effect=lambda u: table.get(u, (0, ""))):
            raw = " ".join(f"https://share.google/aimode/forceSid{i}" for i in range(5))
            metas, groups = core.inspect_and_group_links(raw, force_every_link=True)
            self.assertEqual(len(metas), 5)
            self.assertEqual(len(groups), 5)
            for i, grp in enumerate(groups, 1):
                md = core.format_thread_markdown(i, grp, "Reply body")
                self.assertNotIn("[Branch", md)
                self.assertNotIn("Fork / Branch detected", md)
                self.assertNotIn("smstidx gap in pasted links", md)

    def test_out_of_order_branch_links_preserve_branch_number_after_sort(self):
        root = "Same root question for forked thread"
        table = {
            "https://www.google.com/share.google?q=aimode/b1Idx0": (301, f"https://www.google.com/search?udm=50&smstidx=0&shmd={make_shmd(root, '')}"),
            "https://www.google.com/share.google?q=aimode/b1Idx1": (301, f"https://www.google.com/search?udm=50&smstidx=1&shmd={make_shmd('B1 T1', root)}"),
            "https://www.google.com/share.google?q=aimode/b1Idx2": (301, f"https://www.google.com/search?udm=50&smstidx=2&shmd={make_shmd('B1 T2', root)}"),
            "https://www.google.com/share.google?q=aimode/b2Idx2": (301, f"https://www.google.com/search?udm=50&smstidx=2&shmd={make_shmd('B2 T2', root)}"),
            "https://www.google.com/share.google?q=aimode/b2Idx1": (301, f"https://www.google.com/search?udm=50&smstidx=1&shmd={make_shmd('B2 T1', root)}"),
        }
        with mock.patch.object(core, "_hop1_location_with_status", side_effect=lambda u: table.get(u, (0, ""))):
            raw = (
                "https://share.google/aimode/b1Idx0 "
                "https://share.google/aimode/b1Idx1 "
                "https://share.google/aimode/b1Idx2 "
                "https://share.google/aimode/b2Idx2 "
                "https://share.google/aimode/b2Idx1"
            )
            _, groups = core.inspect_and_group_links(raw, force_every_link=False)
            self.assertEqual(len(groups), 2)
            self.assertEqual([x["smstidx"] for x in groups[1]], [1, 2])
            self.assertEqual(groups[1][0]["branch_number"], 2)
            self.assertEqual(groups[1][1]["branch_number"], 2)
            self.assertEqual(groups[1][0]["branch_total"], 2)
            self.assertEqual(groups[1][1]["branch_total"], 2)
            md = core.format_thread_markdown(2, groups[1], "Reply")
            self.assertIn("[Branch 2/2]", md)

    def test_goto_url_regex_unwraps_double_equals_padding_and_query_params(self):
        md = (
            "See [src1](https://www.google.com/goto?url=CAESabc123==) "
            "and [src2](https://google.com/goto?url=CAESxyz987=&hl=nl&ved=2ah) "
            "and [src3](https://www.google.com/goto?url=CAESpct%3D%3D&sa=U)."
        )
        found = core.GOTO_URL_RE.findall(md)
        self.assertEqual(
            found,
            [
                "https://www.google.com/goto?url=CAESabc123==",
                "https://google.com/goto?url=CAESxyz987=&hl=nl&ved=2ah",
                "https://www.google.com/goto?url=CAESpct%3D%3D&sa=U",
            ],
        )
        with mock.patch.object(core, "_resolve_single_goto", side_effect=lambda u: (u, "https://example.org/resolved?a=1")):
            out, cnt = core.unwrap_google_goto_links(md)
        self.assertEqual(cnt, 3)
        self.assertEqual(
            out,
            "See [src1](https://example.org/resolved?a=1) "
            "and [src2](https://example.org/resolved?a=1) "
            "and [src3](https://example.org/resolved?a=1).",
        )

    def test_all_captcha_blocked_accounting_and_cli_exit_code(self):
        tmp = tempfile.mkdtemp()
        try:
            sh0 = make_shmd("Live blocked prompt", "")
            table = {
                "https://www.google.com/share.google?q=aimode/deadOne99": (302, "https://share.google/error?reason=expired"),
                "https://www.google.com/share.google?q=aimode/liveCap99": (301, f"https://www.google.com/search?udm=50&smstidx=0&shmd={sh0}"),
            }

            class _FakeCtx:
                async def close(self):
                    pass

            class _FakeBrowser:
                async def new_context(self, **kw):
                    return _FakeCtx()

                async def close(self):
                    pass

            class _FakeChromium:
                async def launch(self, **kw):
                    return _FakeBrowser()

            class _FakePW:
                chromium = _FakeChromium()

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

            async def _fake_render(ctx, item, headed=False, target_turn_idx=None, extra_scroll_rounds=0):
                if item.get("dead_error"):
                    return False, "> **[DEAD / EXPIRED SHARE LINK]** dead\n", 0
                return False, "> CAPTCHA (`/sorry/`) hit on " + item["url"] + "\n", 0

            fake_pw_mod = mock.MagicMock(async_playwright=lambda: _FakePW())
            sum_file = os.path.join(tmp, "summary.md")
            with (
                mock.patch.object(core, "_hop1_location_with_status", side_effect=lambda u: table.get(u, (0, ""))),
                mock.patch.object(core, "render_markdown", side_effect=_fake_render),
                mock.patch.dict(sys.modules, {"playwright": mock.MagicMock(), "playwright.async_api": fake_pw_mod}),
                mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": sum_file, "REPO_IS_PRIVATE": "false"}),
            ):
                res = asyncio.run(
                    core.run_batch_to_dir(
                        "https://share.google/aimode/deadOne99 https://share.google/aimode/liveCap99",
                        tmp,
                        unwrap_goto=False,
                    )
                )

            self.assertEqual(res["live_threads"], 1)
            self.assertEqual(res["dead_count"], 1)
            self.assertEqual(res["clean_count"], 0)
            self.assertEqual(res["total_threads"], 2)
            self.assertEqual(len(res["captcha_threads"]), 1)
            self.assertTrue(res["all_captcha_blocked"])
            self.assertEqual(len(res["groups"]), 2)
            with open(res["combined_path"], "r", encoding="utf-8") as f:
                self.assertIn("CAPTCHA-blocked threads: 1", f.read())
            with open(sum_file, "r", encoding="utf-8") as f:
                sum_txt = f.read()
                self.assertIn("CAPTCHA-blocked:** 1", sum_txt)
                self.assertIn("Google `/sorry/` CAPTCHA blocked 1 thread(s)", sum_txt)

            # Verify CLI exit codes: 3 by default on all_captcha_blocked, 0 with --allow-captcha-stub
            async def _fake_batch(*args, **kwargs):
                return res

            err_buf = io.StringIO()
            with (
                mock.patch.object(core, "run_batch_to_dir", side_effect=_fake_batch),
                mock.patch.dict(os.environ, {"SHARE_LINKS_RAW": "https://share.google/aimode/liveCap99"}),
                mock.patch.object(sys, "argv", ["extract_shares.py", "--out-dir", tmp]),
                contextlib.redirect_stderr(err_buf),
            ):
                self.assertEqual(core.main(), 3)
            self.assertIn("[ERROR]", err_buf.getvalue())

            with (
                mock.patch.object(core, "run_batch_to_dir", side_effect=_fake_batch),
                mock.patch.dict(os.environ, {"SHARE_LINKS_RAW": "https://share.google/aimode/liveCap99"}),
                mock.patch.object(sys, "argv", ["extract_shares.py", "--out-dir", tmp, "--allow-captcha-stub"]),
            ):
                self.assertEqual(core.main(), 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_colab_notebook_core_synced_and_f12_fallback_without_file(self):
        with open(os.path.join(ROOT, "extract_shares.py"), "r", encoding="utf-8") as f:
            py_lines = f.readlines()
        start_idx = 1
        main_idx = next(i for i, ln in enumerate(py_lines) if ln.startswith("def main() -> int:"))
        end_idx = main_idx
        while end_idx > start_idx and py_lines[end_idx - 1].strip() == "":
            end_idx -= 1
        expected_core = py_lines[start_idx:end_idx]

        with open(os.path.join(ROOT, "AI_Mode_Cloud_Batch.ipynb"), "r", encoding="utf-8") as f:
            nb = json.load(f)
        cell1 = nb["cells"][1]["source"]
        nb_start = next(i for i, ln in enumerate(cell1) if ln == expected_core[0])
        self.assertEqual(cell1[nb_start : nb_start + len(expected_core)], expected_core)

        tail = "".join(cell1[nb_start + len(expected_core) :])
        self.assertIn("def render_captcha_recovery_panel(", tail)
        self.assertIn('if result.get("all_captcha_blocked"):', tail)
        all_blocked_idx = tail.index('if result.get("all_captcha_blocked"):')
        else_idx = tail.index("\n    else:\n", all_blocked_idx)
        blocked_branch = tail[all_blocked_idx:else_idx]
        self.assertIn("render_captcha_recovery_panel(result)", blocked_branch)
        self.assertNotIn("render_mobile_download_buttons(", blocked_branch)
        self.assertNotIn("files.download(", blocked_branch)

        with mock.patch("os.path.isfile", return_value=False):
            f12 = core.get_f12_console_script()
            uri = core.build_bookmarklet_uri()
        self.assertIn("scrollFn", f12)
        self.assertIn("domFn", f12)
        self.assertIn("Blob", f12)
        self.assertTrue(uri.startswith("javascript:"))
        self.assertNotIn("/*", f12)
        self.assertNotIn("*/", f12)
        self.assertNotIn("/*", urllib.parse.unquote(uri))
        self.assertNotIn("*/", urllib.parse.unquote(uri))

    def test_no_stale_chrome131_user_agent_override(self):
        with open(os.path.join(ROOT, "extract_shares.py"), "r", encoding="utf-8") as f:
            self.assertNotIn("Chrome/131.0.0.0", f.read())
        with open(os.path.join(ROOT, "AI_Mode_Cloud_Batch.ipynb"), "r", encoding="utf-8") as f:
            self.assertNotIn("Chrome/131.0.0.0", f.read())

        seen_kwargs = []

        class _FakeCtx:
            async def close(self):
                pass

        class _FakeBrowser:
            async def new_context(self, **kw):
                seen_kwargs.append(kw)
                return _FakeCtx()

            async def close(self):
                pass

        class _FakeChromium:
            async def launch(self, **kw):
                return _FakeBrowser()

        class _FakePW:
            chromium = _FakeChromium()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        async def _fake_render(ctx, item, headed=False, target_turn_idx=None, extra_scroll_rounds=0):
            return True, "Sample reply", 1

        tmp = tempfile.mkdtemp()
        try:
            sh0 = make_shmd("Prompt text", "")
            table = {
                "https://www.google.com/share.google?q=aimode/uaCheck01": (301, f"https://www.google.com/search?udm=50&smstidx=0&shmd={sh0}"),
            }
            fake_pw_mod = mock.MagicMock(async_playwright=lambda: _FakePW())
            with (
                mock.patch.object(core, "_hop1_location_with_status", side_effect=lambda u: table.get(u, (0, ""))),
                mock.patch.object(core, "render_markdown", side_effect=_fake_render),
                mock.patch.dict(sys.modules, {"playwright": mock.MagicMock(), "playwright.async_api": fake_pw_mod}),
            ):
                asyncio.run(core.run_batch_to_dir("https://share.google/aimode/uaCheck01", tmp, unwrap_goto=False))
            self.assertGreaterEqual(len(seen_kwargs), 1)
            for kw in seen_kwargs:
                self.assertNotIn("user_agent", kw)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_web_app_bind_error_and_headed_gating(self):
        self.assertIn("cardKeyFor(", web_app.INDEX_HTML)
        self.assertNotIn("threadMdStore[idx]", web_app.INDEX_HTML)

        # Occupied port returns clean exit code 2 with friendly error instead of traceback
        busy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web_app.WebHandler)
        busy_port = busy.server_address[1]
        old_state = (web_app._LOCAL_NO_AUTH, web_app._ALLOW_HEADED, web_app._DEFAULT_HEADED)
        err_buf = io.StringIO()
        try:
            with (
                mock.patch.object(sys, "argv", ["web_app.py", "--host", "127.0.0.1", "--port", str(busy_port), "--local-no-auth"]),
                contextlib.redirect_stderr(err_buf),
            ):
                rc = web_app.main()
            self.assertEqual(rc, 2)
            self.assertIn("[ERROR] Could not bind", err_buf.getvalue())
            self.assertIn("8765", err_buf.getvalue())
        finally:
            busy.server_close()
            web_app._LOCAL_NO_AUTH, web_app._ALLOW_HEADED, web_app._DEFAULT_HEADED = old_state

        # Verify allow_headed gating on /api/status and /api/extract
        seen_headed = []

        async def _fake_batch(raw_text, job_dir, force_every_link=False, headed=False):
            seen_headed.append(headed)
            return None

        old_state = (web_app._LOCAL_NO_AUTH, web_app._ALLOW_HEADED, web_app._DEFAULT_HEADED)
        web_app._LOCAL_NO_AUTH = True
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web_app.WebHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with mock.patch.object(core, "run_batch_to_dir", side_effect=_fake_batch):
                web_app._ALLOW_HEADED = False
                web_app._DEFAULT_HEADED = False
                st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
                self.assertFalse(st["allow_headed"])
                self.assertFalse(st["default_headed"])
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/extract",
                    data=json.dumps({"raw_text": "none", "headed": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()

                web_app._ALLOW_HEADED = True
                web_app._DEFAULT_HEADED = True
                st2 = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
                self.assertTrue(st2["allow_headed"])
                self.assertTrue(st2["default_headed"])
                req2 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/extract",
                    data=json.dumps({"raw_text": "none", "headed": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.urlopen(req2, timeout=5)
                self.assertEqual(ctx2.exception.code, 400)
                ctx2.exception.close()

            self.assertEqual(seen_headed, [False, True])
        finally:
            srv.shutdown()
            srv.server_close()
            web_app._LOCAL_NO_AUTH, web_app._ALLOW_HEADED, web_app._DEFAULT_HEADED = old_state

    def test_bookmarklet_double_space_preservation_and_widget_sync(self):
        uri = core.build_bookmarklet_uri()
        decoded = urllib.parse.unquote(uri[len("javascript:") :])
        self.assertIn('indent + "  "', decoded)

        with open(os.path.join(ROOT, "aimode_cloud_extractor_widget.html"), "r", encoding="utf-8") as f:
            widget_html = f.read()
        expected_f12_lit = json.dumps(core.get_f12_console_script(), ensure_ascii=True)
        expected_bm_lit = json.dumps(uri, ensure_ascii=True)
        self.assertIn(f"const F12_SCRIPT = {expected_f12_lit};", widget_html)
        self.assertIn(f"const BM_URI = {expected_bm_lit};", widget_html)

    def test_cctld_goto_url_and_broadened_parse_links_and_hop1_rate_limit(self):
        tmp_cache_dir = tempfile.mkdtemp()
        try:
            md = (
                "Dutch [bron1](https://www.google.nl/goto?url=CAESdutch123==&hl=nl) "
                "and UK Safari [bron2](https://www.google.co.uk/url?q=CAESuk456==&sa=U)."
            )
            found = core.GOTO_URL_RE.findall(md)
            self.assertEqual(
                found,
                [
                    "https://www.google.nl/goto?url=CAESdutch123==&hl=nl",
                    "https://www.google.co.uk/url?q=CAESuk456==&sa=U",
                ],
            )

            calls = []

            class _FakeHTTPError(urllib.error.HTTPError):
                def __init__(self, url, loc):
                    super().__init__(url, 302, "Found", {"Location": loc}, None)

            class _FakeOpener:
                def open(self, req, timeout=10):
                    calls.append(req.full_url)
                    raise _FakeHTTPError(req.full_url, "https://uitspraken.rechtspraak.nl/result")

            with (
                mock.patch.dict(os.environ, {"GCRG_DATA_DIR": tmp_cache_dir}),
                mock.patch.object(urllib.request, "build_opener", return_value=_FakeOpener()),
            ):
                out1, cnt1 = core.unwrap_google_goto_links(md)
                self.assertEqual(cnt1, 2)
                self.assertEqual(len(calls), 2)
                self.assertIn("https://uitspraken.rechtspraak.nl/result", out1)
                # Second call must hit SHA-256 disk cache without firing new HTTP requests
                out2, cnt2 = core.unwrap_google_goto_links(md)
                self.assertEqual(cnt2, 2)
                self.assertEqual(len(calls), 2)
                self.assertEqual(out1, out2)

            sh2 = make_shmd("Direct Hop-2 turn 2", "Direct Hop-2 root")
            direct_url = f"https://www.google.nl/search?udm=50&smstidx=2&shmd={sh2}&smstk=directSid12345"
            parsed = core.parse_links(
                f"https://www.google.nl/share.google?q=aimode/dutchHop1Sid "
                f"https://gemini.google.com/u/2/share/gemAcctSid88 "
                f"{direct_url}"
            )
            self.assertEqual(
                parsed,
                [
                    ("aimode", "dutchHop1Sid"),
                    ("gemini", "gemAcctSid88"),
                    ("aimode_url", direct_url),
                ],
            )
            meta_direct = core.inspect_target("aimode_url", direct_url)
            self.assertEqual(meta_direct["smstidx"], 2)
            self.assertEqual(meta_direct["turn_prompt"], "Direct Hop-2 turn 2")
            self.assertEqual(meta_direct["root_prompt"], "Direct Hop-2 root")

            with mock.patch.object(
                core,
                "_hop1_location_with_status",
                return_value=(302, "https://www.google.com/sorry/index?continue=https://www.google.com/share.google"),
            ):
                meta_cap = core.inspect_target("aimode", "rateLimitedSid1")
                self.assertTrue(meta_cap["hop1_blocked"])
                self.assertFalse(meta_cap["dead_error"])
        finally:
            shutil.rmtree(tmp_cache_dir, ignore_errors=True)

    @unittest.skipUnless(_HAS_PLAYWRIGHT, "Playwright + Chromium not installed (stdlib-only environment)")
    def test_real_playwright_dom_shadow_display_contents_tgqphd_and_trusted_types(self):
        from playwright.async_api import async_playwright

        fixture_html = r"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Wet bewijsrecht 2026</title>
</head>
<body>
<!--TgQPHd|[[&quot;a1b2c3d4-e5f6-4789-abcd-112233445566&quot;,&quot;https://uitspraken.rechtspraak.nl/details?id=ECLI:NL:HR:2026:123&amp;lang=nl&quot;,&quot;HR ECLI:NL:HR:2026:123&quot;]]-->
<main>
  <div>Shared / 0 files</div>
  <div data-xid="aim-mars-turn-root">
    <div class="CKgc1d">
      <div style="display: contents">
        <div role="heading" aria-level="2">Kernpunten bewijsrecht</div>
        <p>De Hoge Raad bevestigde de bewijslast<span class="WBgIic" data-uuid="a1b2c3d4-e5f6-4789-abcd-112233445566"><a href="https://www.google.nl/goto?url=CAESencrypted==" aria-label=" Fallback "></a></span>.</p>
      </div>
      <ul>
        <li>
          <div role="heading" aria-level="3">Artikel 149a Rv</div>
          <p>Toepassing in hoger beroep.</p>
        </li>
      </ul>
      <table>
        <tr><td>Zaaknummer</td><td>25/01234</td></tr>
      </table>
      <pre><code class="language-python">print("hello")</code></pre>
      <div>Use code with caution</div>
    </div>
    <div class="CKgc1d">
      <p>Tweede vervolgvraag antwoord.</p>
      <div id="shadow-host"></div>
    </div>
  </div>
</main>
<script>
  const pol = window.trustedTypes
    ? window.trustedTypes.createPolicy('fixture', { createHTML: (s) => s })
    : { createHTML: (s) => s };
  const host = document.getElementById('shadow-host');
  const sr = host.attachShadow({ mode: 'open' });
  const p = document.createElement('p');
  p.textContent = 'Open Shadow DOM rechtspraak detail.';
  sr.appendChild(p);
</script>
</body>
</html>"""

        class _CspHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = fixture_html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy", "require-trusted-types-for 'script'")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CspHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        async def _run():
            page_errors = []
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    page.on("pageerror", lambda err: page_errors.append(str(err)))
                    await page.goto(f"http://127.0.0.1:{port}/search?udm=50", wait_until="load")
                    dom_res = await page.evaluate(core.DOM_TO_MD_JS, -1)
                    bm_res = await page.evaluate(core.get_f12_console_script())
                    return dom_res, bm_res, page_errors
                finally:
                    await browser.close()

        try:
            dom_res, bm_res, errs = asyncio.run(_run())
            self.assertEqual(errs, [], f"Trusted Types or JS pageerror hit: {errs}")
            self.assertEqual(dom_res["turnCount"], 2)
            md = dom_res["markdown"]
            self.assertIn("## Kernpunten bewijsrecht", md)
            # TgQPHd UUID citation resolved directly & separated from preceding word 'bewijslast'
            self.assertIn(
                "bewijslast [HR ECLI:NL:HR:2026:123](https://uitspraken.rechtspraak.nl/details?id=ECLI:NL:HR:2026:123&lang=nl)",
                md,
            )
            self.assertNotIn("CAESencrypted", md)
            # Heading inside <li> rendered as bold text instead of ### breaking list
            self.assertIn("- **Artikel 149a Rv**", md)
            self.assertNotIn("### Artikel 149a Rv", md)
            # 1-row headerless table preserved as data row under Col 1 | Col 2
            self.assertIn("| Col 1 | Col 2 |", md)
            self.assertIn("| Zaaknummer | 25/01234 |", md)
            # Open Shadow DOM pierced
            self.assertIn("Open Shadow DOM rechtspraak detail.", md)
            # Chrome noise stripped
            self.assertNotIn("Shared / 0 files", md)
            self.assertNotIn("Use code with caution", md)
            # Bookmarklet also succeeded under strict Trusted Types with 2 turns and 0 unresolved /goto links
            self.assertEqual(bm_res["turns"], 2)
            self.assertEqual(bm_res["gotoCitations"], 0)
        finally:
            srv.shutdown()
            srv.server_close()

    @unittest.skipUnless(_HAS_PLAYWRIGHT, "Playwright + Chromium not installed (stdlib-only environment)")
    def test_real_playwright_virtualized_turns_unmount_harvest_and_batch_modal(self):
        from playwright.async_api import async_playwright

        virt_html = r"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>Virtualized AI Mode</title></head>
<body>
<div id="scroller" style="height: 300px; overflow-y: scroll;">
  <div id="spacer" style="height: 2000px; position: relative;">
    <div id="mount-zone"></div>
  </div>
</div>
<script>
  const zone = document.getElementById('mount-zone');
  const scroller = document.getElementById('scroller');
  function renderWindow(scrollTop) {
    zone.replaceChildren();
    const turns = scrollTop < 500
      ? [
          'First virtualized turn ALPHA unique legal analysis content.',
          'Second virtualized turn BETA unique follow up content.'
        ]
      : [
          'Second virtualized turn BETA unique follow up content.',
          'Third virtualized turn GAMMA mounted only at bottom after ALPHA unmounted.'
        ];
    for (const txt of turns) {
      const d = document.createElement('div');
      d.setAttribute('data-subtree', 'aimc');
      d.style.minHeight = '80px';
      const p = document.createElement('p');
      p.textContent = txt;
      d.appendChild(p);
      zone.appendChild(d);
    }
  }
  renderWindow(0);
  scroller.addEventListener('scroll', () => renderWindow(scroller.scrollTop));
</script>
</body>
</html>"""

        class _VirtHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/blank"):
                    body = b"<!doctype html><html><body><p>Homepage</p></body></html>"
                else:
                    body = virt_html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy", "require-trusted-types-for 'script'")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _VirtHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        async def _run():
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    await page.goto(f"http://127.0.0.1:{port}/search?udm=50", wait_until="load")
                    m = await page.evaluate(core.SCROLL_AND_MEASURE_JS)
                    dom_res = await page.evaluate(core.DOM_TO_MD_JS, -1)

                    page2 = await browser.new_page()
                    await page2.goto(f"http://127.0.0.1:{port}/search?udm=50", wait_until="load")
                    bm_res = await page2.evaluate(core.get_f12_console_script())

                    page3 = await browser.new_page()
                    await page3.goto(f"http://127.0.0.1:{port}/blank", wait_until="load")
                    await page3.evaluate("window.GCRG_FORCE_BATCH = true;")
                    modal_res = await page3.evaluate(core.get_f12_console_script())
                    modal_exists = await page3.locator("#gcrg-batch-modal").count()
                    return m, dom_res, bm_res, modal_res, modal_exists
                finally:
                    await browser.close()

        try:
            m, dom_res, bm_res, modal_res, modal_exists = asyncio.run(_run())
            self.assertEqual(m["mountedTurns"], 2)
            self.assertEqual(dom_res["turnCount"], 3)
            self.assertIn("ALPHA", dom_res["markdown"])
            self.assertIn("BETA", dom_res["markdown"])
            self.assertIn("GAMMA", dom_res["markdown"])
            self.assertLess(dom_res["markdown"].index("ALPHA"), dom_res["markdown"].index("GAMMA"))
            self.assertEqual(bm_res["turns"], 3)
            self.assertEqual(modal_res["mode"], "batch_modal")
            self.assertEqual(modal_exists, 1)
        finally:
            srv.shutdown()
            srv.server_close()

    @unittest.skipUnless(_HAS_PLAYWRIGHT, "Playwright + Chromium not installed (stdlib-only environment)")
    def test_empty_soft_block_and_gemini_no_fake_unverified_warning(self):
        from playwright.async_api import async_playwright

        class _RouteHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/empty":
                    body = b"<!doctype html><html><body><main></main></body></html>"
                elif self.path == "/unavail":
                    body = b"<!doctype html><html><body><main><p>AI Mode isn't available in your country yet.</p></main></body></html>"
                else:
                    body = b"<!doctype html><html><body><share-turn-viewer><p>Clean Gemini shared conversation answer body with rich details.</p></share-turn-viewer></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RouteHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp()
        try:
            async def _check_soft_blocks():
                async with async_playwright() as p:
                    b = await p.chromium.launch(headless=True)
                    try:
                        ctx = await b.new_context()
                        ok_empty, md_empty, _ = await core.render_markdown(
                            ctx, {"sid": "emp1", "url": f"http://127.0.0.1:{port}/empty", "smstidx": 0}
                        )
                        ok_unav, md_unav, _ = await core.render_markdown(
                            ctx, {"sid": "unav1", "url": f"http://127.0.0.1:{port}/unavail", "smstidx": 0}
                        )
                        return (ok_empty, md_empty, ok_unav, md_unav)
                    finally:
                        await b.close()

            ok_empty, md_empty, ok_unav, md_unav = asyncio.run(_check_soft_blocks())
            self.assertFalse(ok_empty)
            self.assertIn("EMPTY OR BLOCKED SHARE PAGE", md_empty)
            self.assertFalse(ok_unav)
            self.assertIn("EMPTY OR BLOCKED SHARE PAGE", md_unav)

            gem_meta = {
                "kind": "gemini",
                "short_host": "gemini.google.com",
                "sid": "gemClean123",
                "url": f"http://127.0.0.1:{port}/gemini",
                "original_url": "https://gemini.google.com/share/gemClean123",
                "smstidx": -1,
                "turn_prompt": "gemini:gemClean123",
                "root_prompt": "gemini:gemClean123",
                "dead_error": False,
            }
            with mock.patch.object(core, "inspect_and_group_links", return_value=([gem_meta], [[gem_meta]])):
                res = asyncio.run(core.run_batch_to_dir("https://gemini.google.com/share/gemClean123", tmp, unwrap_goto=False))
            self.assertEqual(res["clean_count"], 1)
            with open(res["combined_path"], "r", encoding="utf-8") as f:
                combined = f.read()
            self.assertIn("Clean Gemini shared conversation answer body", combined)
            self.assertNotIn("Warning (unverified turn prompt(s) in DOM)", combined)
            self.assertNotIn("[-1]", combined)
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    @unittest.skipUnless(_HAS_PLAYWRIGHT, "Playwright + Chromium not installed (stdlib-only environment)")
    def test_real_playwright_cdp_attach_reuses_contexts0_cookies(self):
        import subprocess
        import time
        from playwright.async_api import async_playwright

        seen_cookies = []

        class _CookieEchoHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                ck = self.headers.get("Cookie") or ""
                seen_cookies.append(ck)
                html_doc = f'<!doctype html><html><body><div data-subtree="aimc"><p>CDP prompt check</p><p>Echoed cookie: {ck} with sufficient body length for clean render check.</p></div></body></html>'
                body = html_doc.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CookieEchoHandler)
        http_port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        # Pick an ephemeral free TCP port for CDP
        sock_probe = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        cdp_port = sock_probe.server_address[1]
        sock_probe.server_close()

        prof_dir = tempfile.mkdtemp(prefix="gcrg_cdp_test_")
        out_dir = tempfile.mkdtemp(prefix="gcrg_cdp_out_")

        async def _get_exe():
            async with async_playwright() as p:
                return p.chromium.executable_path

        exe = asyncio.run(_get_exe())
        proc = subprocess.Popen(
            [
                exe,
                "--headless=new",
                "--remote-debugging-address=127.0.0.1",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={prof_dir}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(40):
                if core._probe_cdp_endpoint(cdp_port):
                    break
                time.sleep(0.2)
            self.assertTrue(core._probe_cdp_endpoint(cdp_port))

            async def _seed_cookie():
                async with async_playwright() as p:
                    b = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
                    await b.contexts[0].add_cookies(
                        [{"name": "CONSENT", "value": "YES+nl.202612", "url": f"http://127.0.0.1:{http_port}/"}]
                    )
                    await b.close()

            asyncio.run(_seed_cookie())

            fake_meta = {
                "kind": "aimode",
                "sid": "cdpCookieSid1",
                "url": f"http://127.0.0.1:{http_port}/search?udm=50",
                "original_url": "https://share.google/aimode/cdpCookieSid1",
                "smstidx": 0,
                "turn_prompt": "CDP prompt check",
                "root_prompt": "CDP prompt check",
                "dead_error": False,
            }
            with mock.patch.object(core, "inspect_and_group_links", return_value=([fake_meta], [[fake_meta]])):
                res = asyncio.run(
                    core.run_batch_to_dir(
                        "https://share.google/aimode/cdpCookieSid1",
                        out_dir,
                        unwrap_goto=False,
                        attach_browser=True,
                        cdp_port=cdp_port,
                    )
                )
            self.assertEqual(res["clean_count"], 1)
            self.assertTrue(any("CONSENT=YES+nl.202612" in c for c in seen_cookies), f"Cookies seen: {seen_cookies}")
            # Detached browser process must remain alive after run_batch_to_dir disconnects
            self.assertIsNone(proc.poll())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(prof_dir, ignore_errors=True)
            shutil.rmtree(out_dir, ignore_errors=True)

    def test_web_app_async_jobs_exception_cleanup_readonly_auth_and_mhtml_parse(self):
        import time

        # 1. Read-only directory falls back cleanly to writable temp auth store
        ro_dir = tempfile.mkdtemp(prefix="gcrg_ro_")
        try:
            os.chmod(ro_dir, 0o555)
            resolved_auth = web_app._resolve_auth_store_path(base_dir=ro_dir, env_data_dir="")
            if not os.access(ro_dir, os.W_OK):
                self.assertNotEqual(os.path.dirname(resolved_auth), ro_dir)
                self.assertTrue(os.access(os.path.dirname(resolved_auth), os.W_OK))
        finally:
            os.chmod(ro_dir, 0o700)
            shutil.rmtree(ro_dir, ignore_errors=True)

        # 2. Quoted-printable MHTML extraction + offline Playwright conversion
        mhtml_bytes = (
            b"From: <Saved by Blink>\r\n"
            b"Snapshot-Content-Location: https://share.google/aimode/mhtmlSid99\r\n"
            b"MIME-Version: 1.0\r\n"
            b'Content-Type: multipart/related; boundary="----MultipartBoundary--xyz"\r\n\r\n'
            b"------MultipartBoundary--xyz\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n"
            b"Content-Transfer-Encoding: quoted-printable\r\n\r\n"
            b'<!doctype html><html><body><div data-subtree=3D"aimc"><div role=3D"heading"=\r\n'
            b' aria-level=3D"2">MHTML Rechtspraak Titel</div><p>Volledige uitspraak tekst=\r\n'
            b" uit opgeslagen MHTML bestand.</p></div></body></html>\r\n"
            b"------MultipartBoundary--xyz--\r\n"
        )
        html_txt, src_url = core.extract_html_from_mhtml_or_html(mhtml_bytes, filename="saved.mhtml")
        self.assertEqual(src_url, "https://share.google/aimode/mhtmlSid99")
        self.assertIn("MHTML Rechtspraak Titel", html_txt)

        old_state = (web_app._LOCAL_NO_AUTH, web_app._ALLOW_HEADED)
        web_app._LOCAL_NO_AUTH = True
        web_app._ALLOW_HEADED = False
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web_app.WebHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            # Test /api/parse-file on MHTML (both Playwright server-side Markdown and stdlib-only HTML fallback)
            parse_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/parse-file",
                data=json.dumps(
                    {"filename": "saved.mhtml", "content_b64": base64.b64encode(mhtml_bytes).decode("ascii")}
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            parsed_resp = json.loads(urllib.request.urlopen(parse_req, timeout=15).read())
            self.assertTrue(parsed_resp["ok"])
            if _HAS_PLAYWRIGHT:
                self.assertIn("## MHTML Rechtspraak Titel", parsed_resp["markdown"])
                with mock.patch.object(
                    core, "convert_single_saved_html_to_markdown", side_effect=RuntimeError("stdlib-only fallback")
                ):
                    parsed_fb = json.loads(urllib.request.urlopen(parse_req, timeout=5).read())
                self.assertTrue(parsed_fb["ok"])
                self.assertEqual(parsed_fb["markdown"], "")
                self.assertIn("MHTML Rechtspraak Titel", parsed_fb["html"])
            else:
                self.assertEqual(parsed_resp["markdown"], "")
                self.assertIn("MHTML Rechtspraak Titel", parsed_resp["html"])

            # Test non-RuntimeError exception cleanup (no leaked job_* dirs!)
            before_dirs = set(os.listdir(web_app.EXPORT_ROOT))

            async def _boom_batch(*args, **kwargs):
                raise KeyError("simulated unexpected failure")

            with mock.patch.object(core, "run_batch_to_dir", side_effect=_boom_batch):
                boom_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/extract",
                    data=json.dumps({"raw_text": "https://share.google/aimode/abc1234"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                    urllib.request.urlopen(boom_req, timeout=5)
                self.assertEqual(ctx_err.exception.code, 500)
                ctx_err.exception.close()
            self.assertEqual(set(os.listdir(web_app.EXPORT_ROOT)), before_dirs)

            # Test async POST /api/extract -> 202 -> GET /api/jobs/<id> with partial CAPTCHA pre-fill
            async def _partial_async_batch(raw_text, job_dir, **kwargs):
                cb = kwargs.get("status_cb")
                if cb:
                    cb("rendering", "Rendering thread 1/2...")
                m1 = {"kind": "aimode", "sid": "cleanSid1", "url": "https://share.google/aimode/cleanSid1", "smstidx": 0, "turn_prompt": "Clean", "root_prompt": "Clean", "dead_error": False}
                m2 = {"kind": "aimode", "sid": "capSid2", "url": "https://share.google/aimode/capSid2", "smstidx": 0, "turn_prompt": "Blocked", "root_prompt": "Blocked", "dead_error": False}
                groups = [[m1], [m2]]
                res = core.write_export_bundle(job_dir, [m1, m2], groups, ["## Thread 1\nClean body", "## Thread 2\n> CAPTCHA"], unwrap_goto=False, captcha_threads=[2])
                res.update({
                    "captcha_threads": [2],
                    "live_threads": 2,
                    "clean_count": 1,
                    "total_threads": 2,
                    "all_captcha_blocked": False,
                    "metas": [m1, m2],
                    "groups": groups,
                    "clean_thread_markdowns": ["Clean body", ""],
                })
                return res

            with mock.patch.object(core, "run_batch_to_dir", side_effect=_partial_async_batch):
                async_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/extract",
                    data=json.dumps({"raw_text": "https://share.google/aimode/cleanSid1", "async": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                resp_202 = urllib.request.urlopen(async_req, timeout=5)
                self.assertEqual(resp_202.status, 202)
                start_data = json.loads(resp_202.read())
                self.assertTrue(start_data["async"])
                tid = start_data["task_id"]

                final_job = None
                for _ in range(30):
                    st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs/{tid}", timeout=5).read())
                    if st["status"] == "done":
                        final_job = st["result"]
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(final_job)
                self.assertEqual(final_job["clean_count"], 1)
                self.assertEqual(final_job["clean_thread_markdowns"], ["Clean body", ""])
        finally:
            srv.shutdown()
            srv.server_close()
            web_app._LOCAL_NO_AUTH, web_app._ALLOW_HEADED = old_state


if __name__ == "__main__":
    unittest.main()
