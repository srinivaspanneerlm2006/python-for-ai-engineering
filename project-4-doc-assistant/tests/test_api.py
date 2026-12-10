"""The HTTP API, end to end through FastAPI's TestClient, on the test database with the
offline fake embedder and LLM. No network, no Gemini."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from doc_assistant.api.app import create_app
from doc_assistant.api.deps import Services
from doc_assistant.api.problems import ApiError
from doc_assistant.api.routes import safe_name
from doc_assistant.documents import Document, Section
from doc_assistant.embeddings import FakeEmbedder
from doc_assistant.ingest import Ingestor
from doc_assistant.llm import FakeLLM, LLMError

FIXTURES = Path(__file__).parent / "fixtures" / "files"
PAPER = Document("arxiv:1", "arxiv", "Hyperbolic embeddings",
                 (Section("Embedding layers in hyperbolic space instead of Euclidean space."),),
                 {"url": "https://arxiv.org/abs/1"})  # fmt: skip
PROBLEM = "application/problem+json"


@pytest.fixture
def services(pg_sessions: sessionmaker[Session]) -> Services:
    Ingestor(pg_sessions, FakeEmbedder()).ingest([PAPER])
    return Services(pg_sessions, FakeEmbedder(), FakeLLM())


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    with TestClient(create_app(services)) as client:
        yield client


def offline_client(**changes: Any) -> TestClient:
    """An app whose database is unreachable: for routes that must fail before using it."""
    engine = create_engine("postgresql+psycopg://x:y@127.0.0.1:1/none")
    fields: dict[str, Any] = {"sessions": sessionmaker(engine), "embedder": FakeEmbedder(),
                              "llm": FakeLLM()} | changes  # fmt: skip
    return TestClient(create_app(Services(**fields)), raise_server_exceptions=False)


def events(body: str) -> list[tuple[str, Any]]:
    found = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            found.append((lines["event"], json.loads(lines["data"])))
    return found


# ---------- no database needed ----------


@pytest.mark.parametrize(
    ("sent", "stored"),
    [("notes.md", "notes.md"), ("../../etc/My Notes!.md", "My_Notes_.md"),
     ("C:\\Users\\me\\report.PDF", "report.PDF"), ("..hidden.txt", "hidden.txt")],
)  # fmt: skip
def test_upload_names_are_made_safe(sent: str, stored: str) -> None:
    assert safe_name(sent) == stored


@pytest.mark.parametrize("bad", ["", "photo.png", "script.sh", "..", "notes.md.exe"])
def test_unsupported_upload_names(bad: str) -> None:
    with pytest.raises(ApiError) as error:
        safe_name(bad)
    assert error.value.status == 415


def test_missing_key_gives_503_with_the_reason() -> None:
    reason = "GEMINI_API_KEY is not set. Put it in .env, or try offline with LLM=fake."
    client = offline_client(llm=None, problems=[reason])
    response = client.post("/ask", json={"question": "anything"})
    assert response.status_code == 503
    assert response.headers["content-type"] == PROBLEM
    assert response.json()["type"] == "/problems/model-unavailable"
    assert reason in response.json()["detail"]


def test_database_down_is_503_not_a_crash() -> None:
    response = offline_client().get("/health")
    assert response.status_code == 503
    assert response.json()["type"] == "/problems/database-unavailable"
    assert "postgresql" not in response.text  # no connection details leak


def test_invalid_body_lists_the_fields() -> None:
    response = offline_client().post("/search", json={"question": "", "k": 99, "mode": "magic"})
    assert response.status_code == 422
    fields = {e["field"] for e in response.json()["errors"]}
    assert fields == {"body.question", "body.k", "body.mode"}


def test_token_is_required_when_configured() -> None:
    client = offline_client(api_token=SecretStr("s3cret-token"))
    assert client.get("/documents").status_code == 401
    wrong = client.get("/documents", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401 and wrong.headers["www-authenticate"] == "Bearer"
    # The right token gets past the check (then fails on the unreachable database).
    right = client.get("/documents", headers={"Authorization": "Bearer s3cret-token"})
    assert right.status_code == 503
    assert client.get("/").status_code == 200  # the page itself is public


def test_too_large_is_refused_before_reading() -> None:
    response = offline_client().post(
        "/documents", content=b"x", headers={"Content-Length": str(30 * 1024 * 1024),
                                            "Content-Type": "multipart/form-data; boundary=b"},
    )  # fmt: skip
    assert response.status_code == 413


def test_page_and_security_headers() -> None:
    response = offline_client().get("/", headers={"X-Request-ID": "abc-123"})
    assert response.status_code == 200 and "<title>Document Assistant</title>" in response.text
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-request-id"] == "abc-123"
    evil = offline_client().get("/", headers={"X-Request-ID": "bad\nid"})
    assert evil.headers["x-request-id"] != "bad\nid"


def test_unknown_url_is_problem_json() -> None:
    response = offline_client().get("/nope")
    assert response.status_code == 404 and response.headers["content-type"] == PROBLEM


# ---------- with the test database ----------


@pytest.mark.postgres
def test_health(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body == {"status": "ok", "database": "ok", "documents": 1, "problems": [],
                    "embedder": "fake-bag-of-words", "llm": "fake-extractive"}  # fmt: skip


@pytest.mark.postgres
def test_search(client: TestClient) -> None:
    body = client.post("/search", json={"question": "hyperbolic space", "k": 3}).json()
    assert body["mode"] == "hybrid" and body["embedder"] == "fake-bag-of-words"
    [hit] = body["hits"]
    assert hit["document_key"] == "arxiv:1" and hit["url"] == "https://arxiv.org/abs/1"
    assert set(hit["ranks"]) == {"vector", "keyword"}


@pytest.mark.postgres
def test_ask(client: TestClient) -> None:
    body = client.post("/ask", json={"question": "hyperbolic embedding layers"}).json()
    assert body["status"] == "answered"
    assert body["text"] == "Embedding layers in hyperbolic space instead of Euclidean space. [1]"
    assert body["citations"] == [{"number": 1, "document_key": "arxiv:1", "page": None,
                                  "title": "Hyperbolic embeddings",
                                  "url": "https://arxiv.org/abs/1"}]  # fmt: skip
    assert body["model"] == "fake-extractive" and len(body["sources"]) == 1


@pytest.mark.postgres
def test_ask_stream_sends_text_then_the_checked_answer(client: TestClient) -> None:
    response = client.post("/ask/stream", json={"question": "hyperbolic embedding layers"})
    assert response.headers["content-type"].startswith("text/event-stream")
    found = events(response.text)
    assert {name for name, _ in found[:-1]} == {"text"}
    assert "".join(data for _, data in found[:-1]) == found[-1][1]["text"]
    assert found[-1][0] == "answer" and found[-1][1]["status"] == "answered"


@pytest.mark.postgres
def test_ask_stream_reports_model_failure_as_an_event(services: Services) -> None:
    class Broken:
        model = "broken"

        def generate(self, *args: Any, **kwargs: Any) -> Any:
            raise LLMError("Gemini stopped early (SAFETY)")

    services.llm = Broken()
    with TestClient(create_app(services)) as client:
        found = events(client.post("/ask/stream", json={"question": "hyperbolic"}).text)
        assert found == [("error", {"type": "/problems/model-error", "status": 502,
                                    "title": "The language model failed",
                                    "detail": "Gemini stopped early (SAFETY)"})]  # fmt: skip
        plain = client.post("/ask", json={"question": "hyperbolic"})
        assert plain.status_code == 502 and plain.json()["type"] == "/problems/model-error"


@pytest.mark.postgres
def test_upload_list_and_delete(client: TestClient) -> None:
    content = (FIXTURES / "notes" / "rag.md").read_bytes()
    first = client.post("/documents", files={"file": ("../My RAG.md", content, "text/markdown")})
    assert first.status_code == 201, first.text
    assert first.json()["key"] == "file:uploads/My_RAG.md"
    assert first.json()["outcome"] == "new" and first.json()["chunks_embedded"] >= 1
    again = client.post("/documents", files={"file": ("My RAG.md", content, "text/markdown")})
    assert again.status_code == 200 and again.json()["outcome"] == "unchanged"

    listing = client.get("/documents", params={"source": "file"}).json()
    assert listing["total"] == 1 and listing["items"][0]["url"] == "uploads/My_RAG.md"
    assert client.get("/documents").json()["total"] == 2

    assert client.delete("/documents/file:uploads/My_RAG.md").status_code == 204
    gone = client.delete("/documents/file:uploads/My_RAG.md")
    assert gone.status_code == 404 and gone.json()["type"] == "/problems/not-found"
    assert client.get("/documents").json()["total"] == 1


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("name", "reason"),
    [("scan.pdf", "no text layer"), ("locked.pdf", "encrypted"), ("latin1.txt", "not UTF-8")],
)
def test_unusable_uploads_say_why(client: TestClient, name: str, reason: str) -> None:
    found = next(FIXTURES.rglob(name))
    response = client.post("/documents", files={"file": (name, found.read_bytes())})
    assert response.status_code == 422
    assert response.json()["type"] == "/problems/unusable-file"
    assert reason in response.json()["detail"]


def test_a_bug_is_500_without_internals(caplog: pytest.LogCaptureFixture) -> None:
    class Buggy:
        model = "buggy"

        def embed_query(self, text: str) -> list[float]:
            raise KeyError("secret internal detail")

        def embed_documents(self, texts: Any) -> Any:
            raise KeyError("secret internal detail")

    response = offline_client(embedder=Buggy()).post("/search", json={"question": "x"})
    assert response.status_code == 500
    assert "secret" not in response.text
    assert response.json()["detail"].endswith(f"Request id: {response.headers['x-request-id']}.")
    assert "secret internal detail" in caplog.text  # but WE can see it in the log
