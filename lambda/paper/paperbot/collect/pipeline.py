"""collect モードの処理（docs/SPEC.md §2 collect, §12, §13）

収集 → 登録済みを除く → スコア計算 → 候補として DynamoDB に保存。
外部に出る処理は、テストで差し替えられるようにモジュール経由で呼ぶ（例: storage.put_candidates）。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from paperbot.collect import collector
from paperbot.common import config, gemini_client, notifier, profile_loader, storage
from paperbot.common.dates import lookback_start

logger = logging.getLogger(__name__)

DRY_RUN_TOP_N = 20


def run_collect(now: datetime, *, dry_run: bool, notify: bool) -> dict[str, Any]:
    profile = profile_loader.load_profile()
    until = now.date()
    since = lookback_start(until, config.LOOKBACK_YEARS)
    queries = profile.all_queries()

    result = collector.collect_and_score(
        profile, since, until, config.MAX_RESULTS_PER_QUERY,
        client=gemini_client.get_client(),
        # 登録済みの論文は埋め込まない（Gemini の費用を抑えるため）。読み取りだけなので dry_run でも行う
        filter_new=storage.filter_new,
    )
    collected = result.collected
    total_searches = len(queries) * len(collector.DEFAULT_SOURCES)

    # すべての検索が失敗した場合は、収集できていないので失敗として扱う
    if collected.failures and len(collected.failures) >= total_searches:
        raise RuntimeError(f"すべての検索（{total_searches} 件）が失敗しました: {collected.failures[0].error}")

    if dry_run:
        written = skipped = 0
        for i, s in enumerate(result.scored[:DRY_RUN_TOP_N], 1):
            logger.info("[dry_run] 上位%2d: %.3f [%s] %s %s",
                        i, s.score, s.best_aspect, s.paper.paper_id, s.paper.title[:100])
    else:
        written, skipped = storage.put_candidates(result.scored, profile.version, now)

    if collected.failures and notify and not dry_run:
        failures = [(f.source, f.query, f.error) for f in collected.failures]
        notifier.publish(*notifier.build_collect_warning_message(
            now, failures, total_queries=total_searches, written=written,
        ))

    return {
        "mode": "collect",
        "dry_run": dry_run,
        "profile_version": profile.version,
        "fetched": collected.raw_count,
        "deduplicated": len(collected.papers),
        "new": result.new_count,
        "written": written,
        "skipped_existing": skipped,
        "failed_searches": len(collected.failures),
        "distribution": result.distribution,
    }
