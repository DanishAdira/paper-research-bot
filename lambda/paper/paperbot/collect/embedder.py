"""Gemini の埋め込みでテキストをベクトル化する（docs/SPEC.md §5）

公式ドキュメント（2026-12-05 確認）: https://aistudio.google.com/docs/embeddings

モデルによって、検索クエリ用・文書用の指定方法が異なる:
- gemini-embedding-2: task_type は使えない。テキストの先頭に指示を付ける
    クエリ（プロファイルの観点）: "task: search result | query: {text}"
    文書（論文）:                 "title: {title} | text: {abstract}"
- gemini-embedding-001: task_type に RETRIEVAL_QUERY / RETRIEVAL_DOCUMENT を指定する

注意: gemini-embedding-2 に複数のテキストを1つの contents にまとめて渡すと、
1本に集約されたベクトルが返る。1件ずつのベクトルを得るため、テキストごとに
Content で包んで渡し、返ってきた件数が入力と一致するか確認する。
"""
from __future__ import annotations

import logging
from typing import Any, Sequence

import numpy as np
from google.genai import types

from paperbot.common import config
from paperbot.common.gemini_client import call_with_retry
from paperbot.common.models import Paper

logger = logging.getLogger(__name__)

# 1回のリクエストで送る件数
BATCH_SIZE = 100


def uses_prompt_prefix(model: str) -> bool:
    """task_type の代わりにテキストの先頭に指示を付けるモデルか"""
    return model.startswith("gemini-embedding-2")


def format_query(text: str, model: str) -> str:
    """プロファイルの観点（検索クエリ側）の入力テキスト"""
    return f"task: search result | query: {text}" if uses_prompt_prefix(model) else text


def format_document(title: str, abstract: str, model: str) -> str:
    """論文（検索対象の文書側）の入力テキスト"""
    if uses_prompt_prefix(model):
        return f"title: {title or 'none'} | text: {abstract}"
    return f"{title}\n{abstract}"


def normalize_rows(matrix: np.ndarray) -> np.ndarray:
    """各行を長さ1にする（長さ0の行はそのまま）"""
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def embed_texts(
    client: Any,
    texts: Sequence[str],
    *,
    task_type: str | None,
    model: str | None = None,
    dim: int | None = None,
    batch_size: int = BATCH_SIZE,
) -> np.ndarray:
    """テキストを埋め込み、正規化したベクトルを (件数, 次元数) の配列で返す

    task_type は gemini-embedding-001 のときだけ API に渡す。
    """
    model = model or config.GEMINI_EMBED_MODEL
    dim = dim or config.EMBED_DIM
    if not texts:
        return np.zeros((0, dim), dtype=np.float32)

    embed_config = types.EmbedContentConfig(
        output_dimensionality=dim,
        task_type=None if uses_prompt_prefix(model) else task_type,
    )

    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        # 1件ずつ Content で包む（まとめて1本のベクトルにされないように）
        contents = [types.Content(parts=[types.Part(text=t)]) for t in batch]
        result = call_with_retry(
            lambda: client.models.embed_content(model=model, contents=contents, config=embed_config)
        )
        embeddings = result.embeddings or []
        if len(embeddings) != len(batch):
            raise RuntimeError(
                f"埋め込みの件数が入力と一致しません（入力 {len(batch)} 件、出力 {len(embeddings)} 件）"
            )
        vectors.extend(e.values for e in embeddings)
        logger.info("埋め込み %d / %d 件", start + len(batch), len(texts))

    matrix = np.asarray(vectors, dtype=np.float32)
    if matrix.shape[1] != dim:
        raise RuntimeError(f"埋め込みの次元数が {dim} ではありません: {matrix.shape[1]}")
    # gemini-embedding-2 は自動で正規化されるが、001 は正規化されないため常に行う
    return normalize_rows(matrix)


def embed_aspects(client: Any, aspect_texts: Sequence[str], *, model: str | None = None) -> np.ndarray:
    """プロファイルの観点の説明文（text）を埋め込む"""
    model = model or config.GEMINI_EMBED_MODEL
    texts = [format_query(t, model) for t in aspect_texts]
    return embed_texts(client, texts, task_type="RETRIEVAL_QUERY", model=model)


def embed_papers(client: Any, papers: Sequence[Paper], *, model: str | None = None) -> np.ndarray:
    """論文（タイトルとアブストラクト）を埋め込む"""
    model = model or config.GEMINI_EMBED_MODEL
    texts = [format_document(p.title, p.abstract, model) for p in papers]
    return embed_texts(client, texts, task_type="RETRIEVAL_DOCUMENT", model=model)
