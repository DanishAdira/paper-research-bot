"""normalizer の単体テスト"""
from datetime import date

import pytest

from paperbot.collect.normalizer import (
    arxiv_id_from_doi,
    arxiv_id_from_url,
    build_paper,
    clean_text,
    deduplicate,
    make_paper_id,
    make_title_key,
    normalize_arxiv_id,
    normalize_doi,
)
from paperbot.common.dates import is_within, lookback_start
from paperbot.common.models import Paper


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2401.01234v2", "2401.01234"),
        ("2401.01234", "2401.01234"),
        ("http://arxiv.org/abs/2401.01234v3", "2401.01234"),
        ("https://arxiv.org/pdf/2401.01234v1.pdf", "2401.01234"),
        ("arXiv:2401.01234v1", "2401.01234"),
        ("http://arxiv.org/abs/hep-th/0101001v1", "hep-th/0101001"),
    ],
)
def test_normalize_arxiv_id(raw, expected):
    assert normalize_arxiv_id(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("https://doi.org/10.1016/J.COMPAG.2023.1", "10.1016/j.compag.2023.1"),
        ("http://dx.doi.org/10.1000/ABC", "10.1000/abc"),
        ("doi:10.1000/x", "10.1000/x"),
        ("10.1000/x", "10.1000/x"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_doi(raw, expected):
    assert normalize_doi(raw) == expected


def test_arxiv_id_from_doi():
    assert arxiv_id_from_doi("10.48550/arxiv.2401.01234") == "2401.01234"
    assert arxiv_id_from_doi("10.1016/j.compag.2023.1") is None
    assert arxiv_id_from_doi(None) is None


def test_arxiv_id_from_url():
    assert arxiv_id_from_url("https://arxiv.org/abs/2401.01234v2") == "2401.01234"
    assert arxiv_id_from_url("https://example.com/paper") is None
    assert arxiv_id_from_url(None) is None


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"doi": "https://doi.org/10.1016/J.X"}, "doi:10.1016/j.x"),
        # arXiv の DOI は arxiv: に正規化する
        ({"doi": "https://doi.org/10.48550/arXiv.2401.01234"}, "arxiv:2401.01234"),
        # DOI があれば arXiv ID より優先
        ({"doi": "10.1016/j.x", "arxiv_id": "2401.01234"}, "doi:10.1016/j.x"),
        ({"arxiv_id": "2401.01234v2"}, "arxiv:2401.01234"),
        ({"openalex_id": "https://openalex.org/W123"}, "openalex:W123"),
    ],
)
def test_make_paper_id(kwargs, expected):
    assert make_paper_id(**kwargs) == expected


def test_make_paper_id_without_any_id_raises():
    with pytest.raises(ValueError):
        make_paper_id()


def test_clean_text():
    assert clean_text("  Deep\n  learning <i>for</i> &amp; melon  ") == "Deep learning for & melon"
    assert clean_text(None) == ""


def test_make_title_key():
    assert make_title_key("Deep Learning for Melon: A Survey!") == "deeplearningformelonasurvey"
    assert make_title_key("ＣＯ２ Sensing") == "co2sensing"  # 全角は半角にしてから処理する


def test_build_paper_limits_authors_and_cleans():
    paper = build_paper(
        paper_id="arxiv:1",
        title=" A\n Title ",
        abstract=" text ",
        authors=[f"Author {i}" for i in range(15)] + [""],
        published_date="2024-01-02",
        venue="",
        url="https://arxiv.org/abs/1",
        source="arxiv",
    )
    assert paper.title == "A Title"
    assert len(paper.authors) == 10
    assert paper.venue is None
    assert paper.sources == ["arxiv"]
    assert paper.title_key == "atitle"


def test_lookback_start():
    assert lookback_start(date(2026, 12, 5), 5) == date(2021, 12, 5)
    # 2月29日 → 5年前に2月29日が無いので2月28日
    assert lookback_start(date(2024, 2, 29), 5) == date(2019, 2, 28)


def test_is_within():
    since, until = date(2021, 12, 5), date(2026, 12, 5)
    assert is_within("2021-12-05", since, until)
    assert is_within("2026-12-05", since, until)
    assert not is_within("2021-12-04", since, until)
    assert not is_within("2027-01-01", since, until)
    assert not is_within("2024", since, until)


def _paper(paper_id, title, source, abstract="abs", venue=None):
    return Paper(
        paper_id=paper_id, title=title, abstract=abstract, authors=["A"],
        published_date="2024-01-01", venue=venue, url="u", sources=[source],
        title_key=make_title_key(title),
    )


def test_deduplicate_by_paper_id_merges_sources():
    papers = [
        _paper("arxiv:1", "Title One", "arxiv", venue=None),
        _paper("arxiv:1", "Title One", "openalex", venue="arXiv (Cornell University)"),
    ]
    result = deduplicate(papers)
    assert len(result) == 1
    assert result[0].sources == ["arxiv", "openalex"]
    assert result[0].venue == "arXiv (Cornell University)"


def test_deduplicate_by_title_prefers_doi():
    papers = [
        _paper("arxiv:1", "Same Title", "arxiv"),
        _paper("doi:10.1/x", "Same title.", "openalex"),
    ]
    result = deduplicate(papers)
    assert len(result) == 1
    assert result[0].paper_id == "doi:10.1/x"
    assert result[0].sources == ["arxiv", "openalex"]


def test_deduplicate_keeps_different_papers_in_order():
    papers = [
        _paper("arxiv:1", "First", "arxiv"),
        _paper("arxiv:2", "Second", "arxiv"),
        _paper("arxiv:1", "First", "arxiv"),
    ]
    result = deduplicate(papers)
    assert [p.paper_id for p in result] == ["arxiv:1", "arxiv:2"]


def test_deduplicate_ignores_empty_title_key():
    papers = [
        _paper("doi:a", "日本語のタイトル", "openalex"),
        _paper("doi:b", "別の日本語タイトル", "openalex"),
    ]
    assert len(deduplicate(papers)) == 2


def test_deduplicate_fills_missing_abstract():
    papers = [
        _paper("doi:a", "T", "openalex", abstract=""),
        _paper("arxiv:9", "T", "arxiv", abstract="filled"),
    ]
    result = deduplicate(papers)
    assert result[0].paper_id == "doi:a"
    assert result[0].abstract == "filled"
