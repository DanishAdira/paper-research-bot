# company-research-bot

就職活動向けに企業研究を自動化するシステムです．
毎朝，企業マスタからまだ扱っていない企業を選定し，Gemini API（Google検索グラウンディング付き）で企業研究レポートを作成してメール配信する仕組みです．
基盤にはAWSを活用しています．

## 動作手順

1. EventBridge Schedulerが毎朝8:00にLambdaを起動します．
2. 企業マスタのGSI（`industry_tag-index`）から，対象業界の企業を取り出します．
3. 実行履歴テーブルで直近90日に扱った企業を除き，残りからランダムに3社を選びます．
4. 1社ずつGemini　APIに渡してレポートを作成し，S3に保存して実行履歴に記録します．
5. 3社分のレポートをまとめてSNSでメール送信します．一部の企業で失敗した場合も，その旨を通知します．

現在の対象業界はEDINETの「情報・通信業」です．

## ディレクトリ構成

```
├── app.py                 CDKアプリのエントリポイント（ap-northeast-1）
├── infra/                 CDKスタック定義
├── lambda/report/         レポート生成Lambdaのコード
│   ├── handler.py         エントリポイント
│   ├── company_selector.py  企業の選定
│   ├── gemini_client.py   Gemini API呼び出し
│   ├── prompt.py          レポート生成プロンプト
│   ├── report_storage.py  S3保存・実行履歴の記録
│   └── notifier.py        SNS通知
├── scripts/               ローカル実行用スクリプト
│   ├── import_edinet.py   EDINETコードリストから企業マスタへ投入
│   ├── industry_mapping.py  EDINET業種 → 業界タグの対応表
│   ├── test_gemini.py     Gemini APIの疎通確認・プロンプト検証
│   └── list_gemini_models.py  利用可能なGeminiモデルの一覧
└── tests/unit/            CDKスタックのテスト
```

## 必要なもの

- Python 3.11以上（Lambdaの実行環境はPython 3.12）
- Node.jsとAWS CDK CLI（`npm install -g aws-cdk`）
- 認証情報を設定済みのAWS CLI（`aws configure`）
- Gemini APIキー（[Google AI Studio](https://aistudio.google.com/)で発行）

## セットアップ

以下のコマンドはWindows（PowerShell）向けです．

### 1. 仮想環境と依存パッケージ

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

### 2. Lambdaレイヤーのビルド

依存ライブラリ（`google-genai`）をLambda用（Linux x86_64 / Python 3.12）のレイヤーとして`build/layer`に用意します．
Windows上でもLinux用のパッケージを取得できるよう，`--platform`を指定します．

```powershell
pip install -r lambda/report/requirements.txt `
  --target build/layer/python `
  --platform manylinux2014_x86_64 `
  --python-version 3.12 `
  --implementation cp `
  --only-binary=:all: `
  --upgrade
```

### 3. Gemini APIキーをSSMに登録

```powershell
aws ssm put-parameter `
  --name /company-research-bot/gemini-api-key `
  --type SecureString `
  --value "<GeminiのAPIキー>" `
  --region ap-northeast-1
```

### 4. デプロイ

```powershell
cdk bootstrap   # このアカウント・リージョンで初めてCDKを使う場合のみ
cdk deploy
```

### 5. 企業マスタの投入

[EDINET](https://disclosure2.edinet-fsa.go.jp/)の「EDINETコードリスト」をダウンロードし，`data/EdinetcodeDlInfo.csv`として置きます．

```powershell
# 書き込まずに件数だけ確認する
python scripts/import_edinet.py data/EdinetcodeDlInfo.csv --dry-run

# DynamoDBへ投入する（上場企業だけに絞るなら--listed-onlyを付ける）
python scripts/import_edinet.py data/EdinetcodeDlInfo.csv
```

### 6. 通知メールの購読

SNSの購読はCDKでは管理していないので，CLIで登録します．
登録後に届く確認メールのリンクを開くと，購読が有効になります．

```powershell
$topic = aws sns list-topics --query "Topics[?ends_with(TopicArn, ':company-research-bot-notify')].TopicArn" --output text --region ap-northeast-1
aws sns subscribe --topic-arn $topic --protocol email --notification-endpoint <メールアドレス> --region ap-northeast-1
```

## 動作確認

### 手動で実行する

```powershell
aws lambda invoke `
  --function-name company-research-report-generator `
  --cli-binary-format raw-in-base64-out `
  --payload '{\"count\": 1, \"notify\": false}' `
  --region ap-northeast-1 `
  out/response.json
```

イベントで指定できる項目は次のとおりです．

| キー | 既定値 | 内容 |
|---|---|---|
| `count` | `3` | 生成するレポートの件数 |
| `notify` | `true` | `false`にするとメールを送らない |

### Geminiの挙動だけ確かめる

```powershell
python scripts/list_gemini_models.py --filter flash
python scripts/test_gemini.py "株式会社サンプル" --model <モデル名> --out out/sample.md
```

### テスト

```powershell
pytest
```

テストはスタックの合成時に`build/layer`を参照するので，先にレイヤーをビルドしておいてください．

## 設定

主な設定は[infra/company_research_bot_stack.py](infra/company_research_bot_stack.py)で変えられます．

| 設定 | 既定値 | 内容 |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | 使うGeminiモデル |
| `REPORTS_PER_RUN` | `3` | 1回の実行で生成するレポートの件数 |
| `HISTORY_DAYS` | `90` | 同じ企業を再び選ぶまでの日数 |
| `INDUSTRY_TAG` | `information_communication` | 対象業界のタグ |
| スケジュール | 毎日8:00 JST | EventBridge Schedulerのcron式 |


開発用の設定として，DynamoDBテーブルとS3バケット（中のレポートを含む）は`cdk destroy`で削除されます．
本番運用する場合は`RemovalPolicy.RETAIN`に変えてください．SSMパラメータはCDKの管理外なので，残ります．

### 補足

使用環境のモデルはGemini 3.5 Flash Liteで，入力トークン数平均は1351，出力トークン数平均は2098です．また，1日あたり3～4円の運用コストです．