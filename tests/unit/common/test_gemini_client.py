"""gemini_client のリトライ処理の単体テスト

google-genai の例外クラスの作り方に依存しないよう、errors.APIError を偽の例外に差し替える。
"""
from types import SimpleNamespace

import pytest

from paperbot.common import gemini_client


class FakeAPIError(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


@pytest.fixture(autouse=True)
def fake_errors(monkeypatch):
    monkeypatch.setattr(gemini_client, "errors", SimpleNamespace(APIError=FakeAPIError))


def _flaky(outcomes):
    it = iter(outcomes)

    def fn():
        outcome = next(it)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return fn


def test_retries_on_429_and_503():
    slept = []
    fn = _flaky([FakeAPIError(429), FakeAPIError(503), "ok"])
    assert gemini_client.call_with_retry(fn, sleep=slept.append) == "ok"
    assert slept == [2.0, 4.0]


def test_does_not_retry_on_402():
    slept = []
    fn = _flaky([FakeAPIError(402), "ok"])
    with pytest.raises(FakeAPIError) as e:
        gemini_client.call_with_retry(fn, sleep=slept.append)
    assert e.value.code == 402
    assert slept == []


def test_gives_up_after_max_retries():
    fn = _flaky([FakeAPIError(500)] * 3)
    with pytest.raises(FakeAPIError):
        gemini_client.call_with_retry(fn, max_retries=2, sleep=lambda s: None)


def test_is_credit_exhausted():
    assert gemini_client.is_credit_exhausted(FakeAPIError(402))
    assert not gemini_client.is_credit_exhausted(FakeAPIError(429))
    assert not gemini_client.is_credit_exhausted(ValueError("x"))
