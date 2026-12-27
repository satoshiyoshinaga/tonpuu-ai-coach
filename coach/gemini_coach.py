"""Gemini API client and prompt builder for Mahjong coaching explanations."""
from __future__ import annotations

import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .board_snapshot import (
    compute_public_counts,
    format_board_context_for_prompt,
    reconstruct_snapshot_from_klog,
)
from .parser import GameReview, MistakeEntry
from .shanten import analyze_action_effect

DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
DEFAULT_FALLBACK_TIMEOUT = 45
RETRYABLE_HTTP_STATUSES = (429, 500, 502, 503, 504)
FALLBACK_HTTP_STATUSES = (404, 429, 500, 502, 503, 504)
API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

DEFAULT_S_THRESHOLD = 3.0
DEFAULT_A_THRESHOLD = 1.5
DEFAULT_MAX_MISTAKES = 8


@dataclass
class GameScorecard:
    rating_str: str
    rating_value: float | None
    grade: str  # "S", "A", "B", "C", "D", or "-"
    grade_label: str
    total_entries: int
    mistake_count: int
    match_count: int
    match_rate: float  # 0.0..100.0
    s_count: int
    a_count: int
    total_ev_loss: float
    avg_ev_loss: float
    s_threshold: float
    a_threshold: float
    ev_label: str


def classify_severity(
    ev_loss: float,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
) -> str:
    """Classify a mistake's severity into S (blunder), A (clear mistake), or B (minor)."""
    if ev_loss >= s_threshold:
        return "S"
    if ev_loss >= a_threshold:
        return "A"
    return "B"


def rating_to_grade(rating_value: float | None) -> tuple[str, str]:
    """Map Mortal Rating to a human-readable grade and short label."""
    if rating_value is None:
        return "-", "評価なし"
    if rating_value >= 96.0:
        return "S", "極めて高精度"
    if rating_value >= 94.0:
        return "A", "高水準"
    if rating_value >= 92.0:
        return "B", "標準〜良好"
    if rating_value >= 90.0:
        return "C", "課題あり"
    return "D", "要見直し"


def compute_game_scorecard(
    review: GameReview,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
) -> GameScorecard:
    """Compute overall game scorecard metrics from a parsed GameReview."""
    rating_value: float | None = None
    try:
        rating_value = float(str(review.rating).strip())
    except (ValueError, TypeError):
        rating_value = None

    grade, grade_label = rating_to_grade(rating_value)
    total_entries = max(review.total_entries, len(review.mistakes))
    mistake_count = len(review.mistakes)
    match_count = max(0, total_entries - mistake_count)
    match_rate = (match_count / total_entries * 100.0) if total_entries > 0 else 100.0

    s_count = sum(1 for m in review.mistakes if m.ev_loss >= s_threshold)
    a_count = sum(1 for m in review.mistakes if a_threshold <= m.ev_loss < s_threshold)
    total_ev_loss = sum(m.ev_loss for m in review.mistakes)
    avg_ev_loss = (total_ev_loss / total_entries) if total_entries > 0 else 0.0
    ev_label = review.mistakes[0].ev_label if review.mistakes else "Q"

    return GameScorecard(
        rating_str=review.rating,
        rating_value=rating_value,
        grade=grade,
        grade_label=grade_label,
        total_entries=total_entries,
        mistake_count=mistake_count,
        match_count=match_count,
        match_rate=match_rate,
        s_count=s_count,
        a_count=a_count,
        total_ev_loss=total_ev_loss,
        avg_ev_loss=avg_ev_loss,
        s_threshold=s_threshold,
        a_threshold=a_threshold,
        ev_label=ev_label,
    )


@dataclass
class MistakeAdvice:
    mistake_id: int  # 1..N (rank among top mistakes)
    entry_index: int  # MistakeEntry.entry_index
    headline: str
    why_ai_prefers: str
    why_player_loses: str
    takeaway: str


