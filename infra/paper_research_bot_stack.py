"""paper-research-bot の CDK スタック

Day 1 Step 1 の時点ではリソースを持たない空のスタック。
DynamoDB・S3・Lambda・SNS などは Day 2 で追加する（docs/SPEC.md §11）。

注意: 固定のリソース名には必ず接頭辞 `paper-research-` を付ける。
`company-research-` は稼働中の企業研究システムが使っているため使わない。
"""
from aws_cdk import Stack
from constructs import Construct


class PaperResearchBotStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
