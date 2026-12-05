"""
EDINETコードリストからDynamoDB CompanyMasterへ情報・通信業の企業マスタを投入するスクリプト

事前準備:
  1. EDINETサイトから最新のEDINETコードリストCSVをダウンロード
  2. AWS CLIの認証情報が設定済みであること

実行例:
  # 基本（情報・通信業の上場+非上場を全件投入）
  python scripts/import_edinet.py data/EdinetcodeDlInfo.csv

  # DynamoDBに書き込まず変換結果だけ確認
  python scripts/import_edinet.py data/EdinetcodeDlInfo.csv --dry-run

  # 上場企業のみに絞る
  python scripts/import_edinet.py data/EdinetcodeDlInfo.csv --listed-only

  # テーブル名やリージョンを上書き
  python scripts/import_edinet.py path/to/file.csv --table my-table --region us-west-2
"""

import argparse
import csv
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError


DEFAULT_REGION = "ap-northeast-1"
DEFAULT_TABLE_NAME = "company-research-master"

TARGET_INDUSTRY = "情報・通信業"
INDUSTRY_TAG = "information_communication"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="EDINETコードリストCSVから情報・通信業の企業をDynamoDBに投入します",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "csv_path",
        type=Path,
        help="EDINETコードリストCSVのパス (例: data/EdinetcodeDlInfo.csv)",
    )
    parser.add_argument(
        "--table",
        default=DEFAULT_TABLE_NAME,
        help=f"投入先のDynamoDBテーブル名 (デフォルト: {DEFAULT_TABLE_NAME})",
    )
    parser.add_argument(
        "--region",
        default=DEFAULT_REGION,
        help=f"AWSリージョン (デフォルト: {DEFAULT_REGION})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="DynamoDBへの書き込みを行わず、変換結果の集計のみ表示",
    )
    parser.add_argument(
        "--listed-only",
        action="store_true",
        help="上場企業のみを対象とする（デフォルトは上場・非上場両方）",
    )
    parser.add_argument(
        "--encoding",
        default="cp932",
        help="CSVファイルのエンコーディング (デフォルト: cp932)",
    )
    return parser.parse_args()


def load_edinet_csv(csv_path: Path, encoding: str) -> list[dict]:
    """
    EDINETコードリストCSVを読み込む
    通常Shift-JIS、1行目にヘッダー説明、2行目に列名が入る形式
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"CSVが見つかりません: {csv_path}")

    with csv_path.open(encoding=encoding) as f:
        next(f)  # 1行目のヘッダー説明をスキップ
        reader = csv.DictReader(f)
        return list(reader)


def normalize_company_name(name: str) -> str:
    """企業名の表記ゆれ対策の正規化"""
    if not name:
        return ""
    name = name.strip()
    name = name.replace("\u3000", " ")  # 全角スペース → 半角スペース
    return name


def build_item(row: dict, listed_only: bool) -> dict | None:
    """
    CSV1行 → DynamoDB1アイテムへの変換
    情報・通信業のみを対象とする
    """
    # 業種フィルタ
    edinet_industry = row.get("提出者業種", "").strip()
    if edinet_industry != TARGET_INDUSTRY:
        return None

    # EDINETコード必須
    edinet_code = row.get("ＥＤＩＮＥＴコード", "").strip()
    if not edinet_code:
        return None

    # 上場フィルタ（オプション）
    listing_status = row.get("上場区分", "").strip()
    if listed_only and listing_status != "上場":
        return None

    # 企業名必須
    company_name = normalize_company_name(row.get("提出者名", ""))
    if not company_name:
        return None

    return {
        "company_id": edinet_code,
        "company_name": company_name,
        "edinet_industry": edinet_industry,
        "industry_tag": INDUSTRY_TAG,
        "listing_status": listing_status,  # "上場" or "非上場" or ""
        "securities_code": row.get("証券コード", "").strip(),
        "submitter_type": row.get("提出者種別", "").strip(),
    }


def batch_write(table, items: list[dict]) -> int:
    """DynamoDBへバッチ書き込み"""
    written = 0
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)
            written += 1
    return written


def print_summary(items: list[dict]) -> None:
    """上場区分別の件数を表示"""
    counts: dict[str, int] = {}
    for item in items:
        status = item.get("listing_status") or "(不明)"
        counts[status] = counts.get(status, 0) + 1

    print("  上場区分別内訳:")
    for status, count in sorted(counts.items(), key=lambda x: -x[1]):
        print(f"    {status}: {count}")


def main() -> None:
    args = parse_args()

    print(f"CSVを読み込み中: {args.csv_path}")
    rows = load_edinet_csv(args.csv_path, args.encoding)
    print(f"  {len(rows)} 行読み込み完了")

    print(f"'{TARGET_INDUSTRY}' の企業を抽出中...")
    if args.listed_only:
        print("  (上場企業のみ)")

    items = [
        item for row in rows
        if (item := build_item(row, args.listed_only)) is not None
    ]
    print(f"  {len(items)} 件を対象")

    print_summary(items)

    if args.dry_run:
        print("\n[DRY-RUN] DynamoDBへの書き込みはスキップしました")
        return

    print(f"\nDynamoDBに書き込み中: {args.table} ({args.region})")
    dynamodb = boto3.resource("dynamodb", region_name=args.region)
    table = dynamodb.Table(args.table)

    try:
        written = batch_write(table, items)
        print(f"  {written} 件の書き込み完了")
    except ClientError as e:
        print(f"エラー: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()