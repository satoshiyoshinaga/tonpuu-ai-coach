"""Renderers for Gemini coaching: Markdown summary + idempotent HTML report injection."""
from __future__ import annotations

import html
import re
from pathlib import Path

from .board_snapshot import reconstruct_snapshot_from_klog
from .gemini_coach import (
    DEFAULT_A_THRESHOLD,
    DEFAULT_S_THRESHOLD,
    CoachingResult,
    GameScorecard,
    MistakeAdvice,
    classify_severity,
    compute_game_scorecard,
)
from .parser import GameReview, MistakeEntry
from .table_renderer import TABLE_CSS, render_table_and_hand_html

STYLE_START = "<!-- GEMINI_COACH_STYLE_START -->"
STYLE_END = "<!-- GEMINI_COACH_STYLE_END -->"
SUMMARY_START = "<!-- GEMINI_COACH_SUMMARY_START -->"
SUMMARY_END = "<!-- GEMINI_COACH_SUMMARY_END -->"
ENTRY_START = "<!-- GEMINI_COACH_ENTRY_START -->"
ENTRY_END = "<!-- GEMINI_COACH_ENTRY_END -->"

COACH_CSS = f"""{STYLE_START}<style>
.gemini-coach-card {{
  margin: 16px 0 24px 0;
  padding: 18px 20px;
  border: 2px solid #3b82f6;
  border-radius: 12px;
  background: #f8fbff;
  color: #1e293b;
  font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", "Noto Sans JP", sans-serif;
  line-height: 1.65;
}}
.gemini-coach-card h2 {{
  margin: 0 0 10px 0;
  font-size: 1.15rem;
  color: #1d4ed8;
}}
.gc-scorecard {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin: 0 0 14px 0;
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
}}
.gc-grade-box {{
  display: flex;
  align-items: center;
  gap: 12px;
  padding-right: 16px;
  border-right: 1px solid #e2e8f0;
}}
.gc-grade-badge {{
  width: 52px;
  height: 52px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 1.7rem;
  font-weight: 800;
  color: #ffffff;
  flex-shrink: 0;
}}
.gc-grade-S {{ background: linear-gradient(135deg, #2563eb, #7c3aed); }}
.gc-grade-A {{ background: linear-gradient(135deg, #059669, #10b981); }}
.gc-grade-B {{ background: linear-gradient(135deg, #0284c7, #38bdf8); }}
.gc-grade-C {{ background: linear-gradient(135deg, #d97706, #f59e0b); }}
.gc-grade-D {{ background: linear-gradient(135deg, #dc2626, #ef4444); }}
.gc-grade-- {{ background: #64748b; }}
.gc-rating-main {{
  display: flex;
  flex-direction: column;
  line-height: 1.25;
}}
.gc-rating-num {{
  font-size: 1.55rem;
  font-weight: 800;
  color: #0f172a;
}}
.gc-rating-num small {{
  font-size: 0.85rem;
  font-weight: 600;
  color: #64748b;
}}
.gc-rating-label {{
  font-size: 0.82rem;
  color: #475569;
  font-weight: 600;
}}
.gc-metrics {{
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  flex: 1;
}}
.gc-metric {{
  padding: 6px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  min-width: 118px;
}}
.gc-metric-label {{
  font-size: 0.74rem;
  color: #64748b;
  display: block;
}}
.gc-metric-val {{
  font-size: 0.98rem;
  font-weight: 700;
  color: #0f172a;
}}
.gc-metric-s-hit {{
  background: #fef2f2;
  border-color: #fca5a5;
}}
.gc-metric-s-hit .gc-metric-val {{
  color: #b91c1c;
}}
.gc-metric-s-zero {{
  background: #f0fdf4;
  border-color: #86efac;
}}
.gc-metric-s-zero .gc-metric-val {{
  color: #15803d;
}}
.gemini-coach-meta {{
  font-size: 0.82rem;
  color: #64748b;
  margin-bottom: 10px;
}}
.gemini-coach-themes {{
  margin: 8px 0 12px 0;
  padding: 10px 14px;
  background: #eff6ff;
  border-left: 4px solid #2563eb;
  border-radius: 4px;
}}
.gemini-coach-themes ul {{
  margin: 4px 0 0 18px;
  padding: 0;
}}
.gemini-coach-list {{
  margin: 12px 0 0 0;
  padding: 0;
  list-style: none;
}}
.gemini-coach-list li {{
  margin: 8px 0;
  padding: 10px 14px;
  background: #ffffff;
  border: 1px solid #dbeafe;
  border-radius: 8px;
}}
.gemini-coach-list li.gc-item-S {{
  background: #fef2f2;
  border: 2px solid #dc2626;
  box-shadow: 0 2px 6px rgba(220, 38, 38, 0.12);
}}
.gemini-coach-list li.gc-item-A {{
  background: #fffbeb;
  border: 1px solid #fcd34d;
  border-left: 4px solid #d97706;
}}
.gc-sev-badge {{
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 800;
  margin-right: 6px;
  vertical-align: middle;
}}
.gc-sev-S {{
  background: #dc2626;
  color: #ffffff;
}}
.gc-sev-A {{
  background: #d97706;
  color: #ffffff;
}}
.gc-sev-B {{
  background: #64748b;
  color: #ffffff;
}}
.gemini-coach-inline {{
  margin: 12px 0 6px 0;
  padding: 12px 14px;
  background: #f0f9ff;
  border-left: 4px solid #0284c7;
  border-radius: 6px;
  color: #0f172a;
  font-size: 0.94rem;
  line-height: 1.6;
}}
.gemini-coach-inline.gc-inline-S {{
  background: #fef2f2;
  border: 2px solid #dc2626;
  border-left-width: 6px;
}}
.gemini-coach-inline.gc-inline-A {{
  background: #fffbeb;
  border-left: 4px solid #d97706;
}}
.gemini-coach-inline .gc-title {{
  font-weight: 700;
  color: #0369a1;
  margin-bottom: 6px;
}}
.gemini-coach-inline.gc-inline-S .gc-title {{
  color: #b91c1c;
}}
.gemini-coach-inline.gc-inline-A .gc-title {{
  color: #b45309;
}}
.gemini-coach-inline .gc-takeaway {{
  margin-top: 6px;
  padding: 6px 10px;
  background: #e0f2fe;
  border-radius: 4px;
  font-weight: 600;
}}
.gemini-coach-inline.gc-inline-S .gc-takeaway {{
  background: #fee2e2;
}}
.gemini-coach-inline.gc-inline-A .gc-takeaway {{
  background: #fef3c7;
}}
.gc-mistake-body {{
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 14px;
  margin-top: 8px;
}}
.gc-mistake-board {{
  flex: 0 0 auto;
  max-width: 100%;
}}
.gc-mistake-text {{
  flex: 1 1 280px;
  min-width: 240px;
  font-size: 0.92rem;
  line-height: 1.65;
}}
.gc-summary-advice {{
  margin-top: 0;
  font-size: 0.92rem;
  line-height: 1.65;
}}
.gc-summary-takeaway {{
  margin-top: 8px;
  padding: 7px 11px;
  background: rgba(59, 130, 246, 0.1);
  border-radius: 6px;
  font-weight: 600;
  font-size: 0.9rem;
}}
.gc-item-S .gc-summary-takeaway {{
  background: #fee2e2;
}}
.gc-item-A .gc-summary-takeaway {{
  background: #fef3c7;
}}
.gc-no-major {{
  margin: 10px 0 0 0;
  padding: 12px 14px;
  background: #f0fdf4;
  border: 1px solid #86efac;
  border-radius: 8px;
  color: #166534;
  font-weight: 700;
}}
.gc-miai-badge {{
  display: inline-block;
  margin-left: 6px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 700;
  vertical-align: middle;
}}
.gc-miai-agree {{
  background: #991b1b;
  color: #ffffff;
}}
.gc-miai-diff {{
  background: #fef3c7;
  color: #92400e;
  border: 1px solid #f59e0b;
}}
.gc-miai-support {{
  background: #dcfce7;
  color: #166534;
  border: 1px solid #4ade80;
}}
.gc-miai-bar {{
  margin: 6px 0 8px 0;
  padding: 6px 10px;
  border-radius: 6px;
  background: #f1f5f9;
  border-left: 3px solid #64748b;
  font-size: 0.84rem;
  color: #334155;
}}
.gc-miai-bar-agree {{
  background: #fef2f2;
  border-left-color: #dc2626;
}}
.gc-miai-bar-support {{
  background: #f0fdf4;
  border-left-color: #16a34a;
}}
.gc-ai-tabs {{
  display: inline-flex;
  gap: 6px;
  padding: 4px;
  margin: 0 0 14px 0;
  background: #e2e8f0;
  border-radius: 10px;
}}
.gc-ai-tab {{
  border: none;
  background: transparent;
  color: #475569;
  font-size: 0.9rem;
  font-weight: 700;
  padding: 7px 14px;
  border-radius: 7px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}}
.gc-ai-tab:hover {{
  color: #0f172a;
}}
.gc-ai-tab-active {{
  background: #ffffff;
  color: #1d4ed8;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.12);
}}
.gc-ai-panel {{
  display: none;
}}
.gc-ai-panel-active {{
  display: block;
}}
.gc-danger-chip {{
  display: inline-block;
  margin: 4px 0 6px 0;
  padding: 3px 9px;
  border-radius: 6px;
  background: #fff7ed;
  border: 1px solid #fdba74;
  color: #9a3412;
  font-size: 0.82rem;
  font-weight: 600;
}}
.gc-cand-mini {{
  margin: 4px 0 8px 0;
  font-size: 0.84rem;
  color: #475569;
}}
{TABLE_CSS}
</style>{STYLE_END}"""


