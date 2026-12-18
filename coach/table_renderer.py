"""Shared Tenhou-style 4-player table renderer (HTML + prompt text) for single-game & portfolio reports."""
from __future__ import annotations

import html
import re

from .board_snapshot import DiscardTile, MeldInfo, TableSnapshot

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


def _esc(val: object) -> str:
    return html.escape(str(val))


def extract_tile_token(text: str) -> str | None:
    m = re.search(r"(赤?[1-9][mps]|[東南西北白發中])", text)
    return m.group(1) if m else None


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


def format_snapshot_for_prompt(snap: TableSnapshot | None) -> str:
    """Format 4-player rivers, melds, riichi status, and scores as compact text for Gemini."""
    if snap is None:
        return ""
    lines = [f"- 卓全体状況（{snap.kyoku_label} {snap.honba}本場 / 供託{snap.riichi_sticks}本）:"]
    for s in snap.seats:
        riichi_str = " [リーチ済]" if s.is_riichi else ""
        if s.melds:
            melds_str = " / 副露: " + " ".join("[" + " ".join(m.tiles) + "]" for m in s.melds)
        else:
            melds_str = " / 門前"
        river_tokens = []
        for dt in s.river:
            tok = dt.tile
            if dt.riichi:
                tok += "(立直)"
            elif dt.called:
                tok += "(鳴)"
            river_tokens.append(tok)
        river_str = " ".join(river_tokens) if river_tokens else "なし"
        lines.append(
            f"  - {s.rel_label}({s.wind}家 {s.score:,}点{riichi_str} / 残り手牌{s.concealed_count}枚{melds_str}) 河: {river_str}"
        )
    return "\n".join(lines)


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
    rows_html = []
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
    cls = "mj-back-h" if orientation == "h" else "mj-back-v"
    return "".join(f'<span class="{cls}"></span>' for _ in range(max(0, count)))


def render_table_and_hand_html(
    hand: list[str],
    melds_fallback: list[list[str]],
    trigger_label: str,
    dora_tiles: list[str],
    kyoku_label: str,
    snap: TableSnapshot | None,
) -> str:
    """Render Tenhou-style 4-player table + own hand bar using #pai-* SVG sprites."""
    if snap is None:
        return ""

    by_rel = {s.rel_label: s for s in snap.seats}
    kamicha = by_rel.get("上家")
    toimen = by_rel.get("対面")
    shimocha = by_rel.get("下家")
    self_s = by_rel.get("自分")

    def wind_cls(w: str) -> str:
        return "mj-wind mj-wind-east" if w == "東" else "mj-wind"

    def riichi_bar(active: bool, pos_cls: str) -> str:
        return f'<div class="mj-riichi-bar {pos_cls}"></div>' if active else ""

    dora_ind = snap.dora_indicators or dora_tiles
    dora_label = "ドラ表示" if snap.dora_indicators else "ドラ"
    dora_svgs = "".join(render_tile_svg(t, size="xs") for t in dora_ind)

    own_melds: list[MeldInfo] = []
    if self_s and self_s.melds:
        own_melds = self_s.melds
    elif melds_fallback:
        own_melds = [MeldInfo("p", m, 0) for m in melds_fallback]

    # Strip melded tiles from the tail of `hand` if mjai-reviewer appended them
    display_hand = list(hand)
    if own_melds and len(display_hand) + 3 * len(own_melds) > 13:
        for meld in reversed(own_melds):
            for mt in reversed(meld.tiles):
                for rev_i in range(len(display_hand) - 1, -1, -1):
                    if display_hand[rev_i] == mt or display_hand[rev_i].replace("赤", "") == mt.replace("赤", ""):
                        display_hand.pop(rev_i)
                        break

    hand_svgs = "".join(render_tile_svg(t, size="md") for t in display_hand)
    trigger_tile = extract_tile_token(trigger_label)
    trigger_prefix = (
        trigger_label.replace(trigger_tile, "").strip()
        if trigger_tile
        else trigger_label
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

    toimen_backs = _render_concealed_backs(toimen.concealed_count if toimen else 13, "h")
    kamicha_backs = _render_concealed_backs(kamicha.concealed_count if kamicha else 13, "v")
    shimocha_backs = _render_concealed_backs(shimocha.concealed_count if shimocha else 13, "v")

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
        f'            <div class="mj-c-kname">{_esc(snap.kyoku_label or kyoku_label)}</div>'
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
        f'      <div class="mj-tiles-row">{hand_svgs}</div>'
        f'      {trigger_html}'
        f'    </div>'
        f'    {own_melds_html}'
        f'  </div>'
        f'</div>'
    )


