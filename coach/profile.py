#!/usr/bin/env python3
"""CLI for cross-game portfolio analysis & dual-AI (Mortal x akochan) cross-check.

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
import ssl
import urllib.error
import urllib.request
from pathlib import Path

from .gemini_coach import API_BASE, DEFAULT_MODEL, get_api_key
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
    api_key = get_api_key()
    model_name = model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    url = f"{API_BASE}/{model_name}:generateContent?key={api_key}"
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
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gemini API error ({e.code}): {err_text[:400]}") from e

    candidates = body.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise RuntimeError(f"Gemini API returned empty text: {body}")
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="inbox の複数対局を横断集計し、Mortal × akochan クロスチェックレポートを生成する CLI"
    )
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX, help="天鳳JSONが置かれた inbox ディレクトリ")
    parser.add_argument("--reports", type=Path, default=DEFAULT_REPORTS, help="HTMLレポートが置かれた reports ディレクトリ")
    parser.add_argument(
        "--player",
        default=os.environ.get("TARGET_PLAYER_NAME", ""),
        help="対象プレイヤー名（環境変数 TARGET_PLAYER_NAME でも指定可）",
    )
    parser.add_argument("--last", type=int, default=None, help="直近N試合のみを対象にする（省略時は全試合）")
    parser.add_argument("--top", type=int, default=10, help="ワースト局面の出力件数（デフォルト: 10）")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Markdownレポート出力先")
    parser.add_argument("--html-out", type=Path, default=DEFAULT_HTML_OUT, help="HTMLダッシュボード出力先")
    parser.add_argument("--no-html", action="store_true", help="HTMLダッシュボードを出力しない")
    parser.add_argument("--json-out", type=Path, default=None, help="構造化JSON出力先（任意）")
    parser.add_argument("--llm", action="store_true", help="Gemini API で複数試合総合診断も生成して冒頭に追記する")
    parser.add_argument("--model", default=None, help=f"--llm 時の Gemini モデル名（デフォルト: {DEFAULT_MODEL}）")
    args = parser.parse_args(argv)

    pa = analyze_portfolio(
        inbox_dir=args.inbox,
        reports_dir=args.reports,
        player_name=args.player,
        last_n=args.last,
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
    m_str = (
        f"Mortal {pa.mortal.match_rate_pct:.1f}% (rating {pa.mortal.avg_rating})"
        if pa.mortal
        else "Mortal N/A"
    )
    a_str = (
        f"akochan {pa.akochan.match_rate_pct:.1f}% (rating {pa.akochan.avg_rating})"
        if pa.akochan
        else "akochan N/A"
    )
    print(
        f"[profile] {pa.basic.games}試合 ({pa.basic.kyokus}局) | 平均着順 {pa.basic.avg_rank:.2f} | "
        f"{m_str} | {a_str} | 両AI共通NG={pa.both_ng_count}件 (推奨手完全一致={pa.both_ng_exact_rec_count}件)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
