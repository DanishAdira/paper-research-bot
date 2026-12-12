# paper-research-bot 仕様書
 
## 1. 目的とスコープ
 
自分の研究テーマに関連する論文を、毎朝1件、日本語の要約付きでメールで受け取る。2〜3日で作れる最小構成とし、選定精度の評価は最小限にとどめる。
 
### やること
 
- arXiv と OpenAlex から、過去5年以内に公開された論文を研究テーマのキーワードで収集する
- 埋め込みによる類似度で、研究プロファイルとの関連度をスコア化する
- 未配信の候補から毎朝1件を選び、アブストラクトのみを根拠に要約してメール配信する
- 最小限の評価（関連論文と無関係な論文でスコアが分かれるかの確認）
 
### やらないこと（将来の拡張）
 
- 生成AIによる二次選定（関連度の判定と理由付け）
- 論文本文（PDF）の読み込み
- 興味あり／なしのフィードバック
- 研究室メンバーへの展開
- ベクトルデータベースの導入
 
## 2. 要件
 
| 項目 | 内容 |
|---|---|
| 配信頻度 | 毎日1件（毎朝 8:15 JST） |
| 対象期間 | 実行日から遡って5年以内に公開された論文 |
| データソース | arXiv API、OpenAlex API |
| 重複 | 一度配信した論文は二度と配信しない |
| 要約の根拠 | タイトルとアブストラクトのみ（Web検索は使わない） |
| 要約の言語 | 日本語 |
| 通知 | Amazon SNS のメール購読 |
| 費用 | 月数百円以内 |
 
## 3. アーキテクチャ
 
1つの Lambda を、イベントの `mode` で「収集」と「配信」に使い分ける。
 
```
EventBridge Scheduler（毎週月曜 3:00 JST）── {"mode": "collect"}
        │
        ▼
Lambda: paper-research-bot（collect）
  ├─ profile.yaml のキーワードで arXiv / OpenAlex を検索（過去5年）
  ├─ 正規化・重複排除（論文ID、タイトル）
  ├─ DynamoDB に未登録の論文だけを残す
  ├─ Gemini 埋め込みでプロファイルと論文をベクトル化
  ├─ コサイン類似度でスコア化
  └─ DynamoDB に status=candidate で保存（スコア分布をログ出力）
 
EventBridge Scheduler（毎日 8:15 JST）── {"mode": "digest"}
        │
        ▼
Lambda: paper-research-bot（digest）
  ├─ DynamoDB の未配信候補から、今日の観点（日替わりで順番に回す）のスコア上位K件を取り、1件をランダムに選ぶ
  ├─ Gemini で要約（アブストラクトのみ、検索なし）
  ├─ S3 に要約を保存
  ├─ DynamoDB の status を sent に更新
  └─ SNS でメール配信
```
 
## 4. データソース
 
**実装前に、各APIの最新の公式ドキュメントで、エンドポイント、パラメータ名、利用条件、レート制限を確認すること。** 以下は設計の方針であり、パラメータ名などは確認後に調整してよい。
 
### 4.1 arXiv API
 
- 検索クエリは `profile.yaml` の各観点の `queries` から組み立てる
- 投稿日で5年以内に絞る
- 1クエリあたりの取得件数は `MAX_RESULTS_PER_QUERY`（初期値 50）
- 連続リクエストの間隔は公式の要請に従って空ける（目安3秒）
- レスポンスは Atom 形式。`xml.etree.ElementTree` で解析する
- 論文IDはバージョンを除去する（`2401.01234v2` → `2401.01234`）
 
### 4.2 OpenAlex API
 
- 同じく `queries` で検索し、公開日で5年以内に絞る
- アブストラクトのない論文、撤回された論文は除外する
- 英語の論文に絞る
- アブストラクトは単語→出現位置の辞書（inverted index）形式で返るので、テキストに復元する関数を作る（単体テスト必須）
- 利用時の連絡先（mailto）や APIキーの要否を確認し、必要なら `OPENALEX_MAILTO` などの環境変数で渡す
  - 確認結果（2026-12-05）: mailto は 2026年2月に廃止され無視される。APIキーは任意で、キーなしでも1日 $0.10（検索100回分）使える。週1回・数十クエリの収集では足りるため、キーも mailto も使わない
 
