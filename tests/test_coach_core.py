from __future__ import annotations

import unittest
from pathlib import Path

from coach.gemini_coach import (
    classify_severity,
    compute_game_scorecard,
    rating_to_grade,
    select_top_mistakes,
)
from coach.parser import CandidateAction, GameReview, MistakeEntry
from coach.stats import classify_mistake, moving_average
from coach.table_renderer import extract_tile_token, tile_to_svg_id


def _make_mistake(
    ev_loss: float,
    turn_num: int = 8,
    player_action: str = "打 5p",
    ai_action: str = "打 9s",
    trigger_label: str = "自摸 3m",
    riichi_players: list[str] | None = None,
) -> MistakeEntry:
    return MistakeEntry(
        entry_index=0,
        kyoku_id="kyoku-1-0",
        kyoku_label="東2局",
        end_status="流局",
        turn_label=f"{turn_num}巡目 (残り40)",
        turn_num=turn_num,
        remaining_tiles=40,
        player_seat=0,
        player_wind="東",
        is_dealer=True,
        scores=[25000, 25000, 25000, 25000],
        player_rank=2,
        score_diff_top=0,
        score_diff_last=0,
        dora_indicators=["3p"],
        dora_tiles=["4p"],
        riichi_players=riichi_players or [],
        hand=["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s", "2m", "2m", "5s", "6s"],
        melds=[],
        trigger_label=trigger_label,
        player_action=player_action,
        ai_action=ai_action,
        ai_name="mortal",
        ev_label="Q",
        player_ev=-1.0,
        ai_ev=-1.0 + ev_loss / 10.0,
        ev_loss=ev_loss,
        candidates=[
            CandidateAction(action=ai_action, prob=0.80),
            CandidateAction(action=player_action, prob=0.10),
        ],
    )


class TestCoachCore(unittest.TestCase):
    def test_classify_severity_and_grade(self) -> None:
        self.assertEqual(classify_severity(3.5)[0], "S")
        self.assertEqual(classify_severity(2.0)[0], "A")
        self.assertEqual(classify_severity(0.8)[0], "B")

        self.assertEqual(rating_to_grade(96.5)[0], "S")
        self.assertEqual(rating_to_grade(94.5)[0], "A")
        self.assertEqual(rating_to_grade(92.5)[0], "B")
        self.assertEqual(rating_to_grade(90.5)[0], "C")
        self.assertEqual(rating_to_grade(88.0)[0], "D")
        self.assertEqual(rating_to_grade(None)[0], "-")

    def test_scorecard_and_select_top_mistakes(self) -> None:
        mistakes = [
            _make_mistake(4.2, turn_num=10),
            _make_mistake(2.1, turn_num=6),
            _make_mistake(0.9, turn_num=4),
        ]
        review = GameReview(
            html_path=Path("dummy.html"),
            ai_name="mortal",
            game_length="東風",
            player_id=0,
            player_name="PlayerA",
            rating="94.50",
            rule="東風赤",
            players=["PlayerA", "PlayerB", "PlayerC", "PlayerD"],
            total_entries=50,
            mistakes=mistakes,
        )
        sc = compute_game_scorecard(review)
        self.assertEqual(sc.s_count, 1)
        self.assertEqual(sc.a_count, 1)
        self.assertEqual(sc.grade, "A")

        selected = select_top_mistakes(review, min_loss=1.5, max_mistakes=8)
        self.assertEqual(len(selected), 2)
        self.assertAlmostEqual(selected[0].ev_loss, 4.2)

        selected_top1 = select_top_mistakes(review, top_n=1)
        self.assertEqual(len(selected_top1), 1)

    def test_stats_helpers(self) -> None:
        self.assertEqual(moving_average([10.0, 20.0, 30.0], window=2), [10.0, 15.0, 25.0])

        m_call = _make_mistake(2.0, player_action="スルー", ai_action="ポン 白", trigger_label="他家打 白")
        self.assertEqual(classify_mistake(m_call), "鳴き逃し（スルー過多）")

        m_riichi = _make_mistake(2.5, turn_num=9, riichi_players=["下家(7巡目)"])
        self.assertEqual(classify_mistake(m_riichi), "対リーチ押し引き")

    def test_table_renderer_tokens(self) -> None:
        self.assertEqual(tile_to_svg_id("5m"), "pai-5m")
        self.assertEqual(tile_to_svg_id("赤5p"), "pai-5pr")
        self.assertEqual(tile_to_svg_id("發"), "pai-f")
        self.assertEqual(extract_tile_token("打 赤5s"), "赤5s")
        self.assertEqual(extract_tile_token("ポン 中"), "中")


if __name__ == "__main__":
    unittest.main()
