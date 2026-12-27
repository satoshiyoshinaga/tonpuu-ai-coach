#!/usr/bin/env python3
"""雀魂 実段位ポイント推移 × AI解析（Mortal / Miai）インタラクティブ HTML ダッシュボード生成 CLI。

使い方:
  python3 -m coach.dashboard
  python3 -m coach.dashboard --open
  python3 -m coach.dashboard --last 200 --window 20 --open
  python3 -m coach.dashboard --png-out reports/point_ai_trend.png
"""
from __future__ import annotations

import argparse
import datetime
import html as html_lib
import json
import math
import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .parser import parse_mjai_html
from .stats import classify_mistake, parse_played_at

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data")))
DEFAULT_INBOX_DIR = DATA_DIR / "inbox"
DEFAULT_REPORTS_DIR = DATA_DIR / "reports"
DEFAULT_HTML_OUT = DEFAULT_REPORTS_DIR / "point_ai_dashboard.html"

# 四麻段位の原点・昇段ライン（雀魂基準）
DAN_PT_BASE: dict[str, int] = {
    "雀士★1": 0,
    "雀士★2": 0,
    "雀士★3": 0,
    "雀傑★1": 600,
    "雀傑★2": 700,
    "雀傑★3": 1000,
    "雀豪★1": 1400,
    "雀豪★2": 1600,
    "雀豪★3": 1800,
    "雀聖★1": 2000,
    "雀聖★2": 3000,
    "雀聖★3": 4500,
}


def _parse_dt(dt_str: str, ref: str) -> datetime.datetime | None:
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(dt_str.strip(), fmt)
        except ValueError:
            pass
    if len(ref) >= 6 and ref[:6].isdigit():
        try:
            return datetime.datetime(2000 + int(ref[0:2]), int(ref[2:4]), int(ref[4:6]))
        except ValueError:
            pass
    return None


def _load_jsonl_map(path: Path) -> dict[str, dict[str, Any]]:
    res: dict[str, dict[str, Any]] = {}
    if not path.is_file():
        return res
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        ref = d.get("ref")
        if ref:
            res[str(ref)] = d
    return res


def _detect_primary_player(inbox_dir: Path) -> str:
    """inbox 内で最頻出のプレイヤー名を自動推定する。"""
    counts: Counter[str] = Counter()
    for jp in sorted(inbox_dir.glob("*.json")):
        try:
            d = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:
            continue
        for name in d.get("name") or []:
            if isinstance(name, str) and name.strip():
                counts[name.strip()] += 1
    return counts.most_common(1)[0][0] if counts else ""