@dataclass
class CoachingResult:
    model: str
    overall_summary: str
    focus_themes: list[str]
    advices: list[MistakeAdvice]


def load_env_file(start_dir: Path | None = None) -> None:
    """Load KEY=VALUE pairs from nearest .env file without overriding existing env vars."""
    from . import load_dotenv_defaults

    load_dotenv_defaults(start_dir=start_dir)


def get_api_key() -> str:
    load_env_file()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY が設定されていません。.env に GEMINI_API_KEY=... を設定してください。"
        )
    return key


def select_top_mistakes(
    review: GameReview,
    top_n: int | None = None,
    min_loss: float = DEFAULT_A_THRESHOLD,
    max_mistakes: int = DEFAULT_MAX_MISTAKES,
    min_mistakes: int = 0,
) -> list[MistakeEntry]:
    """Select mistakes to coach, sorted descending by ev_loss.

    - If `top_n` is explicitly specified, returns the top `top_n` mistakes.
    - Otherwise (default), selects only mistakes with `ev_loss >= min_loss`
      (A-rank or S-rank) up to `max_mistakes`.
    """
    ranked = sorted(
        review.mistakes,
        key=lambda m: (m.ev_loss, m.turn_num),
        reverse=True,
    )
    if top_n is not None:
        return ranked[:top_n]

    if not ranked:
        return []

    # For non-Q metrics (e.g., akochan EV), keep a safe cap when scale differs
    ev_label = ranked[0].ev_label
    if ev_label != "Q":
        return ranked[: min(5, max_mistakes)]

    filtered = [m for m in ranked if m.ev_loss >= min_loss]
    if not filtered and min_mistakes > 0:
        return ranked[:min_mistakes]
    return filtered[:max_mistakes]


def _format_miai_block_for_prompt(miai_info: dict | None) -> str:
    if not miai_info:
        return ""
    # Mode A: Miai is primary AI; attach Mortal cross-check + Miai tile_danger
    if "mortal_agreed" in miai_info:
        lines: list[str] = []
        if miai_info.get("mortal_agreed"):
            ql = miai_info.get("mortal_qloss")
            ql_s = f"（Mortal Q損={ql:.2f}）" if ql is not None else ""
            lines.append(f"- 第2審判 Mortal の評価: 🔴 両AI完全一致（Mortal も同じ推奨手{ql_s}＝最優先の真の悪手）")
        elif miai_info.get("mortal_rec"):
            lines.append(f"- 第2審判 Mortal の評価: 参考（Mortal 推奨={miai_info['mortal_rec']}）")
        danger_notes = miai_info.get("danger_notes") or {}
        if danger_notes:
            d_parts = [f"`{t}`({desc})" for t, desc in danger_notes.items()]
            lines.append("- Miai推定 放銃危険度（他家別）: " + " / ".join(d_parts))
        return ("\n" + "\n".join(lines)) if lines else ""

    # Mode B: Mortal is primary AI; attach Miai secondary verdict
    verdict_label = {
        "both_agree_same": "🔴 両AI完全一致（Mortal・Miai ともに同じ推奨手＝最優先の真の悪手）",
        "both_reject_diff": "🟡 両AIとも実戦を否定（ただし Miai は別解を推奨）",
        "miai_supports_player": "🟢 Miai は実戦手を支持（AI間で見解が割れる局面）",
    }.get(miai_info.get("verdict", ""), "")
    bot_tag = f"Miai {miai_info.get('bot', 'C')} ({'東風' if miai_info.get('east_only', True) else '半荘'})"
    top_k = miai_info.get("top_k") or []
    top3_str = ", ".join(f"{o['action']}({o['prob']*100:.1f}%)" for o in top_k[:3])
    act_p = miai_info.get("actual_prob")
    act_p_str = f"{act_p*100:.1f}%" if act_p is not None else "0.0%"
    ev_loss = miai_info.get("ev_loss")
    ev_str = f" / EV差={ev_loss:.4f}" if ev_loss is not None else ""
    lines = [
        f"- 第2審判 {bot_tag} の評価: {verdict_label}",
        f"  - Miai上位候補: {top3_str}（実戦 `{miai_info.get('actual_action', '')}` の支持率: {act_p_str}{ev_str}）",
    ]
    danger_notes = miai_info.get("danger_notes") or {}
    if danger_notes:
        d_parts = [f"`{t}`({desc})" for t, desc in danger_notes.items()]
        lines.append(f"  - Miai推定 放銃危険度（他家別）: " + " / ".join(d_parts))
    return "\n" + "\n".join(lines)


