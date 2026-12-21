"""arXiv API から論文を検索する（docs/SPEC.md §3.1）

公式ドキュメント（2026-12-05 確認）:
- https://info.arxiv.org/help/api/user-manual.html
- https://info.arxiv.org/help/api/tou.html

利用条件: リクエストは「3秒に1回まで」「同時接続は1本まで」。
エラーは HTTP 200 のまま、タイトルが "Error" のエントリとして返る。
"""
from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import date

from paperbot.collect.normalizer import build_paper, make_paper_id, normalize_arxiv_id
from paperbot.collect.sources.http_util import Fetcher, http_get
from paperbot.common.dates import is_within
from paperbot.common.models import Paper

logger = logging.getLogger(__name__)

API_URL = "https://export.arxiv.org/api/query"
REQUEST_INTERVAL_SEC = 3.0

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
    "arxiv": "http://arxiv.org/schemas/atom",
}

# 前回リクエストした時刻（time.monotonic）。プロセス内で3秒間隔を守るために使う
_last_request_at: float | None = None


class ArxivApiError(RuntimeError):
    """arXiv API がエラーのエントリを返した場合の例外"""


def _arxiv_fetch(url: str, params) -> bytes:
    # リトライの待ち時間も3秒以上にする（3, 9, 27 秒）
    return http_get(url, params, backoff_base=REQUEST_INTERVAL_SEC)


def build_search_query(query: str, since: date, until: date) -> str:
    """profile.yaml の検索語を arXiv の search_query に変換する

    - 単語ごとに all:（タイトル・アブストラクトなど全項目）で検索し、AND でつなぐ
    - ハイフンを含む語（non-destructive など）はフレーズとして検索する
    - 投稿日（submittedDate、GMT）で期間を絞る
    例: "melon segmentation" →
        (all:melon AND all:segmentation) AND submittedDate:[202112050000 TO 202612052359]
    """
    terms: list[str] = []
    for token in query.split():
        word = re.sub(r"[^A-Za-z0-9\-]", "", token).strip("-")
        if not word:
            continue
        if "-" in word:
            terms.append(f'all:"{word.replace("-", " ")}"')
        else:
            terms.append(f"all:{word}")
    if not terms:
        raise ValueError(f"検索語に使える単語がありません: {query!r}")

    date_range = f"submittedDate:[{since:%Y%m%d}0000 TO {until:%Y%m%d}2359]"
    return f"({' AND '.join(terms)}) AND {date_range}"


def parse_feed(xml_bytes: bytes) -> list[Paper]:
    """Atom 形式のレスポンスを Paper のリストに変換する"""
    root = ET.fromstring(xml_bytes)
    papers: list[Paper] = []

    for entry in root.findall("atom:entry", NS):
        entry_id = _text(entry, "atom:id")
        if "/api/errors" in entry_id or _text(entry, "atom:title") == "Error":
            raise ArxivApiError(_text(entry, "atom:summary") or "arXiv API がエラーを返しました")

        try:
            papers.append(_parse_entry(entry, entry_id))
        except (ValueError, KeyError) as e:
            # 1件の形式が崩れていても、残りは処理する
            logger.warning("arXiv のエントリを読み飛ばしました: %s (%s)", entry_id, e)

    return papers


def _parse_entry(entry: ET.Element, entry_id: str) -> Paper:
    arxiv_id = normalize_arxiv_id(entry_id)
    if not arxiv_id:
        raise ValueError("arXiv ID がありません")
    doi = _text(entry, "arxiv:doi") or None
    published = _text(entry, "atom:published")[:10]  # 2024-01-02T18:59:59Z → 2024-01-02
    if len(published) != 10:
        raise ValueError(f"公開日が読めません: {published!r}")

    authors = [
        _text(author, "atom:name")
        for author in entry.findall("atom:author", NS)
    ]
    journal_ref = _text(entry, "arxiv:journal_ref")

    return build_paper(
        # 論文誌の DOI が付いていればそちらを主キーにする（SPEC §3.3）
        paper_id=make_paper_id(doi=doi, arxiv_id=arxiv_id),
        title=_text(entry, "atom:title"),
        abstract=_text(entry, "atom:summary"),
        authors=authors,
        published_date=published,
        venue=journal_ref or "arXiv",
        url=f"https://arxiv.org/abs/{arxiv_id}",
        source="arxiv",
    )


def _text(element: ET.Element, path: str) -> str:
    found = element.find(path, NS)
    return (found.text or "").strip() if found is not None else ""


def search(
    query: str,
    since: date,
    until: date,
    max_results: int,
    *,
    fetch: Fetcher = _arxiv_fetch,
    sleep=time.sleep,
    monotonic=time.monotonic,
) -> list[Paper]:
    """1つの検索語で arXiv を検索し、期間内でアブストラクトのある論文を返す"""
    params = {
        "search_query": build_search_query(query, since, until),
        "start": 0,
        "max_results": max_results,
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    body = _request(params, fetch=fetch, sleep=sleep, monotonic=monotonic)
    papers = parse_feed(body)
    # 念のためコード側でも期間とアブストラクトを確認する
    return [p for p in papers if p.abstract and is_within(p.published_date, since, until)]


def fetch_by_ids(
    arxiv_ids: list[str],
    *,
    fetch: Fetcher = _arxiv_fetch,
    sleep=time.sleep,
    monotonic=time.monotonic,
) -> list[Paper]:
    """arXiv ID を指定して論文を取得する（評価スクリプト用。期間では絞らない）"""
    if not arxiv_ids:
        return []
    params = {
        "id_list": ",".join(normalize_arxiv_id(i) for i in arxiv_ids),
        "start": 0,
        "max_results": len(arxiv_ids),
    }
    body = _request(params, fetch=fetch, sleep=sleep, monotonic=monotonic)
    return parse_feed(body)


def _request(params: dict, *, fetch: Fetcher, sleep, monotonic) -> bytes:
    """直前のリクエストから3秒経っていなければ待ってから送る"""
    global _last_request_at
    if _last_request_at is not None:
        wait = REQUEST_INTERVAL_SEC - (monotonic() - _last_request_at)
        if wait > 0:
            sleep(wait)
    try:
        return fetch(API_URL, params)
    finally:
        _last_request_at = monotonic()
