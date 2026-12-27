"""Renderers for Gemini coaching: Markdown summary + idempotent HTML report injection."""
from __future__ import annotations

import html
import re
from pathlib import Path

from .board_snapshot import compute_public_counts, reconstruct_snapshot_from_klog
from .gemini_coach import (
    DEFAULT_A_THRESHOLD,
    DEFAULT_S_THRESHOLD,
    CoachingResult,
    GameScorecard,
    MistakeAdvice,
    classify_severity,
    compute_game_scorecard,
    format_mistake_for_prompt,
)
from .parser import GameReview, MistakeEntry
from .shanten import analyze_action_effect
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
.gc-miai-recommend {{
  margin: 10px 0 4px 0;
  padding: 9px 12px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-left: 4px solid #3b82f6;
  border-radius: 6px;
  color: #334155;
  font-size: 0.86rem;
  line-height: 1.55;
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
.gc-fact-panel {{
  display: flex;
  flex-direction: column;
  gap: 10px;
}}
.gc-fact-section {{
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 9px 11px;
}}
.gc-fact-title {{
  font-size: 0.78rem;
  font-weight: 700;
  color: #475569;
  letter-spacing: 0.02em;
  margin-bottom: 6px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.gc-cand-rows {{
  display: flex;
  flex-direction: column;
  gap: 5px;
}}
.gc-cand-row {{
  display: grid;
  grid-template-columns: 112px 1fr 52px 62px;
  align-items: center;
  gap: 8px;
  font-size: 0.84rem;
}}
.gc-cand-act {{
  font-weight: 600;
  color: #0f172a;
  display: flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}}
.gc-tag {{
  display: inline-block;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 0.7rem;
  font-weight: 700;
  line-height: 1.3;
}}
.gc-tag-ai {{
  background: #dbeafe;
  color: #1d4ed8;
}}
.gc-tag-player {{
  background: #fee2e2;
  color: #b91c1c;
}}
.gc-tag-same {{
  background: #f1f5f9;
  color: #475569;
  font-weight: 600;
}}
.gc-bar-track {{
  height: 8px;
  background: #f1f5f9;
  border-radius: 999px;
  overflow: hidden;
}}
.gc-bar-fill {{
  height: 100%;
  border-radius: 999px;
  background: #94a3b8;
}}
.gc-bar-fill-ai {{
  background: #2563eb;
}}
.gc-bar-fill-player {{
  background: #dc2626;
}}
.gc-cand-prob {{
  text-align: right;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
  color: #1e293b;
}}
.gc-cand-logit {{
  text-align: right;
  font-variant-numeric: tabular-nums;
  color: #64748b;
  font-size: 0.78rem;
}}
.gc-shape-rows {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.83rem;
}}
.gc-shape-row {{
  display: flex;
  align-items: baseline;
  gap: 6px;
  line-height: 1.45;
}}
.gc-danger-table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82rem;
  font-variant-numeric: tabular-nums;
}}
.gc-danger-table th {{
  text-align: right;
  font-weight: 600;
  color: #64748b;
  padding: 3px 6px;
  border-bottom: 1px solid #e2e8f0;
  font-size: 0.76rem;
}}
.gc-danger-table th:first-child,
.gc-danger-table td:first-child {{
  text-align: left;
  padding-left: 2px;
}}
.gc-danger-table td {{
  text-align: right;
  padding: 4px 6px;
  border-bottom: 1px solid #f1f5f9;
}}
.gc-danger-table tr:last-child td {{
  border-bottom: none;
}}
.gc-danger-high {{
  color: #b91c1c;
  background: #fef2f2;
  font-weight: 700;
  border-radius: 4px;
}}
.gc-danger-mid {{
  color: #b45309;
  background: #fffbeb;
  font-weight: 600;
  border-radius: 4px;
}}
.gc-danger-low {{
  color: #15803d;
  font-weight: 600;
}}
.gc-danger-riichi-th {{
  color: #b91c1c !important;
}}
.gc-cross-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}}
.gc-cross-info {{
  font-size: 0.83rem;
  color: #334155;
}}
.gc-copy-btn {{
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  color: #1e293b;
  font-size: 0.8rem;
  font-weight: 600;
  padding: 5px 10px;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}}
