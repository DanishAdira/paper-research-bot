import unicodedata

import boto3
from google import genai
from google.genai import types

import config
from prompt import build_prompt

_api_key: str | None = None


def _get_api_key() -> str:
    """Parameter Storeからキーを取得（コンテナ再利用時はキャッシュを使う）"""
    global _api_key
    if _api_key is None:
        ssm = boto3.client("ssm")
        res = ssm.get_parameter(Name=config.GEMINI_PARAM_NAME, WithDecryption=True)
        _api_key = res["Parameter"]["Value"]
    return _api_key


class GeminiClient:
    def __init__(self) -> None:
        self._client = genai.Client(api_key=_get_api_key())

    def generate_report(self, company_name: str) -> dict:
        # 全角英数字を半角に正規化
        name = unicodedata.normalize("NFKC", company_name)

        response = self._client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=build_prompt(name),
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.4,
            ),
        )

        text = response.text or ""
        if not text.strip():
            raise ValueError("Geminiから空の応答が返されました")

        # grounding情報
        cand = response.candidates[0] if response.candidates else None
        gm = getattr(cand, "grounding_metadata", None) if cand else None
        queries = list(gm.web_search_queries or []) if gm else []
        sources = []
        if gm and gm.grounding_chunks:
            for chunk in gm.grounding_chunks:
                web = getattr(chunk, "web", None)
                if web:
                    sources.append({"title": web.title, "uri": web.uri})

        # 参照ソースをレポート末尾に追記
        if sources:
            lines = ["", "## 検索で参照したソース"]
            lines += [f"- [{s['title']}]({s['uri']})" for s in sources]
            text += "\n" + "\n".join(lines) + "\n"

        usage = response.usage_metadata
        return {
            "normalized_name": name,
            "text": text,
            "search_queries": queries,
            "source_count": len(sources),
            "input_tokens": usage.prompt_token_count if usage else None,
            "output_tokens": usage.candidates_token_count if usage else None,
        }