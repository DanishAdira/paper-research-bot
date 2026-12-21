"""paper-research-bot のパッケージ

- common:  collect と digest の両方で使う部品（設定、プロファイル、データ型、Gemini、DynamoDB/S3、SNS）
- collect: 週1回の収集・スコア化
- digest:  毎朝の選定・要約・配信

依存の向きは collect → common、digest → common だけにする（collect と digest はお互いを import しない）。
"""
