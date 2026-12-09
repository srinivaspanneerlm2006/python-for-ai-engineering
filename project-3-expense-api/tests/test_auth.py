"""M4: sign up, log in, tokens (runs on memory AND PostgreSQL)."""

import base64
import json
import warnings
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from conftest import PASSWORD, TEST_SETTINGS, new_app
from fastapi.testclient import TestClient

from expense_api.config import Settings
from expense_api.main import create_app
from expense_api.repository import Storage, memory_storage
from expense_api.security import TokenService, default_password_hasher

SECRET = TEST_SETTINGS.jwt_secret.get_secret_value()  # type: ignore[union-attr]
TEA = {"kind": "expense", "amount": "15.50", "category": "food"}


def register(anon: TestClient, email: str, password: str = PASSWORD) -> dict[str, object]:
    response = anon.post("/auth/register", json={"email": email, "password": password})
    assert response.status_code == 201, response.text
    data: dict[str, object] = response.json()
    return data


def log_in(anon: TestClient, email: str, password: str = PASSWORD):  # type: ignore[no-untyped-def]
    return anon.post("/auth/token", data={"username": email, "password": password})


# ---------------- sign up ----------------


def test_register_returns_the_user_without_any_password(anon: TestClient) -> None:
    response = anon.post("/auth/register", json={"email": "Sri@Example.com", "password": PASSWORD})
    assert response.status_code == 201
    assert response.json() == {"id": 1, "email": "sri@example.com"}  # lower-cased
    assert "password" not in response.text and "argon2" not in response.text


def test_password_is_stored_as_an_argon2_hash(anon: TestClient, storage: Storage) -> None:
    register(anon, "sri@example.com")
    user = storage.users.by_email("sri@example.com")
    assert user is not None
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash


def test_same_password_gives_different_hashes(anon: TestClient, storage: Storage) -> None:
    register(anon, "a@example.com")
    register(anon, "b@example.com")
    a, b = storage.users.by_email("a@example.com"), storage.users.by_email("b@example.com")
    assert a is not None and b is not None and a.password_hash != b.password_hash  # salt


def test_email_is_unique_ignoring_case(anon: TestClient) -> None:
    register(anon, "sri@example.com")
    again = anon.post("/auth/register", json={"email": "SRI@example.com", "password": PASSWORD})
    assert again.status_code == 409
    assert again.json()["type"] == "/problems/conflict"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"email": "not-an-email", "password": PASSWORD}, "body.email"),
        ({"email": "a@example.com", "password": "short"}, "body.password"),
        ({"email": "a@example.com", "password": "x" * 129}, "body.password"),
        ({"email": "a@example.com"}, "body.password"),
        ({"email": "a@example.com", "password": PASSWORD, "admin": True}, "body.admin"),
    ],
)
def test_bad_sign_up_is_422(anon: TestClient, body: dict[str, object], field: str) -> None:
    response = anon.post("/auth/register", json=body)
    assert response.status_code == 422
    assert field in {e["field"] for e in response.json()["errors"]}


def test_rejected_password_is_not_echoed_back(anon: TestClient) -> None:
    response = anon.post("/auth/register", json={"email": "a@example.com", "password": "hunter2"})
    assert response.status_code == 422 and "hunter2" not in response.text


# ---------------- log in ----------------


def test_login_gives_a_bearer_token(anon: TestClient) -> None:
    user = register(anon, "sri@example.com")
    response = log_in(anon, "SRI@example.com ")  # email case and spaces do not matter
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == 30 * 60
    claims = jwt.decode(body["access_token"], SECRET, algorithms=["HS256"])
    assert claims["sub"] == str(user["id"]) and claims["exp"] - claims["iat"] == 30 * 60


def test_token_payload_is_readable_so_it_holds_no_secrets(anon: TestClient) -> None:
    register(anon, "sri@example.com")
    token = log_in(anon, "sri@example.com").json()["access_token"]
    payload = token.split(".")[1]
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert set(decoded) == {"sub", "iat", "exp"}  # no email, no password, no hash


def test_wrong_password_and_unknown_email_look_identical(anon: TestClient) -> None:
    register(anon, "sri@example.com")
    wrong_password = log_in(anon, "sri@example.com", "not the password")
    unknown_email = log_in(anon, "nobody@example.com")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()
    assert wrong_password.json()["detail"] == "Incorrect email or password"
    assert wrong_password.headers["www-authenticate"] == "Bearer"


def test_me(client: TestClient, anon: TestClient) -> None:
    assert client.get("/auth/me").json() == {"id": 1, "email": "sri@example.com"}
    assert anon.get("/auth/me").status_code == 401


