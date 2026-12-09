"""books.toscrape.com HTML parser (M2): real saved pages + small edited variants."""

from decimal import Decimal

import pytest
from conftest import make_fetcher, read_fixture, route_map

from web_scraper.books_html import (
    START_URL,
    iter_book_pages,
    parse_book_page,
    parse_price,
    parse_rating,
)
from web_scraper.config import Settings
from web_scraper.errors import ParseError

PAGE1 = read_fixture("books_page1.html")
PAGE50 = read_fixture("books_page50.html")
URL1 = "https://books.toscrape.com/catalogue/page-1.html"
URL50 = "https://books.toscrape.com/catalogue/page-50.html"
HTML = "text/html; charset=utf-8"


def test_parse_real_first_page() -> None:
    page = parse_book_page(PAGE1, URL1)
    assert len(page.books) == 20 and page.rejected == ()
    book = page.books[0]
    assert book.title == "A Light in the Attic"  # full title from the attribute
    assert book.price == Decimal("51.77")
    assert book.rating == 3 and book.in_stock is True
    assert book.url == "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
    assert book.image_url.startswith("https://books.toscrape.com/media/cache/")
    assert page.next_url == "https://books.toscrape.com/catalogue/page-2.html"
    # the visible text is cut, the attribute is not
    assert any(b.title.startswith("Tipping the Velvet") for b in page.books)
    assert {b.rating for b in page.books} == {1, 2, 3, 4, 5}


def test_last_page_has_no_next() -> None:
    page = parse_book_page(PAGE50, URL50)
    assert len(page.books) == 20 and page.next_url is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [("£51.77", Decimal("51.77")), (" £1,234.50 ", Decimal("1234.50")), ("0.00", Decimal("0"))],
)
def test_parse_price(text: str, expected: Decimal) -> None:
    assert parse_price(text) == expected


def test_parse_price_rejects_garbage() -> None:
    with pytest.raises(ParseError, match="not a number"):
        parse_price("free!")


def test_parse_rating() -> None:
    assert parse_rating(["star-rating", "Four"]) == 4
    assert parse_rating(["star-rating"]) == 0  # unknown -> model rejects it


def test_layout_change_is_a_loud_parse_error() -> None:
    with pytest.raises(ParseError, match="no 'article.product_pod' boxes"):
        parse_book_page(PAGE1.replace("product_pod", "product-card"), URL1)
    with pytest.raises(ParseError, match="'p.price_color'"):
        parse_book_page(PAGE1.replace('class="price_color"', 'class="price"', 1), URL1)


def test_one_bad_value_rejects_only_that_book() -> None:
    page = parse_book_page(PAGE1.replace("star-rating Three", "star-rating Seven", 1), URL1)
    assert len(page.books) == 19
    assert "book[0]: rating: Input should be greater than or equal to 1" in page.rejected[0]


def test_out_of_stock_is_false() -> None:
    page = parse_book_page(PAGE1.replace("In stock", "Out of stock", 1), URL1)
    assert page.books[0].in_stock is False


def test_crawler_follows_next_links(settings: Settings) -> None:
    page2_url = "https://books.toscrape.com/catalogue/page-2.html"
    page2 = PAGE50  # the last page: no next link
    fetcher = make_fetcher(
        route_map({URL1: (200, HTML, PAGE1), page2_url: (200, HTML, page2)}), settings
    )
    pages = list(iter_book_pages(fetcher, START_URL))
    assert [p.url for p in pages] == [URL1, page2_url]
    assert sum(len(p.books) for p in pages) == 40


def test_crawler_detects_a_loop(settings: Settings) -> None:
    looping = PAGE1.replace('href="page-2.html"', 'href="page-1.html"')
    fetcher = make_fetcher(route_map({URL1: (200, HTML, looping)}), settings)
    with pytest.raises(ParseError, match="pagination loop"):
        list(iter_book_pages(fetcher, START_URL))


def test_crawler_max_pages(settings: Settings) -> None:
    fetcher = make_fetcher(route_map({URL1: (200, HTML, PAGE1)}), settings)
    assert len(list(iter_book_pages(fetcher, START_URL, max_pages=1))) == 1
