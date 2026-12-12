"""配信する論文の選定（docs/SPEC.md §7）と関連度の★（§8）

案1: 観点を日付ごとに順番に回し、今日の観点の上位 TOP_K 件から1件をランダムに選ぶ。
     今日の観点に候補がなければ、並び順で次の観点に進む。
案A: 選んだ論文が、その観点の候補の中で上位何割に入るかで★の数を決める。

すべて純粋関数（乱数は引数で渡す）。
"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Sequence

from normalizer import is_within
from storage import CandidateSummary

_EPOCH = date(1970, 1, 1)


@dataclass(frozen=True)
class Selection:
    candidate: CandidateSummary
    aspect_id: str  # 実際に選んだ観点
    scheduled_aspect_id: str  # 今日の予定だった観点（候補がなく次に進んだ場合は aspect_id と異なる）
    rank: int  # 観点内の順位（1始まり）
    aspect_count: int  # 観点内の候補数
    stars: int
    max_stars: int

    @property
    def top_fraction(self) -> float:
        """観点内で上位何割か（例: 30件中3位 → 0.1）"""
        return self.rank / self.aspect_count

    @property
    def stars_text(self) -> str:
        return format_stars(self.stars, self.max_stars)


def aspect_order(aspect_ids: Sequence[str], today: date) -> list[str]:
    """今日の観点を先頭にした並び（1970-01-01 からの日数 % 観点数 番目から始めて一周）"""
    if not aspect_ids:
        return []
    start = (today - _EPOCH).days % len(aspect_ids)
    return list(aspect_ids[start:]) + list(aspect_ids[:start])


def star_rating(top_fraction: float, thresholds: Sequence[float]) -> int:
    """上位何割か（0〜1）から★の数を決める

    thresholds=(0.1, 0.3) なら: 0.1 以下 → 3、0.3 以下 → 2、それより下 → 1
    """
    for i, t in enumerate(thresholds):
        if top_fraction <= t:
            return len(thresholds) + 1 - i
    return 1


def format_stars(stars: int, max_stars: int) -> str:
    return "★" * stars + "☆" * (max_stars - stars)


def select(
    candidates: Sequence[CandidateSummary],
    aspect_ids: Sequence[str],
    *,
    today: date,
    since: date,
    min_score: float,
    top_k: int,
    star_thresholds: Sequence[float],
    rng: random.Random | None = None,
) -> Selection | None:
    """配信する1件を選ぶ。候補がなければ None"""
    rng = rng or random.Random()
    valid_aspects = set(aspect_ids)

    by_aspect: dict[str, list[CandidateSummary]] = defaultdict(list)
    for c in candidates:
        # 現在のプロファイルにない観点（古い version）・期間外・スコア不足は除く
        if c.best_aspect not in valid_aspects:
            continue
        if c.score < min_score or not is_within(c.published_date, since, today):
            continue
        by_aspect[c.best_aspect].append(c)

    order = aspect_order(aspect_ids, today)
    for aspect_id in order:
        items = sorted(by_aspect.get(aspect_id, []), key=lambda c: c.score, reverse=True)
        if not items:
            continue
        chosen = rng.choice(items[: max(1, top_k)])
        rank = items.index(chosen) + 1
        stars = star_rating(rank / len(items), star_thresholds)
        return Selection(
            candidate=chosen,
            aspect_id=aspect_id,
            scheduled_aspect_id=order[0],
            rank=rank,
            aspect_count=len(items),
            stars=stars,
            max_stars=len(star_thresholds) + 1,
        )
    return None