def _severity_label_md(sev: str) -> str:
    return {
        "S": "🔴 S級エラー",
        "A": "🟠 A級エラー",
        "B": "⚪️ B級（参考）",
    }.get(sev, sev)


def _severity_badge_html(sev: str) -> str:
    text = {
        "S": "🔴 S級",
        "A": "🟠 A級",
        "B": "B級",
    }.get(sev, sev)
    return f'<span class="gc-sev-badge gc-sev-{html.escape(sev)}">{html.escape(text)}</span>'


def _miai_badge_md(miai_info: dict | None) -> str:
    if not miai_info:
        return ""
    v = miai_info.get("verdict")
    if v == "both_agree_same":
        return " / 🔴 両AI共通NG"
    if v == "both_reject_diff":
        return f" / 🟡 両AI別案(Miai:{miai_info.get('top_action', '')})"
    if v == "miai_supports_player":
        ap = miai_info.get("actual_prob")
        pct = f"{ap*100:.0f}%" if ap is not None else ""
        return f" / 🟢 Miai実戦支持({pct})"
    return ""


def _miai_badge_html(miai_info: dict | None) -> str:
    if not miai_info:
        return ""
    v = miai_info.get("verdict")
    if v == "both_agree_same":
        return '<span class="gc-miai-badge gc-miai-agree">🔴 両AI共通NG</span>'
    if v == "both_reject_diff":
        top_a = html.escape(str(miai_info.get("top_action", "")))
        return f'<span class="gc-miai-badge gc-miai-diff">🟡 両AI別案 (Miai: {top_a})</span>'
    if v == "miai_supports_player":
        ap = miai_info.get("actual_prob")
        pct = f" {ap*100:.0f}%" if ap is not None else ""
        return f'<span class="gc-miai-badge gc-miai-support">🟢 Miai実戦支持{html.escape(pct)}</span>'
    return ""


