"""embedder の単体テスト（Gemini API は呼ばず、偽のクライアントを使う）"""
from types import SimpleNamespace

import numpy as np
import pytest

from paperbot.collect.embedder import (
    embed_aspects,
    embed_papers,
    embed_texts,
    format_document,
    format_query,
    normalize_rows,
)
from paperbot.common.models import Paper

V2 = "gemini-embedding-2"
V1 = "gemini-embedding-001"
DIM = 4


class FakeClient:
    """embed_content の呼び出しを記録し、テキストの長さから決まるベクトルを返す"""

    def __init__(self, dim=DIM, drop_one=False):
        self.calls = []
        self.dim = dim
        self.drop_one = drop_one
        self.models = SimpleNamespace(embed_content=self._embed_content)

    def _embed_content(self, *, model, contents, config):
        texts = [c.parts[0].text for c in contents]
        self.calls.append({"model": model, "texts": texts, "config": config})
        embeddings = [
            SimpleNamespace(values=[float(len(t)), 1.0] + [0.0] * (self.dim - 2)) for t in texts
        ]
        if self.drop_one:
            embeddings = embeddings[:-1]
        return SimpleNamespace(embeddings=embeddings)


def _paper(title, abstract):
    return Paper(paper_id="arxiv:1", title=title, abstract=abstract, authors=[],
                 published_date="2024-01-01", venue=None, url="u", sources=["arxiv"])


# ===== 入力テキストの形式 =====

def test_format_for_gemini_embedding_2():
    assert format_query("melon quality", V2) == "task: search result | query: melon quality"
    assert format_document("T", "A", V2) == "title: T | text: A"
    assert format_document("", "A", V2) == "title: none | text: A"


def test_format_for_gemini_embedding_001():
    assert format_query("melon quality", V1) == "melon quality"
    assert format_document("T", "A", V1) == "T\nA"


# ===== embed_texts =====

def test_embed_texts_batches_and_normalizes():
    client = FakeClient()
    texts = ["a", "bb", "ccc", "dddd", "eeeee"]
    vectors = embed_texts(client, texts, task_type="RETRIEVAL_DOCUMENT", model=V2, dim=DIM, batch_size=2)

    assert [c["texts"] for c in client.calls] == [["a", "bb"], ["ccc", "dddd"], ["eeeee"]]
    assert vectors.shape == (5, DIM)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0)
    # gemini-embedding-2 には task_type を渡さない
    assert client.calls[0]["config"].task_type is None
    assert client.calls[0]["config"].output_dimensionality == DIM


def test_embed_texts_passes_task_type_for_001():
    client = FakeClient()
    embed_texts(client, ["a"], task_type="RETRIEVAL_QUERY", model=V1, dim=DIM)
    assert client.calls[0]["config"].task_type == "RETRIEVAL_QUERY"


def test_embed_texts_empty():
    client = FakeClient()
    vectors = embed_texts(client, [], task_type=None, model=V2, dim=DIM)
    assert vectors.shape == (0, DIM)
    assert client.calls == []


def test_embed_texts_count_mismatch_raises():
    """出力の件数が入力と違う（1本に集約された等）場合はエラーにする"""
    with pytest.raises(RuntimeError, match="件数"):
        embed_texts(FakeClient(drop_one=True), ["a", "b"], task_type=None, model=V2, dim=DIM)


def test_embed_texts_dimension_mismatch_raises():
    with pytest.raises(RuntimeError, match="次元数"):
        embed_texts(FakeClient(dim=6), ["a"], task_type=None, model=V2, dim=DIM)


def test_embed_aspects_and_papers_use_formats(monkeypatch):
    from paperbot.common import config
    monkeypatch.setattr(config, "EMBED_DIM", DIM)

    client = FakeClient()
    embed_aspects(client, ["fruit quality"], model=V2)
    embed_papers(client, [_paper("Melon", "We estimate sugar.")], model=V2)

    assert client.calls[0]["texts"] == ["task: search result | query: fruit quality"]
    assert client.calls[1]["texts"] == ["title: Melon | text: We estimate sugar."]


def test_normalize_rows_keeps_zero_rows():
    m = np.array([[3.0, 4.0], [0.0, 0.0]])
    result = normalize_rows(m)
    assert np.allclose(result[0], [0.6, 0.8])
    assert np.allclose(result[1], [0.0, 0.0])
