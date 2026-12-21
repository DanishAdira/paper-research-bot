"""profile_loader の単体テスト"""
import copy

import pytest

from paperbot.common.profile_loader import (
    DEFAULT_PROFILE_PATH,
    ProfileError,
    load_profile,
    parse_profile,
)

EXAMPLE_PROFILE_PATH = DEFAULT_PROFILE_PATH.with_name("profile.example.yaml")

VALID = {
    "version": 1,
    "aspects": [
        {
            "id": "a1",
            "label": "観点1",
            "text": "First line\nsecond line.\n",
            "queries": ["query one", "shared query"],
        },
        {
            "id": "a2",
            "label": "観点2",
            "text": "Another aspect.",
            "queries": ["shared query", "query two"],
        },
    ],
}


def _valid() -> dict:
    return copy.deepcopy(VALID)


def test_example_profile_is_valid():
    """サンプルの profile.example.yaml が読み込めること"""
    profile = load_profile(EXAMPLE_PROFILE_PATH)
    assert profile.version >= 1
    assert len(profile.aspects) >= 1


@pytest.mark.skipif(
    not DEFAULT_PROFILE_PATH.exists(),
    reason="profile.yaml がない（Git の管理外のため、クローン直後は存在しない）",
)
def test_local_profile_is_valid():
    """手元の profile.yaml（デプロイされるもの）が読み込めること"""
    profile = load_profile()
    assert profile.version >= 1
    assert len(profile.aspects) >= 1


def test_missing_default_profile_explains_how_to_create(monkeypatch, tmp_path):
    """profile.yaml がないとき、サンプルからの作り方をエラーで伝えること"""
    from paperbot.common import profile_loader

    monkeypatch.setattr(profile_loader, "DEFAULT_PROFILE_PATH", tmp_path / "profile.yaml")
    with pytest.raises(FileNotFoundError, match="profile.example.yaml"):
        profile_loader.load_profile()


def test_parse_valid_profile():
    profile = parse_profile(_valid())
    assert profile.version == 1
    assert [a.id for a in profile.aspects] == ["a1", "a2"]
    # 改行や末尾の空白が1つの空白にまとめられる
    assert profile.aspects[0].text == "First line second line."
    assert profile.get_aspect("a2").label == "観点2"


def test_all_queries_deduplicated_in_order():
    profile = parse_profile(_valid())
    assert profile.all_queries() == ["query one", "shared query", "query two"]


def test_load_profile_from_utf8_file(tmp_path):
    path = tmp_path / "profile.yaml"
    path.write_text(
        "version: 2\n"
        "aspects:\n"
        "  - id: x\n"
        "    label: 日本語ラベル\n"
        "    text: some text\n"
        "    queries: [q]\n",
        encoding="utf-8",
    )
    profile = load_profile(path)
    assert profile.version == 2
    assert profile.aspects[0].label == "日本語ラベル"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(version=0),
        lambda d: d.update(version="1"),
        lambda d: d.update(version=True),
        lambda d: d.update(aspects=[]),
        lambda d: d["aspects"][1].update(id="a1"),  # id の重複
        lambda d: d["aspects"][0].update(id="bad-id"),  # 使えない文字
        lambda d: d["aspects"][0].pop("label"),
        lambda d: d["aspects"][0].update(text="   "),
        lambda d: d["aspects"][0].update(queries=[]),
        lambda d: d["aspects"][0].update(queries=["ok", ""]),
    ],
)
def test_invalid_profiles_raise(mutate):
    data = _valid()
    mutate(data)
    with pytest.raises(ProfileError):
        parse_profile(data)


def test_top_level_must_be_dict():
    with pytest.raises(ProfileError):
        parse_profile(["not", "a", "dict"])
