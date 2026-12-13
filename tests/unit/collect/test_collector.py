"""collector の単体テスト（検索と Gemini は偽物を使う）"""
from datetime import date
from types import SimpleNamespace

import pytest

from paperbot.common import config
from paperbot.collect.collector import collect, collect_and_score
from paperbot.collect.normalizer import build_paper
from paperbot.common.profile_loader import parse_profile

SINCE = date(2021, 12, 5)
UNTIL = date(2026, 12, 5)
DIM = 4

PROFILE = parse_profile({
    "version": 1,
    "aspects": [
        {"id": "melon", "label": "メロン", "text": "melon fruit quality", "queries": ["melon quality"]},
        {"id": "iot", "label": "IoT", "text": "greenhouse iot sensors", "queries": ["greenhouse iot"]},
    ],
})


def _paper(pid, title, source):
    return build_paper(paper_id=pid, title=title, abstract=f"About {title}.", authors=["A"],
                       published_date="2024-01-01", venue=None, url="u", source=source)


class FakeClient:
    """テキストに melon を含めば x軸、iot を含めば y軸、どちらもなければ z軸のベクトルを返す"""

    def __init__(self):
        self.texts = []
        self.models = SimpleNamespace(embed_content=self._embed_content)

    def _embed_content(self, *, model, contents, config):
        out = []
        for c in contents:
            t = c.parts[0].text.lower()
            self.texts.append(t)
            if "melon" in t:
                v = [1.0, 0.0, 0.0, 0.0]
            elif "iot" in t:
                v = [0.0, 1.0, 0.0, 0.0]
            else:
                v = [0.0, 0.0, 1.0, 0.0]
            out.append(SimpleNamespace(values=v))
        return SimpleNamespace(embeddings=out)


@pytest.fixture(autouse=True)
def embed_settings(monkeypatch):
    monkeypatch.setattr(config, "EMBED_DIM", DIM)
    monkeypatch.setattr(config, "GEMINI_EMBED_MODEL", "gemini-embedding-2")


def test_collect_continues_after_failure_and_deduplicates():
    def arxiv(query, since, until, max_results):
        if query == "bad":
            raise RuntimeError("boom")
        return [_paper("arxiv:1", "Melon Paper", "arxiv")]

    def openalex(query, since, until, max_results):
        return [_paper("arxiv:1", "Melon Paper", "openalex"), _paper("doi:x", "IoT Paper", "openalex")]

    result = collect(["good", "bad"], SINCE, UNTIL, 10, sources={"arxiv": arxiv, "openalex": openalex})

    assert result.raw_count == 5  # arxiv 1件 + openalex 2件 × 2検索語
    assert [p.paper_id for p in result.papers] == ["arxiv:1", "doi:x"]
    assert result.papers[0].sources == ["arxiv", "openalex"]
    assert result.counts[("arxiv", "good")] == 1
    assert ("arxiv", "bad") not in result.counts
    assert len(result.failures) == 1
    assert result.failures[0].source == "arxiv"
    assert "boom" in result.failures[0].error


def test_collect_passes_arguments():
    calls = []

    def src(query, since, until, max_results):
        calls.append((query, since, until, max_results))
        return []

    collect(["q1"], SINCE, UNTIL, 7, sources={"x": src})
    assert calls == [("q1", SINCE, UNTIL, 7)]


def test_collect_and_score_ranks_papers():
    def src(query, since, until, max_results):
        return [_paper("a", "Unrelated topic", "arxiv"),
                _paper("b", "Melon sugar", "arxiv"),
                _paper("c", "IoT network", "arxiv")]

    client = FakeClient()
    result = collect_and_score(PROFILE, SINCE, UNTIL, 10, client=client, sources={"arxiv": src})

    assert result.new_count == 3
    assert [s.paper.paper_id for s in result.scored[:2]] in (["b", "c"], ["c", "b"])
    by_id = {s.paper.paper_id: s for s in result.scored}
    assert by_id["b"].best_aspect == "melon"
    assert by_id["b"].score == pytest.approx(1.0)
    assert by_id["c"].best_aspect == "iot"
    assert by_id["a"].score == pytest.approx(0.0)
    assert result.distribution["count"] == 3
    # 観点はクエリ用、論文は文書用の形式で送られる
    assert "task: search result | query: melon fruit quality" in client.texts
    assert "title: melon sugar | text: about melon sugar." in client.texts


def test_collect_and_score_applies_filter_new():
    def src(query, since, until, max_results):
        return [_paper("old", "Melon old", "arxiv"), _paper("new", "Melon new", "arxiv")]

    result = collect_and_score(
        PROFILE, SINCE, UNTIL, 10, client=FakeClient(), sources={"arxiv": src},
        filter_new=lambda papers: [p for p in papers if p.paper_id != "old"],
    )
    assert result.collected.raw_count == 4  # 2件 × 検索語2つ（重複排除前）
    assert result.new_count == 1
    assert [s.paper.paper_id for s in result.scored] == ["new"]


def test_collect_and_score_with_no_papers_skips_embedding():
    client = FakeClient()
    result = collect_and_score(PROFILE, SINCE, UNTIL, 10, client=client, sources={"x": lambda *a: []})
    assert result.scored == []
    assert result.new_count == 0
    assert client.texts == []  # 埋め込みAPIを呼ばない