def format_mistake_for_prompt(
    mistake_id: int,
    m: MistakeEntry,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_info: dict | None = None,
) -> str:
    hand_str = " ".join(m.hand)
    melds_str = (
        " / ".join("[" + " ".join(meld) + "]" for meld in m.melds)
        if m.melds
        else "門前"
    )
    dora_str = ", ".join(m.dora_tiles) if m.dora_tiles else "不明"
    riichi_str = ", ".join(m.riichi_players) if m.riichi_players else "なし"
    score_str = f"{m.scores[m.player_seat]:,}点 ({m.player_rank}着 / TOP差 {m.score_diff_top:+,} / ラス差 {m.score_diff_last:+,})"
    dealer_str = "親" if m.is_dealer else f"子({m.player_wind}家)"

    cand_lines = []
    for idx, c in enumerate(m.candidates[:4], start=1):
        parts = [f"{idx}. {c.action}"]
        if c.ev is not None:
            parts.append(f"{m.ev_label}={c.ev:+.4f}")
        if c.prob is not None:
            parts.append(f"P={c.prob:.1f}%")
        if c.deal_in_pct is not None:
            parts.append(f"放銃率={c.deal_in_pct:.2f}%")
        cand_lines.append("  " + " | ".join(parts))

    player_ev_str = f"{m.player_ev:+.4f}" if m.player_ev is not None else "N/A"
    ai_ev_str = f"{m.ai_ev:+.4f}" if m.ai_ev is not None else "N/A"

    snap = reconstruct_snapshot_from_klog(
        m.kyoku_log,
        player_seat=m.player_seat,
        target_turn=m.turn_num,
        trigger_label=m.trigger_label,
    )
    active_dora_indicators = snap.dora_indicators if (snap and snap.dora_indicators) else m.dora_indicators
    active_dora_tiles = snap.dora_tiles if (snap and snap.dora_tiles) else m.dora_tiles
    dora_str = ", ".join(active_dora_tiles) if active_dora_tiles else "不明"
    public_counts = compute_public_counts(snap)
    round_wind = next((w for w in ("東", "南", "西", "北") if w in m.kyoku_label), "東")

    # Hint discard tile when action is bare "立直"
    riichi_hint: str | None = None
    for cand_act in [m.ai_action] + [c.action for c in m.candidates[:4]]:
        if cand_act.startswith("打"):
            riichi_hint = cand_act.removeprefix("打").strip()
            break

    num_melds = len(m.melds)
    player_shape = analyze_action_effect(
        m.hand,
        num_melds,
        m.trigger_label,
        m.player_action,
        public_counts=public_counts,
        melds=m.melds,
        dora_tiles=active_dora_tiles,
        round_wind=round_wind,
        seat_wind=m.player_wind,
        riichi_discard_hint=riichi_hint,
    )
    ai_shape = analyze_action_effect(
        m.hand,
        num_melds,
        m.trigger_label,
        m.ai_action,
        public_counts=public_counts,
        melds=m.melds,
        dora_tiles=active_dora_tiles,
        round_wind=round_wind,
        seat_wind=m.player_wind,
        riichi_discard_hint=riichi_hint,
    )
    player_shape_line = f" → 実行後: {player_shape}" if player_shape else ""
    ai_shape_line = f" → 実行後: {ai_shape}" if ai_shape else ""

    sev = classify_severity(m.ev_loss, s_threshold=s_threshold, a_threshold=a_threshold)
    sev_desc = {
        "S": "S級（致命傷・大悪手）",
        "A": "A級（明確な悪手）",
        "B": "B級（軽微な誤差・参考）",
    }[sev]

    cand_action_names = [m.player_action, m.ai_action] + [c.action for c in m.candidates[:4]]
    board_lines = format_board_context_for_prompt(
        snap=snap,
        concealed_hand=m.hand,
        dora_tiles=active_dora_tiles,
        candidate_actions=cand_action_names,
        trigger_label=m.trigger_label,
        kyoku_label=m.kyoku_label,
    )
    if board_lines:
        dora_riichi_line = f"- ドラ: {dora_str}（ドラ表: {', '.join(active_dora_indicators)}）"
        board_block = "\n" + "\n".join(board_lines)
    else:
        dora_riichi_line = f"- ドラ: {dora_str}（ドラ表: {', '.join(active_dora_indicators)}） / 局内リーチ: {riichi_str}"
        board_block = ""

    miai_block = _format_miai_block_for_prompt(miai_info)

    return (
        f"### 局面 #{mistake_id} 【重要度: {sev_desc}】\n"
        f"- 局・巡目: {m.kyoku_label} {m.turn_label}（局結果: {m.end_status}）\n"
        f"- 自家状況: {dealer_str} / {score_str}\n"
        f"{dora_riichi_line}{board_block}\n"
        f"- 手牌: {hand_str}（副露: {melds_str}）\n"
        f"- 対象牌: {m.trigger_label}\n"
        f"- プレイヤーの選択: **{m.player_action}** ({m.ev_label}={player_ev_str}){player_shape_line}\n"
        f"- {m.ai_name} の最善: **{m.ai_action}** ({m.ev_label}={ai_ev_str} / 損失={m.ev_loss:.4f}){ai_shape_line}\n"
        f"- AI評価上位候補:\n" + "\n".join(cand_lines)
        + miai_block
    )


