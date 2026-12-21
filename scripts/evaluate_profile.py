"""
研究プロファイルが「関連論文」と「無関係な論文」をスコアで分けられているかを確認する

入力: eval/labeled.yaml（label: 1 = 関連あり / 0 = 無関係）
処理: 各論文のメタデータを取得 → Gemini で埋め込み → 本番と同じ方法でスコア計算
出力:
  - 論文ごとのスコア・一致した観点・ラベル（スコアの高い順）
  - 関連グループと無関係グループの平均スコア
  - ペアワイズ正解率（関連論文のスコアが無関係論文を上回るペアの割合。AUC に相当）
  - 閾値の目安（関連グループの最小値と無関係グループの最大値の中間）

費用: OpenAlex は論文単位の取得（無料）、arXiv は ID 指定で1回、Gemini は論文数＋観点数の埋め込みのみ

実行例:
  python scripts/evaluate_profile.py
  python scripts/evaluate_profile.py --labeled eval/labeled.yaml
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambda" / "paper"))

from paperbot.collect.sources import arxiv_client  # noqa: E402
from paperbot.common import config  # noqa: E402
from paperbot.collect.sources import openalex_client  # noqa: E402
from paperbot.collect.embedder import embed_aspects, embed_papers  # noqa: E402
from paperbot.collect.sources.http_util import HttpError  # noqa: E402
from paperbot.collect.normalizer import arxiv_id_from_url, normalize_arxiv_id, normalize_doi  # noqa: E402
from paperbot.common.models import Paper  # noqa: E402
from paperbot.common.profile_loader import load_profile  # noqa: E402
from paperbot.collect.scorer import score_matrix  # noqa: E402

DEFAULT_LABELED = ROOT / "eval" / "labeled.yaml"
GOOD_ENOUGH = 0.8  # ペアワイズ正解率の目安


@dataclass(frozen=True)
class LabeledItem:
    kind: str  # "doi" / "arxiv" / "openalex"
    value: str  # DOI（小文字）/ arXiv ID（バージョンなし）/ W...
    label: int
    title: str = ""

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.value}"


# ===== 純粋関数（tests/unit/test_evaluate_profile.py で確認）=====

def parse_labeled(data: object) -> list[LabeledItem]:
    """labeled.yaml の内容を検証して LabeledItem のリストにする"""
    if not isinstance(data, dict) or not isinstance(data.get("papers"), list):
        raise ValueError("labeled.yaml には papers: のリストが必要です")

    items: list[LabeledItem] = []
    seen: set[str] = set()
    for i, raw in enumerate(data["papers"]):
        where = f"papers[{i}]"
        if not isinstance(raw, dict):
            raise ValueError(f"{where} は辞書である必要があります")
        raw_id = str(raw.get("id") or "").strip()
        kind, sep, value = raw_id.partition(":")
        kind = kind.lower()  # arXiv: のような大文字も受け付ける
        if not sep or not value.strip():
            raise ValueError(f"{where}.id は doi:/arxiv:/openalex: で始まる必要があります: {raw_id!r}")
        if kind == "doi":
            value = normalize_doi(value) or ""
        elif kind == "arxiv":
            value = normalize_arxiv_id(value)
        elif kind == "openalex":
            value = value.strip().rsplit("/", 1)[-1]
        else:
            raise ValueError(f"{where}.id の種類が不明です: {raw_id!r}")

        label = raw.get("label")
        if label not in (0, 1) or isinstance(label, bool):
            raise ValueError(f"{where}.label は 0 か 1 である必要があります: {label!r}")

        item = LabeledItem(kind=kind, value=value, label=label, title=str(raw.get("title") or ""))
        if item.key in seen:
            raise ValueError(f"{where}.id が重複しています: {item.key}")
        seen.add(item.key)
        items.append(item)
    return items


def pairwise_accuracy(positive: list[float], negative: list[float]) -> float | None:
    """関連論文のスコアが無関係論文を上回るペアの割合（同点は0.5として数える）"""
    if not positive or not negative:
        return None
    wins = 0.0
    for p in positive:
        for n in negative:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return wins / (len(positive) * len(negative))


def suggest_threshold(positive: list[float], negative: list[float]) -> dict[str, float | bool] | None:
    """閾値の目安: 関連グループの最小値と無関係グループの最大値の中間"""
    if not positive or not negative:
        return None
    min_pos, max_neg = min(positive), max(negative)
    return {
        "min_positive": min_pos,
        "max_negative": max_neg,
        "threshold": (min_pos + max_neg) / 2,
        "separable": min_pos > max_neg,  # 閾値1つで完全に分けられるか
    }


def skip_reason(work: dict) -> str:
    """OpenAlex の Work が対象外になった理由（parse_work と同じ条件を順に確認する）"""
    if work.get("language") != "en":
        return f"英語ではない（language={work.get('language')!r}）"
    if work.get("is_retracted"):
        return "撤回済み"
    if not openalex_client.reconstruct_abstract(work.get("abstract_inverted_index")):
        return "OpenAlex にアブストラクトがない（出版社の方針で提供されていない場合がある）"
    return f"公開日が読めない（publication_date={work.get('publication_date')!r}）"


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else float("nan")


# ===== メタデータの取得 =====

def fetch_papers(items: list[LabeledItem]) -> tuple[dict[str, Paper], dict[str, str]]:
    """各論文のメタデータを取得する。戻り値: (key → Paper, key → 取得できなかった理由)"""
    found: dict[str, Paper] = {}
    missing: dict[str, str] = {}

    # arXiv: ID 指定で1回にまとめて取得する
    arxiv_items = [it for it in items if it.kind == "arxiv"]
    if arxiv_items:
        try:
            papers = arxiv_client.fetch_by_ids([it.value for it in arxiv_items])
            by_id = {arxiv_id_from_url(p.url): p for p in papers}
            for it in arxiv_items:
                paper = by_id.get(it.value)
                if paper and paper.abstract:
                    found[it.key] = paper
                else:
                    missing[it.key] = "arXiv で見つからないか、アブストラクトがありません"
        except Exception as e:  # noqa: BLE001
            for it in arxiv_items:
                missing[it.key] = f"arXiv の取得に失敗: {type(e).__name__}: {e}"

    # DOI / OpenAlex ID: OpenAlex から1件ずつ取得する（単一取得は無料）
    for it in items:
        if it.kind == "arxiv":
            continue
        identifier = f"doi:{it.value}" if it.kind == "doi" else it.value
        try:
            work = openalex_client.get_work(identifier)
        except HttpError as e:
            missing[it.key] = "OpenAlex に見つかりません" if e.status == 404 else f"OpenAlex の取得に失敗: {e}"
            continue
        paper = openalex_client.parse_work(work)
        if paper is None:
            missing[it.key] = skip_reason(work)
        else:
            found[it.key] = paper
        time.sleep(openalex_client.REQUEST_INTERVAL_SEC)

    return found, missing


# ===== 実行 =====

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--labeled", type=Path, default=DEFAULT_LABELED)
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    with args.labeled.open(encoding="utf-8") as f:
        items = parse_labeled(yaml.safe_load(f))
    profile = load_profile()
    n_pos = sum(it.label for it in items)
    print(f"ラベル付き論文: {len(items)} 件（関連あり {n_pos} / 無関係 {len(items) - n_pos}）")
    print(f"プロファイル: version {profile.version}、観点 {len(profile.aspects)} 個 / "
          f"モデル: {config.GEMINI_EMBED_MODEL}\n")

    print("メタデータを取得中...")
    found, missing = fetch_papers(items)
    if missing:
        print(f"\n取得できなかった論文 {len(missing)} 件（評価から除外）:")
        for key, reason in missing.items():
            print(f"  {key}: {reason}")
    targets = [it for it in items if it.key in found]
    if not targets:
        sys.exit("評価できる論文がありません。")

    # 本番と同じ方法でスコアを計算する
    from paperbot.common.gemini_client import get_client  # SSM へのアクセスはここで初めて行う
    client = get_client()
    print(f"\n埋め込み中（論文 {len(targets)} 件 + 観点 {len(profile.aspects)} 個）...")
    aspect_vectors = embed_aspects(client, [a.text for a in profile.aspects])
    paper_vectors = embed_papers(client, [found[it.key] for it in targets])
    scores = score_matrix(paper_vectors, aspect_vectors, [a.id for a in profile.aspects])

    labels = {a.id: a.label for a in profile.aspects}
    rows = sorted(zip(targets, scores), key=lambda r: r[1][0], reverse=True)

    print("\n===== 論文ごとのスコア（高い順）=====")
    print(" スコア  ラベル  一致した観点                    タイトル")
    for it, (score, aspect) in rows:
        mark = "関連" if it.label == 1 else "無関係"
        title = found[it.key].title or it.title
        print(f" {score:.3f}  {mark:<4}  {labels[aspect]:<24}  {title[:70]}")

    positive = [s for it, (s, _) in rows if it.label == 1]
    negative = [s for it, (s, _) in rows if it.label == 0]
    acc = pairwise_accuracy(positive, negative)
    th = suggest_threshold(positive, negative)

    print("\n===== 集計 =====")
    print(f"平均スコア: 関連あり {mean(positive):.3f}（{len(positive)} 件） / 無関係 {mean(negative):.3f}（{len(negative)} 件）")
    if acc is None or th is None:
        print("関連あり・無関係の両方が1件以上ないため、正解率と閾値は計算できません。")
        return
    verdict = "十分" if acc >= GOOD_ENOUGH else "要調整（profile.yaml の text を見直す）"
    print(f"ペアワイズ正解率: {acc:.3f}（目安 {GOOD_ENOUGH} 以上 → {verdict}）")
    print(f"関連ありの最小 {th['min_positive']:.3f} / 無関係の最大 {th['max_negative']:.3f}")
    if th["separable"]:
        print(f"閾値の目安（MIN_SCORE 候補）: {th['threshold']:.3f}（この値で完全に分けられます）")
    else:
        print(f"閾値の目安（MIN_SCORE 候補）: {th['threshold']:.3f}"
              "（関連と無関係のスコアが重なっているため、この値でも一部は誤って分かれます）")
    print("\n注意: スコアの絶対値はモデルとプロファイルによって変わります。"
          "profile.yaml を変えたら、もう一度実行して目安を確認してください。")


if __name__ == "__main__":
    main()
