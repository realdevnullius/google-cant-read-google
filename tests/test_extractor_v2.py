# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
"""End-to-end regression suite for google-cant-read-google v2 (FIX-01..FIX-11 + Options A/B/C/D)."""

import base64
import gzip
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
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


if __name__ == "__main__":
    unittest.main()
