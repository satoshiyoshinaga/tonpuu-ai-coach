#!/usr/bin/env python3
"""CLI for cross-game portfolio analysis (Mortal-centered trend & weakness profiler).

Examples:
  python3 -m coach.profile --player <プレイヤー名>
  python3 -m coach.profile --player <プレイヤー名> --last 10 --top 10
  python3 -m coach.profile --player <プレイヤー名> --out data/reports/portfolio_summary.md --json-out data/reports/portfolio_summary.json
  python3 -m coach.profile --player <プレイヤー名> --llm
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .gemini_coach import DEFAULT_MODEL, call_gemini_generate_content
from .portfolio import analyze_portfolio, render_portfolio_markdown
from .portfolio_html import render_portfolio_html

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data")))
DEFAULT_INBOX = DATA_DIR / "inbox"
DEFAULT_REPORTS = DATA_DIR / "reports"
DEFAULT_OUT = DEFAULT_REPORTS / "portfolio_summary.md"
DEFAULT_HTML_OUT = DEFAULT_REPORTS / "portfolio_summary.html"

PORTFOLIO_SYSTEM_PROMPT = """あなたは雀魂（玉の間・東風戦）の上級麻雀コーチです。
単発の1局ではなく、複数試合の横断統計と **東風特化 Mortal の解析結果（主軸）** をもとに、
プレイヤーの「統計的に再現している癖」「最優先の伸び代」を客観的に診断してください。
akochan の数値は補助的な参考情報であり、判断基準は必ず Mortal を最優先すること。

ルール:
- サンプル数（試合数・局数）の限界を踏まえ、着順や放銃率などの結果指標に運のブレが乗る前提で語り、打牌判断（Qロス・悪手分布）を中心に診断すること。
- 根拠のない憶測や手牌にない牌の捏造をしないこと。渡されたデータのみに基づいて分析すること。
- 局面を引用する際は、必ずレポート内の一意ID（M1, M2, C1, R1 など）を正確に使うこと。
- 出力は日本語Markdownで、以下の4見出し構成・合計600〜1000字程度で簡潔にまとめること:
  1. 現在の強み
  2. 最優先で直す癖（Mortal のQロス・悪手傾向から最大2〜3点）
  3. 巡目・着順・リーチ判断などに見られる特徴
  4. 次の5試合で意識する具体的チェックリスト（3項目）
"""


def generate_portfolio_llm_summary(markdown_data: str, model: str | None = None) -> str:
    payload = {
        "systemInstruction": {"parts": [{"text": PORTFOLIO_SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": "以下の複数対局クロスチェックデータをもとに総合診断を作成してください。\n\n"
                        + markdown_data
                    }
                ],
            }
        ],
        "generationConfig": {"temperature": 0.2},
    }
    body, _used_model = call_gemini_generate_content(
        payload,
        model=model,
        timeout=90,
    )

    candidates = body.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise RuntimeError(f"Gemini API returned empty text: {body}")
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="inbox の複数対局を横断集計し、Mortal ベースの弱点・トレンド分析レポートを生成する CLI"
    )
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX, help="天鳳JSONが置かれた inbox ディレクトリ")
    parser.add_argument("--reports", type=Path, default=DEFAULT_REPORTS, help="HTMLレポートが置かれた reports ディレクトリ")
    parser.add_argument(
        "--player",
        default=os.environ.get("TARGET_PLAYER_NAME", ""),
        help="対象プレイヤー名（環境変数 TARGET_PLAYER_NAME でも指定可）",
    )
    parser.add_argument(
        "--last",
        type=int,
        default=30,
        help="直近N試合のみを対象にする（デフォルト: 30、0または--allで全試合）",
    )
    parser.add_argument("--all", action="store_true", help="全試合を対象にする（--last を無視）")
    parser.add_argument("--top", type=int, default=10, help="ワースト局面の出力件数（デフォルト: 10）")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Markdownレポート出力先")
    parser.add_argument("--html-out", type=Path, default=DEFAULT_HTML_OUT, help="HTMLダッシュボード出力先")
    parser.add_argument("--no-html", action="store_true", help="HTMLダッシュボードを出力しない")
    parser.add_argument("--json-out", type=Path, default=None, help="構造化JSON出力先（任意）")
    parser.add_argument("--llm", action="store_true", help="Gemini API で複数試合総合診断も生成して冒頭に追記する")
    parser.add_argument("--model", default=None, help=f"--llm 時の Gemini モデル名（デフォルト: {DEFAULT_MODEL}）")
    args = parser.parse_args(argv)

    effective_last = None if (args.all or not args.last or args.last <= 0) else args.last
    pa = analyze_portfolio(
        inbox_dir=args.inbox,
        reports_dir=args.reports,
        player_name=args.player,
        last_n=effective_last,
        top_n=args.top,
    )

    md_base = render_portfolio_markdown(pa)
    llm_text = None
    if args.llm:
        print("[profile] generating Gemini cross-game diagnosis...", flush=True)
        llm_text = generate_portfolio_llm_summary(md_base, model=args.model)

    md_final = render_portfolio_markdown(pa, llm_commentary=llm_text)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md_final, encoding="utf-8")
    print(f"[profile] saved Markdown report -> {args.out}", flush=True)

    if not args.no_html and args.html_out is not None:
        html_final = render_portfolio_html(
            pa,
            llm_commentary=llm_text,
            reports_dir=args.reports,
            inbox_dir=args.inbox,
        )
        args.html_out.parent.mkdir(parents=True, exist_ok=True)
        args.html_out.write_text(html_final, encoding="utf-8")
        print(f"[profile] saved HTML dashboard -> {args.html_out}", flush=True)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(pa.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[profile] saved JSON data -> {args.json_out}", flush=True)

    # Concise terminal summary
    mi_str = (
        f"Miai {pa.miai.avg_pt_loss:.4f}pt/打 (S+A {pa.miai.sa_rate_pct:.1f}%, S {pa.miai.avg_s_per_game:.2f}/戦, "
        f"押引 {pa.miai.riichi_def_per_game:.2f}/戦, 共通NG {pa.miai.common_ng_total}件)"
        if pa.miai
        else "Miai N/A"
    )
    m_str = (
        f"Mortal {pa.mortal.match_rate_pct:.1f}% (rating {pa.mortal.avg_rating})"
        if pa.mortal
        else "Mortal N/A"
    )
    print(
        f"[profile] {pa.basic.games}試合 ({pa.basic.kyokus}局) | 平均着順 {pa.basic.avg_rank:.2f} | "
        f"{mi_str} | {m_str}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