### 4.3 正規化と重複排除
 
共通の論文レコードに変換する。
 
| フィールド | 内容 |
|---|---|
| `paper_id` | 主キー。arXiv論文は `arxiv:<バージョンなしID>`、DOIがあれば `doi:<小文字のDOI>` |
| `title` | タイトル |
| `abstract` | アブストラクト |
| `authors` | 著者名のリスト（先頭10名まで） |
| `published_date` | 公開日（YYYY-MM-DD） |
| `venue` | 掲載誌・会議名（あれば） |
| `url` | 論文ページのURL |
| `sources` | 取得元（`arxiv` / `openalex`） |
| `title_key` | 重複判定用。小文字化し英数字以外を除去したタイトル |
 
重複排除のルール:
 
- arXiv の DOI（`10.48550/arxiv.<ID>`）は `arxiv:<ID>` に正規化する
- 同じ収集実行内では、`paper_id` と `title_key` の両方で重複を除く
- DynamoDB への書き込みは `attribute_not_exists(paper_id)` 条件付きにし、既存の論文（配信済みを含む）を上書きしない
 
既知の制限: プレプリントと出版版で DOI が異なる場合、別の収集実行で重複して登録されることがある。今回は許容する。
 
## 5. 研究プロファイル
 
`lambda/paper/profile.yaml` に置き、Git で管理する。テーマを1つの文章にまとめると特徴が平均化されるため、観点ごとに分ける。埋め込み用の説明文 `text` と、収集用の検索語 `queries` を持たせる。

以下は version 1。**最新の内容は `lambda/paper/profile.yaml` を正とする**（v2: 網目メロン（netted melon / muskmelon）に寄せて text と queries を調整。変更履歴はファイル先頭のコメント参照）。
  
```yaml
version: 1
aspects:
  - id: fruit_quality_image
    label: 画像による果実品質推定
    text: >
      Non-destructive estimation of fruit quality such as sugar content and
      ripeness from images using deep learning, including melon and other fruits.
    queries:
      - melon quality estimation image
      - fruit sugar content non-destructive deep learning
      - fruit ripeness estimation computer vision
 
  - id: growth_monitoring
    label: 生育モニタリング
    text: >
      Monitoring crop growth in greenhouses using time-series images and
      environmental sensor data, including plant phenotyping.
    queries:
      - greenhouse crop growth monitoring images
      - plant phenotyping time series deep learning
 
  - id: state_space_model
    label: 深層状態空間モデル
    text: >
      Deep state-space models for time-series prediction and latent state
      estimation, applied to crop growth or environmental dynamics.
    queries:
      - deep state space model crop growth
      - deep state space model time series prediction
      - latent dynamics model agriculture time series
 
  - id: fruit_segmentation
    label: 果実のセグメンテーション
    text: >
      Instance and semantic segmentation of fruits and plant organs in
      agricultural images for measurement and quality analysis.
    queries:
      - fruit segmentation deep learning agriculture
      - melon segmentation
      - fruit instance segmentation greenhouse
 
  - id: greenhouse_iot
    label: 施設園芸のIoTセンシング
    text: >
      IoT sensor networks and cloud data pipelines for greenhouse environment
      monitoring and smart agriculture.
    queries:
      - greenhouse IoT sensor network monitoring
      - smart agriculture cloud data pipeline

  - id: graph_structure_prediction
    label: グラフ構造による形態・パターン形成予測
    text: >
      Graph-based modeling of plant and fruit morphology, including graph neural
      networks for predicting structural patterns such as fruit surface netting,
      skin cracking, and branching structures from images or time-series data.
    queries:
      - graph neural network plant phenotyping
      - graph neural network agriculture
      - plant structure graph representation learning
      - fruit skin cracking prediction
      - netted melon rind pattern
      - spatio-temporal graph neural network growth prediction

  - id: cloud_cultivation_support
    label: クラウドを用いた栽培支援システム
    text: >
      Cloud-based decision support systems and platforms for crop cultivation,
      integrating sensor data, images, and machine learning inference to assist
      growers, including greenhouse digital twins and smart farming services.
    queries:
      - cloud-based decision support system agriculture
      - smart farming platform machine learning
      - greenhouse digital twin
      - agricultural data platform IoT cloud
      - crop management decision support deep learning

  - id: melon_cultivation_physiology
    label: 温室メロンの栽培・果実特性
    text: >
      Cultivation and fruit physiology of greenhouse melon and related cucurbits,
      including fruit development, growth dynamics, effects of environmental
      conditions on fruit quality, and rind or surface characteristics.
    queries:
      - Cucumis melo fruit development
      - melon fruit quality environmental factors
      - greenhouse melon cultivation
      - cucurbit fruit growth model
      - fruit expansion growth dynamics
      - melon rind netting formation

  - id: crop_environment_modeling
    label: 環境データを用いた作物生育モデリング
    text: >
      Data-driven and hybrid modeling of crop growth and fruit development using
      greenhouse environmental data such as temperature, humidity, radiation,
      and CO2, combining physiological knowledge with machine learning.
    queries:
      - crop growth model machine learning environmental data
      - hybrid process-based machine learning crop model
      - greenhouse microclimate crop yield prediction
      - physics-informed neural network agriculture
```
 
