"""notifier の単体テスト（SNS は偽物を使う）"""
from datetime import date, datetime, timedelta, timezone

import pytest

from paperbot.common import notifier

JST = timezone(timedelta(hours=9))
DAY = date(2026, 12, 6)
NOW = datetime(2026, 12, 6, 8, 15, tzinfo=JST)

PAPER = {
    "title": "Melon Netting Prediction",
    "authors": ["A", "B", "C", "D"],
    "published_date": "2024-05-12",
    "venue": "J. Agri",
    "url": "https://doi.org/10.1/x",
    "sources": ["arxiv", "openalex"],
}


def test_truncate_utf8_keeps_valid_characters():
    text = "あ" * 10  # 1文字 3バイト
    assert notifier.truncate_utf8(text, 7) == "ああ"  # 途中で切れた3文字目は捨てる
    assert notifier.truncate_utf8("abc", 10) == "abc"


def test_make_subject_is_ascii_and_short():
    assert notifier.make_subject(DAY, "Daily Paper") == "[paper-research-bot] 2026-12-06 Daily Paper"
    s = notifier.make_subject(DAY, "日本語" + "x" * 200)
    assert s.isascii()
    assert len(s) < 100


def test_format_authors():
    assert notifier.format_authors(["A", "B", "C", "D"]) == "A, B, C ほか"
    assert notifier.format_authors(["A", "B"]) == "A, B"
    assert notifier.format_authors([]) == "不明"


def test_build_digest_message():
    subject, body = notifier.build_digest_message(
        DAY, PAPER, score=0.7123, aspect_label="深層状態空間モデル", stars_text="★★☆",
        rank=3, aspect_count=45, overall_rank=120, overall_count=600,
        summary_markdown="# Melon\n## 目的\n...",
        s3_uri="s3://bucket/digests/2026/12/06/doi_10.1_x.md",
    )
    assert subject == "[paper-research-bot] 2026-12-06 Daily Paper"
    assert body.startswith("本日の論文（2026年12月6日）")
    assert "著者: A, B, C ほか" in body
    assert "関連スコア: 0.712（観点: 深層状態空間モデル）" in body
    assert "関連度: ★★☆（全体 120 / 600 位、観点内 3 / 45 位）" in body
    assert "取得元: arxiv, openalex" in body
    assert "# Melon" in body
    assert body.endswith("保存先: s3://bucket/digests/2026/12/06/doi_10.1_x.md")
    assert "予定の観点" not in body


def test_build_digest_message_mentions_fallback():
    _, body = notifier.build_digest_message(
        DAY, PAPER, score=0.7, aspect_label="B", stars_text="★☆☆", rank=1, aspect_count=1,
        overall_rank=1, overall_count=1, summary_markdown="x", s3_uri="s3://b/k", scheduled_aspect_label="A",
    )
    assert "予定の観点「A」に候補がなかった" in body


def test_build_no_candidate_message():
    subject, body = notifier.build_no_candidate_message(DAY, 12)
    assert subject.isascii() and "no candidates" in subject
    assert "12 件" in body


def test_build_error_message_mentions_credit(monkeypatch):
    monkeypatch.setattr(notifier, "is_credit_exhausted", lambda e: True)
    subject, body = notifier.build_error_message(NOW, "digest", RuntimeError("payment required"))
    assert subject == "[paper-research-bot] 2026-12-06 ERROR"
    assert "RuntimeError: payment required" in body
    assert "クレジット残高不足の可能性" in body
    assert "status は更新していない" in body


def test_build_error_message_without_credit_note(monkeypatch):
    monkeypatch.setattr(notifier, "is_credit_exhausted", lambda e: False)
    _, body = notifier.build_error_message(NOW, "collect", ValueError("x"))
    assert "クレジット" not in body
    assert "status" not in body


def test_build_collect_warning_message():
    subject, body = notifier.build_collect_warning_message(
        NOW, [("openalex", "melon", "HttpError: HTTP 429")], total_queries=78, written=120,
    )
    assert "Collect Warning" in subject
    assert "失敗: 1 / 78 件（新しく登録した候補: 120 件）" in body
    assert "[openalex] melon: HttpError: HTTP 429" in body


def test_publish(monkeypatch):
    monkeypatch.setenv("NOTIFY_TOPIC_ARN", "arn:aws:sns:ap-northeast-1:123:topic")
    calls = []

    class FakeSNS:
        def publish(self, **kwargs):
            calls.append(kwargs)

    notifier.publish("s" * 150, "本文", sns=FakeSNS())
    assert calls[0]["TopicArn"] == "arn:aws:sns:ap-northeast-1:123:topic"
    assert len(calls[0]["Subject"]) < 100
    assert calls[0]["Message"] == "本文"


def test_publish_requires_topic(monkeypatch):
    monkeypatch.delenv("NOTIFY_TOPIC_ARN", raising=False)
    with pytest.raises(RuntimeError, match="NOTIFY_TOPIC_ARN"):
        notifier.publish("s", "b", sns=object())