def _miai_detail_text(miai_info: dict | None) -> str:
    if not miai_info:
        return ""
    bot_tag = f"Miai {miai_info.get('bot', 'C')}({'東風' if miai_info.get('east_only', True) else '半荘'})"
    top_k = miai_info.get("top_k") or []
    top_str = " / ".join(f"{o['action']} {o['prob']*100:.1f}%" for o in top_k[:3])
    ap = miai_info.get("actual_prob")
    ap_str = f"{ap*100:.1f}%" if ap is not None else "0.0%"
    ev = miai_info.get("ev_loss")
    ev_str = f" / EV差 {ev:.4f}" if ev is not None else ""
    parts = [f"{bot_tag}: {top_str}（実戦支持 {ap_str}{ev_str}）"]
    dnotes = miai_info.get("danger_notes") or {}
    if dnotes:
        d_str = " / ".join(f"{t}[{desc}]" for t, desc in dnotes.items())
        parts.append(f"放銃危険度: {d_str}")
    return " ｜ ".join(parts)


def _miai_bar_html(miai_info: dict | None) -> str:
    if not miai_info:
        return ""
    v = miai_info.get("verdict")
    cls = "gc-miai-bar"
    if v == "both_agree_same":
        cls += " gc-miai-bar-agree"
    elif v == "miai_supports_player":
        cls += " gc-miai-bar-support"
    return f'<div class="{cls}">🤖 {html.escape(_miai_detail_text(miai_info))}</div>'


def render_markdown(
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    result: CoachingResult,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_by_entry: dict[int, dict] | None = None,
    miai_game_summary: dict | None = None,
) -> str:
    """Render a clean Markdown coaching summary."""
    sc = compute_game_scorecard(
        review, s_threshold=s_threshold, a_threshold=a_threshold
    )
    rating_disp = f"{sc.rating_value:.2f} / 100" if sc.rating_value is not None else sc.rating_str
    s_status = f"🔴 S級 {sc.s_count}件" if sc.s_count > 0 else "✅ S級なし"

    lines: list[str] = [
        f"# 🎓 Gemini 麻雀コーチ振り返りレポート（{review.html_path.stem}）",
        "",
        "## 総合スコアカード",
        f"- **総合評価**: **ランク {sc.grade}（{sc.grade_label}）** — {review.ai_name} Rating **`{rating_disp}`**",
        f"- **一致率**: `{sc.match_rate:.1f}%`（`{sc.match_count}` / `{sc.total_entries}` 判断）",
        f"- **重要エラー**: {s_status} / 🟠 A級 `{sc.a_count}件`（基準: S≥`{s_threshold:.1f}`, A≥`{a_threshold:.1f}`）",
        f"- **1打あたり平均損失**: `{sc.avg_ev_loss:.3f}`（総損失 `{sc.total_ev_loss:.2f}` {sc.ev_label}）",
        f"- **プレイヤー / ルール**: {review.player_name}（{review.rule}） / 解説モデル: `{result.model}`",
    ]
    if miai_game_summary:
        lines.append(
            f"- **第2審判 Miai {miai_game_summary.get('bot', 'C')}（東風）**: "
            f"一致率 `{miai_game_summary.get('match_rate', 0.0):.1f}%` "
            f"（`{miai_game_summary.get('matched_decisions', 0)}` / `{miai_game_summary.get('total_decisions', 0)}` 判断） / "
            f"🔴両AI共通NG `{miai_game_summary.get('both_agree_same', 0)}件`・"
            f"🟡両AI別案 `{miai_game_summary.get('both_reject_diff', 0)}件`・"
            f"🟢Miai実戦支持 `{miai_game_summary.get('miai_supports_player', 0)}件`"
        )
    lines.extend([
        "",
        "## 1戦の総評",
        result.overall_summary,
        "",
    ])
    if result.focus_themes:
        lines.append("### 次回意識したいテーマ")
        for theme in result.focus_themes:
            lines.append(f"- {theme}")
        lines.append("")

    lines.append(f"## 重要エラー解説（{len(top_mistakes)}件）")
    lines.append("")

    miai_map = miai_by_entry or {}
    advice_by_idx = {a.entry_index: a for a in result.advices}
    for rank_i, m in enumerate(top_mistakes, start=1):
        adv = advice_by_idx.get(m.entry_index)
        mi = miai_map.get(m.entry_index)
        sev = classify_severity(m.ev_loss, s_threshold=s_threshold, a_threshold=a_threshold)
        headline = adv.headline if adv else f"{m.player_action} vs {m.ai_action}"
        hand_str = " ".join(m.hand)
        melds_str = (
            " / ".join("[" + " ".join(x) + "]" for x in m.melds) if m.melds else "門前"
        )
        snap = reconstruct_snapshot_from_klog(
            m.kyoku_log,
            player_seat=m.player_seat,
            target_turn=m.turn_num,
            trigger_label=m.trigger_label,
        )
        active_dora = snap.dora_tiles if (snap and snap.dora_tiles) else m.dora_tiles
        dora_str = ", ".join(active_dora) if active_dora else "?"

        lines.extend(
            [
                f"### #{rank_i} [{_severity_label_md(sev)}{_miai_badge_md(mi)}] {m.kyoku_label} {m.turn_label} — {headline}",
                f"- **状況**: {m.player_rank}着 {m.scores[m.player_seat]:,}点（TOP差 {m.score_diff_top:+,} / ラス差 {m.score_diff_last:+,}） / ドラ: `{dora_str}` / 局結果: {m.end_status}",
                f"- **手牌**: `{hand_str}`（{melds_str} / {m.trigger_label}）",
                f"- **選択比較**: プレイヤー **`{m.player_action}`** vs {m.ai_name} **`{m.ai_action}`**（{m.ev_label} 損失: **`{m.ev_loss:.4f}`**）",
            ]
        )
        if mi:
            lines.append(f"- **Miai 評価**: {_miai_detail_text(mi)}")
        lines.append("")
        if adv:
            lines.extend(
                [
                    f"**AI が `{m.ai_action}` を推す理由**  ",
                    adv.why_ai_prefers,
                    "",
                    f"**`{m.player_action}` が損になる理由**  ",
                    adv.why_player_loses,
                    "",
                    f"> 💡 **次回からのルール**: {adv.takeaway}",
                    "",
                ]
            )

    return "\n".join(lines).rstrip() + "\n"


