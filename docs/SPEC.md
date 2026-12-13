# paper-research-bot仕様書

## 1. 要件

| 項目 | 内容 |
|---|---|
| 配信頻度 | 毎日1件（毎朝8:15 JST） |
| 対象期間 | 実行日から遡って5年以内に公開された論文 |
| データソース | arXiv API、OpenAlex API |
| 重複 | 一度配信した論文は二度と配信しない |
| 要約の根拠 | タイトルとアブストラクトのみ（Web検索は使わない） |
| 要約の言語 | 日本語 |
| 通知 | Amazon SNSのメールのサブスクリプション |
| 費用 | 月数百円以内 |

## 2. アーキテクチャ

1つのLambdaを、イベントの`mode`で「収集」と「配信」に使い分ける。

```
EventBridge Scheduler（毎週月曜3:00 JST）── {"mode": "collect", "notify": true}
        │
        ▼
Lambda: paper-research-bot（collect）
  ├─ profile.yamlのキーワードでarXiv / OpenAlexを検索（過去5年）
  ├─ 正規化・重複排除（論文ID、タイトル）
  ├─ DynamoDBに未登録の論文だけを残す
  ├─ Gemini埋め込みでプロファイルと論文をベクトル化
  ├─ コサイン類似度でスコア化
  └─ DynamoDBにstatus=candidateで保存（スコア分布をログ出力）

EventBridge Scheduler（毎日8:15 JST）── {"mode": "digest", "notify": true}
        │
        ▼
Lambda: paper-research-bot（digest）
  ├─ DynamoDBの未配信候補から、今日の観点（日替わりで順番に回す）のスコア上位K件を取り、1件をランダムに選ぶ
  ├─ Geminiで要約（アブストラクトのみ、検索なし）
  ├─ S3に要約を保存
  ├─ DynamoDBのstatusをsentに更新
  └─ SNSでメール配信

CloudWatch Alarm ── Lambdaのエラーが1回以上でSNSに通知
```

## 3. データソース

### 3.1 arXiv API

- 検索クエリは`profile.yaml`の各観点の`queries`から組み立てる
- 投稿日で5年以内に絞る
- 1クエリあたりの取得件数は`MAX_RESULTS_PER_QUERY`（初期値50）
- 連続リクエストの間隔は公式の要請に従って空ける（3秒）
- レスポンスはAtom形式。`xml.etree.ElementTree`で解析する
- 論文IDはバージョンを除去する（`2401.01234v2` → `2401.01234`）

### 3.2 OpenAlex API

- 同じく`queries`で検索し、公開日で5年以内に絞る
- アブストラクトのない論文、撤回された論文は除外する
- 英語の論文に絞る
- アブストラクトは単語→出現位置の辞書（inverted index）形式で返るので、テキストに復元する
- 連絡先（mailto）とAPIキーは使わない
  - mailtoは2026年2月に廃止され無視される
  - APIキーは任意で、キーなしでも1日$0.10（検索100回分）使える。週1回・数十クエリの収集では足りる

### 3.3 正規化と重複排除

共通の論文レコードに変換する。

| フィールド | 内容 |
|---|---|
| `paper_id` | 主キー。arXiv論文は`arxiv:<バージョンなしID>`、DOIがあれば`doi:<小文字のDOI>` |
| `title` | タイトル |
| `abstract` | アブストラクト |
| `authors` | 著者名のリスト（先頭10名まで） |
| `published_date` | 公開日（YYYY-MM-DD） |
| `venue` | 掲載誌・会議名（あれば） |
| `url` | 論文ページのURL |
| `sources` | 取得元（`arxiv` / `openalex`） |
| `title_key` | 重複判定用。小文字化し英数字以外を除去したタイトル |

重複排除のルール:

- arXivのDOI（`10.48550/arxiv.<ID>`）は`arxiv:<ID>`に正規化する
- 同じ収集実行内では、`paper_id`と`title_key`の両方で重複を除く
- DynamoDBへの書き込みは`attribute_not_exists(paper_id)`条件付きにし、既存の論文（配信済みを含む）を上書きしない

既知の制限: プレプリントと出版版でDOIが異なる場合、別の収集実行で重複して登録されることがある。今回は許容する。

## 4. 研究プロファイル

`lambda/paper/profile.yaml`に置き、Gitで管理する。テーマを1つの文章にまとめると特徴が平均化されるため、観点ごとに分ける。埋め込み用の説明文`text`と、収集用の検索語`queries`を持たせる。

