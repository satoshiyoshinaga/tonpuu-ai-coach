# 🀄 tonpuu-ai-coach

[![CI](https://github.com/satoshiyoshinaga/tonpuu-ai-coach/actions/workflows/ci.yml/badge.svg)](https://github.com/satoshiyoshinaga/tonpuu-ai-coach/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

> Local East-only (Tonpuu / 東風戦) Riichi Mahjong AI review pipeline, cross-game portfolio analyzer, and Gemini LLM coaching toolkit.  
> 雀魂などの東風戦牌譜をローカルで自動 AI 解析（`akochan` / `Mortal`）し、盤面復元＋Gemini による打牌解説・複数対局の横断弱点分析・時系列推移グラフまでを一気通貫で行うツール群です。

---

## 主な機能

1. **単発牌譜 Gemini コーチ (`coach.cli`)**
   - `mjai-reviewer` が生成した HTML レポートをパースし、期待値ロス（S/A 級ミス）が大きい局面を自動抽出。
   - 天鳳/6 JSON 牌譜から **4人分の河・鳴き・場風/自風・表ドラ/赤ドラ・槓ドラ（未来リーク防止済み）・実残り受け入れ枚数・聴牌時の役判定** を正確に復元したうえで Gemini API に渡し、HTML レポート内へ図付き解説を直接注入します。
2. **複数対局 横断分析＆デュアルAIクロスチェック (`coach.profile`)**
   - 蓄積した複数試合を横断集計し、**Mortal × akochan の両AI共通NG（真の伸び代）**、巡目別・着順別・カテゴリ別の癖、前半 vs 後半の成長トレンドを Markdown / HTML ダッシュボード / JSON で出力します（`--llm` で総合診断も生成可能）。
3. **時系列悪手率・弱点統計＆推移グラフ (`coach.stats`)**
   - レポート群から悪手率・平均レーティング・弱点カテゴリ（鳴き逃し / 鳴きすぎ / 対リーチ押し引き / 立直判断 など）の推移を集計し、試合順または日付軸（`--by-date`）の PNG グラフを生成します。
4. **ローカル自動レビュー受付サーバー (`server.py`) & ARM64/AMD64 対応 Docker**
   - `127.0.0.1:8765` で天鳳/6 JSON 牌譜を受け取り、Docker 上の `mjai-reviewer`（`akochan` または `Mortal`）→ Gemini コーチまでをバックグラウンドで自動実行します。
   - Python コア機能は **標準ライブラリのみ** で動作します（グラフ描画の `coach.stats` のみ任意で `matplotlib` を使用）。

---

## 出力サンプル

`python3 -m coach.stats --by-date` で出力される Rating 推移・悪手率推移・カテゴリ別弱点プロファイルのサンプル（ダミーデータによる描画例）：

![Stats trend sample](./docs/images/stats_trend.png)

---

## ディレクトリ構成

```text
tonpuu-ai-coach/
├── coach/                     # 解析・盤面復元・Gemini コーチ・横断分析・統計グラフ
│   ├── cli.py                 # 単発 HTML レポート → Gemini 解説＆HTML注入
│   ├── profile.py             # 複数対局 横断分析＆デュアルAIクロスチェック
│   ├── stats.py               # 時系列悪手率・弱点分析・PNGグラフ出力
│   ├── board_snapshot.py      # 天鳳JSONからの厳密な盤面スナップショット復元
│   ├── shanten.py             # 向聴数・実残り受け入れ・役判定
│   ├── gemini_coach.py        # Gemini API プロンプト生成＆呼び出し
│   ├── parser.py / renderer.py / table_renderer.py / portfolio.py / portfolio_html.py
├── server.py                  # ローカル自動レビュー受付 HTTP サーバー
├── docker/
│   ├── akochan-reviewer/      # ARM64/AMD64 両対応 akochan + mjai-reviewer Dockerfile
│   └── mortal-reviewer/       # Mortal v4 + mjai-reviewer Dockerfile (ビルド時取得)
├── data/                      # ローカル作業領域（Git 管理外: inbox/, reports/, out/）
└── models/                    # 任意の Mortal / GRP モデル配置先（Git 管理外）
```

---

## クイックスタート

### 1. セットアップ

```bash
git clone https://github.com/satoshiyoshinaga/tonpuu-ai-coach.git
cd tonpuu-ai-coach

# 環境変数テンプレートをコピー（Gemini コーチを使う場合は GEMINI_API_KEY を設定）
cp .env.example .env

# 任意：グラフ描画（coach.stats）を使う場合のみ matplotlib を導入
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[plot]"
```

### 2. 既存の `mjai-reviewer` HTML レポートを Gemini で解説する（Docker 不要）

すでに `mjai-reviewer` 出力の HTML レポートが手元にあれば、すぐに `coach.cli` を試せます。

```bash
# プロンプト内容だけ確認（API 呼び出しなし）
python3 -m coach.cli data/reports/example_game.html --dry-run

# Gemini 解説を生成して HTML レポートに埋め込む
python3 -m coach.cli data/reports/example_game.html
```

### 3. 複数対局の横断分析・時系列グラフ

天鳳/6 JSON を `data/inbox/`、対応する HTML レポートを `data/reports/` に配置した状態で実行します。

```bash
# 複数対局の横断分析（Markdown + HTML ダッシュボード生成、無料・オフライン）
python3 -m coach.profile --player "YourPlayerName"

# 直近 10 試合に絞って Gemini 総合診断も追記
python3 -m coach.profile --player "YourPlayerName" --last 10 --llm

# 時系列の悪手率・弱点統計と PNG グラフ出力
python3 -m coach.stats --by-date --open
```

### 4. ローカル自動レビュー環境（Docker + `server.py`）

#### akochan イメージのビルド（ウェイト不要・すぐ使えます）

Apple Silicon (ARM64) でも `-fsigned-char` パッチを自動適用してビルドできます。

```bash
docker build -t akochan-reviewer:local docker/akochan-reviewer
```

#### ローカル受付サーバーの起動

```bash
# akochan モードで起動
python3 server.py --engine akochan --player "YourPlayerName"
```

ブラウザ拡張（連携クライアント Fork: [satoshiyoshinaga/MahjongSoul-review-supporter (`feat/local-coach-sync`)](https://github.com/satoshiyoshinaga/MahjongSoul-review-supporter/tree/feat/local-coach-sync)）から `POST http://127.0.0.1:8765/review` へ天鳳/6 JSON を送信すると、`data/inbox/` に保存 → Docker で解析 → `data/reports/` に HTML レポート生成 → Gemini コーチ解説注入まで自動で走ります。

#### （オプション）Mortal v4 イメージのビルド

手元に Mortal v4 の学習済みモデル（`models/mortal.pth` および `models/grp.pth`）がある場合は、`mortal-reviewer` イメージをビルドして利用できます。

```bash
# 事前に akochan-reviewer:local のビルドが必要（mjai-reviewer バイナリを流用）
docker build -f docker/mortal-reviewer/Dockerfile -t mortal-reviewer:local .

python3 server.py --engine mortal --player "YourPlayerName" \
  --mortal-model models/mortal.pth \
  --grp-model models/grp.pth
```

---

## ライセンスと外部コンポーネントについて

- 本リポジトリのソースコードは **MIT License** です（[LICENSE](./LICENSE)）。
- Docker イメージのビルド時に利用する外部オープンソースソフトウェアは各プロジェクトのライセンスに従います（本リポジトリにはコード本体・学習済みウェイトを同梱していません）：
  - [Equim-chan/mjai-reviewer](https://github.com/Equim-chan/mjai-reviewer)
  - [critter-mj/akochan](https://github.com/critter-mj/akochan)
  - [Equim-chan/Mortal](https://github.com/Equim-chan/Mortal) (AGPL-3.0)
