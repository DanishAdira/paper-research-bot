# paper-research-bot

研究テーマに関連する論文を毎朝1件選び，Gemini APIでアブストラクトをもとに日本語で要約してメール配信するシステムです．

- 週1回，研究プロファイルの検索語で論文を集め，Geminiの埋め込みで関連度をスコア化してDynamoDBに貯めます．
- 毎朝，研究プロファイルの「観点」を日替わりで1つ選び，その観点の上位の候補から1件を選んで要約し，メールで配信します．
- 要約の根拠はタイトルとアブストラクトだけです．
  - AIによる推測を避けるためWeb検索はしない
- 論文検索元はarXivとOpenAlexを活用しています．
- 過去5年以内の論文を参照するようにしています．


## 構成

<img width="1036" height="796" alt="論文検索ボット drawio" src="https://github.com/user-attachments/assets/c6949251-b40a-4c91-8cc6-847abee46b98" />

1つのLambdaを，イベントの`mode`で「収集（collect）」と「配信（digest）」に使い分けます．

### 収集（collect）: 毎週月曜 3:00 JST

1. EventBridge Schedulerが`{"mode": "collect", "notify": true}`でLambdaを呼び出す
2. `profile.yaml`の検索語でarXivとOpenAlexを検索する（過去5年）
3. 論文を正規化し，重複を除く（DOI / arXiv ID / タイトル）
4. DynamoDBに未登録の論文だけを残す
5. Geminiの埋め込み（gemini-embedding-2）で観点と論文をベクトル化する
6. 各観点とのコサイン類似度の最大値をスコアとする
7. DynamoDBに`status=candidate`で保存する

### 配信（digest）: 毎日 8:15 JST

1. EventBridge Schedulerが`{"mode": "digest", "notify": true}`でLambdaを呼び出す
2. 今日の観点（日替わりで順番に回す）の候補のうち，スコア上位`TOP_K`件から1件をランダムに選ぶ
3. Gemini（gemini-3.5-flash-lite）でアブストラクトをもとに日本語で要約する
4. S3に要約（Markdown）を保存する
5. DynamoDBの`status`を`sent`に更新する
6. SNSでメールを配信する

### エラー通知

- Lambdaのエラーが1回以上になると，CloudWatch AlarmがSNSで通知する

## ディレクトリ構成

```
paper-research-bot/
├── app.py                    # CDKアプリ（PaperResearchBotStackだけを定義）
├── infra/
│   └── paper_research_bot_stack.py   # CDKスタック
├── lambda/
│   └── paper/                # Lambdaのコード
│       ├── handler.py        # エントリポイント（collect / digestの振り分けとエラー通知）
│       ├── profile.example.yaml  # 研究プロファイルのサンプル（観点ごとの説明文と検索語）
│       ├── profile.yaml      # 実際の研究プロファイル（Git管理外．サンプルをコピーして作る）
│       ├── requirements.txt  # レイヤーに入れるライブラリ
│       └── paperbot/
│           ├── common/       # collectとdigestの両方で使う部品
│           │   ├── config.py           # 環境変数の読み込み
│           │   ├── profile_loader.py   # 研究プロファイルの読み込み
│           │   ├── models.py           # 論文のデータ型（Paper，ScoredPaper）
│           │   ├── dates.py            # 対象期間（過去5年）の計算
│           │   ├── gemini_client.py    # Geminiクライアント（APIキーの取得・リトライ）
│           │   ├── storage.py          # DynamoDB / S3
│           │   └── notifier.py         # SNS（メール本文の組み立て）
│           ├── collect/      # 週1回の収集・スコア化
│           │   ├── pipeline.py         # collectの処理の流れ
│           │   ├── collector.py        # 検索・重複排除・スコア化
│           │   ├── normalizer.py       # 正規化・重複排除
│           │   ├── embedder.py         # 埋め込み
│           │   ├── scorer.py           # 類似度・スコア
│           │   └── sources/
│           │       ├── http_util.py        # HTTPリクエスト（タイムアウト・リトライ）
│           │       ├── arxiv_client.py     # arXiv API
│           │       └── openalex_client.py  # OpenAlex API
│           └── digest/       # 毎朝の選定・要約・配信
│               ├── pipeline.py         # digestの処理の流れ
│               ├── selector.py         # 配信する1件の選定と関連度★
│               └── summarizer.py       # 要約
├── scripts/                  # ローカルで使う確認・評価用スクリプト
├── eval/
│   ├── labeled.example.yaml  # プロファイル評価用のラベル付き論文の書き方の例
│   └── labeled.yaml          # 実際のラベル付き論文（Git管理外）
├── tests/
│   └── unit/                 # 単体テスト（外部APIはモック．common / collect / digestに分けて配置）
├── requirements.txt          # CDK用
└── requirements-dev.txt      # ローカル開発・テスト用
```