def _strip_existing_coach_blocks(html_text: str) -> str:
    for start, end in [
        (STYLE_START, STYLE_END),
        (SUMMARY_START, SUMMARY_END),
        (ENTRY_START, ENTRY_END),
    ]:
        html_text = re.sub(
            re.escape(start) + r".*?" + re.escape(end),
            "",
            html_text,
            flags=re.S,
        )
    return html_text


def _build_scorecard_html(
    review: GameReview,
    sc: GameScorecard,
    miai_game_summary: dict | None = None,
) -> str:
    rating_html = (
        f'{sc.rating_value:.2f}<small> / 100</small>'
        if sc.rating_value is not None
        else html.escape(sc.rating_str)
    )
    s_metric_cls = "gc-metric gc-metric-s-hit" if sc.s_count > 0 else "gc-metric gc-metric-s-zero"
    s_metric_val = (
        f"🔴 {sc.s_count}件" if sc.s_count > 0 else "✅ 0件"
    )
    miai_metrics_html = ""
    if miai_game_summary:
        agree_n = int(miai_game_summary.get("both_agree_same", 0))
        comp_n = int(miai_game_summary.get("compared", 0))
        agree_cls = "gc-metric gc-metric-s-hit" if agree_n > 0 else "gc-metric gc-metric-s-zero"
        agree_val = f"🔴 {agree_n}件 / {comp_n}件" if agree_n > 0 else f"✅ 0件 / {comp_n}件"
        miai_metrics_html = (
            f'    <div class="gc-metric">'
            f'      <span class="gc-metric-label">Miai {html.escape(str(miai_game_summary.get("bot", "C")))} 一致率</span>'
            f'      <span class="gc-metric-val">{miai_game_summary.get("match_rate", 0.0):.1f}% ({miai_game_summary.get("matched_decisions", 0)}/{miai_game_summary.get("total_decisions", 0)})</span>'
            f'    </div>'
            f'    <div class="{agree_cls}">'
            f'      <span class="gc-metric-label">両AI共通NG</span>'
            f'      <span class="gc-metric-val">{agree_val}</span>'
            f'    </div>'
        )
    return (
        f'<div class="gc-scorecard">'
        f'  <div class="gc-grade-box">'
        f'    <div class="gc-grade-badge gc-grade-{html.escape(sc.grade)}">{html.escape(sc.grade)}</div>'
        f'    <div class="gc-rating-main">'
        f'      <span class="gc-rating-num">{rating_html}</span>'
        f'      <span class="gc-rating-label">{html.escape(review.ai_name)} Rating・{html.escape(sc.grade_label)}</span>'
        f'    </div>'
        f'  </div>'
        f'  <div class="gc-metrics">'
        f'    <div class="gc-metric">'
        f'      <span class="gc-metric-label">AI 一致率</span>'
        f'      <span class="gc-metric-val">{sc.match_rate:.1f}% ({sc.match_count}/{sc.total_entries})</span>'
        f'    </div>'
        f'    <div class="{s_metric_cls}">'
        f'      <span class="gc-metric-label">S級エラー (≥{sc.s_threshold:.1f})</span>'
        f'      <span class="gc-metric-val">{s_metric_val}</span>'
        f'    </div>'
        f'    <div class="gc-metric">'
        f'      <span class="gc-metric-label">A級エラー (≥{sc.a_threshold:.1f})</span>'
        f'      <span class="gc-metric-val">🟠 {sc.a_count}件</span>'
        f'    </div>'
        f'    <div class="gc-metric">'
        f'      <span class="gc-metric-label">1打平均損失</span>'
        f'      <span class="gc-metric-val">{sc.avg_ev_loss:.3f} (計 {sc.total_ev_loss:.1f})</span>'
        f'    </div>'
        f'{miai_metrics_html}'
        f'  </div>'
        f'</div>'
    )