## 6. スコアリング
 
- 埋め込みモデル名は環境変数 `GEMINI_EMBED_MODEL` で指定する。利用可能なモデルは、Gemini のモデル一覧から `embedContent` に対応するものを確認する（既存の `scripts/list_gemini_models.py` を `embedContent` で絞り込めるよう改修してよい）
- プロファイル側は検索クエリ用、論文側は検索対象の文書用のタスク種別を指定する（APIで指定できる場合）
- 次元数は 768 程度に落としてよい。類似度計算の前にベクトルを正規化する
- 論文側の入力は `タイトル + "\n" + アブストラクト`
- 埋め込みは複数件をまとめて送る（一括リクエストの上限はドキュメントで確認）
- スコア = 各観点とのコサイン類似度の最大値。最大となった観点を `best_aspect` として保存する
- 類似度計算は numpy で行う（ベクトルデータベースは使わない）
- プロファイルの埋め込みは収集のたびに計算する（観点数が少ないため）
- 論文のベクトルは保存しない（スコアだけを保存する）
- 確認結果（2026-12-05）: `gemini-embedding-2`（安定版、001 の後継として推奨）を使う
  - `task_type` は使えないため、テキストの先頭に指示を付ける。プロファイル側は `task: search result | query: {text}`、論文側は `title: {タイトル} | text: {アブストラクト}`（上の「タイトル + "\n" + アブストラクト」の代わり）
  - 複数のテキストを1つの `contents` にまとめると1本のベクトルに集約されるため、1件ずつ `Content` で包んで送り、出力の件数を確認する
  - 1リクエストあたりの上限件数はドキュメントに記載がないため、100件ずつ送る
 
## 7. 選定ロジック（digest）
 
観点ごとに順番に配信する（2026-12-05 変更。スコアは「各観点との類似度の最大値」のため、一般的な観点ほど高くなりやすく、全体の上位から選ぶと特定の観点に偏ることが Step 5 で分かったため）。

1. `status=candidate` かつ `published_date` が5年以内の論文を、スコアの高い順に取得する
2. `MIN_SCORE`（0.70）未満を除外する
3. 今日の観点を決める: 現在の profile.yaml の観点の並び順で、日付ごとに1つずつ順番に回す（例: 1970-01-01 からの日数 % 観点数）。状態は保存しない
4. 今日の観点を `best_aspect` に持つ候補の上位 `TOP_K`（初期値 10）件から1件をランダムに選ぶ
5. 今日の観点に候補がなければ、並び順で次の観点に進む（一巡しても無ければ候補なし）
6. 候補が0件なら、「候補なし」のメールを送って終了する

