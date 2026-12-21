#!/usr/bin/env python3
from pathlib import Path

import aws_cdk as cdk

from infra.paper_research_bot_stack import PaperResearchBotStack

# profile.yaml は Git の管理外。ないままデプロイすると、Lambda が毎回エラーになるため先に止める
PROFILE_PATH = Path(__file__).resolve().parent / "lambda" / "paper" / "profile.yaml"
if not PROFILE_PATH.exists():
    raise SystemExit(
        f"{PROFILE_PATH} がありません。lambda/paper/profile.example.yaml をコピーして作成してください"
    )

app = cdk.App()

PaperResearchBotStack(
    app,
    "PaperResearchBotStack",
    env=cdk.Environment(region="ap-northeast-1"),
    description="研究テーマに関連する論文の要約・メール配信システム",
)

app.synth()
