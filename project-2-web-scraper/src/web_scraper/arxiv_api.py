"""Source: arXiv's official search API (https://export.arxiv.org/api/query).

Decision tree (roadmap 2.4): an official API exists, so we use it instead of
scraping arxiv.org's HTML pages. The API answers in Atom XML, not JSON.

XML in one minute
-----------------
XML is a tree of tags, like HTML but strict (every tag must be closed):

    <feed xmlns="http://www.w3.org/2005/Atom">         <- root
      <opensearch:totalResults>3278</...>               <- child
      <entry>                                           <- one paper
        <title>Agentic-Grep: ...</title>
        <author><name>Yicheng Tao</name></author>
      </entry>
    </feed>

`xmlns` gives every tag a namespace (a long URL) so that tags from different
standards cannot clash. ElementTree writes a namespaced tag as
"{http://www.w3.org/2005/Atom}title", so we keep a short prefix map (NS).

arXiv terms of use: no more than one request every 3 seconds, one connection
at a time. The rate limiter in fetching.py enforces that.
"""

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from web_scraper.errors import ParseError
from web_scraper.fetching import Fetcher
from web_scraper.models import Paper, validate_record

API_URL = "https://export.arxiv.org/api/query"
MAX_PAGE_SIZE = 50  # we choose small pages to be polite; the API allows more
NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
    "arxiv": "http://arxiv.org/schemas/atom",
}
Sort = Literal["recent", "relevance"]
SORT_PARAMS: dict[str, tuple[str, str]] = {
    "recent": ("submittedDate", "descending"),
    "relevance": ("relevance", "descending"),
}
# "cs.AI", "cs.CL", "stat.ML", "math" ...
CATEGORY_RE = re.compile(r"[a-z-]+(\.[A-Za-z-]+)?")
# ".../abs/2612.13150v1" or old style ".../abs/cs/0112017v2"
ABS_ID_RE = re.compile(r"/abs/(?P<id>.+?)(?:v(?P<version>\d+))?$")


@dataclass(frozen=True, slots=True)
class PaperPage:
    total_results: int  # how many papers match in total
    start: int  # offset of the first paper in this page
    papers: tuple[Paper, ...]
    entries: int  # entries in the XML (valid + rejected)
    rejected: tuple[str, ...] = ()  # one reason per entry that failed validation


# ---------------- request side: topic text -> API parameters ----------------


def build_search_query(topic: str, category: str | None = None) -> str:
    """Topic text (+ optional category) -> arXiv search syntax.

    ("retrieval augmented generation", "cs.AI")
        -> 'all:"retrieval augmented generation" AND cat:cs.AI'

    Quotes make a phrase search (the words together, in order). We strip quotes
    from the user's text so they cannot break the phrase or inject operators.
    """
    words = " ".join(topic.replace('"', " ").split())
    if not words:
        raise ValueError("topic must not be empty")
    if len(words) > 200:
        raise ValueError("topic is too long (max 200 characters)")
    query = f'all:"{words}"' if " " in words else f"all:{words}"
    if category:
        if not CATEGORY_RE.fullmatch(category):
            raise ValueError(f"{category!r} is not an arXiv category like cs.AI or stat.ML")
        query += f" AND cat:{category}"
    return query


def search_params(
    topic: str, category: str | None = None, *, start: int = 0, limit: int = 10,
    sort: Sort = "recent",
) -> dict[str, str | int]:  # fmt: skip
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    if start < 0:
        raise ValueError("start must be 0 or more")
    sort_by, order = SORT_PARAMS[sort]
    return {
        "search_query": build_search_query(topic, category),
        "start": start,
        "max_results": limit,
        "sortBy": sort_by,
        "sortOrder": order,
    }


# ---------------- response side: XML bytes -> PaperPage ----------------


def _one_line(text: str | None) -> str:
    """arXiv titles/abstracts contain hard line breaks and double spaces."""
    return " ".join((text or "").split())


def _required_text(parent: ET.Element, path: str, where: str) -> str:
    node = parent.find(path, NS)
    if node is None or not _one_line(node.text):
        raise ParseError(f"{where}: missing <{path}>")
    return _one_line(node.text)


def _parse_time(text: str, where: str) -> datetime:
    try:
        return datetime.fromisoformat(text)  # "2026-12-08T13:18:06Z" (Z = UTC)
    except ValueError:
        raise ParseError(f"{where}: bad date {text!r}") from None