補足: 現在の profile.yaml に無い観点ID（古い version で付いた `best_aspect`）の候補は選ばれない。
 
## 8. 要約
 
- 生成モデルは環境変数 `GEMINI_MODEL`（初期値 `gemini-3.5-flash-lite`）
- **Google検索（grounding）は使わない**
- 入力: タイトル、著者、公開日、掲載先、アブストラクト、一致した観点の `label` と `text`
- 出力は日本語のMarkdownで、次の見出しを含める
 
```
# タイトル
## URL
## 目的
## 手法
## 結果
## 自分の研究との関連（例：関連度 ★★☆）
```
 
- プロンプトで「アブストラクトに書かれていないことは書かず、『アブストラクトに記載なし』と書く」と指示する
- 「自分の研究との関連」は、一致した観点の説明をもとに、どの点で参考になりそうかを書かせる（推測であることが分かる書き方にする）
- 実装の方針（2026-12-13 追記）:
  - タイトル・URL・関連度の★はコード側で埋め込み、Gemini には「目的」「手法」「結果」「自分の研究との関連」の本文だけを書かせる（URL などを生成させると誤った値が混じるおそれがあるため）
  - 関連度の★は生成AIに判定させず、選ばれた論文が**全候補（全観点、§7 の1〜2で絞り込んだ後）**の中で上位何割に入るかで決める（案A）。閾値は環境変数 `STAR_THRESHOLDS`（既定 `0.1,0.3`: 上位10%以内 ★★★ / 30%以内 ★★☆ / それ以外 ★☆☆）。値を増やすと段階も増える（例 `0.05,0.2,0.5` → 最大★4つ）
  - 2026-12-12 変更: 当初は「その観点の候補の中で上位何割か」で決めていたが、観点の上位 `TOP_K` 件から選ぶため、候補の多い観点ではほぼ常に★★★になった（初回の配信は 137件中9位で★★★）。そのため全候補の中での順位に変えた。メールには全体と観点内の両方の順位を載せる
 
## 9. 通知
 
- SNS トピック `paper-research-bot-notify` を新規作成する（企業研究のトピックとは分ける）
- 購読（メールアドレス）は CDK に書かず、ユーザーが CLI で登録する
- 件名は ASCII のみ・100文字未満: `[paper-research-bot] 2026-12-06 Daily Paper`
- エラー時の件名: `[paper-research-bot] 2026-12-06 ERROR`
- 本文の構成:
 
```
本日の論文（2026年12月6日）
 
タイトル: ...
著者: A, B, C ほか
公開日: 2024-05-12
掲載先: ...
URL: ...
関連スコア: 0.712（観点: 深層状態空間モデル）
取得元: arxiv, openalex
 
============================================================
（要約本文）
============================================================
保存先: s3://.../digests/2026/12/06/<id>.md
```
 
- 本文は256KBの上限に収まるよう、UTF-8 のバイト数で切り詰める処理を入れる
 
## 10. データモデル
 
### DynamoDB テーブル `paper-research-papers`
 
| 属性 | 型 | 内容 |
|---|---|---|
| `paper_id` | S | 主キー |
| `title`, `abstract`, `authors`, `published_date`, `venue`, `url`, `sources`, `title_key` | | 4.3 の正規化レコード |
| `score` | N | 関連スコア（Decimal で保存） |
| `best_aspect` | S | 最も一致した観点ID |
| `status` | S | `candidate` または `sent` |
| `profile_version` | N | スコア計算時の profile.yaml の version |
| `collected_at` | S | 収集日時（ISO8601） |
| `sent_at` | S | 配信日時（配信時のみ） |
| `s3_key` | S | 要約の保存先（配信時のみ） |
 
GSI `status-score-index`: パーティションキー `status`（S）、ソートキー `score`（N）。digest では `status=candidate` を降順で Query する。
- 射影は `INCLUDE`（`best_aspect`、`published_date`）とする（2026-12-13 追記）。案1・案A では毎日すべての候補を読んで観点ごとに分けるため、アブストラクトなどを GSI に含めない。選んだ1件だけを本体のテーブルから全項目で取得する
 
