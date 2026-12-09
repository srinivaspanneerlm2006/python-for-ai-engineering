"""M3: GET /transactions filters, sorting and paging (runs on memory AND PostgreSQL)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

ROWS = [
    ("2026-11-28", "expense", "food", "120.00", "Dinner"),
    ("2026-12-01", "expense", "food", "15.50", "tea"),
    ("2026-12-03", "expense", "transport", "250.00", "auto to office"),
    ("2026-12-05", "income", "salary", "45000.00", ""),
    ("2026-12-10", "expense", "food", "40.00", "TEA and snacks"),
    ("2026-12-12", "expense", "shopping", "999.00", "shirt 50% off"),
    ("2026-12-31", "expense", "rent", "12000.00", "december rent"),
    ("2027-01-01", "expense", "food", "20.00", "new year tea"),
]


@pytest.fixture
def filled(client: TestClient) -> TestClient:
    for day, kind, category, amount, note in ROWS:
        body = {"occurred_on": day, "kind": kind, "category": category,
                "amount": amount, "note": note}  # fmt: skip
        assert client.post("/transactions", json=body).status_code == 201
    return client


def notes(client: TestClient, **params: Any) -> list[str]:
    response = client.get("/transactions", params=params | {"limit": 100})
    assert response.status_code == 200, response.text
    return [t["note"] for t in response.json()["items"]]


def test_month_includes_first_and_last_day(filled: TestClient) -> None:
    december = notes(filled, month="2026-12")
    assert december == [
        "december rent",
        "shirt 50% off",
        "TEA and snacks",
        "",
        "auto to office",
        "tea",
    ]


def test_start_and_end_are_inclusive(filled: TestClient) -> None:
    assert notes(filled, start="2026-12-03", end="2026-12-10") == [
        "TEA and snacks",
        "",
        "auto to office",
    ]
    assert notes(filled, start="2026-12-31") == ["new year tea", "december rent"]
    assert notes(filled, end="2026-11-30") == ["Dinner"]


def test_kind_and_category(filled: TestClient) -> None:
    assert notes(filled, kind="income") == [""]
    assert notes(filled, category="food") == ["new year tea", "TEA and snacks", "tea", "Dinner"]


def test_filters_combine_with_and(filled: TestClient) -> None:
    assert notes(filled, category="food", month="2026-12", q="tea") == ["TEA and snacks", "tea"]


def test_text_search_ignores_case(filled: TestClient) -> None:
    assert notes(filled, q="TEA") == ["new year tea", "TEA and snacks", "tea"]


@pytest.mark.parametrize(("q", "expected"), [("50%", ["shirt 50% off"]), ("%", ["shirt 50% off"]),
                                             ("_", [])])  # fmt: skip
def test_text_search_treats_wildcards_literally(
    filled: TestClient, q: str, expected: list[str]
) -> None:
    """In SQL LIKE, % means "anything". A user typing % must not get every row back."""
    assert notes(filled, q=q) == expected


@pytest.mark.parametrize(
    ("sort", "first", "last"),
    [
        ("-occurred_on", "new year tea", "Dinner"),
        ("occurred_on", "Dinner", "new year tea"),
        ("-amount", "", "tea"),  # salary 45000 is the biggest
        ("amount", "tea", ""),
    ],
)
def test_sorting(filled: TestClient, sort: str, first: str, last: str) -> None:
    result = notes(filled, sort=sort)
    assert (result[0], result[-1]) == (first, last)


def test_total_counts_the_filter_not_the_page(filled: TestClient) -> None:
    page = filled.get("/transactions", params={"category": "food", "limit": 1, "offset": 1}).json()
    assert page["total"] == 4 and len(page["items"]) == 1
    assert page["items"][0]["note"] == "TEA and snacks"


def test_paging_walks_every_row_once(filled: TestClient) -> None:
    seen: list[int] = []
    for offset in range(0, 10, 3):
        page = filled.get("/transactions", params={"limit": 3, "offset": offset}).json()
        seen += [t["id"] for t in page["items"]]
    assert sorted(seen) == list(range(1, 9))


def test_no_match_is_an_empty_page_not_404(filled: TestClient) -> None:
    page = filled.get("/transactions", params={"q": "biryani"}).json()
    assert page["items"] == [] and page["total"] == 0


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"month": "2026-13"}, "query.month"),
        ({"month": "2026-1"}, "query.month"),
        ({"sort": "price"}, "query.sort"),
        ({"category": "pizza"}, "query.category"),
        ({"start": "2026-12-10", "end": "2026-12-01"}, "query"),
        ({"month": "2026-12", "start": "2026-12-01"}, "query"),
        ({"categry": "food"}, "query.categry"),  # typo is an error, not ignored
        ({"q": ""}, "query.q"),
    ],
)
def test_bad_filters_are_422(client: TestClient, params: dict[str, str], field: str) -> None:
    response = client.get("/transactions", params=params)
    assert response.status_code == 422
    assert field in {e["field"] for e in response.json()["errors"]}


def test_impossible_kind_and_category_is_a_rule_error(client: TestClient) -> None:
    response = client.get("/transactions", params={"kind": "income", "category": "food"})
    assert response.status_code == 422
    assert response.json()["type"] == "/problems/rule-violation"
