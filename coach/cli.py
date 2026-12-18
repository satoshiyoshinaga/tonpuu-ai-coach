#!/usr/bin/env python3
"""CLI for running the Gemini Mahjong coach on a mjai-reviewer HTML report.

Examples:
  python3 -m coach.cli data/reports/example_game.html
  python3 -m coach.cli data/reports/<file>.html --top 5 --dry-run
"""
from __future__ import annotations

import argparse
import sys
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
from .parser import parse_mjai_html
from .renderer import inject_into_html, render_markdown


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

    if not top_mistakes:
        print("[coach] A級以上のミスが0件のため、スコアカードのみ出力します。", flush=True)
        if dry_run:
            return None
        result = CoachingResult(
            model=model or DEFAULT_MODEL,
            overall_summary="",
            focus_themes=[],
            advices=[],
        )
    else:
        if dry_run:
            print("\n=== DRY RUN PROMPT ===")
            print(
                build_prompt(
                    review,
                    top_mistakes,
                    s_threshold=s_threshold,
                    a_threshold=a_threshold,
                )
            )
            return None

        try:
            result = generate_coaching(
                review,
                top_mistakes,
                model=model,
                s_threshold=s_threshold,
                a_threshold=a_threshold,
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

    md_path = Path(md_out) if md_out else path.with_name(f"{path.stem}_coach.md")
    md_text = render_markdown(
        review,
        top_mistakes,
        result,
        s_threshold=s_threshold,
        a_threshold=a_threshold,
    )
    md_path.write_text(md_text, encoding="utf-8")
    print(f"[coach] saved Markdown summary -> {md_path}", flush=True)

    if inject_html:
        inject_into_html(
            path,
            review,
            top_mistakes,
            result,
            s_threshold=s_threshold,
            a_threshold=a_threshold,
        )
        print(f"[coach] injected coaching into HTML -> {path}", flush=True)

    return md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="mjai-reviewer HTML レポートに Gemini 打牌解説を追加するコーチ CLI"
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
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
