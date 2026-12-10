"""HTTP routes. Each one is thin: check input, call the same code the CLI uses, shape JSON.

Routes are plain `def` (not `async def`): the database driver and the Gemini SDK calls we
use block, and FastAPI runs `def` routes in a thread pool, so one slow Gemini answer does
not stop other requests.
"""

import queue
import re
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, UploadFile
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy import text

from doc_assistant.answer import Answer, Assistant
from doc_assistant.api.deps import EmbedderDep, LLMDep, ServicesDep, rate_limited, require_token
from doc_assistant.api.problems import ApiError, describe, responses
from doc_assistant.api.schemas import (
    AnswerOut,
    AskRequest,
    DocumentOut,
    DocumentPage,
    Health,
    HitOut,
    SearchRequest,
    SearchResponse,
    Source,
    UploadResult,
)  # fmt: skip
from doc_assistant.ingest import Ingestor, stats
from doc_assistant.library import delete_document, list_documents
from doc_assistant.loaders import MAX_FILE_BYTES, SUFFIXES, UnusableFile, load_file
from doc_assistant.retrieval import Filters, Retriever

public = APIRouter()
router = APIRouter(dependencies=[Depends(require_token)], responses=responses(401, 422))
LIMITED = [Depends(rate_limited)]  # routes that call Gemini
UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


@public.get("/health", response_model=Health, responses=responses(503))
def health(s: ServicesDep) -> Health:
    with s.sessions() as session:
        session.execute(text("SELECT 1"))  # down -> OperationalError -> 503
    counts = stats(s.sessions).documents
    return Health(status="ok", database="ok", documents=sum(counts.values()),
                  embedder=s.embedder.model if s.embedder else None,
                  llm=s.llm.model if s.llm else None, problems=s.problems)  # fmt: skip


# ---------- documents ----------


@router.get("/documents", response_model=DocumentPage, tags=["documents"])
def documents(
    s: ServicesDep,
    source: Source | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentPage:
    items, total = list_documents(s.sessions, source, limit, offset)
    return DocumentPage(items=[DocumentOut.of(d) for d in items], total=total,
                        limit=limit, offset=offset)  # fmt: skip


@router.post("/documents", response_model=UploadResult, status_code=201, tags=["documents"],
             dependencies=LIMITED, responses=responses(413, 415, 429, 503))  # fmt: skip
def upload(
    s: ServicesDep, embedder: EmbedderDep, file: UploadFile, response: Response
) -> UploadResult:
    """Upload one .pdf / .md / .txt file. It is stored as `file:uploads/<name>`; uploading
    the same name again replaces it (or does nothing if the text did not change).

    Only the uploaded bytes are read: the API never opens a path a client names, so nobody
    can make it read other files on this machine."""
    name = safe_name(file.filename or "")
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(413, "/problems/too-large", "File too large",
                       f"The limit is {MAX_FILE_BYTES // (1024 * 1024)} MB.")  # fmt: skip
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / name
        path.write_bytes(data)
        try:
            document = load_file(path, f"uploads/{name}")
        except UnusableFile as problem:
            raise ApiError(422, "/problems/unusable-file", "The file cannot be used",
                           f"{name}: {problem}") from problem  # fmt: skip
    outcome, chunks = Ingestor(s.sessions, embedder).ingest_one(document)
    if outcome != "new":
        response.status_code = 200
    return UploadResult(key=document.key, title=document.title, outcome=outcome,
                        chunks_embedded=chunks)  # fmt: skip


def safe_name(filename: str) -> str:
    """'../../etc/My Notes!.md' -> 'My_Notes_.md'. Last path part only, plain characters."""
    name = UNSAFE.sub("_", Path(filename.replace("\\", "/")).name).strip("._")[:120]
    suffix = Path(name).suffix.lower()
    if not name or suffix not in SUFFIXES:
        raise ApiError(415, "/problems/unsupported-file", "Unsupported file type",
                       f"Upload one of: {', '.join(sorted(SUFFIXES))}.")  # fmt: skip
    return name


@router.delete("/documents/{key:path}", status_code=204, tags=["documents"],
               responses=responses(404))  # fmt: skip
def remove(s: ServicesDep, key: str) -> Response:
    """Delete a document and all its chunks. Keys contain ':' and '/', e.g.
    `DELETE /documents/file:uploads/notes.md`."""
    if not delete_document(s.sessions, key):
        raise ApiError(404, "/problems/not-found", "Not found", f"No document {key!r}.")
    return Response(status_code=204)


# ---------- search and answers ----------


@router.post("/search", response_model=SearchResponse, tags=["answers"],
             dependencies=LIMITED, responses=responses(429, 503))  # fmt: skip
def search(s: ServicesDep, embedder: EmbedderDep, body: SearchRequest) -> SearchResponse:
    hits = Retriever(s.sessions, embedder).search(
        body.question, body.k, body.mode, Filters(source=body.source)
    )
    return SearchResponse(mode=body.mode, embedder=embedder.model,
                          hits=[HitOut.of(h) for h in hits])  # fmt: skip


@router.post("/ask", response_model=AnswerOut, tags=["answers"], dependencies=LIMITED,
             responses=responses(429, 502, 503))  # fmt: skip
def ask(s: ServicesDep, embedder: EmbedderDep, llm: LLMDep, body: AskRequest) -> AnswerOut:
    """The whole answer at once. `status` says how far to trust it (see AnswerOut)."""
    assistant = Assistant(Retriever(s.sessions, embedder), llm, s.answer_k)
    return AnswerOut.of(assistant.ask(body.question, Filters(source=body.source)))


@router.post("/ask/stream", response_class=EventSourceResponse, tags=["answers"],
             dependencies=LIMITED, responses=responses(429, 503))  # fmt: skip
def ask_stream(
    s: ServicesDep, embedder: EmbedderDep, llm: LLMDep, body: AskRequest
) -> Iterator[ServerSentEvent]:
    """Server-sent events, so the page can show the answer while it is written:

        event: text    data: "Numbers are "        (many; the raw model text)
        event: answer  data: {AnswerOut}           (once, at the end: the CHECKED answer)
        event: error   data: {Problem}             (instead of `answer` if it fails)

    The raw text may still contain citations that the check removes: show `answer` as final.
    """
    assistant = Assistant(Retriever(s.sessions, embedder), llm, s.answer_k)
    # `yield from`, not `return`: FastAPI streams only routes that are generators themselves.
    yield from stream_answer(assistant, body.question, Filters(source=body.source))


def stream_answer(
    assistant: Assistant, question: str, filters: Filters
) -> Iterator[ServerSentEvent]:
    """The LLM hands us text through a callback; an HTTP stream needs a generator. A worker
    thread runs ask() and puts pieces on a queue; this generator takes them off and yields."""
    events: queue.Queue[tuple[str, object]] = queue.Queue()

    def work() -> None:
        try:
            answer = assistant.ask(question, filters, lambda piece: events.put(("text", piece)))
            events.put(("answer", answer))
        except Exception as error:  # reported to the client as an `error` event
            events.put(("error", error))

    threading.Thread(target=work, daemon=True).start()
    while True:
        kind, value = events.get()
        if kind == "text":
            yield ServerSentEvent(event="text", data=value)
        elif kind == "answer" and isinstance(value, Answer):
            yield ServerSentEvent(event="answer", data=AnswerOut.of(value).model_dump())
            return
        else:
            error = value if isinstance(value, Exception) else RuntimeError(str(value))
            yield ServerSentEvent(event="error", data=describe(error).model_dump(exclude_none=True))
            return
