from datetime import datetime

import boto3

import config

_s3 = boto3.client("s3")
_dynamodb = boto3.resource("dynamodb")


def save_report(company: dict, report: dict, now: datetime) -> str:
    key = f"reports/{now:%Y/%m/%d}/{company['company_id']}.md"
    _s3.put_object(
        Bucket=config.REPORT_BUCKET,
        Key=key,
        Body=report["text"].encode("utf-8"),
        ContentType="text/markdown; charset=utf-8",
    )
    return key


def record_history(company: dict, report: dict, s3_key: str, now: datetime) -> None:
    table = _dynamodb.Table(config.HISTORY_TABLE)
    table.put_item(
        Item={
            "company_id": company["company_id"],
            "executed_at": now.isoformat(),
            "ttl": int(now.timestamp()) + config.HISTORY_DAYS * 24 * 60 * 60,
            "company_name": report["normalized_name"],
            "s3_key": s3_key,
            "model": config.GEMINI_MODEL,
            "search_query_count": len(report["search_queries"]),
            "source_count": report["source_count"],
            "input_tokens": report["input_tokens"],
            "output_tokens": report["output_tokens"],
        }
    )