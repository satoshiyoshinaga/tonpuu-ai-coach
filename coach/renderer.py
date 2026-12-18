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


def render_markdown(
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    result: CoachingResult,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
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
        "",
        "## 1戦の総評",
        result.overall_summary,
        "",
    ]
    if result.focus_themes:
        lines.append("### 次回意識したいテーマ")
        for theme in result.focus_themes:
            lines.append(f"- {theme}")
        lines.append("")

    lines.append(f"## 重要エラー解説（{len(top_mistakes)}件）")
    lines.append("")

    advice_by_idx = {a.entry_index: a for a in result.advices}
    for rank_i, m in enumerate(top_mistakes, start=1):
        adv = advice_by_idx.get(m.entry_index)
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
                f"### #{rank_i} [{_severity_label_md(sev)}] {m.kyoku_label} {m.turn_label} — {headline}",
                f"- **状況**: {m.player_rank}着 {m.scores[m.player_seat]:,}点（TOP差 {m.score_diff_top:+,} / ラス差 {m.score_diff_last:+,}） / ドラ: `{dora_str}` / 局結果: {m.end_status}",
                f"- **手牌**: `{hand_str}`（{melds_str} / {m.trigger_label}）",
                f"- **選択比較**: プレイヤー **`{m.player_action}`** vs {m.ai_name} **`{m.ai_action}`**（{m.ev_label} 損失: **`{m.ev_loss:.4f}`**）",
                "",
            ]
        )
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


def _build_scorecard_html(review: GameReview, sc: GameScorecard) -> str:
    rating_html = (
        f'{sc.rating_value:.2f}<small> / 100</small>'
        if sc.rating_value is not None
        else html.escape(sc.rating_str)
    )
    s_metric_cls = "gc-metric gc-metric-s-hit" if sc.s_count > 0 else "gc-metric gc-metric-s-zero"
    s_metric_val = (
        f"🔴 {sc.s_count}件" if sc.s_count > 0 else "✅ 0件"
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
) -> str:
    sc = compute_game_scorecard(
        review, s_threshold=s_threshold, a_threshold=a_threshold
    )
    scorecard_html = _build_scorecard_html(review, sc)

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
            sev = classify_severity(m.ev_loss, s_threshold=s_threshold, a_threshold=a_threshold)
            headline = html.escape(adv.headline if adv else f"{m.player_action} → {m.ai_action}")
            table_html = _render_mistake_table_html(m)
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
                f'{_severity_badge_html(sev)}'
                f'<strong>#{rank_i} '
                f'<a href="#{html.escape(m.kyoku_id)}">{html.escape(m.kyoku_label)} {html.escape(m.turn_label)}</a></strong>'
                f'（{html.escape(m.player_action)} → <strong>{html.escape(m.ai_action)}</strong> / {html.escape(m.ev_label)}損 <strong>{m.ev_loss:.3f}</strong>）<br>'
                f'<strong>{headline}</strong>'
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
) -> str:
    sev = classify_severity(m.ev_loss, s_threshold=s_threshold, a_threshold=a_threshold)
    table_html = _render_mistake_table_html(m)
    return (
        f"{ENTRY_START}"
        f'<div class="gemini-coach-inline gc-inline-{html.escape(sev)}">'
        f'<div class="gc-title">{_severity_badge_html(sev)}Gemini コーチ解説（#{rank_i} / {html.escape(m.ev_label)}損 {m.ev_loss:.3f}）: {html.escape(adv.headline)}</div>'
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


def inject_into_html(
    html_path: Path,
    review: GameReview,
    top_mistakes: list[MistakeEntry],
    result: CoachingResult,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
) -> Path:
    """Idempotently inject Gemini coaching summary & inline mistake boxes into the HTML report."""
    original = html_path.read_text(encoding="utf-8")
    cleaned = _strip_existing_coach_blocks(original)

    # Re-parse offsets on the cleaned HTML so spans are exact even on re-runs
    # Instead of re-parsing the whole file, match the exact entry blocks by kyoku_id + turn_label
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
                rank_i, m, adv, s_threshold=s_threshold, a_threshold=a_threshold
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
    summary_html = _build_summary_html(
        review,
        top_mistakes,
        result,
        s_threshold=s_threshold,
        a_threshold=a_threshold,
    )
    sec_pos = updated.find("<section")
    if sec_pos != -1:
        updated = updated[:sec_pos] + summary_html + updated[sec_pos:]
    else:
        updated = updated + summary_html

    html_path.write_text(updated, encoding="utf-8")
    return html_path
