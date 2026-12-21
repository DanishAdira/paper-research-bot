"""collect と digest・保存処理で共有するデータ型（docs/SPEC.md §3.3, §5）"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Paper:
    """共通の論文レコード"""

    paper_id: str
    title: str
    abstract: str
    authors: list[str]
    published_date: str  # YYYY-MM-DD
    venue: str | None
    url: str
    sources: list[str] = field(default_factory=list)
    title_key: str = ""


@dataclass(frozen=True)
class ScoredPaper:
    """スコアを付けた論文（スコア = 各観点との類似度の最大値、best_aspect = その観点）"""

    paper: Paper
    score: float
    best_aspect: str
