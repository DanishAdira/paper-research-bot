from aws_cdk import (
    Duration,
    RemovalPolicy,
    Stack,
    aws_dynamodb as dynamodb,
    aws_lambda as _lambda,
    aws_logs as logs,
    aws_s3 as s3,
    aws_ssm as ssm,
    aws_sns as sns,
    TimeZone,
    aws_scheduler as scheduler,
    aws_scheduler_targets as targets,
)
from constructs import Construct

GEMINI_PARAM_NAME = "/company-research-bot/gemini-api-key"
GEMINI_MODEL = "gemini-3.5-flash-lite"

class CompanyResearchBotStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ===== 企業マスタテーブル =====
        # EDINETから取得した企業情報を保持
        # PK: company_id (EDINETコードを想定、例 "E12345")
        self.company_master = dynamodb.Table(
            self,
            "CompanyMaster",
            table_name="company-research-master",
            partition_key=dynamodb.Attribute(
                name="company_id",
                type=dynamodb.AttributeType.STRING,
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,  # 開発中: cdk destroyで削除可
            point_in_time_recovery=False,  # 開発中は不要
        )

        # 業界タグで検索するためのGSI
        # 「金融業界の企業一覧を取得」といったクエリを可能にする
        self.company_master.add_global_secondary_index(
            index_name="industry_tag-index",
            partition_key=dynamodb.Attribute(
                name="industry_tag",
                type=dynamodb.AttributeType.STRING,
            ),
            sort_key=dynamodb.Attribute(
                name="company_id",
                type=dynamodb.AttributeType.STRING,
            ),
            projection_type=dynamodb.ProjectionType.ALL,
        )

        # ===== 実行履歴テーブル =====
        # 過去90日の実行履歴を保持（TTLで自動削除）
        # PK: company_id, SK: executed_at (ISO8601)
        self.execution_history = dynamodb.Table(
            self,
            "ExecutionHistory",
            table_name="company-research-history",
            partition_key=dynamodb.Attribute(
                name="company_id",
                type=dynamodb.AttributeType.STRING,
            ),
            sort_key=dynamodb.Attribute(
                name="executed_at",
                type=dynamodb.AttributeType.STRING,
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",  # Unix epoch秒でTTLを設定
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ===== レポート保存用S3バケット =====
        self.report_bucket = s3.Bucket(
            self,
            "ReportBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,  # 開発中のみ。本番運用前にRETAINへ
            auto_delete_objects=True,
        )

        # ===== 通知用SNSトピック =====
        # 購読（メールアドレス）はCDK管理外でCLIから登録する
        self.notify_topic = sns.Topic(
            self,
            "NotifyTopic",
            topic_name="company-research-bot-notify",
            display_name="company-research-bot",
        )

        # ===== 依存ライブラリのレイヤー（build/layer を事前にビルドしておく）=====
        deps_layer = _lambda.LayerVersion(
            self,
            "DepsLayer",
            code=_lambda.Code.from_asset("build/layer"),
            compatible_runtimes=[_lambda.Runtime.PYTHON_3_12],
            compatible_architectures=[_lambda.Architecture.X86_64],
        )

        # ===== ログ（保持期間30日）=====
        log_group = logs.LogGroup(
            self,
            "ReportGeneratorLogs",
            log_group_name="/aws/lambda/company-research-report-generator",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ===== レポート生成Lambda =====
        self.report_generator = _lambda.Function(
            self,
            "ReportGenerator",
            function_name="company-research-report-generator",
            runtime=_lambda.Runtime.PYTHON_3_12,
            architecture=_lambda.Architecture.X86_64,
            handler="handler.lambda_handler",
            code=_lambda.Code.from_asset(
                "lambda/report",
                exclude=["__pycache__", "*.pyc"],
            ),
            layers=[deps_layer],
            timeout=Duration.minutes(5),
            memory_size=512,
            retry_attempts=0,  # 非同期実行時の自動リトライを無効化（二重生成・二重課金を防ぐ）
            log_group=log_group,
            environment={
                "MASTER_TABLE": self.company_master.table_name,
                "HISTORY_TABLE": self.execution_history.table_name,
                "INDUSTRY_INDEX": "industry_tag-index",
                "INDUSTRY_TAG": "information_communication",
                "REPORT_BUCKET": self.report_bucket.bucket_name,
                "GEMINI_PARAM_NAME": GEMINI_PARAM_NAME,
                "GEMINI_MODEL": GEMINI_MODEL,
                "REPORTS_PER_RUN": "3",
                "HISTORY_DAYS": "90",
                "NOTIFY_TOPIC_ARN": self.notify_topic.topic_arn,
            },
        )

        # ===== 毎朝8:00（JST）の定期実行 =====
        self.daily_schedule = scheduler.Schedule(
            self,
            "DailySchedule",
            schedule_name="company-research-daily",
            description="毎朝8:00 JSTに企業研究レポートを生成・送信",
            schedule=scheduler.ScheduleExpression.cron(
                minute="0",
                hour="8",
                time_zone=TimeZone.ASIA_TOKYO,
            ),
            target=targets.LambdaInvoke(
                self.report_generator,
                input=scheduler.ScheduleTargetInput.from_object({}),
                retry_attempts=2,
                max_event_age=Duration.hours(1),
            ),
        )

        self.company_master.grant_read_data(self.report_generator)
        self.execution_history.grant_read_write_data(self.report_generator)
        self.report_bucket.grant_put(self.report_generator)
        self.notify_topic.grant_publish(self.report_generator)

        gemini_param = ssm.StringParameter.from_secure_string_parameter_attributes(
            self,
            "GeminiApiKeyParam",
            parameter_name=GEMINI_PARAM_NAME,
        )
        gemini_param.grant_read(self.report_generator)