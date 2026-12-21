"""環境変数から設定値を読み込む（docs/SPEC.md §11）

Lambda では CDK が環境変数を設定する。ローカルのスクリプトから使う場合は、
未設定の値に下の初期値が使われる。

テーブル名・バケット名・トピックARNはデプロイ後に決まる値なので初期値を持たない。
これらを使う処理では require() で取得し、未設定ならその時点でエラーにする
（収集のドライランなど、AWSリソースを使わない処理はローカルで動かせるようにするため）。
"""
from __future__ import annotations

import os


def _get_str(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


def _get_int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError as e:
        raise ValueError(f"環境変数 {name} は整数である必要があります: {value!r}") from e


def _get_float(name: str, default: float) -> float:
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        return float(value)
    except ValueError as e:
        raise ValueError(f"環境変数 {name} は数値である必要があります: {value!r}") from e


def _get_thresholds(name: str, default: tuple[float, ...]) -> tuple[float, ...]:
    """カンマ区切りの割合（0〜1、小さい順）を読む。例: "0.1,0.3" """
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        result = tuple(float(v) for v in value.split(","))
    except ValueError as e:
        raise ValueError(f"環境変数 {name} はカンマ区切りの数値である必要があります: {value!r}") from e
    if not result or any(not 0 < v <= 1 for v in result) or list(result) != sorted(set(result)):
        raise ValueError(f"環境変数 {name} は 0 より大きく 1 以下の値を小さい順に並べる必要があります: {value!r}")
    return result


def require(name: str) -> str:
    """デプロイ後に決まる値（テーブル名など）を取得する。未設定ならエラー"""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"環境変数 {name} が設定されていません")
    return value


# ===== AWS =====
AWS_REGION = _get_str("AWS_REGION", "ap-northeast-1")

# 以下は CDK が設定する。値の取得は require() で行う
PAPERS_TABLE_ENV = "PAPERS_TABLE"
DIGEST_BUCKET_ENV = "DIGEST_BUCKET"
NOTIFY_TOPIC_ARN_ENV = "NOTIFY_TOPIC_ARN"

STATUS_INDEX = _get_str("STATUS_INDEX", "status-score-index")

# ===== Gemini =====
GEMINI_PARAM_NAME = _get_str("GEMINI_PARAM_NAME", "/paper-research-bot/gemini-api-key")
GEMINI_MODEL = _get_str("GEMINI_MODEL", "gemini-3.5-flash-lite")
# gemini-embedding-2: 安定版で 001 の後継として推奨されている（2026-12-05 確認。embedder.py 参照）
GEMINI_EMBED_MODEL = _get_str("GEMINI_EMBED_MODEL", "gemini-embedding-2")
EMBED_DIM = _get_int("EMBED_DIM", 768)

# ===== 収集 =====
LOOKBACK_YEARS = _get_int("LOOKBACK_YEARS", 5)
MAX_RESULTS_PER_QUERY = _get_int("MAX_RESULTS_PER_QUERY", 50)
# OpenAlex の mailto は 2026年2月に廃止された（無視される）ため設定しない。
# APIキーも、キーなしの無料枠で足りるため使わない（openalex_client.py の docstring 参照）

# ===== 選定 =====
TOP_K = _get_int("TOP_K", 10)
MIN_SCORE = _get_float("MIN_SCORE", 0.0)

# 要約の「関連度 ★」の閾値（docs/SPEC.md §7）。選ばれた論文が、全候補（全観点）の中で
# 上位何割に入るかで決める。既定 "0.1,0.3": 上位10%以内 ★★★ / 30%以内 ★★☆ / それ以外 ★☆☆
# 値を増やすと★の段階も増える（例 "0.05,0.2,0.5" → 最大★4つ）
STAR_THRESHOLDS = _get_thresholds("STAR_THRESHOLDS", (0.1, 0.3))