- 研究プロファイルを変更したら`version`を上げ、ファイル先頭のコメントに変更履歴を書く
- 既存の候補のスコアは再計算しない（スコア計算時のversionを`profile_version`として保存する）

以下はversion 1。**最新の内容は`lambda/paper/profile.yaml`を正とする**（v2: 網目メロン（netted melon / muskmelon）に寄せてtextとqueriesを調整。v3: 深層状態空間モデルの説明を分野に依存しない内容に変更）。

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

## 5. スコアリング

- 埋め込みモデルは環境変数`GEMINI_EMBED_MODEL`（`gemini-embedding-2`）
- `task_type`は使えないため、テキストの先頭に指示を付ける
  - プロファイル側: `task: search result | query: {text}`
  - 論文側: `title: {タイトル} | text: {アブストラクト}`
- 複数のテキストを1つの`contents`にまとめると1本のベクトルに集約されるため、1件ずつ`Content`で包んで送り、出力の件数を確認する
- 1リクエストあたり100件ずつ送る（上限件数はドキュメントに記載がないため）
- 次元数は768。類似度計算の前にベクトルを正規化する
- スコア = 各観点とのコサイン類似度の最大値。最大となった観点を`best_aspect`として保存する
- 類似度計算はnumpyで行う（ベクトルデータベースは使わない）
- プロファイルの埋め込みは収集のたびに計算する（観点数が少ないため）
- 論文のベクトルは保存しない（スコアだけを保存する）
- 収集の最後に、スコアの最小・中央値・90パーセンタイル・最大と、上位10件のタイトルをログに出す

## 6. 選定ロジック（digest）

観点ごとに順番に配信する。スコアは「各観点との類似度の最大値」のため、一般的な観点ほど高くなりやすく、全体の上位から選ぶと特定の観点に偏るため。

1. `status=candidate`かつ`published_date`が5年以内の論文を、スコアの高い順に取得する
2. `MIN_SCORE`（0.70）未満を除外する
3. 今日の観点を決める: 現在のprofile.yamlの観点の並び順で、日付ごとに1つずつ順番に回す（1970-01-01からの日数 % 観点数）。状態は保存しない
4. 今日の観点を`best_aspect`に持つ候補の上位`TOP_K`（10）件から1件をランダムに選ぶ
5. 今日の観点に候補がなければ、並び順で次の観点に進む（一巡しても無ければ候補なし）
6. 候補が0件なら、「候補なし」のメールを送って終了する

補足: 現在のprofile.yamlに無い観点ID（古いversionで付いた`best_aspect`）の候補は選ばれない。

## 7. 要約

- 生成モデルは環境変数`GEMINI_MODEL`（`gemini-3.5-flash-lite`）
- **Google検索（grounding）は使わない**
- 入力: タイトル、著者、公開日、掲載先、アブストラクト、一致した観点の`label`と`text`
- 出力は日本語のMarkdownで、次の見出しを含める

```
# タイトル
## URL
## 目的
## 手法
## 結果
## 自分の研究との関連（関連度 ★★☆）
```

- プロンプトで「アブストラクトに書かれていないことは書かず、『アブストラクトに記載なし』と書く」と指示する
- 「自分の研究との関連」は、一致した観点の説明をもとに、どの点で参考になりそうかを書かせる（推測であることが分かる書き方にする）
- タイトル・URL・関連度の★はコード側で埋め込み、Geminiには「目的」「手法」「結果」「自分の研究との関連」の本文だけを書かせる（URLなどを生成させると誤った値が混じるおそれがあるため）
- 関連度の★は生成AIに判定させず、選ばれた論文が**全候補（全観点、§6の1〜2で絞り込んだ後）**の中で上位何割に入るかで決める
  - 閾値は環境変数`STAR_THRESHOLDS`（既定`0.1,0.3`: 上位10%以内 ★★★ / 30%以内 ★★☆ / それ以外 ★☆☆）。値を増やすと段階も増える（例`0.05,0.2,0.5` → 最大★4つ）
  - 観点内の順位で決めると、観点の上位`TOP_K`件から選ぶため、候補の多い観点ではほぼ常に★が最大になる。そのため全候補の中での順位を使う
  - 同点の候補は上の順位にそろえる

## 8. 通知

- SNSトピック`paper-research-bot-notify`（企業研究のトピックとは分ける）
- サブスクリプション（メールアドレス）はCDKに書かず、ユーザーがCLIで登録する
- 件名はASCIIのみ・100文字未満

