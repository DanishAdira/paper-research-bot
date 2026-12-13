"""paper-research-bot の Lambda エントリポイント（docs/SPEC.md §2, §12, §13）

イベント:
  {"mode": "collect"}                    収集 → 登録済みを除く → スコア計算 → 候補として保存
  {"mode": "collect", "dry_run": true}   DynamoDB に書かず、上位20件をログに出す
  {"mode": "digest"}                     選定 → 要約 → S3 保存 → status=sent → メール
  {"mode": "digest", "notify": false}    メールを送らない（テスト用）

ここでは mode の振り分けとエラー通知だけを行い、処理の中身は
paperbot.collect.pipeline / paperbot.digest.pipeline に置く。
処理が止まる例外は、エラーメールを送ってから再送出する（notify=false のときは送らない）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from paperbot.collect import pipeline as collect_pipeline
from paperbot.common import notifier
from paperbot.digest import pipeline as digest_pipeline

logger = logging.getLogger()
logger.setLevel(logging.INFO)

JST = timezone(timedelta(hours=9))


def lambda_handler(event: dict | None, context: Any) -> dict[str, Any]:
    event = event or {}
    mode = event.get("mode")
    notify = bool(event.get("notify", True))
    now = datetime.now(JST)
    logger.info("開始: %s", json.dumps(event, ensure_ascii=False))

    try:
        if mode == "collect":
            result = collect_pipeline.run_collect(now, dry_run=bool(event.get("dry_run", False)), notify=notify)
        elif mode == "digest":
            result = digest_pipeline.run_digest(now, notify=notify)
        else:
            raise ValueError(f"mode は collect か digest を指定してください: {mode!r}")
    except Exception as e:
        logger.exception("%s が失敗しました", mode)
        if notify:
            _notify_error(now, str(mode), e)
        raise

    logger.info("結果: %s", json.dumps(result, ensure_ascii=False))
    return result


def _notify_error(now: datetime, mode: str, error: BaseException) -> None:
    try:
        notifier.publish(*notifier.build_error_message(now, mode, error))
    except Exception:  # noqa: BLE001 通知の失敗で元の例外を隠さない
        logger.exception("エラー通知の送信にも失敗しました")
