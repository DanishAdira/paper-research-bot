"""
研究プロファイルと、手書きのサンプル論文を Gemini で埋め込み、スコアを表示する（Step 4 の動作確認用）

- Gemini の APIキーは SSM の /paper-research-bot/gemini-api-key から読む（読み取りのみ）
- 送るのは観点の数＋サンプル5件程度なので、費用はほぼかからない
- 実際の論文での確認は Step 5 の preview_collect.py で行う

実行例:
  python scripts/check_embedding.py
"""

import logging
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lambda" / "paper"))

from paperbot.common import config  # noqa: E402
from paperbot.collect.embedder import embed_aspects, embed_papers  # noqa: E402
from paperbot.common.gemini_client import get_client  # noqa: E402
from paperbot.collect.normalizer import build_paper  # noqa: E402
from paperbot.common.profile_loader import load_profile  # noqa: E402
from paperbot.collect.scorer import score_papers  # noqa: E402

# (期待: 関連あり / なし, タイトル, アブストラクト)
SAMPLES = [
    ("関連あり", "Non-destructive estimation of melon sugar content using deep learning on RGB images",
     "We propose a convolutional neural network that predicts the soluble solids content of netted "
     "melons from RGB images captured in a greenhouse, enabling non-destructive quality grading."),
    ("関連あり", "Graph neural networks for modeling fruit surface netting patterns",
     "We represent the rind netting of melon fruits as graphs extracted from images and train a "
     "spatio-temporal graph neural network to predict how the pattern develops during growth."),
    ("関連あり", "A cloud-based decision support platform for greenhouse tomato cultivation",
     "We present an IoT and cloud platform that integrates environmental sensors and crop images "
     "and provides growers with machine learning based recommendations."),
    ("関連なし", "Dark matter constraints from dwarf spheroidal galaxies",
     "We analyze gamma-ray observations of dwarf spheroidal galaxies to place constraints on the "
     "annihilation cross section of weakly interacting massive particles."),
    ("関連なし", "Efficient attention mechanisms for long-context language models",
     "We propose a sparse attention method that reduces the memory cost of transformer language "
     "models on documents with hundreds of thousands of tokens."),
]


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    profile = load_profile()
    client = get_client()
    print(f"モデル: {config.GEMINI_EMBED_MODEL} / 次元数: {config.EMBED_DIM} / 観点: {len(profile.aspects)}\n")

    aspect_vectors = embed_aspects(client, [a.text for a in profile.aspects])
    papers = [
        build_paper(paper_id=f"sample:{i}", title=title, abstract=abstract, authors=[],
                    published_date="2024-01-01", venue=None, url="", source="sample")
        for i, (_, title, abstract) in enumerate(SAMPLES)
    ]
    paper_vectors = embed_papers(client, papers)

    print(f"ベクトルの形: 観点 {aspect_vectors.shape} / 論文 {paper_vectors.shape}")
    print(f"ベクトルの長さ（正規化済みなら 1.0）: {np.linalg.norm(paper_vectors, axis=1).round(3).tolist()}\n")

    expected = {f"sample:{i}": label for i, (label, _, _) in enumerate(SAMPLES)}
    labels = {a.id: a.label for a in profile.aspects}
    print("スコア  期待      一致した観点                          タイトル")
    for sp in score_papers(papers, paper_vectors, aspect_vectors, [a.id for a in profile.aspects]):
        print(f"{sp.score:.3f}  {expected[sp.paper.paper_id]}  {labels[sp.best_aspect]:<30}  {sp.paper.title[:60]}")


if __name__ == "__main__":
    main()
