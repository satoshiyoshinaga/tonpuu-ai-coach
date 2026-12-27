#!/usr/bin/env python3
"""Mortal HTML レポート横断集計ツール（時系列悪手率・弱点分析・PNGグラフ出力）。

使い方:
  python3 -m coach.stats
  python3 -m coach.stats --last 100 --open
  python3 -m coach.stats --by-date --open
  python3 -m coach.stats --no-plot
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

from coach.parser import GameReview, MistakeEntry, parse_mjai_html

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data")))
DEFAULT_REPORTS_DIR = DATA_DIR / "reports"
DEFAULT_INBOX_DIR = DATA_DIR / "inbox"

CALL_WORDS = ("ポン", "チー", "カン", "大明槓", "加槓", "暗槓")


def parse_played_at(json_path: Path) -> tuple[str, datetime.datetime | None, str]:
    if not json_path.exists():
        return "", None, ""
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        title = data.get("title") or []
        room = str(title[0]).strip() if len(title) >= 1 and title[0] else ""
        dt_str = str(title[1]).strip() if len(title) >= 2 and title[1] else ""
        dt = None
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.datetime.strptime(dt_str, fmt)
                break
            except ValueError:
                pass
        return dt_str, dt, room
    except Exception:
        return "", None, ""


def has_call(action: str) -> bool:
    return any(w in action for w in CALL_WORDS)


def classify_mistake(m: MistakeEntry) -> str:
    pa = m.player_action
    aa = m.ai_action
    is_naki_opp = "自摸" not in m.trigger_label and m.trigger_label != ""

    if is_naki_opp or has_call(pa) or has_call(aa):
        p_call = has_call(pa)
        a_call = has_call(aa)
        if not p_call and a_call:
            return "鳴き逃し（スルー過多）"
        if p_call and not a_call:
            return "鳴きすぎ（副露過多）"
        return "鳴き種別・食い替えミス"

    p_riichi = ("リーチ" in pa) or ("立直" in pa)
    a_riichi = ("リーチ" in aa) or ("立直" in aa)
    if p_riichi != a_riichi:
        if not p_riichi and a_riichi:
            return "立直判断（ダマ過多）"
        return "立直判断（立直過多）"

    active_riichi = False
    for rp in m.riichi_players:
        match = re.search(r"\((\d+)巡目\)", rp)
        if match:
            if int(match.group(1)) <= m.turn_num:
                active_riichi = True
        else:
            active_riichi = True

    if active_riichi:
        return "対リーチ押し引き"

    if m.turn_num <= 5:
        return "序盤の牌効率・手組み (1-5巡)"
    if m.turn_num <= 11:
        return "中盤の牌効率・構想 (6-11巡)"
    return "終盤の打牌・守備 (12巡~)"


def _iter_report_htmls(reports_dir: Path, inbox_dir: Path) -> list[tuple[str, Path]]:
    """Discover mjai-reviewer HTML reports (preferring <ref>_mortal.html, falling back to <ref>.html)."""
    by_ref: dict[str, Path] = {}
    for html_path in sorted(reports_dir.glob("*_mortal.html")):
        ref = html_path.stem.removesuffix("_mortal")
        by_ref[ref] = html_path

    for html_path in sorted(reports_dir.glob("*.html")):
        if html_path.name.endswith("_mortal.html"):
            continue
        ref = html_path.stem
        if ref in by_ref or ref == "point_ai_dashboard":
            continue
        if (inbox_dir / f"{ref}.json").is_file():
            by_ref[ref] = html_path
            continue
        try:
            with html_path.open("r", encoding="utf-8", errors="ignore") as fh:
                head = fh.read(4096)
        except OSError:
            continue
        if "<title>牌譜検討" in head or "kyoku-heading" in head:
            by_ref[ref] = html_path

    return [(ref, by_ref[ref]) for ref in sorted(by_ref)]


def load_games(reports_dir: Path, inbox_dir: Path, last_n: int | None = None) -> list[dict]:
    games: list[dict] = []
    for ref, html_path in _iter_report_htmls(reports_dir, inbox_dir):
        jp = inbox_dir / f"{ref}.json"
        dt_str, dt, room = parse_played_at(jp)
        try:
            rev: GameReview = parse_mjai_html(html_path)
        except Exception as exc:
            print(f"[warn] skip {html_path.name}: {exc}", file=sys.stderr)
            continue

        rating_num = None
        try:
            rating_num = float(rev.rating)
        except Exception:
            pass

        total = rev.total_entries
        n_mistakes = len(rev.mistakes)
        s_cnt = sum(1 for m in rev.mistakes if m.ev_loss >= 3.0)
        a_cnt = sum(1 for m in rev.mistakes if 1.5 <= m.ev_loss < 3.0)
        sa_cnt = s_cnt + a_cnt
        total_loss = sum(m.ev_loss for m in rev.mistakes)

        games.append(
            {
                "ref": ref,
                "html_path": html_path,
                "played_at": dt_str,
                "dt": dt,
                "room": room,
                "player": rev.player_name,
                "rating": rating_num,
                "total": total,
                "mistakes": n_mistakes,
                "match_rate": ((total - n_mistakes) / total * 100.0) if total > 0 else None,
                "sa_rate": (sa_cnt / total * 100.0) if total > 0 else None,
                "s_rate": (s_cnt / total * 100.0) if total > 0 else None,
                "s_cnt": s_cnt,
                "a_cnt": a_cnt,
                "total_loss": total_loss,
                "avg_loss": total_loss / total if total > 0 else 0.0,
                "review": rev,
            }
        )

    games.sort(key=lambda g: (g["dt"] or datetime.datetime.min, g["ref"]))
    if last_n and last_n > 0:
        games = games[-last_n:]
    return games


def moving_average(values: list[float], window: int) -> list[float]:
    if not values:
        return []
    w = max(1, window)
    out: list[float] = []
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= w:
            acc -= values[i - w]
        denom = min(i + 1, w)
        out.append(acc / denom)
    return out


def render_plot(
    games: list[dict],
    cat_stats: dict[str, dict],
    out_path: Path,
    window: int,
    by_date: bool = False,
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import dates as mdates
    from matplotlib import font_manager
    import matplotlib.pyplot as plt

    available = {f.name for f in font_manager.fontManager.ttflist}
    for cand in ("Hiragino Sans", "Hiragino Maru Gothic Pro", "AppleGothic", "Yu Gothic", "Noto Sans CJK JP"):
        if cand in available:
            plt.rcParams["font.family"] = [cand, "sans-serif"]
            break
    plt.rcParams["axes.unicode_minus"] = False

    plot_games = games
    if by_date:
        dated_games = [g for g in games if g["dt"] is not None]
        skipped = len(games) - len(dated_games)
        if not dated_games:
            print("[warn] 対局日時が取得できる対局がないため、横軸を対局順で描画します。", file=sys.stderr)
            by_date = False
        else:
            if skipped > 0:
                print(f"[warn] 対局日時不明の {skipped} 戦をグラフから除外しました。", file=sys.stderr)
            plot_games = dated_games

    ratings = [g["rating"] if g["rating"] is not None else float("nan") for g in plot_games]
    sa_rates = [g["sa_rate"] if g["sa_rate"] is not None else 0.0 for g in plot_games]

    valid_ratings = [r for r in ratings if r == r]
    avg_rating = sum(valid_ratings) / len(valid_ratings) if valid_ratings else 0.0
    avg_sa = sum(sa_rates) / len(sa_rates) if sa_rates else 0.0

    r_ma = moving_average([r if r == r else avg_rating for r in ratings], window)
    sa_ma = moving_average(sa_rates, window)

    xs: list = [g["dt"] for g in plot_games] if by_date else list(range(1, len(plot_games) + 1))

    fig, axes = plt.subplots(3, 1, figsize=(11, 11.5), constrained_layout=True)

    # 1. Rating 時系列
    ax1 = axes[0]
    ax1.scatter(xs, ratings, alpha=0.45, s=26, color="#3b82f6", label="各対局 Rating")
    ax1.plot(xs, r_ma, color="#1d4ed8", linewidth=2.2, label=f"{window}戦移動平均")
    ax1.axhline(avg_rating, color="#64748b", linestyle="--", linewidth=1.2, label=f"全体平均 ({avg_rating:.2f})")
    ax1.set_title(
        f"Mortal Rating 推移（全 {len(plot_games)} 戦: {plot_games[0]['played_at']} 〜 {plot_games[-1]['played_at']}）"
    )
    ax1.set_ylabel("Rating")
    ax1.grid(True, alpha=0.25)
    ax1.legend(loc="lower right", fontsize=9)

    # 2. S+A 悪手率 時系列
    ax2 = axes[1]
    if by_date:
        by_day: dict[datetime.date, list[dict]] = defaultdict(list)
        for g in plot_games:
            by_day[g["dt"].date()].append(g)
        sorted_days = sorted(by_day.keys())
        day_xs = [datetime.datetime.combine(d, datetime.time(12, 0)) for d in sorted_days]
        day_sa_rates: list[float] = []
        for d in sorted_days:
            grp = by_day[d]
            td = sum(x["total"] for x in grp)
            tsa = sum(x["s_cnt"] + x["a_cnt"] for x in grp)
            day_sa_rates.append((tsa / td * 100.0) if td > 0 else 0.0)
        ax2.bar(day_xs, day_sa_rates, width=0.75, alpha=0.35, color="#f97316", label="日別 S+A悪手率 (%)")
    else:
        ax2.bar(xs, sa_rates, alpha=0.35, color="#f97316", label="各対局 S+A悪手率 (%)")
    ax2.plot(xs, sa_ma, color="#c2410c", linewidth=2.2, label=f"{window}戦移動平均")
    ax2.axhline(avg_sa, color="#64748b", linestyle="--", linewidth=1.2, label=f"全体平均 ({avg_sa:.2f}%)")
    ax2.set_title("S+A 悪手率（Q損失 ≥ 1.5）の推移")
    ax2.set_xlabel("対局日" if by_date else "対局順（時系列）")
    ax2.set_ylabel("悪手率 (%)")
    ax2.grid(True, alpha=0.25)
    ax2.legend(loc="upper right", fontsize=9)

    if by_date:
        min_dt = min(xs[0], day_xs[0] - datetime.timedelta(hours=12))
        max_dt = max(xs[-1], day_xs[-1] + datetime.timedelta(hours=12))
        span = max_dt - min_dt
        pad = max(datetime.timedelta(hours=12), span * 0.03)
        for ax in (ax1, ax2):
            ax.set_xlim(min_dt - pad, max_dt + pad)
            locator = mdates.AutoDateLocator()
            ax.xaxis.set_major_locator(locator)
            ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))

    # 3. カテゴリ別 Q 損失
    ax3 = axes[2]
    sorted_cats = sorted(cat_stats.items(), key=lambda kv: kv[1]["loss"])
    tot_loss = sum(st["loss"] for _, st in sorted_cats) or 1.0
    labels = [c for c, _ in sorted_cats]
    losses = [st["loss"] for _, st in sorted_cats]
    colors = ["#ef4444" if st["s"] >= 10 else ("#f59e0b" if st["s"] >= 3 else "#64748b") for _, st in sorted_cats]
    bars = ax3.barh(labels, losses, color=colors, alpha=0.85)
    for bar, (_, st) in zip(bars, sorted_cats):
        pct = st["loss"] / tot_loss * 100.0
        ax3.text(
            bar.get_width() + tot_loss * 0.008,
            bar.get_y() + bar.get_height() / 2,
            f"{st['loss']:.1f} ({pct:.1f}%) / S:{st['s']} A:{st['sa'] - st['s']}",
            va="center",
            fontsize=9,
        )
    ax3.set_xlim(0, max(losses, default=1.0) * 1.28)
    ax3.set_title("カテゴリ別 総Q値損失（弱点プロファイル）")
    ax3.set_xlabel("総Q値損失")
    ax3.grid(True, axis="x", alpha=0.25)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mortal レポート横断の弱点分析＆時系列グラフ生成")
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    parser.add_argument("--inbox-dir", type=Path, default=DEFAULT_INBOX_DIR)
    parser.add_argument("--last", type=int, default=None, help="直近 N 戦のみを対象にする")
    parser.add_argument("--window", type=int, default=10, help="移動平均のウィンドウ戦数（デフォルト: 10）")
    parser.add_argument(
        "--plot",
        type=Path,
        default=DEFAULT_REPORTS_DIR / "weakness_report.png",
        help="グラフPNGの出力先パス",
    )
    parser.add_argument("--by-date", action="store_true", help="グラフの横軸を対局順ではなく対局日にする")
    parser.add_argument("--no-plot", action="store_true", help="PNGグラフ出力をスキップする")
    parser.add_argument("--open", action="store_true", help="生成したPNGグラフを自動で開く")
    parser.add_argument("--top-worst", type=int, default=5, help="ワースト対局の表示件数")
    args = parser.parse_args()

    games = load_games(args.reports_dir, args.inbox_dir, last_n=args.last)
    if not games:
        print("解析済みの mjai-reviewer HTML レポート（*_mortal.html / *.html）が見つかりませんでした。")
        sys.exit(1)

    tot_dec = sum(g["total"] for g in games)
    tot_mis = sum(g["mistakes"] for g in games)
    tot_s = sum(g["s_cnt"] for g in games)
    tot_a = sum(g["a_cnt"] for g in games)
    tot_loss = sum(g["total_loss"] for g in games)
    ratings = [g["rating"] for g in games if g["rating"] is not None]

    print(f"=== 全体サマリ (対象: {len(games)} 戦) ===")
    print(f"期間: {games[0]['played_at']} 〜 {games[-1]['played_at']}")
    print("対局卓内訳:", dict(Counter(g["room"] for g in games)))
    print(
        f"総判断数: {tot_dec} / 不一致: {tot_mis} "
        f"(AI一致率: {(tot_dec - tot_mis) / tot_dec * 100:.2f}%, 不一致率: {tot_mis / tot_dec * 100:.2f}%)"
    )
    print(
        f"S級悪手率 (loss>=3.0): {tot_s / tot_dec * 100:.2f}% ({tot_s}件) / "
        f"S+A悪手率 (loss>=1.5): {(tot_s + tot_a) / tot_dec * 100:.2f}% ({tot_s + tot_a}件)"
    )
    if ratings:
        print(
            f"Rating: 平均 {sum(ratings) / len(ratings):.3f} / "
            f"最小 {min(ratings):.3f} / 最大 {max(ratings):.3f} / "
            f"1打平均Q損失: {tot_loss / tot_dec:.3f}"
        )

    # 月別時系列
    print("\n=== 時系列推移（月別） ===")
    by_month: dict[str, list[dict]] = defaultdict(list)
    for g in games:
        key = g["dt"].strftime("%Y-%m") if g["dt"] else "unknown"
        by_month[key].append(g)
    for key, grp in by_month.items():
        td = sum(x["total"] for x in grp)
        tm = sum(x["mistakes"] for x in grp)
        ts = sum(x["s_cnt"] for x in grp)
        ta = sum(x["a_cnt"] for x in grp)
        tl = sum(x["total_loss"] for x in grp)
        rs = [x["rating"] for x in grp if x["rating"] is not None]
        avg_r = sum(rs) / len(rs) if rs else 0.0
        print(
            f"  {key:10s}: {len(grp):3d}戦 | Rating {avg_r:6.2f} | 一致率 {(td - tm) / td * 100:5.2f}% | "
            f"S+A悪手率 {(ts + ta) / td * 100:5.2f}% (S:{ts:3d}, A:{ta:3d}) | 1打損失 {tl / td:.3f}"
        )

    # 弱点集計
    cat_stats: dict[str, dict] = defaultdict(lambda: {"all": 0, "sa": 0, "s": 0, "loss": 0.0})
    kyoku_stats: dict[str, dict] = defaultdict(lambda: {"all": 0, "sa": 0, "s": 0, "loss": 0.0})
    rank_stats: dict[int, dict] = defaultdict(lambda: {"all": 0, "sa": 0, "s": 0, "loss": 0.0})
    all_severe: list[tuple[float, str, dict, MistakeEntry]] = []

    for g in games:
        for m in g["review"].mistakes:
            cat = classify_mistake(m)
            for bucket, k in [
                (cat_stats, cat),
                (kyoku_stats, re.sub(r"\s*\d+本場.*", "", m.kyoku_label)),
                (rank_stats, m.player_rank),
            ]:
                bucket[k]["all"] += 1
                bucket[k]["loss"] += m.ev_loss
                if m.ev_loss >= 1.5:
                    bucket[k]["sa"] += 1
                if m.ev_loss >= 3.0:
                    bucket[k]["s"] += 1
            if m.ev_loss >= 3.0:
                all_severe.append((m.ev_loss, cat, g, m))

    print("\n=== カテゴリ別 弱点分析 ===")
    for cat, st in sorted(cat_stats.items(), key=lambda kv: kv[1]["loss"], reverse=True):
        pct = st["loss"] / tot_loss * 100 if tot_loss > 0 else 0
        print(
            f"  {cat:28s}: 総Q損失 {st['loss']:7.1f} ({pct:5.1f}%) | "
            f"S級 {st['s']:3d} / S+A {st['sa']:3d} / 全不一致 {st['all']:4d}"
        )

    print("\n=== 着順別 ===")
    for k in sorted(rank_stats.keys()):
        st = rank_stats[k]
        pct = st["loss"] / tot_loss * 100 if tot_loss > 0 else 0
        print(f"  {k}着目: 総Q損失 {st['loss']:7.1f} ({pct:5.1f}%) | S級 {st['s']:3d} / S+A {st['sa']:3d}")

    print(f"\n=== ワースト対局 TOP{args.top_worst} ===")
    for g in sorted([x for x in games if x["rating"] is not None], key=lambda x: x["rating"])[: args.top_worst]:
        print(
            f"  {g['played_at']} | Rating {g['rating']:.3f} | 一致率 {g['match_rate']:.1f}% | "
            f"S:{g['s_cnt']} A:{g['a_cnt']} | {g['html_path']}"
        )

    print("\n=== ワースト S級エラー TOP10 ===")
    all_severe.sort(key=lambda x: x[0], reverse=True)
    for loss, cat, g, m in all_severe[:10]:
        print(
            f"  loss={loss:5.2f} | {cat} | {g['played_at']} {m.kyoku_label} {m.turn_num}巡目 ({m.player_rank}着) | "
            f"実戦: {m.player_action} -> AI: {m.ai_action} | {g['ref']}"
        )

    if not args.no_plot:
        render_plot(games, cat_stats, args.plot, args.window, by_date=args.by_date)
        print(f"\n[plot] saved -> {args.plot}")
        if args.open:
            subprocess.run(["open", str(args.plot)], check=False)


if __name__ == "__main__":
    main()