def build_prompt(
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_by_entry: dict[int, dict] | None = None,
    miai_game_summary: dict | None = None,
) -> str:
    scorecard = compute_game_scorecard(
        review, s_threshold=s_threshold, a_threshold=a_threshold
    )
    miai_map = miai_by_entry or {}
    blocks = [
        format_mistake_for_prompt(
            i,
            m,
            s_threshold=s_threshold,
            a_threshold=a_threshold,
            miai_info=miai_map.get(m.entry_index),
        )
        for i, m in enumerate(top_mistakes, start=1)
    ]
    miai_score_line = ""
    if miai_game_summary:
        miai_score_line = (
            f"\n- 第2審判 Miai {miai_game_summary.get('bot', 'C')}（東風）クロスチェック: "
            f"一致率 `{miai_game_summary.get('match_rate', 0.0):.1f}%` "
            f"（{miai_game_summary.get('matched_decisions', 0)}/{miai_game_summary.get('total_decisions', 0)}判断） / "
            f"重要エラーうち 🔴両AI完全一致 `{miai_game_summary.get('both_agree_same', 0)}件`・"
            f"🟡両AI別案 `{miai_game_summary.get('both_reject_diff', 0)}件`・"
            f"🟢Miai実戦支持 `{miai_game_summary.get('miai_supports_player', 0)}件`"
        )
    return f"""あなたは雀魂（玉の間・東風戦）に精通した上級者向けの実戦派麻雀コーチです。
対象プレイヤー（{review.player_name}）は玉の間で打つ中上級者であり、基本的な牌効率・役・押し引きのセオリーはすでに理解しています。
麻雀AI（{review.ai_name}）が算出した牌譜検討結果と盤面データをもとに、「中上級者が読んでも腑に落ちる核心的な差分」を日本語で解説してください。

## 前提ルール・厳守事項
- ルール: {review.rule}（{review.game_length}戦 / 赤ドラ各1枚あり）
- 雀魂の玉の間・東風戦は全4局の短期決戦かつ4着（ラス）のペナルティが大きいため、局進行・全員の点棒状況・順位（ラス回避・トップ維持・オーラス条件）を踏まえて解説すること。
- この対局の総合スコア: AI Rating `{scorecard.rating_str}`（ランク {scorecard.grade}・{scorecard.grade_label}） / 一致率 `{scorecard.match_rate:.1f}%`（{scorecard.match_count}/{scorecard.total_entries}判断） / S級エラー `{scorecard.s_count}件`・A級エラー `{scorecard.a_count}件` / 1打平均損失 `{scorecard.avg_ev_loss:.3f}`{miai_score_line}
- **総評の書き方**: S級エラー（致命傷）や「🔴 両AI完全一致（真の悪手）」がある場合はそれを最優先で触れ、S級が0件の場合は大きな致命傷がなかった点も適切に評価すること。
- **第2審判 Miai（東風）の扱い（重要）**:
  - 「🔴 両AI完全一致」の局面は、独立系2つのAIが同じ改善案を示しているため最優先で直すべき明確なエラーとして解説すること。
  - 「🟢 Miai は実戦手を支持（AI割れ）」の局面では、プレイヤーを一方的に否定せず、「Mortal はこう見る一方、東風対応の Miai は実戦手を支持しており見解が割れる局面である」と両AIの観点の違い（例：東風オーラスの守備重視 vs アガリ速度重視など）をフェアに説明すること。
  - 「Miai推定 放銃危険度（他家別）」が併記されている場合、押し引き判断の具体的根拠として活用すること。
- **中上級者向けの解説スタイル（重要）**:
  - 「東風戦は速度が大事」「向聴数を落とすな」「受け入れを最大に」のような**初心者向けの一般論テンプレや、受け入れ枚数の単なる棒読みを禁止**する。
  - プレイヤーがその打牌を選びたくなる自然な意図（例：2枚切れ対子落とし、安牌残し、満貫確定の即リー、鳴きへの警戒など）を念頭に置いたうえで、**他家の進行・河（手出し/ツモ切り・副露・染め気配）・点棒状況・風牌の役割（絞り含む）・役の有無・ドラ・実残り枚数**から「それでもAIが別解を推す決定的な差分」に絞って書くこと。
- **計算済みファクトの厳守**: 各局面に付記された「実行後: ◯向聴（実残り受け入れ / 待ち / 役・ドラ）」「各家の進行・河」「風牌の役割」「ドラ場況」「候補打牌の安全度・場況」はプログラムで厳密計算した結果です。
  - 1向聴を「テンパイ」と言い換えないこと。
  - 「ダマ: 役なし(出アガリ不可・ツモのみ)」と付記されたテンパイを、ダマでアガれる前提で解説しないこと（役なしダマをAIが選ぶ場合は、良形・役あり手替わりや押し引き・降り余地・トップ目維持などの観点で説明すること）。
  - 「風牌の役割」欄を必ず確認し、**自分にはオタ風の牌を「自分の役牌・打点アップ」と誤認しないこと**。逆に、副露中・立直中の他家の自風は「絞り対象・鳴かせると危険な牌」として評価すること。
  - **手牌の面子分解（例：234・456・666…）を自力で暗算して書かないこと**（牌枚数の矛盾が起きやすいため、待ち牌・残り枚数・役は計算済みファクトをそのまま引用する）。
  - ドラがすでに3〜4枚見えているのにドラ引きを過大評価しないこと。枯れ牌（残り0枚）を生きている前提で語らないこと。
- **麻雀用語の正確さ**: 字牌（東・南・西・北・白・發・中）に対して「無筋」「筋」という表現は誤りなので使わず、「生牌・危険な字牌」「放銃リスクがある字牌」などと正確に表現すること。また、他家リーチが「なし」の局面では「無筋」と表現せず、「危険な中張牌」「放銃リスクの高い牌」などと表現すること。筋に言及する際は計算済みの根拠牌（例：`6s通り`）に忠実に書くこと。
- **データへの忠実さ**: 手牌・河・候補に存在しない牌を勝手に捏造せず、`放銃率=0.00%` の牌は現物・完全安牌として扱うこと。
- 必ず指定の JSON スキーマのみで出力すること。

## 解説対象（重要エラー {len(top_mistakes)}件 / S級≥{s_threshold:.1f}, A級≥{a_threshold:.1f}）

{chr(10).join(blocks)}
"""


RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "overall_summary": {
            "type": "STRING",
            "description": "1戦全体の総評（2〜3文）。良かった傾向や課題の共通点を簡潔に。",
        },
        "focus_themes": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "次回対局で意識したい改善テーマ（1〜2個、各1文）。",
        },
        "mistakes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": {"type": "INTEGER", "description": "局面番号（1..N）"},
                    "headline": {
                        "type": "STRING",
                        "description": "この局面の学びを一言で表す見出し（25〜40文字程度）",
                    },
                    "why_ai_prefers": {
                        "type": "STRING",
                        "description": "AI推奨打牌の理由（2〜3文。手牌構成・受け入れ・打点・守備・東風戦の点棒状況から説明）",
                    },
                    "why_player_loses": {
                        "type": "STRING",
                        "description": "プレイヤーの選択が損になる理由（1〜2文）",
                    },
                    "takeaway": {
                        "type": "STRING",
                        "description": "次回から使える実践的な判断ルール（1文）",
                    },
                },
                "required": [
                    "id",
                    "headline",
                    "why_ai_prefers",
                    "why_player_loses",
                    "takeaway",
                ],
            },
        },
    },
    "required": ["overall_summary", "focus_themes", "mistakes"],
}


def _build_ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def resolve_model_chain(
    model: str | None = None,
    fallback_models: Sequence[str] | None = None,
) -> list[str]:
    """Build an ordered, deduplicated list of Gemini models to try."""
    primary = (model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL).strip()
    if fallback_models is not None:
        raw_fallbacks = [m.strip() for m in fallback_models if str(m).strip()]
    else:
        env_fallbacks = os.environ.get("GEMINI_FALLBACK_MODELS")
        if env_fallbacks is not None:
            raw_fallbacks = [m.strip() for m in env_fallbacks.split(",") if m.strip()]
        else:
            raw_fallbacks = list(DEFAULT_FALLBACK_MODELS)

    chain: list[str] = []
    for m in [primary, *raw_fallbacks]:
        if m and m not in chain:
            chain.append(m)
    return chain


