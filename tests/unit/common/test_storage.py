"""storage の単体テスト（DynamoDB と S3 は偽物を使う）"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError

from paperbot.common import storage
from paperbot.collect.normalizer import build_paper
from paperbot.common.models import ScoredPaper

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 13, 8, 15, tzinfo=JST)
TABLE = "paper-research-papers"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("PAPERS_TABLE", TABLE)
    monkeypatch.setenv("DIGEST_BUCKET", "test-bucket")


def _paper(pid, venue=None):
    return build_paper(paper_id=pid, title=f"Title {pid}", abstract="Abstract.", authors=["A", "B"],
                       published_date="2024-01-01", venue=venue, url="https://x", source="openalex")


def _conditional_error(op="PutItem"):
    return ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "x"}}, op)


class FakeTable:
    def __init__(self, items=None, pages=None):
        self.items = dict(items or {})
        self.pages = pages or []
        self.calls = []

    def put_item(self, Item, ConditionExpression):
        self.calls.append(("put_item", ConditionExpression))
        if Item["paper_id"] in self.items:
            raise _conditional_error()
        self.items[Item["paper_id"]] = Item

    def query(self, **kwargs):
        self.calls.append(("query", kwargs))
        page = len([c for c in self.calls if c[0] == "query"]) - 1
        return self.pages[page]

    def get_item(self, Key):
        item = self.items.get(Key["paper_id"])
        return {"Item": item} if item else {}

    def update_item(self, **kwargs):
        self.calls.append(("update_item", kwargs))
        item = self.items[kwargs["Key"]["paper_id"]]
        if item["status"] != kwargs["ExpressionAttributeValues"][":candidate"]:
            raise _conditional_error("UpdateItem")
        item["status"] = kwargs["ExpressionAttributeValues"][":sent"]


class FakeDynamoDB:
    def __init__(self, table=None, existing=(), unprocessed_once=False):
        self.table = table or FakeTable()
        self.existing = set(existing)
        self.unprocessed_once = unprocessed_once
        self.batch_calls = []

    def Table(self, name):
        assert name == TABLE
        return self.table

    def batch_get_item(self, RequestItems):
        keys = RequestItems[TABLE]["Keys"]
        self.batch_calls.append(len(keys))
        if self.unprocessed_once:
            # 1回目は最後のキーを未処理として返す
            self.unprocessed_once = False
            done, rest = keys[:-1], keys[-1:]
            unprocessed = {TABLE: {"Keys": rest, "ProjectionExpression": "paper_id"}}
        else:
            done, unprocessed = keys, {}
        found = [{"paper_id": k["paper_id"]} for k in done if k["paper_id"] in self.existing]
        return {"Responses": {TABLE: found}, "UnprocessedKeys": unprocessed}


# ===== 純粋関数 =====

def test_build_item():
    item = storage.build_item(ScoredPaper(_paper("doi:10.1/x", venue="J"), 0.8123456789, "melon"), 3, NOW)
    assert item["paper_id"] == "doi:10.1/x"
    assert item["score"] == Decimal("0.812346")
    assert item["best_aspect"] == "melon"
    assert item["status"] == "candidate"
    assert item["profile_version"] == 3
    assert item["collected_at"] == "2026-12-13T08:15:00+09:00"
    assert item["venue"] == "J"
    assert item["authors"] == ["A", "B"]
    assert item["sources"] == ["openalex"]


def test_build_item_omits_empty_venue():
    item = storage.build_item(ScoredPaper(_paper("arxiv:1"), 0.5, "a"), 1, NOW)
    assert "venue" not in item


@pytest.mark.parametrize(
    "paper_id, expected",
    [
        ("doi:10.1016/j.compag.2024.1", "doi_10.1016_j.compag.2024.1"),
        ("arxiv:2401.01234", "arxiv_2401.01234"),
        ("arxiv:hep-th/0101001", "arxiv_hep-th_0101001"),
    ],
)
def test_safe_file_name(paper_id, expected):
    assert storage.safe_file_name(paper_id) == expected


def test_digest_key():
    assert storage.digest_key("doi:10.1/x", NOW) == "digests/2026/12/13/doi_10.1_x.md"


# ===== DynamoDB =====

def test_filter_new_excludes_existing_and_retries_unprocessed():
    papers = [_paper("a"), _paper("b"), _paper("c")]
    db = FakeDynamoDB(existing={"b", "c"}, unprocessed_once=True)
    new = storage.filter_new(papers, dynamodb=db)
    assert [p.paper_id for p in new] == ["a"]
    assert db.batch_calls == [3, 1]  # 未処理だった1件をもう一度送る


def test_filter_new_splits_into_batches_of_100():
    papers = [_paper(f"p{i}") for i in range(250)]
    db = FakeDynamoDB()
    assert len(storage.filter_new(papers, dynamodb=db)) == 250
    assert db.batch_calls == [100, 100, 50]


def test_filter_new_empty():
    assert storage.filter_new([], dynamodb=FakeDynamoDB()) == []


def test_put_candidates_skips_existing():
    table = FakeTable(items={"old": {"paper_id": "old", "status": "sent"}})
    scored = [ScoredPaper(_paper("old"), 0.9, "a"), ScoredPaper(_paper("new"), 0.8, "a")]
    written, skipped = storage.put_candidates(scored, 3, NOW, dynamodb=FakeDynamoDB(table))
    assert (written, skipped) == (1, 1)
    assert table.items["old"]["status"] == "sent"  # 配信済みは上書きされない
    assert table.calls[0] == ("put_item", "attribute_not_exists(paper_id)")


def test_put_candidates_reraises_other_errors():
    class BrokenTable(FakeTable):
        def put_item(self, Item, ConditionExpression):
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "PutItem")

    with pytest.raises(ClientError):
        storage.put_candidates([ScoredPaper(_paper("x"), 0.5, "a")], 1, NOW,
                               dynamodb=FakeDynamoDB(BrokenTable()))


def test_list_candidates_paginates():
    pages = [
        {"Items": [{"paper_id": "a", "score": Decimal("0.9"), "best_aspect": "m", "published_date": "2024-01-01"}],
         "LastEvaluatedKey": {"paper_id": "a"}},
        {"Items": [{"paper_id": "b", "score": Decimal("0.8"), "best_aspect": "n", "published_date": "2023-01-01"}]},
    ]
    table = FakeTable(pages=pages)
    result = storage.list_candidates(dynamodb=FakeDynamoDB(table))

    assert [(c.paper_id, c.score, c.best_aspect) for c in result] == [("a", 0.9, "m"), ("b", 0.8, "n")]
    first, second = [c[1] for c in table.calls if c[0] == "query"]
    assert first["IndexName"] == "status-score-index"
    assert first["ExpressionAttributeValues"] == {":candidate": "candidate"}
    assert first["ScanIndexForward"] is False
    assert second["ExclusiveStartKey"] == {"paper_id": "a"}


def test_get_paper():
    table = FakeTable(items={"a": {"paper_id": "a", "title": "T"}})
    assert storage.get_paper("a", dynamodb=FakeDynamoDB(table))["title"] == "T"
    assert storage.get_paper("zzz", dynamodb=FakeDynamoDB(table)) is None


def test_mark_sent_prevents_double_delivery():
    table = FakeTable(items={"a": {"paper_id": "a", "status": "candidate"}})
    db = FakeDynamoDB(table)
    storage.mark_sent("a", NOW, "digests/x.md", dynamodb=db)
    assert table.items["a"]["status"] == "sent"
    update = [c[1] for c in table.calls if c[0] == "update_item"][0]
    assert update["ExpressionAttributeValues"][":s3_key"] == "digests/x.md"
    assert update["ExpressionAttributeValues"][":sent_at"] == "2026-12-13T08:15:00+09:00"
    with pytest.raises(ClientError):
        storage.mark_sent("a", NOW, "digests/x.md", dynamodb=db)


def test_require_table_env(monkeypatch):
    monkeypatch.delenv("PAPERS_TABLE")
    with pytest.raises(RuntimeError, match="PAPERS_TABLE"):
        storage.get_paper("a", dynamodb=FakeDynamoDB())


# ===== S3 =====

def test_save_digest():
    calls = []

    class FakeS3:
        def put_object(self, **kwargs):
            calls.append(kwargs)

    key = storage.save_digest("doi:10.1/x", "# 要約", NOW, s3=FakeS3())
    assert key == "digests/2026/12/13/doi_10.1_x.md"
    assert calls[0]["Bucket"] == "test-bucket"
    assert calls[0]["Body"] == "# 要約".encode("utf-8")
    assert calls[0]["ContentType"] == "text/markdown; charset=utf-8"
