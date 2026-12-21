"""selector の単体テスト"""
import random
from datetime import date

import pytest

from paperbot.digest.selector import aspect_order, format_stars, select, star_rating
from paperbot.common.storage import CandidateSummary

ASPECTS = ["a", "b", "c"]
# 1970-01-01 から 20430 日 → 20430 % 3 = 0 なので、この日の観点は "a"
DAY_A = date(2025, 12, 8)
SINCE = date(2020, 12, 9)


def _c(pid, score, aspect, published="2024-01-01"):
    return CandidateSummary(paper_id=pid, score=score, best_aspect=aspect, published_date=published)


def _select(candidates, today=DAY_A, **kwargs):
    params = dict(today=today, since=SINCE, min_score=0.0, top_k=10,
                  star_thresholds=(0.1, 0.3), rng=random.Random(0))
    params.update(kwargs)
    return select(candidates, ASPECTS, **params)


# ===== aspect_order =====

def test_aspect_order_rotates_daily():
    assert (DAY_A - date(1970, 1, 1)).days % 3 == 0
    assert aspect_order(ASPECTS, DAY_A) == ["a", "b", "c"]
    assert aspect_order(ASPECTS, date(2025, 12, 9)) == ["b", "c", "a"]
    assert aspect_order(ASPECTS, date(2025, 12, 10)) == ["c", "a", "b"]
    assert aspect_order(ASPECTS, date(2025, 12, 11)) == ["a", "b", "c"]
    assert aspect_order([], DAY_A) == []


# ===== ★ =====

@pytest.mark.parametrize(
    "fraction, expected",
    [(0.05, 3), (0.1, 3), (0.2, 2), (0.3, 2), (0.31, 1), (1.0, 1)],
)
def test_star_rating_default(fraction, expected):
    assert star_rating(fraction, (0.1, 0.3)) == expected


def test_star_rating_custom_thresholds():
    thresholds = (0.05, 0.2, 0.5)
    assert star_rating(0.04, thresholds) == 4
    assert star_rating(0.15, thresholds) == 3
    assert star_rating(0.5, thresholds) == 2
    assert star_rating(0.6, thresholds) == 1


def test_format_stars():
    assert format_stars(2, 3) == "★★☆"
    assert format_stars(4, 4) == "★★★★"


# ===== select =====

def test_select_uses_todays_aspect_and_top_k():
    candidates = [_c(f"a{i}", 0.9 - i * 0.01, "a") for i in range(30)] + [_c("b0", 0.99, "b")]
    picked = {_select(candidates, rng=random.Random(seed)).candidate.paper_id for seed in range(50)}
    # 今日の観点 a の上位10件からだけ選ばれる（全体1位の b0 は選ばれない）
    assert picked <= {f"a{i}" for i in range(10)}
    assert len(picked) > 1  # ランダムに選ばれている


def test_select_rank_and_stars():
    candidates = [_c(f"a{i}", 0.9 - i * 0.01, "a") for i in range(30)]
    sel = _select(candidates, top_k=1)  # top_k=1 なら必ず1位
    assert sel.candidate.paper_id == "a0"
    assert (sel.rank, sel.aspect_count) == (1, 30)
    assert (sel.overall_rank, sel.overall_count) == (1, 30)
    assert sel.top_fraction == pytest.approx(1 / 30)
    assert sel.stars == 3
    assert sel.stars_text == "★★★"
    assert sel.aspect_id == sel.scheduled_aspect_id == "a"


def test_select_stars_use_overall_rank():
    # 観点 a では1位でも、全体では他の観点の候補より低い → ★は全体の順位で決まる
    candidates = (
        [_c("a0", 0.80, "a")]
        + [_c(f"b{i}", 0.90 - i * 0.001, "b") for i in range(5)]
        + [_c(f"c{i}", 0.70 - i * 0.001, "c") for i in range(4)]
    )
    sel = _select(candidates, top_k=1)
    assert sel.candidate.paper_id == "a0"
    assert (sel.rank, sel.aspect_count) == (1, 1)
    assert (sel.overall_rank, sel.overall_count) == (6, 10)  # 上位60% → ★☆☆
    assert sel.stars == 1


def test_select_overall_rank_ties_take_upper_rank():
    candidates = [_c("b0", 0.9, "b"), _c("a0", 0.8, "a"), _c("b1", 0.8, "b"), _c("c0", 0.7, "c")]
    sel = _select(candidates, top_k=1)
    assert sel.candidate.paper_id == "a0"
    assert sel.overall_rank == 2  # 同点の b1 と同じ順位


def test_select_overall_pool_excludes_filtered_candidates():
    candidates = [
        _c("a0", 0.80, "a"),
        _c("x", 0.99, "removed_aspect"),            # 現在のプロファイルにない観点
        _c("y", 0.98, "b", published="2019-01-01"),  # 期間外
        _c("z", 0.50, "b"),                          # MIN_SCORE 未満
    ]
    sel = _select(candidates, min_score=0.7)
    assert (sel.overall_rank, sel.overall_count) == (1, 1)


def test_select_falls_back_to_next_aspect():
    sel = _select([_c("c0", 0.8, "c"), _c("b0", 0.7, "b")], top_k=1)
    # 今日の観点 a に候補がない → 並び順で次の b
    assert sel.candidate.paper_id == "b0"
    assert sel.aspect_id == "b"
    assert sel.scheduled_aspect_id == "a"


def test_select_filters_candidates():
    candidates = [
        _c("old_aspect", 0.99, "removed_aspect"),       # 現在のプロファイルにない観点
        _c("too_old", 0.98, "a", published="2019-01-01"),  # 期間外
        _c("low", 0.50, "a"),                           # MIN_SCORE 未満
        _c("ok", 0.75, "a"),
    ]
    sel = _select(candidates, min_score=0.7)
    assert sel.candidate.paper_id == "ok"
    assert sel.aspect_count == 1


def test_select_returns_none_without_candidates():
    assert _select([]) is None
    assert _select([_c("x", 0.5, "a")], min_score=0.7) is None
