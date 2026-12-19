"""Security, HTTP handler, .env loader, and HTML parser unit tests."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coach import load_dotenv_defaults
from coach.parser import parse_mjai_html
from coach.server import (
    MAX_BODY_BYTES,
    ReviewHandler,
    is_allowed_fetch_url,
    is_allowed_origin,
)


class _DummySocket:
    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)


def _invoke_handler(raw_request: bytes) -> tuple[int, dict[str, str], bytes]:
    sock = _DummySocket(raw_request)
    ReviewHandler(sock, ("127.0.0.1", 55555), None)
    raw_resp = sock._wfile.getvalue()
    head, _, body = raw_resp.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers, body


class TestServerSecurity(unittest.TestCase):
    def test_is_allowed_origin(self) -> None:
        self.assertTrue(is_allowed_origin(None))
        self.assertTrue(is_allowed_origin(""))
        self.assertTrue(is_allowed_origin("chrome-extension://abcdefghijklmnop"))
        self.assertTrue(is_allowed_origin("moz-extension://1234-5678"))
        self.assertTrue(is_allowed_origin("http://127.0.0.1:8765"))
        self.assertTrue(is_allowed_origin("http://localhost:3000"))
        self.assertTrue(is_allowed_origin("https://game.mahjongsoul.com"))
        self.assertTrue(is_allowed_origin("https://mahjongsoul.game.yo-star.com"))

        self.assertFalse(is_allowed_origin("https://evil.example"))
        self.assertFalse(is_allowed_origin("https://game.mahjongsoul.com.evil.example"))
        self.assertFalse(is_allowed_origin("null"))

        with patch.dict(os.environ, {"TONPUU_ALLOWED_ORIGINS": "https://custom.example/"}):
            self.assertTrue(is_allowed_origin("https://custom.example"))

    def test_is_allowed_fetch_url(self) -> None:
        self.assertTrue(is_allowed_fetch_url("https://game.mahjongsoul.com/replay.data"))
        self.assertTrue(is_allowed_fetch_url("https://cdn.yo-star.com/records/abc"))
        self.assertTrue(is_allowed_fetch_url("https://record.maj-soul.net/v1/blob"))

        # Block plain HTTP, IP literals, userinfo, non-443 ports, and arbitrary hosts
        self.assertFalse(is_allowed_fetch_url("http://game.mahjongsoul.com/replay.data"))
        self.assertFalse(is_allowed_fetch_url("https://127.0.0.1/secret"))
        self.assertFalse(is_allowed_fetch_url("https://192.168.1.1/admin"))
        self.assertFalse(is_allowed_fetch_url("https://user:pass@game.mahjongsoul.com/x"))
        self.assertFalse(is_allowed_fetch_url("https://game.mahjongsoul.com:8443/x"))
        self.assertFalse(is_allowed_fetch_url("https://internal.corp.local/api"))
        self.assertFalse(is_allowed_fetch_url("https://mahjongsoul.com.evil.example/x"))

    def test_handler_blocks_cross_origin_and_echoes_valid_origin(self) -> None:
        bad_req = (
            b"GET /health HTTP/1.1\r\n"
            b"Host: 127.0.0.1:8765\r\n"
            b"Origin: https://attacker.example\r\n\r\n"
        )
        status, headers, _ = _invoke_handler(bad_req)
        self.assertEqual(status, 403)
        self.assertNotIn("access-control-allow-origin", headers)

        ext_origin = "chrome-extension://abcdefghijklmnop"
        good_req = (
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nOrigin: {ext_origin}\r\n\r\n"
        ).encode("utf-8")
        status2, headers2, body2 = _invoke_handler(good_req)
        self.assertEqual(status2, 200)
        self.assertEqual(headers2.get("access-control-allow-origin"), ext_origin)
        self.assertEqual(json.loads(body2.decode("utf-8"))["status"], "ok")

    def test_handler_blocks_disallowed_fetch_url_and_oversized_body(self) -> None:
        payload = json.dumps({"url": "https://internal.corp.local/secret"}).encode("utf-8")
        req = (
            b"POST /fetch-url HTTP/1.1\r\n"
            b"Host: 127.0.0.1:8765\r\n"
            b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
            + payload
        )
        status, _, body = _invoke_handler(req)
        self.assertEqual(status, 403)
        self.assertIn("disallowed", json.loads(body.decode("utf-8"))["error"])

        huge_req = (
            b"POST /review HTTP/1.1\r\n"
            b"Host: 127.0.0.1:8765\r\n"
            b"Content-Type: application/json\r\n"
            + f"Content-Length: {MAX_BODY_BYTES + 1}\r\n\r\n".encode("ascii")
        )
        status_huge, _, _ = _invoke_handler(huge_req)
        self.assertEqual(status_huge, 413)


class TestDotenvAndParser(unittest.TestCase):
    def test_load_dotenv_no_parent_traversal_and_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent_dir = Path(tmp)
            child_dir = parent_dir / "subproject"
            child_dir.mkdir()
            (parent_dir / ".env").write_text("TEST_TONPUU_PARENT_LEAK=leaked\n", encoding="utf-8")
            (child_dir / ".env").write_text(
                "TEST_TONPUU_CHILD_KEY=hello\nTONPUU_DATA_DIR=./custom_data\n",
                encoding="utf-8",
            )

            old_cwd = Path.cwd()
            try:
                os.chdir(child_dir)
                with patch.dict(os.environ, {"TONPUU_NO_DOTENV": "1"}, clear=False):
                    os.environ.pop("TEST_TONPUU_CHILD_KEY", None)
                    self.assertIsNone(load_dotenv_defaults())
                    self.assertNotIn("TEST_TONPUU_CHILD_KEY", os.environ)

                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("TONPUU_NO_DOTENV", None)
                    os.environ.pop("TEST_TONPUU_PARENT_LEAK", None)
                    os.environ.pop("TEST_TONPUU_CHILD_KEY", None)
                    os.environ.pop("TONPUU_DATA_DIR", None)
                    loaded = load_dotenv_defaults()
                    self.assertEqual(loaded, (child_dir / ".env").resolve())
                    self.assertEqual(os.environ.get("TEST_TONPUU_CHILD_KEY"), "hello")
                    self.assertEqual(
                        Path(os.environ["TONPUU_DATA_DIR"]),
                        (child_dir / "custom_data").resolve(),
                    )
                    self.assertNotIn("TEST_TONPUU_PARENT_LEAK", os.environ)
            finally:
                os.chdir(old_cwd)
                os.environ.pop("TEST_TONPUU_PARENT_LEAK", None)
                os.environ.pop("TEST_TONPUU_CHILD_KEY", None)

    def test_parse_mjai_html_nested_fuuro_and_markers(self) -> None:
        sample_html = """<!doctype html>
