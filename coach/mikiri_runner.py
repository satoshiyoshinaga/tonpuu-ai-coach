"""Mikiri (Miai Riichi Mahjong) CLI runner and disk cache manager.

Delegates Tenhou/6 -> MJAI conversion to `coach.mjai_converter` and
GameReview/Mortal adaptation to `coach.miai_adapter`, re-exporting public
symbols for backwards compatibility.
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

from .miai_adapter import (
    _classify_action_type_simple,
    _extract_tile_simple,
    _format_end_status,
    _format_kyoku_label,
    _mortal_trigger_kind,
    build_miai_game_review,
    match_mikiri_for_mistake,
)
from .mjai_converter import (
    HONORS_JA,
    OPPONENT_LABELS_JA,
    PHYSICAL_TILES_JA,
    WINDS_JA,
    WINDS_MJAI,
    _actual_action_after,
    _parse_call_from_draw,
    _parse_self_kan_from_discard,
    _reconstruct_viewer_hand,
    _split_pairs,
    find_player_seat,
    mjai_tile_to_ja,
    t6_to_mjai,
    tenhou6_to_mjai_events,
)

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


__all__ = [
    "BOT_WEIGHTS_4P",
    "DATA_DIR",
    "DEFAULT_CACHE_DIR",
    "DEFAULT_MIKIRI_CLI",
    "DEFAULT_MODEL_PATH",
    "HONORS_JA",
    "MIKIRI_CACHE_VERSION",
    "OPPONENT_LABELS_JA",
    "PHYSICAL_TILES_JA",
    "PROJECT_ROOT",
    "WINDS_JA",
    "WINDS_MJAI",
    "_actual_action_after",
    "_classify_action_type_simple",
    "_extract_tile_danger_summary",
    "_extract_tile_simple",
    "_format_end_status",
    "_format_kyoku_label",
    "_mortal_trigger_kind",
    "_parse_call_from_draw",
    "_parse_self_kan_from_discard",
    "_reconstruct_viewer_hand",
    "_resolve_default_model_path",
    "_split_pairs",
    "analyze_game_with_mikiri",
    "analyze_games_parallel",
    "bot_pt_per_unit_4p",
    "build_miai_game_review",
    "find_player_seat",
    "format_mikiri_option_ja",
    "match_mikiri_for_mistake",
    "mjai_tile_to_ja",
    "resolve_default_cache_dir",
    "resolve_default_data_dir",
    "resolve_default_mikiri_cli",
    "resolve_default_model_path",
    "t6_to_mjai",
    "tenhou6_to_mjai_events",
]