### S3
 
- 要約: `digests/YYYY/MM/DD/<paper_idのファイル名に安全な形>.md`
 
## 11. AWS リソース（CDK）
 
スタック名は `PaperResearchBotStack`。`CompanyResearchBotStack` は `app.py` から削除する。
 
| リソース | 設定 |
|---|---|
| DynamoDB | `paper-research-papers`、オンデマンド、GSI `status-score-index` |
| S3 | パブリックアクセス全ブロック、SSL必須、S3管理の暗号化 |
| Lambda | `paper-research-bot`、Python 3.12、x86_64、512MB、タイムアウト15分、非同期リトライ0回 |
| Lambda レイヤー | `build/layer`（google-genai、numpy、pyyaml） |
| ロググループ | `/aws/lambda/paper-research-bot`、保持30日 |
| SNS | `paper-research-bot-notify` |
| Scheduler | 収集: 毎週月曜 3:00 JST / 配信: 毎日 8:15 JST（Asia/Tokyo、リトライ2回、有効期限1時間） |
| Parameter Store | ユーザーが手動登録した `/paper-research-bot/gemini-api-key` を参照し、読み取り権限のみ付与（CDKでは作成しない） |
| CloudWatch Alarm | Lambda のエラー数が1以上で SNS に通知（Day 3） |
 
削除ポリシーは開発中は `DESTROY`、Day 3 で DynamoDB と S3 を `RETAIN` に変更する。
 
権限は各リソース単位で最小限に付与する（テーブルの読み書き、バケットへの書き込み、トピックへの publish、パラメータの読み取り）。
 
## 12. 環境変数
 
| 変数 | 初期値 | 内容 |
|---|---|---|
| `PAPERS_TABLE` | CDK から | テーブル名 |
| `STATUS_INDEX` | `status-score-index` | GSI名 |
| `DIGEST_BUCKET` | CDK から | バケット名 |
| `NOTIFY_TOPIC_ARN` | CDK から | トピックARN |
| `GEMINI_PARAM_NAME` | `/paper-research-bot/gemini-api-key` | APIキーのパラメータ名 |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | 要約用モデル |
| `GEMINI_EMBED_MODEL` | `gemini-embedding-2` | 埋め込み用モデル |
| `EMBED_DIM` | `768` | 埋め込みの次元数 |
| `LOOKBACK_YEARS` | `5` | 対象期間 |
| `MAX_RESULTS_PER_QUERY` | `50` | 1クエリあたりの取得件数 |
| `TOP_K` | `10` | 選定時の上位件数 |
| `MIN_SCORE` | `0.70` | スコアの下限（CDK で設定。コードの既定値は 0。§18） |
| `STAR_THRESHOLDS` | `0.1,0.3` | 関連度★の閾値（全候補の中で上位何割か。§8） |
| ~~`OPENALEX_MAILTO`~~ | — | 不要（mailto 廃止のため。§4.2 参照） |
 
## 13. イベント
 
| イベント | 動作 |
|---|---|
| `{"mode": "collect"}` | 収集とスコアリング |
| `{"mode": "collect", "dry_run": true}` | 収集とスコアリングのみ行い、DynamoDB に書かず上位20件をログに出す |
| `{"mode": "digest"}` | 1件選んで要約・保存・配信 |
| `{"mode": "digest", "notify": false}` | メールを送らない（テスト用） |
 
## 14. エラー処理
 
- 収集: 1つのクエリやデータソースの失敗で全体を止めない。失敗したクエリをログに残し、残りを処理する。最終的に失敗があれば、件数を含めて SNS で通知する
- 配信: 要約や保存に失敗した場合は `status` を更新せず（翌日また候補になる）、エラーメールを送ってから例外を投げる
- Gemini の402（前払いクレジット不足）はエラー文で判別できるようにし、メールの本文に「クレジット残高不足の可能性」と明記する
 
