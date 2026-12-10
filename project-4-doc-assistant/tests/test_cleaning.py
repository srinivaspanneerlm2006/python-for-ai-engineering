import pytest

from doc_assistant.cleaning import clean_text


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("embed-\nding model", "embedding model"),  # hyphen at a line end joins the word
        ("well-known idea", "well-known idea"),  # a real hyphen stays
        ("one line\nsame paragraph", "one line same paragraph"),
        ("para one\n\n\n  para two", "para one\n\npara two"),
        ("too    many\tspaces here", "too many spaces here"),
        ("ﬁnd the oﬃce", "find the office"),  # ﬁ / ﬃ ligatures from PDFs
        ("nul\x00 and bell\x07 gone", "nul and bell gone"),
        ("windows\r\nline\r\n\r\nends", "windows line\n\nends"),
        ("  \n\n \t ", ""),
    ],
)
def test_clean_text(raw: str, clean: str) -> None:
    assert clean_text(raw) == clean


def test_cleaning_twice_changes_nothing() -> None:
    once = clean_text("A messy-\nline\n\n\nwith   gaps\x00")
    assert clean_text(once) == once
