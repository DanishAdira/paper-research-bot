"""対象期間（過去 N 年）の計算（docs/SPEC.md §1）

収集（検索期間）と配信（期間外の候補を除く）の両方で使う。
"""
from __future__ import annotations

from datetime import date


def lookback_start(today: date, years: int) -> date:
    """today から years 年さかのぼった日（2月29日は前年以前に無ければ2月28日にする）"""
    try:
        return today.replace(year=today.year - years)
    except ValueError:
        return today.replace(year=today.year - years, day=28)


def is_within(published_date: str, since: date, until: date) -> bool:
    """公開日（YYYY-MM-DD）が since 以上 until 以下か。日付として読めなければ False"""
    try:
        d = date.fromisoformat(published_date)
    except ValueError:
        return False
    return since <= d <= until
