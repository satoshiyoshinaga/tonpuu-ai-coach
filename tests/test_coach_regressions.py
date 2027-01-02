"""Regression test suite for tonpuu-ai-coach/coach.

Covers past bug fixes tracked in git history:
- dfe6441: Tenhou/6 -> MJAI meld matching (tile + caller direction, no premature trigger)
- e321e15 / 5277e01: Miai reach+dahai label parsing, end_kyoku skip, tile_danger & pt_per_unit
- 442ada5: Kan-dora future leak in board_snapshot.reconstruct_snapshot_from_klog
- bbdec1e: Separation of omote-dora and red-dora labels in shanten.py
- 20f65fb: Live ukeire (public_counts subtraction / dead tiles) and yaku-nashi dama check
- 645d555: Miai-primary / Mortal-toggle HTML rendering and idempotency

Run with:
  python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import unittest
from pathlib import Path

from coach.board_snapshot import reconstruct_snapshot_from_klog
from coach.gemini_coach import CoachingResult
from coach.mikiri_runner import (
    _actual_action_after,
    _extract_tile_danger_summary,
    _parse_call_from_draw,
    bot_pt_per_unit_4p,
    format_mikiri_option_ja,
    tenhou6_to_mjai_events,
)
from coach.parser import CandidateAction, GameReview, MistakeEntry
from coach.renderer import _build_dual_toggle_summary_html, _strip_existing_coach_blocks
from coach.shanten import analyze_action_effect


class TestMikiriConverterRegressions(unittest.TestCase):
    """Regressions for coach/mikiri_runner.py (dfe6441, e321e15, 5277e01)."""

    def test_parse_call_from_draw_directions(self) -> None:
        ev, off = _parse_call_from_draw("p464646", actor=1, target=0)
        self.assertEqual((ev["type"], ev["pai"], off), ("pon", "F", 1))

        ev, off = _parse_call_from_draw("46p4646", actor=2, target=0)
        self.assertEqual((ev["type"], ev["pai"], off), ("pon", "F", 2))

        ev, off = _parse_call_from_draw("4646p46", actor=3, target=0)
        self.assertEqual((ev["type"], ev["pai"], off), ("pon", "F", 3))

        ev, off = _parse_call_from_draw("c252627", actor=3, target=2)
        self.assertEqual((ev["type"], ev["pai"], off), ("chi", "5p", 1))
        self.assertEqual(ev["consumed"], ["6p", "7p"])

        ev, off = _parse_call_from_draw("m41414141", actor=1, target=0)
        self.assertEqual((ev["type"], ev["pai"], off), ("daiminkan", "E", 1))

        ev, off = _parse_call_from_draw("41m414141", actor=2, target=0)
        self.assertEqual((ev["type"], ev["pai"], off), ("daiminkan", "E", 2))

        ev, off = _parse_call_from_draw("414141m41", actor=3, target=0)
        self.assertEqual((ev["type"], ev["pai"], off), ("daiminkan", "E", 3))

    def test_tenhou6_meld_no_premature_trigger_and_pon_detected(self) -> None:
        """Regression for dfe6441 (261219-8c325ebe East-3):

        seat 3 has 'c252627' (chi 5p from seat 2) queued in draws, and seat 1 (viewer)
        has 'p464646' (pon 發 from seat 0) queued in draws.
        seat 0's discard of 1m must NOT prematurely trigger seat 3's chi; seat 2's 5p
        must trigger seat 3's chi; and seat 0's subsequent 發 must trigger seat 1's pon.
        """
        # Minimal 1-kyoku Tenhou/6 log starting with dealer=2 (East-3: kyoku_num=2)
        base_hand = [11, 12, 13, 21, 22, 23, 31, 32, 33, 41, 41, 46, 46]
        klog = [
            [2, 0, 0],  # East-3, 0 honba, 0 kyotaku -> oya = 2
            [25000, 25000, 25000, 25000],
            [11],  # dora indicator
            [],
            # seat 0: draws 1m, then draws 發(46) and discards both
            base_hand, [11, 46], [60, 60],
            # seat 1 (viewer): draws 2p, discards 2p, then pons seat 0's 發(46)
            base_hand, [22, "p464646"], [60, 41],
            # seat 2 (oya): draws 25(5p), discards 25(5p), then draws 3m
            base_hand, [25, 13], [60, 60],
            # seat 3: chis seat 2's 5p ('c252627'), discards 9p(29)
            base_hand, ["c252627", 14], [29, 60],
        ]
        game_data = {"log": [klog], "name": ["p0", "viewer", "p2", "p3"]}
        events, _ = tenhou6_to_mjai_events(game_data, viewer_seat=1)

        # Find seat 3's chi: must target seat 2 on 5p
        chis = [e for e in events if e["type"] == "chi"]
        self.assertEqual(len(chis), 1)
        self.assertEqual(chis[0]["actor"], 3)
        self.assertEqual(chis[0]["target"], 2)
        self.assertEqual(chis[0]["pai"], "5p")

        # Find seat 0's discard of F (發): immediately followed by seat 1's pon F
        f_idx = next(
            i for i, e in enumerate(events) if e["type"] == "dahai" and e["actor"] == 0 and e["pai"] == "F"
        )
        self.assertEqual(events[f_idx + 1]["type"], "pon")
        self.assertEqual(events[f_idx + 1]["actor"], 1)
        self.assertEqual(events[f_idx + 1]["target"], 0)
        self.assertEqual(events[f_idx + 1]["pai"], "F")

        # _actual_action_after must recognize the viewer's pon (NOT pass!)
        actual = _actual_action_after(events, f_idx, viewer_seat=1)
        self.assertEqual(actual, ("call", "發", "ポン 發"))

    def test_format_mikiri_option_ja_reach_and_red(self) -> None:
        self.assertEqual(
            format_mikiri_option_ja({"label": "reach+dahai 5pr (tedashi)", "mjai": {"type": "reach", "actor": 0}}),
            ("riichi", "赤5p", "立直打 赤5p"),
        )
        self.assertEqual(
            format_mikiri_option_ja({"label": "reach+dahai 5m (tedashi)", "mjai": {"type": "reach", "actor": 0}}),
            ("riichi", "5m", "立直打 5m"),
        )
        self.assertEqual(
            format_mikiri_option_ja({"label": "dahai 4s (tedashi)", "mjai": {"type": "dahai", "actor": 0, "pai": "4s"}}),
            ("discard", "4s", "打 4s"),
        )
        self.assertEqual(
            format_mikiri_option_ja({"label": "pass", "mjai": {"type": "none"}}),
            ("pass", "", "スルー"),
        )

    def test_actual_action_after_skips_end_kyoku(self) -> None:
        """Regression: opponent discard immediately followed by end_kyoku (ron/ryukyoku) must return None."""
        events = [
            {"type": "dahai", "actor": 2, "pai": "7p", "tsumogiri": False},
            {"type": "end_kyoku"},
        ]
        self.assertIsNone(_actual_action_after(events, 0, viewer_seat=0))

        events_reach = [
            {"type": "dahai", "actor": 2, "pai": "7p", "tsumogiri": False},
            {"type": "reach_accepted", "actor": 2},
            {"type": "end_kyoku"},
        ]
        self.assertIsNone(_actual_action_after(events_reach, 0, viewer_seat=0))

    def test_actual_action_after_skips_kan_dora_reveal(self) -> None:
        """Regression: opponent discard after kakan/daiminkan emits dora before end_kyoku or meld."""
        # Opponent discards after kakan -> dora reveal -> end_kyoku (viewer ron)
        events_ron = [
            {"type": "dahai", "actor": 1, "pai": "8s", "tsumogiri": True},
            {"type": "dora", "dora_marker": "4s"},
            {"type": "end_kyoku"},
        ]
        self.assertIsNone(_actual_action_after(events_ron, 0, viewer_seat=3))

        # Opponent discards after kakan -> dora reveal -> viewer calls pon
        events_pon = [
            {"type": "dahai", "actor": 1, "pai": "2s", "tsumogiri": False},
            {"type": "dora", "dora_marker": "4s"},
            {"type": "pon", "actor": 3, "target": 1, "pai": "2s", "consumed": ["2s", "2s"]},
        ]
        self.assertEqual(_actual_action_after(events_pon, 0, viewer_seat=3), ("call", "2s", "ポン 2s"))

        # Opponent riichi discard after kakan -> reach_accepted -> dora -> end_kyoku
        events_riichi_dora_ron = [
            {"type": "dahai", "actor": 1, "pai": "6p", "tsumogiri": False},
            {"type": "reach_accepted", "actor": 1},
            {"type": "dora", "dora_marker": "7m"},
            {"type": "end_kyoku"},
        ]
        self.assertIsNone(_actual_action_after(events_riichi_dora_ron, 0, viewer_seat=3))

        # Opponent discards after kakan -> dora reveal -> next player draws (viewer passed)
        events_pass = [
            {"type": "dahai", "actor": 1, "pai": "2s", "tsumogiri": False},
            {"type": "dora", "dora_marker": "4s"},
            {"type": "tsumo", "actor": 2, "pai": "?"},
        ]
        self.assertEqual(_actual_action_after(events_pass, 0, viewer_seat=3), ("pass", "", "スルー"))

    def test_bot_pt_per_unit_4p_matches_mikiri_c_api(self) -> None:
        # 4p C: weights=[3,3,9,1] -> 12500 * 16 / (1.5 * 10000) = 13.333333...
        self.assertAlmostEqual(bot_pt_per_unit_4p("C"), 40.0 / 3.0, places=6)
        # 4p B: weights=[6,6,6,1] -> 12500 * 19 / (1.5 * 10000) = 15.833333...
        self.assertAlmostEqual(bot_pt_per_unit_4p("B"), 19.0 * 1.25 / 1.5, places=6)

    def test_extract_tile_danger_summary(self) -> None:
        probs = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] * (37 * 3)
        # Set tile index 2 ("3m"), opponent 2 (上家) to 95% safe -> 5.0% deal-in
        base = (2 * 3 + 2) * 7
        probs[base] = 0.95
        probs[base + 1] = 0.05
        td = {"physical_tiles": 37, "opponents": 3, "classes": 7, "probs": probs}
        summary = _extract_tile_danger_summary(td)
        self.assertIsNotNone(summary)
        self.assertIn("3m", summary)
        self.assertEqual(summary["3m"], [0.0, 0.0, 5.0])


class TestBoardSnapshotRegressions(unittest.TestCase):
    """Regressions for coach/board_snapshot.py (442ada5)."""

    def test_kandora_no_future_leak_before_ankan(self) -> None:
        """Regression for 442ada5: dora_indicators must NOT leak future kan-dora before kan happens."""
        hand0 = [11, 11, 11, 11, 21, 22, 23, 31, 32, 33, 41, 42, 43]
        other = [12, 13, 14, 24, 25, 26, 34, 35, 36, 44, 45, 46, 47]
        # seat 0 draws 19 on turn 1 (discards 19), then on turn 2 draws 29, declares ankan '111111a11',
        # draws rinshan 39, discards 39. klog[2] contains BOTH initial dora (31) and kan-dora (21).
        klog = [
            [0, 0, 0],
            [25000, 25000, 25000, 25000],
            [31, 21],  # 1s (dora 2s) + kan-dora 1p (dora 2p)
            [],
            hand0, [19, 29, 39], [60, "111111a11", 60],
            other, [15, 16], [60, 60],
            other, [27, 28], [60, 60],
            other, [37, 38], [60, 60],
        ]

        # Turn 1 (before ankan): only 1 dora indicator must be visible
        snap_t1 = reconstruct_snapshot_from_klog(
            klog, player_seat=0, target_turn=1, trigger_label="自摸 9m"
        )
        self.assertIsNotNone(snap_t1)
        self.assertEqual(snap_t1.dora_indicators, ["1s"])
        self.assertEqual(snap_t1.dora_tiles, ["2s"])

        # Turn 2 after seat 0's ankan (seat 1's turn 2): 2 dora indicators must be visible
        snap_t2 = reconstruct_snapshot_from_klog(
            klog, player_seat=1, target_turn=2, trigger_label="自摸 6m"
        )
        self.assertIsNotNone(snap_t2)
        self.assertEqual(snap_t2.dora_indicators, ["1s", "1p"])
        self.assertEqual(snap_t2.dora_tiles, ["2s", "2p"])


class TestShantenAndYakuRegressions(unittest.TestCase):
    """Regressions for coach/shanten.py (bbdec1e, 20f65fb)."""

    def test_omote_dora_and_red_dora_separated(self) -> None:
        """Regression for bbdec1e: omote-dora and red-dora must be labeled separately without double counting."""
        # Hand (13 tiles) + draw 9p, discard 9p -> tenpai waiting on 6p/9p? Let's make clear pinfu tanyao wait 3p/6p
        # 2m 3m 4m | 4m 赤5m 6m | 4p 5p | 3s 4s 5s | 7s 7s + draw 9m -> discard 9m
        hand = ["2m", "3m", "4m", "4m", "赤5m", "6m", "4p", "5p", "3s", "4s", "5s", "7s", "7s"]
        out = analyze_action_effect(
            hand=hand,
            num_melds=0,
            trigger_label="自摸 9m",
            action="打 9m",
            dora_tiles=["5m"],  # 赤5m is both omote-dora (1) AND red-dora (1) -> total 2 dora
            round_wind="東",
            seat_wind="南",
        )
        self.assertIsNotNone(out)
        self.assertIn("表ドラ1", out)
        self.assertIn("赤1", out)
        # Pinfu(1) + Tanyao(1) + omote(1) + red(1) = 4 han (on 3p/6p wait; wait 3p/6p both tanyao+pinfu -> 計4翻)
        self.assertIn("計4翻", out)

    def test_yaku_nashi_dama_tenpai(self) -> None:
        """Regression for 20f65fb: tenpai with no yaku must be explicitly marked as 役なし."""
        # 1m 2m 3m | 4m 5m 6m | 7p 8p 9p | 2s 4s | 東 東 (seat=南, round=東 -> 東 is bakaze! use 西 instead)
        hand = ["1m", "2m", "3m", "4m", "5m", "6m", "7p", "8p", "9p", "2s", "4s", "西", "西"]
        out = analyze_action_effect(
            hand=hand,
            num_melds=0,
            trigger_label="自摸 9s",
            action="打 9s",
            dora_tiles=["1p"],
            round_wind="東",
            seat_wind="南",
        )
        self.assertIsNotNone(out)
        self.assertIn("役なし", out)

    def test_live_ukeire_and_dead_tiles(self) -> None:
        """Regression for 20f65fb: 4-visible tiles must be reported as 枯れ with 0 remaining."""
        # Kanchan 3s wait (2s 4s) with all four 3s already visible in public_counts
        hand = ["1m", "2m", "3m", "4m", "5m", "6m", "7p", "8p", "9p", "2s", "4s", "西", "西"]
        public_counts = {"3s": 4}
        out = analyze_action_effect(
            hand=hand,
            num_melds=0,
            trigger_label="自摸 9s",
            action="打 9s",
            public_counts=public_counts,
            round_wind="東",
            seat_wind="南",
        )
        self.assertIsNotNone(out)
        self.assertIn("枯れ", out)
        self.assertIn("3s", out)

    def test_miai_bare_chi_and_pon_calls_shanten_and_yakuhai(self) -> None:
        """Regression: Miai bare call strings ('チー 4p' / 'ポン 1p') must consume tiles & pick discard."""
        hand = ["4m", "8m", "1p", "1p", "2p", "3p", "8p", "9p", "5s", "赤5s"]
        melds = [["中", "中", "中"]]
        chi_out = analyze_action_effect(
            hand=hand,
            num_melds=1,
            trigger_label="上家打 4p",
            action="チー 4p",
            melds=melds,
            dora_tiles=["3m"],
            round_wind="東",
            seat_wind="南",
        )
        self.assertIsNotNone(chi_out)
        self.assertIn("1向聴", chi_out)
        self.assertNotIn("役なし", chi_out)

        pon_out = analyze_action_effect(
            hand=hand,
            num_melds=1,
            trigger_label="下家打 1p",
            action="ポン 1p",
            melds=melds,
            dora_tiles=["3m"],
            round_wind="東",
            seat_wind="南",
        )
        self.assertIsNotNone(pon_out)
        self.assertIn("1向聴", pon_out)

        # Tenpai chi with existing 中 meld must recognize yakuhai 中 (not 役なし)
        tenpai_hand = ["1p", "1p", "2p", "3p", "8p", "9p", "5s", "赤5s", "5s", "8m"]
        tenpai_chi = analyze_action_effect(
            hand=tenpai_hand,
            num_melds=1,
            trigger_label="上家打 4p",
            action="チー 4p",
            melds=melds,
            dora_tiles=["3m"],
            round_wind="東",
            seat_wind="南",
        )
        self.assertIsNotNone(tenpai_chi)
        self.assertIn("聴牌", tenpai_chi)
        self.assertIn("中", tenpai_chi)
        self.assertNotIn("役なし", tenpai_chi)


class TestRendererRegressions(unittest.TestCase):
    """Regressions for coach/renderer.py (645d555)."""

    def test_dual_toggle_html_and_strip_idempotency(self) -> None:
        dummy_m = MistakeEntry(
            entry_index=0,
            kyoku_id="kyoku-0-0",
            kyoku_label="東1局",
            end_status="流局",
            turn_label="5巡目",
            turn_num=5,
            remaining_tiles=50,
            player_seat=0,
            player_wind="東",
            is_dealer=True,
            scores=[25000, 25000, 25000, 25000],
            player_rank=1,
            score_diff_top=0,
            score_diff_last=0,
            dora_indicators=["1m"],
            dora_tiles=["2m"],
            riichi_players=[],
            hand=["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s", "東", "東", "白", "9m"],
            melds=[],
            trigger_label="自摸 4m",
            player_action="打 白",
            ai_action="打 9m",
            ai_name="Miai C (東風)",
            ev_label="pt",
            player_ev=-0.5,
            ai_ev=0.0,
            ev_loss=0.5,
            candidates=[CandidateAction(action="打 9m", ev=5.0, prob=95.0)],
            kyoku_log=None,
        )
        mortal_rev = GameReview(
            html_path=Path("dummy.html"),
            ai_name="Mortal",
            game_length="東風",
            player_id=0,
            player_name="tester",
            rating="92.0",
            rule="玉の間東喰赤",
            players=["tester", "p1", "p2", "p3"],
            total_entries=50,
            mistakes=[dummy_m],
        )
        miai_rev = GameReview(
            html_path=Path("dummy.html"),
            ai_name="Miai C (東風)",
            game_length="東風",
            player_id=0,
            player_name="tester",
            rating="70.0%",
            rule="玉の間東喰赤",
            players=["tester", "p1", "p2", "p3"],
            total_entries=50,
            mistakes=[dummy_m],
        )
        res = CoachingResult(model="test-model", overall_summary="総評テスト", focus_themes=["テーマ1"], advices=[])
        card_html = _build_dual_toggle_summary_html(
            mortal_review=mortal_rev,
            mortal_top=[dummy_m],
            miai_review=miai_rev,
            miai_top=[dummy_m],
            miai_result=res,
            miai_extras={0: {"mortal_agreed": True, "danger_notes": {"白": "上家3.2%"}}},
            miai_s_threshold=0.40,
            miai_a_threshold=0.15,
            mortal_s_threshold=3.0,
            mortal_a_threshold=1.5,
            mortal_to_miai={0: {"verdict": "both_agree_same"}},
        )
        self.assertIn("gcSwitchAI", card_html)
        self.assertIn('data-gc-panel="miai"', card_html)
        self.assertIn('data-gc-panel="mortal"', card_html)
        self.assertIn("🔴 両AI共通NG", card_html)
        self.assertIn("上家3.2%", card_html)
        # Stripping injected block must restore empty string cleanly
        self.assertEqual(_strip_existing_coach_blocks(card_html), "")

    def test_dynamic_mikiri_env_and_failed_coach_retry(self) -> None:
        import os
        import tempfile
        from unittest.mock import patch

        from coach.mikiri_runner import (
            resolve_default_cache_dir,
            resolve_default_mikiri_cli,
            resolve_default_model_path,
        )
        from coach.server import has_gemini_coach

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cli_p = tdir / "custom-mikiri"
            mod_p = tdir / "custom.safetensors"
            data_p = tdir / "custom_data"
            with patch.dict(
                os.environ,
                {
                    "MIKIRI_CLI": str(cli_p),
                    "MIKIRI_MODEL": str(mod_p),
                    "TONPUU_DATA_DIR": str(data_p),
                },
                clear=False,
            ):
                self.assertEqual(resolve_default_mikiri_cli(), cli_p)
                self.assertEqual(resolve_default_model_path(), mod_p)
                self.assertEqual(resolve_default_cache_dir(), data_p / "reports" / "mikiri_cache")

            failed_html = tdir / "failed.html"
            failed_html.write_text(
                "<!-- GEMINI_COACH_SUMMARY_START -->"
                "<div>gemini-3.8-flash (API失敗・盤面のみ表示) ※Gemini API エラー（GEMINI_API_KEY が設定されていません）</div>"
                "<!-- GEMINI_COACH_SUMMARY_END -->",
                encoding="utf-8",
            )
            self.assertFalse(has_gemini_coach(failed_html))

            ok_html = tdir / "ok.html"
            ok_html.write_text(
                "<!-- GEMINI_COACH_SUMMARY_START --><div>正常な総評</div><!-- GEMINI_COACH_SUMMARY_END -->",
                encoding="utf-8",
            )
            self.assertTrue(has_gemini_coach(ok_html))

    def test_gemini_fast_fallback_on_503_and_model_chain(self) -> None:
        import io
        import json
        import os
        import urllib.error
        from unittest.mock import patch

        from coach.gemini_coach import call_gemini_generate_content, resolve_model_chain

        # 1. Model chain resolution & deduplication
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GEMINI_MODEL", None)
            os.environ.pop("GEMINI_FALLBACK_MODELS", None)
            self.assertEqual(
                resolve_model_chain(),
                ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
            )
            self.assertEqual(
                resolve_model_chain(model="gemini-3.5-flash-lite"),
                ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
            )

        with patch.dict(os.environ, {"GEMINI_FALLBACK_MODELS": ""}, clear=False):
            self.assertEqual(resolve_model_chain(model="gemini-3.8-flash"), ["gemini-3.8-flash"])

        with patch.dict(os.environ, {"GEMINI_FALLBACK_MODELS": "gemini-3.6-flash, gemini-3.5-flash-lite"}, clear=False):
            self.assertEqual(
                resolve_model_chain(model="gemini-3.8-flash"),
                ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"],
            )

        # 2. Immediate fallback on 503 without sleeping, with capped timeout on primary
        called_urls: list[str] = []
        called_timeouts: list[int | None] = []

        class _FakeResp:
            def __init__(self, data: dict) -> None:
                self._raw = json.dumps(data).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *args: object) -> None:
                return None

        def _fake_urlopen(req, timeout=None, context=None):  # type: ignore[no-untyped-def]
            called_urls.append(req.full_url)
            called_timeouts.append(timeout)
            if "gemini-3.8-flash" in req.full_url:
                raise urllib.error.HTTPError(
                    req.full_url,
                    503,
                    "Service Unavailable",
                    hdrs=None,  # type: ignore[arg-type]
                    fp=io.BytesIO(b'{"error":{"code":503,"status":"UNAVAILABLE"}}'),
                )
            return _FakeResp({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

        with patch("coach.gemini_coach.urllib.request.urlopen", side_effect=_fake_urlopen), patch(
            "coach.gemini_coach.time.sleep"
        ) as mock_sleep:
            raw, used_model = call_gemini_generate_content(
                {"contents": []},
                api_key="dummy-key",
                model="gemini-3.8-flash",
                fallback_models=["gemini-3.5-flash-lite"],
                timeout=180,
                fallback_timeout=45,
            )
            self.assertEqual(used_model, "gemini-3.5-flash-lite")
            self.assertEqual(raw["candidates"][0]["content"]["parts"][0]["text"], "ok")
            self.assertEqual(len(called_urls), 2)
            self.assertIn("gemini-3.8-flash", called_urls[0])
            self.assertIn("gemini-3.5-flash-lite", called_urls[1])
            self.assertEqual(called_timeouts, [45, 180])
            mock_sleep.assert_not_called()

        # 3. Non-retryable 400 error must NOT fallback
        called_urls_400: list[str] = []

        def _fake_urlopen_400(req, timeout=None, context=None):  # type: ignore[no-untyped-def]
            called_urls_400.append(req.full_url)
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b'{"error":{"code":400,"status":"INVALID_ARGUMENT"}}'),
            )

        with patch("coach.gemini_coach.urllib.request.urlopen", side_effect=_fake_urlopen_400), patch(
            "coach.gemini_coach.time.sleep"
        ) as mock_sleep:
            with self.assertRaises(RuntimeError) as ctx:
                call_gemini_generate_content(
                    {"contents": []},
                    api_key="dummy-key",
                    model="gemini-3.8-flash",
                    fallback_models=["gemini-3.7-flash"],
                )
            self.assertIn("HTTP 400", str(ctx.exception))
            self.assertEqual(len(called_urls_400), 1)
            mock_sleep.assert_not_called()

    def test_miai_fact_panel_rendered_without_gemini_advice(self) -> None:
        """When Gemini advices are omitted, dual-toggle HTML renders deterministic Miai fact panels."""
        dummy_m = MistakeEntry(
            entry_index=0,
            kyoku_id="kyoku-1-0",
            kyoku_label="東2局",
            end_status="流局",
            turn_label="11巡目",
            turn_num=11,
            remaining_tiles=20,
            player_seat=0,
            player_wind="北",
            is_dealer=False,
            scores=[21000, 23000, 33000, 22000],
            player_rank=4,
            score_diff_top=-12000,
            score_diff_last=0,
            dora_indicators=["9s"],
            dora_tiles=["1s"],
            riichi_players=["上家"],
            hand=["3m", "4m", "5m", "6m", "7m", "1p", "2p", "4p", "5s", "7s", "8s", "8s", "中"],
            melds=[],
            trigger_label="自摸 8m",
            player_action="打 1p",
            ai_action="打 中",
            ai_name="Miai C (東風)",
            ev_label="pt",
            player_ev=-0.6487,
            ai_ev=0.0,
            ev_loss=0.6487,
            candidates=[
                CandidateAction(action="打 中", ev=10.831, prob=100.0),
                CandidateAction(action="打 1p", ev=-7.407, prob=0.0),
            ],
        )
        miai_review = GameReview(
            html_path=Path("dummy.html"),
            ai_name="Miai C (東風)",
            game_length="東風",
            player_id=0,
            player_name="test",
            rating="64.8%",
            rule="東風",
            players=["p0", "p1", "p2", "p3"],
            total_entries=88,
            mistakes=[dummy_m],
        )
        miai_result = CoachingResult(
            model="Miai 数値評価＋計算済みファクト",
            overall_summary="",
            focus_themes=[],
            advices=[],
        )
        miai_extras = {
            0: {
                "mortal_agreed": True,
                "mortal_qloss": 2.5,
                "mortal_rec": "打 中",
                "top_k": [
                    {"action": "打 中", "prob": 1.0, "logit": 10.831},
                    {"action": "打 1p", "prob": 0.0, "logit": -7.407},
                ],
                "tile_danger": {
                    "中": [3.93, 0.18, 1.58],
                    "1p": [0.41, 0.11, 11.2],
                },
                "danger_notes": {"1p": "上家11.2%", "中": "下家3.9% / 上家1.6%"},
            }
        }
        card_html = _build_dual_toggle_summary_html(
            mortal_review=miai_review,
            mortal_top=[dummy_m],
            miai_review=miai_review,
            miai_top=[dummy_m],
            miai_result=miai_result,
            miai_extras=miai_extras,
            miai_s_threshold=0.4,
            miai_a_threshold=0.1,
            mortal_s_threshold=3.0,
            mortal_a_threshold=1.5,
        )
        self.assertIn("gc-fact-panel", card_html)
        self.assertIn("向聴・受け入れ同一", card_html)
        self.assertIn("11.2%", card_html)
        self.assertIn("gcCopyFact", card_html)
        self.assertIn("gcFallbackCopy", card_html)
        self.assertIn("📋 局面をコピーして AGY に聞く", card_html)
        self.assertEqual(_strip_existing_coach_blocks(card_html), "")

    def test_single_view_without_miai_recommends_local_miai_without_empty_advice_col(self) -> None:
        """Without Miai and without --with-gemini, single-view shows local Miai recommendation and no blank right column."""
        from coach.renderer import _build_summary_html

        dummy_m = MistakeEntry(
            entry_index=0,
            kyoku_id="kyoku-0-0",
            kyoku_label="東1局",
            end_status="流局",
            turn_label="6巡目",
            turn_num=6,
            remaining_tiles=45,
            player_seat=0,
            player_wind="東",
            is_dealer=True,
            scores=[25000, 25000, 25000, 25000],
            player_rank=1,
            score_diff_top=0,
            score_diff_last=0,
            dora_indicators=["1m"],
            dora_tiles=["2m"],
            riichi_players=[],
            hand=["2m", "3m", "4m", "2p", "3p", "4p", "5s", "6s", "7s", "東", "東", "白", "中"],
            melds=[],
            trigger_label="自摸 發",
            player_action="打 白",
            ai_action="打 中",
            ai_name="akochan",
            ev_label="EV",
            player_ev=100.0,
            ai_ev=120.0,
            ev_loss=3.2,
            candidates=[],
        )
        rev = GameReview(
            html_path=Path("dummy.html"),
            ai_name="akochan",
            game_length="東風",
            player_id=0,
            player_name="Hero",
            rating="88.5",
            rule="東風",
            players=["Hero", "p1", "p2", "p3"],
            total_entries=50,
            mistakes=[dummy_m],
        )
        res = CoachingResult(
            model="盤面スコアカード表示（Miai 未検出）",
            overall_summary="",
            focus_themes=[],
            advices=[],
        )
        html_out = _build_summary_html(rev, [dummy_m], res)
        self.assertIn("gc-miai-recommend", html_out)
        self.assertIn("mikiri-cli", html_out)
        self.assertIn("盤面スコアカード表示（Miai 未検出）", html_out)
        self.assertNotIn('<div class="gc-mistake-text">', html_out)
        self.assertEqual(_strip_existing_coach_blocks(html_out), "")


class TestDashboardRegressions(unittest.TestCase):
    """Regressions for coach/dashboard.py (point x AI interactive dashboard)."""

    def test_load_and_build_dashboard_html_with_auto_player_and_escaping(self) -> None:
        import json
        import tempfile
        from pathlib import Path

        from coach.dashboard import (
            build_dashboard_html,
            load_dashboard_rows,
            main as dashboard_main,
            render_text_summary,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            reports = root / "reports"
            inbox.mkdir()
            reports.mkdir()

            games = [
                {
                    "ref": "261101-game-0001",
                    "title": ["玉の間東喰赤", "2026/11/01 20:00:00"],
                    "name": ["OpponentA", "Test<Player>", "OpponentB", "OpponentC"],
                    "dan": ["雀聖★1", "雀聖★3", "雀豪★3", "雀聖★2"],
                    "rate": [2000, 4600, 1800, 3100],
                    "sc": [20000, -10.0, 35000, 25.0, 25000, 5.0, 20000, -20.0],
                },
                {
                    "ref": "261202-game-0002",
                    "title": ["玉の間東喰赤", "2026/12/02 21:30:00"],
                    "name": ["Test<Player>", "OpponentA", "OpponentB", "OpponentC"],
                    "dan": ["雀聖★3", "雀聖★1", "雀豪★3", "雀聖★2"],
                    "rate": [4720, 1950, 1820, 3050],
                    "sc": [15000, -25.0, 32000, 22.0, 28000, 8.0, 25000, -5.0],
                },
            ]
            for g in games:
                (inbox / f"{g['ref']}.json").write_text(
                    json.dumps(g, ensure_ascii=False), encoding="utf-8"
                )

            (reports / "mortal_summary.jsonl").write_text(
                "\n".join([
                    json.dumps({"ref": "261101-game-0001", "rating": 94.5, "match_rate": 83.2}),
                    json.dumps({"ref": "261202-game-0002", "rating": 92.1, "match_rate": 79.8}),
                ]),
                encoding="utf-8",
            )
            (reports / "miai_summary.jsonl").write_text(
                "\n".join([
                    json.dumps({"ref": "261101-game-0001", "avg_pt_loss": 0.045, "sa_rate": 8.5, "s_count": 2, "match_rate": 71.0, "common_ng_count": 1}),
                    json.dumps({"ref": "261202-game-0002", "avg_pt_loss": 0.072, "sa_rate": 12.0, "s_count": 5, "match_rate": 65.0, "common_ng_count": 3}),
                ]),
                encoding="utf-8",
            )

            # Auto-detect primary player when player_name is omitted
            player, rows = load_dashboard_rows(inbox, reports, player_name="")
            self.assertIn(player, {"Test<Player>", "OpponentA", "OpponentB", "OpponentC"})

            player, rows = load_dashboard_rows(inbox, reports, player_name="Test<Player>")
            self.assertEqual(player, "Test<Player>")
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["rank"], 1)
            self.assertEqual(rows[0]["rate"], 4600)
            self.assertEqual(rows[1]["rank"], 4)
            self.assertEqual(rows[1]["rate"], 4720)

            summary_txt = render_text_summary(player, rows)
            self.assertIn("2026-11", summary_txt)
            self.assertIn("2026-12", summary_txt)

            html_doc = build_dashboard_html(player, rows, default_window=20)
            self.assertIn("Test&lt;Player&gt;", html_doc)
            self.assertNotIn("Test<Player>", html_doc)
            self.assertIn("Plotly.newPlot", html_doc)
            self.assertIn("4,720 pt", html_doc)

            out_html = reports / "out_dash.html"
            rc = dashboard_main([
                "--inbox", str(inbox),
                "--reports", str(reports),
                "--player", "Test<Player>",
                "--out", str(out_html),
                "--window", "20",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_html.is_file())

    def test_server_update_point_ai_dashboard_atomic_write(self) -> None:
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock

        from coach import server as srv

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            reports = root / "reports"
            inbox.mkdir()
            reports.mkdir()

            g = {
                "ref": "261227-game-0001",
                "title": ["玉の間東喰赤", "2026/12/27 18:00:00"],
                "name": ["Hero", "Opp1", "Opp2", "Opp3"],
                "dan": ["雀聖★3", "雀聖★1", "雀豪★3", "雀聖★2"],
                "rate": [2103, 1500, 1800, 3000],
                "sc": [33000, 23.0, 27000, 7.0, 22000, -8.0, 18000, -22.0],
            }
            (inbox / f"{g['ref']}.json").write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")

            with mock.patch.object(srv, "INBOX_DIR", inbox), \
                 mock.patch.object(srv, "REPORTS_DIR", reports), \
                 mock.patch.dict(srv.CONFIG, {"player_name": "Hero"}, clear=False):
                out = srv.update_point_ai_dashboard()
                self.assertIsNotNone(out)
                assert out is not None
                self.assertEqual(out, reports / "point_ai_dashboard.html")
                self.assertTrue(out.is_file())
                self.assertFalse((reports / "point_ai_dashboard.html.tmp").exists())
                self.assertIn("2,103 pt", out.read_text(encoding="utf-8"))

    def test_akochan_plain_html_fallback_and_require_gemini_flag(self) -> None:
        import json
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock

        from coach import server as srv
        from coach.dashboard import load_dashboard_rows
        from coach.stats import _iter_report_htmls

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            reports = root / "reports"
            inbox.mkdir()
            reports.mkdir()

            for ref in ("261227-ako-0001", "261227-both-0002"):
                g = {
                    "ref": ref,
                    "title": ["玉の間東喰赤", "2026/12/27 19:00:00"],
                    "name": ["Hero", "Opp1", "Opp2", "Opp3"],
                    "dan": ["雀聖★1", "雀聖★1", "雀豪★3", "雀聖★2"],
                    "rate": [2200, 1500, 1800, 3000],
                    "sc": [34000, 24.0, 26000, 6.0, 22000, -8.0, 18000, -22.0],
                }
                (inbox / f"{ref}.json").write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")

            minimal_report = "<html><head><title>牌譜検討</title></head><body></body></html>"
            (reports / "261227-ako-0001.html").write_text(minimal_report, encoding="utf-8")
            (reports / "261227-both-0002.html").write_text(minimal_report, encoding="utf-8")
            (reports / "261227-both-0002_mortal.html").write_text(minimal_report, encoding="utf-8")
            (reports / "point_ai_dashboard.html").write_text("<html><head><title>Dashboard</title></head></html>", encoding="utf-8")
            (reports / "portfolio_summary.html").write_text("<html><head><title>Portfolio</title></head></html>", encoding="utf-8")

            _, rows = load_dashboard_rows(inbox, reports, player_name="Hero")
            by_ref = {r["ref"]: r["html"] for r in rows}
            self.assertEqual(by_ref["261227-ako-0001"], "261227-ako-0001.html")
            self.assertEqual(by_ref["261227-both-0002"], "261227-both-0002_mortal.html")

            discovered = dict(_iter_report_htmls(reports, inbox))
            self.assertEqual(set(discovered.keys()), {"261227-ako-0001", "261227-both-0002"})
            self.assertEqual(discovered["261227-ako-0001"].name, "261227-ako-0001.html")
            self.assertEqual(discovered["261227-both-0002"].name, "261227-both-0002_mortal.html")

            fact_only = root / "fact_only.html"
            fact_only.write_text(
                "<!-- GEMINI_COACH_SUMMARY_START --><div class='gc-fact-panel'>fact</div><!-- GEMINI_COACH_SUMMARY_END -->",
                encoding="utf-8",
            )
            self.assertTrue(srv.has_gemini_coach(fact_only, require_gemini=False))
            self.assertFalse(srv.has_gemini_coach(fact_only, require_gemini=True))

            with_prose = root / "with_prose.html"
            with_prose.write_text(
                "<!-- GEMINI_COACH_SUMMARY_START --><div class='gc-summary-advice'>prose</div><!-- GEMINI_COACH_SUMMARY_END -->",
                encoding="utf-8",
            )
            self.assertTrue(srv.has_gemini_coach(with_prose, require_gemini=True))

            with mock.patch.dict(os.environ, {"COACH_WITH_GEMINI": "1"}, clear=False):
                srv.refresh_runtime_config()
                self.assertTrue(srv.CONFIG["coach_with_gemini"])
            srv.refresh_runtime_config()

    def test_mikiri_dahai_turn_uses_viewer_turn_and_reconstructs_hand_accurately(self) -> None:
        from coach.mikiri_runner import _reconstruct_viewer_hand, tenhou6_to_mjai_events

        # East 2-1 where calls cause seat 0 (shimocha) to be on draw #5 while
        # viewer (seat 3) has already completed turn #6 (drew 5p/cut 8p, drew 5s/cut 5s).
        klog = [
            [1, 1, 0],
            [13000, 37000, 29000, 21000],
            [12],
            [],
            [25, 33, 12, 31, 11, 44, 37, 24, 32, 43, 12, 18, 39],
            [27, 22, 46, 19, 42],
            [44, 43, 18, 60, 46],
            [39, 42, 43, 13, 42, 17, 23, 17, 36, 33, 43, 21, 41],
            [44, 34, "p434343", 21, "4242p42", 31],
            [39, 36, 34, 33, 23, 60],
            [13, 42, 38, 28, 28, 37, 41, 11, 38, 51, 14, 24, 45],
            [13, 19, 22, 37, "c232224", 15, "2828p28"],
            [41, 60, 45, 42, 11, 37, 37],
            [23, 11, 16, 19, 46, 46, 14, 26, 36, 16, 43, 36, 21],
            [29, 22, 36, 28, 25, 35, "4646p46"],
            [60, 19, 11, 43, 28, 60, 14],
            ["和了", [0, 0, 8000, -8000], [2, 3, 2, "30符4飜7700点"]],
        ]
        game_data = {
            "name": ["P0", "P1", "P2", "Hero"],
            "rule": {"aka51": 1, "aka52": 1, "aka53": 1},
            "log": [klog],
        }
        events, metas = tenhou6_to_mjai_events(game_data, viewer_seat=3)

        # Dealer (seat 1) first discard 9s occurs before viewer (seat 3) has drawn -> turn 0
        first_dahai_meta = next(
            m for e, m in zip(events, metas) if e.get("type") == "dahai" and e.get("actor") == 1
        )
        self.assertEqual(first_dahai_meta["turn"], 0)

        # Shimocha (seat 0) discards F (發) after viewer completed turn 6 -> turn must be 6 (not 5)
        f_dahai_meta = next(
            m
            for e, m in zip(events, metas)
            if e.get("type") == "dahai" and e.get("actor") == 0 and e.get("pai") == "F"
        )
        self.assertEqual(f_dahai_meta["turn"], 6)

        # 1) dahai trigger at turn 6: must reflect 5p draw / 8p discard and 5s draw / 5s discard
        hand_at_f = _reconstruct_viewer_hand(klog, viewer_seat=3, target_turn=6, trigger_label="下家打 發")
        self.assertEqual(
            hand_at_f,
            ["4m", "6m", "6m", "1p", "2p", "3p", "5p", "6p", "6s", "6s", "6s", "發", "發"],
        )

        # 2) dahai trigger at turn 0 (before viewer's first draw): initial 13-tile hand
        hand_at_0 = _reconstruct_viewer_hand(klog, viewer_seat=3, target_turn=0, trigger_label="対面打 9s")
        self.assertEqual(len(hand_at_0), 13)
        self.assertIn("9m", hand_at_0)
        self.assertIn("西", hand_at_0)

        # 3) tsumo trigger at turn 5 (before drawing 5p): still has 6p 8p
        hand_at_t5 = _reconstruct_viewer_hand(klog, viewer_seat=3, target_turn=5, trigger_label="自摸 5p")
        self.assertEqual(
            hand_at_t5,
            ["4m", "6m", "6m", "1p", "2p", "3p", "6p", "8p", "6s", "6s", "6s", "發", "發"],
        )

        # 4) post-meld discard trigger at turn 7 (pon 發): 2x 發 consumed -> 11 concealed tiles
        hand_at_meld = _reconstruct_viewer_hand(klog, viewer_seat=3, target_turn=7, trigger_label="pon 發")
        self.assertEqual(
            hand_at_meld,
            ["4m", "6m", "6m", "1p", "2p", "3p", "5p", "6p", "6s", "6s", "6s"],
        )

        # 5) board_snapshot at post-meld discard trigger must already include the called meld
        from coach.board_snapshot import reconstruct_snapshot_from_klog

        snap_meld = reconstruct_snapshot_from_klog(klog, player_seat=3, target_turn=7, trigger_label="pon 發")
        self.assertIsNotNone(snap_meld)
        assert snap_meld is not None
        my_seat = next(s for s in snap_meld.seats if s.seat == 3)
        self.assertEqual(len(my_seat.melds), 1)
        self.assertEqual(my_seat.melds[0].kind, "p")

    def test_pon_priority_over_chi_and_ankan_rinshan_hand_and_snapshot(self) -> None:
        from coach.board_snapshot import reconstruct_snapshot_from_klog
        from coach.mikiri_runner import _reconstruct_viewer_hand, tenhou6_to_mjai_events

        # Case A: seat 1 discards 1m twice; seat 2 has chi 1m ('c111213') and seat 3 has pon 1m ('11p1111').
        # Pon must take priority over chi on the first 1m discard.
        klog_pon_chi = [
            [1, 0, 0],
            [25000, 25000, 25000, 25000],
            [12],
            [],
            [16, 29, 24, 21, 45, 14, 38, 18, 11, 22, 33, 41, 42],
            [27],
            [43],
            [39, 42, 43, 13, 42, 17, 23, 17, 36, 33, 43, 11, 11],
            [41, 25],
            [11, 11],
            [45, 19, 12, 13, 24, 25, 26, 31, 32, 33, 41, 42, 43],
            ["c111213"],
            [45],
            [14, 11, 11, 21, 22, 23, 31, 32, 33, 41, 42, 43, 44],
            ["11p1111", 44],
            [44, 60],
            ["流局", [0, 0, 0, 0]],
        ]
        events, _ = tenhou6_to_mjai_events(
            {"name": ["P0", "P1", "P2", "Hero"], "log": [klog_pon_chi]},
            viewer_seat=3,
        )
        pon_idx = next(i for i, e in enumerate(events) if e.get("type") == "pon" and e.get("actor") == 3)
        chi_idx = next(i for i, e in enumerate(events) if e.get("type") == "chi" and e.get("actor") == 2)
        self.assertLess(pon_idx, chi_idx)

        # Case B: ankan on turn 1 followed by rinshan draw 7m (17) at the same turn 1
        klog_ankan = [
            [0, 0, 0],
            [25000, 25000, 25000, 25000],
            [12],
            [],
            [45, 45, 45, 13, 51, 21, 22, 52, 26, 35, 36, 41, 19],
            [45, 17],
            ["454545a45", 19],
            [11, 12, 13, 21, 22, 23, 31, 32, 33, 41, 42, 43, 44],
            [14],
            [60],
            [11, 12, 13, 21, 22, 23, 31, 32, 33, 41, 42, 43, 44],
            [15],
            [60],
            [11, 12, 13, 21, 22, 23, 31, 32, 33, 41, 42, 43, 44],
            [16],
            [60],
            ["流局", [0, 0, 0, 0]],
        ]
        hand_rinshan = _reconstruct_viewer_hand(klog_ankan, viewer_seat=0, target_turn=1, trigger_label="自摸 7m")
        self.assertEqual(len(hand_rinshan), 10)
        self.assertNotIn("白", hand_rinshan)

        snap_rinshan = reconstruct_snapshot_from_klog(klog_ankan, player_seat=0, target_turn=1, trigger_label="自摸 7m")
        self.assertIsNotNone(snap_rinshan)
        assert snap_rinshan is not None
        my_s0 = next(s for s in snap_rinshan.seats if s.seat == 0)
        self.assertEqual(len(my_s0.melds), 1)
        self.assertEqual(my_s0.melds[0].kind, "a")

        # Case C: batch verifier (coach.verify) passes cleanly on synthetic inbox
        import json
        import tempfile
        from pathlib import Path
        from coach.verify import verify_inbox

        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp)
            (inbox / "sample_pon_chi.json").write_text(
                json.dumps({"name": ["P0", "P1", "P2", "Hero"], "log": [klog_pon_chi]}, ensure_ascii=False),
                encoding="utf-8",
            )
            (inbox / "sample_ankan.json").write_text(
                json.dumps({"name": ["Hero", "P1", "P2", "P3"], "log": [klog_ankan]}, ensure_ascii=False),
                encoding="utf-8",
            )
            summary = verify_inbox(inbox, player_name="Hero")
            self.assertTrue(summary.ok)
            self.assertEqual(summary.games_checked, 2)
            self.assertGreater(summary.decisions_checked, 0)

    def test_pending_uuids_respects_sync_lookback_days_and_backfill_since(self) -> None:
        """get_pending_tonpuu_uuids should not backfill arbitrarily old cached games by default."""
        import tempfile
        from pathlib import Path
        from coach import server

        now_ts = 1_800_000_000
        recent_ts = now_ts - 5 * 86400
        old_ts = now_ts - 60 * 86400
        very_old_ts = now_ts - 180 * 86400

        sample_games = [
            {"uuid": "recent-1", "startTime": recent_ts, "modeId": 11},
            {"uuid": "old-1", "startTime": old_ts, "modeId": 11},
            {"uuid": "very-old-1", "startTime": very_old_ts, "modeId": 11},
        ]

        orig_inbox = server.INBOX_DIR
        orig_loaded = server.SYNC_STATE["loaded"]
        orig_games = server.SYNC_STATE["games"]
        orig_failed = set(server.FAILED_REFS)
        orig_lookback = server.CONFIG.get("sync_lookback_days")
        orig_backfill = server.CONFIG.get("backfill_since_ts")

        try:
            with tempfile.TemporaryDirectory() as tmp:
                server.INBOX_DIR = Path(tmp)
                server.SYNC_STATE["loaded"] = True
                server.SYNC_STATE["games"] = list(sample_games)
                server.FAILED_REFS.clear()

                # Default 30-day lookback: only recent-1 is pending
                server.CONFIG["sync_lookback_days"] = 30
                server.CONFIG["backfill_since_ts"] = 0
                res = server.get_pending_tonpuu_uuids(limit=10, now_ts=now_ts)
                self.assertEqual(res["uuids"], ["recent-1"])
                self.assertEqual(res["total_pending"], 1)
                self.assertEqual(res["sync_lookback_days"], 30)

                # Explicit --backfill-since overrides lookback window
                server.CONFIG["backfill_since_ts"] = now_ts - 90 * 86400
                res_bf = server.get_pending_tonpuu_uuids(limit=10, now_ts=now_ts)
                self.assertEqual(res_bf["uuids"], ["recent-1", "old-1"])

                # Lookback = 0 allows unlimited backfill
                server.CONFIG["backfill_since_ts"] = 0
                server.CONFIG["sync_lookback_days"] = 0
                res_all = server.get_pending_tonpuu_uuids(limit=10, now_ts=now_ts)
                self.assertEqual(res_all["uuids"], ["recent-1", "old-1", "very-old-1"])
        finally:
            server.INBOX_DIR = orig_inbox
            server.SYNC_STATE["loaded"] = orig_loaded
            server.SYNC_STATE["games"] = orig_games
            server.FAILED_REFS.clear()
            server.FAILED_REFS.update(orig_failed)
            server.CONFIG["sync_lookback_days"] = orig_lookback
            server.CONFIG["backfill_since_ts"] = orig_backfill

    def test_portfolio_html_renders_miai_primary_scorecard_and_thresholds(self) -> None:
        """portfolio_html renders Miai avg_pt_loss scorecard, push/fold, S+A, and review badges."""
        import json
        import tempfile
        from pathlib import Path
        from coach.portfolio import analyze_portfolio
        from coach.portfolio_html import render_portfolio_html

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            reports = root / "reports"
            inbox.mkdir()
            reports.mkdir()

            miai_lines = []
            for idx, avg_pt in enumerate((0.042, 0.054, 0.088, 0.049, 0.052, 0.061), start=1):
                ref = f"27010{idx}-game000{idx}"
                game = {
                    "name": ["Hero", "P1", "P2", "P3"],
                    "rule": {"disp": "玉の間東喰赤"},
                    "sc": [32000, 22, 26000, 6, 22000, -8, 20000, -20],
                    "log": [
                        [
                            [0, 0, 0],
                            [25000, 25000, 25000, 25000],
                            [11],
                            [],
                            [11, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22, 23, 24],
                            [25],
                            [11],
                            [], [], [], [], [], [], [], [], [],
                            ["全員不聴"],
                        ]
                    ],
                }
                (inbox / f"{ref}.json").write_text(json.dumps(game), encoding="utf-8")
                miai_lines.append(
                    json.dumps(
                        {
                            "ref": ref,
                            "bot": "C",
                            "total_decisions": 80,
                            "match_rate": 69.0,
                            "s_count": 2 if avg_pt < 0.06 else 5,
                            "a_count": 5,
                            "sa_rate": 8.75 if avg_pt < 0.06 else 12.5,
                            "total_pt_loss": round(avg_pt * 80, 4),
                            "avg_pt_loss": avg_pt,
                            "common_ng_count": 1 if avg_pt < 0.06 else 3,
                        }
                    )
                )

            (reports / "miai_summary.jsonl").write_text("\n".join(miai_lines) + "\n", encoding="utf-8")

            pa = analyze_portfolio(inbox_dir=inbox, reports_dir=reports, player_name="Hero", last_n=30)
            self.assertIsNotNone(pa.miai)
            assert pa.miai is not None
            self.assertEqual(pa.miai.games_analyzed, 6)
            self.assertEqual(pa.miai.worst_games_count, 1)
            self.assertIn("前半", pa.trend)
            self.assertIn("後半", pa.trend)

            html_out = render_portfolio_html(pa, reports_dir=reports, inbox_dir=inbox)
            self.assertIn("Miai 一打平均pt損", html_out)
            self.assertIn("対リーチ押し引きミス / 戦", html_out)
            self.assertIn("Miai S+A 悪手率", html_out)
            self.assertIn("両AI共通NG", html_out)
            self.assertIn("要復習", html_out)
            self.assertIn("合格 0.055", html_out)

    def test_server_update_portfolio_summary_atomic_write(self) -> None:
        """server.update_portfolio_summary writes portfolio_summary.html/.md atomically."""
        import json
        import tempfile
        from pathlib import Path
        from coach import server

        orig_inbox = server.INBOX_DIR
        orig_reports = server.REPORTS_DIR
        orig_player = server.CONFIG.get("player_name", "")
        orig_last = server.CONFIG.get("portfolio_last_n", 30)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                inbox = root / "inbox"
                reports = root / "reports"
                inbox.mkdir()
                reports.mkdir()
                ref = "270102-test0001"
                game = {
                    "name": ["Hero", "P1", "P2", "P3"],
                    "rule": {"disp": "玉の間東喰赤"},
                    "sc": [30000, 20, 25000, 5, 23000, -5, 22000, -20],
                    "log": [
                        [
                            [0, 0, 0],
                            [25000, 25000, 25000, 25000],
                            [11],
                            [],
                            [11, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22, 23, 24],
                            [25],
                            [11],
                            [], [], [], [], [], [], [], [], [],
                            ["全員不聴"],
                        ]
                    ],
                }
                (inbox / f"{ref}.json").write_text(json.dumps(game), encoding="utf-8")
                (reports / "miai_summary.jsonl").write_text(
                    json.dumps(
                        {
                            "ref": ref,
                            "bot": "C",
                            "total_decisions": 50,
                            "match_rate": 70.0,
                            "s_count": 1,
                            "a_count": 3,
                            "sa_rate": 8.0,
                            "total_pt_loss": 2.4,
                            "avg_pt_loss": 0.048,
                            "common_ng_count": 1,
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

                server.INBOX_DIR = inbox
                server.REPORTS_DIR = reports
                server.CONFIG["player_name"] = "Hero"
                server.CONFIG["portfolio_last_n"] = 30

                out = server.update_portfolio_summary()
                self.assertIsNotNone(out)
                assert out is not None
                self.assertTrue(out.is_file())
                self.assertTrue((reports / "portfolio_summary.md").is_file())
                self.assertFalse((reports / "portfolio_summary.html.tmp").exists())
                html_text = out.read_text(encoding="utf-8")
                self.assertIn("Miai 一打平均pt損", html_text)
        finally:
            server.INBOX_DIR = orig_inbox
            server.REPORTS_DIR = orig_reports
            server.CONFIG["player_name"] = orig_player
            server.CONFIG["portfolio_last_n"] = orig_last


if __name__ == "__main__":
    unittest.main()
