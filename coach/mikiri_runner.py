"""Mikiri (Miai Riichi Mahjong) runner and Tenhou/6 -> MJAI converter.

Converts Tenhou/6 JSON logs (as saved in data/inbox/) into MJAI
JSONL streams, runs the locally built Apple Silicon / native `mikiri-cli`,
and returns structured per-decision analysis with optional disk caching.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def resolve_default_data_dir() -> Path:
    return Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data")))


def resolve_default_mikiri_cli() -> Path:
    return Path(
        os.environ.get("MIKIRI_CLI", str(PROJECT_ROOT / "mikiri" / "build" / "native" / "mikiri-cli"))
    )


def resolve_default_model_path() -> Path:
    env_model = os.environ.get("MIKIRI_MODEL")
    if env_model:
        return Path(env_model)
    models_candidate = PROJECT_ROOT / "models" / "riichi-4p-2612.safetensors"
    if models_candidate.is_file():
        return models_candidate
    return PROJECT_ROOT / "mikiri" / "models" / "riichi-4p-2612.safetensors"


def resolve_default_cache_dir() -> Path:
    return resolve_default_data_dir() / "reports" / "mikiri_cache"


_resolve_default_model_path = resolve_default_model_path
DATA_DIR = resolve_default_data_dir()
DEFAULT_MIKIRI_CLI = resolve_default_mikiri_cli()
DEFAULT_MODEL_PATH = resolve_default_model_path()
DEFAULT_CACHE_DIR = resolve_default_cache_dir()
_CACHE_DIR_UNSET = object()

WINDS_MJAI = ["E", "S", "W", "N"]
WINDS_JA = {"E": "東", "S": "南", "W": "西", "N": "北"}
HONORS_JA = {"E": "東", "S": "南", "W": "西", "N": "北", "P": "白", "F": "發", "C": "中"}

# Physical tile index (0..36) matching mikiri/src/mikiri/riichi/projection.cpp
PHYSICAL_TILES_JA: list[str] = (
    [f"{i}m" for i in range(1, 10)]
    + [f"{i}p" for i in range(1, 10)]
    + [f"{i}s" for i in range(1, 10)]
    + ["東", "南", "西", "北", "白", "發", "中", "赤5m", "赤5p", "赤5s"]
)
OPPONENT_LABELS_JA = ("下家", "対面", "上家")
MIKIRI_CACHE_VERSION = 4

# Official mikiri_bot_scoring_v2 weights for 4-player bots (mikiri.json)
BOT_WEIGHTS_4P: dict[str, tuple[int, int, int, int]] = {
    "A": (9, 3, 3, 1),
    "B": (6, 6, 6, 1),
    "C": (3, 3, 9, 1),
    "H": (3, 3, 9, 1),
}


def bot_pt_per_unit_4p(bot: str) -> float:
    """Exact pt_per_unit matching mikiri/src/mikiri/riichi/session_c_api.cpp."""
    weights = BOT_WEIGHTS_4P.get(bot, (3, 3, 9, 1))
    raw = float(weights[3])
    unit = 12500.0 / raw
    total = float(sum(weights))
    return unit * total / (1.5 * 10000.0)


def t6_to_mjai(code: int) -> str:
    if code == 51:
        return "5mr"
    if code == 52:
        return "5pr"
    if code == 53:
        return "5sr"
    if 11 <= code <= 19:
        return f"{code - 10}m"
    if 21 <= code <= 29:
        return f"{code - 20}p"
    if 31 <= code <= 39:
        return f"{code - 30}s"
    honors = {41: "E", 42: "S", 43: "W", 44: "N", 45: "P", 46: "F", 47: "C"}
    if code in honors:
        return honors[code]
    raise ValueError(f"Unknown Tenhou/6 tile code: {code}")


def mjai_tile_to_ja(tile: str | None) -> str:
    if not tile:
        return ""
    if tile in HONORS_JA:
        return HONORS_JA[tile]
    if tile == "5mr":
        return "赤5m"
    if tile == "5pr":
        return "赤5p"
    if tile == "5sr":
        return "赤5s"
    return tile


def _split_pairs(s: str) -> list[int]:
    return [int(s[i : i + 2]) for i in range(0, len(s), 2)]


def _parse_call_from_draw(s: str, actor: int, target: int) -> tuple[dict[str, Any], int]:
    """Parse chi ('c'), pon ('p'), or daiminkan ('m') from a draw list entry.

    Returns (mjai_event, expected_offset) where expected_offset is (actor - target) % 4:
      1 = from kamicha (len(before) == 0)
      2 = from toimen  (len(before) == 1)
      3 = from shimocha (len(before) >= 2)
    """
    m = re.match(r"^(\d*)([cpm])(\d*)$", s)
    if not m:
        raise ValueError(f"Unsupported draw meld string: {s}")
    before_s, kind, after_s = m.groups()
    before = _split_pairs(before_s)
    after = _split_pairs(after_s)
    if not after:
        raise ValueError(f"Missing called tile in meld string: {s}")
    pai = t6_to_mjai(after[0])
    consumed = [t6_to_mjai(x) for x in before + after[1:]]
    if kind == "c":
        expected_offset = 1
        ev = {"type": "chi", "actor": actor, "target": target, "pai": pai, "consumed": consumed}
    elif kind == "p":
        expected_offset = 1 if len(before) == 0 else (2 if len(before) == 1 else 3)
        ev = {"type": "pon", "actor": actor, "target": target, "pai": pai, "consumed": consumed}
    elif kind == "m":
        expected_offset = 1 if len(before) == 0 else (2 if len(before) == 1 else 3)
        ev = {"type": "daiminkan", "actor": actor, "target": target, "pai": pai, "consumed": consumed}
    else:
        raise ValueError(f"Unsupported meld kind: {kind}")
    return ev, expected_offset


def _parse_self_kan_from_discard(s: str, actor: int) -> dict[str, Any]:
    """Parse ankan ('a') or kakan ('k') from a discard list entry."""
    m = re.match(r"^(\d*)([ak])(\d*)$", s)
    if not m:
        raise ValueError(f"Unsupported self-kan string: {s}")
    before_s, kind, after_s = m.groups()
    before = _split_pairs(before_s)
    after = _split_pairs(after_s)
    all_tiles = [t6_to_mjai(x) for x in before + after]
    if kind == "a":
        return {"type": "ankan", "actor": actor, "consumed": all_tiles}
    # kakan: the tile immediately after 'k' is the added tile
    if not after:
        raise ValueError(f"Missing added tile in kakan string: {s}")
    pai = t6_to_mjai(after[0])
    consumed = [t6_to_mjai(x) for x in before + after[1:]]
    return {"type": "kakan", "actor": actor, "pai": pai, "consumed": consumed}


def find_player_seat(game_data: dict[str, Any], player_name: str = "") -> int:
    target = player_name or os.environ.get("TARGET_PLAYER_NAME", "")
    names = game_data.get("name") or []
    for idx, name in enumerate(names):
        if name == target:
            return idx
    raise ValueError(f"Player '{target}' not found in game names: {names}")


def tenhou6_to_mjai_events(
    game_data: dict[str, Any], viewer_seat: int = 0
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert a Tenhou/6 game dict into parallel (mjai_events, meta_records)."""
    events: list[dict[str, Any]] = []
    metas: list[dict[str, Any]] = []

    def emit(ev: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
        events.append(ev)
        metas.append(meta or {})

    emit({"type": "start_game"})

    for kyoku in game_data.get("log", []):
        kyoku_num, honba, kyotaku = kyoku[0]
        scores = kyoku[1]
        dora_inds = [t6_to_mjai(c) for c in kyoku[2]]
        dora_revealed = 1
        bakaze = WINDS_MJAI[kyoku_num // 4]
        kyoku_1based = (kyoku_num % 4) + 1
        oya = kyoku_num % 4
        kyoku_id = f"kyoku-{kyoku_num}-{honba}"

        tehais: list[list[str]] = []
        draws: list[list[Any]] = []
        discards: list[list[Any]] = []
        for p in range(4):
            raw_hand = kyoku[4 + p * 3]
            tehais.append([t6_to_mjai(c) for c in raw_hand] if p == viewer_seat else ["?"] * len(raw_hand))
            draws.append(list(kyoku[4 + p * 3 + 1]))
            discards.append(list(kyoku[4 + p * 3 + 2]))

        emit(
            {
                "type": "start_kyoku",
                "bakaze": bakaze,
                "dora_marker": dora_inds[0],
                "kyoku": kyoku_1based,
                "honba": honba,
                "kyotaku": kyotaku,
                "oya": oya,
                "scores": scores,
                "tehais": tehais,
            },
            {"kyoku_id": kyoku_id, "kyoku_num": kyoku_num, "honba": honba},
        )

        draw_idx = [0, 0, 0, 0]
        disc_idx = [0, 0, 0, 0]
        turn = oya
        last_discard_actor: int | None = None
        last_discard_tile: str | None = None
        turn_count = [0, 0, 0, 0]
        pending_kan_dora = 0

        def reveal_pending_dora() -> None:
            nonlocal pending_kan_dora, dora_revealed
            while pending_kan_dora > 0 and dora_revealed < len(dora_inds):
                emit({"type": "dora", "dora_marker": dora_inds[dora_revealed]})
                dora_revealed += 1
                pending_kan_dora -= 1

        while True:
            # 1. Check if another seat calls (pon/daiminkan have priority over chi)
            called = False
            called_daiminkan = False
            if last_discard_actor is not None and last_discard_tile is not None:
                for kind_group in (("p", "m"), ("c",)):
                    for offset in (1, 2, 3):
                        p = (last_discard_actor + offset) % 4
                        if draw_idx[p] < len(draws[p]) and isinstance(draws[p][draw_idx[p]], str):
                            s = draws[p][draw_idx[p]]
                            if any(ch in s for ch in kind_group):
                                meld_ev, expected_offset = _parse_call_from_draw(s, p, last_discard_actor)
                                if meld_ev["pai"] != last_discard_tile or expected_offset != offset:
                                    continue
                                draw_idx[p] += 1
                                emit(
                                    meld_ev,
                                    {
                                        "kyoku_id": kyoku_id,
                                        "kyoku_num": kyoku_num,
                                        "honba": honba,
                                        "turn": turn_count[p] + 1,
                                        "trigger_kind": "meld",
                                        "actor": p,
                                    },
                                )
                                turn = p
                                called = True
                                if meld_ev["type"] == "daiminkan":
                                    called_daiminkan = True
                                    pending_kan_dora += 1
                                break
                    if called:
                        break

            # 2. Normal tsumo (or rinshan tsumo after daiminkan)
            if called_daiminkan:
                # Daiminkan in Tenhou/6 has a 0 placeholder in discards[turn], then next draw is rinshan
                if disc_idx[turn] < len(discards[turn]) and discards[turn][disc_idx[turn]] == 0:
                    disc_idx[turn] += 1
                if draw_idx[turn] >= len(draws[turn]):
                    break
                d_val = draws[turn][draw_idx[turn]]
                draw_idx[turn] += 1
                if isinstance(d_val, str):
                    break
                tile = t6_to_mjai(d_val) if turn == viewer_seat else "?"
                last_drawn_tile = t6_to_mjai(d_val)
                turn_count[turn] += 1
                emit(
                    {"type": "tsumo", "actor": turn, "pai": tile},
                    {
                        "kyoku_id": kyoku_id,
                        "kyoku_num": kyoku_num,
                        "honba": honba,
                        "turn": turn_count[turn],
                        "trigger_kind": "tsumo",
                        "is_viewer_tsumo": turn == viewer_seat,
                    },
                )
            elif not called:
                if draw_idx[turn] >= len(draws[turn]):
                    break
                d_val = draws[turn][draw_idx[turn]]
                draw_idx[turn] += 1
                if isinstance(d_val, str):
                    raise ValueError(f"Unexpected draw string for seat {turn}: {d_val}")
                tile = t6_to_mjai(d_val) if turn == viewer_seat else "?"
                last_drawn_tile = t6_to_mjai(d_val)
                turn_count[turn] += 1
                emit(
                    {"type": "tsumo", "actor": turn, "pai": tile},
                    {
                        "kyoku_id": kyoku_id,
                        "kyoku_num": kyoku_num,
                        "honba": honba,
                        "turn": turn_count[turn],
                        "trigger_kind": "tsumo",
                        "is_viewer_tsumo": turn == viewer_seat,
                    },
                )
            else:
                # Chi or Pon: turn_count increments on the post-meld discard turn
                turn_count[turn] += 1
                last_drawn_tile = None

            # 3. Discard loop (handles chained ankan/kakan before final dahai)
            turn_ended = False
            while True:
                if disc_idx[turn] >= len(discards[turn]):
                    turn_ended = True
                    break
                x_val = discards[turn][disc_idx[turn]]
                disc_idx[turn] += 1

                if isinstance(x_val, str) and ("a" in x_val or "k" in x_val):
                    kan_ev = _parse_self_kan_from_discard(x_val, turn)
                    emit(
                        kan_ev,
                        {
                            "kyoku_id": kyoku_id,
                            "kyoku_num": kyoku_num,
                            "honba": honba,
                            "turn": turn_count[turn],
                            "trigger_kind": "self_kan",
                            "actor": turn,
                        },
                    )
                    if kan_ev["type"] == "ankan":
                        # Ankan reveals dora immediately in Tenhou/Majsoul
                        if dora_revealed < len(dora_inds):
                            emit({"type": "dora", "dora_marker": dora_inds[dora_revealed]})
                            dora_revealed += 1
                    else:
                        pending_kan_dora += 1

                    # Rinshan draw
                    if draw_idx[turn] >= len(draws[turn]):
                        turn_ended = True
                        break
                    d_val = draws[turn][draw_idx[turn]]
                    draw_idx[turn] += 1
                    if isinstance(d_val, str):
                        turn_ended = True
                        break
                    tile = t6_to_mjai(d_val) if turn == viewer_seat else "?"
                    last_drawn_tile = t6_to_mjai(d_val)
                    emit(
                        {"type": "tsumo", "actor": turn, "pai": tile},
                        {
                            "kyoku_id": kyoku_id,
                            "kyoku_num": kyoku_num,
                            "honba": honba,
                            "turn": turn_count[turn],
                            "trigger_kind": "tsumo",
                            "is_viewer_tsumo": turn == viewer_seat,
                        },
                    )
                    continue

                # Regular discard or riichi discard
                is_reach = isinstance(x_val, str) and x_val.startswith("r")
                code = int(x_val[1:]) if is_reach else int(x_val)
                tsumogiri = code == 60
                if tsumogiri and last_drawn_tile is None:
                    raise ValueError(f"tsumogiri without last_drawn_tile in {kyoku_id}")
                disc_tile = last_drawn_tile if tsumogiri else t6_to_mjai(code)

                if is_reach:
                    emit(
                        {"type": "reach", "actor": turn},
                        {"kyoku_id": kyoku_id, "kyoku_num": kyoku_num, "honba": honba, "turn": turn_count[turn]},
                    )

                emit(
                    {"type": "dahai", "actor": turn, "pai": disc_tile, "tsumogiri": tsumogiri},
                    {
                        "kyoku_id": kyoku_id,
                        "kyoku_num": kyoku_num,
                        "honba": honba,
                        "turn": turn_count[viewer_seat],
                        "trigger_kind": "dahai",
                        "actor": turn,
                    },
                )
                if is_reach:
                    emit({"type": "reach_accepted", "actor": turn})

                reveal_pending_dora()
                last_discard_actor = turn
                last_discard_tile = disc_tile
                turn = (turn + 1) % 4
                break

            if turn_ended:
                break

        emit({"type": "end_kyoku"})

    emit({"type": "end_game"})
    return events, metas


def format_mikiri_option_ja(opt: dict[str, Any]) -> tuple[str, str, str]:
    """Return (action_type, tile_ja, display_str) from a mikiri top_k entry."""
    label = (opt.get("label") or "").lower()
    mjai = opt.get("mjai") or {}
    mtype = mjai.get("type", "")
    pai_ja = mjai_tile_to_ja(mjai.get("pai"))

    if mtype == "none" or "pass" in label or "noop" in label:
        return "pass", "", "スルー"
    if "riichi" in label or "reach" in label or mtype == "reach":
        if not pai_ja:
            m = re.search(r"\b(5[mps]r|[1-9][mps]|[ESWNPFC])\b", opt.get("label") or "")
            if m:
                pai_ja = mjai_tile_to_ja(m.group(1))
        return "riichi", pai_ja, f"立直打 {pai_ja}" if pai_ja else "立直"
    if mtype == "dahai" or label.startswith("dahai"):
        return "discard", pai_ja, f"打 {pai_ja}"
    if mtype == "pon" or "pon" in label:
        return "call", pai_ja, f"ポン {pai_ja}".strip()
    if mtype == "chi" or "chi" in label:
        return "call", pai_ja, f"チー {pai_ja}".strip()
    if mtype in ("ankan", "kakan", "daiminkan") or "kan" in label:
        return "call", pai_ja, f"カン {pai_ja}".strip()
    if mtype == "hora" or "tsumo" in label or "ron" in label:
        return "hora", pai_ja, "和了"
    return "other", pai_ja, opt.get("label") or mtype


def _actual_action_after(
    events: list[dict[str, Any]], idx: int, viewer_seat: int
) -> tuple[str, str, str] | None:
    """Determine what the viewer actually did right after events[idx]."""
    ev = events[idx]
    nxt = events[idx + 1] if idx + 1 < len(events) else None
    if not nxt:
        return None

    # Case 1: Viewer's own turn (after tsumo or viewer's own chi/pon)
    if (ev["type"] == "tsumo" and ev.get("actor") == viewer_seat) or (
        ev["type"] in ("chi", "pon") and ev.get("actor") == viewer_seat
    ):
        if nxt["type"] == "reach" and nxt.get("actor") == viewer_seat:
            if idx + 2 < len(events) and events[idx + 2]["type"] == "dahai":
                p = mjai_tile_to_ja(events[idx + 2]["pai"])
                return "riichi", p, f"立直打 {p}"
            return "riichi", "", "立直"
        if nxt["type"] == "dahai" and nxt.get("actor") == viewer_seat:
            p = mjai_tile_to_ja(nxt["pai"])
            return "discard", p, f"打 {p}"
        if nxt["type"] in ("ankan", "kakan") and nxt.get("actor") == viewer_seat:
            p = mjai_tile_to_ja(nxt.get("pai") or (nxt.get("consumed") or [""])[0])
            return "call", p, f"カン {p}".strip()
        return None

    # Case 2: Another player's discard (call vs pass decision)
    if ev["type"] == "dahai" and ev.get("actor") != viewer_seat:
        # Skip reach_accepted and kan dora reveal events if present
        check_idx = idx + 1
        while check_idx < len(events) and events[check_idx]["type"] in ("reach_accepted", "dora"):
            check_idx += 1
        if check_idx < len(events):
            cand = events[check_idx]
            # If the round ended right after this discard (e.g. ron / ryukyoku), skip
            if cand["type"] in ("end_kyoku", "end_game"):
                return None
            if cand.get("actor") == viewer_seat and cand["type"] in ("chi", "pon", "daiminkan"):
                p = mjai_tile_to_ja(cand.get("pai"))
                kind_ja = {"chi": "チー", "pon": "ポン", "daiminkan": "カン"}[cand["type"]]
                return "call", p, f"{kind_ja} {p}".strip()
        return "pass", "", "スルー"

    return None


def _extract_tile_danger_summary(tile_danger: dict[str, Any] | None) -> dict[str, list[float]] | None:
    """Convert raw mikiri tile_danger [37, 3, 7] into {tile_ja: [shimo%, toimen%, kami%]}."""
    if not tile_danger:
        return None
    probs = tile_danger.get("probs") or []
    n_tiles = int(tile_danger.get("physical_tiles") or 0)
    n_opps = int(tile_danger.get("opponents") or 0)
    n_cls = int(tile_danger.get("classes") or 0)
    if n_tiles != 37 or n_opps != 3 or n_cls < 2 or len(probs) != n_tiles * n_opps * n_cls:
        return None
    out: dict[str, list[float]] = {}
    for t_idx, tile_ja in enumerate(PHYSICAL_TILES_JA):
        opp_pcts: list[float] = []
        for opp_idx in range(n_opps):
            base = (t_idx * n_opps + opp_idx) * n_cls
            safe_prob = float(probs[base])
            deal_in_pct = max(0.0, min(100.0, (1.0 - safe_prob) * 100.0))
            opp_pcts.append(round(deal_in_pct, 2))
        # Only store tiles with >= 0.5% deal-in risk to at least one opponent to keep cache compact
        if max(opp_pcts) >= 0.5:
            out[tile_ja] = opp_pcts
    return out


def analyze_game_with_mikiri(
    game_json_path: Path,
    player_name: str = "",
    bot: str = "C",
    east_only: bool = True,
    top_k: int = 40,
    with_outcome: bool = False,
    mikiri_cli: Path | None = None,
    model_path: Path | None = None,
    cache_dir: Path | None | object = _CACHE_DIR_UNSET,
    force: bool = False,
) -> dict[str, Any]:
    """Run mikiri-cli on a single Tenhou/6 JSON file and return structured analysis."""
    if mikiri_cli is None:
        mikiri_cli = resolve_default_mikiri_cli()
    if model_path is None:
        model_path = resolve_default_model_path()
    resolved_cache_dir: Path | None = (
        resolve_default_cache_dir() if cache_dir is _CACHE_DIR_UNSET else cache_dir  # type: ignore[assignment]
    )
    ref = game_json_path.stem
    mode_tag = "east" if east_only else "hanchan"
    outcome_tag = "_outcome" if with_outcome else ""
    cache_path = (
        resolved_cache_dir / f"{ref}_{bot}_{mode_tag}{outcome_tag}.json"
        if resolved_cache_dir
        else None
    )

    if cache_path and cache_path.exists() and not force:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if cached.get("cache_version", 1) >= MIKIRI_CACHE_VERSION:
            return cached

    if not mikiri_cli.exists():
        raise FileNotFoundError(f"mikiri-cli not found: {mikiri_cli}")
    if not model_path.exists():
        raise FileNotFoundError(f"mikiri model not found: {model_path}")

    game_data = json.loads(game_json_path.read_text(encoding="utf-8"))
    viewer_seat = find_player_seat(game_data, player_name)
    events, metas = tenhou6_to_mjai_events(game_data, viewer_seat=viewer_seat)
    pt_scale = bot_pt_per_unit_4p(bot)

    cmd = [
        str(mikiri_cli),
        "--model",
        str(model_path),
        "--seat",
        str(viewer_seat),
        "--bot",
        bot,
        "--analyze",
        "--top-k",
        str(top_k),
    ]
    if east_only:
        cmd.append("--east-only")
    if with_outcome:
        cmd.append("--outcome")

    stdin_data = "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, input=stdin_data, text=True, capture_output=True, check=True)
    elapsed = time.perf_counter() - t0
    outputs = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    if len(outputs) != len(events):
        raise RuntimeError(f"mikiri output count mismatch: {len(outputs)} vs {len(events)}")

    decisions: list[dict[str, Any]] = []
    matched = 0
    for i, (ev, out, meta) in enumerate(zip(events, outputs, metas)):
        if not out.get("acted"):
            continue
        tk = out.get("top_k") or []
        if not tk:
            continue
        actual = _actual_action_after(events, i, viewer_seat)
        if actual is None:
            continue

        act_type, act_tile, act_disp = actual
        top_type, top_tile, top_disp = format_mikiri_option_ja(tk[0])

        # Match condition: same action type, and for discard/riichi same tile
        if act_type in ("discard", "riichi"):
            is_match = (act_type == top_type) and (act_tile == top_tile)
        else:
            is_match = act_type == top_type

        if is_match:
            matched += 1

        # Find probability and logit of player's actual action in top_k
        act_prob: float | None = None
        act_logit: float | None = None
        for o in tk:
            ot, otile, _ = format_mikiri_option_ja(o)
            if act_type in ("discard", "riichi"):
                if ot == act_type and otile == act_tile:
                    act_prob = float(o.get("prob", 0.0))
                    act_logit = float(o["logit"]) if "logit" in o else None
                    break
            elif ot == act_type:
                act_prob = float(o.get("prob", 0.0))
                act_logit = float(o["logit"]) if "logit" in o else None
                break

        top_logit = float(tk[0]["logit"]) if "logit" in tk[0] else None
        temp = float(out["temperature"]) if "temperature" in out else None
        ev_loss: float | None = None
        pt_loss: float | None = None
        if temp is not None and top_logit is not None:
            if is_match:
                ev_loss = 0.0
                pt_loss = 0.0
            elif act_logit is not None:
                raw_ev = max(0.0, (top_logit - act_logit) * temp)
                ev_loss = round(raw_ev, 5)
                pt_loss = round(raw_ev * pt_scale, 4)

        # Build human-readable trigger_label (e.g. "自摸 4p" or "上家打 7p")
        ev_type = ev.get("type", "")
        ev_pai_ja = mjai_tile_to_ja(ev.get("pai"))
        if ev_type == "tsumo":
            trigger_label = f"自摸 {ev_pai_ja}" if ev_pai_ja else "自摸"
        elif ev_type == "dahai":
            rel = (int(ev.get("actor", 0)) - viewer_seat) % 4
            rel_name = {1: "下家", 2: "対面", 3: "上家"}.get(rel, "他家")
            trigger_label = f"{rel_name}打 {ev_pai_ja}"
        else:
            trigger_label = f"{ev_type} {ev_pai_ja}".strip()

        dec: dict[str, Any] = {
            "kyoku_id": meta.get("kyoku_id", ""),
            "kyoku_num": meta.get("kyoku_num", 0),
            "honba": meta.get("honba", 0),
            "turn": meta.get("turn", 0),
            "trigger_kind": meta.get("trigger_kind", ev_type),
            "trigger_label": trigger_label,
            "actual_type": act_type,
            "actual_tile": act_tile,
            "actual_action": act_disp,
            "actual_prob": act_prob,
            "top_type": top_type,
            "top_tile": top_tile,
            "top_action": top_disp,
            "top_prob": float(tk[0].get("prob", 0.0)),
            "match": is_match,
            "top_k": [
                {
                    "type": format_mikiri_option_ja(o)[0],
                    "tile": format_mikiri_option_ja(o)[1],
                    "action": format_mikiri_option_ja(o)[2],
                    "prob": round(float(o.get("prob", 0.0)), 4),
                    "logit": round(float(o["logit"]), 3) if "logit" in o else None,
                }
                for o in tk[:5]
            ],
        }
        if with_outcome:
            dec["temperature"] = round(temp, 6) if temp is not None else None
            dec["ev_loss"] = ev_loss
            dec["pt_loss"] = pt_loss
            td_sum = _extract_tile_danger_summary(out.get("tile_danger"))
            if td_sum:
                dec["tile_danger"] = td_sum
        decisions.append(dec)

    total_pt_loss = round(
        sum(float(d.get("pt_loss") or 0.0) for d in decisions), 4
    )
    result = {
        "cache_version": MIKIRI_CACHE_VERSION,
        "ref": ref,
        "player_name": player_name,
        "viewer_seat": viewer_seat,
        "bot": bot,
        "east_only": east_only,
        "with_outcome": with_outcome,
        "pt_per_unit": round(pt_scale, 4),
        "model": model_path.name,
        "elapsed_sec": round(elapsed, 2),
        "total_decisions": len(decisions),
        "matched_decisions": matched,
        "match_rate": round(matched / len(decisions) * 100.0, 2) if decisions else 0.0,
        "total_pt_loss": total_pt_loss,
        "decisions": decisions,
    }

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    return result


def _mortal_trigger_kind(trigger_label: str) -> str:
    if "自摸" in trigger_label:
        return "tsumo"
    if "打" in trigger_label:
        return "dahai"
    return "meld"


def _classify_action_type_simple(action: str) -> str:
    a = action.strip()
    if any(k in a for k in ("スキップ", "スルー", "Pass", "パス")) or a == "なし":
        return "pass"
    if any(k in a for k in ("立直", "リーチ", "Riichi")):
        return "riichi"
    if any(k in a for k in ("ポン", "チー", "カン", "暗槓", "加槓", "大明槓")):
        return "call"
    if "打" in a or re.match(r"^(赤?[1-9][mps]|[東南西北白發中])$", a):
        return "discard"
    return "other"


def _extract_tile_simple(action: str) -> str:
    m = re.search(r"(赤?[1-9][mps]|[東南西北白發中])", action)
    return m.group(1) if m else ""


def match_mikiri_for_mistake(
    m: Any, mikiri_result: dict[str, Any]
) -> dict[str, Any] | None:
    """Match a Mortal MistakeEntry to a Miai decision and attach verdict + danger summary."""
    decisions = mikiri_result.get("decisions") or []
    want_trig = _mortal_trigger_kind(m.trigger_label)
    want_act_type = _classify_action_type_simple(m.player_action)
    want_tile = _extract_tile_simple(m.player_action)

    cands = [
        d for d in decisions if d.get("kyoku_id") == m.kyoku_id and d.get("turn") == m.turn_num
    ]
    if not cands:
        return None

    matched_d: dict[str, Any] | None = None
    for d in cands:
        if d.get("trigger_kind") == want_trig and d.get("actual_type") == want_act_type:
            if want_act_type in ("discard", "riichi") and want_tile and d.get("actual_tile") != want_tile:
                continue
            matched_d = d
            break
    if matched_d is None:
        for d in cands:
            if d.get("actual_type") == want_act_type:
                if want_act_type in ("discard", "riichi") and want_tile and d.get("actual_tile") != want_tile:
                    continue
                matched_d = d
                break
    if matched_d is None:
        return None

    # Verdict classification
    act_p = matched_d["actual_prob"] if matched_d.get("actual_prob") is not None else 0.0
    m_ai_type = _classify_action_type_simple(m.ai_action)
    m_ai_tile = _extract_tile_simple(m.ai_action)
    same_rec = (m_ai_type == matched_d.get("top_type")) and (
        m_ai_tile == matched_d.get("top_tile") if m_ai_type in ("discard", "riichi") else True
    )
    if matched_d.get("match") or act_p >= 0.30:
        verdict = "miai_supports_player"
    elif same_rec:
        verdict = "both_agree_same"
    else:
        verdict = "both_reject_diff"

    # Format tile_danger for player tile & AI tile if present
    td_map = matched_d.get("tile_danger") or {}
    danger_notes: dict[str, str] = {}
    for tile_ja in {want_tile, m_ai_tile, matched_d.get("top_tile") or ""}:
        if not tile_ja or tile_ja not in td_map:
            continue
        pcts = td_map[tile_ja]
        parts = [f"{OPPONENT_LABELS_JA[i]}{pcts[i]:.1f}%" for i in range(3) if pcts[i] >= 0.5]
        if parts:
            danger_notes[tile_ja] = " / ".join(parts)

    return {
        "verdict": verdict,
        "bot": mikiri_result.get("bot", "C"),
        "east_only": mikiri_result.get("east_only", True),
        "top_action": matched_d["top_action"],
        "top_prob": matched_d["top_prob"],
        "actual_action": matched_d["actual_action"],
        "actual_prob": matched_d.get("actual_prob"),
        "ev_loss": matched_d.get("ev_loss"),
        "pt_loss": matched_d.get("pt_loss"),
        "top_k": matched_d.get("top_k", [])[:3],
        "danger_notes": danger_notes,
    }


def _format_kyoku_label(kyoku_num: int, honba: int) -> str:
    wind = ["東", "南", "西", "北"][(kyoku_num // 4) % 4]
    num = (kyoku_num % 4) + 1
    return f"{wind}{num}局" if honba == 0 else f"{wind}{num}局 {honba}本場"


def _format_end_status(klog: list, viewer_seat: int) -> str:
    res = klog[16] if len(klog) > 16 else []
    if not res:
        return ""
    kind = str(res[0])
    if kind == "和了" and len(res) >= 3:
        deltas = res[1]
        info = res[2]
        winner = info[0] if isinstance(info, list) and len(info) > 0 else -1
        loser = info[1] if isinstance(info, list) and len(info) > 1 else -1
        rel = {0: "自分", 1: "下家", 2: "対面", 3: "上家"}.get((winner - viewer_seat) % 4, "他家")
        way = "ツモ" if winner == loser else "ロン"
        pts = deltas[winner] if isinstance(deltas, list) and 0 <= winner < len(deltas) else 0
        return f"{rel} {way} {pts}"
    return kind


def _reconstruct_viewer_hand(
    klog: list, viewer_seat: int, target_turn: int, trigger_label: str
) -> list[str]:
    """Reconstruct viewer's concealed hand right before the decision using the
    single canonical MJAI event stream from `tenhou6_to_mjai_events`.

    This guarantees 100% consistency with mikiri's own state machine across
    normal draws, opponent discards, chi/pon post-meld discards, and
    ankan/kakan/daiminkan rinshan draws.
    """
    is_tsumo_trigger = "自摸" in trigger_label
    is_dahai_trigger = (not is_tsumo_trigger) and ("打" in trigger_label)
    is_meld_trigger = (not is_tsumo_trigger) and (not is_dahai_trigger)

    t_match = re.search(r"(赤?[1-9][mps]|[東南西北白發中])", trigger_label)
    trig_tile = t_match.group(1) if t_match else None
    trig_rel: int | None = None
    if is_dahai_trigger:
        if "下家" in trigger_label:
            trig_rel = 1
        elif "対面" in trigger_label:
            trig_rel = 2
        elif "上家" in trigger_label:
            trig_rel = 3

    events, metas = tenhou6_to_mjai_events({"log": [klog]}, viewer_seat=viewer_seat)

    hand: list[str] = []
    matched_hand: list[str] | None = None
    fallback_hand: list[str] | None = None

    for ev, meta in zip(events, metas):
        et = ev.get("type")
        if et == "start_kyoku":
            hand = [mjai_tile_to_ja(t) for t in ev["tehais"][viewer_seat]]
            continue

        ev_turn = meta.get("turn")
        ev_pai_ja = mjai_tile_to_ja(ev.get("pai"))

        if et == "tsumo" and ev.get("actor") == viewer_seat:
            if is_tsumo_trigger and ev_turn == target_turn:
                if trig_tile is None or ev_pai_ja == trig_tile:
                    matched_hand = list(hand)
                    break
                fallback_hand = list(hand)
            hand.append(ev_pai_ja)
        elif et == "dahai":
            if ev.get("actor") == viewer_seat:
                if ev_pai_ja in hand:
                    hand.remove(ev_pai_ja)
            elif is_dahai_trigger and ev_turn == target_turn:
                rel = (int(ev.get("actor", 0)) - viewer_seat) % 4
                if (trig_rel is None or rel == trig_rel) and (trig_tile is None or ev_pai_ja == trig_tile):
                    matched_hand = list(hand)
                    break
                if fallback_hand is None:
                    fallback_hand = list(hand)
        elif et in ("chi", "pon", "daiminkan") and ev.get("actor") == viewer_seat:
            for c in ev.get("consumed", []):
                p = mjai_tile_to_ja(c)
                if p in hand:
                    hand.remove(p)
            if is_meld_trigger and et in ("chi", "pon") and ev_turn == target_turn:
                if trig_tile is None or ev_pai_ja == trig_tile:
                    matched_hand = list(hand)
                    break
                fallback_hand = list(hand)
        elif et == "ankan" and ev.get("actor") == viewer_seat:
            for c in ev.get("consumed", []):
                p = mjai_tile_to_ja(c)
                if p in hand:
                    hand.remove(p)
        elif et == "kakan" and ev.get("actor") == viewer_seat:
            if ev_pai_ja in hand:
                hand.remove(ev_pai_ja)

    result = matched_hand if matched_hand is not None else (fallback_hand if fallback_hand is not None else hand)

    # Sort hand cleanly (m -> p -> s -> honors)
    suit_order = {"m": 0, "p": 1, "s": 2}
    honor_order = {"東": 0, "南": 1, "西": 2, "北": 3, "白": 4, "發": 5, "中": 6}

    def _tile_sort_key(t: str) -> tuple[int, int, int]:
        if t in honor_order:
            return (3, honor_order[t], 0)
        is_red = t.startswith("赤")
        core = t[1:] if is_red else t
        if len(core) == 2 and core[1] in suit_order and core[0].isdigit():
            return (suit_order[core[1]], int(core[0]), 1 if is_red else 0)
        return (9, 0, 0)

    result.sort(key=_tile_sort_key)
    return result


def build_miai_game_review(
    game_json_path: Path,
    html_path: Path,
    mikiri_result: dict[str, Any],
    mortal_review: Any | None = None,
) -> tuple[Any, dict[int, dict[str, Any]]]:
    """Convert mikiri_result into a GameReview (with MistakeEntry list) + per-entry extras.

    This allows reusing the existing table renderer, shanten/yaku analyzer,
    and Gemini coaching pipeline natively with Miai as the primary AI.
    """
    from .board_snapshot import reconstruct_snapshot_from_klog
    from .parser import CandidateAction, GameReview, MistakeEntry, dora_from_indicator, tenhou_code_to_ja

    game_data = json.loads(game_json_path.read_text(encoding="utf-8"))
    viewer_seat = int(mikiri_result.get("viewer_seat", 0))
    player_name = str(mikiri_result.get("player_name", os.environ.get("TARGET_PLAYER_NAME", "")))
    bot = str(mikiri_result.get("bot", "C"))
    east_only = bool(mikiri_result.get("east_only", True))
    ai_name = f"Miai {bot} ({'東風' if east_only else '半荘'})"

    klog_by_id: dict[str, list] = {}
    for klog in game_data.get("log", []):
        knum, khonba = klog[0][0], klog[0][1]
        klog_by_id[f"kyoku-{knum}-{khonba}"] = klog

    # Index Mortal mistakes for cross-checking (to tag 🔴 両AI共通NG on Miai cards)
    mortal_by_key: dict[tuple[str, int], list[Any]] = {}
    if mortal_review is not None:
        for mm in mortal_review.mistakes:
            mortal_by_key.setdefault((mm.kyoku_id, mm.turn_num), []).append(mm)

    mistakes: list[MistakeEntry] = []
    miai_extras: dict[int, dict[str, Any]] = {}
    entry_idx = 0

    for d in mikiri_result.get("decisions", []):
        if d.get("match"):
            continue
        pt_loss = float(d.get("pt_loss") or 0.0)
        if pt_loss <= 0.0:
            continue

        kyoku_id = str(d.get("kyoku_id", ""))
        klog = klog_by_id.get(kyoku_id)
        if not klog:
            continue

        kyoku_num = int(d.get("kyoku_num", 0))
        honba = int(d.get("honba", 0))
        turn_num = int(d.get("turn", 0))
        trigger_label = str(d.get("trigger_label", ""))

        snap = reconstruct_snapshot_from_klog(
            klog,
            player_seat=viewer_seat,
            target_turn=turn_num,
            trigger_label=trigger_label,
        )
        scores = list(klog[1])
        my_score = scores[viewer_seat]
        sorted_scores = sorted(scores, reverse=True)
        rank = sorted_scores.index(my_score) + 1
        top_diff = my_score - sorted_scores[0]
        last_diff = my_score - sorted_scores[-1]
        oya = kyoku_num % 4
        my_wind = ["東", "南", "西", "北"][(viewer_seat - oya) % 4]

        dora_inds = [tenhou_code_to_ja(c) for c in klog[2]]
        dora_tiles = [dora_from_indicator(c) for c in klog[2]]

        hand = _reconstruct_viewer_hand(klog, viewer_seat, turn_num, trigger_label)
        my_seat_state = next((s for s in snap.seats if s.seat == viewer_seat), None) if snap else None
        melds = [list(m.tiles) for m in my_seat_state.melds] if my_seat_state else []
        riichi_players: list[str] = []
        if snap:
            for s in snap.seats:
                if s.is_riichi:
                    riichi_players.append(s.rel_label)

        cands: list[CandidateAction] = []
        for o in (d.get("top_k") or [])[:5]:
            cands.append(
                CandidateAction(
                    action=str(o.get("action", "")),
                    ev=float(o["logit"]) if o.get("logit") is not None else None,
                    prob=float(o.get("prob", 0.0)) * 100.0,
                )
            )

        # Check if Mortal also flagged this exact turn with the same recommendation
        mortal_agreed = False
        mortal_qloss: float | None = None
        mortal_rec: str | None = None
        for mm in mortal_by_key.get((kyoku_id, turn_num), []):
            mm_ai_t = _classify_action_type_simple(mm.ai_action)
            mm_ai_tile = _extract_tile_simple(mm.ai_action)
            if mm_ai_t == d.get("top_type") and (
                mm_ai_tile == d.get("top_tile") if mm_ai_t in ("discard", "riichi") else True
            ):
                mortal_agreed = True
                mortal_qloss = mm.ev_loss
                mortal_rec = mm.ai_action
                break
            elif mortal_rec is None:
                mortal_qloss = mm.ev_loss
                mortal_rec = mm.ai_action

        # Danger notes for actual & recommended tiles
        td_map = d.get("tile_danger") or {}
        danger_notes: dict[str, str] = {}
        for t_ja in {str(d.get("actual_tile") or ""), str(d.get("top_tile") or "")}:
            if t_ja and t_ja in td_map:
                pcts = td_map[t_ja]
                parts = [f"{OPPONENT_LABELS_JA[i]}{pcts[i]:.1f}%" for i in range(3) if pcts[i] >= 0.5]
                if parts:
                    danger_notes[t_ja] = " / ".join(parts)

        m_entry = MistakeEntry(
            entry_index=entry_idx,
            kyoku_id=kyoku_id,
            kyoku_label=_format_kyoku_label(kyoku_num, honba),
            end_status=_format_end_status(klog, viewer_seat),
            turn_label=f"{turn_num}巡目",
            turn_num=turn_num,
            remaining_tiles=0,
            player_seat=viewer_seat,
            player_wind=my_wind,
            is_dealer=(viewer_seat == oya),
            scores=scores,
            player_rank=rank,
            score_diff_top=top_diff,
            score_diff_last=last_diff,
            dora_indicators=dora_inds,
            dora_tiles=dora_tiles,
            riichi_players=riichi_players,
            hand=hand,
            melds=melds,
            trigger_label=trigger_label,
            player_action=str(d.get("actual_action", "")),
            ai_action=str(d.get("top_action", "")),
            ai_name=ai_name,
            ev_label="pt",
            player_ev=round(-pt_loss, 4),
            ai_ev=0.0,
            ev_loss=pt_loss,
            candidates=cands,
            kyoku_log=klog,
        )
        mistakes.append(m_entry)
        miai_extras[entry_idx] = {
            "mortal_agreed": mortal_agreed,
            "mortal_qloss": mortal_qloss,
            "mortal_rec": mortal_rec,
            "top_prob": d.get("top_prob", 0.0),
            "actual_prob": d.get("actual_prob"),
            "top_k": d.get("top_k", [])[:5],
            "tile_danger": td_map,
            "danger_notes": danger_notes,
            "verdict": "both_agree_same" if mortal_agreed else "miai_only",
        }
        entry_idx += 1

    rule_disp = str((game_data.get("rule") or {}).get("disp") or ("東風" if east_only else "半荘"))
    review = GameReview(
        html_path=html_path,
        ai_name=ai_name,
        game_length="東風" if east_only else "半荘",
        player_id=viewer_seat,
        player_name=player_name,
        rating=f"{mikiri_result.get('match_rate', 0.0):.1f}%",
        rule=rule_disp,
        players=list(game_data.get("name") or []),
        total_entries=int(mikiri_result.get("total_decisions", 0)),
        mistakes=mistakes,
    )
    return review, miai_extras


def analyze_games_parallel(
    game_paths: list[Path],
    max_workers: int = 4,
    **kwargs: Any,
) -> dict[str, dict[str, Any]]:
    """Run analyze_game_with_mikiri across multiple games in parallel."""
    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(analyze_game_with_mikiri, p, **kwargs): p for p in game_paths}
        for fut in as_completed(futs):
            p = futs[fut]
            res = fut.result()
            results[p.stem] = res
    return results
