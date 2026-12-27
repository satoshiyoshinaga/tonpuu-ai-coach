#!/usr/bin/env python3
"""CLI for injecting deterministic Miai fact panels (and optional Gemini prose) into mjai-reviewer HTML reports.

Examples:
  python3 -m coach.cli data/reports/example_game.html
  python3 -m coach.cli data/reports/example_game.html --with-gemini
  python3 -m coach.cli data/reports/<file>.html --top 5 --with-gemini --dry-run
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .gemini_coach import (
    DEFAULT_A_THRESHOLD,
    DEFAULT_MAX_MISTAKES,
    DEFAULT_MODEL,
    DEFAULT_S_THRESHOLD,
    CoachingResult,
    build_prompt,
    compute_game_scorecard,
    generate_coaching,
    select_top_mistakes,
)
from .mikiri_runner import (
    analyze_game_with_mikiri,
    build_miai_game_review,
    match_mikiri_for_mistake,
    resolve_default_mikiri_cli,
    resolve_default_model_path,
)
from .parser import parse_mjai_html
from .renderer import inject_into_html, render_markdown

DEFAULT_MIAI_S_THRESHOLD = 0.40
DEFAULT_MIAI_A_THRESHOLD = 0.15


def _resolve_inbox_json(html_path: Path, inbox_dir: Path | None = None) -> Path | None:
    ref = html_path.stem
    if ref.endswith("_mortal"):
        ref = ref[: -len("_mortal")]
    candidates = []
    if inbox_dir is not None:
        candidates.append(inbox_dir / f"{ref}.json")
    candidates.append(html_path.parent.parent / "inbox" / f"{ref}.json")
    for c in candidates:
        if c.is_file():
            return c
    return None


def _run_miai_primary(
    html_path: Path,
    mortal_review,
    mortal_top,
    top_n: int | None,
    max_mistakes: int,
    miai_bot: str = "C",
    miai_s_threshold: float = DEFAULT_MIAI_S_THRESHOLD,
    miai_a_threshold: float = DEFAULT_MIAI_A_THRESHOLD,
    inbox_dir: Path | None = None,
) -> tuple[dict | None, dict[int, dict] | None, dict | None]:
    """Run Miai as primary AI and also build Mortal->Miai cross-check map."""
    mikiri_cli = resolve_default_mikiri_cli()
    mikiri_model = resolve_default_model_path()
    if not mikiri_cli.is_file() or not mikiri_model.is_file():
        return None, None, None
    json_path = _resolve_inbox_json(html_path, inbox_dir=inbox_dir)
    if json_path is None:
        return None, None, None
    east_only = ("東" in mortal_review.game_length) or ("東" in mortal_review.rule)
    try:
        mk_res = analyze_game_with_mikiri(
            json_path,
            player_name=mortal_review.player_name,
            bot=miai_bot,
            east_only=east_only,
            top_k=40,
            with_outcome=True,
        )
    except Exception as exc:
        print(f"[coach] Miai (mikiri) skipped ({exc})", flush=True)
        return None, None, None

    miai_review, miai_extras = build_miai_game_review(
        json_path, html_path, mk_res, mortal_review=mortal_review
    )
    miai_top = select_top_mistakes(
        miai_review,
        top_n=top_n,
        min_loss=miai_a_threshold,
        max_mistakes=max_mistakes,
    )

    mortal_to_miai: dict[int, dict] = {}
    counts = {"both_agree_same": 0, "both_reject_diff": 0, "miai_supports_player": 0}
    for m in mortal_top:
        info = match_mikiri_for_mistake(m, mk_res)
        if info:
            mortal_to_miai[m.entry_index] = info
            v = info["verdict"]
            if v in counts:
                counts[v] += 1

    miai_game_summary = {
        "bot": mk_res.get("bot", miai_bot),
        "east_only": mk_res.get("east_only", east_only),
        "match_rate": mk_res.get("match_rate", 0.0),
        "matched_decisions": mk_res.get("matched_decisions", 0),
        "total_decisions": mk_res.get("total_decisions", 0),
        "compared": sum(counts.values()),
        **counts,
    }
    print(
        f"[coach] Miai {miai_bot} ({'東風' if east_only else '半荘'}) PRIMARY: "
        f"match={miai_game_summary['match_rate']:.1f}% ({miai_game_summary['matched_decisions']}/{miai_game_summary['total_decisions']}), "
        f"selected={len(miai_top)} (S>={miai_s_threshold:.2f}/A>={miai_a_threshold:.2f} pt), "
        f"common_NG={sum(1 for m in miai_top if miai_extras.get(m.entry_index, {}).get('mortal_agreed'))}",
        flush=True,
    )
    bundle = {
        "miai_review": miai_review,
        "miai_top": miai_top,
        "miai_extras": miai_extras,
        "miai_s_threshold": miai_s_threshold,
        "miai_a_threshold": miai_a_threshold,
    }
    return bundle, mortal_to_miai, miai_game_summary


def run_coach_on_report(
    html_path: str | Path,
    top_n: int | None = None,
    s_threshold: float = DEFAULT_S_THRESHOLD,
    a_threshold: float = DEFAULT_A_THRESHOLD,
    max_mistakes: int = DEFAULT_MAX_MISTAKES,
    model: str | None = None,
    inject_html: bool = True,
    md_out: str | Path | None = None,
    dry_run: bool = False,
    enable_miai: bool = True,
    miai_bot: str = "C",
    miai_s_threshold: float = DEFAULT_MIAI_S_THRESHOLD,
    miai_a_threshold: float = DEFAULT_MIAI_A_THRESHOLD,
    inbox_dir: str | Path | None = None,
    enable_gemini: bool = False,
) -> Path | None:
    path = Path(html_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"HTML レポートが見つかりません: {path}")

    review = parse_mjai_html(path)
    sc = compute_game_scorecard(
        review, s_threshold=s_threshold, a_threshold=a_threshold
    )
    top_mistakes = select_top_mistakes(
        review,
        top_n=top_n,
        min_loss=a_threshold,
        max_mistakes=max_mistakes,
    )

    mode_str = f"top={top_n}" if top_n is not None else f"S>={s_threshold:.1f}/A>={a_threshold:.1f}, max={max_mistakes}"
    print(
        f"[coach] parsed {path.name}: AI={review.ai_name}, rating={review.rating} (Grade {sc.grade}), "
        f"S={sc.s_count}, A={sc.a_count}, mistakes={len(review.mistakes)}/{review.total_entries}, "
        f"selected={len(top_mistakes)} ({mode_str})",
        flush=True,
    )

    miai_bundle: dict | None = None
    mortal_to_miai: dict[int, dict] | None = None
    miai_game_summary: dict | None = None
    if enable_miai:
        miai_bundle, mortal_to_miai, miai_game_summary = _run_miai_primary(
            path,
            review,
            top_mistakes,
            top_n=top_n,
            max_mistakes=max_mistakes,
            miai_bot=miai_bot,
            miai_s_threshold=miai_s_threshold,
            miai_a_threshold=miai_a_threshold,
            inbox_dir=Path(inbox_dir) if inbox_dir else None,
        )

    # Primary AI for Gemini coaching & Markdown: Miai when available, else Mortal
    if miai_bundle is not None:
        primary_review = miai_bundle["miai_review"]
        primary_top = miai_bundle["miai_top"]
        primary_s = miai_s_threshold
        primary_a = miai_a_threshold
        primary_extras = miai_bundle["miai_extras"]
    else:
        primary_review = review
        primary_top = top_mistakes
        primary_s = s_threshold
        primary_a = a_threshold
        primary_extras = None

    default_fact_mode_label = (
        "Miai 数値評価＋計算済みファクト"
        if miai_bundle is not None
        else "盤面スコアカード表示（Miai 未検出）"
    )

    if not primary_top:
        print("[coach] A級以上のミスが0件のため、スコアカードのみ出力します。", flush=True)
        if dry_run:
            return None
        result = CoachingResult(
            model=(model or DEFAULT_MODEL) if enable_gemini else default_fact_mode_label,
            overall_summary="",
            focus_themes=[],
            advices=[],
        )
    else:
        if dry_run:
            print("\n=== DRY RUN PROMPT ===")
            print(
                build_prompt(
                    primary_review,
                    primary_top,
                    s_threshold=primary_s,
                    a_threshold=primary_a,
                    miai_by_entry=primary_extras,
                    miai_game_summary=None if miai_bundle else miai_game_summary,
                )
            )
            return None

        if not enable_gemini:
            if miai_bundle is not None:
                print(
                    "[coach] Miai 数値評価＋計算済みファクトモードで出力します（Gemini 文章解説はオフ）。",
                    flush=True,
                )
            else:
                print(
                    "[coach] Miai (mikiri-cli) 未検出のため盤面スコアカードのみで出力します"
                    "（決定論的ファクトパネルを使うにはローカルへの Miai 配置を推奨。文章解説は --with-gemini）。",
                    flush=True,
                )
            result = CoachingResult(
                model=default_fact_mode_label,
                overall_summary="",
                focus_themes=[],
                advices=[],
            )
        else:
            try:
                result = generate_coaching(
                    primary_review,
                    primary_top,
                    model=model,
                    s_threshold=primary_s,
                    a_threshold=primary_a,
                    miai_by_entry=primary_extras,
                    miai_game_summary=None if miai_bundle else miai_game_summary,
                )
            except Exception as exc:
                print(
                    f"[coach] Gemini API failed ({exc}); injecting scorecard & table view without text advice.",
                    flush=True,
                )
                result = CoachingResult(
                    model=f"{model or DEFAULT_MODEL} (API失敗・盤面のみ表示)",
                    overall_summary=f"※Gemini API エラー（{exc}）のため文章解説はスキップされましたが、スコアカードと A級以上ミスの卓上ビューを表示しています。",
                    focus_themes=[],
                    advices=[],
                )

    if miai_bundle is not None:
        miai_bundle["miai_result"] = result

    md_path = Path(md_out) if md_out else path.with_name(f"{path.stem}_coach.md")
    md_text = render_markdown(
        primary_review,
        primary_top,
        result,
        s_threshold=primary_s,
        a_threshold=primary_a,
        miai_by_entry=None if miai_bundle else mortal_to_miai,
        miai_game_summary=None if miai_bundle else miai_game_summary,
    )
    md_path.write_text(md_text, encoding="utf-8")
    print(f"[coach] saved Markdown summary -> {md_path}", flush=True)

    if inject_html:
        inject_into_html(
            path,
            review,
            top_mistakes,
            result if miai_bundle is None else CoachingResult(
                model=result.model, overall_summary="", focus_themes=[], advices=[]
            ),
            s_threshold=s_threshold,
            a_threshold=a_threshold,
            miai_by_entry=mortal_to_miai,
            miai_game_summary=miai_game_summary,
            miai_primary_bundle=miai_bundle,
        )
        print(f"[coach] injected coaching into HTML -> {path}", flush=True)

    return md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="mjai-reviewer HTML レポートに決定論的ファクトパネル（任意で --with-gemini 文章解説）を注入するコーチ CLI"
    )
    parser.add_argument("html_path", help="mjai-reviewer が出力した HTML ファイルのパス")
    parser.add_argument(
        "--top",
        type=int,
        default=None,
        help="件数を固定して上位 N 件を解説する場合に指定（未指定時は重大度しきい値ベースで自動抽出）",
    )
    parser.add_argument(
        "--s-threshold",
        type=float,
        default=DEFAULT_S_THRESHOLD,
        help=f"S級エラーの Q 値損失しきい値（デフォルト: {DEFAULT_S_THRESHOLD}）",
    )
    parser.add_argument(
        "--min-loss",
        type=float,
        default=DEFAULT_A_THRESHOLD,
        help=f"A級エラー（抽出対象）の Q 値損失しきい値（デフォルト: {DEFAULT_A_THRESHOLD}）",
    )
    parser.add_argument(
        "--max-mistakes",
        type=int,
        default=DEFAULT_MAX_MISTAKES,
        help=f"自動抽出時の最大解説件数（デフォルト: {DEFAULT_MAX_MISTAKES}）",
    )
    parser.add_argument(
        "--model",
        default=None,
        help=f"Gemini モデル名（デフォルト: 環境変数 GEMINI_MODEL または {DEFAULT_MODEL}）",
    )
    parser.add_argument(
        "--no-html",
        action="store_true",
        help="HTML への埋め込みを行わず、Markdown 要約のみ出力する",
    )
    parser.add_argument("--md-out", default=None, help="Markdown 出力先パス（省略時は <stem>_coach.md）")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Gemini API を呼ばずに抽出された悪手とプロンプトだけ表示する",
    )
    parser.add_argument(
        "--no-miai",
        action="store_true",
        help="Miai (mikiri) による第2審判クロスチェックを無効化する",
    )
    parser.add_argument(
        "--miai-bot",
        default="C",
        choices=["A", "B", "C", "H"],
        help="Miai ボットID（デフォルト: C=ラス回避）",
    )
    parser.add_argument(
        "--with-gemini",
        action="store_true",
        help="Gemini API による文章解説も生成する（デフォルトは Miai 評価＋計算済みファクトのみ）",
    )
    args = parser.parse_args(argv)

    run_coach_on_report(
        html_path=args.html_path,
        top_n=args.top,
        s_threshold=args.s_threshold,
        a_threshold=args.min_loss,
        max_mistakes=args.max_mistakes,
        model=args.model,
        inject_html=not args.no_html,
        md_out=args.md_out,
        dry_run=args.dry_run,
        enable_miai=not args.no_miai,
        miai_bot=args.miai_bot,
        enable_gemini=args.with_gemini,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