.gc-copy-btn:hover {{
  background: #e2e8f0;
  border-color: #94a3b8;
}}
.gc-copy-btn.gc-copied {{
  background: #dcfce7;
  border-color: #4ade80;
  color: #166534;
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
            advice_col = ""
            if adv:
                advice_body = (
                    f'<div class="gc-summary-advice">'
                    f'<div><strong>AI ({html.escape(m.ai_action)}) の意図:</strong> {html.escape(adv.why_ai_prefers)}</div>'
                    f'<div style="margin-top:4px"><strong>{html.escape(m.player_action)} の損失点:</strong> {html.escape(adv.why_player_loses)}</div>'
                    f'<div class="gc-summary-takeaway">💡 {html.escape(adv.takeaway)}</div>'
                    f'</div>'
                )
                advice_col = f'  <div class="gc-mistake-text">{advice_body}</div>'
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
                f'{advice_col}'
                f'</div>'
                f'</li>'
            )
        list_html = f'<ul class="gemini-coach-list">{"".join(mistake_items)}</ul>'

    miai_hint_html = ""
    if top_mistakes and not result.advices and not result.overall_summary:
        miai_hint_html = (
            '<div class="gc-miai-recommend">'
            '💡 候補評価バー・向聴/受け入れ計算・他家別放銃危険度・局面コピーボタン付きの決定論的ファクトパネルを使うには、'
            'ローカルへの <strong>Miai (<code>mikiri-cli</code> + モデル)</strong> の導入を推奨します'
            '（Gemini による文章解説を追記する場合は <code>--with-gemini</code> を指定）。'
            '</div>'
        )

    summary_p = f'<p>{html.escape(result.overall_summary)}</p>' if result.overall_summary else ""
    return (
        f'{SUMMARY_START}'
        f'<div class="gemini-coach-card">'
        f'<h2>🎓 AI 麻雀コーチ振り返り（A級以上エラー {len(top_mistakes)}件）</h2>'
        f'{scorecard_html}'
        f'<div class="gemini-coach-meta">プレイヤー: {html.escape(review.player_name)}（{html.escape(review.rule)}） / モード: {html.escape(result.model)}</div>'
        f'{summary_p}'
        f'{miai_hint_html}'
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


def _danger_cell_cls(val: float) -> str:
    if val >= 10.0:
        return "gc-danger-high"
    if val >= 5.0:
        return "gc-danger-mid"
    if val <= 2.0:
        return "gc-danger-low"
    return ""


def _extract_discard_tile(action: str) -> str | None:
    if action.startswith("打 "):
        return action[2:].strip()
    return None


def _build_miai_fact_panel_html(
    rank_i: int,
    m: MistakeEntry,
    ex: dict,
    s_threshold: float,
    a_threshold: float,
) -> str:
    """Build deterministic Miai evaluation + calculated fact panel (no LLM prose)."""
    top_k = ex.get("top_k") or []
    cand_rows_data: list[dict] = []
    seen_actions: set[str] = set()
    if top_k:
        for item in top_k[:4]:
            act = str(item.get("action", ""))
            seen_actions.add(act)
            cand_rows_data.append(
                {
                    "action": act,
                    "prob": float(item.get("prob", 0.0)) * 100.0,
                    "logit": item.get("logit"),
                    "is_ai": act == m.ai_action,
                    "is_player": act == m.player_action,
                }
            )
    else:
        for c in m.candidates[:4]:
            seen_actions.add(c.action)
            cand_rows_data.append(
                {
                    "action": c.action,
                    "prob": float(c.prob) if c.prob is not None else 0.0,
                    "logit": c.ev,
                    "is_ai": c.action == m.ai_action,
                    "is_player": c.action == m.player_action,
                }
            )

    if m.player_action not in seen_actions:
        found = next((x for x in top_k if x.get("action") == m.player_action), None)
        act_prob_raw = ex.get("actual_prob")
        cand_rows_data.append(
            {
                "action": m.player_action,
                "prob": float(act_prob_raw) * 100.0 if act_prob_raw is not None else 0.0,
                "logit": found.get("logit") if found else None,
                "is_ai": False,
                "is_player": True,
            }
        )

    cand_rows_html: list[str] = []
    for r in cand_rows_data:
        tags = ""
        if r["is_ai"]:
            tags += '<span class="gc-tag gc-tag-ai">AI</span>'
        if r["is_player"]:
            tags += '<span class="gc-tag gc-tag-player">実戦</span>'
        bar_cls = (
            "gc-bar-fill-ai"
            if r["is_ai"]
            else ("gc-bar-fill-player" if r["is_player"] else "")
        )
        w = max(1.5, min(100.0, r["prob"])) if r["prob"] > 0.05 else 0.0
        logit_s = f"{r['logit']:+.2f}" if r["logit"] is not None else "-"
        cand_rows_html.append(
            f'<div class="gc-cand-row">'
            f'  <div class="gc-cand-act">{html.escape(r["action"])}{tags}</div>'
            f'  <div class="gc-bar-track"><div class="gc-bar-fill {bar_cls}" style="width:{w:.1f}%"></div></div>'
            f'  <div class="gc-cand-prob">{r["prob"]:.1f}%</div>'
            f'  <div class="gc-cand-logit">{html.escape(logit_s)}</div>'
            f'</div>'
        )
    cand_section = (
        f'<div class="gc-fact-section">'
        f'  <div class="gc-fact-title"><span>Miai 候補評価（確率 / logit）</span><span>pt損 <strong>{m.ev_loss:.3f}</strong></span></div>'
        f'  <div class="gc-cand-rows">{"".join(cand_rows_html)}</div>'
        f'</div>'
    )

    snap = reconstruct_snapshot_from_klog(
        m.kyoku_log,
        player_seat=m.player_seat,
        target_turn=m.turn_num,
        trigger_label=m.trigger_label,
    )
    active_dora_tiles = snap.dora_tiles if (snap and snap.dora_tiles) else m.dora_tiles
    public_counts = compute_public_counts(snap)
    round_wind = next((w for w in ("東", "南", "西", "北") if w in m.kyoku_label), "東")
    num_melds = len(m.melds)

    riichi_hint: str | None = None
    for cand_act in [m.ai_action] + [c.action for c in m.candidates[:4]]:
        if cand_act.startswith("打"):
            riichi_hint = cand_act.removeprefix("打").strip()
            break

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
    shape_section = ""
    if ai_shape or player_shape:
        same_badge = (
            '<span class="gc-tag gc-tag-same">向聴・受け入れ同一</span>'
            if (ai_shape and player_shape and ai_shape == player_shape)
            else ""
        )
        shape_section = (
            f'<div class="gc-fact-section">'
            f'  <div class="gc-fact-title"><span>進行・受け入れ（計算値）</span>{same_badge}</div>'
            f'  <div class="gc-shape-rows">'
            f'    <div class="gc-shape-row"><span class="gc-tag gc-tag-ai">AI {html.escape(m.ai_action)}</span><span>{html.escape(ai_shape or "-")}</span></div>'
            f'    <div class="gc-shape-row"><span class="gc-tag gc-tag-player">実戦 {html.escape(m.player_action)}</span><span>{html.escape(player_shape or "-")}</span></div>'
            f'  </div>'
            f'</div>'
        )

    tile_danger = ex.get("tile_danger") or {}
    danger_section = ""
    if tile_danger:
        riichi_rels: set[int] = set()
        if snap and getattr(snap, "seats", None):
            for seat_obj in snap.seats:
                if getattr(seat_obj, "is_riichi", False):
                    rel = (seat_obj.seat - m.player_seat) % 4
                    if rel in (1, 2, 3):
                        riichi_rels.add(rel)

        target_tiles: list[tuple[str, bool, bool]] = []
        seen_t: set[str] = set()
        for r in cand_rows_data:
            t = _extract_discard_tile(r["action"])
            if t and t in tile_danger and t not in seen_t:
                seen_t.add(t)
                target_tiles.append((t, r["is_ai"], r["is_player"]))

        if target_tiles:
            th1 = '<th class="gc-danger-riichi-th">下家(立直)</th>' if 1 in riichi_rels else "<th>下家</th>"
            th2 = '<th class="gc-danger-riichi-th">対面(立直)</th>' if 2 in riichi_rels else "<th>対面</th>"
            th3 = '<th class="gc-danger-riichi-th">上家(立直)</th>' if 3 in riichi_rels else "<th>上家</th>"
            rows_html = []
            for t, is_ai, is_pl in target_tiles:
                vals = tile_danger[t]
                v1, v2, v3 = float(vals[0]), float(vals[1]), float(vals[2])
                tags = ""
                if is_ai:
                    tags += ' <span class="gc-tag gc-tag-ai">AI</span>'
                if is_pl:
                    tags += ' <span class="gc-tag gc-tag-player">実戦</span>'
                rows_html.append(
                    f"<tr>"
                    f"<td><strong>{html.escape(t)}</strong>{tags}</td>"
                    f'<td class="{_danger_cell_cls(v1)}">{v1:.1f}%</td>'
                    f'<td class="{_danger_cell_cls(v2)}">{v2:.1f}%</td>'
                    f'<td class="{_danger_cell_cls(v3)}">{v3:.1f}%</td>'
                    f"</tr>"
                )
            danger_section = (
                f'<div class="gc-fact-section">'
                f'  <div class="gc-fact-title"><span>Miai 推定放銃危険度（他家別）</span></div>'
                f'  <table class="gc-danger-table">'
                f'    <thead><tr><th>打牌</th>{th1}{th2}{th3}</tr></thead>'
                f'    <tbody>{"".join(rows_html)}</tbody>'
                f'  </table>'
                f'</div>'
            )

    if ex.get("mortal_agreed"):
        ql = ex.get("mortal_qloss")
        ql_s = f"（Q損 {ql:.2f}）" if ql is not None else ""
        cross_text = f"🔴 両AI完全一致：Mortal も <strong>{html.escape(m.ai_action)}</strong> 推奨{html.escape(ql_s)}"
    elif ex.get("mortal_rec"):
        cross_text = f"🟡 第2審判 Mortal 推奨: <strong>{html.escape(str(ex['mortal_rec']))}</strong>"
    else:
        cross_text = "第2審判 Mortal: 大きな差なし／参考"

    prompt_text = (
        format_mistake_for_prompt(
            rank_i,
            m,
            s_threshold=s_threshold,
            a_threshold=a_threshold,
            miai_info=ex,
        )
        + "\n\nこの局面で、Miai の推奨と実戦の選択の決定的な差分を中上級者向けに解説してください。"
    )
    textarea_id = f"gc-copy-src-{rank_i}"
    cross_section = (
        f'<div class="gc-fact-section">'
        f'  <div class="gc-cross-row">'
        f'    <div class="gc-cross-info">{cross_text}</div>'
        f'    <button type="button" class="gc-copy-btn" data-copy-target="{textarea_id}" onclick="gcCopyFact(this)">📋 局面をコピーして AGY に聞く</button>'
        f'    <textarea id="{textarea_id}" style="display:none">{html.escape(prompt_text)}</textarea>'
        f'  </div>'
        f'</div>'
    )

    return (
        f'<div class="gc-fact-panel">'
        f'{cand_section}{shape_section}{danger_section}{cross_section}'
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
            table_html = _render_mistake_table_html(m)
            agree_badge = (
                '<span class="gc-miai-badge gc-miai-agree">🔴 両AI共通NG</span>'
                if ex.get("mortal_agreed")
                else ""
            )
            if adv:
                headline_html = f'<br><strong>{html.escape(adv.headline)}</strong>'
                cands_str = " / ".join(
                    f"{c.action} {c.prob:.1f}%" for c in m.candidates[:3] if c.prob is not None
                )
                cands_html = f'<div class="gc-cand-mini">候補: {html.escape(cands_str)}</div>' if cands_str else ""
                dnotes = ex.get("danger_notes") or {}
                danger_html = ""
                if dnotes:
                    d_str = " / ".join(f"{t}[{desc}]" for t, desc in dnotes.items())
                    danger_html = f'<div class="gc-danger-chip">⚠️ 放銃危険度: {html.escape(d_str)}</div>'
                right_panel = (
                    f'<div class="gc-summary-advice">'
                    f'<div><strong>Miai ({html.escape(m.ai_action)}) の意図:</strong> {html.escape(adv.why_ai_prefers)}</div>'
                    f'<div style="margin-top:4px"><strong>{html.escape(m.player_action)} の損失点:</strong> {html.escape(adv.why_player_loses)}</div>'
                    f'<div class="gc-summary-takeaway">💡 {html.escape(adv.takeaway)}</div>'
                    f'</div>'
                )
            else:
                headline_html = ""
                cands_html = ""
                danger_html = ""
                right_panel = _build_miai_fact_panel_html(
                    rank_i,
                    m,
                    ex,
                    s_threshold=miai_s_threshold,
                    a_threshold=miai_a_threshold,
                )
            miai_items.append(
                f'<li class="gc-item-{html.escape(sev)}">'
                f'{_severity_badge_html(sev)}{agree_badge}'
                f' <strong>#{rank_i} '
                f'<a href="#{html.escape(m.kyoku_id)}">{html.escape(m.kyoku_label)} {html.escape(m.turn_label)}</a></strong>'
                f'（{html.escape(m.player_action)} → <strong>{html.escape(m.ai_action)}</strong> / pt損 <strong>{m.ev_loss:.3f}</strong>）'
                f'{headline_html}'
                f'{cands_html}{danger_html}'
                f'<div class="gc-mistake-body">'
                f'  <div class="gc-mistake-board">{table_html}</div>'
                f'  <div class="gc-mistake-text">{right_panel}</div>'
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
        "function gcMarkCopied(btn){"
        "var orig=btn.getAttribute('data-orig-label')||btn.textContent;"
        "btn.setAttribute('data-orig-label',orig);"
        "btn.textContent='✅ コピーしました';"
        "btn.classList.add('gc-copied');"
        "setTimeout(function(){btn.textContent=orig;btn.classList.remove('gc-copied');},1800);"
        "}"
        "function gcFallbackCopy(txt,btn){"
        "var ta=document.createElement('textarea');"
        "ta.value=txt;"
        "ta.setAttribute('readonly','');"
        "ta.style.position='fixed';ta.style.opacity='0';ta.style.left='-9999px';"
        "document.body.appendChild(ta);"
        "ta.select();"
        "try{if(document.execCommand('copy'))gcMarkCopied(btn);}finally{document.body.removeChild(ta);}"
        "}"
        "function gcCopyFact(btn){"
        "var id=btn.getAttribute('data-copy-target');"
        "var el=document.getElementById(id);"
        "if(!el)return;"
        "var txt=el.value||el.textContent||'';"
        "if(navigator.clipboard&&navigator.clipboard.writeText){"
        "navigator.clipboard.writeText(txt).then(function(){gcMarkCopied(btn);}).catch(function(){gcFallbackCopy(txt,btn);});"
        "}else{"
        "gcFallbackCopy(txt,btn);"
        "}"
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
        f'<div class="gemini-coach-meta">プレイヤー: {html.escape(mortal_review.player_name)}（{html.escape(mortal_review.rule)}） / モード: {html.escape(miai_result.model)}</div>'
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
