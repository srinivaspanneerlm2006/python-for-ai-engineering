"""Records: the clean, validated shape of everything we scrape (Pydantic models).

Why Pydantic? Web data is untrusted. A model declares the rules once:

    class Book(Record):
        rating: int = Field(ge=1, le=5)

and Book(rating=7, ...) raises pydantic.ValidationError that names the field.
Compared to the hand-written checks in M1 (quotes_api._require), the rules
live next to the field, and FastAPI (Project 3) uses the very same models.

Two kinds of "bad data", handled differently:
  - the page STRUCTURE changed (a key/tag is missing everywhere) -> ParseError,
    stop loudly: the parser needs fixing (schema drift).
  - ONE record has a bad VALUE (rating 7, empty title)          -> that record is
    rejected and reported, the rest of the page is still saved.

Every record has `key`: the identity used to find duplicates (M3/M5).
"""

import hashlib
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError


def _web_url(value: str) -> str:
    if not value.startswith(("https://", "http://")):
        raise ValueError(f"must be an absolute http(s) URL, got {value!r}")
    return value


WebUrl = Annotated[str, AfterValidator(_web_url)]
NonEmpty = Annotated[str, Field(min_length=1)]


class Record(BaseModel):
    # frozen: records cannot change after validation; extra="forbid": typos in field names fail
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    @property
    def key(self) -> str:
        raise NotImplementedError


class Author(Record):
    name: NonEmpty
    slug: NonEmpty
    profile_url: WebUrl


class Quote(Record):
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    author: Author
    tags: tuple[NonEmpty, ...] = ()

    @property
    def key(self) -> str:
        # The same quote appears on the API and on the JS page: same key -> one row.
        digest = hashlib.sha1(self.text.casefold().encode()).hexdigest()[:12]
        return f"{self.author.slug}:{digest}"


class Book(Record):
    title: NonEmpty
    url: WebUrl
    price: Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
    currency: Literal["GBP"] = "GBP"
    rating: Annotated[int, Field(ge=1, le=5)]
    in_stock: bool
    image_url: WebUrl

    @property
    def key(self) -> str:
        return self.url


class Paper(Record):
    arxiv_id: Annotated[str, Field(pattern=r"^([a-z-]+(\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})$")]
    version: Annotated[int, Field(ge=1)]
    title: NonEmpty
    authors: Annotated[tuple[NonEmpty, ...], Field(min_length=1)]
    summary: NonEmpty  # the abstract
    published: datetime  # first version
    updated: datetime  # latest version
    primary_category: NonEmpty
    categories: tuple[str, ...]
    abs_url: WebUrl
    pdf_url: WebUrl

    @property
    def key(self) -> str:
        return self.arxiv_id


SOURCE_MODELS: dict[str, type[Record]] = {
    "quotes": Quote,
    "quotes-js": Quote,
    "books": Book,
    "arxiv": Paper,
}


def validate_record[R: Record](
    model: type[R], data: dict[str, object], where: str
) -> tuple[R | None, str | None]:
    """(record, None) when valid, (None, reason) when one value breaks a rule.

    The reason names the place and the field, e.g.
    "page 3 item 7: rating: Input should be less than or equal to 5".
    """
    try:
        return model.model_validate(data), None
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'record'}: {e['msg']}" for e in error.errors()
        )
        return None, f"{where}: {problems}"
