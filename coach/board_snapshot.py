"""Reconstruct exact 4-player table snapshots (rivers, melds, riichi, scores) from Tenhou/6 JSON."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

WIND_NAMES = ("東", "南", "西", "北")
HONOR_MAP = {41: "東", 42: "南", 43: "西", 44: "北", 45: "白", 46: "發", 47: "中"}
RED_MAP = {51: "赤5m", 52: "赤5p", 53: "赤5s"}


def tenhou_code_to_tile(code: int) -> str:
    if code in RED_MAP:
        return RED_MAP[code]
    if code in HONOR_MAP:
        return HONOR_MAP[code]
    suit_idx = code // 10
    num = code % 10
    if suit_idx == 1 and 1 <= num <= 9:
        return f"{num}m"
    if suit_idx == 2 and 1 <= num <= 9:
        return f"{num}p"
    if suit_idx == 3 and 1 <= num <= 9:
        return f"{num}s"
    return str(code)


def _normalize_tile(t: str) -> str:
    return t.replace("赤", "")


def _parse_meld_tiles(meld_str: str) -> tuple[str, list[str], int | None, int | None]:
    """Parse Tenhou/6 meld string into (kind, tiles, called_from_rel, called_tile_idx).

    called_from_rel: 1=下家, 2=対面, 3=上家 (relative to caller seat), or None for ankan/kakan.
    called_tile_idx: index in `tiles` that was called (sideways tile), or None for ankan.
    """
    m = re.search(r"([cpmka])", meld_str)
    if not m:
        return ("other", [], None, None)
    kind = m.group(1)
    pos = m.start()
    before = meld_str[:pos]
    after = meld_str[pos + 1 :]
    before_codes = [int(before[i : i + 2]) for i in range(0, len(before), 2) if before[i : i + 2].isdigit()]
    after_codes = [int(after[i : i + 2]) for i in range(0, len(after), 2) if after[i : i + 2].isdigit()]
    tiles = [tenhou_code_to_tile(c) for c in (before_codes + after_codes)]

    if kind == "c":
        return ("c", tiles, 3, 0 if tiles else None)  # Chi is always from kamicha (leftmost tile)
    if kind in ("p", "m"):
        n_before = len(before_codes)
        if n_before == 0:
            rel = 3  # kamicha
        elif n_before == 1:
            rel = 2  # toimen
        else:
            rel = 1  # shimocha
        called_idx = n_before if n_before < len(tiles) else None
        return (kind, tiles, rel, called_idx)
    if kind == "k":
        called_idx = len(before_codes) if len(before_codes) < len(tiles) else None
        return ("k", tiles, None, called_idx)
    return (kind, tiles, None, None)


def _called_tile_from_meld_str(meld_str: str) -> str | None:
    m = re.search(r"([cpm])(\d{2})", meld_str)
    if not m:
        return None
    return tenhou_code_to_tile(int(m.group(2)))


@dataclass
class DiscardTile:
    tile: str
    tsumogiri: bool = False
    riichi: bool = False
    called: bool = False


@dataclass
class MeldInfo:
    kind: str  # "c", "p", "m", "k", "a"
    tiles: list[str]
    called_idx: int | None = None


@dataclass
class SeatState:
    seat: int
    rel_label: str  # "自分", "下家", "対面", "上家"
    wind: str
    score: int
    is_riichi: bool = False
    river: list[DiscardTile] = field(default_factory=list)
    melds: list[MeldInfo] = field(default_factory=list)
    concealed_count: int = 13
    riichi_tile: str | None = None  # Discard tile on which riichi was declared
    safe_tiles: list[str] = field(default_factory=list)  # Normalized tiles safe against this seat's riichi (genbutsu + post-riichi discards)


def _dora_from_tenhou_code(code: int) -> str:
    """Convert a Tenhou/6 dora indicator code into the actual dora tile name."""
    if code in (51, 52, 53):
        suit = {51: "m", 52: "p", 53: "s"}[code]
        return f"6{suit}"
    if 41 <= code <= 44:
        return HONOR_MAP[41 + ((code - 41 + 1) % 4)]
    if 45 <= code <= 47:
        return HONOR_MAP[45 + ((code - 45 + 1) % 3)]
    suit_idx = code // 10
    num = code % 10
    if suit_idx in (1, 2, 3) and 1 <= num <= 9:
        suit = {1: "m", 2: "p", 3: "s"}[suit_idx]
        nxt = 1 if num == 9 else num + 1
        return f"{nxt}{suit}"
    return tenhou_code_to_tile(code)


@dataclass
class TableSnapshot:
    seats: list[SeatState]  # Ordered: 上家, 対面, 下家, 自分
    honba: int
    riichi_sticks: int
    kyoku_label: str = ""
    dora_indicators: list[str] = field(default_factory=list)
    dora_tiles: list[str] = field(default_factory=list)


def _parse_kyoku_label(kyoku_label: str) -> tuple[int, int] | None:
    m = re.search(r"([東南西北])(\d)局(?:\s*(\d+)本場)?", kyoku_label)
    if not m:
        return None
    wind_idx = WIND_NAMES.index(m.group(1))
    num = int(m.group(2)) - 1
    honba = int(m.group(3)) if m.group(3) else 0
    return (wind_idx * 4 + num, honba)


class SnapshotReconstructor:
    """Caches parsed Tenhou/6 JSONs and reconstructs table snapshots on demand."""

    def __init__(self, inbox_dir: Path | None) -> None:
        self.inbox_dir = inbox_dir
        self._cache: dict[str, dict | None] = {}

    def _load_game(self, ref: str) -> dict | None:
        if ref in self._cache:
            return self._cache[ref]
        if self.inbox_dir is None:
            self._cache[ref] = None
            return None
        path = self.inbox_dir / f"{ref}.json"
        if not path.is_file():
            self._cache[ref] = None
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = None
        self._cache[ref] = data
        return data

    def get_snapshot(
        self,
        ref: str,
        kyoku_label: str,
        turn_num: int,
        trigger_label: str,
        player_seat: int,
    ) -> TableSnapshot | None:
        data = self._load_game(ref)
        if not data:
            return None
        parsed_k = _parse_kyoku_label(kyoku_label)
        if parsed_k is None:
            return None
        target_kyoku_idx, target_honba = parsed_k

        target_klog = None
        for klog in data.get("log", []):
            hdr = klog[0]
            if hdr[0] == target_kyoku_idx and hdr[1] == target_honba:
                target_klog = klog
                break
        if target_klog is None:
            return None

        return _simulate_kyoku_to_moment(
            target_klog,
            player_seat=player_seat,
            target_turn=turn_num,
            trigger_label=trigger_label,
        )


def _extract_trigger_info(trigger_label: str, player_seat: int) -> tuple[str, int | None, str | None]:
    """Return (mode, actor_seat, tile) where mode is 'tsumo', 'call', or 'meld'."""
    t_match = re.search(r"(赤?[1-9][mps]|[東南西北白發中])", trigger_label)
    tile = t_match.group(1) if t_match else None
    if "自摸" in trigger_label or "ツモ" in trigger_label:
        return ("tsumo", player_seat, tile)
    if "下家" in trigger_label:
        return ("call", (player_seat + 1) % 4, tile)
    if "対面" in trigger_label:
        return ("call", (player_seat + 2) % 4, tile)
    if "上家" in trigger_label:
        return ("call", (player_seat + 3) % 4, tile)
    low = trigger_label.strip().lower()
    if low.startswith(("pon", "chi", "daiminkan")) or any(k in trigger_label for k in ("ポン", "チー", "カン")):
        return ("meld", player_seat, tile)
    return ("tsumo", player_seat, tile)


def _simulate_kyoku_to_moment(
    klog: list,
    player_seat: int,
    target_turn: int,
    trigger_label: str,
) -> TableSnapshot | None:
    hdr = klog[0]
    dealer = hdr[0] % 4
    honba = hdr[1]
    riichi_sticks = hdr[2]
    init_scores = list(klog[1])
    dora_codes = [int(c) for c in klog[2] if isinstance(c, int)] if isinstance(klog[2], list) else []
    dora_indicators_all = [tenhou_code_to_tile(c) for c in dora_codes]
    dora_tiles_all = [_dora_from_tenhou_code(c) for c in dora_codes]
    kyoku_wind = WIND_NAMES[(hdr[0] // 4) % 4]
    kyoku_num = (hdr[0] % 4) + 1
    kyoku_short = f"{kyoku_wind}{kyoku_num}局"

    tsumos = [klog[5 + 3 * s] for s in range(4)]
    discards = [klog[6 + 3 * s] for s in range(4)]

    t_idx = [0, 0, 0, 0]
    d_idx = [0, 0, 0, 0]
    last_draw: list[int | None] = [None, None, None, None]
    rivers: list[list[DiscardTile]] = [[], [], [], []]
    melds: list[list[MeldInfo]] = [[], [], [], []]
    riichi_done = [False, False, False, False]
    riichi_tile: list[str | None] = [None, None, None, None]
    safe_sets: list[set[str]] = [set(), set(), set(), set()]
    scores = list(init_scores)

    trig_mode, trig_actor, trig_tile = _extract_trigger_info(trigger_label, player_seat)

    def make_snapshot() -> TableSnapshot:
        rel_order = [
            ((player_seat + 3) % 4, "上家"),
            ((player_seat + 2) % 4, "対面"),
            ((player_seat + 1) % 4, "下家"),
            (player_seat, "自分"),
        ]
        seat_states = []
        for s, rel_label in rel_order:
            wind = WIND_NAMES[(s - dealer) % 4]
            seat_melds = [MeldInfo(m.kind, list(m.tiles), m.called_idx) for m in melds[s]]
            concealed = max(1, 13 - 3 * len(seat_melds))
            seat_states.append(
                SeatState(
                    seat=s,
                    rel_label=rel_label,
                    wind=wind,
                    score=scores[s],
                    is_riichi=riichi_done[s],
                    river=list(rivers[s]),
                    melds=seat_melds,
                    concealed_count=concealed,
                    riichi_tile=riichi_tile[s],
                    safe_tiles=sorted(safe_sets[s]),
                )
            )
        vis_dora_n = min(len(dora_indicators_all), 1 + kan_count) if dora_indicators_all else 0
        return TableSnapshot(
            seats=seat_states,
            honba=honba,
            riichi_sticks=riichi_sticks,
            kyoku_label=kyoku_short,
            dora_indicators=dora_indicators_all[:vis_dora_n],
            dora_tiles=dora_tiles_all[:vis_dora_n],
        )

    cur = dealer
    own_turn_count = 0
    best_fallback: TableSnapshot | None = None
    skip_rinshan_count = False
    kan_count = 0
    pending_minkan = 0

    for _step in range(400):
        if t_idx[cur] >= len(tsumos[cur]):
            break
        t_val = tsumos[cur][t_idx[cur]]
        t_idx[cur] += 1

        is_call_draw = isinstance(t_val, str)
        if cur == player_seat:
            if skip_rinshan_count:
                skip_rinshan_count = False
            else:
                own_turn_count += 1
            if trig_mode == "tsumo" and not is_call_draw and own_turn_count == target_turn:
                drawn_tile = tenhou_code_to_tile(int(t_val))
                if trig_tile is None or drawn_tile == trig_tile:
                    return make_snapshot()
                best_fallback = make_snapshot()
            elif trig_mode != "meld" and own_turn_count == target_turn:
                best_fallback = make_snapshot()

        if is_call_draw:
            kind, mtiles, _, called_idx = _parse_meld_tiles(t_val)
            if mtiles:
                melds[cur].append(MeldInfo(kind=kind, tiles=mtiles, called_idx=called_idx))
            last_draw[cur] = None
            if cur == player_seat and trig_mode == "meld" and own_turn_count == target_turn:
                return make_snapshot()
            if kind == "m":
                # Daiminkan reveals new dora after the rinshan discard (MahjongSoul / Tenhou rule)
                pending_minkan += 1
                # Daiminkan has 0 in discard array, then same player draws rinshan
                if d_idx[cur] < len(discards[cur]) and discards[cur][d_idx[cur]] == 0:
                    d_idx[cur] += 1
                if cur == player_seat:
                    skip_rinshan_count = True
                continue
        else:
            last_draw[cur] = int(t_val)

        # Now handle discard (or ankan/kakan)
        if d_idx[cur] >= len(discards[cur]):
            break
        d_val = discards[cur][d_idx[cur]]
        d_idx[cur] += 1

        if isinstance(d_val, str) and ("a" in d_val or "k" in d_val):
            kind, mtiles, _, called_idx = _parse_meld_tiles(d_val)
            if kind == "a" and mtiles:
                melds[cur].append(MeldInfo(kind="a", tiles=mtiles, called_idx=None))
                # Ankan reveals new dora immediately
                kan_count += 1
            elif kind == "k" and mtiles:
                # Kakan reveals new dora after the rinshan discard
                pending_minkan += 1
                # Upgrade existing pon if possible
                upgraded = False
                norm_k = _normalize_tile(mtiles[0])
                for idx_m, em in enumerate(melds[cur]):
                    if len(em.tiles) == 3 and all(_normalize_tile(x) == norm_k for x in em.tiles):
                        melds[cur][idx_m] = MeldInfo(kind="k", tiles=mtiles, called_idx=em.called_idx)
                        upgraded = True
                        break
                if not upgraded:
                    melds[cur].append(MeldInfo(kind="k", tiles=mtiles, called_idx=called_idx))
            # Same player draws rinshan tile next
            if cur == player_seat:
                skip_rinshan_count = True
            continue

        is_riichi = False
        tsumogiri = False
        if isinstance(d_val, str) and d_val.startswith("r"):
            is_riichi = True
            code_int = int(d_val[1:])
        else:
            code_int = int(d_val)

        if code_int == 60:
            tsumogiri = True
            actual_code = last_draw[cur] if last_draw[cur] is not None else 0
        else:
            actual_code = code_int

        disc_tile = tenhou_code_to_tile(actual_code) if actual_code else "?"
        rivers[cur].append(
            DiscardTile(tile=disc_tile, tsumogiri=tsumogiri, riichi=is_riichi)
        )
        if pending_minkan > 0:
            kan_count += pending_minkan
            pending_minkan = 0
        norm_disc = _normalize_tile(disc_tile)
        if disc_tile != "?":
            # Own discard is always furiten-safe against cur
            safe_sets[cur].add(norm_disc)
            # Any discard after another seat's riichi that isn't ronned is safe against that riichi
            for other in range(4):
                if other != cur and riichi_done[other]:
                    safe_sets[other].add(norm_disc)
        if is_riichi:
            riichi_done[cur] = True
            riichi_tile[cur] = disc_tile
            scores[cur] -= 1000
            riichi_sticks += 1

        # Check if this discard is the exact trigger for a call decision by player_seat
        if trig_mode == "call" and cur == trig_actor:
            if abs(own_turn_count - target_turn) <= 1 and (
                trig_tile is None or disc_tile == trig_tile or _normalize_tile(disc_tile) == _normalize_tile(trig_tile)
            ):
                if own_turn_count == target_turn:
                    return make_snapshot()
                best_fallback = make_snapshot()

        # Determine next seat: check if another player calls this discard (pon/kan before chi)
        next_seat = (cur + 1) % 4
        matched_call = False
        for kind_group in (("p", "m"), ("c",)):
            for offset in (1, 2, 3):
                cand = (cur + offset) % 4
                if t_idx[cand] < len(tsumos[cand]) and isinstance(tsumos[cand][t_idx[cand]], str):
                    meld_s = tsumos[cand][t_idx[cand]]
                    if not any(ch in meld_s for ch in kind_group):
                        continue
                    _, _, from_rel, _ = _parse_meld_tiles(meld_s)
                    expected_from = (cand + from_rel) % 4 if from_rel is not None else None
                    called_t = _called_tile_from_meld_str(meld_s)
                    if expected_from == cur and (
                        called_t is None
                        or called_t == disc_tile
                        or _normalize_tile(called_t) == _normalize_tile(disc_tile)
                    ):
                        if rivers[cur]:
                            rivers[cur][-1].called = True
                        next_seat = cand
                        matched_call = True
                        break
            if matched_call:
                break
        cur = next_seat

    return best_fallback or make_snapshot()


def reconstruct_snapshot_from_klog(
    klog: list | None,
    player_seat: int,
    target_turn: int,
    trigger_label: str,
) -> TableSnapshot | None:
    """Reconstruct a TableSnapshot directly from an embedded Tenhou/6 kyoku log."""
    if not klog:
        return None
    try:
        return _simulate_kyoku_to_moment(
            klog,
            player_seat=player_seat,
            target_turn=target_turn,
            trigger_label=trigger_label,
        )
    except Exception:
        return None


_ACTION_TILE_RE = re.compile(r"(?:打|切る?)\s*(赤?[1-9][mps]|[東南西北白發中])")
_HONOR_TILES = {"東", "南", "西", "北", "白", "發", "中"}


def _extract_discard_tile(action: str) -> str | None:
    m = _ACTION_TILE_RE.search(action)
    return m.group(1) if m else None


def _compute_tile_visibility(
    snap: TableSnapshot,
    concealed_hand: list[str],
    trigger_label: str,
) -> tuple[dict[str, int], dict[str, int], dict[str, list[str]]]:
    """Return (public_counts, all_visible_counts, discarded_by_map) using normalized tile names."""
    public_counts: dict[str, int] = {}
    discarded_by: dict[str, list[str]] = {}

    # 1. Dora indicators
    for t in snap.dora_indicators:
        nt = _normalize_tile(t)
        public_counts[nt] = public_counts.get(nt, 0) + 1

    # 2. All 4 rivers and melds
    for s in snap.seats:
        seen_in_river: set[str] = set()
        for d in s.river:
            if d.tile == "?":
                continue
            nt = _normalize_tile(d.tile)
            if not d.called:
                public_counts[nt] = public_counts.get(nt, 0) + 1
            if nt not in seen_in_river:
                seen_in_river.add(nt)
                discarded_by.setdefault(nt, []).append(s.rel_label)
        for m in s.melds:
            for t in m.tiles:
                nt = _normalize_tile(t)
                public_counts[nt] = public_counts.get(nt, 0) + 1

    # 3. All visible = public + player's concealed hand (+ tsumo tile if self-draw)
    all_visible = dict(public_counts)
    for t in concealed_hand:
        nt = _normalize_tile(t)
        all_visible[nt] = all_visible.get(nt, 0) + 1

    trig_mode, _, trig_tile = _extract_trigger_info(trigger_label, 0)
    if trig_mode == "tsumo" and trig_tile:
        nt = _normalize_tile(trig_tile)
        all_visible[nt] = all_visible.get(nt, 0) + 1

    return public_counts, all_visible, discarded_by


def _classify_safety_vs_riichi(
    tile: str,
    riichi_seat: SeatState,
    public_counts: dict[str, int],
) -> str:
    nt = _normalize_tile(tile)
    safe_set = set(riichi_seat.safe_tiles)
    if nt in safe_set:
        if riichi_seat.riichi_tile and _normalize_tile(riichi_seat.riichi_tile) == nt:
            return "現物(宣言牌)"
        return "現物"

    if nt in _HONOR_TILES:
        pub = public_counts.get(nt, 0)
        if pub == 0:
            return "生牌の字牌"
        return f"字牌({pub}枚切れ)"

    if len(nt) == 2 and nt[0].isdigit() and nt[1] in ("m", "p", "s"):
        num = int(nt[0])
        suit = nt[1]
        if num in (1, 2, 3):
            ref = f"{num + 3}{suit}"
            return f"筋({ref}通り)" if ref in safe_set else "無筋"
        if num in (7, 8, 9):
            ref = f"{num - 3}{suit}"
            return f"筋({ref}通り)" if ref in safe_set else "無筋"
        # 4, 5, 6
        lo_ref = f"{num - 3}{suit}"
        hi_ref = f"{num + 3}{suit}"
        lo = lo_ref in safe_set
        hi = hi_ref in safe_set
        if lo and hi:
            return f"両筋({lo_ref}・{hi_ref}通り)"
        if lo:
            return f"片筋({lo_ref}通り)"
        if hi:
            return f"片筋({hi_ref}通り)"
        return "無筋"

    return "不明"


def compute_public_counts(snap: TableSnapshot | None) -> dict[str, int]:
    """Return normalized tile counts publicly visible on the table (dora indicators, rivers, melds)."""
    if snap is None:
        return {}
    public_counts: dict[str, int] = {}
    for t in snap.dora_indicators:
        nt = _normalize_tile(t)
        public_counts[nt] = public_counts.get(nt, 0) + 1
    for s in snap.seats:
        for d in s.river:
            if d.tile == "?" or d.called:
                continue
            nt = _normalize_tile(d.tile)
            public_counts[nt] = public_counts.get(nt, 0) + 1
        for m in s.melds:
            for t in m.tiles:
                nt = _normalize_tile(t)
                public_counts[nt] = public_counts.get(nt, 0) + 1
    return public_counts


def _format_river_for_prompt(river: list[DiscardTile]) -> str:
    if not river:
        return "(なし)"
    tokens: list[str] = []
    for d in river:
        tok = d.tile
        if d.riichi:
            tok += "[立]"
        if d.tsumogiri:
            tok += "*"
        if d.called:
            tok += "[鳴]"
        tokens.append(tok)
    return " ".join(tokens)


def _extract_round_wind(kyoku_label: str) -> str:
    m = re.search(r"([東南西北])", kyoku_label)
    return m.group(1) if m else "東"


def _seat_ranks(seats: list[SeatState]) -> dict[int, int]:
    """Compute 1..4 rank per seat (tie-break by lower seat index, matching Tenhou/MahjongSoul)."""
    ordered = sorted(seats, key=lambda s: (-s.score, s.seat))
    return {s.seat: rank for rank, s in enumerate(ordered, start=1)}


def format_board_context_for_prompt(
    snap: TableSnapshot | None,
    concealed_hand: list[str],
    dora_tiles: list[str],
    candidate_actions: list[str],
    trigger_label: str,
    kyoku_label: str = "",
) -> list[str]:
    """Build concise, exact board-state facts for the Gemini coach prompt."""
    if snap is None:
        return []

    public_counts, all_visible, discarded_by = _compute_tile_visibility(
        snap, concealed_hand, trigger_label
    )

    lines: list[str] = []

    # 1. Active riichi & opponent melds at THIS exact turn (no future leakage)
    riichi_seats = [s for s in snap.seats if s.is_riichi and s.rel_label != "自分"]
    if riichi_seats:
        r_parts = []
        for rs in riichi_seats:
            decl = f"宣言牌:{rs.riichi_tile}" if rs.riichi_tile else "リーチ中"
            r_parts.append(f"{rs.rel_label}({rs.wind}家/{decl})")
        lines.append(f"- 現時点の他家リーチ: {', '.join(r_parts)}")
    else:
        lines.append("- 現時点の他家リーチ: なし")

    opp_melds = []
    for s in snap.seats:
        if s.rel_label != "自分" and s.melds:
            m_str = " ".join("[" + " ".join(m.tiles) + "]" for m in s.melds)
            opp_melds.append(f"{s.rel_label}({s.wind}家: {m_str})")
    if opp_melds:
        lines.append(f"- 現時点の他家副露: {', '.join(opp_melds)}")
    else:
        lines.append("- 現時点の他家副露: なし")

    # 1.5. Full 4-player table state (scores, ranks, winds, melds, rivers with tedashi/tsumogiri)
    ranks = _seat_ranks(snap.seats)
    lines.append("- 各家の進行・河（*はツモ切り, [立]はリーチ宣言牌, [鳴]は鳴かれ牌）:")
    for s in snap.seats:
        oya_tag = "・親" if s.wind == "東" else ""
        rank = ranks.get(s.seat, 0)
        status_parts: list[str] = []
        if s.is_riichi:
            decl = f"宣言:{s.riichi_tile}" if s.riichi_tile else ""
            status_parts.append(f"立直({decl})" if decl else "立直")
        if s.melds:
            m_str = " ".join("[" + " ".join(m.tiles) + "]" for m in s.melds)
            status_parts.append(f"{len(s.melds)}副露 {m_str}")
        if not status_parts:
            status_parts.append("門前")
        river_str = _format_river_for_prompt(s.river)
        lines.append(
            f"  - {s.rel_label}({s.wind}家{oya_tag} / {s.score:,}点 / {rank}着): "
            f"{' / '.join(status_parts)} | 河: {river_str}"
        )

    # 1.6. Wind tile roles (prevents confusing guest winds with own yakuhai, highlights opponent seat winds)
    round_wind = _extract_round_wind(kyoku_label or snap.kyoku_label)
    self_seat = next((s for s in snap.seats if s.rel_label == "自分"), None)
    self_wind = self_seat.wind if self_seat else ""
    seat_by_wind = {s.wind: s for s in snap.seats}
    wind_notes: list[str] = []
    for w in WIND_NAMES:
        owner = seat_by_wind.get(w)
        roles: list[str] = []
        if w == round_wind:
            roles.append("場風(全員の役牌)")
        if w == self_wind:
            roles.append("自風(自分の役牌)")
        elif owner is not None:
            state_note = ""
            if owner.is_riichi:
                state_note = "・立直中"
            elif owner.melds:
                state_note = f"・{len(owner.melds)}副露中"
            if w == round_wind:
                roles.append(f"{owner.rel_label}の自風{state_note}(ダブ{w})")
            else:
                roles.append(f"{owner.rel_label}の自風{state_note}(自分にはオタ風)")
        wind_notes.append(f"{w}={'／'.join(roles)}")
    lines.append(f"- 風牌の役割（場風={round_wind} / 自風={self_wind}）: {', '.join(wind_notes)}")

    # 2. Dora visibility (prevents hallucinating live dora when 3-4 are already out)
    if dora_tiles:
        dora_parts = []
        seen_dora: set[str] = set()
        for dt in dora_tiles:
            nt = _normalize_tile(dt)
            if nt in seen_dora:
                continue
            seen_dora.add(nt)
            pub = public_counts.get(nt, 0)
            vis = min(4, all_visible.get(nt, 0))
            rem = max(0, 4 - vis)
            dora_parts.append(f"{dt}(場{pub}枚見え・残り{rem}枚)")
        lines.append(f"- ドラ場況: {', '.join(dora_parts)}")

    # 3. Safety & visibility of candidate discard tiles
    seen_tiles: list[str] = []
    for act in candidate_actions:
        t = _extract_discard_tile(act)
        if t and t not in seen_tiles:
            seen_tiles.append(t)

    if seen_tiles:
        tile_facts: list[str] = []
        for t in seen_tiles[:4]:
            nt = _normalize_tile(t)
            pub = public_counts.get(nt, 0)
            if riichi_seats:
                safety_strs = [
                    f"{rs.rel_label}に{_classify_safety_vs_riichi(t, rs, public_counts)}"
                    for rs in riichi_seats
                ]
                tile_facts.append(f"打{t}={'・'.join(safety_strs)}(場{pub}枚見え)")
            else:
                who = discarded_by.get(nt, [])
                who_str = f"/{'・'.join(who)}切り" if who else ""
                tile_facts.append(f"打{t}=場{pub}枚見え{who_str}")
        lines.append(f"- 候補打牌の安全度・場況: {' / '.join(tile_facts)}")

    return lines
