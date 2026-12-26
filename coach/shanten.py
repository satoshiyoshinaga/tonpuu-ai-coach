"""Exact shanten & ukeire calculator for Japanese Mahjong (pure Python, no deps)."""
from __future__ import annotations

import re
from dataclasses import dataclass

TILE_NAMES_34: list[str] = (
    [f"{i}m" for i in range(1, 10)]
    + [f"{i}p" for i in range(1, 10)]
    + [f"{i}s" for i in range(1, 10)]
    + ["東", "南", "西", "北", "白", "發", "中"]
)

NAME_TO_IDX: dict[str, int] = {name: idx for idx, name in enumerate(TILE_NAMES_34)}
NAME_TO_IDX.update(
    {
        "赤5m": 4,
        "赤5p": 13,
        "赤5s": 22,
        "5mr": 4,
        "5pr": 13,
        "5sr": 22,
        "0m": 4,
        "0p": 13,
        "0s": 22,
        "e": 27,
        "s": 28,
        "w": 29,
        "n": 30,
        "p": 31,
        "f": 32,
        "c": 33,
    }
)

TERMINALS_HONORS = {0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33}


def tile_to_idx(tile: str) -> int | None:
    t = tile.strip()
    if t in NAME_TO_IDX:
        return NAME_TO_IDX[t]
    return NAME_TO_IDX.get(t.lower())


def tiles_to_counts34(tiles: list[str]) -> list[int]:
    counts = [0] * 34
    for t in tiles:
        idx = tile_to_idx(t)
        if idx is not None:
            counts[idx] += 1
    return counts


def _suit_mt(suit: tuple[int, ...]) -> list[tuple[int, int]]:
    """Return Pareto-optimal (mentsu, taatsu) pairs extractable from a 9-tile suit."""
    memo: dict[tuple[int, ...], set[tuple[int, int]]] = {}

    def dfs(arr: list[int], pos: int) -> set[tuple[int, int]]:
        while pos < 9 and arr[pos] == 0:
            pos += 1
        if pos == 9:
            return {(0, 0)}
        key = tuple(arr[pos:])
        if key in memo:
            return memo[key]

        res: set[tuple[int, int]] = set()
        # 1. Triplet (koutsu)
        if arr[pos] >= 3:
            arr[pos] -= 3
            for m, t in dfs(arr, pos):
                res.add((m + 1, t))
            arr[pos] += 3
        # 2. Sequence (shuntsu)
        if pos <= 6 and arr[pos] >= 1 and arr[pos + 1] >= 1 and arr[pos + 2] >= 1:
            arr[pos] -= 1
            arr[pos + 1] -= 1
            arr[pos + 2] -= 1
            for m, t in dfs(arr, pos):
                res.add((m + 1, t))
            arr[pos] += 1
            arr[pos + 1] += 1
            arr[pos + 2] += 1
        # 3. Pair (toitsu -> taatsu)
        if arr[pos] >= 2:
            arr[pos] -= 2
            for m, t in dfs(arr, pos):
                res.add((m, t + 1))
            arr[pos] += 2
        # 4. Ryanmen / penchan taatsu
        if pos <= 7 and arr[pos] >= 1 and arr[pos + 1] >= 1:
            arr[pos] -= 1
            arr[pos + 1] -= 1
            for m, t in dfs(arr, pos):
                res.add((m, t + 1))
            arr[pos] += 1
            arr[pos + 1] += 1
        # 5. Kanchan taatsu
        if pos <= 6 and arr[pos] >= 1 and arr[pos + 2] >= 1:
            arr[pos] -= 1
            arr[pos + 2] -= 1
            for m, t in dfs(arr, pos):
                res.add((m, t + 1))
            arr[pos] += 1
            arr[pos + 2] += 1
        # 6. Skip one tile at pos
        arr[pos] -= 1
        for m, t in dfs(arr, pos):
            res.add((m, t))
        arr[pos] += 1

        # Prune dominated pairs
        best_t_for_m: dict[int, int] = {}
        for m, t in res:
            if m not in best_t_for_m or t > best_t_for_m[m]:
                best_t_for_m[m] = t
        pruned = set(best_t_for_m.items())
        memo[key] = pruned
        return pruned

    return sorted(dfs(list(suit), 0))


_SUIT_CACHE: dict[tuple[int, ...], list[tuple[int, int]]] = {}


