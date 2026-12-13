"""openalex_client の単体テスト（API は呼ばず、サンプルのレスポンスを使う）"""
import json
from datetime import date

import pytest

from paperbot.collect.sources import openalex_client
from paperbot.collect.sources.openalex_client import build_params, parse_work, reconstruct_abstract

SINCE = date(2021, 12, 5)
UNTIL = date(2026, 12, 5)


def _work(**overrides):
    work = {
        "id": "https://openalex.org/W100",
        "doi": "https://doi.org/10.1016/J.COMPAG.2024.5",
        "display_name": "Melon <i>quality</i> estimation",
        "publication_date": "2024-05-12",
        "language": "en",
        "is_retracted": False,
        "type": "article",
        "abstract_inverted_index": {"We": [0], "estimate": [1], "melon": [2], "quality.": [3]},
        "authorships": [
            {"author": {"display_name": "Taro Yamada"}},
            {"author": {"display_name": "Hanako Sato"}},
        ],
        "primary_location": {
            "landing_page_url": "https://www.sciencedirect.com/x",
            "source": {"display_name": "Computers and Electronics in Agriculture"},
        },
        "locations": [],
    }
    work.update(overrides)
    return work


@pytest.fixture(autouse=True)
def reset_rate_limit_state(monkeypatch):
    monkeypatch.setattr(openalex_client, "_last_request_at", None)


# ===== reconstruct_abstract =====

def test_reconstruct_abstract_orders_by_position():
    index = {"learning": [1, 3], "Deep": [0], "for": [2]}
    assert reconstruct_abstract(index) == "Deep learning for learning"


def test_reconstruct_abstract_skips_missing_positions():
    assert reconstruct_abstract({"a": [0], "c": [5]}) == "a c"


@pytest.mark.parametrize("value", [None, {}])
def test_reconstruct_abstract_empty(value):
    assert reconstruct_abstract(value) == ""


# ===== build_params =====

def test_build_params():
    params = build_params("melon segmentation", SINCE, UNTIL, per_page=50)
    assert params["search.title_and_abstract"] == "melon segmentation"
    assert params["per_page"] == 50
    assert params["page"] == 1
    filters = params["filter"].split(",")
    assert "from_publication_date:2021-12-05" in filters
    assert "to_publication_date:2026-12-05" in filters
    assert "language:en" in filters
    assert "has_abstract:true" in filters
    assert "is_retracted:false" in filters
    assert "abstract_inverted_index" in params["select"].split(",")


# ===== parse_work =====

def test_parse_work_with_journal_doi():
    p = parse_work(_work())
    assert p.paper_id == "doi:10.1016/j.compag.2024.5"
    assert p.title == "Melon quality estimation"
    assert p.abstract == "We estimate melon quality."
    assert p.authors == ["Taro Yamada", "Hanako Sato"]
    assert p.published_date == "2024-05-12"
    assert p.venue == "Computers and Electronics in Agriculture"
    assert p.url == "https://doi.org/10.1016/j.compag.2024.5"
    assert p.sources == ["openalex"]


def test_parse_work_with_arxiv_doi():
    p = parse_work(_work(doi="https://doi.org/10.48550/arxiv.2401.01234"))
    assert p.paper_id == "arxiv:2401.01234"
    assert p.url == "https://arxiv.org/abs/2401.01234"


def test_parse_work_without_doi_uses_arxiv_location():
    work = _work(doi=None, locations=[{"landing_page_url": "http://arxiv.org/abs/2402.05678v3"}])
    assert parse_work(work).paper_id == "arxiv:2402.05678"


def test_parse_work_without_doi_or_arxiv_uses_openalex_id():
    p = parse_work(_work(doi=None))
    assert p.paper_id == "openalex:W100"
    assert p.url == "https://www.sciencedirect.com/x"


@pytest.mark.parametrize(
    "overrides",
    [
        {"language": "ja"},
        {"is_retracted": True},
        {"abstract_inverted_index": None},
        {"publication_date": None},
    ],
)
def test_parse_work_excluded(overrides):
    assert parse_work(_work(**overrides)) is None


def test_parse_work_tolerates_missing_nested_fields():
    p = parse_work(_work(primary_location=None, authorships=[{"author": None}]))
    assert p.venue is None
    assert p.authors == []


# ===== get_work =====

def test_get_work_builds_url_for_doi():
    calls = []

    def fake_fetch(url, params):
        calls.append((url, params))
        return json.dumps(_work()).encode()

    work = openalex_client.get_work("doi:10.1007/s11694-023-02092-3", fetch=fake_fetch)
    url, params = calls[0]
    # DOI の / と : はエスケープせずにパスに入れる
    assert url == "https://api.openalex.org/works/doi:10.1007/s11694-023-02092-3"
    assert "abstract_inverted_index" in params["select"]
    assert work["id"] == "https://openalex.org/W100"


# ===== search =====

def test_search_paginates_and_limits(monkeypatch):
    pages = {
        1: [_work(id=f"https://openalex.org/W{i}", doi=None, display_name=f"T{i}") for i in range(3)],
        2: [_work(id=f"https://openalex.org/W{i}", doi=None, display_name=f"T{i}") for i in range(3, 5)],
    }
    calls = []

    def fake_fetch(url, params):
        calls.append(params)
        return json.dumps({"results": pages.get(params["page"], [])}).encode()

    # 1ページ3件に制限して、2ページ目まで取りに行くことを確認する
    monkeypatch.setattr(openalex_client, "PER_PAGE_MAX", 3)
    papers = openalex_client.search("melon", SINCE, UNTIL, 5, fetch=fake_fetch, sleep=lambda s: None)

    assert [p.paper_id for p in papers] == [f"openalex:W{i}" for i in range(5)]
    assert [c["page"] for c in calls] == [1, 2]


def test_search_drops_out_of_range_dates():
    body = json.dumps({"results": [_work(publication_date="2019-01-01")]}).encode()
    papers = openalex_client.search("melon", SINCE, UNTIL, 50, fetch=lambda u, p: body, sleep=lambda s: None)
    assert papers == []
