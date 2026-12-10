"""Build the embedder and the LLM from settings (shared by the CLI and the API)."""

from google import genai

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
    return genai.Client(api_key=settings.gemini_api_key.get_secret_value())