| 件名 | いつ |
|---|---|
| `[paper-research-bot] 2026-12-06 Daily Paper` | 毎朝の配信 |
| `[paper-research-bot] 2026-12-06 Daily Paper (no candidates)` | 配信できる候補がないとき |
| `[paper-research-bot] 2026-12-06 Collect Warning` | 収集で一部の検索が失敗したとき |
| `[paper-research-bot] 2026-12-06 ERROR` | 処理が例外で止まったとき |

- 配信メールの本文の構成:

```
本日の論文（2026年12月6日）

タイトル: ...
著者: A, B, C ほか
公開日: 2024-05-12
掲載先: ...
URL: ...
関連スコア: 0.712（観点: 深層状態空間モデル）
関連度: ★★☆（全体 120 / 600 位、観点内 3 / 45 位）
取得元: arxiv, openalex

============================================================
（要約本文）
============================================================
保存先: s3://.../digests/2026/12/06/<id>.md
```

- 今日の観点に候補がなく次の観点から選んだ場合は、その旨の注記を入れる
- 本文は256KBの上限に収まるよう、UTF-8のバイト数で切り詰める（240,000バイト）

## 9. データモデル

### DynamoDBテーブル`paper-research-papers`

| 属性 | 型 | 内容 |
|---|---|---|
| `paper_id` | S | 主キー |
| `title`, `abstract`, `authors`, `published_date`, `venue`, `url`, `sources`, `title_key` | | 3.3の正規化レコード |
| `score` | N | 関連スコア（Decimalで保存） |
| `best_aspect` | S | 最も一致した観点ID |
| `status` | S | `candidate`または`sent` |
| `profile_version` | N | スコア計算時のprofile.yamlのversion |
| `collected_at` | S | 収集日時（ISO8601） |
| `sent_at` | S | 配信日時（配信時のみ） |
| `s3_key` | S | 要約の保存先（配信時のみ） |

GSI `status-score-index`: パーティションキー`status`（S）、ソートキー`score`（N）。digestでは`status=candidate`を降順でQueryする。

- 射影は`INCLUDE`（`best_aspect`、`published_date`）とする。毎日すべての候補を読んで観点ごとに分けるため、アブストラクトなどをGSIに含めない。選んだ1件だけを本体のテーブルから全項目で取得する

### S3

- 要約: `digests/YYYY/MM/DD/<paper_idのファイル名に安全な形>.md`

## 10. AWSリソース（CDK）

スタック名は`PaperResearchBotStack`。`CompanyResearchBotStack`は`app.py`に含めない。

| リソース | 設定 |
|---|---|
| DynamoDB | `paper-research-papers`、オンデマンド、GSI `status-score-index`、RETAIN |
| S3 | パブリックアクセス全ブロック、SSL必須、S3管理の暗号化、RETAIN |
| Lambda | `paper-research-bot`、Python 3.12、x86_64、512MB、タイムアウト15分、非同期リトライ0回 |
| Lambdaレイヤー | `build/layer`（google-genai、numpy、pyyaml） |
| ロググループ | `/aws/lambda/paper-research-bot`、保持30日 |
| SNS | `paper-research-bot-notify` |
| Scheduler | 収集`paper-research-bot-collect`: 毎週月曜3:00 JST / 配信`paper-research-bot-digest`: 毎日8:15 JST（Asia/Tokyo、リトライ2回、有効期限1時間） |
| Parameter Store | ユーザーが手動登録した`/paper-research-bot/gemini-api-key`を参照し、読み取り権限のみ付与（CDKでは作成しない） |
| CloudWatch Alarm | `paper-research-bot-errors`: Lambdaのエラー数が5分間で1以上でSNSに通知 |

権限は各リソース単位で最小限に付与する（テーブルの読み書き、バケットへの書き込み、トピックへのpublish、パラメータの読み取り）。

## 11. 環境変数

