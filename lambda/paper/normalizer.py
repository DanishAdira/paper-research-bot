"""論文レコードの正規化と重複排除（docs/SPEC.md §4.3）

ここにある関数はすべて純粋関数（外部APIや AWS を使わない）なので、単体テストで確認する。
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date

MAX_AUTHORS = 10

# arXiv の DOI（例: 10.48550/arxiv.2401.01234）
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$")
# DOI の前に付くことがある接頭辞（https://doi.org/ など）
_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", re.IGNORECASE)
# arXiv のページURL（/abs/ または /pdf/）から ID を取り出す
_ARXIV_URL = re.compile(r"arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:\.pdf)?(?:[?#].*)?$", re.IGNORECASE)
# バージョン番号（v2 など）
_ARXIV_VERSION = re.compile(r"v\d+$")
_HTML_TAG = re.compile(r"<[^>]+>")

# paper_id の種類ごとの優先度（小さいほど優先）。重複をまとめるとき、優先度の高い ID を残す
_ID_PRIORITY = {"doi": 0, "arxiv": 1, "openalex": 2}


@dataclass
class Paper:
    """共通の論文レコード"""

    paper_id: str
    title: str
    abstract: str
    authors: list[str]
    published_date: str  # YYYY-MM-DD
    venue: str | None
    url: str
    sources: list[str] = field(default_factory=list)
    title_key: str = ""


# ===== ID の正規化 =====

def normalize_arxiv_id(raw: str) -> str:
    """arXiv ID からURLの接頭辞とバージョンを除く（例: http://arxiv.org/abs/2401.01234v2 → 2401.01234）"""
    value = raw.strip()
    m = _ARXIV_URL.search(value)
    if m:
        value = m.group(1)
    value = value.removeprefix("arXiv:").removeprefix("arxiv:")
    return _ARXIV_VERSION.sub("", value)


def normalize_doi(raw: str | None) -> str | None:
    """DOI から https://doi.org/ などの接頭辞を除き、小文字にする。空なら None"""
    if not raw:
        return None
    value = _DOI_PREFIX.sub("", raw.strip()).strip().lower()
    return value or None


def arxiv_id_from_doi(doi: str | None) -> str | None:
    """arXiv の DOI（10.48550/arxiv.<ID>）なら ID を返す。それ以外は None"""
    if not doi:
        return None
    m = _ARXIV_DOI.match(doi)
    return normalize_arxiv_id(m.group(1)) if m else None


def arxiv_id_from_url(url: str | None) -> str | None:
    """arxiv.org の abs / pdf の URL なら ID を返す。それ以外は None"""
    if not url:
        return None
    m = _ARXIV_URL.search(url)
    return normalize_arxiv_id(m.group(1)) if m else None


def make_paper_id(
    doi: str | None = None,
    arxiv_id: str | None = None,
    openalex_id: str | None = None,
) -> str:
    """主キーを決める

    1. DOI があれば doi:<小文字のDOI>。ただし arXiv の DOI なら arxiv:<ID>
    2. arXiv ID があれば arxiv:<バージョンなしID>
    3. どちらもなければ openalex:<W...>（SPEC にない場合の補い）
    """
    d = normalize_doi(doi)
    if d:
        aid = arxiv_id_from_doi(d)
        return f"arxiv:{aid}" if aid else f"doi:{d}"
    if arxiv_id:
        return f"arxiv:{normalize_arxiv_id(arxiv_id)}"
    if openalex_id:
        return f"openalex:{openalex_id.rsplit('/', 1)[-1]}"
    raise ValueError("DOI・arXiv ID・OpenAlex ID のいずれも無いため paper_id を決められません")


def _id_priority(paper_id: str) -> int:
    return _ID_PRIORITY.get(paper_id.split(":", 1)[0], len(_ID_PRIORITY))


# ===== テキストの正規化 =====

def clean_text(raw: str | None) -> str:
    """HTML タグと HTML エンティティを除き、改行や連続する空白を1つの空白にまとめる"""
    if not raw:
        return ""
    text = html.unescape(_HTML_TAG.sub(" ", raw))
    return " ".join(text.split())


def make_title_key(title: str) -> str:
    """重複判定用のキー。小文字化し、英数字以外を除く"""
    text = unicodedata.normalize("NFKC", title).lower()
    return re.sub(r"[^a-z0-9]", "", text)


def build_paper(
    *,
    paper_id: str,
    title: str | None,
    abstract: str | None,
    authors: list[str],
    published_date: str,
    venue: str | None,
    url: str,
    source: str,
) -> Paper:
    """取得元のデータから Paper を作る（テキストの整形と title_key の計算を行う）"""
    clean_title = clean_text(title)
    return Paper(
        paper_id=paper_id,
        title=clean_title,
        abstract=clean_text(abstract),
        authors=[a for a in (clean_text(x) for x in authors) if a][:MAX_AUTHORS],
        published_date=published_date,
        venue=clean_text(venue) or None,
        url=url,
        sources=[source],
        title_key=make_title_key(clean_title),
    )


# ===== 期間 =====

def lookback_start(today: date, years: int) -> date:
    """today から years 年さかのぼった日（2月29日は前年以前に無ければ2月28日にする）"""
    try:
        return today.replace(year=today.year - years)
    except ValueError:
        return today.replace(year=today.year - years, day=28)


def is_within(published_date: str, since: date, until: date) -> bool:
    """公開日（YYYY-MM-DD）が since 以上 until 以下か。日付として読めなければ False"""
    try:
        d = date.fromisoformat(published_date)
    except ValueError:
        return False
    return since <= d <= until


# ===== 重複排除 =====

def deduplicate(papers: list[Paper]) -> list[Paper]:
    """paper_id と title_key の両方で重複を除き、重複した論文の情報をまとめる

    - 重複した場合、取得元（sources）は和集合にする
    - paper_id は優先度の高いもの（doi > arxiv > openalex）を残す
    - 片方にしか無い値（アブストラクト、掲載先）は補う
    - 出力の順序は、最初に現れた順
    """
    merged: list[Paper] = []
    by_id: dict[str, int] = {}
    by_title: dict[str, int] = {}

    for paper in papers:
        index = by_id.get(paper.paper_id)
        if index is None and paper.title_key:
            # title_key が空（英数字を含まないタイトル）の場合は、タイトルで重複判定しない
            index = by_title.get(paper.title_key)

        if index is None:
            index = len(merged)
            merged.append(replace(paper, sources=list(paper.sources), authors=list(paper.authors)))
        else:
            merged[index] = _merge(merged[index], paper)

        current = merged[index]
        by_id[current.paper_id] = index
        by_id[paper.paper_id] = index
        if current.title_key:
            by_title[current.title_key] = index

    return merged


def _merge(a: Paper, b: Paper) -> Paper:
    """同じ論文の2つのレコードをまとめる"""
    primary, other = (b, a) if _id_priority(b.paper_id) < _id_priority(a.paper_id) else (a, b)
    return replace(
        primary,
        abstract=primary.abstract or other.abstract,
        authors=list(primary.authors or other.authors),
        venue=primary.venue or other.venue,
        sources=sorted(set(a.sources) | set(b.sources)),
        title_key=primary.title_key or other.title_key,
    )
