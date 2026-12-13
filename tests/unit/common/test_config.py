"""config の単体テスト

config は import 時に環境変数を読むため、monkeypatch で環境変数を変えてから reload する。
"""
import importlib

import pytest

from paperbot.common import config

_VARS = [
    "STATUS_INDEX", "GEMINI_PARAM_NAME", "GEMINI_MODEL", "GEMINI_EMBED_MODEL",
    "EMBED_DIM", "LOOKBACK_YEARS", "MAX_RESULTS_PER_QUERY",
    "TOP_K", "MIN_SCORE", "PAPERS_TABLE", "STAR_THRESHOLDS",
]


@pytest.fixture
def clean_env(monkeypatch):
    for name in _VARS:
        monkeypatch.delenv(name, raising=False)
    yield monkeypatch
    # 他のテストに影響しないよう、元の環境で読み直す
    monkeypatch.undo()
    importlib.reload(config)


def test_defaults(clean_env):
    importlib.reload(config)
    assert config.GEMINI_PARAM_NAME == "/paper-research-bot/gemini-api-key"
    assert config.STATUS_INDEX == "status-score-index"
    assert config.GEMINI_EMBED_MODEL == "gemini-embedding-2"
    assert config.EMBED_DIM == 768
    assert config.LOOKBACK_YEARS == 5
    assert config.MAX_RESULTS_PER_QUERY == 50
    assert config.TOP_K == 10
    assert config.MIN_SCORE == 0.0


def test_env_overrides(clean_env):
    clean_env.setenv("TOP_K", "3")
    clean_env.setenv("MIN_SCORE", "0.55")
    clean_env.setenv("GEMINI_EMBED_MODEL", "some-model")
    importlib.reload(config)
    assert config.TOP_K == 3
    assert config.MIN_SCORE == 0.55
    assert config.GEMINI_EMBED_MODEL == "some-model"


def test_invalid_int_raises(clean_env):
    clean_env.setenv("TOP_K", "ten")
    with pytest.raises(ValueError):
        importlib.reload(config)


def test_star_thresholds_default_and_override(clean_env):
    importlib.reload(config)
    assert config.STAR_THRESHOLDS == (0.1, 0.3)
    clean_env.setenv("STAR_THRESHOLDS", "0.05, 0.2, 0.5")
    importlib.reload(config)
    assert config.STAR_THRESHOLDS == (0.05, 0.2, 0.5)


@pytest.mark.parametrize("value", ["0.3,0.1", "abc", "0,0.3", "0.1,1.5", "0.1,0.1"])
def test_star_thresholds_invalid(clean_env, value):
    clean_env.setenv("STAR_THRESHOLDS", value)
    with pytest.raises(ValueError):
        importlib.reload(config)


def test_require(clean_env):
    with pytest.raises(RuntimeError):
        config.require("PAPERS_TABLE")
    clean_env.setenv("PAPERS_TABLE", "paper-research-papers")
    assert config.require("PAPERS_TABLE") == "paper-research-papers"
