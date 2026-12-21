"""Gemini による日本語要約（docs/SPEC.md §7）

- 根拠はタイトルとアブストラクトのみ。Google 検索（grounding）は使わない
- 出力の見出し:
    # タイトル
    ## URL
    ## 目的
    ## 手法
    ## 結果
    ## 自分の研究との関連（関連度 ★★☆）
- タイトル・URL・★はコード側で埋め込み、Gemini には「目的」以降の本文だけを書かせる
  （URL などを生成させると、誤った値が混じるおそれがあるため）
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Sequence

from google.genai import types

from paperbot.common import config
from paperbot.common.gemini_client import call_with_retry

logger = logging.getLogger(__name__)

TEMPERATURE = 0.3
SECTION_HEADINGS = ("## 目的", "## 手法", "## 結果", "## 自分の研究との関連")
NOT_IN_ABSTRACT = "アブストラクトに記載なし"


@dataclass(frozen=True)
class PaperForSummary:
    title: str
    authors: Sequence[str]
    published_date: str
    venue: str | None
    url: str
    abstract: str
    aspect_label: str
    aspect_text: str


@dataclass(frozen=True)
class Summary:
    markdown: str
    model: str
    input_tokens: int | None
    output_tokens: int | None


def build_prompt(paper: PaperForSummary) -> str:
    authors = ", ".join(paper.authors) if paper.authors else "不明"
    return f"""あなたは研究者の文献調査を手伝うアシスタントです．
次の論文を日本語で要約してください．

# 厳守すること
- 根拠は下の「タイトル」と「アブストラクト」だけです．外部の知識や推測で内容を補わないでください．
- アブストラクトに書かれていない項目は，無理に書かず「{NOT_IN_ABSTRACT}」と書いてください．
- 数値・データセット名・手法名はアブストラクトに書かれているとおりに書いてください．
- 「自分の研究との関連」は下の「読者の研究の観点」をもとに，どの点で参考になりそうかを書いてください．
  これは推測なので，「〜の点で参考になる可能性がある」のように推測と分かる書き方にしてください．

# 出力形式
次の4つの見出しをこの順で，Markdown で出力してください．見出しの文言は変えないでください．
それ以外の見出し（タイトルや URL など）や前置きは書かないでください．各見出しの下は2〜4文程度にしてください．

## 目的
## 手法
## 結果
## 自分の研究との関連

# 論文
タイトル: {paper.title}
著者: {authors}
公開日: {paper.published_date}
掲載先: {paper.venue or "不明"}
アブストラクト:
{paper.abstract}

# 読者の研究の観点
{paper.aspect_label}: {paper.aspect_text}
"""


def assemble_markdown(paper: PaperForSummary, body: str, stars_text: str) -> str:
    """タイトル・URL をコード側で付け、「自分の研究との関連」の見出しに★を入れる"""
    lines = body.strip().splitlines()
    # Gemini が指示に反してタイトルなどの見出しを付けた場合は、最初の「## 目的」より前を捨てる
    for i, line in enumerate(lines):
        if line.strip().startswith(SECTION_HEADINGS[0]):
            lines = lines[i:]
            break

    relation = SECTION_HEADINGS[-1]
    for i, line in enumerate(lines):
        if line.strip().startswith(relation):
            lines[i] = f"{relation}（関連度 {stars_text}）"
            break
    else:
        logger.warning("要約に「%s」の見出しがありません", relation)

    missing = [h for h in SECTION_HEADINGS if not any(l.strip().startswith(h) for l in lines)]
    if missing:
        logger.warning("要約に見出しが足りません: %s", missing)

    header = [f"# {paper.title}", "", "## URL", paper.url, ""]
    return "\n".join(header + lines).strip() + "\n"


def summarize(client: Any, paper: PaperForSummary, stars_text: str, *, model: str | None = None) -> Summary:
    """要約を作る。空の応答は ValueError"""
    model = model or config.GEMINI_MODEL
    response = call_with_retry(
        lambda: client.models.generate_content(
            model=model,
            contents=build_prompt(paper),
            # tools を指定しない（Google 検索を使わない）
            config=types.GenerateContentConfig(temperature=TEMPERATURE),
        )
    )
    body = (response.text or "").strip()
    if not body:
        raise ValueError("Gemini から空の応答が返されました")

    usage = getattr(response, "usage_metadata", None)
    return Summary(
        markdown=assemble_markdown(paper, body, stars_text),
        model=model,
        input_tokens=getattr(usage, "prompt_token_count", None),
        output_tokens=getattr(usage, "candidates_token_count", None),
    )