| 変数 | 値 | 内容 |
|---|---|---|
| `PAPERS_TABLE` | CDKから | テーブル名 |
| `STATUS_INDEX` | `status-score-index` | GSI名 |
| `DIGEST_BUCKET` | CDKから | バケット名 |
| `NOTIFY_TOPIC_ARN` | CDKから | トピックARN |
| `GEMINI_PARAM_NAME` | `/paper-research-bot/gemini-api-key` | APIキーのパラメータ名 |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | 要約用モデル |
| `GEMINI_EMBED_MODEL` | `gemini-embedding-2` | 埋め込み用モデル |
| `EMBED_DIM` | `768` | 埋め込みの次元数 |
| `LOOKBACK_YEARS` | `5` | 対象期間 |
| `MAX_RESULTS_PER_QUERY` | `50` | 1クエリあたりの取得件数 |
| `TOP_K` | `10` | 選定時の上位件数 |
| `MIN_SCORE` | `0.70` | スコアの下限（CDKで設定。コードの既定値は0） |
| `STAR_THRESHOLDS` | `0.1,0.3` | 関連度★の閾値（全候補の中で上位何割か。§7） |

## 12. イベント

| イベント | 動作 |
|---|---|
| `{"mode": "collect"}` | 収集とスコアリング |
| `{"mode": "collect", "dry_run": true}` | 収集とスコアリングのみ行い、DynamoDBに書かず上位20件をログに出す |
| `{"mode": "digest"}` | 1件選んで要約・保存・配信 |
| `{"mode": "digest", "notify": false}` | メールを送らない（テスト用。選んだ論文は配信済みになる） |

`notify`の既定値は`true`。`false`のときは、エラーメールや収集の警告メールも送らない。

## 13. エラー処理

- 外部APIの呼び出しにはタイムアウトと、少回数の指数バックオフ付きリトライを入れる（429・5xx）
- 収集: 1つのクエリやデータソースの失敗で全体を止めない。失敗したクエリをログに残し、残りを処理する。最終的に失敗があれば、件数を含めてSNSで通知する。すべての検索が失敗した場合はエラーにする
- 配信: 要約や保存に失敗した場合は`status`を更新せず（翌日また候補になる）、エラーメールを送ってから例外を投げる
- Geminiの402（前払いクレジット不足）はエラー文で判別できるようにし、メールの本文に「クレジット残高不足の可能性」と明記する
- ハンドラが通知できない失敗（タイムアウト、メモリ不足など）はCloudWatch Alarmで通知する

## 14. リポジトリ構成

```
paper-research-bot/
├── app.py                         # PaperResearchBotStackのみ
├── cdk.json
├── requirements.txt               # CDK
├── requirements-dev.txt           # boto3, google-genai, numpy, pyyaml, pytest
├── README.md
├── docs/
│   └── SPEC.md
├── infra/
│   └── paper_research_bot_stack.py
├── lambda/
│   └── paper/
│       ├── handler.py             # modeでcollect / digestを振り分け、エラー通知
│       ├── profile.yaml
│       ├── requirements.txt       # google-genai, numpy, pyyaml
│       └── paperbot/
│           ├── common/            # collectとdigestの両方で使う部品
│           │   ├── config.py
│           │   ├── profile_loader.py
│           │   ├── models.py          # Paper、ScoredPaper
│           │   ├── dates.py           # lookback_start、is_within
│           │   ├── gemini_client.py   # APIキーの取得、リトライ
│           │   ├── storage.py         # DynamoDB・S3
│           │   └── notifier.py
│           ├── collect/
│           │   ├── pipeline.py        # run_collect
│           │   ├── collector.py       # 収集〜スコアリングの流れ
│           │   ├── normalizer.py      # ID正規化、title_key、重複排除
│           │   ├── embedder.py
│           │   ├── scorer.py          # コサイン類似度、best_aspect
│           │   └── sources/
│           │       ├── http_util.py       # タイムアウト・リトライ付きのHTTP GET
│           │       ├── arxiv_client.py
│           │       └── openalex_client.py
│           └── digest/
│               ├── pipeline.py        # run_digest
│               ├── selector.py        # 選定、関連度★
│               └── summarizer.py
├── scripts/
│   ├── list_gemini_models.py
│   ├── check_sources.py
│   ├── check_embedding.py
│   ├── preview_collect.py
│   └── evaluate_profile.py
├── eval/
│   └── labeled.yaml
└── tests/
    └── unit/                      # common / collect / digestに分けて配置
```

- 依存の向きは`collect` → `common`、`digest` → `common`だけにする（`collect`と`digest`はお互いをimportしない）
- `handler.py`と`profile.yaml`は`lambda/paper/`の直下に置く（Lambdaのハンドラは`handler.lambda_handler`）

`.gitignore`に`build/`、`out/`、`cdk.out/`、`.venv/`、`py/`を含める。
