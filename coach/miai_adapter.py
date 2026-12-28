"""Adapters converting raw Miai (mikiri) results into GameReview / Mortal cross-check structures."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .mjai_converter import OPPONENT_LABELS_JA, _reconstruct_viewer_hand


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
