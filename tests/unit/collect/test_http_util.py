"""http_util の単体テスト（urlopen を差し替える）"""
import io
import urllib.error

import pytest

from paperbot.collect.sources import http_util
from paperbot.collect.sources.http_util import HttpError, http_get


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def _http_error(code, headers=None):
    return urllib.error.HTTPError("https://x", code, "err", headers or {}, io.BytesIO(b"error body"))


def _fake_urlopen(outcomes, requested):
    """outcomes を順番に返す（例外なら投げる）urlopen"""
    it = iter(outcomes)

    def urlopen(request, timeout):
        requested.append(request.full_url)
        outcome = next(it)
        if isinstance(outcome, Exception):
            raise outcome
        return _Response(outcome)

    return urlopen


def test_success_builds_url(monkeypatch):
    requested = []
    monkeypatch.setattr(http_util.urllib.request, "urlopen", _fake_urlopen([b"ok"], requested))
    assert http_get("https://api.example.com/x", {"q": "a b", "n": 1}) == b"ok"
    assert requested == ["https://api.example.com/x?q=a+b&n=1"]


def test_retries_on_503_then_succeeds(monkeypatch):
    requested, slept = [], []
    outcomes = [_http_error(503), urllib.error.URLError("timeout"), b"ok"]
    monkeypatch.setattr(http_util.urllib.request, "urlopen", _fake_urlopen(outcomes, requested))
    assert http_get("https://x", {}, sleep=slept.append) == b"ok"
    assert slept == [2.0, 4.0]  # 指数バックオフ


def test_retry_after_header_is_respected(monkeypatch):
    slept = []
    outcomes = [_http_error(429, {"Retry-After": "10"}), b"ok"]
    monkeypatch.setattr(http_util.urllib.request, "urlopen", _fake_urlopen(outcomes, []))
    http_get("https://x", {}, sleep=slept.append)
    assert slept == [10.0]


def test_gives_up_after_max_retries(monkeypatch):
    outcomes = [_http_error(500)] * 4
    monkeypatch.setattr(http_util.urllib.request, "urlopen", _fake_urlopen(outcomes, []))
    with pytest.raises(HttpError) as e:
        http_get("https://x", {}, max_retries=3, sleep=lambda s: None)
    assert e.value.status == 500


def test_does_not_retry_on_400(monkeypatch):
    requested = []
    monkeypatch.setattr(http_util.urllib.request, "urlopen", _fake_urlopen([_http_error(400)], requested))
    with pytest.raises(HttpError) as e:
        http_get("https://x", {}, sleep=lambda s: None)
    assert e.value.status == 400
    assert len(requested) == 1