def _mean(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


def _pearson(xs: list[float], ys: list[float]) -> tuple[float | None, float | None, int]:
    n = len(xs)
    if n < 5:
        return None, None, n
    mx = sum(xs) / n
    my = sum(ys) / n
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    denom = math.sqrt(sum(a * a for a in dx) * sum(b * b for b in dy))
    if denom <= 1e-12:
        return None, None, n
    r = sum(a * b for a, b in zip(dx, dy)) / denom
    r = max(-1.0, min(1.0, r))
    t = abs(r) * math.sqrt((n - 2) / max(1e-12, 1.0 - r * r))
    p = math.erfc(t / math.sqrt(2.0))
    return r, p, n


def load_dashboard_rows(
    inbox_dir: Path,
    reports_dir: Path,
    player_name: str = "",
    mortal_min_ev_loss: float = 1.5,
) -> tuple[str, list[dict[str, Any]]]:
    """inbox/*.json + mortal_summary.jsonl + miai_summary.jsonl + レポートHTML(*_mortal.html / *.html) を結合して時系列リストを返す。"""
    resolved_player = player_name.strip() or _detect_primary_player(inbox_dir)
    if not resolved_player:
        return "", []

    mortal_map = _load_jsonl_map(reports_dir / "mortal_summary.jsonl")
    miai_map = _load_jsonl_map(reports_dir / "miai_summary.jsonl")

    rows: list[dict[str, Any]] = []
    for jp in sorted(inbox_dir.glob("*.json")):
        try:
            d = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:
            continue
        names = d.get("name") or []
        if resolved_player not in names:
            continue
        seat = names.index(resolved_player)
        ref = str(d.get("ref") or jp.stem)

        dt_str, dt, room = parse_played_at(jp)
        if dt is None:
            dt = _parse_dt(dt_str, ref)
        if dt is None:
            continue

        dans = d.get("dan") or []
        rates = d.get("rate") or []
        dan = str(dans[seat]) if seat < len(dans) and dans[seat] is not None else ""
        rate = int(rates[seat]) if seat < len(rates) and rates[seat] is not None else None

        sc = d.get("sc") or []
        rank: int | None = None
        uma_score: float | None = None
        if len(sc) >= 8:
            # 順位は最終素点(偶数番目)の降順（同点は起家＝席番号小が上位）
            scores = [(sc[i * 2], -i, i) for i in range(4)]
            scores.sort(reverse=True)
            rank = [s[2] for s in scores].index(seat) + 1
            uma_score = float(sc[seat * 2 + 1])

        m = mortal_map.get(ref) or {}
        mi = miai_map.get(ref) or {}

        hp_mortal = reports_dir / f"{ref}_mortal.html"
        hp_plain = reports_dir / f"{ref}.html"
        hp = hp_mortal if hp_mortal.is_file() else (hp_plain if hp_plain.is_file() else None)
        m_bad: int | None = None
        riichi_def: int | None = None
        mid_err: int | None = None
        if hp is not None:
            try:
                rev = parse_mjai_html(hp)
                cats: Counter[str] = Counter()
                cnt = 0
                for mk in rev.mistakes:
                    if mk.ev_loss >= mortal_min_ev_loss:
                        cnt += 1
                        cats[classify_mistake(mk)] += 1
                m_bad = cnt
                riichi_def = cats["対リーチ押し引き"]
                mid_err = cats["中盤の牌効率・構想 (6-11巡)"]
            except Exception:
                pass

        rows.append({
            "ref": ref,
            "dt": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "date": dt.strftime("%Y/%m/%d"),
            "ym": dt.strftime("%Y-%m"),
            "room": room,
            "dan": dan,
            "rate": rate,
            "rank": rank,
            "uma_score": uma_score,
            "mortal_rating": round(float(m["rating"]), 2) if m.get("rating") is not None else None,
            "mortal_match": round(float(m["match_rate"]), 2) if m.get("match_rate") is not None else None,
            "mortal_bad": m_bad,
            "riichi_def": riichi_def,
            "mid_err": mid_err,
            "miai_pt_loss": round(float(mi["avg_pt_loss"]), 4) if mi.get("avg_pt_loss") is not None else None,
            "miai_sa_rate": round(float(mi["sa_rate"]), 2) if mi.get("sa_rate") is not None else None,
            "miai_s_cnt": int(mi["s_count"]) if mi.get("s_count") is not None else None,
            "miai_match": round(float(mi["match_rate"]), 2) if mi.get("match_rate") is not None else None,
            "common_ng": int(mi["common_ng_count"]) if mi.get("common_ng_count") is not None else None,
            "html": hp.name if hp is not None else None,
        })

    rows.sort(key=lambda r: (r["dt"], r["ref"]))
    for i, r in enumerate(rows, start=1):
        r["idx"] = i
    return resolved_player, rows


def summarize_monthly(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_ym: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_ym[r["ym"]].append(r)

    summary: list[dict[str, Any]] = []
    for ym in sorted(by_ym.keys()):
        g = by_ym[ym]
        rates = [r["rate"] for r in g if r["rate"] is not None]
        ranks = [r["rank"] for r in g if r["rank"] is not None]
        rc = Counter(ranks)
        mr = [r["mortal_rating"] for r in g if r["mortal_rating"] is not None]
        mm = [r["mortal_match"] for r in g if r["mortal_match"] is not None]
        mp = [r["miai_pt_loss"] for r in g if r["miai_pt_loss"] is not None]
        ms = [r["miai_sa_rate"] for r in g if r["miai_sa_rate"] is not None]
        rd = [r["riichi_def"] for r in g if r["riichi_def"] is not None]

        s_pt = rates[0] if rates else None
        e_pt = rates[-1] if rates else None
        diff = (e_pt - s_pt) if (s_pt is not None and e_pt is not None) else None
        summary.append({
            "ym": ym,
            "games": len(g),
            "start_pt": s_pt,
            "end_pt": e_pt,
            "diff_pt": diff,
            "avg_rank": _mean([float(x) for x in ranks]),
            "rank_counts": (rc[1], rc[2], rc[3], rc[4]),
            "mortal_rating": _mean(mr),
            "mortal_match": _mean(mm),
            "miai_pt_loss": _mean(mp),
            "miai_sa_rate": _mean(ms),
            "riichi_def": _mean([float(x) for x in rd]),
        })
    return summary


def render_text_summary(player_name: str, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "対象対局データがありません。"
    lines = [
        f"=== 雀魂 段位ポイント推移 × AI解析サマリ ({player_name}) ===",
        f"  対象期間: {rows[0]['date']} 〜 {rows[-1]['date']} ({len(rows)} 戦)",
    ]
    mortal_n = sum(1 for r in rows if r["mortal_match"] is not None)
    miai_n = sum(1 for r in rows if r["miai_sa_rate"] is not None)
    lines.append(f"  AIカバレッジ: Mortal {mortal_n}/{len(rows)} 戦, Miai {miai_n}/{len(rows)} 戦")
    lines.append("")
    lines.append(
        f"  {'月':<8} {'戦数':>4} {'開始→終了pt':>13} {'増減':>7} {'平均順位':>6} "
        f"{'Mortal一致':>8} {'Miai損':>7} {'MiaiSA%':>7} {'押引ミス':>6}"
    )
    lines.append("  " + "-" * 74)
    for m in summarize_monthly(rows):
        pt_s = f"{m['start_pt']}→{m['end_pt']}" if m["start_pt"] is not None else "-"
        diff_s = f"{m['diff_pt']:+d}" if m["diff_pt"] is not None else "-"
        rk_s = f"{m['avg_rank']:.3f}" if m["avg_rank"] is not None else "-"
        mm_s = f"{m['mortal_match']:.2f}%" if m["mortal_match"] is not None else "-"
        mp_s = f"{m['miai_pt_loss']:.4f}" if m["miai_pt_loss"] is not None else "-"
        ms_s = f"{m['miai_sa_rate']:.2f}%" if m["miai_sa_rate"] is not None else "-"
        rd_s = f"{m['riichi_def']:.2f}" if m["riichi_def"] is not None else "-"
        lines.append(
            f"  {m['ym']:<8} {m['games']:>4} {pt_s:>13} {diff_s:>7} {rk_s:>6} "
            f"{mm_s:>8} {mp_s:>7} {ms_s:>7} {rd_s:>6}"
        )

    # 単戦ベース相関（主要指標）
    lines.append("")
    lines.append("  【単戦ベースの着順相関 (r / p値)】")
    for label, key in [
        ("Miai 1打平均pt損", "miai_pt_loss"),
        ("Miai S+A悪手率%", "miai_sa_rate"),
        ("Mortal 一致率%", "mortal_match"),
        ("対リーチ押引ミス", "riichi_def"),
    ]:
        pairs = [(float(r[key]), float(r["rank"])) for r in rows if r[key] is not None and r["rank"] is not None]
        if pairs:
            r_val, p_val, n = _pearson([a for a, _ in pairs], [b for _, b in pairs])
            if r_val is not None and p_val is not None:
                p_str = "<0.0001" if p_val < 1e-4 else f"{p_val:.4f}"
                lines.append(f"    {label:<18}: r = {r_val:+.3f} (p = {p_str}, n = {n})")
    return "\n".join(lines)


def _infer_pt_lines(rows: list[dict[str, Any]]) -> tuple[int | None, int | None, int]:
    """最新段位から原点ライン・昇段ライン・Y軸上限を推定する。"""
    latest_dan = next((r["dan"] for r in reversed(rows) if r.get("dan")), "")
    base = DAN_PT_BASE.get(latest_dan)
    rates = [r["rate"] for r in rows if r["rate"] is not None]
    max_rate = max(rates) if rates else 5000
    if base and base > 0:
        promo = base * 2
        y_top = max(promo + 500, int(max_rate * 1.1))
        return base, promo, y_top
    return None, None, max(1000, int(max_rate * 1.15))


def build_dashboard_html(
    player_name: str,
    rows: list[dict[str, Any]],
    default_window: int = 30,
) -> str:
    """単一ファイル完結のインタラクティブ HTML ダッシュボードを生成する（標準ライブラリのみ）。"""
    safe_player = html_lib.escape(player_name)
    n = len(rows)
    rates = [r["rate"] for r in rows if r["rate"] is not None]
    ranks = [float(r["rank"]) for r in rows if r["rank"] is not None]
    miai_sa = [float(r["miai_sa_rate"]) for r in rows if r["miai_sa_rate"] is not None]
    mortal_mm = [float(r["mortal_match"]) for r in rows if r["mortal_match"] is not None]

    max_pt = f"{max(rates):,}" if rates else "-"
    min_pt = f"{min(rates):,}" if rates else "-"
    cur_pt = f"{rates[-1]:,} pt" if rates else "-"
    avg_rk = f"{_mean(ranks):.3f}" if ranks else "-"
    avg_sa = f"{_mean(miai_sa):.2f}%" if miai_sa else "-"
    avg_mm = f"{_mean(mortal_mm):.2f}%" if mortal_mm else "-"

    base_pt, promo_pt, y_top = _infer_pt_lines(rows)
    latest_dan = next((r["dan"] for r in reversed(rows) if r.get("dan")), "")
    latest_room = next((r["room"] for r in reversed(rows) if r.get("room")), "")
    meta_desc = "・".join(x for x in (latest_room, latest_dan) if x)
    meta_suffix = f"（{html_lib.escape(meta_desc)}）" if meta_desc else ""

    trs: list[str] = []
    for m in summarize_monthly(rows):
        pt_s = f"{m['start_pt']:,} → {m['end_pt']:,}" if m["start_pt"] is not None else "-"
        diff_s = f"{m['diff_pt']:+,}" if m["diff_pt"] is not None else "-"
        diff_cls = "pos" if (m["diff_pt"] is not None and m["diff_pt"] >= 0) else "neg"
        rc = m["rank_counts"]
        avg_rk_s = f"{m['avg_rank']:.3f}" if m["avg_rank"] is not None else "-"
        mr_s = f"{m['mortal_rating']:.2f}" if m["mortal_rating"] is not None else "-"
        mm_s = f"{m['mortal_match']:.2f}%" if m["mortal_match"] is not None else "-"
        mp_s = f"{m['miai_pt_loss']:.4f}" if m["miai_pt_loss"] is not None else "-"
        ms_s = f"{m['miai_sa_rate']:.2f}%" if m["miai_sa_rate"] is not None else "-"
        rd_s = f"{m['riichi_def']:.2f}" if m["riichi_def"] is not None else "-"
        trs.append(
            "<tr>"
            f"<td>{html_lib.escape(m['ym'])}</td>"
            f"<td>{m['games']}</td>"
            f"<td>{pt_s}</td>"
            f"<td class='{diff_cls}'>{diff_s}</td>"
            f"<td>{avg_rk_s}</td>"
            f"<td>{rc[0]}-{rc[1]}-{rc[2]}-{rc[3]}</td>"
            f"<td>{mr_s}</td>"
            f"<td>{mm_s}</td>"
            f"<td>{mp_s}</td>"
            f"<td>{ms_s}</td>"
            f"<td>{rd_s}</td>"
            "</tr>"
        )
    monthly_rows = "\n".join(trs)

    # </script> 破壊防止のため < をエスケープして JSON 埋め込み
    data_json = json.dumps(rows, ensure_ascii=False).replace("<", "\\u003c")
    date_span = f"{rows[0]['date']} 〜 {rows[-1]['date']}" if rows else "-"
    win_buttons = []
    for w in (10, 20, 30, 50):
        cls = "btn active" if w == default_window else "btn"
        win_buttons.append(f'<button class="{cls}" data-win="{w}">{w}戦</button>')
    win_buttons_html = "\n      ".join(win_buttons)

    shapes_js_items = []
    if base_pt is not None:
        shapes_js_items.append(
            f'{{ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: {base_pt}, y1: {base_pt}, '
            f'line: {{ color: "#64748b", width: 1, dash: "dash" }} }}'
        )
    if promo_pt is not None:
        shapes_js_items.append(
            f'{{ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: {promo_pt}, y1: {promo_pt}, '
            f'line: {{ color: "#f87171", width: 1, dash: "dash" }} }}'
        )
    shapes_js_items.extend([
        '{ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y2", y0: 2.35, y1: 2.35, line: { color: "#4ade80", width: 1, dash: "dot" } }',
        '{ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y2", y0: 2.50, y1: 2.50, line: { color: "#f87171", width: 1, dash: "dot" } }',
    ])
    shapes_js = ",\n      ".join(shapes_js_items)

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>雀魂 段位ポイント推移 × AI解析ダッシュボード ({safe_player})</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
  :root {{
    --bg: #0f172a;
    --panel: #1e293b;
    --border: #334155;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --pos: #4ade80;
    --neg: #f87171;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 20px 24px 48px;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", "Yu Gothic", sans-serif;
  }}
  h1 {{ margin: 0 0 6px; font-size: 1.45rem; }}
  .subtitle {{ color: var(--muted); font-size: 0.9rem; margin-bottom: 18px; }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 12px;
    margin-bottom: 16px;
  }}
  .kpi {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
  }}
  .kpi .label {{ font-size: 0.78rem; color: var(--muted); }}
  .kpi .val {{ font-size: 1.35rem; font-weight: 700; margin-top: 4px; }}
  .controls {{
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    align-items: center;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 14px;
    margin-bottom: 14px;
  }}
  .ctrl-group {{ display: flex; align-items: center; gap: 6px; }}
  .ctrl-group span {{ font-size: 0.85rem; color: var(--muted); margin-right: 4px; }}
  button.btn {{
    background: #0f172a;
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 5px 11px;
    cursor: pointer;
    font-size: 0.85rem;
  }}
  button.btn.active {{
    background: var(--accent);
    color: #0f172a;
    border-color: var(--accent);
    font-weight: 700;
  }}
  #chart {{
    width: 100%;
    height: 860px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 6px;
  }}
  .detail-box {{
    margin-top: 14px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 16px;
    font-size: 0.9rem;
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    align-items: center;
    justify-content: space-between;
  }}
  .detail-box a {{
    color: var(--accent);
    text-decoration: none;
    font-weight: 600;
    border: 1px solid var(--accent);
    padding: 5px 12px;
    border-radius: 6px;
  }}
  .detail-box a:hover {{ background: rgba(56, 189, 248, 0.15); }}
  h2 {{ margin: 26px 0 10px; font-size: 1.1rem; }}
  table {{
    width: 100%;
    border-collapse: collapse;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    font-size: 0.88rem;
  }}
  th, td {{
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    text-align: right;
  }}
  th:first-child, td:first-child, th:nth-child(3), td:nth-child(3), th:nth-child(6), td:nth-child(6) {{
    text-align: center;
  }}
  th {{ background: #0f172a; color: var(--muted); font-weight: 600; }}
  .pos {{ color: var(--pos); font-weight: 600; }}
  .neg {{ color: var(--neg); font-weight: 600; }}
</style>
</head>
<body>
  <h1>雀魂 段位ポイント推移 × AI解析ダッシュボード（{safe_player}）</h1>
  <div class="subtitle">対象：{date_span}・全 {n} 戦{meta_suffix}｜ドラッグでズーム、ダブルクリックでリセット、点をクリックで対局詳細＆Mortalレポートへ遷移</div>

  <div class="kpi-grid">
    <div class="kpi"><div class="label">最新段位pt</div><div class="val">{cur_pt}</div></div>
    <div class="kpi"><div class="label">期間最高 / 最低</div><div class="val">{max_pt} / {min_pt}</div></div>
    <div class="kpi"><div class="label">全体平均順位</div><div class="val">{avg_rk}</div></div>
    <div class="kpi"><div class="label">Miai S+A悪手率</div><div class="val">{avg_sa}</div></div>
    <div class="kpi"><div class="label">Mortal 一致率</div><div class="val">{avg_mm}</div></div>
  </div>

  <div class="controls">
    <div class="ctrl-group">
      <span>移動平均:</span>
      {win_buttons_html}
    </div>
    <div class="ctrl-group">
      <span>横軸:</span>
      <button class="btn active" data-x="idx">対局順 (#)</button>
      <button class="btn" data-x="dt">日時</button>
    </div>
    <div class="ctrl-group">
      <span>生データ点:</span>
      <button class="btn active" id="toggleRaw">表示 ON</button>
    </div>
  </div>

  <div id="chart"></div>

  <div class="detail-box" id="detailBox">
    <div id="detailText" style="color: var(--muted);">グラフ上の任意の点をクリックすると、その対局の詳細スコア・AI指標・Mortal HTMLレポートへのリンクが表示されます。</div>
    <div id="detailLink"></div>
  </div>

  <h2>月別サマリ</h2>
  <table>
    <thead>
      <tr>
        <th>月</th><th>戦数</th><th>開始pt → 終了pt</th><th>増減</th><th>平均順位</th>
        <th>着順 (1-2-3-4)</th><th>Mortal R</th><th>Mortal 一致率</th>
        <th>Miai 1打pt損</th><th>Miai S+A悪手率</th><th>対リーチ押引ミス/戦</th>
      </tr>
    </thead>
    <tbody>
      {monthly_rows}
    </tbody>
  </table>

<script>
const ROWS = {data_json};
let currentWin = {default_window};
let currentX = "idx";
let showRaw = true;

function rollingMean(arr, win) {{
  const minValid = Math.max(3, Math.floor(win / 3));
  const out = new Array(arr.length).fill(null);
  for (let i = 0; i < arr.length; i++) {{
    let sum = 0, cnt = 0;
    const lo = Math.max(0, i - win + 1);
    for (let j = lo; j <= i; j++) {{
      if (arr[j] !== null && arr[j] !== undefined) {{
        sum += arr[j];
        cnt++;
      }}
    }}
    if (cnt >= minValid) out[i] = +(sum / cnt).toFixed(4);
  }}
  return out;
}}

function render() {{
  const xs = ROWS.map(r => currentX === "idx" ? r.idx : r.dt);
  const rates = ROWS.map(r => r.rate);
  const ranks = ROWS.map(r => r.rank);
  const miaiSa = ROWS.map(r => r.miai_sa_rate);
  const miaiPt = ROWS.map(r => r.miai_pt_loss);
  const mortalMm = ROWS.map(r => r.mortal_match);
  const riichiDef = ROWS.map(r => r.riichi_def);
  const custom = ROWS.map(r => r);

  const hoverFull = ROWS.map(r =>
    `#${{r.idx}} (${{r.dt}})<br>` +
    `段位pt: <b>${{r.rate ?? '-'}}</b> / ${{r.rank ?? '-'}}着 (${{r.uma_score !== null && r.uma_score >= 0 ? '+' : ''}}${{r.uma_score ?? '-'}})<br>` +
    `Miai: S+A=${{r.miai_sa_rate ?? '-'}}% / pt損=${{r.miai_pt_loss ?? '-'}} / S級=${{r.miai_s_cnt ?? '-'}}<br>` +
    `Mortal: 一致=${{r.mortal_match ?? '-'}}% / R=${{r.mortal_rating ?? '-'}} / 押引ミス=${{r.riichi_def ?? '-'}}`
  );

  const traces = [
    {{
      x: xs, y: rates, customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "lines", name: "実段位pt",
      line: {{ color: "#4ade80", width: 2 }},
      fill: "tozeroy", fillcolor: "rgba(74, 222, 128, 0.12)",
      xaxis: "x", yaxis: "y"
    }},
    {{
      x: xs, y: rollingMean(ranks, currentWin), customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "lines", name: `平均順位 (${{currentWin}}戦MA)`,
      line: {{ color: "#38bdf8", width: 2.2 }},
      xaxis: "x", yaxis: "y2"
    }},
    ...(showRaw ? [{{
      x: xs, y: miaiSa, customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "markers", name: "Miai S+A% (生)",
      marker: {{ color: "rgba(248, 113, 113, 0.25)", size: 4 }},
      xaxis: "x", yaxis: "y3"
    }}] : []),
    {{
      x: xs, y: rollingMean(miaiSa, currentWin), customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "lines", name: `Miai S+A悪手率% (${{currentWin}}戦MA・↓良)`,
      line: {{ color: "#f87171", width: 2.2 }},
      xaxis: "x", yaxis: "y3"
    }},
    {{
      x: xs, y: rollingMean(miaiPt, currentWin), customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "lines", name: `Miai 1打pt損 (${{currentWin}}戦MA・↓良)`,
      line: {{ color: "#fbbf24", width: 1.8, dash: "dot" }},
      xaxis: "x", yaxis: "y5"
    }},
    ...(showRaw ? [{{
      x: xs, y: mortalMm, customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "markers", name: "Mortal一致% (生)",
      marker: {{ color: "rgba(167, 139, 250, 0.25)", size: 4 }},
      xaxis: "x", yaxis: "y4"
    }}] : []),
    {{
      x: xs, y: rollingMean(mortalMm, currentWin), customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "lines", name: `Mortal 一致率% (${{currentWin}}戦MA・↑良)`,
      line: {{ color: "#a78bfa", width: 2.2 }},
      xaxis: "x", yaxis: "y4"
    }},
    {{
      x: xs, y: rollingMean(riichiDef, currentWin), customdata: custom, text: hoverFull, hoverinfo: "text",
      type: "scatter", mode: "lines", name: `対リーチ押引ミス/戦 (${{currentWin}}戦MA・↓良)`,
      line: {{ color: "#fb923c", width: 2.0, dash: "dash" }},
      xaxis: "x", yaxis: "y6"
    }},
  ];

  const layout = {{
    paper_bgcolor: "#1e293b",
    plot_bgcolor: "#0f172a",
    font: {{ color: "#e2e8f0", size: 11 }},
    margin: {{ l: 64, r: 64, t: 24, b: 48 }},
    hovermode: "x unified",
    legend: {{ orientation: "h", y: 1.04, x: 0, font: {{ size: 11 }} }},
    xaxis: {{
      title: currentX === "idx" ? "対局順 (#)" : "対局日時",
      gridcolor: "#1e293b",
      rangeslider: {{ visible: false }}
    }},
    yaxis:  {{ domain: [0.74, 1.00], title: "段位pt", range: [0, {y_top}], gridcolor: "#1e293b" }},
    yaxis2: {{ domain: [0.52, 0.71], title: "平均順位(↑良)", autorange: "reversed", gridcolor: "#1e293b" }},
    yaxis3: {{ domain: [0.27, 0.49], title: "Miai S+A%(↓良)", gridcolor: "#1e293b" }},
    yaxis5: {{ overlaying: "y3", side: "right", title: "1打pt損(↓良)", showgrid: false, tickfont: {{ color: "#fbbf24" }}, titlefont: {{ color: "#fbbf24" }} }},
    yaxis4: {{ domain: [0.00, 0.24], title: "Mortal一致%(↑良)", gridcolor: "#1e293b" }},
    yaxis6: {{ overlaying: "y4", side: "right", title: "押引ミス/戦(↓良)", showgrid: false, tickfont: {{ color: "#fb923c" }}, titlefont: {{ color: "#fb923c" }} }},
    shapes: [
      {shapes_js}
    ]
  }};

  Plotly.newPlot("chart", traces, layout, {{ responsive: true, displaylogo: false }});

  const chartEl = document.getElementById("chart");
  chartEl.removeAllListeners && chartEl.removeAllListeners("plotly_click");
  chartEl.on("plotly_click", ev => {{
    if (!ev.points || !ev.points.length) return;
    const r = ev.points[0].customdata;
    if (!r) return;
    const scoreStr = r.uma_score !== null ? `${{r.uma_score >= 0 ? '+' : ''}}${{r.uma_score}}` : '-';
    document.getElementById("detailText").innerHTML =
      `<b>#${{r.idx}}</b> (${{r.dt}}) ｜ 段位pt: <b>${{r.rate ?? '-'}}</b> ｜ <b>${{r.rank ?? '-'}}着</b> (${{scoreStr}}) ｜ ` +
      `Miai: S+A <b>${{r.miai_sa_rate ?? '-'}}%</b> / 1打損 <b>${{r.miai_pt_loss ?? '-'}}</b> / S級 <b>${{r.miai_s_cnt ?? '-'}}</b> ｜ ` +
      `Mortal: 一致 <b>${{r.mortal_match ?? '-'}}%</b> / R <b>${{r.mortal_rating ?? '-'}}</b> / 対リーチ押引ミス <b>${{r.riichi_def ?? '-'}}</b>`;
    document.getElementById("detailLink").innerHTML = r.html
      ? `<a href="${{encodeURI(r.html)}}" target="_blank" rel="noopener">HTMLレポートを開く →</a>`
      : `<span style="color:var(--muted)">HTMLレポートなし</span>`;
  }});
}}

document.querySelectorAll("button[data-win]").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("button[data-win]").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentWin = parseInt(btn.dataset.win, 10);
    render();
  }});
}});
document.querySelectorAll("button[data-x]").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("button[data-x]").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentX = btn.dataset.x;
    render();
  }});
}});
document.getElementById("toggleRaw").addEventListener("click", e => {{
  showRaw = !showRaw;
  e.target.classList.toggle("active", showRaw);
  e.target.textContent = showRaw ? "表示 ON" : "表示 OFF";
  render();
}});

