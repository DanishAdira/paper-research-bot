"""収集〜スコアリングの流れ（docs/SPEC.md §2 collect, §13）

Lambda の collect モード（paperbot.collect.pipeline）と、ローカルの scripts/preview_collect.py の両方から使う。

流れ:
  1. 各検索語で arXiv / OpenAlex を検索（1つの失敗で全体を止めない）
  2. 重複排除
  3. （Lambda のみ）DynamoDB に登録済みの論文を除く ← filter_new で差し込む
  4. 観点と論文を埋め込み、スコアを計算
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Protocol, Sequence

from paperbot.collect.embedder import embed_aspects, embed_papers
from paperbot.collect.normalizer import deduplicate
from paperbot.collect.scorer import score_distribution, score_papers
from paperbot.collect.sources import arxiv_client, openalex_client
from paperbot.common.models import Paper, ScoredPaper
from paperbot.common.profile_loader import Profile

logger = logging.getLogger(__name__)


class SearchFn(Protocol):
    def __call__(self, query: str, since: date, until: date, max_results: int) -> list[Paper]: ...


# 取得元の名前 → 検索関数
DEFAULT_SOURCES: dict[str, SearchFn] = {
    "arxiv": arxiv_client.search,
    "openalex": openalex_client.search,
}


@dataclass
class QueryFailure:
    source: str
    query: str
    error: str


@dataclass
class CollectResult:
    """検索と重複排除の結果"""

    papers: list[Paper]  # 重複排除後
    raw_count: int  # 重複排除前の件数
    counts: dict[tuple[str, str], int] = field(default_factory=dict)  # (取得元, 検索語) → 件数
    failures: list[QueryFailure] = field(default_factory=list)


@dataclass
class ScoreResult:
    """収集〜スコアリング全体の結果"""

    collected: CollectResult
    new_count: int  # 登録済みを除いた後の件数（スコアを付けた件数）
    scored: list[ScoredPaper]  # スコアの高い順
    distribution: dict[str, float]


def collect(
    queries: Sequence[str],
    since: date,
    until: date,
    max_results: int,
    *,
    sources: dict[str, SearchFn] | None = None,
) -> CollectResult:
    """全検索語 × 全取得元で検索し、重複排除した結果を返す

    1つの検索語・取得元が失敗しても、ログに残して残りを続ける（SPEC §13）。
    """
    sources = sources if sources is not None else DEFAULT_SOURCES
    all_papers: list[Paper] = []
    counts: dict[tuple[str, str], int] = {}
    failures: list[QueryFailure] = []

    for source_name, search in sources.items():
        for query in queries:
            try:
                papers = search(query, since, until, max_results)
            except Exception as e:  # noqa: BLE001 1件の失敗で止めないため、すべて受け止める
                logger.warning("検索に失敗しました [%s] %r: %s: %s",
                               source_name, query, type(e).__name__, e)
                failures.append(QueryFailure(source_name, query, f"{type(e).__name__}: {e}"))
                continue
            counts[(source_name, query)] = len(papers)
            all_papers.extend(papers)
            logger.info("[%s] %r: %d 件", source_name, query, len(papers))

    merged = deduplicate(all_papers)
    logger.info("取得 %d 件 → 重複排除後 %d 件（失敗 %d 件）", len(all_papers), len(merged), len(failures))
    return CollectResult(papers=merged, raw_count=len(all_papers), counts=counts, failures=failures)


def collect_and_score(
    profile: Profile,
    since: date,
    until: date,
    max_results: int,
    *,
    client: Any,
    filter_new: Callable[[list[Paper]], list[Paper]] | None = None,
    sources: dict[str, SearchFn] | None = None,
    collected: CollectResult | None = None,
) -> ScoreResult:
    """収集してスコアを付ける

    filter_new: 登録済みの論文を除く関数（Lambda では DynamoDB を参照する。ローカルでは None）
    collected: 収集済みの結果を渡すと、検索を省略する（ローカルのキャッシュ用）
    """
    if collected is None:
        collected = collect(profile.all_queries(), since, until, max_results, sources=sources)

    papers = filter_new(collected.papers) if filter_new else list(collected.papers)
    logger.info("スコア計算の対象: %d 件", len(papers))

    if not papers:
        return ScoreResult(collected=collected, new_count=0, scored=[], distribution={})

    aspect_ids = [a.id for a in profile.aspects]
    aspect_vectors = embed_aspects(client, [a.text for a in profile.aspects])
    paper_vectors = embed_papers(client, papers)
    scored = score_papers(papers, paper_vectors, aspect_vectors, aspect_ids)
    distribution = score_distribution([s.score for s in scored])

    log_summary(scored, distribution)
    return ScoreResult(collected=collected, new_count=len(papers), scored=scored, distribution=distribution)


def log_summary(scored: Sequence[ScoredPaper], distribution: dict[str, float], top_n: int = 10) -> None:
    """スコアの分布と上位のタイトルをログに出す（アブストラクトは出さない）"""
    if distribution:
        logger.info(
            "スコア分布: 件数=%d 最小=%.3f 中央値=%.3f 90%%点=%.3f 最大=%.3f",
            int(distribution["count"]), distribution["min"], distribution["median"],
            distribution["p90"], distribution["max"],
        )
    for i, s in enumerate(scored[:top_n], 1):
        logger.info("上位%2d: %.3f [%s] %s", i, s.score, s.best_aspect, s.paper.title[:100])
