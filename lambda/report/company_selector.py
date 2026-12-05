import random
import time

import boto3
from boto3.dynamodb.conditions import Attr, Key

import config

_dynamodb = boto3.resource("dynamodb")


def _load_candidates() -> list[dict]:
    """GSI経由で対象業界の企業を全件取得"""
    table = _dynamodb.Table(config.MASTER_TABLE)
    kwargs = {
        "IndexName": config.INDUSTRY_INDEX,
        "KeyConditionExpression": Key("industry_tag").eq(config.INDUSTRY_TAG),
        "ProjectionExpression": "company_id, company_name, listing_status",
    }
    items: list[dict] = []
    while True:
        res = table.query(**kwargs)
        items.extend(res["Items"])
        if "LastEvaluatedKey" not in res:
            return items
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]


def _load_recent_ids() -> set[str]:
    """TTLが切れていない履歴の企業IDを取得

    DynamoDBのTTL削除は即時ではない（期限切れ後もしばらく残る）ため、
    ttl > 現在時刻 で明示的に絞り込む。
    """
    table = _dynamodb.Table(config.HISTORY_TABLE)
    kwargs = {
        "FilterExpression": Attr("ttl").gt(int(time.time())),
        "ProjectionExpression": "company_id",
    }
    ids: set[str] = set()
    while True:
        res = table.scan(**kwargs)
        ids.update(item["company_id"] for item in res["Items"])
        if "LastEvaluatedKey" not in res:
            return ids
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]


def select_companies(count: int) -> list[dict]:
    candidates = _load_candidates()
    recent = _load_recent_ids()
    pool = [c for c in candidates if c["company_id"] not in recent]

    if len(pool) < count:
        raise RuntimeError(
            f"選定可能な企業が不足しています（候補 {len(pool)} 件 / 必要 {count} 件）"
        )
    return random.sample(pool, count)