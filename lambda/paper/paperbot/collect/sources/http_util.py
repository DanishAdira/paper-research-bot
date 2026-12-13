"""外部APIへの HTTP GET（タイムアウトと指数バックオフ付きリトライ）

Lambda レイヤーに requests を入れずに済むよう、標準ライブラリの urllib を使う。
"""
from __future__ import annotations

import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Mapping

logger = logging.getLogger(__name__)

# 連絡先などの個人情報は入れない
USER_AGENT = "paper-research-bot/0.1"

# リトライする HTTP ステータス（レート制限とサーバー側の一時的なエラー）
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

# 1回の GET を表す関数の型。テストではこれを差し替える
Fetcher = Callable[[str, Mapping[str, str | int]], bytes]


class HttpError(RuntimeError):
    """リトライしても取得できなかった、またはリトライしても無駄なエラー"""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def http_get(
    url: str,
    params: Mapping[str, str | int],
    *,
    timeout: float = 30.0,
    max_retries: int = 3,
    backoff_base: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
) -> bytes:
    """GET リクエストを送り、レスポンスの本文（bytes）を返す

    429 / 5xx / 通信エラーは、待ち時間を 2, 4, 8 秒…と倍にしながら最大 max_retries 回リトライする。
    サーバーが Retry-After を返した場合は、その秒数の方が長ければそちらを使う。
    4xx（429以外）はリトライしても結果が変わらないので、すぐに HttpError を投げる。
    """
    full_url = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    request = urllib.request.Request(full_url, headers={"User-Agent": USER_AGENT})

    for attempt in range(max_retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as res:
                return res.read()
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE_STATUS:
                body = e.read()[:500].decode("utf-8", errors="replace")
                raise HttpError(f"HTTP {e.code}: {body}", status=e.code) from e
            if attempt == max_retries:
                raise HttpError(f"HTTP {e.code}（リトライ上限）", status=e.code) from e
            wait = max(backoff_base ** (attempt + 1), _retry_after_seconds(e))
            logger.warning("HTTP %s。%.1f 秒後に再試行します（%d/%d）: %s",
                           e.code, wait, attempt + 1, max_retries, url)
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == max_retries:
                raise HttpError(f"通信エラー（リトライ上限）: {e}") from e
            wait = backoff_base ** (attempt + 1)
            logger.warning("通信エラー: %s。%.1f 秒後に再試行します（%d/%d）: %s",
                           e, wait, attempt + 1, max_retries, url)
        sleep(wait)

    raise AssertionError("unreachable")


def _retry_after_seconds(error: urllib.error.HTTPError) -> float:
    value = error.headers.get("Retry-After") if error.headers else None
    if not value:
        return 0.0
    try:
        return float(value)
    except ValueError:
        # HTTP 日付形式の Retry-After は使わない（バックオフの待ち時間に任せる）
        return 0.0
