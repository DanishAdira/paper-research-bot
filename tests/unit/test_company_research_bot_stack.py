"""CDKスタックの合成結果（CloudFormationテンプレート）を検証するテスト

Lambdaレイヤーのアセットとして build/layer を参照するため、
事前にREADMEの手順でレイヤーをビルドしておくこと。
"""
import aws_cdk as core
import aws_cdk.assertions as assertions
import pytest

from infra.company_research_bot_stack import CompanyResearchBotStack


@pytest.fixture(scope="module")
def template() -> assertions.Template:
    app = core.App()
    stack = CompanyResearchBotStack(app, "company-research-bot")
    return assertions.Template.from_stack(stack)


def test_company_master_table_with_industry_gsi(template):
    template.has_resource_properties("AWS::DynamoDB::Table", {
        "TableName": "company-research-master",
        "BillingMode": "PAY_PER_REQUEST",
        "GlobalSecondaryIndexes": [
            assertions.Match.object_like({"IndexName": "industry_tag-index"}),
        ],
    })


def test_execution_history_table_has_ttl(template):
    template.has_resource_properties("AWS::DynamoDB::Table", {
        "TableName": "company-research-history",
        "TimeToLiveSpecification": {"AttributeName": "ttl", "Enabled": True},
    })


def test_report_bucket_blocks_public_access(template):
    template.has_resource_properties("AWS::S3::Bucket", {
        "PublicAccessBlockConfiguration": {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        },
    })


def test_report_generator_lambda(template):
    template.has_resource_properties("AWS::Lambda::Function", {
        "FunctionName": "company-research-report-generator",
        "Runtime": "python3.12",
        "Handler": "handler.lambda_handler",
        "Environment": {
            "Variables": assertions.Match.object_like({
                "INDUSTRY_TAG": "information_communication",
                "GEMINI_PARAM_NAME": "/company-research-bot/gemini-api-key",
            }),
        },
    })


def test_daily_schedule_runs_at_8am_jst(template):
    template.has_resource_properties("AWS::Scheduler::Schedule", {
        "ScheduleExpression": "cron(0 8 * * ? *)",
        "ScheduleExpressionTimezone": "Asia/Tokyo",
    })