def _get_suit_mt(suit: tuple[int, ...]) -> list[tuple[int, int]]:
    res = _SUIT_CACHE.get(suit)
    if res is None:
        res = _suit_mt(suit)
        if len(_SUIT_CACHE) < 50000:
            _SUIT_CACHE[suit] = res
    return res


def _standard_shanten(counts: list[int], num_melds: int = 0) -> int:
    max_groups = 4 - num_melds

    def eval_no_head(c: list[int]) -> int:
        # Honors only form triplets or pairs
        h_m = 0
        h_t = 0
        for i in range(27, 34):
            if c[i] >= 3:
                h_m += 1
            elif c[i] == 2:
                h_t += 1

        s0 = _get_suit_mt(tuple(c[0:9]))
        s1 = _get_suit_mt(tuple(c[9:18]))
        s2 = _get_suit_mt(tuple(c[18:27]))

        best = 0
        for m0, t0 in s0:
            for m1, t1 in s1:
                for m2, t2 in s2:
                    m = m0 + m1 + m2 + h_m
                    t = t0 + t1 + t2 + h_t
                    if m + t > max_groups:
                        t = max(0, max_groups - m)
                    val = 2 * m + t
                    if val > best:
                        best = val
        return best

    # Case A: no pair chosen as head
    best_score = eval_no_head(counts)

    # Case B: choose each available pair as head (+1)
    for i in range(34):
        if counts[i] >= 2:
            counts[i] -= 2
            score = eval_no_head(counts) + 1
            counts[i] += 2
            if score > best_score:
                best_score = score

    return 8 - 2 * num_melds - best_score


def _chiitoi_shanten(counts: list[int]) -> int:
    pairs = sum(1 for c in counts if c >= 2)
    kinds = sum(1 for c in counts if c >= 1)
    return 6 - pairs + max(0, 7 - kinds)


def _kokushi_shanten(counts: list[int]) -> int:
    unique = sum(1 for i in TERMINALS_HONORS if counts[i] >= 1)
    has_pair = any(counts[i] >= 2 for i in TERMINALS_HONORS)
    return 13 - unique - (1 if has_pair else 0)


def calc_shanten(counts: list[int], num_melds: int = 0) -> int:
    """Return exact shanten (-1 = agari/complete, 0 = tenpai, 1 = 1-shanten, ...)."""
    s = _standard_shanten(counts, num_melds=num_melds)
    if num_melds == 0:
        s = min(s, _chiitoi_shanten(counts), _kokushi_shanten(counts))
    return s


def shanten_label(shanten: int) -> str:
    if shanten <= -1:
        return "和了形"
    if shanten == 0:
        return "聴牌(テンパイ)"
    return f"{shanten}向聴"


@dataclass
class HandEval:
    shanten: int
    ukeire_tiles: list[str]
    ukeire_count: int
    ukeire_details: list[tuple[str, int]] | None = None
    dead_tiles: list[str] | None = None

    def format_ja(self) -> str:
        lbl = shanten_label(self.shanten)
        if self.shanten <= -1:
            return lbl
        if not self.ukeire_tiles:
            if self.dead_tiles:
                return f"{lbl}（実残り0枚 / 枯れ: {', '.join(self.dead_tiles)}）"
            return f"{lbl}（受け入れ0枚）"
        if self.shanten == 0 and self.ukeire_details:
            shown = ", ".join(f"{t}(残{c})" for t, c in self.ukeire_details[:10])
            if len(self.ukeire_details) > 10:
                shown += f" 他{len(self.ukeire_details) - 10}種"
            dead_note = f" / 枯れ: {', '.join(self.dead_tiles)}" if self.dead_tiles else ""
            return f"{lbl}（待ち {len(self.ukeire_tiles)}種{self.ukeire_count}枚: {shown}{dead_note}）"
        shown = ", ".join(self.ukeire_tiles[:10])
        if len(self.ukeire_tiles) > 10:
            shown += f" 他{len(self.ukeire_tiles) - 10}種"
        dead_note = f" / 枯れ: {', '.join(self.dead_tiles)}" if self.dead_tiles else ""
        return f"{lbl}（実残り受け入れ {len(self.ukeire_tiles)}種{self.ukeire_count}枚: {shown}{dead_note}）"