### AWSリソース

- **CloudFormationスタック**: `PaperResearchBotStack`
- **Lambda**: `paper-research-bot`
  - Python 3.12 / x86_64，512MB，タイムアウト15分
- **Lambdaレイヤー**: 名前は自動
  - `google-genai`，`numpy`，`pyyaml`
- **DynamoDB**: `paper-research-papers`
  - GSI`status-score-index`
  - スタック削除後も残る（RETAIN）
- **S3**: 名前は自動
  - 要約の保存先は`digests/YYYY/MM/DD/<論文ID>.md`
  - スタック削除後も残る（RETAIN）
- **SNS**: `paper-research-bot-notify`
  - サブスクリプション（メールアドレス）はCLIで登録
- **EventBridge Scheduler**: `paper-research-bot-collect`，`paper-research-bot-digest`
  - タイムゾーンはAsia/Tokyo
- **CloudWatch Alarm**: `paper-research-bot-errors`
- **CloudWatch Logs**: `/aws/lambda/paper-research-bot`
  - 保持期間30日
- **SSMパラメータ**: `/paper-research-bot/gemini-api-key`
  - 手動で登録（CDKでは作らない）

## メール例

毎朝届くメールの例（内容は架空）

```
件名: [paper-research-bot] 2026-12-14 Daily Paper

本日の論文（2026年12月14日）

タイトル: Non-destructive Estimation of Soluble Solids Content in Netted Melon Using Hyperspectral Imaging
著者: A. Tanaka, B. Suzuki, C. Sato ほか
公開日: 2024-05-12
掲載先: Agriculture
URL: https://doi.org/10.xxxx/xxxxx
関連スコア: 0.833（観点: 画像による果実品質推定）
関連度: ★★★（全体 98 / 1100 位、観点内 9 / 137 位）
取得元: openalex

============================================================
# Non-destructive Estimation of Soluble Solids Content in Netted Melon Using Hyperspectral Imaging

## URL
https://doi.org/10.xxxx/xxxxx

## 目的
本研究では、制御環境農業（CEA）における自動植物栽培のため、BIPVT、地熱、画像ベースのセンシング、制御技術を用いたスマート温室システムを提案している。

## 手法
人間の介入なしに、カメラによって植物のライフサイクル全体の成長率が自動的に記録された。背景画像から植物を抽出し、異なる形状やプロファイルを持つ最長植物の地面から頂点までの長さを測定する新規アルゴリズムが開発された。また、画像間隔が十分でない場合に画像ノイズによる誤差が実際の成長と同程度になる問題に対処するため、同一露出条件下で複数画像を比較してカメラのノイズを評価し、測定の誤差範囲を提供している。

## 結果
アブストラクトに記載なし

## 自分の研究との関連（関連度 ★★★）
タイムシリーズ画像を用いて温室内の作物成長をモニタリングする点や、画像から植物の成長データを自動計測する手法において、生育モニタリングの研究を進める上で参考になる可能性がある。また、画像ノイズの評価と誤差範囲の算出に関する記述は、画像計測の精度向上を検討する際に役立つ可能性がある。
============================================================
保存先: s3://<バケット名>/digests/2026/12/14/doi_10.xxxx_xxxxx.md
```

- 要約の本文（目的・手法・結果・自分の研究との関連）はGeminiが書き，タイトル・URL・関連度の★はプログラムが埋め込みます．

## 必要なもの

- AWSアカウント（リージョン`ap-northeast-1`）と，デプロイできる権限を持つAWS CLIの認証情報
- Node.jsとAWS CDK v2（`npm install -g aws-cdk`）．初回は`cdk bootstrap`が必要
- Python 3.12
- Gemini APIキー（Google AI Studioで発行）

以下のコマンドはWindowsのPowerShell 5.1が前提

## セットアップ

### 1. Pythonの仮想環境

