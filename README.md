# 🀄 tonpuu-ai-coach

[![CI](https://github.com/satoshiyoshinaga/tonpuu-ai-coach/actions/workflows/ci.yml/badge.svg)](https://github.com/satoshiyoshinaga/tonpuu-ai-coach/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

> **東風戦プレイヤーのための、ローカル完結型 AI 牌譜検討 & 成績トラッキングツール**  
> 東風戦にネイティブ対応した麻雀 AI `Miai (mikiri)` をメイン審判に据え、「1戦の致命傷をペライチ HTML で数十秒で振り返る体験」から「数百戦単位での段位ポイント×悪手率の相関分析」までを手元の PC だけで回せます。  
> ※すべて**対局終了後の牌譜を使った振り返り（復習・研究）専用**のツールです。

---

## 誰のどんな悩みを解決するか

雀魂（玉東・王東など）や天鳳で**東風戦をメインに打つ中〜上級者**が、日々の復習と長期の弱点改善を回すために作られています。

- **東風戦の感覚に合った AI で、1戦の復習をサッと終えたい**  
  定番の麻雀 AI 検討は半荘戦前提のものが多く、東風戦（特に東3〜東4局オーラスの速度・打点バランスやラス回避）をそのまま評価しづらい課題がありました。本ツールは `--east-only` にネイティブ対応した **`Miai (mikiri)`** が指摘した大きなミス（S/A級）だけを抽出し、「4人の河・実残り受け入れ枚数・役・他家別の放銃危険度」つきで1画面に一覧化します。
- **「ペライチの HTML を上から眺めるだけ」の軽快な検討体験を活かしたい**  
  UI の土台には、[Equim-chan/mjai-reviewer](https://github.com/Equim-chan/mjai-reviewer) が生み出した「1戦まるごと単一 HTML でざっとスクロールして俯瞰できる」優れたレポート体験を採用しています。1巡ずつ再生ボタンを押してめくる手間なく、冒頭のサマリカードで致命傷を把握し、気になった局だけアンカーで詳細へ飛べます。
- **ハルシネーションなしで事実を確認し、気になる局面だけ AI に深掘り相談したい**  
  デフォルトでは LLM を呼ばず、プログラムで厳密計算した受け入れ・役・放銃危険度のファクトパネルを即座に表示します。言語化してほしい局面があれば **「📋 局面をコピー」ボタン1つで盤面コンテキスト一式をコピー** して手元の AI（Claude / ChatGPT / Gemini 等）に投げられるほか、`--with-gemini` で HTML 内に自然言語解説を自動追記することもできます。
- **段位ポイントの増減が「運（下振れ）」か「打牌の崩れ」かを知りたい**  
  数百戦規模で「実段位 pt・平均順位」と「AI 一致率・悪手率・対リーチ押し引きミス」を同じ時間軸で重ね合わせ、不調期の原因を定量的に特定できます。
- **回数制限・課金・外部アップロードなしで回したい**  
  手元の天鳳/6 形式 JSON 牌譜をすべてローカル（Mac / Linux）で処理するため、過去数百戦の一括バックフィルも無料で実行できます。

---

## 画面イメージ（ダミーデータによる出力例）

### 1. 単発牌譜の振り返り：デュアルビュー & 決定論的ファクトパネル（`tonpuu-coach`）

`mjai-reviewer` の単一 HTML レポート冒頭に注入される振り返りカードです。左側に **4人の河・副露・リーチ・ドラを復元した卓上ビュー**、右側に **Miai の候補確率バー・向聴/実残り受け入れ計算・他家別放銃危険度テーブル・ワンクリック相談コピーボタン** が並びます（Mortal 併用時は上部のタブで瞬時にビュー切替＆`🔴両AI共通NG` を表示）：

![Single-game deterministic Miai fact panel sample](./docs/images/fact_panel_sample.png)

### 2. 長期の定点観測：段位ポイント推移 × AI解析トレンド（`tonpuu-dashboard`）

手元の牌譜から実段位ポイント・平均順位と AI 指標（`Miai S+A悪手率`・`1打平均pt損`・任意の `Mortal 一致率` / `対リーチ押引ミス`）を同じ時間軸で同期表示します。インタラクティブ HTML 版（Plotly.js）では移動平均（10/20/30/50戦）の切り替えや、グラフ上の点をクリックして該当対局の HTML レポートへ直接ジャンプできます：

![Rank point x AI trend dashboard sample](./docs/images/dashboard_sample.png)

---

## 主な機能・CLI 一覧

1. **単発牌譜 ファクトパネル & デュアルビュー HTML 注入 (`coach.cli` / `tonpuu-coach`)**
   - 4人分の河・鳴き・場風/自風・表ドラ/赤ドラ・槓ドラ（未来リーク防止済み）・実残り受け入れ枚数・聴牌時の役判定を厳密に計算し、`Miai C`（東風・`pt_loss` 基準 S≥0.40 / A≥0.15 pt）の候補評価と全37牌×他家3人の **放銃危険度（`tile_danger`）** を HTML レポート内へ直接注入します（任意で `--with-gemini` 自然言語解説も併用可）。
2. **Miai 時系列トラッキング & 推移グラフ (`coach.miai_stats` / `tonpuu-miai-stats`)**
   - `miai_summary.jsonl` とキャッシュから、S級ミス数・S+A悪手率・AI一致率・1打平均 pt 損・両AI共通NG の時系列推移・前半 vs 後半比較・月別集計・3段 PNG グラフを出力します（`--backfill-last` / `--backfill-all` で過去対局の一括バックフィルにも対応）。
3. **段位ポイント推移 × AI解析 インタラクティブダッシュボード (`coach.dashboard` / `tonpuu-dashboard`)**
   - 実段位ポイント（`rate`）・着順と AI 解析指標を同期表示する単一 HTML ダッシュボード（Plotly.js）および 4段 PNG（`--png-out`）を生成します。
4. **複数対局 横断プロファイル (`coach.profile` / `tonpuu-profile`)**
   - 複数対局の横断集計、巡目別・着順別・カテゴリ別の癖、成長トレンドを Markdown / HTML ダッシュボード / JSON で出力します（`--llm` で Gemini 総合診断も追記可）。
5. **（オプション）Mortal デュアル AI クロスチェック & 統計 (`tonpuu-crosscheck` / `tonpuu-stats`)**
   - Mortal を第2審判として併用時、複数対局で独立した2つの AI が同時に指摘した「言い訳できない悪手（🔴両AI共通NG）」と東風オーラス等の AI 割れ局面を分離集計します。
6. **ローカル自動レビュー受付サーバー (`server.py` / `tonpuu-server`)**
   - `127.0.0.1:8765` で天鳳/6 JSON 牌譜を受け取り、ベース HTML 生成 → Miai (`mikiri --outcome`) 自動集計 → ファクトパネル注入 → `point_ai_dashboard.html` 自動更新までをバックグラウンドで一括実行します。
   - Python コア機能は **標準ライブラリのみ** で動作します（PNG グラフ出力時のみ任意で `matplotlib` を使用）。

---

## ディレクトリ構成

```text
tonpuu-ai-coach/
├── coach/                     # 解析・盤面復元・Miai統合・ダッシュボード・横断分析・Gemini連携
│   ├── cli.py                 # 単発 HTML レポート → Miai ファクトパネル & デュアルビュー注入（任意で --with-gemini）
│   ├── mjai_converter.py      # 純粋な Tenhou/6 -> MJAI 変換・実アクション推定・手牌復元
│   ├── mikiri_runner.py       # mikiri-cli 実行・ディスクキャッシュ・並列実行
│   ├── miai_adapter.py        # Miai 結果 -> GameReview 変換・Mortal クロスチェック突合
│   ├── verify.py              # ローカル牌譜（inbox/*.json）一括整合性検証 CLI（tonpuu-verify）
│   ├── miai_stats.py          # Miai 時系列トラッキング・バックフィル・3段 PNG グラフ出力
│   ├── dashboard.py           # 段位ポイント推移 × AI解析 インタラクティブ HTML ダッシュボード CLI
│   ├── crosscheck.py          # （オプション）Miai × Mortal 複数対局横断クロスチェック CLI
│   ├── profile.py             # 複数対局 横断分析＆HTML ダッシュボード出力
│   ├── stats.py               # （オプション）Mortal 時系列悪手率・弱点分析・PNG グラフ出力
│   ├── board_snapshot.py      # 天鳳 JSON からの厳密な盤面スナップショット復元
│   ├── shanten.py             # 向聴数・実残り受け入れ・役判定
│   ├── gemini_coach.py        # Gemini API プロンプト生成＆呼び出し
│   ├── server.py              # ローカル自動レビュー受付 HTTP サーバー本体（Origin/SSRF防御付き）
│   └── parser.py / renderer.py / table_renderer.py / portfolio.py / portfolio_html.py
├── server.py                  # 互換エントリポイント（`tonpuu-server` / `python3 server.py`）
├── docker/
│   ├── akochan-reviewer/      # mjai-reviewer 単一 HTML レポート生成用ベース Dockerfile
│   └── mortal-reviewer/       # （オプション）第2審判 Mortal v4 + mjai-reviewer Dockerfile
├── docs/
│   ├── ARCHITECTURE.md        # 内部構成・モジュール依存関係・不変条件（AI・開発者向け1枚地図）
│   └── images/                # README 用サンプル出力画像（ダミーデータ生成）
├── tests/                     # ユニットテスト & 回帰テストスイート
├── data/                      # ローカル作業領域（Git 管理外: inbox/, reports/）
└── models/                    # Miai / 任意の Mortal モデル配置先（Git 管理外）
```

---

## クイックスタート

### 1. セットアップ

> **前提**: **Python 3.11 以上**が必要です。macOS 標準の `/usr/bin/python3`（3.9 系）では `pip install -e` が失敗するため、Homebrew 等でインストールした Python 3.11+（例: `python3.11` / `python3.12` / `python3.14`）を使用してください。

```bash
git clone https://github.com/satoshiyoshinaga/tonpuu-ai-coach.git
cd tonpuu-ai-coach

# 環境変数テンプレートをコピー（Gemini 解説も使う場合は GEMINI_API_KEY を設定）
cp .env.example .env

# 任意：CLI コマンド登録や PNG グラフ描画（matplotlib）を使う場合
# （python3 が 3.11 未満の場合は python3.12 等に読み替えてください）
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[plot]"
```

`pip install -e .` を行うと、`python3 -m coach.*` に加えて `tonpuu-coach` / `tonpuu-miai-stats` / `tonpuu-dashboard` / `tonpuu-profile` / `tonpuu-crosscheck` / `tonpuu-stats` / `tonpuu-server` コマンドが利用できます。

### 2. 既存の `mjai-reviewer` HTML レポートにファクトパネルを注入する（Docker 不要）

すでに `mjai-reviewer` 出力の HTML レポートと対応する天鳳/6 JSON が手元にあれば、ローカルに Miai (`mikiri-cli` + モデル) を配置してすぐに `coach.cli` を試せます。

```bash
# デフォルト：決定論的 Miai ファクトパネル＋局面コピーボタンを HTML へ埋め込む（API 不要・無料）
python3 -m coach.cli data/reports/example_game.html

# 任意：Gemini API による自然言語解説も追記する場合
python3 -m coach.cli data/reports/example_game.html --with-gemini

# プロンプト内容だけ確認（API 呼び出しなし）
python3 -m coach.cli data/reports/example_game.html --with-gemini --dry-run
```

### 3. 複数対局の時系列トラッキング・ダッシュボード・横断分析

天鳳/6 JSON を `data/inbox/`（手動配置する場合はファイル名 `<ref>.json` を JSON 内の `"ref"` 値と一致させてください）、対応する HTML レポートを `data/reports/` に配置した状態で実行します（`.env` に `TARGET_PLAYER_NAME` を設定しておくと `--player` を省略できます）。

```bash
# Miai 時系列トラッキング & 3段 PNG グラフ出力（過去対局のバックフィルにも対応）
python3 -m coach.miai_stats --player "YourPlayerName" --backfill-last 20 --by-date --open

# 段位ポイント推移 × AI解析 インタラクティブ HTML ダッシュボード生成
python3 -m coach.dashboard --player "YourPlayerName" --open

# 複数対局の横断分析（Markdown + HTML ダッシュボード生成、--llm で Gemini 総合診断も追記可）
python3 -m coach.profile --player "YourPlayerName"

# （オプション：Mortal 併用時）Miai × Mortal デュアル AI クロスチェック & Mortal 時系列グラフ
python3 -m coach.crosscheck --player "YourPlayerName" --last 20 --workers 4
python3 -m coach.stats --by-date --open
```

### 4. ローカル自動レビュー環境（Miai + Docker `mjai-reviewer` + `server.py`）

> **前提**: `mikiri` ビルド用に **CMake 3.16 以上・C++17 コンパイラ**、ベース HTML レポート生成用に **Docker（Docker Desktop / OrbStack 等）** が起動していること。

#### 1. Miai (`mikiri`) ネイティブ解析のビルドと配置（必須・メイン審判）

東風戦のメイン審判となる [nanomena/mikiri](https://github.com/nanomena/mikiri) をリポジトリ直下に clone してネイティブビルドし、Miai の4人打ちモデル（例：`riichi-4p-2612.safetensors`）を `./models/` へ配置します：

```bash
# mikiri-cli をネイティブビルド（build/native/ 配下に mikiri-cli と mikiri.json が生成されます）
git clone https://github.com/nanomena/mikiri.git mikiri
cmake -S mikiri -B mikiri/build/native -DCMAKE_BUILD_TYPE=Release -DMIKIRI_ENABLE_NATIVE_ARCH=ON
cmake --build mikiri/build/native
```

> **注意**: `mikiri-cli` は起動時に**バイナリと同じディレクトリにある `mikiri.json`** を読み込みます。ビルド済みバイナリを別ディレクトリへコピーして使う場合は、`mikiri.json` も必ず同じディレクトリに配置してください。

デフォルトパスと異なる場所へ配置する場合は `.env` で指定します：

```bash
# .env
MIKIRI_CLI=./mikiri/build/native/mikiri-cli
MIKIRI_MODEL=./models/riichi-4p-2612.safetensors
MIAI_BOT=C
```

#### 2. ベース Docker イメージのビルドと受付サーバーの起動

単一ページ HTML レポートの土台を生成する `mjai-reviewer` ベースイメージをビルドして受付サーバーを起動します（外部モデルウェイト不要でそのまま動作し、Miai の決定論的ファクトパネルがメイン表示されます）：

```bash
docker build -t akochan-reviewer:local docker/akochan-reviewer
tonpuu-server --player "YourPlayerName"
```

別ターミナルや手元のスクリプトから `POST http://127.0.0.1:8765/review` へ天鳳/6 JSON を送信すると、`data/inbox/` に保存 → HTML レポート土台生成 → Miai (`--outcome`) 解析＆ファクトパネル注入（任意で `--with-gemini` 解説追記）→ `point_ai_dashboard.html` 自動更新まで自動で走ります：

```bash
curl -X POST http://127.0.0.1:8765/review \
  -H "Content-Type: application/json" \
  --data-binary @path/to/your_game.json
```

（クロスサイト悪用防止のため、ブラウザからの `Origin` は拡張機能・ローカルホスト・公式ドメインのみ許可し、`/fetch-url` は公式牌譜配信 HTTPS ホストのみ許可しています。）

#### 3. （オプション）Mortal v4 の併用（第2審判・クロスチェック用）

手元に Mortal v4 の学習済みモデル（`models/mortal.pth` および `models/grp.pth`）がある場合は、`mortal-reviewer` イメージを追加ビルドして第2審判（タブトグル比較＆`🔴両AI共通NG` クロスチェック）として併用できます。

> **注：Mortal の東風戦での扱いについて**  
> 標準の Mortal および `mjai-reviewer -e mortal` は半荘戦（東南戦）前提で設計されており、そのままでは東風戦の牌譜を入力できません。本リポジトリでは `server.py` 側で `mjai-reviewer` の東風ガードを透過的に回避して東1〜東4局を解析できるようにし、`docker/mortal-reviewer` 側で推論専用チェックポイントや独自 fine-tune モデルの読み込みにも対応させています。  
> ただし Mortal 本体の特徴量表現には東風戦フラグがないため、半荘ベースの評価（特に東4局オーラスの押し引きや打点/速度バランス）が残ります。東風戦の振り返りでは **ネイティブに `--east-only` 対応している Miai (`mikiri`) を必ずメイン審判とし、Mortal は手組み・押し引きのクロスチェック（🔴両AI共通NG の抽出）用オプションとして併用する構成** を推奨します。

```bash
docker build -f docker/mortal-reviewer/Dockerfile -t mortal-reviewer:local .

tonpuu-server --engine mortal --player "YourPlayerName" \
  --mortal-model models/mortal.pth \
  --grp-model models/grp.pth
```

---

## LLM 解説の性質と限界（決定論的ファクト vs 事後言語化）

本ツールでは、「**厳密に計算された事実（ファクト）**」と「**LLM による自然言語の解釈**」を意図的に分離しています。

- **決定論的ファクト（パネルに表示される数値）**: 4人の河・副露・ドラ・実残り受け入れ枚数・役判定、および Miai (`mikiri`) が算出した候補ごとの期待段位 pt・選択確率・他家別放銃危険度はすべて決定論的な計算結果です。
- **LLM による理由解説（局面コピー相談 / `--with-gemini`）**: Miai 自体は打牌の「理由文」を出力しないため、LLM 側の解説は**算出済みの数値ファクトと盤面から戦術的な理由を逆算して言語化したもの**です。人間の理論として筋が通っていても、Miai のニューラルネット内部で最も重く効いた要因と100%一致する保証はなく、解釈のズレや見落としが生じる可能性があります。
- **より厳密に確かめたい場合（What-if 検証）**: 解説の根拠に疑問が残る重要な局面では、特定の条件だけを変えた局面（河の見え枚数・宣言牌・ドラ・点差など）を `mikiri-cli` に再入力し、評価値や放銃危険度がどう変動するかを比べることで、その要因が実際に支配的だったかを実験的に裏付けられます。

---

## テスト

標準ライブラリの `unittest` のみで全テストを実行できます（内部構成と不変条件は [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) を参照）：

```bash
python3 -m unittest discover -s tests -v

# 任意: 手元のローカル牌譜全体（inbox/*.json）に対する一括整合性検証
python3 -m coach.verify --inbox /path/to/inbox --player "<PlayerName>"
```

---

## 謝辞・ライセンス（Acknowledgments & License）

- 本リポジトリのソースコードは **MIT License** です（[LICENSE](./LICENSE)）。
- **Respect & Credits**:
  - **[Equim-chan/mjai-reviewer](https://github.com/Equim-chan/mjai-reviewer)** — 「1戦まるごと1枚の単一 HTML で軽快に俯瞰できる」素晴らしい牌譜検討ビューア体験を土台として活用させていただいています。
  - **Miai / [`nanomena/mikiri`](https://github.com/nanomena/mikiri)** — 東風戦（`--east-only`）にネイティブ対応した高速な C++ 推論エンジン・モデルを、メイン審判として外部 CLI 連携で利用しています。
  - **[Equim-chan/Mortal](https://github.com/Equim-chan/Mortal)** (AGPL-3.0) / **[critter-mj/akochan](https://github.com/critter-mj/akochan)** — 任意の第2審判およびベース HTML 生成エンジンとして連携しています。
- 本ツールと連携する外部オープンソースソフトウェアおよび学習済みモデルは各プロジェクトのライセンスに従います（本リポジトリには外部プロジェクトのコード本体・学習済みウェイトを同梱していません）。