<html>
<head><!-- GEMINI_COACH_STYLE_START --><style>.x{}</style><!-- GEMINI_COACH_STYLE_END --></head>
<body>
<details><summary>メタデータ</summary>
<dl><dt>AI<dd>Mortal<dt>対局の長さ<dd>東風<dt>プレイヤーID<dd>1<dt>rating<dd>94.25</dl>
</details>
<!-- GEMINI_COACH_SUMMARY_START --><div>old summary</div><!-- GEMINI_COACH_SUMMARY_END -->
<section>
<h1 class=kyoku-heading id=kyoku-0-0><a href="#kyoku-0-0">東1局</a><span class=end-status>流局</span></h1>
<iframe src="https://tenhou.net/5/?tw=1#json={&quot;name&quot;:[&quot;A&quot;,&quot;Hero&quot;,&quot;C&quot;,&quot;D&quot;],&quot;rule&quot;:{&quot;disp&quot;:&quot;玉の間四人東&quot;},&quot;log&quot;:[[[0,0,0],[25000,25000,25000,25000],[14],[],[[11,12,13,21,22,23,31,32,33,41,41,45,45],[11],[12],[]],[[12],[],[]],[[13],[],[]],[[14],[],[]],[&quot;流局&quot;]]]}'"></iframe>
<details class="collapse entry" data-mark-red><summary>6巡目 (残り50) ❌</summary>
<ul class=tehai-state>
<li><svg><use href=#pai-2m></use></svg></li>
<li><svg><use href=#pai-3m></use></svg></li>
<li class=tsumo before="ツモ"><svg><use href=#pai-5mr></use></svg></li>
<li class=fuuro><ul class=consumed><li><svg><use href=#pai-e></use></svg></li><li><svg><use href=#pai-e></use></svg></li><li><svg><use href=#pai-e></use></svg></li></ul></li>
</ul>
<span class=role>プレイヤー: </span><span>打 <svg><use href=#pai-2m></use></svg></span>
<br><span class=role>Mortal: </span>打 <svg><use href=#pai-5mr></use></svg>
<details><summary>候補</summary>
<table class=data>
<thead><tr><th>打牌<th>Q<th>確率</tr></thead>
<tr><td>打 <svg><use href=#pai-5mr></use></svg><td>1.500<td>75.0%</tr>
<tr><td>打 <svg><use href=#pai-2m></use></svg><td>-0.800<td>10.0%</tr>
</table>
<!-- GEMINI_COACH_ENTRY_START --><div>old coach</div><!-- GEMINI_COACH_ENTRY_END -->
</details></details>
</section>
</body></html>"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample_mortal.html"
            p.write_text(sample_html, encoding="utf-8")
            review = parse_mjai_html(p)

        self.assertEqual(review.player_name, "Hero")
        self.assertEqual(review.rating, "94.25")
        self.assertEqual(review.total_entries, 1)
        self.assertEqual(len(review.mistakes), 1)
        m = review.mistakes[0]
        self.assertEqual(m.hand, ["2m", "3m"])
        self.assertEqual(m.melds, [["東", "東", "東"]])
        self.assertEqual(m.trigger_label, "ツモ 赤5m")
        self.assertEqual(m.player_action, "打 2m")
        self.assertEqual(m.ai_action, "打 赤5m")
        self.assertAlmostEqual(m.ev_loss, 2.3, places=4)


if __name__ == "__main__":
    unittest.main()