def _render_mistake_table_html(m: MistakeEntry) -> str:
    snap = reconstruct_snapshot_from_klog(
        m.kyoku_log,
        player_seat=m.player_seat,
        target_turn=m.turn_num,
        trigger_label=m.trigger_label,
    )
    return render_table_and_hand_html(
        hand=m.hand,
        melds_fallback=m.melds,
        trigger_label=m.trigger_label,
        dora_tiles=m.dora_tiles,
        kyoku_label=m.kyoku_label,
        snap=snap,
    )


def _build_summary_html(
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    result: CoachingResult,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_by_entry: dict[int, dict] | None = None,
    miai_game_summary: dict | None = None,
) -> str:
    sc = compute_game_scorecard(
        review, s_threshold=s_threshold, a_threshold=a_threshold
    )
    scorecard_html = _build_scorecard_html(review, sc, miai_game_summary=miai_game_summary)

    miai_map = miai_by_entry or {}
    advice_by_idx = {a.entry_index: a for a in result.advices}
    themes_html = ""
    if result.focus_themes:
        items = "".join(f"<li>{html.escape(t)}</li>" for t in result.focus_themes)
        themes_html = (
            f'<div class="gemini-coach-themes">'
            f"<strong>次回意識したいテーマ</strong><ul>{items}</ul></div>"
        )

    if not top_mistakes:
        list_html = (
            f'<div class="gc-no-major">'
            f'✅ A級以上（{html.escape(sc.ev_label)}損 ≥ {a_threshold:.1f}）の大きなエラーはありませんでした！非常に安定した1戦です。'
            f'</div>'
        )
    else:
        mistake_items = []
        for rank_i, m in enumerate(top_mistakes, start=1):
            adv = advice_by_idx.get(m.entry_index)
            mi = miai_map.get(m.entry_index)
            sev = classify_severity(m.ev_loss, s_threshold=s_threshold, a_threshold=a_threshold)
            headline = html.escape(adv.headline if adv else f"{m.player_action} → {m.ai_action}")
            table_html = _render_mistake_table_html(m)
            miai_bar = _miai_bar_html(mi)
            advice_body = ""
            if adv:
                advice_body = (
                    f'<div class="gc-summary-advice">'
                    f'<div><strong>AI ({html.escape(m.ai_action)}) の意図:</strong> {html.escape(adv.why_ai_prefers)}</div>'
                    f'<div style="margin-top:4px"><strong>{html.escape(m.player_action)} の損失点:</strong> {html.escape(adv.why_player_loses)}</div>'
                    f'<div class="gc-summary-takeaway">💡 {html.escape(adv.takeaway)}</div>'
                    f'</div>'
                )
            mistake_items.append(
                f'<li class="gc-item-{html.escape(sev)}">'
                f'{_severity_badge_html(sev)}{_miai_badge_html(mi)}'
                f' <strong>#{rank_i} '
                f'<a href="#{html.escape(m.kyoku_id)}">{html.escape(m.kyoku_label)} {html.escape(m.turn_label)}</a></strong>'
                f'（{html.escape(m.player_action)} → <strong>{html.escape(m.ai_action)}</strong> / {html.escape(m.ev_label)}損 <strong>{m.ev_loss:.3f}</strong>）<br>'
                f'<strong>{headline}</strong>'
                f'{miai_bar}'
                f'<div class="gc-mistake-body">'
                f'  <div class="gc-mistake-board">{table_html}</div>'
                f'  <div class="gc-mistake-text">{advice_body}</div>'
                f'</div>'
                f'</li>'
            )
        list_html = f'<ul class="gemini-coach-list">{"".join(mistake_items)}</ul>'

    summary_p = f'<p>{html.escape(result.overall_summary)}</p>' if result.overall_summary else ""
    return (
        f'{SUMMARY_START}'
        f'<div class="gemini-coach-card">'
        f'<h2>🎓 Gemini 麻雀コーチ振り返り（A級以上エラー {len(top_mistakes)}件）</h2>'
        f'{scorecard_html}'
        f'<div class="gemini-coach-meta">プレイヤー: {html.escape(review.player_name)}（{html.escape(review.rule)}） / 解説モデル: {html.escape(result.model)}</div>'
        f'{summary_p}'
        f'{themes_html}'
        f'{list_html}'
        f"</div>"
        f"{SUMMARY_END}"
    )


def _build_inline_html(
    rank_i: int,
    m: MistakeEntry,
    adv: MistakeAdvice,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_info: dict | None = None,
) -> str:
    sev = classify_severity(m.ev_loss, s_threshold=s_threshold, a_threshold=a_threshold)
    table_html = _render_mistake_table_html(m)
    return (
        f"{ENTRY_START}"
        f'<div class="gemini-coach-inline gc-inline-{html.escape(sev)}">'
        f'<div class="gc-title">{_severity_badge_html(sev)}{_miai_badge_html(miai_info)} Gemini コーチ解説（#{rank_i} / {html.escape(m.ev_label)}損 {m.ev_loss:.3f}）: {html.escape(adv.headline)}</div>'
        f'{_miai_bar_html(miai_info)}'
        f'<div class="gc-mistake-body">'
        f'  <div class="gc-mistake-board">{table_html}</div>'
        f'  <div class="gc-mistake-text">'
        f'    <div><strong>AI ({html.escape(m.ai_action)}) の意図:</strong> {html.escape(adv.why_ai_prefers)}</div>'
        f'    <div style="margin-top:6px"><strong>{html.escape(m.player_action)} の損失点:</strong> {html.escape(adv.why_player_loses)}</div>'
        f'    <div class="gc-takeaway">💡 {html.escape(adv.takeaway)}</div>'
        f'  </div>'
        f'</div>'
        f"</div>"
        f"{ENTRY_END}"
    )


