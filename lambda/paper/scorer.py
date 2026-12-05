"""コサイン類似度による関連スコアの計算（docs/SPEC.md §6, §15.2）

スコア = 各観点とのコサイン類似度の最大値。最大となった観点を best_aspect とする。
ベクトルは embedder で正規化済みなので、内積がそのままコサイン類似度になる。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from normalizer import Paper


@dataclass(frozen=True)
class ScoredPaper:
    paper: Paper
    score: float
    best_aspect: str


def score_matrix(
    paper_vectors: np.ndarray,
    aspect_vectors: np.ndarray,
    aspect_ids: Sequence[str],
) -> list[tuple[float, str]]:
    """論文ごとに (スコア, best_aspect) を返す

    paper_vectors: (論文数, 次元数)、aspect_vectors: (観点数, 次元数)。どちらも正規化済み
    """
    if aspect_vectors.shape[0] != len(aspect_ids) or len(aspect_ids) == 0:
        raise ValueError("観点のベクトル数と ID の数が一致しないか、観点がありません")
    if paper_vectors.shape[0] == 0:
        return []
    if paper_vectors.shape[1] != aspect_vectors.shape[1]:
        raise ValueError("論文と観点のベクトルの次元数が一致しません")

    similarities = paper_vectors @ aspect_vectors.T  # (論文数, 観点数)
    best = similarities.argmax(axis=1)
    return [(float(similarities[i, j]), aspect_ids[j]) for i, j in enumerate(best)]


def score_papers(
    papers: Sequence[Paper],
    paper_vectors: np.ndarray,
    aspect_vectors: np.ndarray,
    aspect_ids: Sequence[str],
) -> list[ScoredPaper]:
    """論文にスコアを付け、スコアの高い順に並べて返す"""
    if len(papers) != paper_vectors.shape[0]:
        raise ValueError("論文の数とベクトルの数が一致しません")
    scores = score_matrix(paper_vectors, aspect_vectors, aspect_ids)
    scored = [ScoredPaper(p, s, a) for p, (s, a) in zip(papers, scores)]
    return sorted(scored, key=lambda x: x.score, reverse=True)


def score_distribution(scores: Sequence[float]) -> dict[str, float]:
    """スコアの最小・中央値・90パーセンタイル・最大（ログ出力用）"""
    if not scores:
        return {}
    arr = np.asarray(scores, dtype=np.float64)
    return {
        "count": float(len(arr)),
        "min": float(arr.min()),
        "median": float(np.median(arr)),
        "p90": float(np.percentile(arr, 90)),
        "max": float(arr.max()),
    }