```powershell
python -m venv py
py\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

### 2. 研究プロファイルの作成

実際の研究プロファイルと評価用のラベル付き論文はGitの管理外です．サンプルをコピーして，自分の研究テーマに書き換えます．

```powershell
Copy-Item lambda\paper\profile.example.yaml lambda\paper\profile.yaml
Copy-Item eval\labeled.example.yaml eval\labeled.yaml
```

- `profile.yaml`はデプロイ時にLambdaへ入ります．ない場合は`cdk synth` / `cdk deploy`がエラーで止まります．
- `labeled.yaml`は評価スクリプト（`scripts/evaluate_profile.py`）でだけ使います．

### 3. Gemini APIキーをSSMパラメータストアに登録

AWSコンソールの「Systems Manager → パラメータストア」で，次の内容で作成します．

- 名前: `/paper-research-bot/gemini-api-key`
- 種類: `SecureString`（KMSキーは既定の`alias/aws/ssm`）
- 値: Gemini APIキー

CLIで登録するとキーがコマンド履歴に残るため，コンソールでの登録をおすすめします．Lambdaとローカルのスクリプトは，このパラメータを読み取るだけで，変更はしません．

### 4. Lambdaレイヤーのビルド

Lambda（Linux）用のライブラリを`build/layer`に入れます．`lambda/paper/requirements.txt`を変更したら再実行してください．

```powershell
if (Test-Path build\layer) { Remove-Item build\layer -Recurse -Force }
pip install -r lambda\paper\requirements.txt `
  --platform manylinux2014_x86_64 `
  --implementation cp `
  --python-version 3.12 `
  --only-binary=:all: `
  --target build\layer\python `
  --upgrade
```

### 5. デプロイ

```powershell
pytest
cdk diff PaperResearchBotStack
cdk deploy PaperResearchBotStack
```

### 6. メール通知のサブスクリプション

```powershell
$topicArn = aws cloudformation describe-stacks `
  --stack-name PaperResearchBotStack `
  --query "Stacks[0].Outputs[?OutputKey=='NotifyTopicArn'].OutputValue" `
  --output text `
  --region ap-northeast-1
aws sns subscribe `
  --topic-arn $topicArn `
  --protocol email `
  --notification-endpoint <メールアドレス> `
  --region ap-northeast-1
```

届いた確認メールの「Confirm subscription」を開くと購読が有効になります．

### 7. 動作確認（手動実行）

デプロイ直後はテーブルが空なので，先にcollectを実行します（数分かかります）

```powershell
New-Item -ItemType Directory -Force out | Out-Null
Set-Content -Path out\payload.json -Value '{"mode": "collect", "notify": false}'
aws lambda invoke `
  --function-name paper-research-bot `
  --payload fileb://out/payload.json `
  --cli-read-timeout 900 `
  --region ap-northeast-1 `
  out\response.json
Get-Content out\response.json -Encoding UTF8
```

続いて，`out\payload.json`の中身を次のように変えて同じコマンドを実行します．

| イベント | 動作 |
|---|---|
| `{"mode": "collect", "dry_run": true}` | 収集とスコア化だけを行い，DynamoDBには書き込まない（上位20件をログに出す） |
| `{"mode": "digest", "notify": false}` | 1件選んで要約し，S3に保存する（メールは送らない．選んだ論文は配信済みになる） |
| `{"mode": "digest", "notify": true}` | 上に加えてメールを送る（スケジュール実行と同じ） |

`response.json`に`errorMessage`が含まれる場合は，次の「ログ」を確認してください．

## 運用

### 届くメール

| 件名 | いつ |
|---|---|
| `[paper-research-bot] YYYY-MM-DD Daily Paper` | 毎朝の配信 |
| `[paper-research-bot] YYYY-MM-DD Collect Warning` | 収集で一部の検索が失敗したとき（成功分は保存済み） |
| `[paper-research-bot] YYYY-MM-DD Daily Paper (no candidates)` | 配信できる候補がないとき |
| `[paper-research-bot] YYYY-MM-DD ERROR` | 処理が例外で止まったとき（digestの場合，その論文は配信済みにならず，次回また候補になる） |
| `ALARM: "paper-research-bot-errors" ...` | Lambdaのエラー（タイムアウト，メモリ不足なども含む） |

処理が例外で止まった場合は，「ERROR」と「ALARM」の2通が届きます．Geminiの前払いクレジットが尽きた場合（HTTP 402）は，エラーメールにその旨が書かれます．

### 関連度の★

メールと要約の「関連度」は，生成AIの判定ではなく，選ばれた論文のスコアが**全候補の中で上位何%か**で決めています（既定: 上位10%以内★★★ / 30%以内★★☆ / それ以外★☆☆）．メールには全体と観点内の両方の順位を載せています．

### 研究プロファイルの変更

1. `lambda/paper/profile.yaml`を編集し，`version`を上げる（ファイル先頭のコメントに変更履歴を書く）
2. 必要ならローカルで確認する（下の「ローカルのスクリプト」）
  - `test_local_profile_is_valid`が，手元の`profile.yaml`を読み込んで形式をチェック
3. `pytest` → `cdk diff` → `cdk deploy`で変更をデプロイ

新しい検索語での収集は，次の月曜（または手動のcollect）から反映されます．
既存の候補のスコアは再計算されません（今後要対応）

### 設定の変更

Lambdaの環境変数は`infra/paper_research_bot_stack.py`の`LAMBDA_SETTINGS`で設定しています．変更したら`cdk deploy`します．

| 変数 | 現在の値 | 内容 |
|---|---|---|
| `TOP_K` | `10` | 今日の観点の上位何件から選ぶか |
| `MIN_SCORE` | `0.70` | これ未満のスコアの候補は配信しない |
| `STAR_THRESHOLDS` | `0.1,0.3` | ★の閾値（全候補の中で上位何割か）．値を増やすと★の段階も増える |
| `MAX_RESULTS_PER_QUERY` | `50` | 1検索語・1ソースあたりの取得件数 |
| `LOOKBACK_YEARS` | `5` | 対象期間（年） |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | 要約に使うモデル |
| `GEMINI_EMBED_MODEL` | `gemini-embedding-2` | 埋め込みに使うモデル |

スケジュールの時刻は，同じファイルの`schedules`で変更します．

### ログ

AWS CLI v2の場合:

```powershell
aws logs tail /aws/lambda/paper-research-bot --since 30m --region ap-northeast-1
```

AWS CLI v1の場合（`logs tail`がないため）:

```powershell
$start = [DateTimeOffset]::UtcNow.AddMinutes(-30).ToUnixTimeMilliseconds()
aws logs filter-log-events `
  --log-group-name /aws/lambda/paper-research-bot `
  --start-time $start `
  --query "events[].message" `
  --output text `
  --region ap-northeast-1
```

