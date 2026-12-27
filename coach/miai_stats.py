#!/usr/bin/env python3
"""Miai (mikiri) 時系列トラッキング＆グラフ出力 CLI（S級ミス数・悪手率・一致率・両AI共通NG）。

使い方:
  python3 -m coach.miai_stats
  python3 -m coach.miai_stats --backfill-last 20 --workers 5
  python3 -m coach.miai_stats --by-date --open
  python3 -m coach.miai_stats --no-plot
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .mikiri_runner import (
    DEFAULT_CACHE_DIR,
    DEFAULT_MIKIRI_CLI,
    DEFAULT_MODEL_PATH,
    MIKIRI_CACHE_VERSION,
    analyze_game_with_mikiri,
    match_mikiri_for_mistake,
)
from .parser import parse_mjai_html
from .stats import parse_played_at

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data")))
DEFAULT_INBOX_DIR = DATA_DIR / "inbox"
DEFAULT_REPORTS_DIR = DATA_DIR / "reports"
DEFAULT_MIAI_SUMMARY = DEFAULT_REPORTS_DIR / "miai_summary.jsonl"
DEFAULT_PNG_OUT = DEFAULT_REPORTS_DIR / "miai_trend_report.png"

DEFAULT_S_PT = 0.40
DEFAULT_A_PT = 0.15


def _summarize_mikiri_result(
    ref: str,
    mk: dict[str, Any],
    inbox_dir: Path,
    reports_dir: Path,
    s_th: float = DEFAULT_S_PT,
    a_th: float = DEFAULT_A_PT,
    mortal_min_qloss: float = 1.5,
) -> dict[str, Any]:
    decs = mk.get("decisions") or []
    total_d = int(mk.get("total_decisions") or len(decs))
    matched_d = int(mk.get("matched_decisions") or 0)
    match_rate = float(mk.get("match_rate") or 0.0)
    s_cnt = sum(1 for d in decs if not d.get("match") and float(d.get("pt_loss") or 0.0) >= s_th)
    a_cnt = sum(
        1
        for d in decs
        if not d.get("match") and a_th <= float(d.get("pt_loss") or 0.0) < s_th
    )
    sa_rate = round((s_cnt + a_cnt) / total_d * 100.0, 2) if total_d > 0 else 0.0
    total_pt_loss = float(mk.get("total_pt_loss") or 0.0)
    avg_pt_loss = round(total_pt_loss / total_d, 4) if total_d > 0 else 0.0

    played_at, dt, _ = parse_played_at(inbox_dir / f"{ref}.json")
    if not played_at and len(ref) >= 6 and ref[:6].isdigit():
        played_at = f"20{ref[0:2]}/{ref[2:4]}/{ref[4:6]} 00:00:00"

    common_ng: int | None = None
    html_path = reports_dir / f"{ref}_mortal.html"
    if not html_path.is_file():
        alt_html = reports_dir / f"{ref}.html"
        if alt_html.is_file():
            html_path = alt_html
    if html_path.is_file():
        try:
            m_rev = parse_mjai_html(html_path)
            c_ng = 0
            for mm in m_rev.mistakes:
                if mm.ev_loss < mortal_min_qloss:
                    continue
                info = match_mikiri_for_mistake(mm, mk)
                if info and info.get("verdict") == "both_agree_same":
                    c_ng += 1
            common_ng = c_ng
        except Exception:
            common_ng = None

    return {
        "ref": ref,
        "played_at": played_at,
        "dt": dt,
        "bot": mk.get("bot", "C"),
        "match_count": matched_d,
        "total_decisions": total_d,
        "match_rate": match_rate,
        "s_count": s_cnt,
        "a_count": a_cnt,
        "sa_rate": sa_rate,
        "total_pt_loss": round(total_pt_loss, 4),
        "avg_pt_loss": avg_pt_loss,
        "common_ng_count": common_ng,
    }


def backfill_miai_games(
    inbox_dir: Path,
    reports_dir: Path,
    cache_dir: Path,
    summary_path: Path,
    player_name: str = "",
    bot: str = "C",
    last: int | None = None,
    workers: int = 4,
    s_th: float = DEFAULT_S_PT,
    a_th: float = DEFAULT_A_PT,
) -> int:
    """Run mikiri (--outcome) on inbox games missing v2 outcome cache and append miai_summary.jsonl."""
    all_jsons = sorted(inbox_dir.glob("*.json"), reverse=True)
    if last is not None and last > 0:
        all_jsons = all_jsons[:last]

    targets: list[Path] = []
    for jp in all_jsons:
        cp = cache_dir / f"{jp.stem}_{bot}_east_outcome.json"
        if cp.is_file():
            try:
                cached = json.loads(cp.read_text(encoding="utf-8"))
                if cached.get("cache_version", 1) >= MIKIRI_CACHE_VERSION:
                    continue
            except Exception:
                pass
        targets.append(jp)

    if not targets:
        print("[miai_stats] backfill: all target games already cached.", flush=True)
        return 0

    print(
        f"[miai_stats] backfilling {len(targets)} games with Miai {bot} (--east-only --outcome, workers={workers})...",
        flush=True,
    )
    done = 0

    def _run_one(jp: Path) -> dict[str, Any]:
        mk = analyze_game_with_mikiri(
            jp,
            player_name=player_name,
            bot=bot,
            east_only=True,
            top_k=40,
            with_outcome=True,
            mikiri_cli=DEFAULT_MIKIRI_CLI,
            model_path=DEFAULT_MODEL_PATH,
            cache_dir=cache_dir,
        )
        return _summarize_mikiri_result(
            jp.stem, mk, inbox_dir=inbox_dir, reports_dir=reports_dir, s_th=s_th, a_th=a_th
        )

    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_run_one, jp): jp for jp in targets}
        for fut in as_completed(futs):
            jp = futs[fut]
            try:
                rec = fut.result()
                done += 1
                to_save = {k: v for k, v in rec.items() if k != "dt"}
                to_save["timestamp"] = int(time.time())
                to_save["batch"] = True
                with summary_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(to_save, ensure_ascii=False) + "\n")
                print(
                    f"  [{done}/{len(targets)}] {jp.stem}: match={rec['match_rate']:.1f}%, "
                    f"S={rec['s_count']}, A={rec['a_count']}, S+A={rec['sa_rate']:.1f}%, avg_pt={rec['avg_pt_loss']:.3f}",
                    flush=True,
                )
            except Exception as exc:
                print(f"  [ERR] {jp.stem}: {exc}", flush=True)
    return done


def load_all_miai_records(
    inbox_dir: Path,
    reports_dir: Path,
    cache_dir: Path,
    summary_path: Path,
    bot: str = "C",
    s_th: float = DEFAULT_S_PT,
    a_th: float = DEFAULT_A_PT,
) -> list[dict[str, Any]]:
    """Load deduplicated Miai records from miai_summary.jsonl and outcome cache, sorted chronologically."""
    by_ref: dict[str, dict[str, Any]] = {}

    # 1. Load from miai_summary.jsonl (fast)
    if summary_path.is_file():
        for line in summary_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("bot", "C") != bot:
                continue
            ref = str(obj.get("ref") or "")
            if not ref:
                continue
            _, dt, _ = parse_played_at(inbox_dir / f"{ref}.json")
            obj["dt"] = dt
            by_ref[ref] = obj

    # 2. Supplement/refresh from any v2 outcome cache files not yet in summary_path
    if cache_dir.is_dir():
        for cp in sorted(cache_dir.glob(f"*_{bot}_east_outcome.json")):
            ref = cp.name[: -len(f"_{bot}_east_outcome.json")]
            if ref in by_ref:
                continue
            try:
                mk = json.loads(cp.read_text(encoding="utf-8"))
                if mk.get("cache_version", 1) < MIKIRI_CACHE_VERSION:
                    continue
                by_ref[ref] = _summarize_mikiri_result(
                    ref, mk, inbox_dir=inbox_dir, reports_dir=reports_dir, s_th=s_th, a_th=a_th
                )
            except Exception:
                continue

    def _sort_key(r: dict[str, Any]) -> tuple[str, str]:
        pa = str(r.get("played_at") or "")
        return (pa if pa else f"20{r['ref'][:6]}", r["ref"])

    records = sorted(by_ref.values(), key=_sort_key)
    return records


def render_text_report(records: list[dict[str, Any]], bot: str, s_th: float, a_th: float) -> str:
    if not records:
        return "Miai 解析済みレコードがまだありません。`--backfill-last 10` 等で生成してください。"

    n = len(records)
    avg_match = sum(float(r["match_rate"]) for r in records) / n
    avg_s = sum(int(r["s_count"]) for r in records) / n
    avg_a = sum(int(r["a_count"]) for r in records) / n
    avg_sa = sum(float(r["sa_rate"]) for r in records) / n
    avg_pt = sum(float(r["avg_pt_loss"]) for r in records) / n
    cng_vals = [int(r["common_ng_count"]) for r in records if r.get("common_ng_count") is not None]
    avg_cng = (sum(cng_vals) / len(cng_vals)) if cng_vals else None

    lines = [
        f"=== Miai {bot}（東風）時系列トラッキングレポート（全 {n} 戦） ===",
        f"  しきい値: S級 ≥ {s_th:.2f} pt / A級 ≥ {a_th:.2f} pt",
        f"  平均 Miai 一致率 : {avg_match:.2f}%",
        f"  平均 S級ミス/戦  : {avg_s:.2f} 件  |  平均 A級ミス/戦: {avg_a:.2f} 件",
        f"  平均 S+A 悪手率  : {avg_sa:.2f}%  |  1打平均 pt 損  : {avg_pt:.4f} pt",
    ]
    if avg_cng is not None:
        lines.append(f"  平均 両AI共通NG  : {avg_cng:.2f} 件/戦（{len(cng_vals)}戦突合）")

    # First half vs second half comparison
    if n >= 4:
        mid = n // 2
        h1, h2 = records[:mid], records[mid:]
        m1, m2 = sum(r["match_rate"] for r in h1) / len(h1), sum(r["match_rate"] for r in h2) / len(h2)
        s1, s2 = sum(r["s_count"] for r in h1) / len(h1), sum(r["s_count"] for r in h2) / len(h2)
        sa1, sa2 = sum(r["sa_rate"] for r in h1) / len(h1), sum(r["sa_rate"] for r in h2) / len(h2)
        pt1, pt2 = sum(r["avg_pt_loss"] for r in h1) / len(h1), sum(r["avg_pt_loss"] for r in h2) / len(h2)
        lines.extend([
            "",
            f"--- 前半 ({len(h1)}戦) vs 後半 ({len(h2)}戦) トレンド ---",
            f"  一致率     : {m1:.2f}% -> {m2:.2f}% ({m2 - m1:+.2f}%)",
            f"  S級ミス/戦 : {s1:.2f}  -> {s2:.2f}  ({s2 - s1:+.2f})",
            f"  S+A 悪手率 : {sa1:.2f}% -> {sa2:.2f}% ({sa2 - sa1:+.2f}%)",
            f"  平均 pt 損 : {pt1:.4f} -> {pt2:.4f} ({pt2 - pt1:+.4f})",
        ])

    # Monthly summary
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        pa = str(r.get("played_at") or "")
        ym = pa[:7].replace("/", "-") if len(pa) >= 7 else f"20{r['ref'][:2]}-{r['ref'][2:4]}"
        by_month[ym].append(r)

    lines.extend(["", "--- 月別サマリー ---", "  月       | 戦数 | 一致率 | S級/戦 | S+A率  | 平均pt損 | 共通NG/戦"])
    for ym in sorted(by_month.keys()):
        rs = by_month[ym]
        k = len(rs)
        cngs = [r["common_ng_count"] for r in rs if r.get("common_ng_count") is not None]
        cng_s = f"{sum(cngs)/len(cngs):.2f}" if cngs else "  - "
        lines.append(
            f"  {ym:8s} | {k:4d} | {sum(r['match_rate'] for r in rs)/k:5.1f}% "
            f"| {sum(r['s_count'] for r in rs)/k:6.2f} | {sum(r['sa_rate'] for r in rs)/k:5.1f}% "
            f"| {sum(r['avg_pt_loss'] for r in rs)/k:8.4f} | {cng_s}"
        )

    lines.extend(["", "--- 直近10戦 ---", "  日時                | 対局ID             | 一致率 | S / A | S+A率  | 平均pt損 | 共通NG"])
    for r in records[-10:]:
        pa = str(r.get("played_at") or "")[:19]
        cng = r.get("common_ng_count")
        cng_s = f"{cng:2d}" if cng is not None else " -"
        lines.append(
            f"  {pa:19s} | {r['ref'][:18]:18s} | {r['match_rate']:5.1f}% "
            f"| {r['s_count']:2d}/{r['a_count']:2d} | {r['sa_rate']:5.1f}% "
            f"| {r['avg_pt_loss']:8.4f} | {cng_s}"
        )
    return "\n".join(lines)


def save_trend_plot(
    records: list[dict[str, Any]],
    out_path: Path,
    bot: str,
    by_date: bool = False,
) -> bool:
    if len(records) < 2:
        return False
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
    except ImportError:
        print("[miai_stats] matplotlib not installed; skipping PNG plot.", flush=True)
        return False

    plt.rcParams["font.sans-serif"] = ["Hiragino Sans", "Yu Gothic", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    if by_date and all(r.get("dt") is not None for r in records):
        xs = [r["dt"] for r in records]
        xlabel = "対局日時"
    else:
        xs = list(range(1, len(records) + 1))
        xlabel = "対局順"

    matches = [float(r["match_rate"]) for r in records]
    sa_rates = [float(r["sa_rate"]) for r in records]
    s_counts = [int(r["s_count"]) for r in records]
    avg_pts = [float(r["avg_pt_loss"]) for r in records]

    def _ma(vals: list[float], w: int = 5) -> list[float]:
        out = []
        for i in range(len(vals)):
            seg = vals[max(0, i - w + 1) : i + 1]
            out.append(sum(seg) / len(seg))
        return out

    fig, axes = plt.subplots(3, 1, figsize=(11, 9), sharex=True)
    fig.suptitle(f"Miai {bot}（東風）時系列推移（全 {len(records)} 戦）", fontsize=13, fontweight="bold")

    # 1. Match rate
    axes[0].plot(xs, matches, "o-", alpha=0.45, color="#2563eb", label="各戦一致率 (%)")
    axes[0].plot(xs, _ma(matches), "-", linewidth=2.2, color="#1d4ed8", label="5戦移動平均")
    axes[0].set_ylabel("Miai 一致率 (%)")
    axes[0].grid(True, alpha=0.3)
    axes[0].legend(loc="best")

    # 2. S+A rate & S count
    axes[1].plot(xs, sa_rates, "o-", alpha=0.45, color="#dc2626", label="S+A 悪手率 (%)")
    axes[1].plot(xs, _ma(sa_rates), "-", linewidth=2.2, color="#991b1b", label="5戦移動平均")
    axes[1].set_ylabel("S+A 悪手率 (%)")
    axes[1].grid(True, alpha=0.3)
    ax1_r = axes[1].twinx()
    ax1_r.bar(xs, s_counts, alpha=0.22, color="#f97316", width=0.5 if not by_date else 0.3, label="S級ミス件数")
    ax1_r.set_ylabel("S級ミス件数")
    axes[1].legend(loc="upper left")
    ax1_r.legend(loc="upper right")

    # 3. Avg pt loss
    axes[2].plot(xs, avg_pts, "o-", alpha=0.45, color="#059669", label="1打平均 pt 損")
    axes[2].plot(xs, _ma(avg_pts), "-", linewidth=2.2, color="#047857", label="5戦移動平均")
    axes[2].set_ylabel("1打平均 pt 損")
    axes[2].set_xlabel(xlabel)
    axes[2].grid(True, alpha=0.3)
    axes[2].legend(loc="best")

    if by_date and all(r.get("dt") is not None for r in records):
        axes[2].xaxis.set_major_formatter(mdates.DateFormatter("%m/%d"))
        fig.autofmt_xdate()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out_path, dpi=140)
    plt.close(fig)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Miai (mikiri) 時系列トラッキング＆グラフ出力 CLI")
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX_DIR)
    parser.add_argument("--reports", type=Path, default=DEFAULT_REPORTS_DIR)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--summary", type=Path, default=DEFAULT_MIAI_SUMMARY)
    parser.add_argument(
        "--player",
        default=os.environ.get("TARGET_PLAYER_NAME", ""),
        help="対象プレイヤー名（環境変数 TARGET_PLAYER_NAME でも指定可）",
    )
    parser.add_argument("--bot", default="C", choices=["A", "B", "C", "H"])
    parser.add_argument("--s-threshold", type=float, default=DEFAULT_S_PT)
    parser.add_argument("--a-threshold", type=float, default=DEFAULT_A_PT)
    parser.add_argument("--backfill-last", type=int, default=None, help="直近N戦の未解析対局をバックフィルする")
    parser.add_argument("--backfill-all", action="store_true", help="inbox 全対局の未解析分をバックフィルする")
    parser.add_argument("--workers", type=int, default=4, help="バックフィル時の並列数（デフォルト: 4）")
    parser.add_argument("--last", type=int, default=None, help="表示対象を直近N戦に絞る")
    parser.add_argument("--by-date", action="store_true", help="横軸を対局日時でプロットする")
    parser.add_argument("--no-plot", action="store_true", help="PNGグラフ出力をスキップする")
    parser.add_argument("--png-out", type=Path, default=DEFAULT_PNG_OUT)
    parser.add_argument("--open", action="store_true", help="生成したPNGグラフをmacOSで開く")
    args = parser.parse_args(argv)

    if args.backfill_all or args.backfill_last:
        backfill_miai_games(
            inbox_dir=args.inbox,
            reports_dir=args.reports,
            cache_dir=args.cache_dir,
            summary_path=args.summary,
            player_name=args.player,
            bot=args.bot,
            last=None if args.backfill_all else args.backfill_last,
            workers=args.workers,
            s_th=args.s_threshold,
            a_th=args.a_threshold,
        )

    records = load_all_miai_records(
        inbox_dir=args.inbox,
        reports_dir=args.reports,
        cache_dir=args.cache_dir,
        summary_path=args.summary,
        bot=args.bot,
        s_th=args.s_threshold,
        a_th=args.a_threshold,
    )
    if args.last and args.last > 0:
        records = records[-args.last :]

    print(render_text_report(records, bot=args.bot, s_th=args.s_threshold, a_th=args.a_threshold))

    if not args.no_plot and records:
        if save_trend_plot(records, args.png_out, bot=args.bot, by_date=args.by_date):
            print(f"\nSaved trend plot -> {args.png_out}")
            if args.open:
                subprocess.run(["open", str(args.png_out)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
