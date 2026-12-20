# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""End-to-end regression suite for google-cant-read-google v2 (FIX-01..FIX-11 + Options A/B/C/D)."""

import asyncio
import base64
import contextlib
import gzip
import http.server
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


if __name__ == "__main__":
    unittest.main()
