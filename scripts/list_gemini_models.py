"""
このAPIキーで使える Gemini モデルの一覧を表示する

実行例:
  python scripts/list_gemini_models.py
  python scripts/list_gemini_models.py --filter flash
  python scripts/list_gemini_models.py --action embedContent
"""

import argparse

import boto3
from google import genai


PARAM_NAME = "/paper-research-bot/gemini-api-key"
REGION = "ap-northeast-1"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--filter", default="", help="モデル名の部分一致フィルタ (例: flash)")
    parser.add_argument(
        "--action",
        default="generateContent",
        help="対応している操作で絞り込む (例: generateContent, embedContent)",
    )
    args = parser.parse_args()

    ssm = boto3.client("ssm", region_name=REGION)
    api_key = ssm.get_parameter(Name=PARAM_NAME, WithDecryption=True)["Parameter"]["Value"]
    client = genai.Client(api_key=api_key)

    for m in client.models.list():
        actions = m.supported_actions or []
        if args.action not in actions:
            continue
        if args.filter and args.filter not in m.name:
            continue
        # m.name は "models/xxx" 形式。環境変数などには "models/" を除いた部分を指定する
        print(m.name.removeprefix("models/"))


if __name__ == "__main__":
    main()
