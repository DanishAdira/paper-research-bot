"""CDKスタックの合成結果（CloudFormationテンプレート）を検証するテスト

Day 2 でリソースを追加したら、ここにテストを追加する。
"""
import json

import aws_cdk as core
import aws_cdk.assertions as assertions
import pytest

from infra.paper_research_bot_stack import PaperResearchBotStack


@pytest.fixture(scope="module")
def template() -> assertions.Template:
    app = core.App()
    stack = PaperResearchBotStack(app, "PaperResearchBotStack")
    return assertions.Template.from_stack(stack)


def test_stack_synthesizes(template):
    assert isinstance(template.to_json(), dict)


def test_no_company_research_resource_names(template):
    """稼働中の企業研究システムとリソース名が衝突しないこと"""
    assert "company-research" not in json.dumps(template.to_json())
