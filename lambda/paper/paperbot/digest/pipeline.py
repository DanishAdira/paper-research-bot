"""digest モードの処理（docs/SPEC.md §2 digest, §6〜§8, §12, §13）

選定 → 要約 → S3 保存 → status=sent → メール。
要約・保存のどこかで失敗したら status は candidate のまま（次回また候補になる）。
外部に出る処理は、テストで差し替えられるようにモジュール経由で呼ぶ（例: storage.get_paper）。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from paperbot.common import config, gemini_client, notifier, profile_loader, storage
from paperbot.common.dates import lookback_start
from paperbot.digest import selector, summarizer

logger = logging.getLogger(__name__)


def run_digest(now: datetime, *, notify: bool) -> dict[str, Any]:
    profile = profile_loader.load_profile()
    today = now.date()
    candidates = storage.list_candidates()

    selection = selector.select(
        candidates,
        [a.id for a in profile.aspects],
        today=today,
        since=lookback_start(today, config.LOOKBACK_YEARS),
        min_score=config.MIN_SCORE,
        top_k=config.TOP_K,
        star_thresholds=config.STAR_THRESHOLDS,
    )
    if selection is None:
        logger.info("配信できる候補がありません（未配信 %d 件）", len(candidates))
        if notify:
            notifier.publish(*notifier.build_no_candidate_message(today, len(candidates)))
        return {"mode": "digest", "status": "no_candidates", "candidates": len(candidates)}

    paper_id = selection.candidate.paper_id
    item = storage.get_paper(paper_id)
    if item is None:
        raise RuntimeError(f"選んだ論文がテーブルにありません: {paper_id}")

    aspect = profile.get_aspect(selection.aspect_id)
    logger.info("選定: %s [%s] 観点内 %d/%d 位 全体 %d/%d 位 %s",
                paper_id, aspect.id, selection.rank, selection.aspect_count,
                selection.overall_rank, selection.overall_count, selection.stars_text)

    summary = summarizer.summarize(
        gemini_client.get_client(),
        summarizer.PaperForSummary(
            title=item.get("title", ""),
            authors=list(item.get("authors") or []),
            published_date=item.get("published_date", ""),
            venue=item.get("venue"),
            url=item.get("url", ""),
            abstract=item.get("abstract", ""),
            aspect_label=aspect.label,
            aspect_text=aspect.text,
        ),
        selection.stars_text,
    )
    s3_key = storage.save_digest(paper_id, summary.markdown, now)
    storage.mark_sent(paper_id, now, s3_key)

    if notify:
        scheduled = None
        if selection.scheduled_aspect_id != selection.aspect_id:
            scheduled = profile.get_aspect(selection.scheduled_aspect_id).label
        notifier.publish(*notifier.build_digest_message(
            today,
            item,
            score=selection.candidate.score,
            aspect_label=aspect.label,
            stars_text=selection.stars_text,
            rank=selection.rank,
            aspect_count=selection.aspect_count,
            overall_rank=selection.overall_rank,
            overall_count=selection.overall_count,
            summary_markdown=summary.markdown,
            s3_uri=f"s3://{config.require(config.DIGEST_BUCKET_ENV)}/{s3_key}",
            scheduled_aspect_label=scheduled,
        ))

    return {
        "mode": "digest",
        "status": "sent" if notify else "saved",
        "paper_id": paper_id,
        "aspect": aspect.id,
        "scheduled_aspect": selection.scheduled_aspect_id,
        "rank": selection.rank,
        "aspect_count": selection.aspect_count,
        "overall_rank": selection.overall_rank,
        "overall_count": selection.overall_count,
        "stars": selection.stars,
        "score": selection.candidate.score,
        "s3_key": s3_key,
        "model": summary.model,
        "input_tokens": summary.input_tokens,
        "output_tokens": summary.output_tokens,
    }
