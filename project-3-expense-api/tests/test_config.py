"""Settings come from the environment, and the password never leaks into logs."""

import pytest

from expense_api.config import Settings
from expense_api.main import create_app


def test_environment_variables_win(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_PORT", "6000")
    monkeypatch.setenv("POSTGRES_PASSWORD", "s3cret/with@odd:chars")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.postgres_port == 6000
    url = settings.database_url()
    assert url.port == 6000
    assert url.password == "s3cret/with@odd:chars"  # special characters survive
    assert "s3cret" not in str(url)  # str() hides the password
    assert "s3cret" not in repr(settings)  # SecretStr: '**********'


def test_missing_password_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD is not set"):
        settings.database_url()


def test_bad_port_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_PORT", "not-a-number")
    with pytest.raises(ValueError, match="postgres_port"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_memory_storage_needs_no_database() -> None:
    app = create_app(settings=Settings(_env_file=None, expense_api_storage="memory"))  # type: ignore[call-arg]
    assert app.state.services.storage.name == "memory"
