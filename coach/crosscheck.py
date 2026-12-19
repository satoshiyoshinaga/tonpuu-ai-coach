#!/usr/bin/env python3
"""Cross-game dual-AI crosscheck CLI: Tonpuu Mortal vs Miai (mikiri).

Usage:
  python3 -m coach.crosscheck --last 5
  python3 -m coach.crosscheck --last 10 --workers 4 --bot C
  python3 -m coach.crosscheck --player <プレイヤー名> --last 5 --min-qloss 1.5 --out data/reports/crosscheck_mortal_miai.md
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from .mikiri_runner import (
    DEFAULT_CACHE_DIR,
    DEFAULT_MIKIRI_CLI,
    DEFAULT_MODEL_PATH,
    analyze_games_parallel,
)
from .parser import MistakeEntry, parse_mjai_html
from .portfolio import categorize_mistake, classify_action_type, extract_tile

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data")))
DEFAULT_INBOX = DATA_DIR / "inbox"
DEFAULT_REPORTS = DATA_DIR / "reports"
DEFAULT_OUT = DEFAULT_REPORTS / "crosscheck_mortal_miai.md"


def _mortal_trigger_kind(trigger_label: str) -> str:
    if "自摸" in trigger_label:
        return "tsumo"
    if "打" in trigger_label:
        return "dahai"
    return "meld"


def _match_mikiri_decision(
    m: MistakeEntry, mikiri_decisions: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Find the mikiri decision corresponding to a Mortal MistakeEntry."""
    want_trig = _mortal_trigger_kind(m.trigger_label)
    want_act_type = classify_action_type(m.player_action)
    want_tile = extract_tile(m.player_action) or ""

    # 1st pass: exact kyoku_id + turn + trigger_kind + action_type
    candidates = [
        d
        for d in mikiri_decisions
        if d["kyoku_id"] == m.kyoku_id and d["turn"] == m.turn_num
    ]
    if not candidates:
        return None

    for d in candidates:
        if d["trigger_kind"] == want_trig and d["actual_type"] == want_act_type:
            if want_act_type in ("discard", "riichi") and want_tile and d["actual_tile"] != want_tile:
                continue
            return d

    # 2nd pass: relax trigger_kind (e.g., post-meld discard turn)
    for d in candidates:
        if d["actual_type"] == want_act_type:
            if want_act_type in ("discard", "riichi") and want_tile and d["actual_tile"] != want_tile:
                continue
            return d

    return None


def _same_recommendation(m: MistakeEntry, d: dict[str, Any]) -> bool:
    m_type = classify_action_type(m.ai_action)
    m_tile = extract_tile(m.ai_action) or ""
    if m_type != d["top_type"]:
        return False
    if m_type in ("discard", "riichi"):
        return m_tile == d["top_tile"]
    return True


def classify_agreement(m: MistakeEntry, d: dict[str, Any]) -> str:
    """Classify Mortal mistake against Miai decision."""
    act_p = d["actual_prob"] if d["actual_prob"] is not None else 0.0
    if d["match"] or act_p >= 0.30:
        return "miai_supports_player"
    if _same_recommendation(m, d):
        return "both_agree_same"
    return "both_reject_diff"


def select_recent_games(
    inbox_dir: Path, reports_dir: Path, last: int | None
) -> list[tuple[str, Path, Path]]:
    """Return list of (ref, json_path, mortal_html_path) sorted newest-first."""
    pairs: list[tuple[str, Path, Path]] = []
    for html_path in sorted(reports_dir.glob("*_mortal.html"), reverse=True):
        ref = html_path.name[: -len("_mortal.html")]
        json_path = inbox_dir / f"{ref}.json"
        if json_path.exists():
            pairs.append((ref, json_path, html_path))
    if last is not None and last > 0:
        pairs = pairs[:last]
    return pairs