## 15. 最小限の評価
 
厳密な評価は行わないが、次の2つで「プロファイルが機能しているか」と「閾値の目安」だけ確認する。
 
### 15.1 `scripts/evaluate_profile.py`
 
- 入力: `eval/labeled.yaml`
 
```yaml
papers:
  - id: arxiv:2401.01234
    label: 1   # 自分の研究に関連する
  - id: doi:10.1016/j.compag.2023.xxxxx
    label: 1
  - id: arxiv:2402.05678
    label: 0   # 無関係
```
 
- 関連（1）と無関係（0）を、それぞれ5〜10件ずつユーザーが用意する
- 処理: 各論文のメタデータを OpenAlex / arXiv から取得 → 埋め込み → スコア計算
- 出力:
  - 論文ごとのスコア・一致した観点・ラベルの一覧（スコア降順）
  - 関連グループと無関係グループの平均スコア
  - ペアワイズ正解率（関連論文のスコアが無関係論文のスコアを上回るペアの割合。AUCに相当）
  - 閾値の目安（例: 関連グループの最小値と無関係グループの最大値の中間）
 
目安: ペアワイズ正解率が0.8以上なら十分とし、下回る場合はプロファイルの `text` を調整する。
 
### 15.2 収集時のスコア分布
 
- `collect` の最後に、スコアの最小・中央値・90パーセンタイル・最大と、上位10件のタイトルをログに出す
- `dry_run` で、デプロイ前にローカルからも同じ確認ができるようにする（`scripts/preview_collect.py`）
 
## 16. リポジトリ構成
 
```
paper-research-bot/
├── app.py                         # PaperResearchBotStack のみ
├── cdk.json
├── requirements.txt               # CDK
├── requirements-dev.txt           # boto3, google-genai, numpy, pyyaml, pytest
├── CLAUDE.md
├── README.md
├── docs/
│   └── SPEC.md
├── infra/
│   └── paper_research_bot_stack.py
├── lambda/
│   └── paper/
│       ├── handler.py             # mode で collect / digest を振り分け
│       ├── config.py
│       ├── profile.yaml
│       ├── profile_loader.py
│       ├── arxiv_client.py
│       ├── openalex_client.py
│       ├── normalizer.py          # ID正規化、title_key、重複排除
│       ├── embedder.py
│       ├── scorer.py              # コサイン類似度、best_aspect
│       ├── selector.py
│       ├── summarizer.py
│       ├── storage.py             # DynamoDB・S3
│       ├── notifier.py
│       └── requirements.txt       # google-genai, numpy, pyyaml
├── scripts/
│   ├── list_gemini_models.py
│   ├── preview_collect.py
│   └── evaluate_profile.py
├── eval/
│   └── labeled.yaml
└── tests/
```
 
`.gitignore` に `build/`、`out/`、`cdk.out/`、`.venv/`、`py/` を含める。
 
## 17. 実装手順
 
各ステップの完了時に、確認方法を示してユーザーの確認を待つこと。
 
### Day 1: 収集・スコアリングと最小評価（AWSへのデプロイなし）
 
前提: ユーザーが本プロジェクト専用の Gemini APIキーを `/paper-research-bot/gemini-api-key`（SecureString）に登録済みであること。ローカルスクリプトもこのパラメータからキーを取得する。
 
1. **リポジトリの整理**
   - 企業研究用のコード（`lambda/report/`、EDINET関連スクリプト、`infra/company_research_bot_stack.py`）から、流用するパターン（Gemini クライアント、通知、レイヤー構成、CDKの書き方）を確認したうえで削除する
   - `app.py` を `PaperResearchBotStack` のみにする（この時点では空のスタックでよい）
   - 完了条件: `cdk synth` が通り、出力に `CompanyResearchBotStack` が含まれない
2. **プロファイルと設定**: `profile.yaml`、`profile_loader.py`、`config.py`
3. **収集**: `arxiv_client.py`、`openalex_client.py`、`normalizer.py`（公式ドキュメントで仕様確認してから実装）
4. **埋め込みとスコアリング**: `embedder.py`、`scorer.py`
5. **ローカル確認**: `scripts/preview_collect.py` で収集〜スコアリングを実行
   - 完了条件: 各ソースから論文が取得でき、スコア上位20件と分布が表示される
