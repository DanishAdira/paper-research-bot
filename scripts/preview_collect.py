"""
収集〜スコアリングをローカルで実行し、結果を表示する

Lambda の {"mode": "collect", "dry_run": true} と同じ処理で、DynamoDB には何も書かない。
- arXiv / OpenAlex を検索する（AWS は使わない）
- Gemini で埋め込む（APIキーは SSM の /paper-research-bot/gemini-api-key から読む）

出力（out/ は .gitignore 済み）:
- out/preview_papers.json  収集した論文（--use-cache で再利用。検索APIへの再アクセスを省ける）
- out/preview_scores.csv   全論文のスコア一覧（Excel で開ける。eval/labeled.yaml を作るときの参考に）

費用の目安（全検索語で1回実行した場合）:
- OpenAlex: 検索1回 $0.001 × 検索語数。キーなしの無料枠は1日 $0.10（毎日 9:00 JST にリセット）
- Gemini 埋め込み: 論文数千件で $0.1 程度

実行例:
  python scripts/preview_collect.py                      # 全検索語で実行
  python scripts/preview_collect.py --limit-queries 3 --max-results 10   # 少量で試す
  python scripts/preview_collect.py --use-cache          # 前回の収集結果でスコアだけ計算し直す
"""

import argparse
import csv
import json
import logging
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambda" / "paper"))

from paperbot.common import config  # noqa: E402
from paperbot.collect.collector import CollectResult, collect, collect_and_score  # noqa: E402
from paperbot.common.gemini_client import get_client  # noqa: E402
from paperbot.common.dates import lookback_start  # noqa: E402
from paperbot.common.models import Paper  # noqa: E402
from paperbot.common.profile_loader import load_profile  # noqa: E402

OUT_DIR = ROOT / "out"
CACHE_PATH = OUT_DIR / "preview_papers.json"
CSV_PATH = OUT_DIR / "preview_scores.csv"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-results", type=int, default=config.MAX_RESULTS_PER_QUERY,
                        help=f"1検索語・1ソースあたりの取得件数（既定 {config.MAX_RESULTS_PER_QUERY}）")
    parser.add_argument("--limit-queries", type=int, default=0, help="先頭の N 個の検索語だけ使う（0 なら全部）")
    parser.add_argument("--top", type=int, default=20, help="表示する上位件数")
    parser.add_argument("--per-aspect", type=int, default=3,
                        help="観点ごとに表示する上位件数（配信は観点ごとの上位から選ぶため。0 なら表示しない）")
    parser.add_argument("--use-cache", action="store_true", help=f"{CACHE_PATH.name} の収集結果を使う")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    profile = load_profile()
    until = date.today()
    since = lookback_start(until, config.LOOKBACK_YEARS)
    queries = profile.all_queries()
    if args.limit_queries > 0:
        queries = queries[: args.limit_queries]

    # ===== 1. 収集 =====
    started = time.monotonic()
    if args.use_cache:
        collected = _load_cache()
        print(f"キャッシュを使います: {CACHE_PATH}（{len(collected.papers)} 件）\n")
    else:
        print(f"検索語 {len(queries)} 個 × 2ソース、1件あたり最大 {args.max_results} 件、"
              f"期間 {since} 〜 {until}")
        print("arXiv は3秒間隔で問い合わせるため、検索語の数 × 3秒ほどかかります...\n")
        collected = collect(queries, since, until, args.max_results)
        _save_cache(collected)
        _print_collect_summary(collected, queries)
    print(f"収集にかかった時間: {time.monotonic() - started:.0f} 秒\n")

    # ===== 2. 埋め込みとスコア =====
    started = time.monotonic()
    print(f"埋め込み中（{config.GEMINI_EMBED_MODEL}、{len(collected.papers)} 件）...")
    result = collect_and_score(profile, since, until, args.max_results,
                               client=get_client(), collected=collected)
    print(f"埋め込みとスコア計算にかかった時間: {time.monotonic() - started:.0f} 秒\n")

    if not result.scored:
        print("スコアを付ける論文がありませんでした。")
        return

    labels = {a.id: a.label for a in profile.aspects}
    _print_distribution(result.distribution)
    _print_aspects(result.scored, labels)
    _print_top(result.scored, labels, args.top)
    if args.per_aspect > 0:
        _print_top_by_aspect(result.scored, labels, args.per_aspect)
    _write_csv(result.scored, labels)
    print(f"\n全 {len(result.scored)} 件のスコアを保存しました: {CSV_PATH}")


# ===== 表示 =====

