"""CDKスタックの合成結果（CloudFormationテンプレート）を検証するテスト

Lambda レイヤーは build/layer を参照するが、テストでは空の一時フォルダを渡すので、
レイヤーをビルドしていなくても実行できる。
"""
import json

import aws_cdk as core
import aws_cdk.assertions as assertions
import pytest

from infra.paper_research_bot_stack import PaperResearchBotStack


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> assertions.Template:
    layer_dir = tmp_path_factory.mktemp("layer")
    (layer_dir / "python").mkdir()
    app = core.App()
    stack = PaperResearchBotStack(app, "PaperResearchBotStack", layer_dir=layer_dir)
    return assertions.Template.from_stack(stack)


def test_no_company_research_resource_names(template):
    """稼働中の企業研究システムとリソース名が衝突しないこと"""
    assert "company-research" not in json.dumps(template.to_json())


def test_papers_table_with_include_gsi(template):
    template.has_resource_properties("AWS::DynamoDB::Table", {
        "TableName": "paper-research-papers",
        "BillingMode": "PAY_PER_REQUEST",
        "KeySchema": [{"AttributeName": "paper_id", "KeyType": "HASH"}],
        "GlobalSecondaryIndexes": [{
            "IndexName": "status-score-index",
            "KeySchema": [
                {"AttributeName": "status", "KeyType": "HASH"},
                {"AttributeName": "score", "KeyType": "RANGE"},
            ],
            "Projection": {
                "ProjectionType": "INCLUDE",
                "NonKeyAttributes": ["best_aspect", "published_date"],
            },
        }],
    })


def test_digest_bucket_is_private_and_encrypted(template):
    template.has_resource_properties("AWS::S3::Bucket", {
        "PublicAccessBlockConfiguration": {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        },
        "BucketEncryption": {
            "ServerSideEncryptionConfiguration": [
                {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}},
            ],
        },
    })


def test_topic(template):
    template.has_resource_properties("AWS::SNS::Topic", {"TopicName": "paper-research-bot-notify"})
    # 購読（メールアドレス）は CDK に書かない
    template.resource_count_is("AWS::SNS::Subscription", 0)


def test_lambda_function(template):
    template.has_resource_properties("AWS::Lambda::Function", {
        "FunctionName": "paper-research-bot",
        "Runtime": "python3.12",
        "Architectures": ["x86_64"],
        "Handler": "handler.lambda_handler",
        "MemorySize": 512,
        "Timeout": 900,
        "Environment": {
            "Variables": assertions.Match.object_like({
                "STATUS_INDEX": "status-score-index",
                "GEMINI_PARAM_NAME": "/paper-research-bot/gemini-api-key",
                "GEMINI_EMBED_MODEL": "gemini-embedding-2",
                "TOP_K": "10",
                "MIN_SCORE": "0.70",
                "STAR_THRESHOLDS": "0.1,0.3",
            }),
        },
    })


def test_lambda_async_retry_disabled(template):
    template.has_resource_properties("AWS::Lambda::EventInvokeConfig", {"MaximumRetryAttempts": 0})


def test_log_group_retention(template):
    template.has_resource_properties("AWS::Logs::LogGroup", {
        "LogGroupName": "/aws/lambda/paper-research-bot",
        "RetentionInDays": 30,
    })


def test_ssm_parameter_is_referenced_not_created(template):
    template.resource_count_is("AWS::SSM::Parameter", 0)
    policy = json.dumps(template.find_resources("AWS::IAM::Policy"))
    assert "parameter/paper-research-bot/gemini-api-key" in policy
    assert "ssm:GetParameter" in policy


def test_table_and_bucket_are_retained(template):
    template.has_resource("AWS::DynamoDB::Table", {
        "DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain",
    })
    template.has_resource("AWS::S3::Bucket", {
        "DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain",
    })
    # auto_delete_objects をやめたので、中身を消すカスタムリソースはない
    template.resource_count_is("Custom::S3AutoDeleteObjects", 0)


def _schedules(template) -> dict[str, dict]:
    """スケジュール名 → Properties"""
    resources = template.find_resources("AWS::Scheduler::Schedule")
    return {r["Properties"]["Name"]: r["Properties"] for r in resources.values()}


@pytest.mark.parametrize("name, expression, payload", [
    ("paper-research-bot-collect", "cron(0 3 ? * MON *)", {"mode": "collect", "notify": True}),
    ("paper-research-bot-digest", "cron(15 8 * * ? *)", {"mode": "digest", "notify": True}),
])
def test_schedules(template, name, expression, payload):
    schedules = _schedules(template)
    assert len(schedules) == 2
    props = schedules[name]
    assert props["ScheduleExpression"] == expression
    assert props["ScheduleExpressionTimezone"] == "Asia/Tokyo"
    assert props["State"] == "ENABLED"
    target = props["Target"]
    assert json.loads(target["Input"]) == payload
    assert target["RetryPolicy"] == {"MaximumRetryAttempts": 2, "MaximumEventAgeInSeconds": 3600}


def test_errors_alarm_notifies_topic(template):
    template.has_resource_properties("AWS::CloudWatch::Alarm", {
        "AlarmName": "paper-research-bot-errors",
        "MetricName": "Errors",
        "Namespace": "AWS/Lambda",
        "Statistic": "Sum",
        "Period": 300,
        "Threshold": 1,
        "EvaluationPeriods": 1,
        "ComparisonOperator": "GreaterThanOrEqualToThreshold",
        "TreatMissingData": "notBreaching",
        "AlarmActions": [{"Ref": assertions.Match.string_like_regexp("^NotifyTopic")}],
    })


def test_lambda_permissions(template):
    policy = json.dumps(template.find_resources("AWS::IAM::Policy"))
    for action in ("dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:PutItem",
                   "dynamodb:UpdateItem", "s3:PutObject", "sns:Publish"):
        assert action in policy, action