6. **最小評価**: `scripts/evaluate_profile.py`
   - ユーザーが `eval/labeled.yaml` を用意して実行し、必要ならプロファイルを調整する
   - 完了条件: ペアワイズ正解率と閾値の目安が表示される
7. 純粋関数の単体テスト
 
### Day 2: 配信とAWSデプロイ
 
1. **保存**: `storage.py`（条件付き書き込み、GSI での取得、status 更新、S3保存）
2. **選定・要約・通知**: `selector.py`、`summarizer.py`、`notifier.py`
3. **ハンドラ**: `handler.py`（collect / digest、dry_run、notify）
4. **CDK**: DynamoDB、S3、Lambda、レイヤー、ロググループ、SNS、権限
   - 完了条件: `cdk diff` で想定リソースのみが追加され、既存スタックに変更がない
5. **デプロイ（ユーザーが実行）**: レイヤーをビルドし `cdk deploy`、SNSの購読登録
6. **動作確認（ユーザーが実行）**
   - `{"mode": "collect"}` で候補がDynamoDBに登録される
   - `{"mode": "digest", "notify": false}` で要約がS3に保存され、status が sent になる
   - `{"mode": "digest"}` でメールが届く
 
### Day 3: 自動化と仕上げ
 
1. **Scheduler**: 収集（毎週月曜 3:00 JST）と配信（毎日 8:15 JST）
2. **CloudWatch Alarm**: Lambda のエラーで SNS に通知
3. **削除ポリシー**: DynamoDB と S3 を `RETAIN` に変更
4. **`MIN_SCORE`**: 評価結果と収集時の分布をもとにユーザーと相談して設定
5. **README**: 構成図、セットアップ手順（APIキー、購読登録、デプロイ）、運用方法
6. 完了条件: 翌朝 8:15 にメールが届く
 
## 18. 運用メモ
 
- 研究プロファイルを変更したら `version` を上げる。既存候補のスコアは古いままなので、必要なら再スコア用のスクリプトを後から追加する

### 改良候補（動くシステムができてから検討する。2026-12-12 時点）

Day 1 Step 6 の評価（profile v2）で、ペアワイズ正解率は 0.644 だった。負けたペアの大半は、他の果物（パプリカ、ミカン、イチゴ）のセグメンテーション論文がメロンの論文より高く出たことによる。埋め込みは「何をしているか」の類似が強く、「何の果物か」を区別しにくい。

- **キーワードによる加点**: タイトル・アブストラクトに melon / muskmelon / Cucumis などが含まれる論文のスコアに加点する。実際の配信で他の果物が多すぎると感じたら検討する
- **アブストラクトのない論文**: 一部の出版社（Springer など）の論文は OpenAlex にアブストラクトが無く、`has_abstract:true` で収集から外れる。要約がアブストラクトのみを根拠とする今回の構成では許容する
- **`MIN_SCORE`（2026-12-13 に 0.70 に決定）**: 評価では、明らかに無関係な論文が 0.53〜0.63、関連ありの最小が 0.736 だった。初回の収集では 1,273 件中 173 件（約14%）が 0.70 未満。案1（観点ごとの上位から選ぶ）では無関係な論文を落とす役割だけなので、関連ありの最小に近づけすぎない 0.70 とした。★の母数（全候補）もこの値で絞られるため、上げると★が付きにくくなる
- **profile v2 で追加した検索語での再収集**: まだ実行していない（`python scripts/preview_collect.py`）
- 1日1件・週1回の収集なので、Gemini の費用は月数十円程度の見込み
- Gemini の APIキーは企業研究システムとは別。キーを企業研究と同じ Google Cloud プロジェクトに作った場合、前払いクレジットとレート制限は共有になる。別プロジェクトに作った場合は、クレジットの残高もそちらで管理する
 