def _dict_to_counts34(tile_counts: dict[str, int] | None) -> list[int] | None:
    if not tile_counts:
        return None
    arr = [0] * 34
    for t, c in tile_counts.items():
        idx = tile_to_idx(t)
        if idx is not None:
            arr[idx] += c
    return arr


def evaluate_13_hand(
    counts: list[int],
    num_melds: int = 0,
    public_counts34: list[int] | None = None,
) -> HandEval:
    """Evaluate shanten and ukeire (optionally subtracting publicly visible tiles) for a 3k+1 hand."""
    base = calc_shanten(counts, num_melds=num_melds)
    if base <= -1:
        return HandEval(shanten=base, ukeire_tiles=[], ukeire_count=0, ukeire_details=[], dead_tiles=[])

    ukeire_tiles: list[str] = []
    ukeire_details: list[tuple[str, int]] = []
    dead_tiles: list[str] = []
    ukeire_count = 0
    for i in range(34):
        if counts[i] >= 4:
            continue
        counts[i] += 1
        s_after = calc_shanten(counts, num_melds=num_melds)
        counts[i] -= 1
        if s_after < base:
            pub = public_counts34[i] if public_counts34 is not None else 0
            rem = max(0, 4 - counts[i] - pub)
            name = TILE_NAMES_34[i]
            if rem > 0:
                ukeire_tiles.append(name)
                ukeire_details.append((name, rem))
                ukeire_count += rem
            else:
                dead_tiles.append(name)
    return HandEval(
        shanten=base,
        ukeire_tiles=ukeire_tiles,
        ukeire_count=ukeire_count,
        ukeire_details=ukeire_details,
        dead_tiles=dead_tiles,
    )


def _decompose_standard_agari(
    counts: list[int],
    num_melds: int,
) -> list[tuple[int, list[tuple[str, int]]]]:
    """Return all standard 4-mentsu + 1-head decompositions of a 14-3*num_melds concealed hand.

    Each item is (head_idx, list of (kind, start_idx)) where kind is 'k' (triplet) or 's' (sequence).
    """
    needed = 4 - num_melds
    results: list[tuple[int, list[tuple[str, int]]]] = []

    def dfs_mentsu(arr: list[int], pos: int, built: list[tuple[str, int]]) -> None:
        while pos < 34 and arr[pos] == 0:
            pos += 1
        if pos == 34:
            if len(built) == needed:
                results.append((head_idx, list(built)))
            return
        if len(built) >= needed:
            return
        if arr[pos] >= 3:
            arr[pos] -= 3
            built.append(("k", pos))
            dfs_mentsu(arr, pos, built)
            built.pop()
            arr[pos] += 3
        if pos < 27 and (pos % 9) <= 6 and arr[pos] >= 1 and arr[pos + 1] >= 1 and arr[pos + 2] >= 1:
            arr[pos] -= 1
            arr[pos + 1] -= 1
            arr[pos + 2] -= 1
            built.append(("s", pos))
            dfs_mentsu(arr, pos, built)
            built.pop()
            arr[pos] += 1
            arr[pos + 1] += 1
            arr[pos + 2] += 1

    work = list(counts)
    for head_idx in range(34):
        if work[head_idx] >= 2:
            work[head_idx] -= 2
            dfs_mentsu(work, 0, [])
            work[head_idx] += 2
    return results


def _classify_meld_list(melds: list[list[str]]) -> list[tuple[str, int]]:
    """Classify open melds into ('k', idx) or ('s', start_idx)."""
    out: list[tuple[str, int]] = []
    for m in melds:
        idxs = sorted(i for t in m if (i := tile_to_idx(t)) is not None)
        if len(idxs) < 3:
            continue
        if idxs[0] == idxs[1]:
            out.append(("k", idxs[0]))
        else:
            out.append(("s", idxs[0]))
    return out


