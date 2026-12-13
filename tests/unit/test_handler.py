"""handler と collect / digest の pipeline の単体テスト（AWS・Gemini・検索はすべて偽物に差し替える）

pipeline は外部に出る処理をモジュール経由で呼ぶ（例: storage.put_candidates）ので、
モジュールの属性を差し替えれば偽物に置き換わる。
"""
import pytest

import handler
from paperbot.collect import collector
from paperbot.collect.collector import CollectResult, QueryFailure, ScoreResult
from paperbot.collect.normalizer import build_paper
from paperbot.common import gemini_client, notifier, profile_loader, storage
from paperbot.common.models import ScoredPaper
from paperbot.common.profile_loader import parse_profile
from paperbot.common.storage import CandidateSummary
from paperbot.digest import summarizer
from paperbot.digest.summarizer import Summary

PROFILE = parse_profile({
    "version": 3,
    "aspects": [
        {"id": "melon", "label": "メロン", "text": "melon", "queries": ["melon quality"]},
        {"id": "iot", "label": "IoT", "text": "iot", "queries": ["greenhouse iot"]},
    ],
})


def _paper(pid):
    return build_paper(paper_id=pid, title=f"Title {pid}", abstract="Abstract.", authors=["A"],
                       published_date="2024-01-01", venue="J", url="https://x", source="openalex")


@pytest.fixture
def events(monkeypatch):
    """呼び出しを順番に記録する。外部に出る処理はすべて偽物にする"""
    log = []
    monkeypatch.setenv("DIGEST_BUCKET", "test-bucket")
    monkeypatch.setattr(profile_loader, "load_profile", lambda: PROFILE)
    monkeypatch.setattr(gemini_client, "get_client", lambda: "fake-client")
    monkeypatch.setattr(notifier, "publish", lambda subject, body: log.append(("publish", subject, body)))
    return log


# ===== 共通 =====

def test_unknown_mode_raises_and_notifies(events):
    with pytest.raises(ValueError):
        handler.lambda_handler({"mode": "oops"}, None)
    assert events[0][0] == "publish"
    assert "ERROR" in events[0][1]


def test_error_not_notified_when_notify_false(events):
    with pytest.raises(ValueError):
        handler.lambda_handler({"mode": "oops", "notify": False}, None)
    assert events == []


# ===== collect =====

def _score_result(failures=(), counts=None):
    scored = [ScoredPaper(_paper("a"), 0.9, "melon"), ScoredPaper(_paper("b"), 0.8, "iot")]
    collected = CollectResult(papers=[s.paper for s in scored], raw_count=5,
                              counts=counts or {("arxiv", "melon quality"): 2}, failures=list(failures))
    return ScoreResult(collected=collected, new_count=2, scored=scored,
                       distribution={"count": 2.0, "min": 0.8, "median": 0.85, "p90": 0.89, "max": 0.9})


def _patch_collect(monkeypatch, events, result):
    def fake_collect_and_score(profile, since, until, max_results, *, client, filter_new):
        events.append(("collect_and_score", client, filter_new))
        return result

    def fake_put(scored, version, now):
        events.append(("put_candidates", [s.paper.paper_id for s in scored], version))
        return len(scored), 0

    monkeypatch.setattr(collector, "collect_and_score", fake_collect_and_score)
    monkeypatch.setattr(storage, "put_candidates", fake_put)


def test_collect_saves_candidates(monkeypatch, events):
    _patch_collect(monkeypatch, events, _score_result())
    result = handler.lambda_handler({"mode": "collect"}, None)

    assert events[0] == ("collect_and_score", "fake-client", storage.filter_new)
    assert events[1] == ("put_candidates", ["a", "b"], 3)
    assert [e for e in events if e[0] == "publish"] == []  # 失敗がなければメールは送らない
    assert result["written"] == 2
    assert result["new"] == 2
    assert result["dry_run"] is False


def test_collect_dry_run_does_not_write(monkeypatch, events):
    _patch_collect(monkeypatch, events, _score_result())
    result = handler.lambda_handler({"mode": "collect", "dry_run": True}, None)
    assert [e[0] for e in events] == ["collect_and_score"]
    assert result["written"] == 0
    assert result["dry_run"] is True


def test_collect_partial_failure_sends_warning(monkeypatch, events):
    failures = [QueryFailure("openalex", "melon quality", "HttpError: HTTP 429")]
    _patch_collect(monkeypatch, events, _score_result(failures=failures))
    result = handler.lambda_handler({"mode": "collect"}, None)

    publishes = [e for e in events if e[0] == "publish"]
    assert len(publishes) == 1
    assert "Collect Warning" in publishes[0][1]
    assert "失敗: 1 / 4 件" in publishes[0][2]  # 検索語2つ × 2ソース
    assert result["failed_searches"] == 1


