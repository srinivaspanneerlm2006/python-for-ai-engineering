import pytest

from expense_tracker.errors import ValidationError
from expense_tracker.money import format_paise, paise_to_text, parse_amount


@pytest.mark.parametrize(
    ("text", "expected"),
    [("125.50", 12550), ("1", 100), ("0.01", 1), ("1,250.75", 125075), (" 99.9 ", 9990)],
)
def test_parse_amount_valid(text: str, expected: int) -> None:
    assert parse_amount(text) == expected


@pytest.mark.parametrize("text", ["0", "-5", "abc", "", "10.123", "NaN", "Infinity", "1e20"])
def test_parse_amount_rejects_invalid(text: str) -> None:
    with pytest.raises(ValidationError):
        parse_amount(text)


def test_integer_paise_avoid_float_rounding_error() -> None:
    assert 0.1 + 0.2 != 0.3  # the float problem
    assert parse_amount("0.1") + parse_amount("0.2") == parse_amount("0.3")


@pytest.mark.parametrize(
    ("paise", "expected"),
    [(12550, "₹125.50"), (5, "₹0.05"), (0, "₹0.00"), (12345678, "₹123,456.78"), (-150, "-₹1.50")],
)
def test_format_paise(paise: int, expected: str) -> None:
    assert format_paise(paise) == expected


def test_paise_to_text_round_trips_through_parse_amount() -> None:
    for paise in (1, 99, 100, 12550, 123456789):
        assert parse_amount(paise_to_text(paise)) == paise
