#!/usr/bin/env python3
import aws_cdk as cdk

from infra.paper_research_bot_stack import PaperResearchBotStack


app = cdk.App()

PaperResearchBotStack(
    app,
    "PaperResearchBotStack",
    env=cdk.Environment(region="ap-northeast-1"),
    description="研究テーマに関連する論文の要約・メール配信システム",
)

app.synth()
