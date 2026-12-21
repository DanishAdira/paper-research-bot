"""paper-research-bot の CDK スタック（docs/SPEC.md §10）

Day 2 Step 4: DynamoDB、S3、Lambda、レイヤー、ロググループ、SNS、権限
Day 3: EventBridge Scheduler、CloudWatch Alarm、DynamoDB / S3 の RETAIN 化

注意:
- 固定のリソース名には必ず接頭辞 `paper-research-` を付ける。
  `company-research-` は稼働中の企業研究システムが使っているため使わない。
- SNS の購読（メールアドレス）はここに書かない。ユーザーが CLI で登録する。
- Gemini の APIキーはユーザーが手動登録した SSM パラメータを参照するだけで、作成しない。
"""
from __future__ import annotations

from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    TimeZone,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_dynamodb as dynamodb,
    aws_lambda as _lambda,
    aws_logs as logs,
    aws_s3 as s3,
    aws_scheduler as scheduler,
    aws_scheduler_targets as targets,
    aws_sns as sns,
    aws_ssm as ssm,
)
from constructs import Construct

ROOT = Path(__file__).resolve().parent.parent
LAMBDA_CODE_DIR = ROOT / "lambda" / "paper"
DEFAULT_LAYER_DIR = ROOT / "build" / "layer"

FUNCTION_NAME = "paper-research-bot"
TABLE_NAME = "paper-research-papers"
STATUS_INDEX = "status-score-index"
TOPIC_NAME = "paper-research-bot-notify"
GEMINI_PARAM_NAME = "/paper-research-bot/gemini-api-key"

# Lambda の環境変数のうち、CDK で決まるもの以外（docs/SPEC.md §11）
LAMBDA_SETTINGS = {
    "STATUS_INDEX": STATUS_INDEX,
    "GEMINI_PARAM_NAME": GEMINI_PARAM_NAME,
    "GEMINI_MODEL": "gemini-3.5-flash-lite",
    "GEMINI_EMBED_MODEL": "gemini-embedding-2",
    "EMBED_DIM": "768",
    "LOOKBACK_YEARS": "5",
    "MAX_RESULTS_PER_QUERY": "50",
    "TOP_K": "10",
    # 評価（無関係 0.53〜0.63 / 関連ありの最小 0.736）と収集時の分布（1,273件中173件が未満）から決定
    "MIN_SCORE": "0.70",
    "STAR_THRESHOLDS": "0.1,0.3",
}


class PaperResearchBotStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        layer_dir: str | Path = DEFAULT_LAYER_DIR,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ===== 論文テーブル =====
        # PK: paper_id。status=candidate（未配信）/ sent（配信済み）
        self.papers_table = dynamodb.Table(
            self,
            "PapersTable",
            table_name=TABLE_NAME,
            partition_key=dynamodb.Attribute(name="paper_id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            # 配信履歴を残すため、スタックを削除してもテーブルは残す
            removal_policy=RemovalPolicy.RETAIN,
        )
        # 未配信の候補をスコア順に取るための GSI。
        # 毎日すべての候補を読むため、選定に必要な項目だけを含める（docs/SPEC.md §9）
        self.papers_table.add_global_secondary_index(
            index_name=STATUS_INDEX,
            partition_key=dynamodb.Attribute(name="status", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="score", type=dynamodb.AttributeType.NUMBER),
            projection_type=dynamodb.ProjectionType.INCLUDE,
            non_key_attributes=["best_aspect", "published_date"],
        )

        # ===== 要約の保存先 =====
        self.digest_bucket = s3.Bucket(
            self,
            "DigestBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            # 過去の要約を残すため、スタックを削除してもバケットと中身は残す
            removal_policy=RemovalPolicy.RETAIN,
        )

        # ===== 通知用 SNS トピック（購読は CLI で登録する）=====
        self.notify_topic = sns.Topic(
            self,
            "NotifyTopic",
            topic_name=TOPIC_NAME,
            display_name="paper-research-bot",
        )

        # ===== 依存ライブラリのレイヤー（build/layer を事前にビルドしておく）=====
        deps_layer = _lambda.LayerVersion(
            self,
            "DepsLayer",
            code=_lambda.Code.from_asset(str(layer_dir)),
            compatible_runtimes=[_lambda.Runtime.PYTHON_3_12],
            compatible_architectures=[_lambda.Architecture.X86_64],
            description="google-genai, numpy, pyyaml",
        )

        # ===== ログ（保持期間30日）=====
        log_group = logs.LogGroup(
            self,
            "FunctionLogs",
            log_group_name=f"/aws/lambda/{FUNCTION_NAME}",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ===== Lambda（mode で collect / digest を切り替える）=====
        self.function = _lambda.Function(
            self,
            "Function",
            function_name=FUNCTION_NAME,
            runtime=_lambda.Runtime.PYTHON_3_12,
            architecture=_lambda.Architecture.X86_64,
            handler="handler.lambda_handler",
            code=_lambda.Code.from_asset(
                str(LAMBDA_CODE_DIR),
                # profile.example.yaml はクローンした人向けのサンプルで、Lambda では使わない
                exclude=["__pycache__", "*.pyc", "requirements.txt", "profile.example.yaml"],
            ),
            layers=[deps_layer],
            memory_size=512,
            timeout=Duration.minutes(15),
            retry_attempts=0,  # 非同期実行時の自動リトライを無効化（二重配信・二重課金を防ぐ）
            log_group=log_group,
            environment={
                "PAPERS_TABLE": self.papers_table.table_name,
                "DIGEST_BUCKET": self.digest_bucket.bucket_name,
                "NOTIFY_TOPIC_ARN": self.notify_topic.topic_arn,
                **LAMBDA_SETTINGS,
            },
        )

        # ===== 権限（リソースごとに最小限）=====
        self.papers_table.grant_read_write_data(self.function)  # GSI への Query を含む
        self.digest_bucket.grant_put(self.function)
        self.notify_topic.grant_publish(self.function)
        gemini_param = ssm.StringParameter.from_secure_string_parameter_attributes(
            self,
            "GeminiApiKeyParam",
            parameter_name=GEMINI_PARAM_NAME,
        )
        gemini_param.grant_read(self.function)

        # ===== 定期実行（EventBridge Scheduler、日本時間）=====
        # retry_attempts は「Lambda を呼び出せなかった」場合（スロットリングなど）の再試行。
        # 関数の中で失敗した場合は、Lambda 側の retry_attempts=0 により再実行しない
        schedules = {
            # 収集: 毎週月曜 3:00
            "CollectSchedule": (
                f"{FUNCTION_NAME}-collect",
                scheduler.ScheduleExpression.cron(
                    week_day="MON", hour="3", minute="0", time_zone=TimeZone.ASIA_TOKYO,
                ),
                {"mode": "collect", "notify": True},
                "週1回、論文を収集してスコアを付ける",
            ),
            # 配信: 毎日 8:15
            "DigestSchedule": (
                f"{FUNCTION_NAME}-digest",
                scheduler.ScheduleExpression.cron(
                    hour="8", minute="15", time_zone=TimeZone.ASIA_TOKYO,
                ),
                {"mode": "digest", "notify": True},
                "毎朝1件、論文の要約をメールで配信する",
            ),
        }
        for construct_id_, (name, expression, payload, description) in schedules.items():
            scheduler.Schedule(
                self,
                construct_id_,
                schedule_name=name,
                description=description,
                schedule=expression,
                target=targets.LambdaInvoke(
                    self.function,
                    input=scheduler.ScheduleTargetInput.from_object(payload),
                    retry_attempts=2,
                    max_event_age=Duration.hours(1),
                ),
            )

        # ===== エラー通知（CloudWatch Alarm → SNS）=====
        # ハンドラは例外時に自分でエラーメールを送るが、タイムアウト・メモリ不足・import 失敗など
        # ハンドラが通知できない失敗もあるため、Lambda のエラー数でも通知する
        errors_alarm = cloudwatch.Alarm(
            self,
            "FunctionErrorsAlarm",
            alarm_name=f"{FUNCTION_NAME}-errors",
            alarm_description="paper-research-bot の Lambda でエラーが発生しました",
            metric=self.function.metric_errors(period=Duration.minutes(5), statistic="Sum"),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        errors_alarm.add_alarm_action(cw_actions.SnsAction(self.notify_topic))

        # ===== 出力（CLI での購読登録や確認に使う）=====
        CfnOutput(self, "FunctionName", value=self.function.function_name)
        CfnOutput(self, "PapersTableName", value=self.papers_table.table_name)
        CfnOutput(self, "DigestBucketName", value=self.digest_bucket.bucket_name)
        CfnOutput(self, "NotifyTopicArn", value=self.notify_topic.topic_arn)
