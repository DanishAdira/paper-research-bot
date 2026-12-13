"""scorer の単体テスト"""
import numpy as np
import pytest

from paperbot.common.models import Paper
from paperbot.collect.scorer import score_distribution, score_matrix, score_papers

ASPECT_IDS = ["fruit", "iot"]
# 観点ベクトル（正規化済み）: fruit = x軸方向、iot = y軸方向
ASPECTS = np.array([[1.0, 0.0], [0.0, 1.0]])


def _paper(pid):
    return Paper(paper_id=pid, title=pid, abstract="a", authors=[],
                 published_date="2024-01-01", venue=None, url="u", sources=["arxiv"])


def test_score_matrix_takes_max_over_aspects():
    s = np.sqrt(0.5)
    papers = np.array([
        [1.0, 0.0],     # fruit と完全一致
        [0.6, 0.8],     # iot の方が近い
        [s, s],         # 同点 → 先の観点（fruit）
    ])
    result = score_matrix(papers, ASPECTS, ASPECT_IDS)
    assert result[0] == (pytest.approx(1.0), "fruit")
    assert result[1] == (pytest.approx(0.8), "iot")
    assert result[2] == (pytest.approx(s), "fruit")


def test_score_matrix_empty_papers():
    assert score_matrix(np.zeros((0, 2)), ASPECTS, ASPECT_IDS) == []


@pytest.mark.parametrize(
    "papers, aspects, ids",
    [
        (np.zeros((1, 3)), ASPECTS, ASPECT_IDS),      # 次元数が違う
        (np.zeros((1, 2)), ASPECTS, ["fruit"]),       # 観点の数と ID の数が違う
        (np.zeros((1, 2)), np.zeros((0, 2)), []),     # 観点がない
    ],
)
def test_score_matrix_invalid_inputs(papers, aspects, ids):
    with pytest.raises(ValueError):
        score_matrix(papers, aspects, ids)


def test_score_papers_sorted_desc():
    papers = [_paper("low"), _paper("high"), _paper("mid")]
    vectors = np.array([[0.1, 0.0], [0.9, 0.0], [0.0, 0.5]])
    result = score_papers(papers, vectors, ASPECTS, ASPECT_IDS)
    assert [r.paper.paper_id for r in result] == ["high", "mid", "low"]
    assert result[0].best_aspect == "fruit"
    assert result[1].best_aspect == "iot"


def test_score_papers_count_mismatch():
    with pytest.raises(ValueError):
        score_papers([_paper("a")], np.zeros((2, 2)), ASPECTS, ASPECT_IDS)


def test_score_distribution():
    d = score_distribution([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0])
    assert d["count"] == 10
    assert d["min"] == pytest.approx(0.1)
    assert d["median"] == pytest.approx(0.55)
    assert d["p90"] == pytest.approx(0.91)
    assert d["max"] == pytest.approx(1.0)
    assert score_distribution([]) == {}