def call_gemini_generate_content(
    payload: dict,
    *,
    api_key: str | None = None,
    model: str | None = None,
    fallback_models: Sequence[str] | None = None,
    timeout: int = 180,
    fallback_timeout: int = DEFAULT_FALLBACK_TIMEOUT,
    max_retries: int = 2,
) -> tuple[dict, str]:
    """Call Gemini generateContent with fast model fallback on 5xx/429/404 errors.

    When fallback models remain, transient HTTP/network errors switch immediately
    to the next model without waiting, and per-request timeout is capped at
    `fallback_timeout` to avoid hanging on overloaded primary models. Only the
    final model in the chain uses full `timeout` and performs short retries.
    """
    resolved_key = api_key or get_api_key()
    models = resolve_model_chain(model=model, fallback_models=fallback_models)
    data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    last_exc: Exception | None = None
    for idx, current_model in enumerate(models):
        has_fallback = idx < len(models) - 1
        model_retries = 0 if has_fallback else max_retries
        req_timeout = min(timeout, fallback_timeout) if has_fallback else timeout
        url = f"{API_BASE}/{current_model}:generateContent"

        for attempt in range(model_retries + 1):
            req = urllib.request.Request(
                url,
                data=data_bytes,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "x-goog-api-key": resolved_key,
                },
            )
            try:
                with urllib.request.urlopen(
                    req, timeout=req_timeout, context=_build_ssl_context()
                ) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                    return raw, current_model
            except urllib.error.HTTPError as exc:
                try:
                    body = exc.read().decode("utf-8", errors="replace")
                finally:
                    exc.close()
                last_exc = RuntimeError(
                    f"Gemini API HTTP {exc.code} エラー ({current_model}): {body[:500]}"
                )
                if exc.code in FALLBACK_HTTP_STATUSES and has_fallback:
                    print(
                        f"[coach] Gemini HTTP {exc.code} on {current_model}, falling back immediately to {models[idx + 1]}...",
                        flush=True,
                    )
                    break
                if exc.code in RETRYABLE_HTTP_STATUSES and attempt < model_retries:
                    wait_s = 2 * (attempt + 1)
                    print(
                        f"[coach] Gemini HTTP {exc.code} on {current_model}, retrying in {wait_s}s ({attempt + 1}/{model_retries})...",
                        flush=True,
                    )
                    time.sleep(wait_s)
                    continue
                raise last_exc from exc
            except (TimeoutError, socket.timeout, urllib.error.URLError) as exc:
                last_exc = RuntimeError(
                    f"Gemini API タイムアウト/通信エラー ({current_model}): {exc}"
                )
                if has_fallback:
                    print(
                        f"[coach] Gemini timeout/network error on {current_model} ({exc}), falling back immediately to {models[idx + 1]}...",
                        flush=True,
                    )
                    break
                if attempt < model_retries:
                    wait_s = 2 * (attempt + 1)
                    print(
                        f"[coach] Gemini timeout/network error on {current_model} ({exc}), retrying in {wait_s}s ({attempt + 1}/{model_retries})...",
                        flush=True,
                    )
                    time.sleep(wait_s)
                    continue
                raise last_exc from exc

    raise RuntimeError(f"Gemini API 呼び出しに失敗しました: {last_exc}")


