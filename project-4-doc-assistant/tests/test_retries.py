"""Retries against a LOCAL fake Gemini server: the real google-genai SDK sends real HTTP
requests to 127.0.0.1, so we see exactly how many attempts it makes. No network, no cost."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from google import genai

from doc_assistant.config import Settings
from doc_assistant.llm import GeminiLLM, LLMError
from doc_assistant.services import http_options

ANSWER = {
    "candidates": [{"content": {"role": "model", "parts": [{"text": "Fine [1]."}]},
                    "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 3},
}  # fmt: skip


class FakeGemini(BaseHTTPRequestHandler):
    statuses: list[int] = []  # what to answer, one per request; then 200
    seen: list[str] = []

    def do_POST(self) -> None:  # noqa: N802 (the name http.server calls)
        self.rfile.read(int(self.headers["Content-Length"]))
        self.seen.append(self.path)
        status = self.statuses.pop(0) if self.statuses else 200
        body = ANSWER if status == 200 else {"error": {"code": status, "message": "busy"}}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    FakeGemini.statuses, FakeGemini.seen = [], []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeGemini)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def llm(url: str, attempts: int = 4) -> GeminiLLM:
    settings = Settings(gemini_attempts=attempts, gemini_timeout_seconds=5)
    client = genai.Client(api_key="test-key", http_options=http_options(settings, url, 0.01))
    return GeminiLLM(client, "gemini-test")


def test_temporary_errors_are_retried(server: str) -> None:
    FakeGemini.statuses = [503, 429]
    result = llm(server).generate("rules", "prompt")
    assert result.text == "Fine [1]." and result.input_tokens == 12
    assert len(FakeGemini.seen) == 3  # 503, 429, then success
    assert FakeGemini.seen[0].endswith("/models/gemini-test:generateContent")


def test_gives_up_after_the_attempts(server: str) -> None:
    FakeGemini.statuses = [503, 503, 503]
    with pytest.raises(LLMError, match="503"):
        llm(server, attempts=3).generate("rules", "prompt")
    assert len(FakeGemini.seen) == 3


@pytest.mark.parametrize("status", [400, 401, 403])
def test_permanent_errors_are_not_retried(server: str, status: int) -> None:
    FakeGemini.statuses = [status]
    with pytest.raises(LLMError, match=str(status)):
        llm(server).generate("rules", "prompt")
    assert len(FakeGemini.seen) == 1  # retrying cannot fix a bad request or a bad key


def test_settings_reach_the_client() -> None:
    options = http_options(Settings(gemini_attempts=2, gemini_timeout_seconds=1.5))
    assert options.timeout == 1500
    assert options.retry_options is not None and options.retry_options.attempts == 2