def test_collect_all_failed_raises(monkeypatch, events):
    failures = [QueryFailure(s, q, "boom") for s in ("arxiv", "openalex")
                for q in ("melon quality", "greenhouse iot")]
    _patch_collect(monkeypatch, events, _score_result(failures=failures, counts={}))
    with pytest.raises(RuntimeError, match="すべての検索"):
        handler.lambda_handler({"mode": "collect"}, None)
    assert "put_candidates" not in [e[0] for e in events]
    assert "ERROR" in [e for e in events if e[0] == "publish"][0][1]


# ===== digest =====

ITEM = {
    "paper_id": "doi:10.1/x", "title": "Melon Paper", "abstract": "We study melons.",
    "authors": ["A", "B"], "published_date": "2024-05-12", "venue": "J", "url": "https://doi.org/10.1/x",
    "sources": ["openalex"], "status": "candidate",
}


def _patch_digest(monkeypatch, events, candidates, summarize_error=None):
    monkeypatch.setattr(storage, "list_candidates", lambda: candidates)
    monkeypatch.setattr(storage, "get_paper", lambda pid: dict(ITEM, paper_id=pid))

    def fake_summarize(client, paper, stars_text):
        events.append(("summarize", paper.title, paper.aspect_label, stars_text))
        if summarize_error:
            raise summarize_error
        return Summary(markdown=f"# {paper.title}\n## 目的\n...", model="m", input_tokens=10, output_tokens=5)

    def fake_save(pid, text, now):
        events.append(("save_digest", pid))
        return f"digests/x/{pid}.md"

    monkeypatch.setattr(summarizer, "summarize", fake_summarize)
    monkeypatch.setattr(storage, "save_digest", fake_save)
    monkeypatch.setattr(storage, "mark_sent", lambda pid, now, key: events.append(("mark_sent", pid, key)))


def test_digest_full_flow_in_order(monkeypatch, events):
    candidates = [CandidateSummary("doi:10.1/x", 0.85, "melon", "2024-05-12")]
    _patch_digest(monkeypatch, events, candidates)
    result = handler.lambda_handler({"mode": "digest"}, None)

    # 要約 → S3 保存 → status 更新 → メール の順
    assert [e[0] for e in events] == ["summarize", "save_digest", "mark_sent", "publish"]
    assert events[0][2] == "メロン"
    assert events[0][3] == "★☆☆"  # 候補が1件だけなので 1/1 = 上位100% → ★☆☆
    assert "Daily Paper" in events[3][1]
    assert "s3://test-bucket/digests/x/doi:10.1/x.md" in events[3][2]
    assert result["status"] == "sent"
    assert result["paper_id"] == "doi:10.1/x"


def test_digest_notify_false_does_not_publish(monkeypatch, events):
    _patch_digest(monkeypatch, events, [CandidateSummary("doi:10.1/x", 0.85, "melon", "2024-05-12")])
    result = handler.lambda_handler({"mode": "digest", "notify": False}, None)
    assert [e[0] for e in events] == ["summarize", "save_digest", "mark_sent"]
    assert result["status"] == "saved"


def test_digest_no_candidates(monkeypatch, events):
    _patch_digest(monkeypatch, events, [])
    result = handler.lambda_handler({"mode": "digest"}, None)
    assert result["status"] == "no_candidates"
    assert "no candidates" in events[0][1]


def test_digest_failure_keeps_status_and_notifies(monkeypatch, events):
    _patch_digest(monkeypatch, events, [CandidateSummary("doi:10.1/x", 0.85, "melon", "2024-05-12")],
                  summarize_error=RuntimeError("gemini down"))
    with pytest.raises(RuntimeError, match="gemini down"):
        handler.lambda_handler({"mode": "digest"}, None)
    kinds = [e[0] for e in events]
    assert "save_digest" not in kinds and "mark_sent" not in kinds  # status は candidate のまま
    error_mail = [e for e in events if e[0] == "publish"][0]
    assert "ERROR" in error_mail[1]
    assert "gemini down" in error_mail[2]


def test_error_notification_failure_does_not_hide_original_error(monkeypatch, events):
    def broken_publish(subject, body):
        raise ConnectionError("sns down")

    monkeypatch.setattr(notifier, "publish", broken_publish)
    with pytest.raises(ValueError):  # 元の例外がそのまま投げられる
        handler.lambda_handler({"mode": "oops"}, None)