TABLE_CSS = """
.mj-table-frame .tile {
  vertical-align: middle;
  display: inline-block;
  flex-shrink: 0;
}
.mj-table-frame .tile .face {
  filter: url(#inset-shadow);
  fill: #f8f8f5;
}
.mj-table-frame .tile-md { width: 29px; height: 41px; }
.mj-table-frame .tile-sm { width: 24px; height: 34px; }
.mj-table-frame .tile-xs { width: 19px; height: 26px; margin-left: 1px; }
.mj-table-frame .tile-rv { width: 20px; height: 28px; }
.mj-table-frame .tile-trigger {
  outline: 2px solid #f59e0b;
  border-radius: 4px;
}
.mj-table-frame {
  display: inline-block;
  width: fit-content;
  max-width: 100%;
  margin: 6px 0;
  border-radius: 10px;
  border: 3px solid #784421;
  background: radial-gradient(ellipse at center, #1b6e3c 0%, #114b29 100%);
  box-shadow: inset 0 2px 10px rgba(0, 0, 0, 0.45), 0 2px 6px rgba(15, 23, 42, 0.14);
  overflow: hidden;
}
.mj-topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 4px 10px;
  background: rgba(0, 0, 0, 0.34);
  border-bottom: 1px solid rgba(255, 255, 255, 0.12);
}
.mj-topbar-dora {
  display: flex;
  align-items: center;
  gap: 5px;
}
.mj-dora-lbl {
  font-size: 0.7rem;
  font-weight: 700;
  color: #fde68a;
}
.mj-topbar-legend {
  font-size: 0.65rem;
  color: rgba(187, 247, 208, 0.78);
}
.mj-table-scroll {
  overflow-x: auto;
  display: flex;
  justify-content: center;
}
.mj-table-surface {
  position: relative;
  width: 500px;
  height: 364px;
  flex-shrink: 0;
}
.mj-backs {
  position: absolute;
  display: flex;
  gap: 1px;
}
.mj-backs-top {
  top: 7px;
  left: 50%;
  transform: translateX(-50%);
  flex-direction: row;
}
.mj-backs-left {
  left: 8px;
  top: 40px;
  flex-direction: column;
}
.mj-backs-right {
  right: 8px;
  bottom: 40px;
  flex-direction: column;
}
.mj-back-h {
  width: 16px;
  height: 21px;
  border-radius: 3px;
  background: linear-gradient(180deg, #e2e8f0 0%, #cbd5e1 28%, #1e293b 32%, #0f172a 100%);
  border: 1px solid #334155;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.45);
}
.mj-back-v {
  width: 21px;
  height: 15px;
  border-radius: 3px;
  background: linear-gradient(90deg, #e2e8f0 0%, #cbd5e1 28%, #1e293b 32%, #0f172a 100%);
  border: 1px solid #334155;
  box-shadow: 1px 1px 2px rgba(0, 0, 0, 0.45);
}
.mj-backs-right .mj-back-v {
  background: linear-gradient(270deg, #e2e8f0 0%, #cbd5e1 28%, #1e293b 32%, #0f172a 100%);
}
.mj-corner-melds {
  position: absolute;
  display: flex;
  gap: 4px;
  align-items: center;
}
.mj-cm-top {
  top: 6px;
  left: 8px;
  transform: rotate(180deg);
}
.mj-cm-left {
  left: 6px;
  bottom: 6px;
  flex-direction: column;
  align-items: flex-start;
}
.mj-cm-right {
  right: 6px;
  top: 6px;
  flex-direction: column;
  align-items: flex-end;
}
.mj-cm-left .mj-meld-group {
  flex-direction: column;
}
.mj-cm-left .mj-meld-group .tile {
  transform: rotate(90deg);
  margin: -3px 3px;
}
.mj-cm-left .mj-meld-group .meld-called-tile {
  transform: rotate(0deg);
  margin: 2px 0;
}
.mj-cm-right .mj-meld-group {
  flex-direction: column;
}
.mj-cm-right .mj-meld-group .tile {
  transform: rotate(-90deg);
  margin: -3px 3px;
}
.mj-cm-right .mj-meld-group .meld-called-tile {
  transform: rotate(0deg);
  margin: 2px 0;
}
.meld-called-tile {
  transform: rotate(90deg);
  margin: 0 4px;
}
.mj-center {
  position: absolute;
  left: 176px;
  top: 126px;
  width: 148px;
  height: 112px;
  background: #eef2f6;
  border: 3px solid #64748b;
  border-radius: 10px;
  box-shadow: inset 0 1px 4px rgba(15, 23, 42, 0.25), 0 2px 6px rgba(0, 0, 0, 0.35);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 4px 6px;
  color: #0f172a;
  font-variant-numeric: tabular-nums;
  box-sizing: border-box;
}
.mj-c-top, .mj-c-bottom {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 4px;
  font-size: 0.74rem;
}
.mj-c-mid {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 3px;
}
.mj-c-side {
  display: flex;
  flex-direction: column;
  align-items: center;
  font-size: 0.68rem;
  line-height: 1.15;
}
.mj-c-kyoku {
  text-align: center;
  line-height: 1.15;
}
.mj-c-kname {
  font-size: 0.86rem;
  font-weight: 800;
  color: #0f172a;
}
.mj-c-sticks {
  font-size: 0.62rem;
  color: #475569;
  font-weight: 600;
  white-space: nowrap;
}
.mj-wind {
  font-weight: 800;
  color: #334155;
}
.mj-wind-east {
  color: #dc2626;
}
.mj-c-score {
  font-weight: 700;
  color: #0f172a;
}
.mj-c-who {
  font-size: 0.62rem;
  color: #64748b;
}
.mj-c-self {
  color: #1d4ed8;
  font-weight: 700;
}
.mj-riichi-bar {
  position: absolute;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 3px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
}
.mj-riichi-bar::after {
  content: "";
  position: absolute;
  left: 50%;
  top: 50%;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #dc2626;
  transform: translate(-50%, -50%);
}
.rb-top { width: 48px; height: 6px; left: 50%; top: -7px; transform: translateX(-50%); }
.rb-bottom { width: 48px; height: 6px; left: 50%; bottom: -7px; transform: translateX(-50%); }
.rb-left { width: 6px; height: 44px; left: -7px; top: 50%; transform: translateY(-50%); }
.rb-right { width: 6px; height: 44px; right: -7px; top: 50%; transform: translateY(-50%); }
.mj-river {
  position: absolute;
  width: 138px;
  height: 88px;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.mj-river-row {
  display: flex;
  align-items: center;
  gap: 1px;
  height: 28px;
}
.mj-river-bottom { left: 181px; top: 243px; }
.mj-river-top { left: 181px; top: 33px; transform: rotate(180deg); }
.mj-river-left { left: 58px; top: 138px; transform: rotate(90deg); }
.mj-river-right { left: 304px; top: 138px; transform: rotate(-90deg); }
.rt-tsumogiri { opacity: 0.68; }
.rt-riichi {
  transform: rotate(90deg);
  margin: 0 4px;
  outline: 1.5px solid #ef4444;
  border-radius: 2px;
}
.rt-called {
  opacity: 0.4;
  outline: 1px dashed #e2e8f0;
  border-radius: 2px;
}
.mj-meld-group {
  display: inline-flex;
  align-items: flex-end;
  gap: 1px;
  padding: 2px 4px;
  background: rgba(0, 0, 0, 0.25);
  border-radius: 4px;
}
.mj-hand-bar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-end;
  gap: 10px;
  padding: 8px 10px 9px;
  background: rgba(0, 0, 0, 0.24);
  border-top: 1px solid rgba(255, 255, 255, 0.14);
  overflow-x: auto;
}
.mj-hand-left {
  display: flex;
  align-items: flex-end;
  gap: 9px;
}
.mj-tiles-row {
  display: flex;
  align-items: flex-end;
  gap: 1px;
}
.mj-trigger-wrap {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
}
.mj-trigger-lbl {
  font-size: 0.64rem;
  font-weight: 700;
  color: #fde68a;
}
.mj-own-melds {
  display: flex;
  align-items: flex-end;
  gap: 5px;
  margin-left: auto;
}
"""
