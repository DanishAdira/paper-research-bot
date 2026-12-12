"""scripts/evaluate_profile.py の純粋関数の単体テスト"""
from pathlib import Path

import pytest
import yaml

from evaluate_profile import mean, pairwise_accuracy, parse_labeled, skip_reason, suggest_threshold

ROOT = Path(__file__).resolve().parents[2]


# ===== parse_labeled =====

def test_parse_labeled_normalizes_ids():
    items = parse_labeled({"papers": [
        {"id": "doi:10.1016/J.X", "label": 1, "title": "T"},
        {"id": "arXiv:2206.13783v2", "label": 1},  # 大文字・バージョン付きも受け付ける
        {"id": "openalex:https://openalex.org/W123", "label": 0},
    ]})
    assert [it.key for it in items] == ["doi:10.1016/j.x", "arxiv:2206.13783", "openalex:W123"]
    assert [it.label for it in items] == [1, 1, 0]
    assert items[0].title == "T"


@pytest.mark.parametrize(
    "papers",
    [
        [{"id": "10.1016/x", "label": 1}],             # 種類がない
        [{"id": "pmid:123", "label": 1}],              # 未対応の種類
        [{"id": "doi:", "label": 1}],                  # 値が空
        [{"id": "doi:10.1/x", "label": 2}],            # ラベルが 0/1 以外
        [{"id": "doi:10.1/x", "label": True}],         # bool は不可
        [{"id": "doi:10.1/x", "label": 1}, {"id": "DOI:10.1/X", "label": 0}],  # 重複
    ],
)
def test_parse_labeled_invalid(papers):
    with pytest.raises(ValueError):
        parse_labeled({"papers": papers})


def test_parse_labeled_requires_papers_list():
    with pytest.raises(ValueError):
        parse_labeled({"items": []})


def test_repository_labeled_yaml_is_valid():
    """eval/labeled.yaml が YAML として読めて、形式が正しいこと"""
    with (ROOT / "eval" / "labeled.yaml").open(encoding="utf-8") as f:
        items = parse_labeled(yaml.safe_load(f))
    assert any(it.label == 1 for it in items)
    assert any(it.label == 0 for it in items)


# ===== 指標 =====

def test_pairwise_accuracy():
    assert pairwise_accuracy([0.9, 0.8], [0.7, 0.6]) == 1.0
    assert pairwise_accuracy([0.5], [0.7, 0.6]) == 0.0
    # 4ペア中: 0.9>0.7, 0.9>0.6, 0.65<0.7, 0.65>0.6 → 3/4
    assert pairwise_accuracy([0.9, 0.65], [0.7, 0.6]) == 0.75
    assert pairwise_accuracy([0.7], [0.7]) == 0.5  # 同点は 0.5
    assert pairwise_accuracy([], [0.5]) is None


def test_suggest_threshold_separable():
    th = suggest_threshold([0.85, 0.80], [0.70, 0.60])
    assert th["min_positive"] == 0.80
    assert th["max_negative"] == 0.70
    assert th["threshold"] == pytest.approx(0.75)
    assert th["separable"] is True


def test_suggest_threshold_overlapping():
    th = suggest_threshold([0.85, 0.65], [0.70, 0.60])
    assert th["threshold"] == pytest.approx(0.675)
    assert th["separable"] is False
    assert suggest_threshold([0.8], []) is None


@pytest.mark.parametrize(
    "work, expected",
    [
        ({"language": "ja"}, "英語ではない"),
        ({"language": "en", "is_retracted": True}, "撤回済み"),
        ({"language": "en", "abstract_inverted_index": None}, "アブストラクトがない"),
        ({"language": "en", "abstract_inverted_index": {"a": [0]}, "publication_date": None}, "公開日"),
    ],
)
def test_skip_reason(work, expected):
    assert expected in skip_reason(work)


def test_mean():
    assert mean([0.5, 0.7]) == pytest.approx(0.6)