def generate_coaching(
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    model: str | None = None,
    fallback_models: Sequence[str] | None = None,
    timeout: int = 180,
    max_retries: int = 2,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_by_entry: dict[int, dict] | None = None,
    miai_game_summary: dict | None = None,
) -> CoachingResult:
    """Call Gemini API to generate structured Japanese coaching for the selected mistakes."""
    prompt = build_prompt(
        review,
        top_mistakes,
        s_threshold=s_threshold,
        a_threshold=a_threshold,
        miai_by_entry=miai_by_entry,
        miai_game_summary=miai_game_summary,
    )

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }

    raw, used_model = call_gemini_generate_content(
        payload,
        model=model,
        fallback_models=fallback_models,
        timeout=timeout,
        max_retries=max_retries,
    )

    try:
        text = raw["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
    except Exception as exc:
        raise RuntimeError(f"Gemini 応答の JSON パースに失敗しました: {raw}") from exc

    id_to_entry = {i: m for i, m in enumerate(top_mistakes, start=1)}
    advices: list[MistakeAdvice] = []
    for item in parsed.get("mistakes", []):
        mid = int(item.get("id", 0))
        if mid not in id_to_entry:
            continue
        advices.append(
            MistakeAdvice(
                mistake_id=mid,
                entry_index=id_to_entry[mid].entry_index,
                headline=str(item.get("headline", "")).strip(),
                why_ai_prefers=str(item.get("why_ai_prefers", "")).strip(),
                why_player_loses=str(item.get("why_player_loses", "")).strip(),
                takeaway=str(item.get("takeaway", "")).strip(),
            )
        )

    advices.sort(key=lambda a: a.mistake_id)
    return CoachingResult(
        model=used_model,
        overall_summary=str(parsed.get("overall_summary", "")).strip(),
        focus_themes=[str(t).strip() for t in parsed.get("focus_themes", []) if str(t).strip()],
        advices=advices,
    )