def _eval_ron_yaku_for_wait(
    counts13: list[int],
    wait_idx: int,
    open_melds: list[tuple[str, int]],
    round_wind_idx: int | None,
    seat_wind_idx: int | None,
) -> tuple[list[str], int]:
    """Return (yaku_names, han_without_dora) for a Ron win on `wait_idx` (excluding Riichi/Tsumo)."""
    is_menzen = len(open_melds) == 0
    counts14 = list(counts13)
    counts14[wait_idx] += 1

    all_counts = list(counts14)
    for kind, start in open_melds:
        if kind == "k":
            all_counts[start] += 3
        else:
            all_counts[start] += 1
            all_counts[start + 1] += 1
            all_counts[start + 2] += 1

    # Suit / terminal checks across whole hand
    suits_present = set()
    has_honor = False
    has_term_or_honor = False
    for i, c in enumerate(all_counts):
        if c <= 0:
            continue
        if i >= 27:
            has_honor = True
            has_term_or_honor = True
        else:
            suits_present.add(i // 9)
            if (i % 9) in (0, 8):
                has_term_or_honor = True

    def add_flush_and_tanyao(yaku: list[str]) -> int:
        han = 0
        if not has_term_or_honor:
            yaku.append("タンヤオ")
            han += 1
        if len(suits_present) == 1:
            if has_honor:
                yaku.append("混一色")
                han += 3 if is_menzen else 2
            else:
                yaku.append("清一色")
                han += 6 if is_menzen else 5
        return han

    best_yaku: list[str] = []
    best_han = 0

    # Check Kokushi
    if is_menzen and _kokushi_shanten(counts14) == -1:
        return (["国士無双"], 13)

    # Check Chiitoi
    if is_menzen and all(c in (0, 2) for c in counts14) and sum(1 for c in counts14 if c == 2) == 7:
        y = ["七対子"]
        h = 2 + add_flush_and_tanyao(y)
        if all((i in TERMINALS_HONORS) for i, c in enumerate(counts14) if c > 0):
            y.append("混老頭")
            h += 2
        best_yaku, best_han = y, h

    # Check standard decompositions
    yakuhai_idxs = {31, 32, 33}
    if round_wind_idx is not None:
        yakuhai_idxs.add(round_wind_idx)
    if seat_wind_idx is not None:
        yakuhai_idxs.add(seat_wind_idx)

    for head_idx, closed_melds in _decompose_standard_agari(counts14, len(open_melds)):
        yaku: list[str] = []
        han = 0
        all_melds = closed_melds + open_melds

        han += add_flush_and_tanyao(yaku)

        # Yakuhai
        for kind, start in all_melds:
            if kind == "k":
                if start in (31, 32, 33):
                    yaku.append(TILE_NAMES_34[start])
                    han += 1
                else:
                    if round_wind_idx is not None and start == round_wind_idx:
                        yaku.append(f"場風{TILE_NAMES_34[start]}")
                        han += 1
                    if seat_wind_idx is not None and start == seat_wind_idx:
                        yaku.append(f"自風{TILE_NAMES_34[start]}")
                        han += 1

        # Toitoi
        if all(kind == "k" for kind, _ in all_melds):
            yaku.append("対々和")
            han += 2

        # Sanankou (conservative on Ron: count closed triplets not completed by wait_idx)
        closed_triplets = [start for kind, start in closed_melds if kind == "k"]
        ankou_cnt = len(closed_triplets)
        if wait_idx in closed_triplets:
            # If wait_idx could only complete this triplet (not also in a sequence or head), Ron makes it minkou
            in_other = (head_idx == wait_idx) or any(
                kind == "s" and start <= wait_idx <= start + 2 for kind, start in closed_melds
            )
            if not in_other:
                ankou_cnt -= 1
        if ankou_cnt >= 3:
            yaku.append("三暗刻")
            han += 2

        # Pinfu (menzen, all sequences, non-yakuhai head, ryanmen wait)
        if is_menzen and all(kind == "s" for kind, _ in closed_melds) and head_idx not in yakuhai_idxs:
            is_ryanmen = False
            for _, start in closed_melds:
                pos = start % 9
                if (wait_idx == start and pos < 6) or (wait_idx == start + 2 and pos > 0):
                    is_ryanmen = True
                    break
            if is_ryanmen:
                yaku.append("平和")
                han += 1

        # Iipeikou / Ryanpeikou (menzen)
        if is_menzen:
            seq_starts = [start for kind, start in closed_melds if kind == "s"]
            dup_pairs = sum(seq_starts.count(s) // 2 for s in set(seq_starts))
            if dup_pairs >= 2:
                yaku.append("二盃口")
                han += 3
            elif dup_pairs == 1:
                yaku.append("一盃口")
                han += 1

        # Ittsu
        for suit_base in (0, 9, 18):
            if (
                ("s", suit_base) in all_melds
                and ("s", suit_base + 3) in all_melds
                and ("s", suit_base + 6) in all_melds
            ):
                yaku.append("一気通貫")
                han += 2 if is_menzen else 1
                break

        # Sanshoku doujun
        for num in range(7):
            if ("s", num) in all_melds and ("s", 9 + num) in all_melds and ("s", 18 + num) in all_melds:
                yaku.append("三色同順")
                han += 2 if is_menzen else 1
                break

        # Chanta / Junchan / Honroutou
        def _is_term_or_honor_group(kind: str, start: int) -> tuple[bool, bool]:
            # returns (has_term_or_honor, has_honor)
            if start >= 27:
                return (True, True)
            pos = start % 9
            if kind == "k":
                return (pos in (0, 8), False)
            return (pos in (0, 6), False)

        head_th = head_idx in TERMINALS_HONORS
        head_h = head_idx >= 27
        if head_th and all(_is_term_or_honor_group(k, s)[0] for k, s in all_melds):
            if all(k == "k" for k, _ in all_melds):
                yaku.append("混老頭")
                han += 2
            elif head_h or any(_is_term_or_honor_group(k, s)[1] for k, s in all_melds):
                yaku.append("混全帯么九")
                han += 2 if is_menzen else 1
            else:
                yaku.append("純全帯么九")
                han += 3 if is_menzen else 2

        if han > best_han:
            best_han = han
            best_yaku = yaku

    return (best_yaku, best_han)


def _count_dora_in_hand(
    hand_tiles_after: list[str],
    melds: list[list[str]],
    dora_tiles: list[str] | None,
) -> tuple[int, int]:
    """Return (total_dora_count, red_dora_count) in player's hand + melds."""
    all_tiles = list(hand_tiles_after)
    for m in melds:
        all_tiles.extend(m)
    red_cnt = sum(1 for t in all_tiles if "赤" in t or t in ("0m", "0p", "0s", "5mr", "5pr", "5sr"))
    dora_cnt = 0
    if dora_tiles:
        dora_idxs = [i for dt in dora_tiles if (i := tile_to_idx(dt)) is not None]
        for t in all_tiles:
            idx = tile_to_idx(t)
            if idx is not None:
                dora_cnt += dora_idxs.count(idx)
    return (dora_cnt + red_cnt, red_cnt)


def _format_tenpai_yaku_note(
    counts13: list[int],
    hand_eval: HandEval,
    hand_tiles_after: list[str],
    melds: list[list[str]],
    dora_tiles: list[str] | None,
    round_wind: str | None,
    seat_wind: str | None,
    is_riichi: bool,
) -> str:
    if hand_eval.shanten != 0:
        return ""
    open_melds = _classify_meld_list(melds)
    rw_idx = tile_to_idx(round_wind) if round_wind else None
    sw_idx = tile_to_idx(seat_wind) if seat_wind else None
    total_dora, red_cnt = _count_dora_in_hand(hand_tiles_after, melds, dora_tiles)

    wait_idxs = [i for t in hand_eval.ukeire_tiles if (i := tile_to_idx(t)) is not None]
    if not wait_idxs:
        # Even if all waits are dead, check theoretical waits for yaku
        for i in range(34):
            if counts13[i] < 4:
                counts13[i] += 1
                if calc_shanten(counts13, num_melds=len(melds)) == -1:
                    wait_idxs.append(i)
                counts13[i] -= 1

    yaku_per_wait: list[tuple[str, list[str], int]] = []
    for wi in wait_idxs:
        ynames, yhan = _eval_ron_yaku_for_wait(counts13, wi, open_melds, rw_idx, sw_idx)
        yaku_per_wait.append((TILE_NAMES_34[wi], ynames, yhan))

    omote_dora = total_dora - red_cnt
    dora_parts: list[str] = []
    if omote_dora > 0:
        dora_parts.append(f"表ドラ{omote_dora}")
    if red_cnt > 0:
        dora_parts.append(f"赤{red_cnt}")
    dora_label = "・".join(dora_parts) if dora_parts else "ドラ0"

    if is_riichi:
        min_han = min((h for _, _, h in yaku_per_wait), default=0) + 1 + total_dora
        max_han = max((h for _, _, h in yaku_per_wait), default=0) + 1 + total_dora
        han_str = f"計{min_han}翻" if min_han == max_han else f"計{min_han}〜{max_han}翻"
        if min_han >= 5:
            han_str += "・満貫以上確定"
        elif min_han == 4:
            han_str += "・満貫級"
        sample_yaku = next((y for _, y, _ in yaku_per_wait if y), [])
        y_str = "・".join(["立直"] + sample_yaku)
        return f" / {y_str}・{dora_label}（{han_str}）"

    has_yaku_waits = [(t, y, h) for t, y, h in yaku_per_wait if h > 0]
    no_yaku_waits = [t for t, _, h in yaku_per_wait if h == 0]

    if not has_yaku_waits:
        if len(open_melds) == 0:
            return f" / ダマ: 役なし(出アガリ不可・ツモのみ) / {dora_label}"
        return f" / 副露: 役なし(アガリ不可) / {dora_label}"

    if no_yaku_waits:
        ok_str = ",".join(t for t, _, _ in has_yaku_waits)
        ng_str = ",".join(no_yaku_waits)
        sample_y = "・".join(has_yaku_waits[0][1])
        prefix = "ダマ" if len(open_melds) == 0 else "副露"
        return f" / {prefix}: 片アガリ({ok_str}のみ{sample_y}あり, {ng_str}は役なし) / {dora_label}"

    min_han = min(h for _, _, h in has_yaku_waits) + total_dora
    max_han = max(h for _, _, h in has_yaku_waits) + total_dora
    han_str = f"計{min_han}翻" if min_han == max_han else f"計{min_han}〜{max_han}翻"
    if min_han >= 5:
        han_str += "・満貫以上"
    elif min_han == 4:
        han_str += "・満貫級"
    sample_y = "・".join(has_yaku_waits[0][1])
    prefix = "ダマ" if len(open_melds) == 0 else "副露"
    return f" / {prefix}: {sample_y}・{dora_label}（{han_str}）"


_TILE_TOKEN_RE = re.compile(r"(?:赤5[mps]|[1-9][mps]|[東南西北白發中])")


def _extract_tiles(text: str) -> list[str]:
    return _TILE_TOKEN_RE.findall(text)


def _remove_one_tile(tiles: list[str], target: str, *, prefer_non_red: bool = False) -> list[str]:
    res = list(tiles)
    if prefer_non_red and not target.startswith("赤"):
        if target in res:
            res.remove(target)
            return res
    elif target in res:
        res.remove(target)
        return res
    t_idx = tile_to_idx(target)
    if t_idx is not None:
        for i, x in enumerate(res):
            if tile_to_idx(x) == t_idx:
                res.pop(i)
                return res
    return res


def _best_post_call_discard(
    hand_before_discard: list[str],
    counts_before_discard: list[int],
    num_melds_after: int,
    melds_after: list[list[str]],
    pub34: list[int],
    dora_tiles: list[str] | None,
    round_wind: str | None,
    seat_wind: str | None,
) -> tuple[HandEval, str] | None:
    """Pick the best single discard after a call (when the action string omits the discard)."""
    best_key: tuple[int, int, int] | None = None
    best_res: tuple[HandEval, str] | None = None
    seen_idx: set[int] = set()
    for t in hand_before_discard:
        idx = tile_to_idx(t)
        if idx is None or idx in seen_idx or counts_before_discard[idx] <= 0:
            continue
        seen_idx.add(idx)
        c_after = list(counts_before_discard)
        c_after[idx] -= 1
        h_after = _remove_one_tile(hand_before_discard, t, prefer_non_red=True)
        ev = evaluate_13_hand(c_after, num_melds=num_melds_after, public_counts34=pub34)
        key = (ev.shanten, -ev.ukeire_count, -len(ev.ukeire_tiles))
        if best_key is None or key < best_key:
            best_key = key
            note = _format_tenpai_yaku_note(
                c_after, ev, h_after, melds_after, dora_tiles, round_wind, seat_wind, is_riichi=False
            )
            best_res = (ev, note)
    return best_res


def analyze_action_effect(
    hand: list[str],
    num_melds: int,
    trigger_label: str,
    action: str,
    *,
    public_counts: dict[str, int] | None = None,
    melds: list[list[str]] | None = None,
    dora_tiles: list[str] | None = None,
    round_wind: str | None = None,
    seat_wind: str | None = None,
    riichi_discard_hint: str | None = None,
) -> str | None:
    """Simulate a player/AI action on the hand and return formatted shanten+ukeire+yaku text."""
    act = action.strip()
    if not act:
        return None

    pub34 = _dict_to_counts34(public_counts)
    melds_list = melds or []
    counts = tiles_to_counts34(hand)
    trigger_tiles = _extract_tiles(trigger_label)
    is_tsumo = "自摸" in trigger_label or "ツモ" in trigger_label

    if act == "スルー":
        ev = evaluate_13_hand(counts, num_melds=num_melds, public_counts34=pub34)
        note = _format_tenpai_yaku_note(
            counts, ev, list(hand), melds_list, dora_tiles, round_wind, seat_wind, is_riichi=False
        )
        return ev.format_ja() + note

    if "チー" in act:
        parts = act.split("チー", 1)
        consumed = _extract_tiles(parts[0])
        if consumed:
            discarded = _extract_tiles(parts[1]) if len(parts) > 1 else []
            hand_after = list(hand)
            for t in consumed:
                idx = tile_to_idx(t)
                if idx is not None and counts[idx] > 0:
                    counts[idx] -= 1
                hand_after = _remove_one_tile(hand_after, t)
            for t in discarded:
                idx = tile_to_idx(t)
                if idx is not None and counts[idx] > 0:
                    counts[idx] -= 1
                hand_after = _remove_one_tile(hand_after, t)
            new_meld = consumed + (trigger_tiles[:1] if trigger_tiles else [])
            if not discarded:
                best = _best_post_call_discard(
                    hand_after, counts, num_melds + 1, melds_list + [new_meld],
                    pub34, dora_tiles, round_wind, seat_wind,
                )
                if best is not None:
                    return best[0].format_ja() + best[1]
            ev = evaluate_13_hand(counts, num_melds=num_melds + 1, public_counts34=pub34)
            note = _format_tenpai_yaku_note(
                counts, ev, hand_after, melds_list + [new_meld], dora_tiles, round_wind, seat_wind, is_riichi=False
            )
            return ev.format_ja() + note
        # Miai-style bare call: "チー 4p" (consumed tiles & post-call discard omitted)
        rhs_tiles = _extract_tiles(parts[1]) if len(parts) > 1 else []
        call_tile = trigger_tiles[0] if trigger_tiles else (rhs_tiles[0] if rhs_tiles else "")
        call_idx = tile_to_idx(call_tile)
        if call_idx is not None and call_idx < 27:
            pos = call_idx % 9
            cand_pairs: list[tuple[int, int]] = []
            if pos >= 2:
                cand_pairs.append((call_idx - 2, call_idx - 1))
            if 1 <= pos <= 7:
                cand_pairs.append((call_idx - 1, call_idx + 1))
            if pos <= 6:
                cand_pairs.append((call_idx + 1, call_idx + 2))
            best_overall: tuple[tuple[int, int, int], HandEval, str] | None = None
            for a_idx, b_idx in cand_pairs:
                if counts[a_idx] > 0 and counts[b_idx] > 0:
                    c_try = list(counts)
                    c_try[a_idx] -= 1
                    c_try[b_idx] -= 1
                    a_name, b_name = TILE_NAMES_34[a_idx], TILE_NAMES_34[b_idx]
                    h_try = _remove_one_tile(
                        _remove_one_tile(list(hand), a_name, prefer_non_red=True),
                        b_name,
                        prefer_non_red=True,
                    )
                    new_meld = [a_name, b_name, call_tile]
                    best = _best_post_call_discard(
                        h_try, c_try, num_melds + 1, melds_list + [new_meld],
                        pub34, dora_tiles, round_wind, seat_wind,
                    )
                    if best is not None:
                        ev, note = best
                        key = (ev.shanten, -ev.ukeire_count, -len(ev.ukeire_tiles))
                        if best_overall is None or key < best_overall[0]:
                            best_overall = (key, ev, note)
            if best_overall is not None:
                return best_overall[1].format_ja() + best_overall[2]
        return None

    if "ポン" in act:
        parts = act.split("ポン", 1)
        consumed = _extract_tiles(parts[0])
        hand_after = list(hand)
        if consumed:
            discarded = _extract_tiles(parts[1]) if len(parts) > 1 else []
            for t in consumed:
                idx = tile_to_idx(t)
                if idx is not None and counts[idx] > 0:
                    counts[idx] -= 1
                hand_after = _remove_one_tile(hand_after, t)
            for t in discarded:
                idx = tile_to_idx(t)
                if idx is not None and counts[idx] > 0:
                    counts[idx] -= 1
                hand_after = _remove_one_tile(hand_after, t)
            new_meld = consumed + (trigger_tiles[:1] if trigger_tiles else [])
            if not discarded:
                best = _best_post_call_discard(
                    hand_after, counts, num_melds + 1, melds_list + [new_meld],
                    pub34, dora_tiles, round_wind, seat_wind,
                )
                if best is not None:
                    return best[0].format_ja() + best[1]
            ev = evaluate_13_hand(counts, num_melds=num_melds + 1, public_counts34=pub34)
            note = _format_tenpai_yaku_note(
                counts, ev, hand_after, melds_list + [new_meld], dora_tiles, round_wind, seat_wind, is_riichi=False
            )
            return ev.format_ja() + note
        # Miai-style bare call: "ポン 1p" (consumed tiles & post-call discard omitted)
        rhs_tiles = _extract_tiles(parts[1]) if len(parts) > 1 else []
        call_tile = trigger_tiles[0] if trigger_tiles else (rhs_tiles[0] if rhs_tiles else "")
        call_idx = tile_to_idx(call_tile)
        if call_idx is not None and counts[call_idx] >= 2:
            counts[call_idx] -= 2
            hand_after = _remove_one_tile(
                _remove_one_tile(hand_after, call_tile, prefer_non_red=True),
                call_tile,
                prefer_non_red=True,
            )
            new_meld = [call_tile] * 3
            best = _best_post_call_discard(
                hand_after, counts, num_melds + 1, melds_list + [new_meld],
                pub34, dora_tiles, round_wind, seat_wind,
            )
            if best is not None:
                return best[0].format_ja() + best[1]
        return None

    if act.startswith("打") or "立直" in act:
        hand_14 = list(hand)
        if is_tsumo and trigger_tiles:
            idx = tile_to_idx(trigger_tiles[0])
            if idx is not None:
                counts[idx] += 1
            hand_14.append(trigger_tiles[0])
        discarded = _extract_tiles(act)
        is_riichi = "立直" in act
        if discarded:
            disc_t = discarded[-1]
            idx = tile_to_idx(disc_t)
            if idx is not None and counts[idx] > 0:
                counts[idx] -= 1
            hand_after = _remove_one_tile(hand_14, disc_t)
            ev = evaluate_13_hand(counts, num_melds=num_melds, public_counts34=pub34)
            note = _format_tenpai_yaku_note(
                counts, ev, hand_after, melds_list, dora_tiles, round_wind, seat_wind, is_riichi=is_riichi
            )
            return ev.format_ja() + note
        if is_riichi:
            # Find candidate discard(s) that maintain tenpai; prefer riichi_discard_hint if valid
            tenpai_opts: list[tuple[str, HandEval, list[int], list[str]]] = []
            seen_idx: set[int] = set()
            for t in hand_14:
                idx = tile_to_idx(t)
                if idx is None or idx in seen_idx or counts[idx] <= 0:
                    continue
                seen_idx.add(idx)
                c13 = list(counts)
                c13[idx] -= 1
                ev = evaluate_13_hand(c13, num_melds=num_melds, public_counts34=pub34)
                if ev.shanten == 0:
                    tenpai_opts.append((t, ev, c13, _remove_one_tile(hand_14, t)))
            if tenpai_opts:
                chosen = None
                if riichi_discard_hint:
                    h_idx = tile_to_idx(riichi_discard_hint)
                    for opt in tenpai_opts:
                        if tile_to_idx(opt[0]) == h_idx:
                            chosen = opt
                            break
                if chosen is None:
                    chosen = max(tenpai_opts, key=lambda o: (o[1].ukeire_count, len(o[1].ukeire_tiles)))
                disc_t, ev, c13, hand_after = chosen
                note = _format_tenpai_yaku_note(
                    c13, ev, hand_after, melds_list, dora_tiles, round_wind, seat_wind, is_riichi=True
                )
                return f"宣言打{disc_t}想定: {ev.format_ja()}{note}"

    return None