def _build_miai_scorecard_html(
    miai_review: GameReview,
    miai_sc: GameScorecard,
    common_ng_count: int,
) -> str:
    s_metric_cls = "gc-metric gc-metric-s-hit" if miai_sc.s_count > 0 else "gc-metric gc-metric-s-zero"
    s_metric_val = f"🔴 {miai_sc.s_count}件" if miai_sc.s_count > 0 else "✅ 0件"
    ng_cls = "gc-metric gc-metric-s-hit" if common_ng_count > 0 else "gc-metric gc-metric-s-zero"
    ng_val = f"🔴 {common_ng_count}件" if common_ng_count > 0 else "✅ 0件"
    return (
        f'<div class="gc-scorecard">'
        f'  <div class="gc-grade-box">'
        f'    <div class="gc-grade-badge gc-grade-A">M</div>'
        f'    <div class="gc-rating-main">'
        f'      <span class="gc-rating-num">{miai_sc.match_rate:.1f}<small> %</small></span>'
        f'      <span class="gc-rating-label">{html.escape(miai_review.ai_name)} 一致率</span>'
        f'    </div>'
        f'  </div>'
        f'  <div class="gc-metrics">'
        f'    <div class="gc-metric">'
        f'      <span class="gc-metric-label">一致判断数</span>'
        f'      <span class="gc-metric-val">{miai_sc.match_count} / {miai_sc.total_entries}</span>'
        f'    </div>'
        f'    <div class="{s_metric_cls}">'
        f'      <span class="gc-metric-label">S級エラー (≥{miai_sc.s_threshold:.2f} pt)</span>'
        f'      <span class="gc-metric-val">{s_metric_val}</span>'
        f'    </div>'
        f'    <div class="gc-metric">'
        f'      <span class="gc-metric-label">A級エラー (≥{miai_sc.a_threshold:.2f} pt)</span>'
        f'      <span class="gc-metric-val">🟠 {miai_sc.a_count}件</span>'
        f'    </div>'
        f'    <div class="gc-metric">'
        f'      <span class="gc-metric-label">1打平均 pt 損</span>'
        f'      <span class="gc-metric-val">{miai_sc.avg_ev_loss:.3f} (計 {miai_sc.total_ev_loss:.2f})</span>'
        f'    </div>'
        f'    <div class="{ng_cls}">'
        f'      <span class="gc-metric-label">両AI共通NG</span>'
        f'      <span class="gc-metric-val">{ng_val}</span>'
        f'    </div>'
        f'  </div>'
        f'</div>'
    )


