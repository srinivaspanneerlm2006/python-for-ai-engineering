"""Source: books.toscrape.com, a static HTML site (M2).

Decision tree (roadmap 2.4): no API, but the data IS in the server's HTML, so
httpx + BeautifulSoup is enough (no browser).

The HTML is a TREE (the DOM). One book on a listing page:

    article.product_pod                          <- one box per book
    ├── div.image_container > a > img[src]       <- cover image (relative URL)
    ├── p.star-rating.Three                      <- rating is a CLASS NAME, not a number
    ├── h3 > a[href][title="A Light in the Attic"]  "A Light in the ..."   <- text is cut!
    └── div.product_price
        ├── p.price_color      "£51.77"
        └── p.instock.availability  "In stock"

CSS selectors are addresses in that tree:
    "article.product_pod"  every <article> with class product_pod
    "h3 a"                 an <a> anywhere inside an <h3>
    "p.price_color"        a <p> with class price_color

We search INSIDE each book box, so a title can never be paired with another
book's price. Regex on the raw HTML could not promise that.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from web_scraper.errors import ParseError
from web_scraper.fetching import Fetcher
from web_scraper.models import Book, validate_record

START_URL = "https://books.toscrape.com/catalogue/page-1.html"
RATING_WORDS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}


@dataclass(frozen=True, slots=True)
class BookPage:
    url: str
    books: tuple[Book, ...]
    next_url: str | None  # absolute URL of the "next" page, None on the last page
    rejected: tuple[str, ...] = ()


# ---------------- normalizers: messy text -> clean values ----------------


def parse_price(text: str) -> Decimal:
    """'£51.77' -> Decimal('51.77'). Decimal, never float: money must be exact."""
    cleaned = text.strip().removeprefix("£").replace(",", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        raise ParseError(f"price {text!r} is not a number") from None


def parse_rating(classes: list[str]) -> int:
    """['star-rating', 'Three'] -> 3. Returns 0 when unknown, so the Book model rejects it."""
    return next((RATING_WORDS[c] for c in classes if c in RATING_WORDS), 0)


def _one(parent: Tag, selector: str, where: str) -> Tag:
    """Exactly the element we expect, or a ParseError naming the selector (schema drift)."""
    node = parent.select_one(selector)
    if node is None:
        raise ParseError(f"{where}: nothing matches CSS selector {selector!r}")
    return node


def _attr(node: Tag, name: str, where: str) -> str:
    value = node.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ParseError(f"{where}: <{node.name}> has no {name!r} attribute")
    return value.strip()


# ---------------- parser: HTML text -> BookPage ----------------


def _book_data(box: Tag, page_url: str, where: str) -> dict[str, object]:
    link = _one(box, "h3 a", where)
    rating_node = _one(box, "p.star-rating", where)
    # BeautifulSoup gives multi-valued attributes like class as a list: ["star-rating", "Three"]
    classes = [str(c) for c in rating_node.get_attribute_list("class")]
    return {
        # the visible text is cut ("A Light in the ..."), the title ATTRIBUTE is complete
        "title": _attr(link, "title", where),
        # relative links ("a-light-in-the-attic_1000/index.html") -> absolute, based on this page
        "url": urljoin(page_url, _attr(link, "href", where)),
        "price": parse_price(_one(box, "p.price_color", where).get_text()),
        "rating": parse_rating(classes),
        "in_stock": "in stock" in _one(box, "p.availability", where).get_text().lower(),
        "image_url": urljoin(page_url, _attr(_one(box, "img", where), "src", where)),
    }


def parse_book_page(html: str, page_url: str) -> BookPage:
    """HTML of one listing page -> BookPage. `page_url` resolves the relative links."""
    soup = BeautifulSoup(html, "html.parser")  # html.parser: built into Python, no C compiler
    boxes = soup.select("article.product_pod")
    if not boxes:
        raise ParseError(f"{page_url}: no 'article.product_pod' boxes (did the layout change?)")
    books: list[Book] = []
    rejected: list[str] = []
    for i, box in enumerate(boxes):
        where = f"{page_url} book[{i}]"
        book, reason = validate_record(Book, _book_data(box, page_url, where), where)
        if book is not None:
            books.append(book)
        else:
            rejected.append(reason or where)
    next_link = soup.select_one("li.next a")
    next_url = urljoin(page_url, _attr(next_link, "href", "next link")) if next_link else None
    return BookPage(page_url, tuple(books), next_url, tuple(rejected))


# ---------------- fetching: follow "next" links (a crawler, M3) ----------------


def iter_book_pages(
    fetcher: Fetcher, start_url: str = START_URL, *, max_pages: int = 100
) -> Iterator[BookPage]:
    """Yield listing pages, following the "next" link until there is none.

    `seen` stops a loop if a site ever links back to a page we already visited.
    """
    url: str | None = start_url
    seen: set[str] = set()
    while url is not None and len(seen) < max_pages:
        if url in seen:
            raise ParseError(f"pagination loop: {url} was already visited")
        seen.add(url)
        html, final_url = fetcher.get_html(url)
        page = parse_book_page(html, final_url)
        yield page
        url = page.next_url
