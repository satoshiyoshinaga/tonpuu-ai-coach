"""Standalone HTML dashboard renderer for cross-game PortfolioAnalysis."""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Iterable

from .board_snapshot import DiscardTile, MeldInfo, SnapshotReconstructor, TableSnapshot
from .gemini_coach import DEFAULT_A_THRESHOLD, DEFAULT_S_THRESHOLD, classify_severity, rating_to_grade
from .portfolio import CategoryStat, CrossCheckItem, GameRecord, PortfolioAnalysis, extract_tile

TILE_ID_MAP: dict[str, str] = {
    "東": "pai-e",
    "南": "pai-s",
    "西": "pai-w",
    "北": "pai-n",
    "白": "pai-p",
    "發": "pai-f",
    "中": "pai-c",
    "赤5m": "pai-5mr",
    "赤5p": "pai-5pr",
    "赤5s": "pai-5sr",
    "5mr": "pai-5mr",
    "5pr": "pai-5pr",
    "5sr": "pai-5sr",
}


def tile_to_svg_id(tile: str) -> str | None:
    t = tile.strip()
    if t in TILE_ID_MAP:
        return TILE_ID_MAP[t]
    if re.match(r"^[1-9][mps]$", t):
        return f"pai-{t}"
    return None


def render_tile_svg(tile: str, size: str = "md", extra_cls: str = "") -> str:
    sid = tile_to_svg_id(tile)
    if not sid:
        return f"<code>{_esc(tile)}</code>"
    cls = f"tile tile-{size}" + (f" {extra_cls}" if extra_cls else "")
    return f'<svg class="{cls}" aria-label="{_esc(tile)}"><use class="face" href="#{sid}"></use></svg>'