# ---------------- every data route needs a login ----------------

PROTECTED = [
    ("get", "/transactions"),
    ("post", "/transactions"),
    ("get", "/transactions/1"),
    ("patch", "/transactions/1"),
    ("delete", "/transactions/1"),
    ("get", "/budgets"),
    ("put", "/budgets/2026-12/food"),
    ("delete", "/budgets/2026-12/food"),
    ("get", "/summary"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_data_routes_need_a_login(anon: TestClient, method: str, path: str) -> None:
    response = anon.request(method, path, json={})
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["type"] == "/problems/unauthorized"


def test_health_and_categories_stay_public(anon: TestClient) -> None:
    assert anon.get("/health").status_code == 200
    assert anon.get("/categories").status_code == 200


# ---------------- bad tokens ----------------


def forged(claims: dict[str, object], secret: str = SECRET, algorithm: str = "HS256") -> str:
    with warnings.catch_warnings():  # PyJWT warns that HS512 wants a 64-byte key: test-only
        warnings.simplefilter("ignore", jwt.warnings.InsecureKeyLengthWarning)
        return jwt.encode(claims, secret, algorithm=algorithm)


def now() -> datetime:
    return datetime.now(UTC)


@pytest.mark.parametrize(
    "token",
    [
        "garbage",
        "a.b.c",
        forged({"sub": "1", "iat": now(), "exp": now() + timedelta(hours=1)}, secret="x" * 40),
        forged({"sub": "1", "iat": now(), "exp": now() + timedelta(hours=1)}, algorithm="HS512"),
        forged({"sub": "1", "iat": now()}),  # no expiry
        forged({"sub": "abc", "iat": now(), "exp": now() + timedelta(hours=1)}),
        forged({"sub": "999", "iat": now(), "exp": now() + timedelta(hours=1)}),  # no such user
    ],
    ids=["garbage", "not-jwt", "wrong-secret", "other-alg", "no-exp", "bad-sub", "no-user"],
)
def test_bad_tokens_are_401(client: TestClient, token: str) -> None:
    response = client.get("/transactions", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_unsigned_alg_none_token_is_refused(client: TestClient) -> None:
    """The classic JWT attack: {"alg": "none"} and no signature at all."""
    header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    exp = int((now() + timedelta(hours=1)).timestamp())
    body = json.dumps({"sub": "1", "iat": exp - 60, "exp": exp}).encode()
    payload = base64.urlsafe_b64encode(body).rstrip(b"=").decode()
    response = client.get("/transactions", headers={"Authorization": f"Bearer {header}.{payload}."})
    assert response.status_code == 401


def test_changing_the_user_id_breaks_the_signature(client: TestClient, other: TestClient) -> None:
    """Sri edits her token's payload to say she is user 2 (Amma). The signature no longer fits."""
    header, payload, signature = client.headers["Authorization"].removeprefix("Bearer ").split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["sub"] = "2"
    evil = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    response = client.get(
        "/auth/me", headers={"Authorization": f"Bearer {header}.{evil}.{signature}"}
    )
    assert response.status_code == 401


def test_expired_token(client: TestClient) -> None:
    an_hour_ago = now() - timedelta(hours=1)
    old = TokenService(SECRET, 30, now=lambda: an_hour_ago).issue(1)
    response = client.get("/transactions", headers={"Authorization": f"Bearer {old}"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Your login has expired. Log in again."


# ---------------- configuration ----------------


def test_real_hasher_is_strong_argon2id() -> None:
    hashed = default_password_hasher().hash("whatever password")
    assert hashed.startswith("$argon2id$") and "m=65536,t=3,p=4" in hashed


def test_jwt_secret_is_required_with_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    # CI sets JWT_SECRET as an environment variable; remove it, or this test sees a secret.
    monkeypatch.delenv("JWT_SECRET", raising=False)
    no_secret = Settings(_env_file=None, postgres_password="x")  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="JWT_SECRET is not set"):
        create_app(settings=no_secret)


def test_memory_storage_works_without_a_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JWT_SECRET", raising=False)
    no_secret = Settings(_env_file=None, expense_api_storage="memory")  # type: ignore[call-arg]
    with TestClient(new_app(memory_storage(), settings=no_secret)) as anon:
        register(anon, "sri@example.com")
        assert log_in(anon, "sri@example.com").status_code == 200


def test_short_secret_is_rejected() -> None:
    with pytest.raises(ValueError, match="jwt_secret"):
        Settings(_env_file=None, jwt_secret="too-short")  # type: ignore[call-arg]