ログにはAPIキー，アブストラクトや要約の全文は出力しません．

### 配信を止める

一時的に止めるときは，AWSコンソールの「EventBridge → スケジュール」で`paper-research-bot-digest`（と`paper-research-bot-collect`）を無効にします．

### 費用の目安

- Gemini: 1日1件の要約と週1回の埋め込み（新しい論文のみ）で，月数十円程度
- OpenAlex: APIキーなしの無料枠（1日$0.10）内で使っています．collectは1回あたり約40回の検索（約$0.04）なので，同じ日に何度も手動実行すると上限に近づきます
- AWS（Lambda，DynamoDBオンデマンド，S3，SNS，Scheduler）: ほぼ無料枠内

### スタックの削除

```powershell
cdk destroy PaperResearchBotStack
```

DynamoDBテーブルとS3バケットはRETAINのため残ります．テーブル名は固定（`paper-research-papers`）なので，残したまま再デプロイすると名前の重複で失敗します．そのため，不要な場合は手動で削除してください．

## ローカルのスクリプト

仮想環境を有効にし，AWSの認証情報がある状態で実行します（Gemini APIキーをSSMから読むため）．出力は`out/`（Gitの管理外）に保存されます．

| コマンド | 内容 |
|---|---|
| `python scripts/preview_collect.py` | Lambdaと同じ処理で収集・スコア化し，上位や観点ごとの内訳を表示する（DynamoDBには書き込まない）．`--use-cache`で前回の収集結果を使い，スコアだけ計算し直す |
| `python scripts/evaluate_profile.py` | `eval/labeled.yaml`の関連あり／なしの論文で，スコアが分かれるか（ペアワイズ正解率）を確認する |
| `python scripts/list_gemini_models.py` | 使えるGeminiのモデル一覧（`--action embedContent`で埋め込みモデル） |
| `python scripts/check_sources.py` | arXiv / OpenAlexに1つの検索語で問い合わせて結果を確認する |
| `python scripts/check_embedding.py` | 埋め込みとスコアの動作確認 |

## テスト

```powershell
pytest
```

外部API（arXiv，OpenAlex，Gemini，AWS）はすべてモックしています．CDKのテストはレイヤーをビルドしていなくても実行できます．

## 注意

- このプロジェクトは企業研究ボット（company-research-bot）を参考に作っています．このリポジトリからは`PaperResearchBotStack`だけをデプロイし，固定のリソース名には`paper-research-`の接頭辞を付けています．
- `requirements*.txt`はASCIIだけで書いてください．日本語のWindowsではpipがこのファイルをcp932として読むため，日本語のコメントがあるとエラーになります．

## 現状の制約と今後の展望

- 埋め込みは「何をしているか」の類似が強く，「何の果物か」を区別しにくい（例: 他の果物のセグメンテーション論文が上位に来る）．評価のペアワイズ正解率は0.644
- アブストラクトが取得できない論文（OpenAlexに未収録のものなど）は対象外
- プレプリントと出版版でDOIが異なる場合，別々の論文として登録されることがある
- アブストラクトのみを参照しているため，論文の結果の情報が得られないことがある
- 新しい観点を追加した際，もしくは`text`を大きく書き換えた際，既存の登録済み論文が選定されにくくなる
  - スコアを再計算するスクリプトの実装が必要