def extract_tile_sprites(reports_dir: Path | None) -> str:
    """Extract the inset-shadow filter and #pai-* SVG sprite sheet from any mjai-reviewer HTML."""
    if reports_dir is None or not reports_dir.is_dir():
        return ""
    candidates = sorted(reports_dir.glob("*_mortal.html")) + sorted(reports_dir.glob("*.html"))
    for path in candidates:
        if path.name.startswith("portfolio_"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "id=pai-1m" not in text and 'id="pai-1m"' not in text:
            continue

        parts: list[str] = []
        fm = re.search(r"<svg[^>]*>\s*<defs>\s*<filter[^>]*id=[\"']?inset-shadow.*?</svg>", text, re.S)
        if fm:
            parts.append(fm.group(0))

        idx = text.find("id=pai-1m")
        if idx == -1:
            idx = text.find('id="pai-1m"')
        s1 = text.rfind("<svg", 0, idx)
        if s1 != -1:
            depth = 0
            pos = s1
            while pos < len(text):
                o = text.find("<svg", pos)
                c = text.find("</svg>", pos)
                if c == -1:
                    break
                if o != -1 and o < c:
                    depth += 1
                    pos = o + 4
                else:
                    depth -= 1
                    pos = c + 6
                    if depth == 0:
                        parts.append(text[s1:pos])
                        break
        if parts:
            return "\n".join(parts)
    return ""


def _render_hand_visual(it: CrossCheckItem, has_sprites: bool) -> str:
    if not has_sprites:
        melds_str = (
            " / ".join("[" + " ".join(m) + "]" for m in it.melds) if it.melds else "門前"
        )
        return (
            f'<div class="mc-hand">手牌: <code>{_esc(" ".join(it.hand))}</code> '
            f'<span class="muted">({_esc(melds_str)} / {_esc(it.trigger_label)})</span></div>'
        )

    hand_svgs = "".join(render_tile_svg(t, size="md") for t in it.hand)

    trigger_tile = extract_tile(it.trigger_label)
    trigger_prefix = it.trigger_label.replace(trigger_tile, "").strip() if trigger_tile else it.trigger_label
    trigger_html = ""
    if trigger_tile:
        trigger_html = (
            f'<div class="tile-group trigger-group">'
            f'  <span class="tile-caption">{_esc(trigger_prefix or "対象")}</span>'
            f'  <div class="tiles-row">{render_tile_svg(trigger_tile, size="md", extra_cls="tile-trigger")}</div>'
            f'</div>'
        )

    melds_html = ""
    if it.melds:
        meld_blocks = []
        for meld in it.melds:
            meld_blocks.append(
                '<div class="meld-box">'
                + "".join(render_tile_svg(t, size="sm") for t in meld)
                + "</div>"
            )
        melds_html = (
            f'<div class="tile-group melds-group">'
            f'  <span class="tile-caption">副露</span>'
            f'  <div class="tiles-row">{"".join(meld_blocks)}</div>'
            f'</div>'
        )

    return (
        f'<div class="hand-board">'
        f'  <div class="tile-group">'
        f'    <span class="tile-caption">手牌</span>'
        f'    <div class="tiles-row">{hand_svgs}</div>'
        f'  </div>'
        f'  {trigger_html}'
        f'  {melds_html}'
        f'</div>'
    )


def _render_action_with_tile(action: str | None, has_sprites: bool) -> str:
    if not action:
        return "-"
    if not has_sprites:
        return f"<strong>{_esc(action)}</strong>"
    tile = extract_tile(action)
    if tile and tile_to_svg_id(tile):
        return f"<strong>{_esc(action)}</strong> {render_tile_svg(tile, size='xs')}"
    return f"<strong>{_esc(action)}</strong>"


def _esc(val: object) -> str:
    return html.escape(str(val))


def _sev_badge(loss: float | None) -> str:
    if loss is None:
        return ""
    sev = classify_severity(loss, DEFAULT_S_THRESHOLD, DEFAULT_A_THRESHOLD)
    label = {"S": "🔴 S級", "A": "🟠 A級", "B": "B級"}[sev]
    return f'<span class="sev-badge sev-{sev}">{label}</span>'


def _build_bar_rows(
    stats: list[CategoryStat],
    value_attr: str = "loss_sum",
    highlight_max_avg: bool = False,
) -> str:
    if not stats:
        return "<p class='muted'>データなし</p>"
    max_val = max((getattr(s, value_attr) for s in stats), default=1.0) or 1.0
    max_avg = max((s.loss_avg for s in stats), default=0.0) if highlight_max_avg else -1.0

    rows = []
    for s in stats:
        val = getattr(s, value_attr)
        pct = min(100.0, max(2.0, val / max_val * 100.0)) if val > 0 else 0.0
        is_hot = highlight_max_avg and s.loss_avg == max_avg and s.count > 0
        bar_cls = "bar-fill bar-hot" if is_hot else "bar-fill"
        rows.append(
            f'<div class="bar-row">'
            f'  <div class="bar-label">{_esc(s.category)} <span class="muted">({s.count}件)</span></div>'
            f'  <div class="bar-track"><div class="{bar_cls}" style="width:{pct:.1f}%"></div></div>'
            f'  <div class="bar-val">計 <strong>{s.loss_sum:.1f}</strong> <span class="muted">(平均 {s.loss_avg:.2f})</span></div>'
            f'</div>'
        )
    return "\n".join(rows)


def _miai_pt_status(avg_pt: float) -> tuple[str, str, str]:
    """Return (grade_cls, short_label, badge_text) calibrated for East-only Miai C."""
    if avg_pt <= 0.050:
        return "gc-grade-S", "絶好調 (≤0.050)", "◎"
    if avg_pt <= 0.055:
        return "gc-grade-A", "合格ライン (≤0.055)", "○"
    if avg_pt <= 0.060:
        return "gc-grade-B", "標準圏 (0.055–0.060)", "△"
    return "gc-grade-D", "黄信号 (>0.060)", "!"


def _build_miai_pt_svg(games: list[GameRecord]) -> str:
    pts = [(i, g) for i, g in enumerate(games) if g.miai_avg_pt_loss is not None]
    if len(pts) < 2:
        return ""
    w, h = 680, 175
    pad_l, pad_r, pad_t, pad_b = 44, 62, 18, 26
    vals = [g.miai_avg_pt_loss for _, g in pts if g.miai_avg_pt_loss is not None]
    ymin = 0.0
    ymax = max(0.095, min(0.20, max(vals) + 0.01))

    def sx(idx: int) -> float:
        return pad_l + (idx / max(1, len(games) - 1)) * (w - pad_l - pad_r)

    def sy(val: float) -> float:
        clamped = min(ymax, max(ymin, val))
        return pad_t + (1.0 - (clamped - ymin) / (ymax - ymin)) * (h - pad_t - pad_b)

    # Reference threshold lines
    guides = []
    for lv, color, lbl, dash in (
        (0.055, "#059669", "合格 0.055", "4,3"),
        (0.060, "#d97706", "警戒 0.060", "4,3"),
        (0.080, "#dc2626", "復習 0.080", "2,3"),
    ):
        if ymin <= lv <= ymax:
            y = sy(lv)
            guides.append(
                f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" '
                f'stroke="{color}" stroke-width="1.2" stroke-dasharray="{dash}" opacity="0.85" />'
                f'<text x="{w - pad_r + 4}" y="{y + 3.5:.1f}" font-size="9.5" font-weight="700" fill="{color}">{lbl}</text>'
            )

    # Y-axis ticks
    ticks = []
    for tick in (0.00, 0.03, 0.06, 0.09, 0.12, 0.15):
        if ymin <= tick <= ymax:
            y = sy(tick)
            ticks.append(
                f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" stroke="#e2e8f0" stroke-width="0.8" />'
                f'<text x="{pad_l - 6}" y="{y + 3.5:.1f}" text-anchor="end" font-size="9.5" fill="#64748b">{tick:.2f}</text>'
            )

    # Raw polyline + 5-game moving average polyline
    raw_poly = " ".join(
        f"{sx(i):.1f},{sy(g.miai_avg_pt_loss):.1f}"
        for i, g in pts
        if g.miai_avg_pt_loss is not None
    )
    ma_points = []
    win = 5
    for k in range(len(pts)):
        sub = [pts[j][1].miai_avg_pt_loss for j in range(max(0, k - win + 1), k + 1)]
        sub_f = [v for v in sub if v is not None]
        if sub_f:
            ma_val = sum(sub_f) / len(sub_f)
            ma_points.append(f"{sx(pts[k][0]):.1f},{sy(ma_val):.1f}")
    ma_poly = " ".join(ma_points)

    circles = []
    for i, g in pts:
        assert g.miai_avg_pt_loss is not None
        cx, cy = sx(i), sy(g.miai_avg_pt_loss)
        if g.miai_avg_pt_loss >= 0.080:
            color = "#dc2626"
        elif g.miai_avg_pt_loss < 0.050:
            color = "#059669"
        else:
            color = "#2563eb"
        date_short = g.ref[:6]
        circles.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.2" fill="{color}" stroke="#fff" stroke-width="1.3">'
            f'<title>{_esc(g.ref)}: Miai {g.miai_avg_pt_loss:.4f}pt/打 ({g.rank}着 / S={g.miai_s_count} / 押引ミス={g.riichi_def_mistakes})</title></circle>'
        )
        if i == 0 or i == len(games) - 1 or i % max(1, len(games) // 6) == 0:
            circles.append(
                f'<text x="{cx:.1f}" y="{h - 6}" text-anchor="middle" font-size="9.5" fill="#64748b">{_esc(date_short)}</text>'
            )

    return (
        f'<div class="chart-wrap">'
        f'<div class="chart-title">Miai 一打平均 pt 損 推移（古い順 → 最新 ／ 青太線=5戦移動平均・低いほど良好）</div>'
        f'<svg viewBox="0 0 {w} {h}" class="spark-svg">'
        f'{"".join(ticks)}'
        f'{"".join(guides)}'
        f'<polyline fill="none" stroke="#94a3b8" stroke-width="1.4" opacity="0.7" points="{raw_poly}" />'
        f'<polyline fill="none" stroke="#2563eb" stroke-width="2.6" points="{ma_poly}" />'
        f'{"".join(circles)}'
        f'</svg></div>'
    )


def _build_rating_svg(games: list[GameRecord]) -> str:
    pts = [(i, g) for i, g in enumerate(games) if g.mortal_rating is not None]
    if len(pts) < 2:
        return ""
    w, h = 680, 150
    pad_l, pad_r, pad_t, pad_b = 38, 16, 16, 26
    ratings = [g.mortal_rating for _, g in pts if g.mortal_rating is not None]
    ymin = max(80.0, min(ratings) - 1.5)
    ymax = min(100.0, max(ratings) + 1.0)
    if ymax - ymin < 2.0:
        ymin, ymax = ymax - 2.0, ymax

    def sx(idx: int) -> float:
        return pad_l + (idx / max(1, len(games) - 1)) * (w - pad_l - pad_r)

    def sy(val: float) -> float:
        return pad_t + (1.0 - (val - ymin) / (ymax - ymin)) * (h - pad_t - pad_b)

    poly = " ".join(f"{sx(i):.1f},{sy(g.mortal_rating):.1f}" for i, g in pts if g.mortal_rating is not None)
    grid_lines = []
    for tick in (90.0, 92.0, 94.0, 96.0, 98.0):
        if ymin <= tick <= ymax:
            y = sy(tick)
            grid_lines.append(
                f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" stroke="#e2e8f0" stroke-dasharray="3,3" />'
                f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" font-size="10" fill="#64748b">{tick:.0f}</text>'
            )

    circles = []
    for i, g in pts:
        assert g.mortal_rating is not None
        cx, cy = sx(i), sy(g.mortal_rating)
        color = "#dc2626" if g.mortal_rating < 92.0 else ("#059669" if g.mortal_rating >= 95.0 else "#2563eb")
        date_short = g.ref[:6]
        circles.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="{color}" stroke="#fff" stroke-width="1.5">'
            f'<title>{_esc(g.ref)}: Rating {g.mortal_rating:.2f} ({g.rank}着)</title></circle>'
        )
        if i == 0 or i == len(games) - 1 or i % max(1, len(games) // 6) == 0:
            circles.append(
                f'<text x="{cx:.1f}" y="{h - 6}" text-anchor="middle" font-size="10" fill="#64748b">{_esc(date_short)}</text>'
            )

    return (
        f'<div class="chart-wrap">'
        f'<div class="chart-title">Mortal Rating 推移（古い順 → 最新）</div>'
        f'<svg viewBox="0 0 {w} {h}" class="spark-svg">'
        f'{"".join(grid_lines)}'
        f'<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{poly}" />'
        f'{"".join(circles)}'
        f'</svg></div>'
    )


def _render_discard_tile(dt: DiscardTile) -> str:
    cls_parts = ["river-tile"]
    if dt.tsumogiri:
        cls_parts.append("rt-tsumogiri")
    if dt.riichi:
        cls_parts.append("rt-riichi")
    if dt.called:
        cls_parts.append("rt-called")
    return render_tile_svg(dt.tile, size="rv", extra_cls=" ".join(cls_parts))


def _render_river_grid(river: list[DiscardTile]) -> str:
    """Render a 6-tile-per-row Mahjong river (overflowing 3rd row if >18)."""
    rows_html = []
    # Split into rows of 6; any tiles beyond 18 stay on the 3rd row
    chunks = [river[0:6], river[6:12], river[12:]]
    for chunk in chunks:
        if not chunk:
            continue
        rows_html.append(
            '<div class="mj-river-row">'
            + "".join(_render_discard_tile(dt) for dt in chunk)
            + "</div>"
        )
    return "".join(rows_html)


def _render_meld_info(meld: MeldInfo, size: str = "xs") -> str:
    tiles_html = []
    for i, t in enumerate(meld.tiles):
        is_side = meld.called_idx is not None and i == meld.called_idx
        extra = "meld-called-tile" if is_side else ""
        tiles_html.append(render_tile_svg(t, size=size, extra_cls=extra))
    return f'<div class="mj-meld-group">{"".join(tiles_html)}</div>'


def _render_seat_melds_html(melds: list[MeldInfo], size: str = "xs") -> str:
    if not melds:
        return ""
    return "".join(_render_meld_info(m, size=size) for m in melds)


def _render_concealed_backs(count: int, orientation: str) -> str:
    """Render face-down tile backs for an opponent's concealed hand."""
    cls = "mj-back-h" if orientation == "h" else "mj-back-v"
    return "".join(f'<span class="{cls}"></span>' for _ in range(max(0, count)))


def _render_table_and_hand(
    it: CrossCheckItem,
    snap: TableSnapshot | None,
    has_sprites: bool,
) -> str:
    if not has_sprites or snap is None:
        return _render_hand_visual(it, has_sprites=has_sprites)

    by_rel = {s.rel_label: s for s in snap.seats}
    kamicha = by_rel.get("上家")
    toimen = by_rel.get("対面")
    shimocha = by_rel.get("下家")
    self_s = by_rel.get("自分")

    def wind_cls(w: str) -> str:
        return "mj-wind mj-wind-east" if w == "東" else "mj-wind"

    def riichi_bar(active: bool, pos_cls: str) -> str:
        return f'<div class="mj-riichi-bar {pos_cls}"></div>' if active else ""

    # Dora indicator box (topbar)
    dora_ind = snap.dora_indicators or it.dora_tiles
    dora_label = "ドラ表示" if snap.dora_indicators else "ドラ"
    dora_svgs = "".join(render_tile_svg(t, size="xs") for t in dora_ind)

    own_melds: list[MeldInfo] = []
    if self_s and self_s.melds:
        own_melds = self_s.melds
    elif it.melds:
        own_melds = [MeldInfo("p", m, 0) for m in it.melds]

    # mjai-reviewer HTML often appends melded tiles to `it.hand` (leaving it at 13+ tiles).
    # Strip own_melds tiles from the end of `it.hand` so melds are never duplicated.
    display_hand = list(it.hand)
    if own_melds and len(display_hand) + 3 * len(own_melds) > 13:
        for meld in reversed(own_melds):
            for mt in reversed(meld.tiles):
                for rev_i in range(len(display_hand) - 1, -1, -1):
                    if display_hand[rev_i] == mt or display_hand[rev_i].replace("赤", "") == mt.replace("赤", ""):
                        display_hand.pop(rev_i)
                        break

    # Own hand + trigger + own melds
    hand_svgs = "".join(render_tile_svg(t, size="md") for t in display_hand)
    trigger_tile = extract_tile(it.trigger_label)
    trigger_prefix = (
        it.trigger_label.replace(trigger_tile, "").strip()
        if trigger_tile
        else it.trigger_label
    )
    trigger_html = ""
    if trigger_tile:
        trigger_html = (
            f'<div class="mj-trigger-wrap">'
            f'  <span class="mj-trigger-lbl">{_esc(trigger_prefix or "対象")}</span>'
            f'  {render_tile_svg(trigger_tile, size="md", extra_cls="tile-trigger")}'
            f'</div>'
        )

    own_melds_html = (
        f'<div class="mj-own-melds">{_render_seat_melds_html(own_melds, size="sm")}</div>'
        if own_melds
        else ""
    )

    # Opponent concealed hands (face-down backs)
    toimen_backs = _render_concealed_backs(toimen.concealed_count if toimen else 13, "h")
    kamicha_backs = _render_concealed_backs(kamicha.concealed_count if kamicha else 13, "v")
    shimocha_backs = _render_concealed_backs(shimocha.concealed_count if shimocha else 13, "v")

    # Opponent open melds in authentic Tenhou corners:
    # Toimen -> top-left (rotated 180deg), Kamicha -> bottom-left (rotated 90deg), Shimocha -> top-right (rotated -90deg)
    toimen_melds = (
        f'<div class="mj-corner-melds mj-cm-top">{_render_seat_melds_html(toimen.melds, size="xs")}</div>'
        if toimen and toimen.melds
        else ""
    )
    kamicha_melds = (
        f'<div class="mj-corner-melds mj-cm-left">{_render_seat_melds_html(kamicha.melds, size="xs")}</div>'
        if kamicha and kamicha.melds
        else ""
    )
    shimocha_melds = (
        f'<div class="mj-corner-melds mj-cm-right">{_render_seat_melds_html(shimocha.melds, size="xs")}</div>'
        if shimocha and shimocha.melds
        else ""
    )

    return (
        f'<div class="mj-table-frame">'
        f'  <div class="mj-topbar">'
        f'    <div class="mj-topbar-dora"><span class="mj-dora-lbl">{dora_label}</span>{dora_svgs}</div>'
        f'    <div class="mj-topbar-legend">薄色=ツモ切 ／ 横向=立直・鳴き牌 ／ 破線=鳴かれ</div>'
        f'  </div>'
        f'  <div class="mj-table-scroll">'
        f'    <div class="mj-table-surface">'
        f'      <div class="mj-backs mj-backs-top" title="対面 手牌{toimen.concealed_count if toimen else 13}枚">{toimen_backs}</div>'
        f'      <div class="mj-backs mj-backs-left" title="上家 手牌{kamicha.concealed_count if kamicha else 13}枚">{kamicha_backs}</div>'
        f'      <div class="mj-backs mj-backs-right" title="下家 手牌{shimocha.concealed_count if shimocha else 13}枚">{shimocha_backs}</div>'
        f'      {toimen_melds}'
        f'      {kamicha_melds}'
        f'      {shimocha_melds}'
        f'      <div class="mj-river mj-river-top">{_render_river_grid(toimen.river if toimen else [])}</div>'
        f'      <div class="mj-river mj-river-left">{_render_river_grid(kamicha.river if kamicha else [])}</div>'
        f'      <div class="mj-river mj-river-right">{_render_river_grid(shimocha.river if shimocha else [])}</div>'
        f'      <div class="mj-river mj-river-bottom">{_render_river_grid(self_s.river if self_s else [])}</div>'
        f'      <div class="mj-center">'
        f'        {riichi_bar(bool(toimen and toimen.is_riichi), "rb-top")}'
        f'        {riichi_bar(bool(kamicha and kamicha.is_riichi), "rb-left")}'
        f'        {riichi_bar(bool(shimocha and shimocha.is_riichi), "rb-right")}'
        f'        {riichi_bar(bool(self_s and self_s.is_riichi), "rb-bottom")}'
        f'        <div class="mj-c-top">'
        f'          <span class="{wind_cls(toimen.wind if toimen else "")}">{_esc(toimen.wind if toimen else "")}</span>'
        f'          <span class="mj-c-score">{toimen.score if toimen else 0:,}</span>'
        f'          <span class="mj-c-who">対面</span>'
        f'        </div>'
        f'        <div class="mj-c-mid">'
        f'          <div class="mj-c-side mj-c-left">'
        f'            <span class="{wind_cls(kamicha.wind if kamicha else "")}">{_esc(kamicha.wind if kamicha else "")}</span>'
        f'            <span class="mj-c-score">{kamicha.score if kamicha else 0:,}</span>'
        f'          </div>'
        f'          <div class="mj-c-kyoku">'
        f'            <div class="mj-c-kname">{_esc(snap.kyoku_label or it.kyoku_label)}</div>'
        f'            <div class="mj-c-sticks">本{snap.honba} / 供{snap.riichi_sticks}</div>'
        f'          </div>'
        f'          <div class="mj-c-side mj-c-right">'
        f'            <span class="{wind_cls(shimocha.wind if shimocha else "")}">{_esc(shimocha.wind if shimocha else "")}</span>'
        f'            <span class="mj-c-score">{shimocha.score if shimocha else 0:,}</span>'
        f'          </div>'
        f'        </div>'
        f'        <div class="mj-c-bottom">'
        f'          <span class="{wind_cls(self_s.wind if self_s else "")}">{_esc(self_s.wind if self_s else "")}</span>'
        f'          <span class="mj-c-score">{self_s.score if self_s else 0:,}</span>'
        f'          <span class="mj-c-who mj-c-self">自分</span>'
        f'        </div>'
        f'      </div>'
        f'    </div>'
        f'  </div>'
        f'  <div class="mj-hand-bar">'
        f'    <div class="mj-hand-left">'
        f'      <div class="tiles-row">{hand_svgs}</div>'
        f'      {trigger_html}'
        f'    </div>'
        f'    {own_melds_html}'
        f'  </div>'
        f'</div>'
    )


def _render_mistake_cards(
    items: Iterable[CrossCheckItem],
    prefix: str,
    has_sprites: bool = False,
    reconstructor: SnapshotReconstructor | None = None,
) -> str:
    cards = []
    for idx, it in enumerate(items, start=1):
        loss = it.mortal_loss
        sev = classify_severity(loss, DEFAULT_S_THRESHOLD, DEFAULT_A_THRESHOLD) if loss is not None else "B"
        if has_sprites and it.dora_tiles:
            dora_html = "".join(render_tile_svg(t, size="xs") for t in it.dora_tiles)
        else:
            dora_html = f"<code>{_esc(', '.join(it.dora_tiles) if it.dora_tiles else '-')}</code>"
        riichi_str = ", ".join(it.riichi_players) if it.riichi_players else "なし"
        score_str = f"{it.scores[it.player_seat]:,}点" if it.player_seat < len(it.scores) else "-"
        loss_str = f"{loss:.2f}" if loss is not None else "-"
        ako_note = ""
        if it.ako_action is not None:
            dealin_note = ""
            if it.ako_player_dealin is not None and it.ako_ai_dealin is not None:
                dealin_note = f" / 放銃率 自分 {it.ako_player_dealin:.1f}% vs AI {it.ako_ai_dealin:.1f}%"
            ako_note = f'<div class="m-sub">参考 (akochanもNG): 推奨 <strong>{_esc(it.ako_action)}</strong>{dealin_note}</div>'
        shape_note = ""
        if it.player_shape or it.mortal_shape:
            shape_note = (
                f'<div class="m-shape">'
                f'<span>自分: {_esc(it.player_shape or "-")}</span>'
                f'<span>Mortal: {_esc(it.mortal_shape or "-")}</span>'
                f'</div>'
            )

        snap = (
            reconstructor.get_snapshot(
                it.ref, it.kyoku_label, it.turn_num, it.trigger_label, it.player_seat
            )
            if reconstructor is not None
            else None
        )
        board_html = _render_table_and_hand(it, snap, has_sprites=has_sprites)

        miai_badge = ""
        miai_note = ""
        if it.miai_verdict:
            vmap = {
                "both_agree_same": ("verdict-both", "🔴 両AI共通NG"),
                "both_reject_diff": ("verdict-diff", "🟡 両AI別案"),
                "miai_supports_player": ("verdict-ok", "🟢 Miai実戦支持"),
            }
            vcls, vlbl = vmap.get(it.miai_verdict, ("", it.miai_verdict))
            miai_badge = f'<span class="verdict-badge {vcls}">{vlbl}</span>'
            pt_s = f"pt損 {it.miai_pt_loss:.3f}" if it.miai_pt_loss is not None else ""
            act_s = f"Miai推奨: <strong>{_esc(it.miai_action)}</strong>" if it.miai_action else ""
            ap_s = f"実戦支持率 {it.miai_actual_prob * 100:.1f}%" if it.miai_actual_prob is not None else ""
            parts_m = [p for p in (act_s, pt_s, ap_s) if p]
            if parts_m:
                miai_note = f'<div class="m-sub">Miai C: {" / ".join(parts_m)}</div>'

        loss_header = f'Q損 <strong>{loss_str}</strong>'
        if it.miai_pt_loss is not None:
            loss_header = f'Miai pt損 <strong>{it.miai_pt_loss:.3f}</strong> <span class="muted">(Mortal Q損 {loss_str})</span>'

        cards.append(
            f'<div class="mistake-card mc-{sev}">'
            f'  <div class="mc-head">'
            f'    <div>{_sev_badge(loss)}{miai_badge}<strong>{prefix}{idx}</strong> '
            f'      <span class="cat-pill">{_esc(it.category)}</span> '
            f'      <a href="{_esc(it.ref)}_mortal.html" class="game-link">{_esc(it.ref[:15])}…</a> '
            f'      {_esc(it.kyoku_label)} {_esc(it.turn_label)}'
            f'    </div>'
            f'    <div class="mc-loss">{loss_header}</div>'
            f'  </div>'
            f'  <div class="mc-meta">'
            f'    {it.player_rank}着 {_esc(it.player_wind)}家 ({score_str}) / ドラ: {dora_html} / 局内リーチ: {_esc(riichi_str)} / 結果: {_esc(it.end_status)}'
            f'  </div>'
            f'  {board_html}'
            f'  <div class="mc-compare">'
            f'    <span class="act-player">自分: {_render_action_with_tile(it.player_action, has_sprites)}</span>'
            f'    <span class="act-arrow">→</span>'
            f'    <span class="act-ai">Mortal: {_render_action_with_tile(it.mortal_action, has_sprites)}</span>'
            f'  </div>'
            f'  {miai_note}'
            f'  {shape_note}'
            f'  {ako_note}'
            f'</div>'
        )
    return "\n".join(cards) if cards else "<p class='muted'>該当局面なし</p>"


def render_portfolio_html(
    pa: PortfolioAnalysis,
    llm_commentary: str | None = None,
    reports_dir: Path | None = None,
    inbox_dir: Path | None = None,
) -> str:
    sprites_svg = extract_tile_sprites(reports_dir)
    has_sprites = bool(sprites_svg)
    reconstructor = SnapshotReconstructor(inbox_dir) if inbox_dir is not None else None
    b = pa.basic
    m = pa.mortal
    avg_rating = m.avg_rating if m else None
    grade, grade_label = rating_to_grade(avg_rating)
    rating_disp = f"{avg_rating:.2f}" if avg_rating is not None else "N/A"
    match_rate_disp = f"{m.match_rate_pct:.1f}%" if m else "N/A"
    avg_loss_per_dec = (m.total_loss / m.total_entries) if (m and m.total_entries > 0) else 0.0

    agari_pct = (b.agari / b.kyokus * 100.0) if b.kyokus else 0.0
    houjuu_pct = (b.houjuu / b.kyokus * 100.0) if b.kyokus else 0.0
    riichi_pct = (b.riichi / b.kyokus * 100.0) if b.kyokus else 0.0
    furo_pct = (b.furo / b.kyokus * 100.0) if b.kyokus else 0.0
    rank_dist = f"{b.ranks[1]}-{b.ranks[2]}-{b.ranks[3]}-{b.ranks[4]}"

    # Count S/A from top items & categories
    s_in_top = sum(1 for x in pa.top_mortal_mistakes if (x.mortal_loss or 0.0) >= DEFAULT_S_THRESHOLD)
    mi = pa.miai

    # Scorecard HTML (Miai C primary when available, Mortal fallback otherwise)
    if mi is not None:
        m_grade_cls, m_status_lbl, m_badge_char = _miai_pt_status(mi.avg_pt_loss)
        rd_cls = "kpi-bad" if mi.riichi_def_per_game > 0.70 else ("kpi-good" if mi.riichi_def_per_game <= 0.50 else "")
        sa_cls = "kpi-bad" if mi.sa_rate_pct >= 10.0 else ("kpi-good" if mi.sa_rate_pct < 9.5 else "")
        s_cls = "kpi-bad" if mi.avg_s_per_game >= 3.5 else ("kpi-good" if mi.avg_s_per_game < 3.0 else "")
        scorecard_title = f"1. 総合スコアカード（Miai {mi.bot} 東風メイン ＋ Mortal クロスチェック）"
        scorecard_inner = (
            f'<div class="scorecard">'
            f'  <div class="grade-wrap">'
            f'    <div class="grade-badge {m_grade_cls}">{m_badge_char}</div>'
            f'    <div>'
            f'      <div class="rating-big">{mi.avg_pt_loss:.4f}<small> pt/打</small></div>'
            f'      <div class="muted">Miai 一打平均pt損・<strong>{_esc(m_status_lbl)}</strong></div>'
            f'      <div class="muted">中央値 {mi.median_pt_loss:.4f} / 1戦計 {mi.avg_total_pt_loss:.2f}pt</div>'
            f'    </div>'
            f'  </div>'
            f'  <div class="kpi-grid">'
            f'    <div class="kpi {rd_cls}"><span class="kpi-label">対リーチ押し引きミス / 戦</span><span class="kpi-val">{mi.riichi_def_per_game:.2f} <small class="muted">(計{mi.riichi_def_total}件 / 目安≤0.50)</small></span></div>'
            f'    <div class="kpi {sa_cls}"><span class="kpi-label">Miai S+A 悪手率</span><span class="kpi-val">{mi.sa_rate_pct:.2f}% <small class="muted">(目安&lt;9.5%)</small></span></div>'
            f'    <div class="kpi {s_cls}"><span class="kpi-label">Miai S級ミス / 戦</span><span class="kpi-val">{mi.avg_s_per_game:.2f} <small class="muted">(目安&lt;3.0)</small></span></div>'
            f'    <div class="kpi"><span class="kpi-label">🔴 両AI共通NG / 戦</span><span class="kpi-val">{mi.common_ng_per_game:.2f} <small class="muted">(計{mi.common_ng_total}件)</small></span></div>'
            f'    <div class="kpi"><span class="kpi-label">要復習対局 (≥0.080pt/打)</span><span class="kpi-val">{mi.worst_games_count} / {mi.games_analyzed}戦</span></div>'
            f'    <div class="kpi"><span class="kpi-label">平均着順 ({rank_dist})</span><span class="kpi-val">{b.avg_rank:.2f}</span></div>'
            f'    <div class="kpi"><span class="kpi-label">和了率 / 放銃率</span><span class="kpi-val">{agari_pct:.1f}% / {houjuu_pct:.1f}%</span></div>'
            f'    <div class="kpi"><span class="kpi-label">参考: Miai一致率 / Mortal</span><span class="kpi-val">{mi.match_rate_pct:.1f}% / {rating_disp}</span></div>'
            f'  </div>'
            f'</div>'
            f'<div class="guide-bar">'
            f'  <strong>目安:</strong> 移動平均の一打pt損 <strong>≤0.055</strong> 合格・<strong>&gt;0.060</strong> 黄信号 ／ 単戦 <strong>≥0.080</strong> は優先復習。一致率は微差に左右されるため補助指標とし、<strong>押し引きミス・S級・両AI共通NG</strong>の削減を優先。'
            f'</div>'
        )
    else:
        scorecard_title = "1. 総合スコアカード（Mortal 東風特化）"
        scorecard_inner = (
            f'<div class="scorecard">'
            f'  <div class="grade-wrap">'
            f'    <div class="grade-badge gc-grade-{grade}">{grade}</div>'
            f'    <div>'
            f'      <div class="rating-big">{rating_disp}<small> / 100</small></div>'
            f'      <div class="muted">平均 Mortal Rating・{_esc(grade_label)}</div>'
            f'    </div>'
            f'  </div>'
            f'  <div class="kpi-grid">'
            f'    <div class="kpi"><span class="kpi-label">Mortal 一致率</span><span class="kpi-val">{match_rate_disp}</span></div>'
            f'    <div class="kpi"><span class="kpi-label">1打平均 Qロス</span><span class="kpi-val">{avg_loss_per_dec:.3f}</span></div>'
            f'    <div class="kpi"><span class="kpi-label">平均着順 ({rank_dist})</span><span class="kpi-val">{b.avg_rank:.2f}</span></div>'
            f'    <div class="kpi"><span class="kpi-label">和了率 / 平均打点</span><span class="kpi-val">{agari_pct:.1f}% / {b.avg_agari_points:,.0f}</span></div>'
            f'    <div class="kpi"><span class="kpi-label">放銃率 / 平均打点</span><span class="kpi-val">{houjuu_pct:.1f}% / {b.avg_houjuu_points:,.0f}</span></div>'
            f'    <div class="kpi"><span class="kpi-label">立直率 / 副露率</span><span class="kpi-val">{riichi_pct:.1f}% / {furo_pct:.1f}%</span></div>'
            f'  </div>'
            f'</div>'
        )

    # Trend cards (fix key mismatch: "前半"/"後半" as well as legacy "first_half"/"second_half")
    trend_html = ""
    fh = pa.trend.get("前半") or pa.trend.get("first_half")
    sh = pa.trend.get("後半") or pa.trend.get("second_half")
    if fh and sh:
        if "miai_avg_pt_loss" in fh and "miai_avg_pt_loss" in sh:
            pt_diff = sh["miai_avg_pt_loss"] - fh["miai_avg_pt_loss"]
            sa_diff = sh.get("miai_sa_rate", 0.0) - fh.get("miai_sa_rate", 0.0)
            rd_diff = sh.get("riichi_def_per_game", 0.0) - fh.get("riichi_def_per_game", 0.0)
            pt_cls = "delta-good" if pt_diff <= 0 else "delta-bad"
            sa_cls_d = "delta-good" if sa_diff <= 0 else "delta-bad"
            rd_cls_d = "delta-good" if rd_diff <= 0 else "delta-bad"
            trend_html = (
                f'<div class="trend-grid">'
                f'  <div class="trend-box">'
                f'    <div class="muted">前半 ({int(fh["games"])}戦)</div>'
                f'    <div>Miai <strong>{fh["miai_avg_pt_loss"]:.4f}</strong>pt/打 / S+A <strong>{fh.get("miai_sa_rate", 0.0):.2f}%</strong> / 押引 <strong>{fh.get("riichi_def_per_game", 0.0):.2f}</strong> / 着順 {fh["avg_rank"]:.2f}</div>'
                f'  </div>'
                f'  <div class="trend-box">'
                f'    <div class="muted">後半 ({int(sh["games"])}戦)</div>'
                f'    <div>Miai <strong>{sh["miai_avg_pt_loss"]:.4f}</strong>pt/打 (<span class="{pt_cls}">{pt_diff:+.4f}</span>) / S+A <strong>{sh.get("miai_sa_rate", 0.0):.2f}%</strong> (<span class="{sa_cls_d}">{sa_diff:+.2f}pt</span>) / 押引 <strong>{sh.get("riichi_def_per_game", 0.0):.2f}</strong> (<span class="{rd_cls_d}">{rd_diff:+.2f}</span>) / 着順 {sh["avg_rank"]:.2f}</div>'
                f'  </div>'
                f'</div>'
            )
        else:
            mr_diff = sh["mortal_match_rate"] - fh["mortal_match_rate"]
            rt_diff = sh["mortal_avg_rating"] - fh["mortal_avg_rating"]
            trend_html = (
                f'<div class="trend-grid">'
                f'  <div class="trend-box">'
                f'    <div class="muted">前半 ({int(fh["games"])}戦)</div>'
                f'    <div>Rating <strong>{fh["mortal_avg_rating"]:.2f}</strong> / 一致率 <strong>{fh["mortal_match_rate"]:.1f}%</strong> / 平均着順 {fh["avg_rank"]:.2f}</div>'
                f'  </div>'
                f'  <div class="trend-box">'
                f'    <div class="muted">後半 ({int(sh["games"])}戦)</div>'
                f'    <div>Rating <strong>{sh["mortal_avg_rating"]:.2f}</strong> ({rt_diff:+.2f}) / 一致率 <strong>{sh["mortal_match_rate"]:.1f}%</strong> ({mr_diff:+.1f}pt) / 平均着順 {sh["avg_rank"]:.2f}</div>'
                f'  </div>'
                f'</div>'
            )

    # Bias comparisons
    bias_html = ""
    if m:
        db = m.discard_bias
        num_vs_h = db.get("player_num_vs_ai_honor", 0)
        h_vs_num = db.get("player_honor_vs_ai_num", 0)
        mid_vs_t = db.get("player_mid_vs_ai_terminal", 0)
        t_vs_mid = db.get("player_terminal_vs_ai_mid", 0)

        overcall_cnt = sum(c.count for c in m.categories if "鳴きすぎ" in c.category)
        passcall_cnt = sum(c.count for c in m.categories if "鳴きスルー" in c.category)

        def pair_bar(title: str, left_label: str, left_v: int, right_label: str, right_v: int) -> str:
            tot = max(1, left_v + right_v)
            lp = left_v / tot * 100.0
            rp = right_v / tot * 100.0
            return (
                f'<div class="bias-item">'
                f'  <div class="bias-title">{_esc(title)}</div>'
                f'  <div class="bias-labels"><span>{_esc(left_label)}: <strong>{left_v}回</strong></span><span>{_esc(right_label)}: <strong>{right_v}回</strong></span></div>'
                f'  <div class="dual-bar">'
                f'    <div class="dual-left" style="width:{lp:.1f}%"></div>'
                f'    <div class="dual-right" style="width:{rp:.1f}%"></div>'
                f'  </div>'
                f'</div>'
            )

        bias_html = (
            '<div class="bias-grid">'
            + pair_bar("数牌 vs 字牌の切り順", "自分:数牌 / AI:字牌", num_vs_h, "自分:字牌 / AI:数牌", h_vs_num)
            + pair_bar("中張牌 vs 1・9牌の切り順", "自分:中張 / AI:1・9", mid_vs_t, "自分:1・9 / AI:中張", t_vs_mid)
            + pair_bar("鳴き判断の偏り", "鳴きすぎ (AIスルー)", overcall_cnt, "鳴きスルー (AI鳴き)", passcall_cnt)
            + "</div>"
        )

    # Game-by-game table (newest first)
    game_rows = []
    for g in reversed(pa.games):
        g_grade, _ = rating_to_grade(g.mortal_rating)
        g_rt = f"{g.mortal_rating:.2f}" if g.mortal_rating is not None else "-"
        rank_cls = f"rank-pill rank-{g.rank}"
        if mi is not None:
            if g.miai_avg_pt_loss is not None:
                if g.miai_avg_pt_loss >= 0.080:
                    pt_html = f'<strong class="pt-bad">{g.miai_avg_pt_loss:.4f}</strong> <span class="review-pill">要復習</span>'
                elif g.miai_avg_pt_loss < 0.050:
                    pt_html = f'<strong class="pt-good">{g.miai_avg_pt_loss:.4f}</strong>'
                else:
                    pt_html = f'<strong>{g.miai_avg_pt_loss:.4f}</strong>'
                sa_html = f'S:{g.miai_s_count} / {g.miai_sa_rate:.1f}%' if g.miai_sa_rate is not None else f'S:{g.miai_s_count}'
            else:
                pt_html = "-"
                sa_html = "-"
            rd_html = (
                f'<strong class="pt-bad">{g.riichi_def_mistakes}</strong>'
                if g.riichi_def_mistakes >= 2
                else str(g.riichi_def_mistakes)
            )
            cng_html = str(g.miai_common_ng) if g.miai_common_ng is not None else "-"
            game_rows.append(
                f'<tr>'
                f'  <td><a href="{_esc(g.ref)}_mortal.html" class="game-link">{_esc(g.ref)}</a></td>'
                f'  <td><span class="{rank_cls}">{g.rank}着</span> ({g.final_score:,})</td>'
                f'  <td>{pt_html}</td>'
                f'  <td>{sa_html}</td>'
                f'  <td>{rd_html}</td>'
                f'  <td>{cng_html}</td>'
                f'  <td><span class="mini-grade gc-grade-{g_grade}">{g_grade}</span> {g_rt}</td>'
                f'</tr>'
            )
        else:
            g_mr = (
                f"{(g.mortal_entries - g.mortal_mistakes) / g.mortal_entries * 100.0:.1f}%"
                if g.mortal_entries > 0
                else "-"
            )
            g_avg_loss = (g.mortal_qloss_sum / g.mortal_entries) if g.mortal_entries > 0 else 0.0
            game_rows.append(
                f'<tr>'
                f'  <td><a href="{_esc(g.ref)}_mortal.html" class="game-link">{_esc(g.ref)}</a></td>'
                f'  <td><span class="{rank_cls}">{g.rank}着</span> ({g.final_score:,})</td>'
                f'  <td><span class="mini-grade gc-grade-{g_grade}">{g_grade}</span> <strong>{g_rt}</strong></td>'
                f'  <td>{g_mr} <span class="muted">({g.mortal_entries - g.mortal_mistakes}/{g.mortal_entries})</span></td>'
                f'  <td>{g.mortal_qloss_sum:.1f} <span class="muted">({g_avg_loss:.3f}/打)</span></td>'
                f'</tr>'
            )

    table_head_html = (
        "<tr><th>対局 ID（新しい順）</th><th>着順（最終点）</th><th>Miai 一打pt損</th><th>S級 / S+A率</th><th>押引ミス</th><th>両AI共通NG</th><th>参考 Mortal</th></tr>"
        if mi is not None
        else "<tr><th>対局 ID（新しい順）</th><th>着順（最終点）</th><th>Mortal Rating</th><th>一致率</th><th>Qロス計 (平均/打)</th></tr>"
    )
    trend_chart_html = _build_miai_pt_svg(pa.games) if mi is not None else _build_rating_svg(pa.games)

    if pa.top_miai_common_ng:
        mistakes_section_html = (
            f'<section class="card">'
            f'  <h2>6. 🔴 両AI共通NG ワースト局面 TOP{len(pa.top_miai_common_ng)}（Miai × Mortal 共通悪手・最優先の復習対象）</h2>'
            f'  {_render_mistake_cards(pa.top_miai_common_ng, "X", has_sprites=has_sprites, reconstructor=reconstructor)}'
            f'</section>'
            f'<section class="card">'
            f'  <details>'
            f'    <summary>6b. Mortal 単独ワースト局面 TOP{len(pa.top_mortal_mistakes)}（うち 🔴 S級 {s_in_top}件）</summary>'
            f'    {_render_mistake_cards(pa.top_mortal_mistakes, "M", has_sprites=has_sprites, reconstructor=reconstructor)}'
            f'  </details>'
            f'</section>'
        )
    else:
        mistakes_section_html = (
            f'<section class="card">'
            f'  <h2>6. Mortal ワースト局面 TOP{len(pa.top_mortal_mistakes)}（うち 🔴 S級 {s_in_top}件）</h2>'
            f'  {_render_mistake_cards(pa.top_mortal_mistakes, "M", has_sprites=has_sprites, reconstructor=reconstructor)}'
            f'</section>'
        )

    llm_block = ""
    if llm_commentary:
        llm_block = (
            f'<section class="card llm-card">'
            f'<h2>🎓 Gemini 複数試合総合診断</h2>'
            f'<pre class="llm-text">{_esc(llm_commentary.strip())}</pre>'
            f'</section>'
        )

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>麻雀 横断分析ダッシュボード（{_esc(pa.player_name)} / {b.games}試合）</title>
<style>
  :root {{
    --bg: #f1f5f9;
    --card: #ffffff;
    --text: #0f172a;
    --muted: #64748b;
    --border: #e2e8f0;
    --blue: #2563eb;
    --red: #dc2626;
    --amber: #d97706;
    --green: #059669;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 24px 16px 48px;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", "Noto Sans JP", sans-serif;
    line-height: 1.6;
  }}
  .container {{ max-width: 1040px; margin: 0 auto; }}
  header {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 16px;
  }}
  header h1 {{ margin: 0; font-size: 1.45rem; color: #0f172a; }}
  .muted {{ color: var(--muted); font-size: 0.86rem; }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 20px;
    margin-bottom: 18px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
  }}
  .card h2 {{
    margin: 0 0 12px 0;
    font-size: 1.08rem;
    color: #1e293b;
    border-bottom: 1px solid #f1f5f9;
    padding-bottom: 6px;
  }}
  .scorecard {{
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    align-items: center;
  }}
  .grade-wrap {{
    display: flex;
    align-items: center;
    gap: 12px;
    padding-right: 18px;
    border-right: 1px solid var(--border);
  }}
  .grade-badge {{
    width: 60px;
    height: 60px;
    border-radius: 14px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 2rem;
    font-weight: 800;
    color: #fff;
  }}
  .mini-grade {{
    display: inline-block;
    width: 22px;
    height: 22px;
    line-height: 22px;
    text-align: center;
    border-radius: 6px;
    font-size: 0.78rem;
    font-weight: 800;
    color: #fff;
    margin-right: 4px;
  }}
  .gc-grade-S {{ background: linear-gradient(135deg, #2563eb, #7c3aed); }}
  .gc-grade-A {{ background: linear-gradient(135deg, #059669, #10b981); }}
  .gc-grade-B {{ background: linear-gradient(135deg, #0284c7, #38bdf8); }}
  .gc-grade-C {{ background: linear-gradient(135deg, #d97706, #f59e0b); }}
  .gc-grade-D {{ background: linear-gradient(135deg, #dc2626, #ef4444); }}
  .gc-grade-- {{ background: #64748b; }}
  .rating-big {{ font-size: 1.7rem; font-weight: 800; line-height: 1.2; }}
  .rating-big small {{ font-size: 0.85rem; color: var(--muted); font-weight: 600; }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
    gap: 10px;
    flex: 1;
  }}
  .kpi {{
    background: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 12px;
  }}
  .kpi.kpi-good {{ background: #f0fdf4; border-color: #86efac; }}
  .kpi.kpi-bad {{ background: #fef2f2; border-color: #fca5a5; }}
  .kpi-label {{ font-size: 0.75rem; color: var(--muted); display: block; }}
  .kpi-val {{ font-size: 1.05rem; font-weight: 700; }}
  .guide-bar {{
    margin-top: 12px;
    padding: 8px 12px;
    background: #f8fafc;
    border-left: 3px solid var(--blue);
    border-radius: 6px;
    font-size: 0.82rem;
    color: #334155;
  }}
  .delta-good {{ color: var(--green); font-weight: 700; }}
  .delta-bad {{ color: var(--red); font-weight: 700; }}
  .pt-good {{ color: var(--green); }}
  .pt-bad {{ color: var(--red); }}
  .review-pill {{
    display: inline-block;
    padding: 0 6px;
    border-radius: 999px;
    background: #fee2e2;
    color: #b91c1c;
    font-size: 0.7rem;
    font-weight: 700;
    margin-left: 4px;
  }}
  .verdict-badge {{
    display: inline-block;
    padding: 1px 8px;
    border-radius: 999px;
    font-size: 0.74rem;
    font-weight: 700;
    margin-right: 6px;
  }}
  .verdict-both {{ background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }}
  .verdict-diff {{ background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }}
  .verdict-ok {{ background: #dcfce7; color: #166534; border: 1px solid #86efac; }}
  .two-col {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 18px;
  }}
  .bar-row {{
    display: grid;
    grid-template-columns: 180px 1fr 140px;
    align-items: center;
    gap: 10px;
    margin: 8px 0;
    font-size: 0.88rem;
  }}
  .bar-track {{
    background: #e2e8f0;
    height: 12px;
    border-radius: 999px;
    overflow: hidden;
  }}
  .bar-fill {{
    height: 100%;
    background: linear-gradient(90deg, #3b82f6, #2563eb);
    border-radius: 999px;
  }}
  .bar-fill.bar-hot {{
    background: linear-gradient(90deg, #f97316, #dc2626);
  }}
  .bar-val {{ text-align: right; white-space: nowrap; }}
  .bias-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 14px;
    margin-top: 12px;
  }}
  .bias-item {{
    background: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
  }}
  .bias-title {{ font-weight: 700; font-size: 0.88rem; margin-bottom: 4px; }}
  .bias-labels {{
    display: flex;
    justify-content: space-between;
    font-size: 0.8rem;
    margin-bottom: 6px;
  }}
  .dual-bar {{
    display: flex;
    height: 10px;
    border-radius: 999px;
    overflow: hidden;
    background: #e2e8f0;
  }}
  .dual-left {{ background: #ef4444; }}
  .dual-right {{ background: #3b82f6; }}
  .trend-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 12px;
    margin-bottom: 12px;
  }}
  .trend-box {{
    background: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 0.9rem;
  }}
  .chart-wrap {{ margin: 10px 0 14px; }}
  .chart-title {{ font-size: 0.82rem; color: var(--muted); margin-bottom: 4px; }}
  .spark-svg {{ width: 100%; height: auto; background: #fafcff; border: 1px solid #e2e8f0; border-radius: 8px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ background: #f8fafc; color: var(--muted); font-weight: 600; }}
  .game-link {{ color: var(--blue); text-decoration: none; font-weight: 600; }}
  .game-link:hover {{ text-decoration: underline; }}
  .rank-pill {{
    display: inline-block;
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 700;
  }}
  .rank-1 {{ background: #dcfce7; color: #15803d; }}
  .rank-2 {{ background: #e0f2fe; color: #0369a1; }}
  .rank-3 {{ background: #fef3c7; color: #b45309; }}
  .rank-4 {{ background: #fee2e2; color: #b91c1c; }}
  .mistake-card {{
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
    margin: 10px 0;
    background: #fff;
  }}
  .mistake-card.mc-S {{
    background: #fef2f2;
    border: 2px solid var(--red);
  }}
  .mistake-card.mc-A {{
    background: #fffbeb;
    border: 1px solid #fcd34d;
    border-left: 4px solid var(--amber);
  }}
  .mc-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 6px;
  }}
  .mc-loss {{ font-size: 0.95rem; color: #991b1b; }}
  .sev-badge {{
    display: inline-block;
    padding: 1px 8px;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 800;
    margin-right: 6px;
  }}
  .sev-S {{ background: var(--red); color: #fff; }}
  .sev-A {{ background: var(--amber); color: #fff; }}
  .sev-B {{ background: #64748b; color: #fff; }}
  .cat-pill {{
    display: inline-block;
    padding: 1px 8px;
    border-radius: 6px;
    background: #e2e8f0;
    color: #334155;
    font-size: 0.76rem;
    margin: 0 4px;
  }}
  .mc-meta {{ font-size: 0.82rem; color: #475569; margin-bottom: 4px; }}
  .mc-hand {{ font-size: 0.88rem; margin-bottom: 6px; }}
  code {{
    background: #f1f5f9;
    padding: 2px 6px;
    border-radius: 4px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 0.86rem;
  }}
  .mc-compare {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    font-size: 0.95rem;
    margin-bottom: 4px;
  }}
  .act-player {{ color: #b91c1c; }}
  .act-ai {{ color: #1d4ed8; }}
  .act-arrow {{ color: var(--muted); }}
  .m-shape {{
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-size: 0.8rem;
    color: #334155;
    background: rgba(255,255,255,0.7);
    padding: 4px 8px;
    border-radius: 6px;
  }}
  .m-sub {{ font-size: 0.8rem; color: #475569; margin-top: 4px; }}
  details summary {{ cursor: pointer; font-weight: 700; color: #1e293b; padding: 4px 0; }}
  .llm-text {{
    white-space: pre-wrap;
    font-family: inherit;
    margin: 0;
    font-size: 0.92rem;
    line-height: 1.7;
  }}
  .tile {{
    vertical-align: middle;
    display: inline-block;
    flex-shrink: 0;
  }}
  .tile .face {{
    filter: url(#inset-shadow);
    fill: #f8f8f5;
  }}
  .tile-md {{ width: 32px; height: 45px; }}
  .tile-sm {{ width: 26px; height: 36px; }}
  .tile-xs {{ width: 20px; height: 28px; margin-left: 2px; }}
  .tile-rv {{ width: 21px; height: 29px; }}
  .tile-trigger {{
    outline: 2px solid #f59e0b;
    border-radius: 4px;
  }}
  .mj-table-frame {{
    margin: 8px 0 10px;
    border-radius: 10px;
    border: 4px solid #784421;
    background: radial-gradient(ellipse at center, #1b6e3c 0%, #114b29 100%);
    box-shadow: inset 0 2px 12px rgba(0, 0, 0, 0.45), 0 2px 6px rgba(15, 23, 42, 0.15);
    overflow: hidden;
  }}
  .mj-topbar {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding: 5px 12px;
    background: rgba(0, 0, 0, 0.34);
    border-bottom: 1px solid rgba(255, 255, 255, 0.12);
  }}
  .mj-topbar-dora {{
    display: flex;
    align-items: center;
    gap: 6px;
  }}
  .mj-dora-lbl {{
    font-size: 0.72rem;
    font-weight: 700;
    color: #fde68a;
  }}
  .mj-topbar-legend {{
    font-size: 0.68rem;
    color: rgba(187, 247, 208, 0.8);
  }}
  .mj-table-scroll {{
    overflow-x: auto;
    display: flex;
    justify-content: center;
  }}
  .mj-table-surface {{
    position: relative;
    width: 620px;
    height: 416px;
    flex-shrink: 0;
  }}
  .mj-backs {{
    position: absolute;
    display: flex;
    gap: 1px;
  }}
  .mj-backs-top {{
    top: 8px;
    left: 50%;
    transform: translateX(-50%);
    flex-direction: row;
  }}
  .mj-backs-left {{
    left: 10px;
    top: 46px;
    flex-direction: column;
  }}
  .mj-backs-right {{
    right: 10px;
    bottom: 46px;
    flex-direction: column;
  }}
  .mj-back-h {{
    width: 18px;
    height: 24px;
    border-radius: 3px;
    background: linear-gradient(180deg, #e2e8f0 0%, #cbd5e1 28%, #1e293b 32%, #0f172a 100%);
    border: 1px solid #334155;
    box-shadow: 0 2px 3px rgba(0, 0, 0, 0.45);
  }}
  .mj-back-v {{
    width: 24px;
    height: 17px;
    border-radius: 3px;
    background: linear-gradient(90deg, #e2e8f0 0%, #cbd5e1 28%, #1e293b 32%, #0f172a 100%);
    border: 1px solid #334155;
    box-shadow: 1px 1px 3px rgba(0, 0, 0, 0.45);
  }}
  .mj-backs-right .mj-back-v {{
    background: linear-gradient(270deg, #e2e8f0 0%, #cbd5e1 28%, #1e293b 32%, #0f172a 100%);
  }}
  .mj-corner-melds {{
    position: absolute;
    display: flex;
    gap: 6px;
    align-items: center;
  }}
  .mj-cm-top {{
    top: 8px;
    left: 10px;
    transform: rotate(180deg);
  }}
  .mj-cm-left {{
    left: 8px;
    bottom: 8px;
    flex-direction: column;
    align-items: flex-start;
  }}
  .mj-cm-right {{
    right: 8px;
    top: 8px;
    flex-direction: column;
    align-items: flex-end;
  }}
  .mj-cm-left .mj-meld-group {{
    flex-direction: column;
  }}
  .mj-cm-left .mj-meld-group .tile {{
    transform: rotate(90deg);
    margin: -3px 3px;
  }}
  .mj-cm-left .mj-meld-group .meld-called-tile {{
    transform: rotate(0deg);
    margin: 2px 0;
  }}
  .mj-cm-right .mj-meld-group {{
    flex-direction: column;
  }}
  .mj-cm-right .mj-meld-group .tile {{
    transform: rotate(-90deg);
    margin: -3px 3px;
  }}
  .mj-cm-right .mj-meld-group .meld-called-tile {{
    transform: rotate(0deg);
    margin: 2px 0;
  }}
  .meld-called-tile {{
    transform: rotate(90deg);
    margin: 0 4px;
  }}
  .mj-center {{
    position: absolute;
    left: 232px;
    top: 148px;
    width: 156px;
    height: 120px;
    background: #eef2f6;
    border: 3px solid #64748b;
    border-radius: 10px;
    box-shadow: inset 0 1px 4px rgba(15, 23, 42, 0.25), 0 2px 6px rgba(0, 0, 0, 0.35);
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    padding: 5px 7px;
    color: #0f172a;
    font-variant-numeric: tabular-nums;
  }}
  .mj-c-top, .mj-c-bottom {{
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 5px;
    font-size: 0.76rem;
  }}
  .mj-c-mid {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 4px;
  }}
  .mj-c-side {{
    display: flex;
    flex-direction: column;
    align-items: center;
    font-size: 0.7rem;
    line-height: 1.2;
  }}
  .mj-c-kyoku {{
    text-align: center;
    line-height: 1.2;
  }}
  .mj-c-kname {{
    font-size: 0.9rem;
    font-weight: 800;
    color: #0f172a;
  }}
  .mj-c-sticks {{
    font-size: 0.64rem;
    color: #475569;
    font-weight: 600;
    white-space: nowrap;
  }}
  .mj-wind {{
    font-weight: 800;
    color: #334155;
  }}
  .mj-wind-east {{
    color: #dc2626;
  }}
  .mj-c-score {{
    font-weight: 700;
    color: #0f172a;
  }}
  .mj-c-who {{
    font-size: 0.64rem;
    color: #64748b;
  }}
  .mj-c-self {{
    color: #1d4ed8;
    font-weight: 700;
  }}
  .mj-riichi-bar {{
    position: absolute;
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 3px;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
  }}
  .mj-riichi-bar::after {{
    content: "";
    position: absolute;
    left: 50%;
    top: 50%;
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: #dc2626;
    transform: translate(-50%, -50%);
  }}
  .rb-top {{ width: 52px; height: 6px; left: 50%; top: -7px; transform: translateX(-50%); }}
  .rb-bottom {{ width: 52px; height: 6px; left: 50%; bottom: -7px; transform: translateX(-50%); }}
  .rb-left {{ width: 6px; height: 48px; left: -7px; top: 50%; transform: translateY(-50%); }}
  .rb-right {{ width: 6px; height: 48px; right: -7px; top: 50%; transform: translateY(-50%); }}
  .mj-river {{
    position: absolute;
    width: 144px;
    height: 92px;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }}
  .mj-river-row {{
    display: flex;
    align-items: center;
    gap: 1px;
    height: 29px;
  }}
  .mj-river-bottom {{ left: 238px; top: 274px; }}
  .mj-river-top {{ left: 238px; top: 50px; transform: rotate(180deg); }}
  .mj-river-left {{ left: 108px; top: 162px; transform: rotate(90deg); }}
  .mj-river-right {{ left: 368px; top: 162px; transform: rotate(-90deg); }}
  .rt-tsumogiri {{
    opacity: 0.68;
  }}
  .rt-riichi {{
    transform: rotate(90deg);
    margin: 0 4px;
    outline: 1.5px solid #ef4444;
    border-radius: 2px;
  }}
  .rt-called {{
    opacity: 0.4;
    outline: 1px dashed #e2e8f0;
    border-radius: 2px;
  }}
  .mj-meld-group {{
    display: inline-flex;
    align-items: flex-end;
    gap: 1px;
    padding: 3px 5px;
    background: rgba(0, 0, 0, 0.25);
    border-radius: 4px;
  }}
  .mj-hand-bar {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-end;
    gap: 12px;
    padding: 10px 14px 12px;
    background: rgba(0, 0, 0, 0.24);
    border-top: 1px solid rgba(255, 255, 255, 0.14);
    overflow-x: auto;
  }}
  .mj-hand-left {{
    display: flex;
    align-items: flex-end;
    gap: 12px;
  }}
  .mj-trigger-wrap {{
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
  }}
  .mj-trigger-lbl {{
    font-size: 0.66rem;
    font-weight: 700;
    color: #fde68a;
  }}
  .mj-own-melds {{
    display: flex;
    align-items: flex-end;
    gap: 6px;
    margin-left: auto;
  }}
  .hand-board {{
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 14px;
    margin: 8px 0 10px;
    padding: 10px 12px;
    background: #14532d;
    background: linear-gradient(180deg, #166534, #14532d);
    border-radius: 8px;
    box-shadow: inset 0 1px 4px rgba(0, 0, 0, 0.35);
    overflow-x: auto;
  }}
  .tile-group {{
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}
  .tile-caption {{
    font-size: 0.7rem;
    font-weight: 700;
    color: #bbf7d0;
    letter-spacing: 0.03em;
  }}
  .tiles-row {{
    display: flex;
    align-items: flex-end;
    gap: 2px;
  }}
  .meld-box {{
    display: inline-flex;
    gap: 1px;
    padding: 2px 4px;
    background: rgba(255, 255, 255, 0.12);
    border-radius: 4px;
    margin-right: 6px;
  }}
  @media (max-width: 640px) {{
    .bar-row {{ grid-template-columns: 1fr; gap: 4px; }}
    .bar-val {{ text-align: left; }}
    .grade-wrap {{ border-right: none; padding-right: 0; }}
  }}
</style>
</head>
<body>
<div class="container">
  <header>
    <h1>🀄 麻雀 横断分析ダッシュボード（{_esc(pa.player_name)}）</h1>
    <div class="muted">生成: {_esc(pa.generated_at)} ｜ 対象: <strong>{b.games}試合（{b.kyokus}局）</strong></div>
  </header>

  <section class="card">
    <h2>{_esc(scorecard_title)}</h2>
    {scorecard_inner}
  </section>

  {llm_block}

  <section class="card">
    <h2>2. 弱点カテゴリ・切り牌＆鳴きの癖</h2>
    {_build_bar_rows(m.categories if m else [])}
    {bias_html}
  </section>

  <div class="two-col">
    <section class="card">
      <h2>3. 巡目別の悪手分布（平均Qロス最大を赤表示）</h2>
      {_build_bar_rows(m.by_turn if m else [], value_attr="loss_avg", highlight_max_avg=True)}
    </section>
    <section class="card">
      <h2>4. 着順別の悪手分布（平均Qロス最大を赤表示）</h2>
      {_build_bar_rows(m.by_rank if m else [], value_attr="loss_avg", highlight_max_avg=True)}
    </section>
  </div>

  <section class="card">
    <h2>5. 時系列トレンド & 試合別一覧（クリックで個別レポートへ）</h2>
    {trend_html}
    {trend_chart_html}
    <div style="overflow-x:auto">
      <table>
        <thead>
          {table_head_html}
        </thead>
        <tbody>
          {"".join(game_rows)}
        </tbody>
      </table>
    </div>
  </section>

  {mistakes_section_html}

  <section class="card">
    <details>
      <summary>7. Mortal 指摘「鳴きすぎ（AIはスルー）」一覧（{len(pa.mortal_overcalls)}件）</summary>
      {_render_mistake_cards(pa.mortal_overcalls, "C", has_sprites=has_sprites, reconstructor=reconstructor)}
    </details>
  </section>

  <section class="card">
    <details>
      <summary>8. Mortal 指摘「リーチ判断ミス」一覧（{len(pa.mortal_riichi_mistakes)}件）</summary>
      {_render_mistake_cards(pa.mortal_riichi_mistakes, "R", has_sprites=has_sprites, reconstructor=reconstructor)}
    </details>
  </section>
</div>
{sprites_svg}
</body>
</html>
"""
