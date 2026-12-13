"""OpenAlex API から論文を検索する（docs/SPEC.md §3.2）

公式ドキュメント（2026-12-05 確認。docs.openalex.org は help.openalex.org に移転）:
- https://help.openalex.org/api/authentication/   認証・料金・レート制限
- https://help.openalex.org/api/searching/        検索
- https://help.openalex.org/api/filtering/        フィルタ
- https://help.openalex.org/data/works/attributes/ Work オブジェクト

確認した要点:
- mailto（polite pool）は 2026年2月に廃止され、無視される。APIキーは任意
- キーなしでも 1日 $0.10 分使える。検索は1回 $0.001 なので、1日100回まで
  （週1回の収集で検索語が数十個なら足りる）
- キーなしのレート制限は 10リクエスト/秒
- アブストラクトは単語→出現位置の辞書（abstract_inverted_index）で返る
"""
from __future__ import annotations

import json
import logging
import time
import urllib.parse
from datetime import date
from typing import Any

from paperbot.collect.normalizer import (
    arxiv_id_from_url,
    build_paper,
    make_paper_id,
    normalize_doi,
)
from paperbot.collect.sources.http_util import Fetcher, http_get
from paperbot.common.dates import is_within
from paperbot.common.models import Paper

logger = logging.getLogger(__name__)

API_URL = "https://api.openalex.org/works"
PER_PAGE_MAX = 100
# キーなしの上限（10リクエスト/秒）に余裕を持たせる
REQUEST_INTERVAL_SEC = 0.2

# 収集対象の種類（データセットや目次などを除く）
WORK_TYPES = ("article", "preprint", "review")

# 必要な項目だけを返してもらう（select は最上位の項目のみ指定できる）
SELECT_FIELDS = (
    "id",
    "doi",
    "display_name",
    "publication_date",
    "language",
    "is_retracted",
    "type",
    "abstract_inverted_index",
    "authorships",
    "primary_location",
    "locations",
)

_last_request_at: float | None = None


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """abstract_inverted_index（単語→出現位置のリスト）からアブストラクトの文章を復元する

    例: {"Deep": [0], "learning": [1, 3], "for": [2]} → "Deep learning for learning"
    抜けている位置は詰める。
    """
    if not inverted_index:
        return ""
    positions: dict[int, str] = {}
    for word, indexes in inverted_index.items():
        for i in indexes or []:
            if isinstance(i, int) and i >= 0:
                positions[i] = word
    return " ".join(positions[i] for i in sorted(positions))


def build_params(query: str, since: date, until: date, per_page: int, page: int = 1) -> dict[str, str | int]:
    """検索のパラメータを組み立てる"""
    filters = [
        f"from_publication_date:{since.isoformat()}",
        f"to_publication_date:{until.isoformat()}",
        "language:en",
        "has_abstract:true",
        "is_retracted:false",
        f"type:{'|'.join(WORK_TYPES)}",
    ]
    return {
        # タイトルとアブストラクトを対象に検索する。単語は AND で扱われる
        "search.title_and_abstract": query,
        "filter": ",".join(filters),
        "select": ",".join(SELECT_FIELDS),
        "per_page": per_page,
        "page": page,
    }


def parse_work(work: dict[str, Any]) -> Paper | None:
    """Work オブジェクトを Paper に変換する。対象外（英語以外・撤回・アブストラクトなし）なら None"""
    if work.get("language") != "en" or work.get("is_retracted"):
        return None
    abstract = reconstruct_abstract(work.get("abstract_inverted_index"))
    if not abstract:
        return None
    published = work.get("publication_date") or ""
    if len(published) != 10:
        return None

    doi = normalize_doi(work.get("doi"))
    arxiv_id = None if doi else _find_arxiv_id(work)
    paper_id = make_paper_id(doi=doi, arxiv_id=arxiv_id, openalex_id=work.get("id"))

    primary = work.get("primary_location") or {}
    source = primary.get("source") or {}

    authors = [
        ((a.get("author") or {}).get("display_name") or "")
        for a in (work.get("authorships") or [])
    ]

    return build_paper(
        paper_id=paper_id,
        title=work.get("display_name"),
        abstract=abstract,
        authors=authors,
        published_date=published,
        venue=source.get("display_name"),
        url=_paper_url(paper_id, primary, work.get("id")),
        source="openalex",
    )


def _find_arxiv_id(work: dict[str, Any]) -> str | None:
    """DOI が無い論文について、掲載場所の URL から arXiv ID を探す"""
    for loc in work.get("locations") or []:
        for key in ("landing_page_url", "pdf_url"):
            aid = arxiv_id_from_url(loc.get(key))
            if aid:
                return aid
    return None


def _paper_url(paper_id: str, primary_location: dict[str, Any], openalex_id: str | None) -> str:
    kind, value = paper_id.split(":", 1)
    if kind == "arxiv":
        return f"https://arxiv.org/abs/{value}"
    if kind == "doi":
        return f"https://doi.org/{value}"
    return primary_location.get("landing_page_url") or openalex_id or ""


def get_work(identifier: str, *, fetch: Fetcher = http_get) -> dict[str, Any]:
    """1件の Work を取得する（評価スクリプト用。単一取得は無料）

    identifier: "doi:10.xxxx/yyyy" または "W123..."。見つからなければ HttpError（status=404）
    """
    url = f"{API_URL}/{urllib.parse.quote(identifier, safe=':/')}"
    return json.loads(fetch(url, {"select": ",".join(SELECT_FIELDS)}))


def search(
    query: str,
    since: date,
    until: date,
    max_results: int,
    *,
    fetch: Fetcher = http_get,
    sleep=time.sleep,
    monotonic=time.monotonic,
) -> list[Paper]:
    """1つの検索語で OpenAlex を検索し、対象の論文を最大 max_results 件返す（関連度順）"""
    global _last_request_at
    papers: list[Paper] = []
    per_page = max(1, min(max_results, PER_PAGE_MAX))
    page = 1
    fetched = 0

    while fetched < max_results:
        if _last_request_at is not None:
            wait = REQUEST_INTERVAL_SEC - (monotonic() - _last_request_at)
            if wait > 0:
                sleep(wait)
        try:
            body = fetch(API_URL, build_params(query, since, until, per_page, page))
        finally:
            _last_request_at = monotonic()

        results = json.loads(body).get("results") or []
        for work in results[: max_results - fetched]:
            try:
                paper = parse_work(work)
            except (ValueError, TypeError, AttributeError) as e:
                logger.warning("OpenAlex の論文を読み飛ばしました: %s (%s)", work.get("id"), e)
                continue
            if paper and is_within(paper.published_date, since, until):
                papers.append(paper)
        fetched += len(results)

        if len(results) < per_page:
            break  # 最後のページ
        page += 1

    return papers