def _build_dual_toggle_summary_html(
    mortal_review: GameReview,
    mortal_top: list[MistakeEntry],
    miai_review: GameReview,
    miai_top: list[MistakeEntry],
    miai_result: CoachingResult,
    miai_extras: dict[int, dict],
    miai_s_threshold: float,
    miai_a_threshold: float,
    mortal_s_threshold: float,
    mortal_a_threshold: float,
    mortal_to_miai: dict[int, dict] | None = None,
) -> str:
    """Build a clean tabbed card: Miai (default main) + Mortal (toggle)."""
    miai_sc = compute_game_scorecard(
        miai_review, s_threshold=miai_s_threshold, a_threshold=miai_a_threshold
    )
    mortal_sc = compute_game_scorecard(
        mortal_review, s_threshold=mortal_s_threshold, a_threshold=mortal_a_threshold
    )
    common_ng_count = sum(
        1 for m in miai_top if (miai_extras.get(m.entry_index) or {}).get("mortal_agreed")
    )

    # --- Panel 1: Miai (Primary) ---
    miai_scorecard_html = _build_miai_scorecard_html(miai_review, miai_sc, common_ng_count)
    advice_by_idx = {a.entry_index: a for a in miai_result.advices}
    themes_html = ""
    if miai_result.focus_themes:
        items = "".join(f"<li>{html.escape(t)}</li>" for t in miai_result.focus_themes)
        themes_html = (
            f'<div class="gemini-coach-themes">'
            f"<strong>次回意識したいテーマ</strong><ul>{items}</ul></div>"
        )

    if not miai_top:
        miai_list_html = (
            f'<div class="gc-no-major">'
            f'✅ Miai A級以上（pt損 ≥ {miai_a_threshold:.2f}）の大きなエラーはありませんでした！'
            f'</div>'
        )
    else:
        miai_items: list[str] = []
        for rank_i, m in enumerate(miai_top, start=1):
            adv = advice_by_idx.get(m.entry_index)
            ex = miai_extras.get(m.entry_index) or {}
            sev = classify_severity(m.ev_loss, s_threshold=miai_s_threshold, a_threshold=miai_a_threshold)
            headline = html.escape(adv.headline if adv else f"{m.player_action} → {m.ai_action}")
            table_html = _render_mistake_table_html(m)
            agree_badge = (
                '<span class="gc-miai-badge gc-miai-agree">🔴 両AI共通NG</span>'
                if ex.get("mortal_agreed")
                else ""
            )
            cands_str = " / ".join(
                f"{c.action} {c.prob:.1f}%" for c in m.candidates[:3] if c.prob is not None
            )
            cands_html = f'<div class="gc-cand-mini">候補: {html.escape(cands_str)}</div>' if cands_str else ""
            dnotes = ex.get("danger_notes") or {}
            danger_html = ""
            if dnotes:
                d_str = " / ".join(f"{t}[{desc}]" for t, desc in dnotes.items())
                danger_html = f'<div class="gc-danger-chip">⚠️ 放銃危険度: {html.escape(d_str)}</div>'
            advice_body = ""
            if adv:
                advice_body = (
                    f'<div class="gc-summary-advice">'
                    f'<div><strong>Miai ({html.escape(m.ai_action)}) の意図:</strong> {html.escape(adv.why_ai_prefers)}</div>'
                    f'<div style="margin-top:4px"><strong>{html.escape(m.player_action)} の損失点:</strong> {html.escape(adv.why_player_loses)}</div>'
                    f'<div class="gc-summary-takeaway">💡 {html.escape(adv.takeaway)}</div>'
                    f'</div>'
                )
            miai_items.append(
                f'<li class="gc-item-{html.escape(sev)}">'
                f'{_severity_badge_html(sev)}{agree_badge}'
                f' <strong>#{rank_i} '
                f'<a href="#{html.escape(m.kyoku_id)}">{html.escape(m.kyoku_label)} {html.escape(m.turn_label)}</a></strong>'
                f'（{html.escape(m.player_action)} → <strong>{html.escape(m.ai_action)}</strong> / pt損 <strong>{m.ev_loss:.3f}</strong>）<br>'
                f'<strong>{headline}</strong>'
                f'{cands_html}{danger_html}'
                f'<div class="gc-mistake-body">'
                f'  <div class="gc-mistake-board">{table_html}</div>'
                f'  <div class="gc-mistake-text">{advice_body}</div>'
                f'</div>'
                f'</li>'
            )
        miai_list_html = f'<ul class="gemini-coach-list">{"".join(miai_items)}</ul>'

    summary_p = f'<p>{html.escape(miai_result.overall_summary)}</p>' if miai_result.overall_summary else ""
    miai_panel = (
        f'<div class="gc-ai-panel gc-ai-panel-active" data-gc-panel="miai">'
        f'{miai_scorecard_html}'
        f'{summary_p}'
        f'{themes_html}'
        f'{miai_list_html}'
        f'</div>'
    )

    # --- Panel 2: Mortal (Toggle) ---
    mortal_scorecard_html = _build_scorecard_html(mortal_review, mortal_sc)
    m2m = mortal_to_miai or {}
    if not mortal_top:
        mortal_list_html = (
            f'<div class="gc-no-major">'
            f'✅ Mortal A級以上（Q損 ≥ {mortal_a_threshold:.1f}）の大きなエラーはありませんでした！'
            f'</div>'
        )
    else:
        mortal_items: list[str] = []
        for rank_i, m in enumerate(mortal_top, start=1):
            sev = classify_severity(m.ev_loss, s_threshold=mortal_s_threshold, a_threshold=mortal_a_threshold)
            mi = m2m.get(m.entry_index)
            table_html = _render_mistake_table_html(m)
            cands_str = " / ".join(
                f"{c.action} (Q={c.ev:+.2f}, {c.prob:.0f}%)"
                for c in m.candidates[:3]
                if c.ev is not None and c.prob is not None
            )
            cands_html = f'<div class="gc-cand-mini">Mortal候補: {html.escape(cands_str)}</div>' if cands_str else ""
            mortal_items.append(
                f'<li class="gc-item-{html.escape(sev)}">'
                f'{_severity_badge_html(sev)}{_miai_badge_html(mi)}'
                f' <strong>#{rank_i} '
                f'<a href="#{html.escape(m.kyoku_id)}">{html.escape(m.kyoku_label)} {html.escape(m.turn_label)}</a></strong>'
                f'（{html.escape(m.player_action)} → <strong>{html.escape(m.ai_action)}</strong> / {html.escape(m.ev_label)}損 <strong>{m.ev_loss:.3f}</strong>）'
                f'{cands_html}'
                f'<div class="gc-mistake-body">'
                f'  <div class="gc-mistake-board">{table_html}</div>'
                f'</div>'
                f'</li>'
            )
        mortal_list_html = f'<ul class="gemini-coach-list">{"".join(mortal_items)}</ul>'

    mortal_panel = (
        f'<div class="gc-ai-panel" data-gc-panel="mortal">'
        f'{mortal_scorecard_html}'
        f'{mortal_list_html}'
        f'</div>'
    )

    toggle_js = (
        "<script>"
        "function gcSwitchAI(target, btn){"
        "var card=btn.closest('.gemini-coach-card');"
        "card.querySelectorAll('.gc-ai-tab').forEach(function(b){b.classList.remove('gc-ai-tab-active');});"
        "btn.classList.add('gc-ai-tab-active');"
        "card.querySelectorAll('.gc-ai-panel').forEach(function(p){"
        "p.classList.toggle('gc-ai-panel-active', p.getAttribute('data-gc-panel')===target);"
        "});"
        "}"
        "</script>"
    )

    return (
        f'{SUMMARY_START}'
        f'<div class="gemini-coach-card">'
        f'<h2>🎓 AI 麻雀コーチ振り返り</h2>'
        f'<div class="gc-ai-tabs" role="tablist">'
        f'  <button type="button" class="gc-ai-tab gc-ai-tab-active" onclick="gcSwitchAI(\'miai\', this)">🤖 {html.escape(miai_review.ai_name)}（メイン・{len(miai_top)}件）</button>'
        f'  <button type="button" class="gc-ai-tab" onclick="gcSwitchAI(\'mortal\', this)">🀄 {html.escape(mortal_review.ai_name)}（{len(mortal_top)}件）</button>'
        f'</div>'
        f'<div class="gemini-coach-meta">プレイヤー: {html.escape(mortal_review.player_name)}（{html.escape(mortal_review.rule)}） / 解説モデル: {html.escape(miai_result.model)}</div>'
        f'{miai_panel}'
        f'{mortal_panel}'
        f'{toggle_js}'
        f'</div>'
        f'{SUMMARY_END}'
    )


