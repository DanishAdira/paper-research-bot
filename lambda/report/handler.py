"""企業研究レポート生成 Lambda のエントリポイント"""
import json
import logging
from datetime import datetime, timedelta, timezone

import config
from company_selector import select_companies
from gemini_client import GeminiClient
from notifier import send_daily_report, send_fatal_error
from report_storage import record_history, save_report

logger = logging.getLogger()
logger.setLevel(logging.INFO)

JST = timezone(timedelta(hours=9))


def lambda_handler(event, context):
    event = event or {}
    count = int(event.get("count", config.REPORTS_PER_RUN))
    notify = bool(event.get("notify", True))
    now = datetime.now(JST)

    try:
        results = _run(count, now)
    except Exception as e:
        # 企業選定・APIキー取得など、全体が止まる失敗
        logger.exception("ジョブ全体が失敗しました")
        if notify:
            send_fatal_error(now, e)
        raise

    if notify:
        send_daily_report(now, results)

    summary = [{k: v for k, v in r.items() if k != "text"} for r in results]
    logger.info("実行結果: %s", json.dumps(summary, ensure_ascii=False))

    succeeded = sum(1 for r in results if r["status"] == "ok")
    return {"succeeded": succeeded, "failed": len(results) - succeeded, "results": summary}


def _run(count: int, now: datetime) -> list[dict]:
    companies = select_companies(count)
    logger.info("選定企業: %s", [c["company_name"] for c in companies])

    client = GeminiClient()
    results = []

    for company in companies:
        try:
            report = client.generate_report(company["company_name"])
            s3_key = save_report(company, report, now)
            record_history(company, report, s3_key, now)
            results.append({
                "company_id": company["company_id"],
                "company_name": report["normalized_name"],
                "listing_status": company.get("listing_status"),
                "status": "ok",
                "s3_key": s3_key,
                "text": report["text"],
                "search_queries": report["search_queries"],
                "source_count": report["source_count"],
                "input_tokens": report["input_tokens"],
                "output_tokens": report["output_tokens"],
            })
        except Exception as e:
            logger.exception("レポート生成失敗: %s", company["company_name"])
            results.append({
                "company_id": company["company_id"],
                "company_name": company["company_name"],
                "listing_status": company.get("listing_status"),
                "status": "error",
                "error": f"{type(e).__name__}: {e}",
            })

    return results