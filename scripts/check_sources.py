"""
arXiv と OpenAlex に1つの検索語で問い合わせ、取得結果を表示する（Step 3 の動作確認用）

AWS も Gemini も使わない。収集〜スコアリング全体の確認は Step 5 の preview_collect.py で行う。

実行例:
  python scripts/check_sources.py
  python scripts/check_sources.py --query "melon segmentation" --max 10
"""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lambda" / "paper"))

from paperbot.collect.sources import arxiv_client  # noqa: E402
from paperbot.common import config  # noqa: E402
from paperbot.collect.sources import openalex_client  # noqa: E402
from paperbot.collect.normalizer import deduplicate  # noqa: E402
from paperbot.common.dates import lookback_start  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", default="fruit segmentation deep learning agriculture")
    parser.add_argument("--max", type=int, default=10, help="1ソースあたりの取得件数")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    until = date.today()
    since = lookback_start(until, config.LOOKBACK_YEARS)
    print(f"検索語: {args.query!r}  期間: {since} 〜 {until}  上限: {args.max}件/ソース\n")

    all_papers = []
    for name, client in (("arXiv", arxiv_client), ("OpenAlex", openalex_client)):
        papers = client.search(args.query, since, until, args.max)
        all_papers += papers
        print(f"===== {name}: {len(papers)} 件 =====")
        for p in papers:
            print(f"  {p.published_date}  {p.paper_id:<40}  {p.title[:70]}")
            print(f"      著者{len(p.authors)}名 / アブストラクト{len(p.abstract)}文字 / 掲載先: {p.venue}")
        print()

    merged = deduplicate(all_papers)
    both = [p for p in merged if len(p.sources) > 1]
    print(f"===== 重複排除後: {len(merged)} 件（両方のソースで見つかった論文: {len(both)} 件）=====")
    for p in both:
        print(f"  {p.paper_id:<40}  {p.title[:70]}")


if __name__ == "__main__":
    main()
