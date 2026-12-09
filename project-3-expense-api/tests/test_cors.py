"""M5: CORS. Only the web front-ends we name may call the API from a browser."""

from collections.abc import Iterator

import pytest
from conftest import TEST_SETTINGS, new_app
from fastapi.testclient import TestClient

from expense_api.config import Settings

FRONTEND = "http://localhost:5173"
EVIL = "https://evil.example"


@pytest.fixture
def browser() -> Iterator[TestClient]:
    settings = TEST_SETTINGS.model_copy(update={"cors_origins": [FRONTEND]})
    with TestClient(new_app(settings=settings)) as client:
        yield client


def preflight(client: TestClient, origin: str):  # type: ignore[no-untyped-def]
    """What the browser asks BEFORE a POST with an Authorization header."""
    return client.options("/transactions", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    })  # fmt: skip


def test_preflight_from_our_frontend_is_allowed(browser: TestClient) -> None:
    response = preflight(browser, FRONTEND)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == FRONTEND
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
    assert response.headers["access-control-max-age"] == "600"


def test_preflight_from_another_site_is_refused(browser: TestClient) -> None:
    response = preflight(browser, EVIL)
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_real_requests_carry_the_header_only_for_our_frontend(browser: TestClient) -> None:
    ours = browser.get("/health", headers={"Origin": FRONTEND})
    assert ours.headers["access-control-allow-origin"] == FRONTEND
    assert "x-request-id" in ours.headers["access-control-expose-headers"].lower()
    theirs = browser.get("/health", headers={"Origin": EVIL})
    assert "access-control-allow-origin" not in theirs.headers


def test_errors_are_readable_by_our_frontend_too(browser: TestClient) -> None:
    """A 401 without CORS headers would show up in the page as a vague 'network error'."""
    response = browser.get("/transactions", headers={"Origin": FRONTEND})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == FRONTEND


def test_no_origins_configured_means_no_cross_origin_access(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": FRONTEND})
    assert "access-control-allow-origin" not in response.headers


def test_origins_come_from_a_comma_separated_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", " http://localhost:5173 , https://app.example.com ")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.cors_origins == ["http://localhost:5173", "https://app.example.com"]


@pytest.mark.parametrize(
    "bad", ["*", "https://app.example.com/", "app.example.com", "https://a.com/path", "ftp://x.com"]
)
def test_bad_origins_are_rejected(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("CORS_ORIGINS", bad)
    with pytest.raises(ValueError, match="is not an origin"):
        Settings(_env_file=None)  # type: ignore[call-arg]