def inject_into_html(
    html_path: Path,
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    result: CoachingResult,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    miai_by_entry: dict[int, dict] | None = None,
    miai_game_summary: dict | None = None,
    miai_primary_bundle: dict | None = None,
) -> Path:
    """Idempotently inject Gemini coaching summary & inline mistake boxes into the HTML report."""
    original = html_path.read_text(encoding="utf-8")
    cleaned = _strip_existing_coach_blocks(original)

    # Re-parse offsets on the cleaned HTML so spans are exact even on re-runs
    # Instead of re-parsing the whole file, match the exact entry blocks by kyoku_id + turn_label
    miai_map = miai_by_entry or {}
    advice_by_idx = {a.entry_index: a for a in result.advices}
    rank_by_idx = {m.entry_index: i for i, m in enumerate(top_mistakes, start=1)}
    target_by_key: dict[tuple[str, str], tuple[int, MistakeEntry, MistakeAdvice]] = {}
    for m in top_mistakes:
        adv = advice_by_idx.get(m.entry_index)
        if adv:
            target_by_key[(m.kyoku_id, m.turn_label)] = (rank_by_idx[m.entry_index], m, adv)

    # Inject inline cards inside matching mistake entries
    def inject_section(sec_match: re.Match[str]) -> str:
        sec_html = sec_match.group(0)
        km = re.search(r'<h1 class=kyoku-heading id=([^>\s]+)>', sec_html)
        if not km:
            return sec_html
        kyoku_id = km.group(1)

        def inject_entry(em: re.Match[str]) -> str:
            full_entry = em.group(0)
            sm = re.search(r"<summary>(.*?)</summary>", full_entry, re.S)
            if not sm:
                return full_entry
            s_plain = html.unescape(re.sub(r"<[^>]+>", " ", sm.group(1))).replace("\xa0", " ")
            s_plain = re.sub(r"\s+", " ", s_plain).strip()
            tm = re.search(r"(\d+)巡目", s_plain)
            rm = re.search(r"残り(\d+)", s_plain)
            turn_label = (
                f"{tm.group(1)}巡目 (残り{rm.group(1)})"
                if tm and rm
                else s_plain.replace("❌", "").strip()
            )
            hit = target_by_key.get((kyoku_id, turn_label))
            if not hit:
                return full_entry
            rank_i, m, adv = hit
            inline_box = _build_inline_html(
                rank_i,
                m,
                adv,
                s_threshold=s_threshold,
                a_threshold=a_threshold,
                miai_info=miai_map.get(m.entry_index),
            )
            # Insert right before the outer closing </details>
            last_close = full_entry.rfind("</details>")
            return full_entry[:last_close] + inline_box + full_entry[last_close:]

        return re.sub(
            r'<details class="collapse entry"[^>]*>.*?</details>\s*</details>',
            inject_entry,
            sec_html,
            flags=re.S,
        )

    updated = re.sub(r"<section[^>]*>.*?</section>", inject_section, cleaned, flags=re.S)

    # Inject CSS before </head> (or at start of body/first <section)
    if "</head>" in updated:
        updated = updated.replace("</head>", COACH_CSS + "</head>", 1)
    else:
        updated = COACH_CSS + updated

    # Inject summary card right before the first <section
    if miai_primary_bundle is not None:
        summary_html = _build_dual_toggle_summary_html(
            mortal_review=review,
            mortal_top=top_mistakes,
            miai_review=miai_primary_bundle["miai_review"],
            miai_top=miai_primary_bundle["miai_top"],
            miai_result=miai_primary_bundle["miai_result"],
            miai_extras=miai_primary_bundle["miai_extras"],
            miai_s_threshold=miai_primary_bundle["miai_s_threshold"],
            miai_a_threshold=miai_primary_bundle["miai_a_threshold"],
            mortal_s_threshold=s_threshold,
            mortal_a_threshold=a_threshold,
            mortal_to_miai=miai_by_entry,
        )
    else:
        summary_html = _build_summary_html(
            review,
            top_mistakes,
            result,
            s_threshold=s_threshold,
            a_threshold=a_threshold,
            miai_by_entry=miai_by_entry,
            miai_game_summary=miai_game_summary,
        )
    sec_pos = updated.find("<section")
    if sec_pos != -1:
        updated = updated[:sec_pos] + summary_html + updated[sec_pos:]
    else:
        updated = updated + summary_html

    html_path.write_text(updated, encoding="utf-8")
    return html_path
