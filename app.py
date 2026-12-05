#!/usr/bin/env python3
import aws_cdk as cdk

from infra.company_research_bot_stack import CompanyResearchBotStack


app = cdk.App()

CompanyResearchBotStack(
    app,
    "CompanyResearchBotStack",
    env=cdk.Environment(region="ap-northeast-1"),
    description="就活向け企業研究自動化システム",
)

app.synth()
