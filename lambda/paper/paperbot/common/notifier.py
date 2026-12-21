"""SNS によるメール通知（docs/SPEC.md §8, §13）

件名は ASCII のみ・100文字未満。本文は UTF-8 で 240,000 バイトに切り詰める（SNS の上限は 256KB）。
メッセージを作る関数（build_*）は純粋関数で、送信は publish() だけが行う。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Mapping, Sequence

import boto3

from paperbot.common import config
from paperbot.common.gemini_client import is_credit_exhausted

logger = logging.getLogger(__name__)

SUBJECT_PREFIX = "[paper-research-bot]"
MAX_SUBJECT_CHARS = 99
MAX_BODY_BYTES = 240_000
SEPARATOR = "=" * 60
LOG_GROUP = "/aws/lambda/paper-research-bot"
MAX_AUTHORS_IN_MAIL = 3

_sns: Any = None


def _sns_client() -> Any:
    global _sns
    if _sns is None:
        _sns = boto3.client("sns", region_name=config.AWS_REGION)
    return _sns


# ===== 共通 =====

def truncate_utf8(text: str, max_bytes: int = MAX_BODY_BYTES) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def make_subject(day: date, status: str) -> str:
    subject = f"{SUBJECT_PREFIX} {day:%Y-%m-%d} {status}"
    # 件名は ASCII のみ（SNS の制約）
    return subject.encode("ascii", errors="ignore").decode("ascii")[:MAX_SUBJECT_CHARS]


def japanese_date(day: date) -> str:
    return f"{day.year}年{day.month}月{day.day}日"


def format_authors(authors: Sequence[str]) -> str:
    if not authors:
        return "不明"
    shown = ", ".join(authors[:MAX_AUTHORS_IN_MAIL])
    return f"{shown} ほか" if len(authors) > MAX_AUTHORS_IN_MAIL else shown


def publish(subject: str, body: str, *, sns: Any = None) -> None:
    topic_arn = config.require(config.NOTIFY_TOPIC_ARN_ENV)
    (sns or _sns_client()).publish(
        TopicArn=topic_arn,
        Subject=subject[:MAX_SUBJECT_CHARS],
        Message=truncate_utf8(body),
    )
    logger.info("通知を送信しました: %s", subject)


# ===== メッセージ =====

def build_digest_message(
    day: date,
    paper: Mapping[str, Any],
    *,
    score: float,
    aspect_label: str,
    stars_text: str,
    rank: int,
    aspect_count: int,
    overall_rank: int,
    overall_count: int,
    summary_markdown: str,
    s3_uri: str,
    scheduled_aspect_label: str | None = None,
) -> tuple[str, str]:
    """本日の論文のメール（SPEC §8 の構成）

    paper: DynamoDB の項目（title, authors, published_date, venue, url, sources）
    scheduled_aspect_label: 今日の予定の観点に候補がなく、別の観点から選んだ場合にその予定の観点名
    """
    lines = [
        f"本日の論文（{japanese_date(day)}）",
        "",
        f"タイトル: {paper.get('title', '')}",
        f"著者: {format_authors(list(paper.get('authors') or []))}",
        f"公開日: {paper.get('published_date', '')}",
        f"掲載先: {paper.get('venue') or '不明'}",
        f"URL: {paper.get('url', '')}",
        f"関連スコア: {score:.3f}（観点: {aspect_label}）",
        f"関連度: {stars_text}（全体 {overall_rank} / {overall_count} 位、観点内 {rank} / {aspect_count} 位）",
        f"取得元: {', '.join(paper.get('sources') or [])}",
    ]
    if scheduled_aspect_label:
        lines.append(f"※ 今日の予定の観点「{scheduled_aspect_label}」に候補がなかったため、次の観点から選びました")
    lines += [
        "",
        SEPARATOR,
        summary_markdown.strip(),
        SEPARATOR,
        f"保存先: {s3_uri}",
    ]
    return make_subject(day, "Daily Paper"), "\n".join(lines)


def build_no_candidate_message(day: date, total_candidates: int) -> tuple[str, str]:
    body = (
        f"本日の論文（{japanese_date(day)}）\n\n"
        "配信できる候補がありませんでした。\n"
        f"（未配信の候補 {total_candidates} 件のうち、期間・最低スコア・現在の観点の条件を満たすものが0件）\n\n"
        "次の収集（毎週月曜 3:00）で候補が追加されます。続く場合は profile.yaml の検索語や MIN_SCORE を見直してください。"
    )
    return make_subject(day, "Daily Paper (no candidates)"), body


def build_error_message(now: datetime, mode: str, error: BaseException) -> tuple[str, str]:
    """処理が止まったときのメール（SPEC §13）"""
    lines = [
        f"paper-research-bot の {mode} が失敗しました（{now:%Y-%m-%d %H:%M}）",
        "",
        f"{type(error).__name__}: {error}",
        "",
    ]
    if is_credit_exhausted(error):
        lines += [
            "※ Gemini API の前払いクレジット残高不足の可能性があります（HTTP 402）。",
            "  Google AI Studio で残高を確認してください。",
            "",
        ]
    if mode == "digest":
        lines += ["論文の status は更新していないため、次回の配信で再び候補になります。", ""]
    lines.append(f"詳細は CloudWatch Logs を確認してください: {LOG_GROUP}")
    return make_subject(now.date(), "ERROR"), "\n".join(lines)


def build_collect_warning_message(
    now: datetime,
    failures: Sequence[tuple[str, str, str]],
    *,
    total_queries: int,
    written: int,
) -> tuple[str, str]:
    """収集で一部の検索が失敗したときのメール（SPEC §13）

    failures: (取得元, 検索語, エラー) のリスト
    """
    lines = [
        f"論文の収集で一部の検索が失敗しました（{now:%Y-%m-%d %H:%M}）",
        "",
        f"失敗: {len(failures)} / {total_queries} 件（新しく登録した候補: {written} 件）",
        "",
    ]
    lines += [f"- [{source}] {query}: {error[:200]}" for source, query, error in failures]
    lines += ["", f"詳細は CloudWatch Logs を確認してください: {LOG_GROUP}"]
    return make_subject(now.date(), "Collect Warning"), "\n".join(lines)
