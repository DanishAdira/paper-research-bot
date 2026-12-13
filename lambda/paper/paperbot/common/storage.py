"""DynamoDB と S3 への保存・取得（docs/SPEC.md §9）

- テーブル: paper_id が主キー。status=candidate（未配信）/ sent（配信済み）
- GSI status-score-index: status × score。選定に必要な best_aspect と published_date だけを含む
  （毎日すべての候補を読むため、アブストラクトなどは含めない）
- S3: 要約を digests/YYYY/MM/DD/<安全なファイル名>.md に保存

AWS のクライアントは引数で差し替えられる（テストでは偽物を渡す）。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable

import boto3
from botocore.exceptions import ClientError

from paperbot.common import config
from paperbot.common.models import Paper, ScoredPaper

logger = logging.getLogger(__name__)

STATUS_CANDIDATE = "candidate"
STATUS_SENT = "sent"

# BatchGetItem の1回あたりの上限件数（DynamoDB の仕様）
BATCH_GET_LIMIT = 100
BATCH_GET_MAX_ROUNDS = 5

_dynamodb: Any = None
_s3: Any = None


def _dynamodb_resource() -> Any:
    global _dynamodb
    if _dynamodb is None:
        _dynamodb = boto3.resource("dynamodb", region_name=config.AWS_REGION)
    return _dynamodb


def _s3_client() -> Any:
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3", region_name=config.AWS_REGION)
    return _s3


def _table(dynamodb: Any = None) -> Any:
    return (dynamodb or _dynamodb_resource()).Table(config.require(config.PAPERS_TABLE_ENV))


@dataclass(frozen=True)
class CandidateSummary:
    """選定用の要約情報（GSI から取れる項目だけ）"""

    paper_id: str
    score: float
    best_aspect: str
    published_date: str


# ===== 純粋関数 =====

def to_decimal(value: float) -> Decimal:
    """float を DynamoDB に保存できる Decimal にする（小数第6位まで）"""
    return Decimal(str(round(float(value), 6)))


def build_item(scored: ScoredPaper, profile_version: int, collected_at: datetime) -> dict[str, Any]:
    """候補として保存する項目を作る"""
    p = scored.paper
    item: dict[str, Any] = {
        "paper_id": p.paper_id,
        "title": p.title,
        "abstract": p.abstract,
        "authors": list(p.authors),
        "published_date": p.published_date,
        "url": p.url,
        "sources": list(p.sources),
        "title_key": p.title_key,
        "score": to_decimal(scored.score),
        "best_aspect": scored.best_aspect,
        "status": STATUS_CANDIDATE,
        "profile_version": profile_version,
        "collected_at": collected_at.isoformat(),
    }
    if p.venue:
        item["venue"] = p.venue
    return item


def safe_file_name(paper_id: str) -> str:
    """paper_id をファイル名に使える形にする（例: doi:10.1016/j.x → doi_10.1016_j.x）"""
    return re.sub(r"[^A-Za-z0-9._-]", "_", paper_id)


def digest_key(paper_id: str, date: datetime) -> str:
    return f"digests/{date:%Y/%m/%d}/{safe_file_name(paper_id)}.md"


def _is_conditional_failure(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


# ===== DynamoDB =====

def filter_new(papers: list[Paper], *, dynamodb: Any = None) -> list[Paper]:
    """テーブルに未登録の論文だけを返す（配信済みを含め、登録済みは除く）"""
    if not papers:
        return []
    db = dynamodb or _dynamodb_resource()
    table_name = config.require(config.PAPERS_TABLE_ENV)
    existing: set[str] = set()

    ids = list(dict.fromkeys(p.paper_id for p in papers))
    for start in range(0, len(ids), BATCH_GET_LIMIT):
        keys = [{"paper_id": pid} for pid in ids[start:start + BATCH_GET_LIMIT]]
        request = {table_name: {"Keys": keys, "ProjectionExpression": "paper_id"}}
        for _ in range(BATCH_GET_MAX_ROUNDS):
            res = db.batch_get_item(RequestItems=request)
            existing.update(item["paper_id"] for item in res.get("Responses", {}).get(table_name, []))
            # 処理しきれなかったキーは返ってくるので、もう一度送る
            request = res.get("UnprocessedKeys") or {}
            if not request:
                break
        else:
            raise RuntimeError("BatchGetItem の未処理キーが残りました")

    new = [p for p in papers if p.paper_id not in existing]
    logger.info("登録済み %d 件を除外 → 新規 %d 件", len(papers) - len(new), len(new))
    return new


def put_candidates(
    scored: Iterable[ScoredPaper],
    profile_version: int,
    collected_at: datetime,
    *,
    dynamodb: Any = None,
) -> tuple[int, int]:
    """候補として保存する。既存の論文（配信済みを含む）は上書きしない

    戻り値: (書き込んだ件数, 既存のためスキップした件数)
    """
    table = _table(dynamodb)
    written = skipped = 0
    for s in scored:
        try:
            table.put_item(
                Item=build_item(s, profile_version, collected_at),
                ConditionExpression="attribute_not_exists(paper_id)",
            )
            written += 1
        except ClientError as e:
            if not _is_conditional_failure(e):
                raise
            skipped += 1
    logger.info("候補を保存: 書き込み %d 件 / 既存のためスキップ %d 件", written, skipped)
    return written, skipped


def list_candidates(*, dynamodb: Any = None) -> list[CandidateSummary]:
    """未配信の候補をスコアの高い順にすべて取得する（GSI を使う）"""
    table = _table(dynamodb)
    result: list[CandidateSummary] = []
    kwargs: dict[str, Any] = {
        "IndexName": config.STATUS_INDEX,
        # status は DynamoDB の予約語なので、名前のプレースホルダを使う
        "KeyConditionExpression": "#s = :candidate",
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": {":candidate": STATUS_CANDIDATE},
        "ScanIndexForward": False,  # score の降順
    }
    while True:
        res = table.query(**kwargs)
        for item in res.get("Items", []):
            result.append(CandidateSummary(
                paper_id=item["paper_id"],
                score=float(item["score"]),
                best_aspect=item.get("best_aspect", ""),
                published_date=item.get("published_date", ""),
            ))
        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return result


def get_paper(paper_id: str, *, dynamodb: Any = None) -> dict[str, Any] | None:
    """1件の論文を全項目で取得する"""
    res = _table(dynamodb).get_item(Key={"paper_id": paper_id})
    return res.get("Item")


def mark_sent(paper_id: str, sent_at: datetime, s3_key: str, *, dynamodb: Any = None) -> None:
    """status を sent にする。candidate でなければ（二重配信を防ぐため）エラー"""
    _table(dynamodb).update_item(
        Key={"paper_id": paper_id},
        UpdateExpression="SET #s = :sent, sent_at = :sent_at, s3_key = :s3_key",
        ConditionExpression="#s = :candidate",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":sent": STATUS_SENT,
            ":candidate": STATUS_CANDIDATE,
            ":sent_at": sent_at.isoformat(),
            ":s3_key": s3_key,
        },
    )


# ===== S3 =====

def save_digest(paper_id: str, text: str, date: datetime, *, s3: Any = None) -> str:
    """要約を S3 に保存し、キーを返す"""
    key = digest_key(paper_id, date)
    (s3 or _s3_client()).put_object(
        Bucket=config.require(config.DIGEST_BUCKET_ENV),
        Key=key,
        Body=text.encode("utf-8"),
        ContentType="text/markdown; charset=utf-8",
    )
    return key