render();
</script>
</body>
</html>
"""


def save_dashboard_png(
    player_name: str,
    rows: list[dict[str, Any]],
    out_path: Path,
    window: int = 30,
) -> bool:
    """任意機能: matplotlib が利用可能な場合に 4 段同期 PNG も保存する。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("[dashboard] matplotlib 未インストールのため PNG 出力をスキップしました。")
        return False

    matplotlib.rcParams["font.family"] = [
        "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Yu Gothic",
        "Meiryo", "IPAexGothic", "Noto Sans CJK JP", "sans-serif",
    ]
    matplotlib.rcParams["axes.unicode_minus"] = False

    def _ma(vals: list[float | None]) -> list[float]:
        min_valid = max(3, window // 3)
        out: list[float] = []
        for i in range(len(vals)):
            seg = [v for v in vals[max(0, i - window + 1) : i + 1] if v is not None]
            out.append(sum(seg) / len(seg) if len(seg) >= min_valid else float("nan"))
        return out

    n = len(rows)
    xs = list(range(1, n + 1))
    rates = [float(r["rate"]) if r["rate"] is not None else float("nan") for r in rows]
    ranks_ma = _ma([float(r["rank"]) if r["rank"] is not None else None for r in rows])
    sa_ma = _ma([r["miai_sa_rate"] for r in rows])
    pt_ma = _ma([r["miai_pt_loss"] for r in rows])
    mm_ma = _ma([r["mortal_match"] for r in rows])
    rd_ma = _ma([float(r["riichi_def"]) if r["riichi_def"] is not None else None for r in rows])

    month_ticks: list[tuple[int, str]] = []
    seen_ym: set[str] = set()
    for i, r in enumerate(rows):
        if r["ym"] not in seen_ym:
            seen_ym.add(r["ym"])
            label = r["date"][5:]
            if month_ticks and (i + 1) - month_ticks[-1][0] < max(10, n // 25):
                month_ticks[-1] = (i + 1, label)
            else:
                month_ticks.append((i + 1, label))

    base_pt, promo_pt, y_top = _infer_pt_lines(rows)

    fig, axes = plt.subplots(4, 1, figsize=(15, 12.5), sharex=True, gridspec_kw={"height_ratios": [1.3, 0.9, 1.0, 1.0]})
    fig.suptitle(
        f"雀魂 段位ポイント推移 × AI解析トレンド ({player_name} / {rows[0]['date']}〜{rows[-1]['date']}・{n}戦)",
        fontsize=14,
        fontweight="bold",
        y=0.995,
    )
    for ax in axes:
        ax.grid(True, alpha=0.25)

    axes[0].plot(xs, rates, color="#0f172a", linewidth=1.8, label="実段位pt")
    axes[0].fill_between(xs, rates, 0, color="#16a34a", alpha=0.14)
    if base_pt is not None:
        axes[0].axhline(base_pt, color="#64748b", linestyle="--", linewidth=1.0, label=f"原点 ({base_pt}pt)")
    if promo_pt is not None:
        axes[0].axhline(promo_pt, color="#dc2626", linestyle="--", linewidth=1.0, alpha=0.7, label=f"昇段 ({promo_pt}pt)")
    axes[0].set_ylim(0, y_top)
    axes[0].set_ylabel("段位pt")
    axes[0].legend(loc="upper right", fontsize=9)

    axes[1].plot(xs, ranks_ma, color="#2563eb", linewidth=2.0, label=f"平均順位 ({window}戦MA)")
    axes[1].axhline(2.50, color="#dc2626", linestyle="--", linewidth=1.0, alpha=0.6)
    axes[1].axhline(2.35, color="#16a34a", linestyle="--", linewidth=1.0, alpha=0.6)
    axes[1].invert_yaxis()
    axes[1].set_ylabel("平均順位 (↑良)")
    axes[1].legend(loc="lower left", fontsize=9)

    l1 = axes[2].plot(xs, sa_ma, color="#dc2626", linewidth=2.0, label=f"Miai S+A悪手率% ({window}戦MA・↓良)")
    axes[2].set_ylabel("Miai S+A% (↓良)", color="#dc2626")
    ax2_r = axes[2].twinx()
    l2 = ax2_r.plot(xs, pt_ma, color="#047857", linewidth=1.8, linestyle="--", label=f"Miai 1打pt損 ({window}戦MA・↓良)")
    ax2_r.set_ylabel("1打pt損 (↓良)", color="#047857")
    axes[2].legend(l1 + l2, [x.get_label() for x in l1 + l2], loc="upper left", fontsize=9)

    l3 = axes[3].plot(xs, mm_ma, color="#6d28d9", linewidth=2.0, label=f"Mortal 一致率% ({window}戦MA・↑良)")
    axes[3].set_ylabel("Mortal一致% (↑良)", color="#6d28d9")
    ax3_r = axes[3].twinx()
    l4 = ax3_r.plot(xs, rd_ma, color="#ea580c", linewidth=1.8, linestyle="--", label=f"対リーチ押引ミス/戦 ({window}戦MA・↓良)")
    ax3_r.set_ylabel("押引ミス/戦 (↓良)", color="#ea580c")
    axes[3].legend(l3 + l4, [x.get_label() for x in l3 + l4], loc="lower left", fontsize=9)

    if month_ticks:
        axes[3].set_xticks([t[0] for t in month_ticks])
        axes[3].set_xticklabels([f"#{t[0]}\n({t[1]})" for t in month_ticks], fontsize=9)
    axes[3].set_xlabel("対局順（カッコ内は日付）")
    axes[3].set_xlim(1, max(1, n))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout(rect=[0, 0, 1, 0.975])
    fig.savefig(out_path, dpi=140)
    plt.close(fig)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="雀魂 段位ポイント推移 × AI解析（Mortal / Miai）インタラクティブ HTML ダッシュボード生成 CLI"
    )
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX_DIR, help="天鳳/6 JSON 牌譜ディレクトリ")
    parser.add_argument("--reports", type=Path, default=DEFAULT_REPORTS_DIR, help="AIレポート出力ディレクトリ")
    parser.add_argument(
        "--player",
        default=os.environ.get("TARGET_PLAYER_NAME", ""),
        help="対象プレイヤー名（未指定時は TARGET_PLAYER_NAME または inbox 内最頻出名を自動検出）",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_HTML_OUT, help="HTML ダッシュボード出力先")
    parser.add_argument("--png-out", type=Path, default=None, help="指定時は PNG グラフも併せて出力する")
    parser.add_argument("--window", type=int, default=30, choices=[10, 20, 30, 50], help="移動平均の初期ウィンドウ戦数")
    parser.add_argument("--last", type=int, default=None, help="直近 N 戦のみ対象にする")
    parser.add_argument("--open", action="store_true", help="生成した HTML をブラウザで開く（macOS）")
    args = parser.parse_args(argv)

    player, rows = load_dashboard_rows(
        inbox_dir=args.inbox,
        reports_dir=args.reports,
        player_name=args.player,
    )
    if args.last and args.last > 0:
        rows = rows[-args.last :]
        for i, r in enumerate(rows, start=1):
            r["idx"] = i

    if not rows:
        print(f"対象対局が見つかりませんでした (inbox={args.inbox}, player={player or '(auto)'})")
        return 1

    print(render_text_summary(player, rows))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    html_content = build_dashboard_html(player, rows, default_window=args.window)
    args.out.write_text(html_content, encoding="utf-8")
    print(f"\nSaved HTML dashboard -> {args.out}")

    if args.png_out is not None:
        if save_dashboard_png(player, rows, args.png_out, window=args.window):
            print(f"Saved PNG chart      -> {args.png_out}")

    if args.open:
        subprocess.run(["open", str(args.out)], check=False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