def _entry_data(entry: ET.Element, where: str) -> dict[str, object]:
    """Read one <entry> into plain values. Missing STRUCTURE -> ParseError; values are
    checked afterwards by the Paper model."""
    entry_id = _required_text(entry, "atom:id", where)
    match = ABS_ID_RE.search(entry_id)
    if match is None:
        raise ParseError(f"{where}: unexpected id {entry_id!r}")
    authors = tuple(_one_line(n.text) for n in entry.findall("atom:author/atom:name", NS))
    links = {
        (link.get("title") or link.get("rel") or ""): link.get("href", "")
        for link in entry.findall("atom:link", NS)
    }
    abs_url = links.get("alternate") or f"https://arxiv.org/abs/{match['id']}"
    primary = entry.find("arxiv:primary_category", NS)
    categories = tuple(c.get("term", "") for c in entry.findall("atom:category", NS))
    return {
        "arxiv_id": match["id"],
        "version": int(match["version"] or 1),
        "title": _required_text(entry, "atom:title", where),
        "authors": authors,
        "summary": _required_text(entry, "atom:summary", where),
        "published": _parse_time(_required_text(entry, "atom:published", where), where),
        "updated": _parse_time(_required_text(entry, "atom:updated", where), where),
        "primary_category": (primary.get("term", "") if primary is not None else "")
        or (categories[0] if categories else ""),
        "categories": categories,
        "abs_url": abs_url,
        "pdf_url": links.get("pdf") or abs_url.replace("/abs/", "/pdf/"),
    }


def parse_feed(xml_bytes: bytes) -> PaperPage:
    """Atom XML -> PaperPage, or ParseError that says exactly what is wrong.

    Safety: Python's XML parser (expat >= 2.4) refuses "billion laughs" entity
    bombs, and ElementTree never downloads external files referenced by the XML.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as error:
        raise ParseError(f"arXiv response is not valid XML: {error}") from None
    if root.tag != f"{{{NS['atom']}}}feed":
        raise ParseError(f"Expected an Atom <feed>, got <{root.tag}>")

    entries = root.findall("atom:entry", NS)
    # arXiv reports bad queries as a single entry whose id points at /api/errors.
    for entry in entries:
        if "/api/errors" in (entry.findtext("atom:id", "", NS)):
            raise ParseError(
                f"arXiv API error: {_one_line(entry.findtext('atom:summary', '', NS))}"
            )

    try:
        total = int(root.findtext("opensearch:totalResults", "", NS))
        start = int(root.findtext("opensearch:startIndex", "0", NS) or 0)
    except ValueError:
        raise ParseError("feed: missing or bad <opensearch:totalResults>") from None
    papers: list[Paper] = []
    rejected: list[str] = []
    for i, entry in enumerate(entries):
        where = f"feed.entry[{i}]"
        paper, reason = validate_record(Paper, _entry_data(entry, where), where)
        if paper is not None:
            papers.append(paper)
        else:
            rejected.append(reason or where)
    return PaperPage(total, start, tuple(papers), len(entries), tuple(rejected))


# ---------------- fetching: one page, or all pages as a generator ----------------


def fetch_paper_page(
    fetcher: Fetcher, topic: str, category: str | None = None, *, start: int = 0,
    limit: int = 10, sort: Sort = "recent",
) -> PaperPage:  # fmt: skip
    params = search_params(topic, category, start=start, limit=limit, sort=sort)
    return parse_feed(fetcher.get_xml(API_URL, params))


def iter_papers(
    fetcher: Fetcher, topic: str, category: str | None = None, *, max_results: int = 50,
    sort: Sort = "recent",
) -> Iterator[PaperPage]:  # fmt: skip
    """Yield pages of up to MAX_PAGE_SIZE papers until `max_results` or the end.

    A generator: the next page is fetched only when the caller asks for it, and
    the fetcher waits 3 seconds between arXiv calls (their terms of use).
    """
    if max_results < 1:
        raise ValueError("max_results must be at least 1")
    start = 0
    while start < max_results:
        page = fetch_paper_page(
            fetcher, topic, category, start=start,
            limit=min(MAX_PAGE_SIZE, max_results - start), sort=sort,
        )  # fmt: skip
        yield page
        start += page.entries
        if page.entries == 0 or start >= page.total_results:
            return  # no more matches
