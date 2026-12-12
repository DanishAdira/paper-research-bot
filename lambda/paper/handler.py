"""paper-research-bot の Lambda エントリポイント（docs/SPEC.md §3, §13, §14）

イベント:
  {"mode": "collect"}                    収集 → 登録済みを除く → スコア計算 → 候補として保存
  {"mode": "collect", "dry_run": true}   DynamoDB に書かず、上位20件をログに出す
  {"mode": "digest"}                     選定 → 要約 → S3 保存 → status=sent → メール
  {"mode": "digest", "notify": false}    メールを送らない（テスト用）

処理が止まる例外は、エラーメールを送ってから再送出する（notify=false のときは送らない）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import collector
import config
import gemini_client
import notifier
import selector
import storage
import summarizer
from normalizer import lookback_start
from profile_loader import load_profile

logger = logging.getLogger()
logger.setLevel(logging.INFO)

JST = timezone(timedelta(hours=9))
DRY_RUN_TOP_N = 20


def lambda_handler(event: dict | None, context: Any) -> dict[str, Any]:
    event = event or {}
    mode = event.get("mode")
    notify = bool(event.get("notify", True))
    now = datetime.now(JST)
    logger.info("開始: %s", json.dumps(event, ensure_ascii=False))

    try:
        if mode == "collect":
            result = run_collect(now, dry_run=bool(event.get("dry_run", False)), notify=notify)
        elif mode == "digest":
            result = run_digest(now, notify=notify)
        else:
            raise ValueError(f"mode は collect か digest を指定してください: {mode!r}")
    except Exception as e:
        logger.exception("%s が失敗しました", mode)
        if notify:
            _notify_error(now, str(mode), e)
        raise

    logger.info("結果: %s", json.dumps(result, ensure_ascii=False))
    return result


def _notify_error(now: datetime, mode: str, error: BaseException) -> None:
    try:
        notifier.publish(*notifier.build_error_message(now, mode, error))
    except Exception:  # noqa: BLE001 通知の失敗で元の例外を隠さない
        logger.exception("エラー通知の送信にも失敗しました")


# ===== collect =====

def run_collect(now: datetime, *, dry_run: bool, notify: bool) -> dict[str, Any]:
    profile = load_profile()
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


# ===== digest =====

def run_digest(now: datetime, *, notify: bool) -> dict[str, Any]:
    profile = load_profile()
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

    # 要約・保存のどこかで失敗したら、status は candidate のまま（次回また候補になる）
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
