from __future__ import annotations

import unittest

from coach.shanten import (
    analyze_action_effect,
    calc_shanten,
    evaluate_13_hand,
    shanten_label,
    tile_to_idx,
    tiles_to_counts34,
)


class TestShanten(unittest.TestCase):
    def test_tile_to_idx_and_red_fives(self) -> None:
        self.assertEqual(tile_to_idx("1m"), 0)
        self.assertEqual(tile_to_idx("9s"), 26)
        self.assertEqual(tile_to_idx("東"), 27)
        self.assertEqual(tile_to_idx("中"), 33)
        self.assertEqual(tile_to_idx("赤5m"), tile_to_idx("5m"))
        self.assertEqual(tile_to_idx("5pr"), tile_to_idx("5p"))
        self.assertEqual(tile_to_idx("0s"), tile_to_idx("5s"))
        self.assertIsNone(tile_to_idx("invalid"))

    def test_standard_tenpai_and_ishanten(self) -> None:
        # 123m 456p 789s 22m 56p -> ryanmen tenpai (4p/7p)
        tenpai = ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s", "2m", "2m", "5p", "6p"]
        self.assertEqual(calc_shanten(tiles_to_counts34(tenpai)), 0)
        self.assertEqual(shanten_label(0), "聴牌(テンパイ)")

        # Replace 6p with 9p -> 1-shanten
        ishanten = ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s", "2m", "2m", "5p", "9p"]
        self.assertEqual(calc_shanten(tiles_to_counts34(ishanten)), 1)
        self.assertEqual(shanten_label(1), "1向聴")

    def test_chiitoi_and_kokushi_tenpai(self) -> None:
        chiitoi = ["1m", "1m", "3m", "3m", "5p", "5p", "7p", "7p", "2s", "2s", "東", "東", "白"]
        self.assertEqual(calc_shanten(tiles_to_counts34(chiitoi)), 0)

        kokushi = ["1m", "9m", "1p", "9p", "1s", "9s", "東", "南", "西", "北", "白", "發", "中"]
        self.assertEqual(calc_shanten(tiles_to_counts34(kokushi)), 0)

    def test_open_hand_tenpai(self) -> None:
        # 2 melds called -> 7 concealed tiles: 456p 22m 56s -> tenpai
        concealed = ["4p", "5p", "6p", "2m", "2m", "5s", "6s"]
        self.assertEqual(calc_shanten(tiles_to_counts34(concealed), num_melds=2), 0)

    def test_evaluate_13_hand_live_ukeire(self) -> None:
        # 123m 456p 789s 22m 56s -> waiting on 4s (4) and 7s (3, since one 7s is in hand) = 7 tiles
        hand13 = ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s", "2m", "2m", "5s", "6s"]
        counts = tiles_to_counts34(hand13)
        eval_default = evaluate_13_hand(counts)
        self.assertEqual(eval_default.shanten, 0)
        self.assertEqual(eval_default.ukeire_count, 7)

        # If two 4s are already visible in rivers, live ukeire drops by 2
        pub = [0] * 34
        idx_4s = tile_to_idx("4s")
        assert idx_4s is not None
        pub[idx_4s] = 2
        eval_live = evaluate_13_hand(counts, public_counts34=pub)
        self.assertEqual(eval_live.shanten, 0)
        self.assertEqual(eval_live.ukeire_count, 5)

    def test_analyze_action_effect_discard(self) -> None:
        # 13-tile hand + tsumo 北 -> discard 北 gives tenpai (waiting on 4s/7s, 7 tiles)
        hand13 = ["1m", "2m", "3m", "4p", "5p", "6p", "7s", "8s", "9s", "2m", "2m", "5s", "6s"]
        res = analyze_action_effect(hand13, num_melds=0, trigger_label="自摸 北", action="打 北")
        self.assertIsNotNone(res)
        assert res is not None
        self.assertIn("聴牌", res)
        self.assertIn("7枚", res)


if __name__ == "__main__":
    unittest.main()
