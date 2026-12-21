"""Gemini API クライアントの共通部分（APIキーの取得、タイムアウト、リトライ）

埋め込み（embedder.py）と要約（summarizer.py、Day 2）で共有する。
"""
from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

import boto3
from google import genai
from google.genai import errors, types

from paperbot.common import config

logger = logging.getLogger(__name__)

T = TypeVar("T")

# 1回の API 呼び出しのタイムアウト（ミリ秒）
TIMEOUT_MS = 120_000
# リトライする HTTP ステータス（レート制限とサーバー側の一時的なエラー）
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

_api_key: str | None = None
_client: genai.Client | None = None


def _get_api_key() -> str:
    """Parameter Store から APIキーを取得する（コンテナ再利用時はキャッシュを使う）

    キーの値はログに出さない。
    """
    global _api_key
    if _api_key is None:
        ssm = boto3.client("ssm", region_name=config.AWS_REGION)
        res = ssm.get_parameter(Name=config.GEMINI_PARAM_NAME, WithDecryption=True)
        _api_key = res["Parameter"]["Value"]
    return _api_key


def get_client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(
            api_key=_get_api_key(),
            http_options=types.HttpOptions(timeout=TIMEOUT_MS),
        )
    return _client


def call_with_retry(
    fn: Callable[[], T],
    *,
    max_retries: int = 3,
    backoff_base: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """fn() を呼び、429 / 5xx なら待ち時間を倍にしながら最大 max_retries 回リトライする

    402（前払いクレジット不足）や 400 などはリトライしても無駄なので、そのまま投げる。
    """
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except errors.APIError as e:
            if e.code not in RETRYABLE_STATUS or attempt == max_retries:
                raise
            wait = backoff_base ** (attempt + 1)
            logger.warning("Gemini API エラー %s。%.1f 秒後に再試行します（%d/%d）",
                           e.code, wait, attempt + 1, max_retries)
            sleep(wait)
    raise AssertionError("unreachable")


def is_credit_exhausted(error: BaseException) -> bool:
    """前払いクレジット不足（HTTP 402）によるエラーか（SPEC §13。通知文の切り替えに使う）"""
    return isinstance(error, errors.APIError) and error.code == 402
