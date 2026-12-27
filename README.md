# 🀄 tonpuu-ai-coach

[![CI](https://github.com/satoshiyoshinaga/tonpuu-ai-coach/actions/workflows/ci.yml/badge.svg)](https://github.com/satoshiyoshinaga/tonpuu-ai-coach/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

> Local East-only (Tonpuu / 東風戦) Riichi Mahjong AI review pipeline, dual-AI crosscheck (`Miai / mikiri` × `Mortal` / `akochan`), time-series tracking, and Gemini LLM coaching toolkit.  
> 東風戦の天鳳/6 JSON 牌譜をローカルで自動 AI 解析（`Miai (mikiri)` / `Mortal` / `akochan`）し、厳密な盤面・受け入れ・放銃危険度の決定論的ファクトパネル生成（任意で `--with-gemini` 解説併用）・デュアル AI クロスチェック・時系列推移グラフ＆インタラクティブダッシュボードまでを一気通貫で行うツール群です。

---

## 主な機能

1. **単発牌譜 デュアルビュー HTML & 決定論的ファクトパネル (`coach.cli` / `tonpuu-coach`)**
   - `mjai-reviewer` が生成した HTML レポートと天鳳/6 JSON から、期待値ロス（S/A 級ミス）が大きい局面を自動抽出。
   - **4人分の河・鳴き・場風/自風・表ドラ/赤ドラ・槓ドラ（未来リーク防止済み）・実残り受け入れ枚数・聴牌時の役判定** を厳密に計算し、デフォルトでは **API 呼び出しなし（無料・高速・ハルシネーションなし）で決定論的ファクトパネル＋局面コピーボタン** を HTML レポート内へ直接注入します（任意で `--with-gemini` を付けると Gemini による自然言語解説も追記可能）。
   - ローカルに `mikiri-cli` と Miai モデルがある場合は **Miai C（東風・`pt_loss` 基準 S≥0.40 / A≥0.15 pt）をメイン表示しつつタブトグルで Mortal ビューへ瞬時切替** でき、全37牌×他家3人の **放銃危険度（`tile_danger`）** と **🔴両AI共通NG / 🟡両AI別案 / 🟢Miai実戦支持** バッジを自動付与します（`mikiri-cli` 未配置時は従来の単一ビューへ安全フォールバック）。
2. **デュアル AI クロスチェック (`coach.crosscheck` / `tonpuu-crosscheck`)**
   - 複数対局の Mortal 評価と Miai (`mikiri`) 評価を並列突合し、両 AI が一致して指摘した「真の悪手（両AI共通NG）」と AI 割れ局面を Markdown / JSON でレポート出力します。
3. **Miai 時系列トラッキング & 推移グラフ (`coach.miai_stats` / `tonpuu-miai-stats`)**
   - `miai_summary.jsonl` とキャッシュから、S級ミス数・S+A悪手率・AI一致率・1打平均 pt 損・両AI共通NG の時系列推移・前半 vs 後半比較・月別集計・3段 PNG グラフを出力します（`--backfill-last` / `--backfill-all` で過去対局の一括バックフィルにも対応）。
4. **段位ポイント推移 × AI解析 インタラクティブダッシュボード (`coach.dashboard` / `tonpuu-dashboard`)**
   - ローカル牌譜 (`inbox/*.json`) の実段位ポイント（`rate`）・着順と、`Miai`（S+A悪手率・1打平均pt損）・`Mortal` / `akochan`（一致率・対リーチ押し引きミス）を同じ時間軸で同期表示する単一 HTML ダッシュボード（Plotly.js）を生成します（標準ライブラリのみで動作、移動平均ウィンドウ切替・対局クリックで HTML レポートへ直接遷移、`--png-out` で PNG 併出力にも対応）。
5. **複数対局 横断分析 & Mortal/akochan 統計グラフ (`coach.profile` / `coach.stats`)**
   - `coach.profile`（`tonpuu-profile`）：Mortal × akochan の横断集計、巡目別・着順別・カテゴリ別の癖、成長トレンドを Markdown / HTML ダッシュボード / JSON で出力（`--llm` で Gemini 総合診断も追記可能）。
   - `coach.stats`（`tonpuu-stats`）：Rating 推移・悪手率推移・カテゴリ別弱点プロファイルを試合順または日付軸（`--by-date`）の PNG グラフで出力。
6. **ローカル自動レビュー受付サーバー (`server.py`) & ARM64/AMD64 対応 Docker**
   - `127.0.0.1:8765` で天鳳/6 JSON 牌譜を受け取り、Docker 上の `mjai-reviewer`（`akochan` または `Mortal`）→ Miai (`mikiri --outcome`) 自動集計 → デュアルビュー＆ファクトパネル注入 → `point_ai_dashboard.html` 自動更新までをバックグラウンドで自動実行します。
   - Python コア機能は **標準ライブラリのみ** で動作します（PNG グラフ描画の `coach.stats` / `coach.miai_stats` のみ任意で `matplotlib` を使用）。

---

## 出力サンプル

`python3 -m coach.stats --by-date` で出力される Rating 推移・悪手率推移・カテゴリ別弱点プロファイルのサンプル（ダミーデータによる描画例）：

![Stats trend sample](./docs/images/stats_trend.png)

---

## ディレクトリ構成

```text
tonpuu-ai-coach/
├── coach/                     # 解析・盤面復元・Miai統合・Geminiコーチ・横断分析・統計グラフ
│   ├── cli.py                 # 単発 HTML レポート → Miai+Mortal デュアルビュー & ファクトパネル注入（任意で --with-gemini）
│   ├── mikiri_runner.py       # Tenhou/6 -> MJAI 変換・mikiri-cli 実行・EV損/放銃危険度抽出
│   ├── crosscheck.py          # Mortal × Miai 複数対局横断クロスチェック CLI
│   ├── miai_stats.py          # Miai 時系列トラッキング・バックフィル・3段 PNG グラフ出力
│   ├── dashboard.py           # 段位ポイント推移 × AI解析 インタラクティブ HTML ダッシュボード CLI
│   ├── profile.py             # 複数対局 横断分析＆HTML ダッシュボード出力
│   ├── stats.py               # Mortal / akochan 時系列悪手率・弱点分析・PNG グラフ出力
│   ├── board_snapshot.py      # 天鳳 JSON からの厳密な盤面スナップショット復元
│   ├── shanten.py             # 向聴数・実残り受け入れ・役判定
│   ├── gemini_coach.py        # Gemini API プロンプト生成＆呼び出し
│   ├── server.py              # ローカル自動レビュー受付 HTTP サーバー本体（Origin/SSRF防御付き）
│   └── parser.py / renderer.py / table_renderer.py / portfolio.py / portfolio_html.py
├── server.py                  # 互換エントリポイント（`tonpuu-server` / `python3 server.py`）
├── docker/
│   ├── akochan-reviewer/      # ARM64/AMD64 両対応 akochan + mjai-reviewer Dockerfile
│   └── mortal-reviewer/       # Mortal v4 + mjai-reviewer Dockerfile (ビルド時取得)
├── tests/                     # ユニットテスト & 回帰テストスイート
├── data/                      # ローカル作業領域（Git 管理外: inbox/, reports/）
└── models/                    # 任意の Mortal / GRP / Miai モデル配置先（Git 管理外）
```

---

## クイックスタート

### 1. セットアップ

```bash
git clone https://github.com/satoshiyoshinaga/tonpuu-ai-coach.git
cd tonpuu-ai-coach

# 環境変数テンプレートをコピー（Gemini コーチを使う場合は GEMINI_API_KEY を設定）
cp .env.example .env

# 任意：CLI コマンド登録やグラフ描画（matplotlib）を使う場合
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[plot]"
```

`pip install -e .` を行うと、`python3 -m coach.*` に加えて `tonpuu-coach` / `tonpuu-crosscheck` / `tonpuu-miai-stats` / `tonpuu-dashboard` / `tonpuu-profile` / `tonpuu-stats` / `tonpuu-server` コマンドが利用できます。

### 2. 既存の `mjai-reviewer` HTML レポートにファクトパネル・解説を注入する（Docker 不要）

すでに `mjai-reviewer` 出力の HTML レポートが手元にあれば、すぐに `coach.cli` を試せます（候補評価バー・向聴/受け入れ計算・他家別放銃危険度・局面コピーボタン付きの決定論的ファクトパネルをフル活用するには、後述のローカル Miai (`mikiri-cli` + モデル) の配置を推奨します）。

```bash
# デフォルト：決定論的 Miai ファクトパネル＋局面コピーボタンを HTML へ埋め込む（API 不要）
python3 -m coach.cli data/reports/example_game.html

# 任意：Gemini API による自然言語解説も追記する場合
python3 -m coach.cli data/reports/example_game.html --with-gemini

# プロンプト内容だけ確認（API 呼び出しなし）
python3 -m coach.cli data/reports/example_game.html --with-gemini --dry-run

# Miai 統合をオフにして単一ビューで実行する場合
python3 -m coach.cli data/reports/example_game.html --no-miai
```

### 3. 複数対局の横断分析・クロスチェック・時系列グラフ

天鳳/6 JSON を `data/inbox/`、対応する HTML レポートを `data/reports/` に配置した状態で実行します（`.env` に `TARGET_PLAYER_NAME` を設定しておくと `--player` を省略できます）。

```bash
# 複数対局の横断分析（Markdown + HTML ダッシュボード生成、無料・オフライン）
python3 -m coach.profile --player "YourPlayerName"

# 直近 10 試合に絞って Gemini 総合診断も追記
python3 -m coach.profile --player "YourPlayerName" --last 10 --llm

# 段位ポイント推移 × AI解析 インタラクティブ HTML ダッシュボード生成
python3 -m coach.dashboard --player "YourPlayerName" --open

# Mortal / akochan 時系列の悪手率・弱点統計と PNG グラフ出力
python3 -m coach.stats --by-date --open

# （Miai / mikiri 配置時）Mortal × Miai デュアル AI クロスチェック
python3 -m coach.crosscheck --player "YourPlayerName" --last 20 --workers 4

# （Miai / mikiri 配置時）Miai 時系列トラッキング & 3段 PNG グラフ出力
python3 -m coach.miai_stats --player "YourPlayerName" --backfill-last 20 --by-date --open
```

### 4. ローカル自動レビュー環境（Docker + `server.py`）

#### akochan イメージのビルド（ウェイト不要・すぐ使えます）

Apple Silicon (ARM64) でも `-fsigned-char` パッチを自動適用してビルドできます。

```bash
docker build -t akochan-reviewer:local docker/akochan-reviewer
```

#### ローカル受付サーバーの起動

```bash
# akochan モードで起動（pip install -e . 済みなら tonpuu-server も利用可能）
tonpuu-server --engine akochan --player "YourPlayerName"
# または（Gemini 文章解説も自動追記したい場合は --with-gemini を付与）
python3 server.py --engine akochan --player "YourPlayerName"
```

ブラウザ拡張やスクリプト等から `POST http://127.0.0.1:8765/review` へ天鳳/6 JSON を送信すると、`data/inbox/` に保存 → Docker で解析 →（`mikiri-cli` 配置時は Miai `--outcome` 自動集計）→ `data/reports/` に HTML レポート生成 → デュアルビュー＆ファクトパネル注入 → `point_ai_dashboard.html` 自動更新まで自動で走ります（クロスサイト悪用防止のため、ブラウザからの `Origin` は拡張機能・ローカルホスト・公式ドメインのみ許可し、`/fetch-url` は公式牌譜配信 HTTPS ホストのみ許可しています）。

#### （推奨）Miai (`mikiri`) ネイティブ解析の有効化

ネイティブビルドした `mikiri-cli` と Miai モデル（例：`riichi-4p-2612.safetensors`）を手元に配置すると、`coach.cli` / `coach.crosscheck` / `coach.miai_stats` / `coach.dashboard` / `server.py` で Miai 統合（決定論的ファクトパネル・他家別放銃危険度・両AI共通NG判定）が自動的に有効になります。パスはデフォルト配置または `.env` で指定できます：

```bash
# .env
MIKIRI_CLI=./mikiri/build/native/mikiri-cli
MIKIRI_MODEL=./models/riichi-4p-2612.safetensors
MIAI_BOT=C
```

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

## テスト

標準ライブラリの `unittest` のみで全テストを実行できます：

```bash
python3 -m unittest discover -s tests -v
```

---

## ライセンスと外部コンポーネントについて

- 本リポジトリのソースコードは **MIT License** です（[LICENSE](./LICENSE)）。
- 本ツールと連携して利用する外部オープンソースソフトウェアおよび学習済みモデルは各プロジェクトのライセンスに従います（本リポジトリにはコード本体・学習済みウェイトを同梱していません）：
  - [Equim-chan/mjai-reviewer](https://github.com/Equim-chan/mjai-reviewer)
  - [critter-mj/akochan](https://github.com/critter-mj/akochan)
  - [Equim-chan/Mortal](https://github.com/Equim-chan/Mortal) (AGPL-3.0)
  - Miai / `mikiri`（ローカルビルドした `mikiri-cli` と対応モデルを外部ツールとして呼び出し）
