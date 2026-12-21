"""arxiv_client の単体テスト（API は呼ばず、サンプルのレスポンスを使う）"""
from datetime import date
from urllib.parse import urlencode

import pytest

from paperbot.collect.sources import arxiv_client
from paperbot.collect.sources.arxiv_client import ArxivApiError, build_search_query, parse_feed

SINCE = date(2021, 12, 5)
UNTIL = date(2026, 12, 5)

FEED = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <title>ArXiv Query</title>
  <opensearch:totalResults>2</opensearch:totalResults>
  <entry>
    <id>http://arxiv.org/abs/2401.01234v2</id>
    <published>2024-01-02T18:59:59Z</published>
    <updated>2024-02-01T00:00:00Z</updated>
    <title>Melon Sugar Content
      Estimation from Images</title>
    <summary>  We estimate
      sugar content.  </summary>
    <author><name>Taro Yamada</name></author>
    <author><name>Hanako Sato</name></author>
    <arxiv:primary_category term="cs.CV" scheme="http://arxiv.org/schemas/atom"/>
    <link href="http://arxiv.org/abs/2401.01234v2" rel="alternate" type="text/html"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2301.00001v1</id>
    <published>2023-01-01T00:00:00Z</published>
    <title>Published Paper</title>
    <summary>Abstract.</summary>
    <author><name>A B</name></author>
    <arxiv:doi>10.1016/J.COMPAG.2023.1</arxiv:doi>
    <arxiv:journal_ref>Computers and Electronics in Agriculture 1 (2023)</arxiv:journal_ref>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/1901.00001v1</id>
    <published>2019-01-01T00:00:00Z</published>
    <title>Too Old</title>
    <summary>Old.</summary>
  </entry>
</feed>
"""

ERROR_FEED = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/api/errors#incorrect_id_format_for_1234.12345</id>
    <title>Error</title>
    <summary>incorrect id format for 1234.12345</summary>
  </entry>
</feed>
"""


@pytest.fixture(autouse=True)
def reset_rate_limit_state(monkeypatch):
    monkeypatch.setattr(arxiv_client, "_last_request_at", None)


def test_build_search_query():
    q = build_search_query("melon segmentation", SINCE, UNTIL)
    assert q == "(all:melon AND all:segmentation) AND submittedDate:[202112050000 TO 202612052359]"


def test_build_search_query_hyphen_becomes_phrase():
    q = build_search_query("physics-informed neural network", SINCE, UNTIL)
    assert q.startswith('(all:"physics informed" AND all:neural AND all:network)')


def test_build_search_query_empty_raises():
    with pytest.raises(ValueError):
        build_search_query("!!!", SINCE, UNTIL)


def test_parse_feed():
    papers = parse_feed(FEED)
    assert len(papers) == 3

    p = papers[0]
    assert p.paper_id == "arxiv:2401.01234"
    assert p.title == "Melon Sugar Content Estimation from Images"
    assert p.abstract == "We estimate sugar content."
    assert p.authors == ["Taro Yamada", "Hanako Sato"]
    assert p.published_date == "2024-01-02"
    assert p.venue == "arXiv"
    assert p.url == "https://arxiv.org/abs/2401.01234"
    assert p.sources == ["arxiv"]

    # 論文誌の DOI があれば doi: を主キーにする
    q = papers[1]
    assert q.paper_id == "doi:10.1016/j.compag.2023.1"
    assert q.venue == "Computers and Electronics in Agriculture 1 (2023)"
    assert q.url == "https://arxiv.org/abs/2301.00001"


def test_parse_feed_error_entry_raises():
    with pytest.raises(ArxivApiError, match="incorrect id format"):
        parse_feed(ERROR_FEED)


def test_search_filters_by_date_and_sends_params():
    calls = []

    def fake_fetch(url, params):
        calls.append((url, params))
        return FEED

    papers = arxiv_client.search("melon sugar", SINCE, UNTIL, 50, fetch=fake_fetch, sleep=lambda s: None)

    # 2019年の論文は期間外なので除かれる
    assert [p.paper_id for p in papers] == ["arxiv:2401.01234", "doi:10.1016/j.compag.2023.1"]
    url, params = calls[0]
    assert url == "https://export.arxiv.org/api/query"
    assert params["max_results"] == 50
    assert params["sortBy"] == "relevance"
    assert "submittedDate:[202112050000 TO 202612052359]" in params["search_query"]
    # URL エンコードできること
    assert "search_query=" in urlencode(params)


def test_fetch_by_ids_sends_id_list():
    calls = []

    def fake_fetch(url, params):
        calls.append(params)
        return FEED

    papers = arxiv_client.fetch_by_ids(["2401.01234v2", "arXiv:2301.00001"], fetch=fake_fetch)
    assert calls[0]["id_list"] == "2401.01234,2301.00001"
    assert calls[0]["max_results"] == 2
    assert "search_query" not in calls[0]
    # 評価用なので期間では絞らない（2019年の論文も返る）
    assert len(papers) == 3


def test_fetch_by_ids_empty():
    assert arxiv_client.fetch_by_ids([], fetch=lambda u, p: pytest.fail("呼ばれないはず")) == []


def test_search_waits_3_seconds_between_requests():
    slept = []
    clock = iter([100.0, 101.0, 101.0])  # 1回目の後 → 2回目の前 → 2回目の後

    def fake_fetch(url, params):
        return FEED

    kwargs = dict(fetch=fake_fetch, sleep=slept.append, monotonic=lambda: next(clock))
    arxiv_client.search("melon", SINCE, UNTIL, 10, **kwargs)
    arxiv_client.search("melon", SINCE, UNTIL, 10, **kwargs)

    # 前回から1秒しか経っていないので、残りの2秒を待つ
    assert slept == [pytest.approx(2.0)]