def render_crosscheck_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    cfg = summary["config"]
    lines.append("# ⚔️ 東風 Mortal × Miai（mikiri）横断クロスチェックレポート")
    lines.append("")
    lines.append(
        f"- **対象試合数**: {cfg['games']} 戦（`--last {cfg['games']}`） / "
        f"**Miai モデル**: `{cfg['model']}` (`bot={cfg['bot']}`, `east_only={cfg['east_only']}`)"
    )
    lines.append(f"- **対象エラー基準**: Mortal Q損失 ≥ `{cfg['min_qloss']}`（S≥3.0, A≥1.5）")
    lines.append("")

    # 1. Per-game overview
    lines.append("## 1. 試合別サマリー")
    lines.append("")
    lines.append(
        "| 対局ID | Mortal Rating | Mortal一致率 | Miai一致率 | 比較対象Mortalエラー | 🔴両AI共通NG | 🟡両AI別案 | 🟢Miai実戦支持 |"
    )
    lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for g in summary["games"]:
        lines.append(
            f"| `{g['ref']}` | {g['mortal_rating']} | {g['mortal_match_rate']:.1f}% "
            f"| {g['miai_match_rate']:.1f}% ({g['miai_matched']}/{g['miai_total']}) "
            f"| {g['compared']} | **{g['both_agree_same']}** | {g['both_reject_diff']} | {g['miai_supports_player']} |"
        )

    tot = summary["totals"]
    comp = tot["compared"] or 1
    lines.append("")
    lines.append(
        f"- **合計（{tot['compared']}件の Mortal 指摘を突合）**: "
        f"🔴 **両AI完全一致（真の悪手）: {tot['both_agree_same']}件 ({tot['both_agree_same']/comp*100:.1f}%)** / "
        f"🟡 両AI別案: {tot['both_reject_diff']}件 ({tot['both_reject_diff']/comp*100:.1f}%) / "
        f"🟢 Miai実戦支持（AI割れ）: {tot['miai_supports_player']}件 ({tot['miai_supports_player']/comp*100:.1f}%)"
    )
    if tot["unmatched"]:
        lines.append(f"- （未突合の Mortal 指摘: {tot['unmatched']}件）")
    lines.append("")

    # 2. Category breakdown
    lines.append("## 2. カテゴリ別クロスチェック内訳")
    lines.append("")
    lines.append("| カテゴリ | 突合件数 | 🔴両AI共通NG | 🟡両AI別案 | 🟢Miai実戦支持 | 共通NG率 |")
    lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
    for cat, cnt in summary["by_category"].items():
        c_tot = cnt["both_agree_same"] + cnt["both_reject_diff"] + cnt["miai_supports_player"]
        rate = cnt["both_agree_same"] / c_tot * 100.0 if c_tot else 0.0
        lines.append(
            f"| {cat} | {c_tot} | **{cnt['both_agree_same']}** | {cnt['both_reject_diff']} "
            f"| {cnt['miai_supports_player']} | {rate:.1f}% |"
        )
    lines.append("")

    # 3. True mistakes (both agree)
    lines.append("## 3. 🔴 両AI完全一致の「真の悪手」一覧（Q損失順 Top 15）")
    lines.append("")
    true_ms = summary["true_mistakes"][:15]
    if not true_ms:
        lines.append("（該当なし）")
    else:
        lines.append("| 対局 / 局面 | カテゴリ | 実戦 | 両AI推奨 | Mortal Q損 | Miai推奨確率 / 実戦確率 |")
        lines.append("| :--- | :--- | :--- | :--- | ---: | ---: |")
        for item in true_ms:
            ap = f"{item['miai_actual_prob']:.3f}" if item["miai_actual_prob"] is not None else "0.000"
            lines.append(
                f"| `{item['ref'][:15]}…` {item['kyoku_label']} {item['turn']}巡 | {item['category']} "
                f"| {item['player_action']} | **{item['miai_top_action']}** | {item['mortal_qloss']:.2f} "
                f"| {item['miai_top_prob']:.3f} / {ap} |"
            )
    lines.append("")

    # 4. AI split (Miai supports player)
    lines.append("## 4. 🟢 Miai が実戦を支持した局面（Mortal 単独指摘 Top 10）")
    lines.append("")
    splits = summary["miai_supported"][:10]
    if not splits:
        lines.append("（該当なし）")
    else:
        lines.append("| 対局 / 局面 | カテゴリ | 実戦 | Mortal推奨 (Q損) | Miai推奨 (確率) / 実戦確率 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for item in splits:
            ap = f"{item['miai_actual_prob']:.3f}" if item["miai_actual_prob"] is not None else "—"
            lines.append(
                f"| `{item['ref'][:15]}…` {item['kyoku_label']} {item['turn']}巡 | {item['category']} "
                f"| **{item['player_action']}** | {item['mortal_ai_action']} ({item['mortal_qloss']:.2f}) "
                f"| {item['miai_top_action']} ({item['miai_top_prob']:.3f}) / {ap} |"
            )
    lines.append("")

    # 5. Miai-only strong mistakes (missed by Mortal)
    lines.append("## 5. 🔵 Miai のみが強く否定した局面（Mortal は指摘なし・Top 10）")
    lines.append("")
    miai_only = summary["miai_only_strong"][:10]
    if not miai_only:
        lines.append("（該当なし）")
    else:
        lines.append("| 対局 / 局面 | 実戦 | Miai推奨 | Miai推奨確率 | 実戦確率 |")
        lines.append("| :--- | :--- | :--- | ---: | ---: |")
        for item in miai_only:
            ap = f"{item['actual_prob']:.4f}" if item["actual_prob"] is not None else "0.0000"
            lines.append(
                f"| `{item['ref'][:15]}…` {item['kyoku_id']} {item['turn']}巡 | {item['actual_action']} "
                f"| **{item['top_action']}** | {item['top_prob']:.3f} | {ap} |"
            )
    lines.append("")

    return "\n".join(lines)


def run_crosscheck(
    inbox_dir: Path = DEFAULT_INBOX,
    reports_dir: Path = DEFAULT_REPORTS,
    player_name: str = "",
    last: int = 5,
    bot: str = "C",
    east_only: bool = True,
    min_qloss: float = 1.5,
    workers: int = 4,
    force: bool = False,
) -> dict[str, Any]:
    pairs = select_recent_games(inbox_dir, reports_dir, last)
    if not pairs:
        raise RuntimeError(f"No matching *_mortal.html and inbox/*.json pairs found in {reports_dir}")

    json_paths = [jp for _, jp, _ in pairs]
    mikiri_map = analyze_games_parallel(
        json_paths,
        max_workers=workers,
        player_name=player_name,
        bot=bot,
        east_only=east_only,
        mikiri_cli=DEFAULT_MIKIRI_CLI,
        model_path=DEFAULT_MODEL_PATH,
        cache_dir=DEFAULT_CACHE_DIR,
        force=force,
    )

    game_summaries: list[dict[str, Any]] = []
    totals = Counter()
    by_category: dict[str, Counter] = {}
    true_mistakes: list[dict[str, Any]] = []
    miai_supported: list[dict[str, Any]] = []
    miai_only_strong: list[dict[str, Any]] = []

    for ref, _, html_path in pairs:
        review = parse_mjai_html(html_path)
        mk = mikiri_map[ref]
        mk_decs = mk["decisions"]

        mortal_match_rate = (
            (review.total_entries - len(review.mistakes)) / review.total_entries * 100.0
            if review.total_entries
            else 0.0
        )

        # Index all Mortal mistakes (regardless of min_qloss) for Miai-only detection
        mortal_mistake_keys = {(m.kyoku_id, m.turn_num) for m in review.mistakes}

        g_counts = Counter()
        for m in review.mistakes:
            if m.ev_loss < min_qloss:
                continue
            d = _match_mikiri_decision(m, mk_decs)
            if d is None:
                totals["unmatched"] += 1
                g_counts["unmatched"] += 1
                continue

            verdict = classify_agreement(m, d)
            cat = categorize_mistake(m)
            g_counts["compared"] += 1
            g_counts[verdict] += 1
            totals["compared"] += 1
            totals[verdict] += 1
            by_category.setdefault(cat, Counter())[verdict] += 1

            rec = {
                "ref": ref,
                "kyoku_id": m.kyoku_id,
                "kyoku_label": m.kyoku_label,
                "turn": m.turn_num,
                "category": cat,
                "player_action": m.player_action,
                "mortal_ai_action": m.ai_action,
                "mortal_qloss": round(m.ev_loss, 3),
                "miai_top_action": d["top_action"],
                "miai_top_prob": round(d["top_prob"], 4),
                "miai_actual_prob": round(d["actual_prob"], 4) if d["actual_prob"] is not None else None,
                "verdict": verdict,
            }
            if verdict == "both_agree_same":
                true_mistakes.append(rec)
            elif verdict == "miai_supports_player":
                miai_supported.append(rec)

        # Miai-only strong rejections not flagged by Mortal at all
        for d in mk_decs:
            if not d["match"] and d["top_prob"] >= 0.75:
                ap = d["actual_prob"] if d["actual_prob"] is not None else 0.0
                if ap <= 0.05 and (d["kyoku_id"], d["turn"]) not in mortal_mistake_keys:
                    miai_only_strong.append(
                        {
                            "ref": ref,
                            "kyoku_id": d["kyoku_id"],
                            "turn": d["turn"],
                            "actual_action": d["actual_action"],
                            "top_action": d["top_action"],
                            "top_prob": d["top_prob"],
                            "actual_prob": d["actual_prob"],
                        }
                    )

        game_summaries.append(
            {
                "ref": ref,
                "mortal_rating": review.rating,
                "mortal_match_rate": round(mortal_match_rate, 1),
                "miai_match_rate": mk["match_rate"],
                "miai_matched": mk["matched_decisions"],
                "miai_total": mk["total_decisions"],
                "elapsed_sec": mk["elapsed_sec"],
                "compared": g_counts["compared"],
                "both_agree_same": g_counts["both_agree_same"],
                "both_reject_diff": g_counts["both_reject_diff"],
                "miai_supports_player": g_counts["miai_supports_player"],
            }
        )

    true_mistakes.sort(key=lambda x: (-x["mortal_qloss"], -x["miai_top_prob"]))
    miai_supported.sort(key=lambda x: (-x["mortal_qloss"], -(x["miai_actual_prob"] or 0.0)))
    miai_only_strong.sort(key=lambda x: (-x["top_prob"], x["actual_prob"] or 0.0))

    sorted_cats = dict(
        sorted(
            ((k, dict(v)) for k, v in by_category.items()),
            key=lambda kv: -(kv[1].get("both_agree_same", 0) + kv[1].get("both_reject_diff", 0) + kv[1].get("miai_supports_player", 0)),
        )
    )
    # Normalize missing keys in category dicts
    for v in sorted_cats.values():
        for k in ("both_agree_same", "both_reject_diff", "miai_supports_player"):
            v.setdefault(k, 0)

    return {
        "config": {
            "games": len(pairs),
            "bot": bot,
            "east_only": east_only,
            "model": DEFAULT_MODEL_PATH.name,
            "min_qloss": min_qloss,
        },
        "games": game_summaries,
        "totals": {
            "compared": totals["compared"],
            "both_agree_same": totals["both_agree_same"],
            "both_reject_diff": totals["both_reject_diff"],
            "miai_supports_player": totals["miai_supports_player"],
            "unmatched": totals["unmatched"],
        },
        "by_category": sorted_cats,
        "true_mistakes": true_mistakes,
        "miai_supported": miai_supported,
        "miai_only_strong": miai_only_strong,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="東風 Mortal × Miai (mikiri) の複数対局横断クロスチェック CLI"
    )
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    parser.add_argument("--reports", type=Path, default=DEFAULT_REPORTS)
    parser.add_argument(
        "--player",
        default=os.environ.get("TARGET_PLAYER_NAME", ""),
        help="対象プレイヤー名（環境変数 TARGET_PLAYER_NAME でも指定可）",
    )
    parser.add_argument("--last", type=int, default=5, help="直近N試合を対象にする（デフォルト: 5）")
    parser.add_argument("--bot", default="C", choices=["A", "B", "C", "H"], help="Miai ボットID（デフォルト: C=ラス回避）")
    parser.add_argument("--hanchan", action="store_true", help="半荘モードで実行（デフォルトは東風 --east-only）")
    parser.add_argument("--min-qloss", type=float, default=1.5, help="突合対象にする Mortal Q損失下限（デフォルト: 1.5=A級以上）")
    parser.add_argument("--workers", type=int, default=4, help="mikiri 並列実行数（デフォルト: 4）")
    parser.add_argument("--force", action="store_true", help="キャッシュを無視して再計算")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Markdownレポート出力先")
    parser.add_argument("--json-out", type=Path, default=None, help="構造化JSON出力先（任意）")
    args = parser.parse_args(argv)

    summary = run_crosscheck(
        inbox_dir=args.inbox,
        reports_dir=args.reports,
        player_name=args.player,
        last=args.last,
        bot=args.bot,
        east_only=not args.hanchan,
        min_qloss=args.min_qloss,
        workers=args.workers,
        force=args.force,
    )

    md = render_crosscheck_markdown(summary)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md, encoding="utf-8")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(md)
    print(f"\nSaved report to: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
