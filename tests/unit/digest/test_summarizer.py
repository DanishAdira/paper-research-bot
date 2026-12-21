"""summarizer の単体テスト（Gemini は偽物を使う）"""
from types import SimpleNamespace

import pytest

from paperbot.digest.summarizer import (
    NOT_IN_ABSTRACT,
    PaperForSummary,
    assemble_markdown,
    build_prompt,
    summarize,
)

PAPER = PaperForSummary(
    title="Melon Netting Prediction",
    authors=["Taro Yamada", "Hanako Sato"],
    published_date="2024-05-12",
    venue="Computers and Electronics in Agriculture",
    url="https://doi.org/10.1/x",
    abstract="We predict netting patterns of melon rind from images.",
    aspect_label="温室メロンの栽培・果実特性",
    aspect_text="Cultivation and fruit physiology of netted melon.",
)

BODY = """## 目的
網目の予測。
## 手法
画像を使う。
## 結果
アブストラクトに記載なし
## 自分の研究との関連
網目の研究の参考になる可能性がある。"""


def test_build_prompt_contains_inputs_and_rules():
    prompt = build_prompt(PAPER)
    assert PAPER.title in prompt
    assert PAPER.abstract in prompt
    assert "Taro Yamada, Hanako Sato" in prompt
    assert PAPER.aspect_label in prompt and PAPER.aspect_text in prompt
    assert NOT_IN_ABSTRACT in prompt
    assert PAPER.url not in prompt  # URL は Gemini に渡さない（コード側で付ける）


def test_assemble_markdown_adds_header_and_stars():
    md = assemble_markdown(PAPER, BODY, "★★☆")
    lines = md.splitlines()
    assert lines[0] == "# Melon Netting Prediction"
    assert lines[2:4] == ["## URL", "https://doi.org/10.1/x"]
    assert "## 自分の研究との関連（関連度 ★★☆）" in lines
    assert "## 目的" in lines and "## 結果" in lines


def test_assemble_markdown_drops_preamble():
    body = "# 勝手に付けたタイトル\n前置きの文\n" + BODY
    md = assemble_markdown(PAPER, body, "★☆☆")
    assert "勝手に付けたタイトル" not in md
    assert "前置きの文" not in md


class FakeClient:
    def __init__(self, text):
        self.calls = []
        self.text = text
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        usage = SimpleNamespace(prompt_token_count=100, candidates_token_count=50)
        return SimpleNamespace(text=self.text, usage_metadata=usage)


def test_summarize_without_google_search():
    client = FakeClient(BODY)
    summary = summarize(client, PAPER, "★★★", model="test-model")

    call = client.calls[0]
    assert call["model"] == "test-model"
    assert not call["config"].tools  # Google 検索などのツールを使わない
    assert summary.markdown.startswith("# Melon Netting Prediction")
    assert "（関連度 ★★★）" in summary.markdown
    assert (summary.input_tokens, summary.output_tokens) == (100, 50)


@pytest.mark.parametrize("text", ["", "   ", None])
def test_summarize_empty_response_raises(text):
    with pytest.raises(ValueError):
        summarize(FakeClient(text), PAPER, "★☆☆", model="m")
