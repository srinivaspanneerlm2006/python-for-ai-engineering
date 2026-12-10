"""Build the embedder and the LLM from settings (shared by the CLI and the API)."""

from google import genai
from google.genai import types

from doc_assistant.config import Settings
from doc_assistant.embeddings import Embedder, FakeEmbedder, GeminiEmbedder
from doc_assistant.llm import LLM, FakeLLM, GeminiLLM


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedder == "fake":
        return FakeEmbedder()
    client = gemini_client(settings, "EMBEDDER=fake")
    return GeminiEmbedder(client, settings.embedding_model, settings.embed_batch_size)


def build_llm(settings: Settings) -> LLM:
    if settings.llm == "fake":
        return FakeLLM()
    return GeminiLLM(gemini_client(settings, "LLM=fake"), settings.generation_model)


def gemini_client(settings: Settings, offline_hint: str) -> genai.Client:
    if settings.gemini_api_key is None:
        raise RuntimeError(
            f"GEMINI_API_KEY is not set. Put it in .env, or try offline with {offline_hint}."
        )
    return genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options=http_options(settings),
    )


def http_options(
    settings: Settings, base_url: str | None = None, first_wait: float = 1.0
) -> types.HttpOptions:
    """Retries and a timeout for every Gemini call.

    Without retry_options the SDK tries ONCE: one "429 too many requests" or "503
    overloaded" would fail a whole ingest or answer. With them it retries the temporary
    errors (408, 429, 500, 502, 503, 504, network) with exponential backoff + jitter:
    each wait about doubles, and the random part stops many clients retrying in step.
    Permanent errors (400 bad request, 401/403 bad key) are NOT retried: retrying cannot
    fix them. A streamed answer is retried only until its first piece arrives."""
    return types.HttpOptions(
        base_url=base_url,
        timeout=int(settings.gemini_timeout_seconds * 1000),  # the SDK wants milliseconds
        retry_options=types.HttpRetryOptions(
            attempts=settings.gemini_attempts,
            initial_delay=first_wait,
            jitter=first_wait,
            max_delay=30.0,
        ),
    )