def _print_collect_summary(collected: CollectResult, queries: list[str]) -> None:
    by_source = defaultdict(int)
    for (source, _), n in collected.counts.items():
        by_source[source] += n

    print("===== 検索語ごとの取得件数 =====")
    print(f"{'arXiv':>6} {'OpenAlex':>9}  検索語")
    for q in queries:
        a = collected.counts.get(("arxiv", q), "失敗")
        o = collected.counts.get(("openalex", q), "失敗")
        print(f"{a:>6} {o:>9}  {q}")
    print(f"{by_source['arxiv']:>6} {by_source['openalex']:>9}  （合計）\n")

    both = sum(1 for p in collected.papers if len(p.sources) > 1)
    print(f"取得 {collected.raw_count} 件 → 重複排除後 {len(collected.papers)} 件"
          f"（両方のソースで見つかった論文 {both} 件）")
    if collected.failures:
        print(f"\n失敗した検索 {len(collected.failures)} 件:")
        for f in collected.failures:
            print(f"  [{f.source}] {f.query!r}: {f.error[:150]}")
    print()


def _print_distribution(d: dict[str, float]) -> None:
    print("===== スコア分布 =====")
    print(f"件数 {int(d['count'])} / 最小 {d['min']:.3f} / 中央値 {d['median']:.3f} / "
          f"90%点 {d['p90']:.3f} / 最大 {d['max']:.3f}\n")


def _print_aspects(scored, labels: dict[str, str]) -> None:
    """観点ごとの件数と平均スコア（プロファイル調整の参考）"""
    counts = Counter(s.best_aspect for s in scored)
    sums = defaultdict(float)
    for s in scored:
        sums[s.best_aspect] += s.score
    top100 = Counter(s.best_aspect for s in scored[:100])

    print("===== 最も一致した観点ごとの内訳 =====")
    print(f"{'件数':>5} {'平均':>6} {'上位100件中':>9}  観点")
    for aspect_id, label in labels.items():
        n = counts.get(aspect_id, 0)
        mean = sums[aspect_id] / n if n else 0.0
        print(f"{n:>6} {mean:>7.3f} {top100.get(aspect_id, 0):>11}  {label}（{aspect_id}）")
    print()


def _print_top(scored, labels: dict[str, str], top: int) -> None:
    print(f"===== スコア上位 {top} 件 =====")
    for i, s in enumerate(scored[:top], 1):
        p = s.paper
        print(f"{i:>2}. {s.score:.3f}  [{labels[s.best_aspect]}]  {p.published_date}  {','.join(p.sources)}")
        print(f"    {p.title[:110]}")
        print(f"    {p.paper_id}  {p.url}")


def _print_top_by_aspect(scored, labels: dict[str, str], n: int) -> None:
    """観点ごとの上位 n 件（配信は日替わりで観点を回し、その観点の上位から選ぶ。SPEC §6）"""
    by_aspect = defaultdict(list)
    for s in scored:  # scored はスコアの高い順
        by_aspect[s.best_aspect].append(s)

    print(f"\n===== 観点ごとの上位 {n} 件 =====")
    for aspect_id, label in labels.items():
        items = by_aspect.get(aspect_id, [])
        print(f"■ {label}（{len(items)} 件）")
        for s in items[:n]:
            print(f"    {s.score:.3f}  {s.paper.published_date}  {s.paper.title[:95]}")
        if not items:
            print("    （候補なし）")


# ===== ファイル =====

def _write_csv(scored, labels: dict[str, str]) -> None:
    OUT_DIR.mkdir(exist_ok=True)
    # utf-8-sig: Excel で開いても文字化けしないように BOM を付ける
    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["rank", "score", "best_aspect", "aspect_label", "paper_id",
                         "published_date", "sources", "venue", "title", "url"])
        for i, s in enumerate(scored, 1):
            p = s.paper
            writer.writerow([i, f"{s.score:.4f}", s.best_aspect, labels[s.best_aspect], p.paper_id,
                             p.published_date, ",".join(p.sources), p.venue or "", p.title, p.url])


def _save_cache(collected: CollectResult) -> None:
    OUT_DIR.mkdir(exist_ok=True)
    data = {
        "raw_count": collected.raw_count,
        "papers": [asdict(p) for p in collected.papers],
    }
    CACHE_PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _load_cache() -> CollectResult:
    if not CACHE_PATH.exists():
        sys.exit(f"キャッシュがありません: {CACHE_PATH}（先に --use-cache なしで実行してください）")
    data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    papers = [Paper(**p) for p in data["papers"]]
    return CollectResult(papers=papers, raw_count=data["raw_count"])


if __name__ == "__main__":
    main()
