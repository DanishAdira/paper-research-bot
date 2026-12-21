"""研究プロファイル（profile.yaml）の読み込みと検証（docs/SPEC.md §4）"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

# lambda/paper/profile.yaml（このファイルは lambda/paper/paperbot/common/ にある）
DEFAULT_PROFILE_PATH = Path(__file__).resolve().parents[2] / "profile.yaml"

_ASPECT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")


class ProfileError(ValueError):
    """profile.yaml の形式が不正な場合の例外"""


@dataclass(frozen=True)
class Aspect:
    id: str
    label: str
    text: str
    queries: tuple[str, ...]


@dataclass(frozen=True)
class Profile:
    version: int
    aspects: tuple[Aspect, ...]

    def get_aspect(self, aspect_id: str) -> Aspect:
        for aspect in self.aspects:
            if aspect.id == aspect_id:
                return aspect
        raise KeyError(aspect_id)

    def all_queries(self) -> list[str]:
        """全観点の検索語（重複を除き、出現順を保つ）"""
        seen: set[str] = set()
        result: list[str] = []
        for aspect in self.aspects:
            for q in aspect.queries:
                if q not in seen:
                    seen.add(q)
                    result.append(q)
        return result


def load_profile(path: str | Path | None = None) -> Profile:
    """profile.yaml を読み込んで検証する。path 省略時はこのモジュールと同じ場所のファイル"""
    profile_path = Path(path) if path is not None else DEFAULT_PROFILE_PATH
    if path is None and not profile_path.exists():
        # profile.yaml は Git の管理外なので、クローン直後は存在しない
        raise FileNotFoundError(
            f"{profile_path} がありません。同じフォルダの profile.example.yaml をコピーして作成してください"
        )
    # Windows の既定エンコーディング（cp932）で読まれないよう、UTF-8 を明示する
    with profile_path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return parse_profile(data)


def parse_profile(data: object) -> Profile:
    """YAML を読み込んだ結果（dict）を検証して Profile に変換する"""
    if not isinstance(data, dict):
        raise ProfileError("プロファイルの最上位は辞書である必要があります")

    version = data.get("version")
    # bool は int のサブクラスなので明示的に除外する
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ProfileError("version は1以上の整数である必要があります")

    raw_aspects = data.get("aspects")
    if not isinstance(raw_aspects, list) or not raw_aspects:
        raise ProfileError("aspects は1件以上のリストである必要があります")

    aspects: list[Aspect] = []
    seen_ids: set[str] = set()
    for i, raw in enumerate(raw_aspects):
        aspect = _parse_aspect(raw, i)
        if aspect.id in seen_ids:
            raise ProfileError(f"aspects の id が重複しています: {aspect.id}")
        seen_ids.add(aspect.id)
        aspects.append(aspect)

    return Profile(version=version, aspects=tuple(aspects))


def _parse_aspect(raw: object, index: int) -> Aspect:
    where = f"aspects[{index}]"
    if not isinstance(raw, dict):
        raise ProfileError(f"{where} は辞書である必要があります")

    aspect_id = _require_str(raw, "id", where)
    if not _ASPECT_ID_PATTERN.match(aspect_id):
        raise ProfileError(f"{where}.id は英数字とアンダースコアのみ使えます: {aspect_id}")

    label = _require_str(raw, "label", where)
    # YAML の折り返し（>）で付く末尾の改行や余分な空白を整える
    text = " ".join(_require_str(raw, "text", where).split())

    raw_queries = raw.get("queries")
    if not isinstance(raw_queries, list) or not raw_queries:
        raise ProfileError(f"{where}.queries は1件以上のリストである必要があります")
    queries: list[str] = []
    for j, q in enumerate(raw_queries):
        if not isinstance(q, str) or not q.strip():
            raise ProfileError(f"{where}.queries[{j}] は空でない文字列である必要があります")
        queries.append(q.strip())

    return Aspect(id=aspect_id, label=label, text=text, queries=tuple(queries))


def _require_str(raw: dict, key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"{where}.{key} は空でない文字列である必要があります")
    return value.strip()
