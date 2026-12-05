from datetime import datetime

import boto3

import config

_sns = boto3.client("sns")

MAX_BODY_BYTES = 240_000
SUBJECT_PREFIX = "[company-research-bot]"


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _publish(subject: str, body: str) -> None:
    _sns.publish(
        TopicArn=config.NOTIFY_TOPIC_ARN,
        Subject=subject[:99],
        Message=_truncate_utf8(body, MAX_BODY_BYTES),
    )


def send_daily_report(now: datetime, results: list[dict]) -> None:
    ok = [r for r in results if r["status"] == "ok"]
    ng = [r for r in results if r["status"] == "error"]

    if ok and not ng:
        status = "Daily Report"
    elif ok and ng:
        status = "Daily Report (partial failure)"
    else:
        status = "ERROR"
    subject = f"{SUBJECT_PREFIX} {now:%Y-%m-%d} {status} ({len(ok)}/{len(results)})"

    lines: list[str] = [f"企業研究レポート {now:%Y年%m月%d日}", ""]

    if ng:
        lines.append("■ 失敗した企業")
        for r in ng:
            lines.append(f"  - {r['company_name']}: {r['error']}")
        lines.append("")

    if ok:
        lines.append("■ 本日の企業")
        for i, r in enumerate(ok, 1):
            lines.append(f"  {i}. {r['company_name']}（{r.get('listing_status') or '区分不明'}）")
        lines.append("")

        for i, r in enumerate(ok, 1):
            lines.append("=" * 60)
            lines.append(f"[{i}] {r['company_name']}")
            lines.append(f"保存先: s3://{config.REPORT_BUCKET}/{r['s3_key']}")
            lines.append("=" * 60)
            lines.append(r["text"])
            lines.append("")

    _publish(subject, "\n".join(lines))


def send_fatal_error(now: datetime, error: Exception) -> None:
    """企業選定など、レポート生成以前の段階で失敗した場合の通知"""
    subject = f"{SUBJECT_PREFIX} {now:%Y-%m-%d} ERROR (job failed)"
    body = (
        f"企業研究ジョブが途中で停止しました（{now:%Y-%m-%d %H:%M}）\n\n"
        f"{type(error).__name__}: {error}\n\n"
        "詳細はCloudWatch Logsを確認してください。\n"
        "/aws/lambda/company-research-report-generator"
    )
    _publish(subject, body)