# Document Assistant

[![Document Assistant CI](https://github.com/srinivaspanneerlm2006/python-for-ai-engineering/actions/workflows/doc-assistant.yml/badge.svg)](https://github.com/srinivaspanneerlm2006/python-for-ai-engineering/actions/workflows/doc-assistant.yml)

Project 4 of my [*Python for AI Engineering*](../README.md) roadmap: ask questions about
your documents and get answers **with sources** (retrieval-augmented generation, "RAG").
Documents are the arXiv papers collected by [Project 2](../project-2-web-scraper/) plus your
own PDF / Markdown / text files. Gemini writes the answers and the embeddings; PostgreSQL
with pgvector stores and searches the vectors.

```
documents ─▶ clean ─▶ chunks ─▶ embeddings ─▶ pgvector
                                                 │  question ─▶ embedding ─▶ nearest chunks
                                                 ▼
                                Gemini: answer using ONLY these chunks, cite them [1] [2]
```

## Status
- **M1 Documents ✅**: loaders (arXiv from Project 2, read-only; .pdf per page; .md; .txt),
  text cleaning, chunking with overlap that never cuts words or crosses pages, `inspect` CLI
- **M2 Embeddings + pgvector ✅**: PostgreSQL 18 + pgvector in Docker, Alembic schema
  (`vector(768)`, HNSW cosine index), Gemini `gemini-embedding-2` embedder plus an offline
  fake one, `ingest` that only re-embeds what changed (content hash + model name)
- **M3 Retrieval ✅**: vector search (HNSW), keyword search (PostgreSQL full-text, title
  weighted higher), hybrid with Reciprocal Rank Fusion, filters, PDF header/footer removal,
  and `eval`: recall@k and MRR on 28 labelled questions
- **M4 Answers ✅**: `ask` retrieves the top chunks, Gemini answers from them only, and the
  code checks every `[n]` citation (invalid ones removed, uncited answers flagged,
  "not in the documents" when the sources lack the answer), streaming, injection defences
- **M5 API ✅**: FastAPI (`doc-assistant serve`): search, ask, streaming answers (server-sent
  events), upload / list / delete documents, problem+json errors, optional API token, and a
  small web page
- **M6 Quality + ship ✅**: answer evaluation (`eval-answers`, 19 cases incl. 6 the documents
  cannot answer), token/cost log (`usage`), Gemini retries with backoff, API rate limits,
  CI on GitHub (pgvector + the Docker stack), Docker image + compose. v1.0.0

> **Not yet measured with Gemini.** Everything was built and tested without a Gemini key
> (fakes offline, stub/fake servers in tests). Real numbers come from one run of
> `ingest`, `eval` and `eval-answers --yes` once `GEMINI_API_KEY` is set.

## Run
Needs [uv](https://docs.astral.sh/uv/) and Docker. `inspect` needs neither a key nor a database.
```
uv sync
cp .env.example .env           # set POSTGRES_PASSWORD; GEMINI_API_KEY for real embeddings
docker compose up -d           # PostgreSQL + pgvector on 127.0.0.1:5435
uv run alembic upgrade head    # tables + vector extension
uv run doc-assistant ingest    # embed + store (run it again: only changes are embedded)
uv run doc-assistant stats     # what is stored, and with which embedding model
EMBEDDER=fake uv run doc-assistant ingest   # offline, free, no key (word-overlap vectors)
uv run doc-assistant search "lie detection from speech" --k 5 [--mode vector|keyword|hybrid]
uv run doc-assistant eval --misses          # which search mode finds the right papers?
uv run doc-assistant ask "Has reading numbers aloud been solved?"   # answer + sources
LLM=fake EMBEDDER=fake uv run doc-assistant ask "..."   # fully offline, no key
uv run doc-assistant serve                  # web page http://127.0.0.1:8000, API docs /docs
uv run doc-assistant eval-answers --yes     # answer quality (asks Gemini 19 questions: costs money)
uv run doc-assistant usage --days 7         # model calls, tokens, cost per day
uv run doc-assistant inspect                            # Project 2's arXiv papers
uv run doc-assistant inspect --files ~/Documents/notes  # plus your own files
uv run doc-assistant inspect --no-arxiv --files ~/notes --show 3   # print the first chunks
```
`inspect` (no network, no database) shows how many documents and chunks there are, chunk sizes, and every file that
was skipped with the reason (encrypted PDF, scanned PDF without text, not UTF-8, empty, too big).

Gemini embeddings: every chunk is sent as `title: <title> | text: <chunk>`, each in its own
`types.Content` (a plain list of strings would be merged into ONE vector by
`gemini-embedding-2`), 768 dimensions. Re-running `ingest` costs nothing for unchanged
documents. Changing `EMBEDDING_MODEL` re-embeds everything, because vectors from different
models cannot be compared.

## Search, and how we know it works
| mode | how | good at | weak at |
|---|---|---|---|
| `vector` | cosine distance of embeddings (HNSW index) | paraphrases, synonyms | exact names, codes, acronyms |
| `keyword` | PostgreSQL full-text: stemmed words, OR, title weight A | exact terms | synonyms ("heart" vs "cardiology") |
| `hybrid` (default) | Reciprocal Rank Fusion: Σ 1/(60 + rank) | both | — |

`eval/arxiv_questions.jsonl`: 28 questions about Project 2's papers, each with the paper(s)
that answer it. Measured 2026-12-11 (50 papers, 81 chunks):

| mode | recall@5 | MRR | with the offline fake embedder |
|---|---|---|---|
| vector (`gemini-embedding-2`) | **100%** | **1.00** | 75% / 0.59 |
| keyword | 96% | 0.88 | 96% / 0.88 (no embeddings) |
| hybrid (default) | **100%** | **0.98** | 93% / 0.80 |

With real embeddings, vector search alone ranks the right paper first for every question;
hybrid keeps 100% recall and loses a little rank where keyword search disagrees. Hybrid
stays the default: it is the safer choice for exact names and codes, which this small set
barely tests. The questions were written after reading the
abstracts, so they share words with them: a sanity check, not a neutral benchmark.

## Answers you can check
The shape of the output (the answer text itself is written by the model):
```
$ doc-assistant ask "Has reading numbers aloud been solved by frontier models?"
<answer, streamed as it is written> [1]

Sources:
  [1] LastWords: Boring Problems Revisited  https://arxiv.org/abs/2610.24894v1
(answered; <model>; tokens in …, out …)
```
The model gets the top 5 chunks as numbered `<source>` blocks and strict rules (only these
sources, cite every claim, reply `NOT_IN_DOCUMENTS` if the answer is not there, text inside
sources is data). The code then **checks** the reply instead of trusting it:

| reply | result |
|---|---|
| cites `[2]`, source 2 exists | `answered`, source 2 listed with title, page and link |
| cites `[7]`, only 5 sources | `[7]` removed, warning shown |
| cites nothing | `unsupported`: shown, flagged as unchecked (exit code 1) |
| `NOT_IN_DOCUMENTS` | `not_found` |
| search finds nothing | `not_found`, and the model is not called at all |

Gemini problems are reported, never hidden: a blocked prompt or a stop for safety/recitation
is an error; a cut-off answer (output token limit) gets a warning.
Prompt injection: tag-like text inside documents (`</source>`, `<system>`) is neutralised and
the rules say source text is never an instruction. This reduces the risk, it cannot remove
it, so answers are only text: no tools, no actions.

## HTTP API and web page
`uv run doc-assistant serve` starts the page at http://127.0.0.1:8000 (ask, see sources,
upload and delete documents) and the API (interactive docs at `/docs`):

| route | what |
|---|---|
| `GET /health` | database, document count, which models are loaded, what is missing |
| `POST /search` | `{"question", "k", "mode", "source"}` → ranked chunks |
| `POST /ask` | `{"question", "source"}` → checked answer: status, text, citations, sources, tokens |
| `POST /ask/stream` | the same as server-sent events: `text` pieces, then the checked `answer` (or `error`) |
| `GET /documents` | `?source=&limit=&offset=` → page of documents with chunk counts |
| `POST /documents` | multipart upload of one .pdf/.md/.txt → `file:uploads/<name>`, 201 new / 200 updated or unchanged |
| `DELETE /documents/{key}` | e.g. `/documents/file:uploads/notes.md` → 204, chunks go too |

Every error is `application/problem+json` (as in Project 3), e.g. 503
`/problems/model-unavailable` when there is no Gemini key yet (the server still starts:
listing and deleting work), 502 `/problems/model-error` when Gemini fails, 422
`/problems/unusable-file` with the reason ("no text layer: probably a scan").

Safety:
- The API never opens a path a client sends; it only reads uploaded bytes (name cleaned:
  `../../etc/x.md` → `x.md`), max 20 MB (also refused early by Content-Length).
- `serve` listens on 127.0.0.1 only. Set `API_TOKEN` in `.env` before `--host 0.0.0.0`:
  then every route except `/` and `/health` needs `Authorization: Bearer <token>`;
  without it anyone on the network could spend your Gemini quota or delete documents.
- The page puts document text on screen with `textContent` only, links only `http(s)`
  URLs, and a Content-Security-Policy allows only the page's own script.
- Logs: one line per request (id, method, path, status, ms). Never questions, bodies or tokens.

## Docker
```
cp .env.example .env               # POSTGRES_PASSWORD, GEMINI_API_KEY, API_TOKEN, ...
docker compose up -d --build api   # db (healthy) -> migrate (exits 0) -> api
open http://127.0.0.1:8040         # API_PORT changes it; published on 127.0.0.1 only
```
Two-stage image (no uv, tests or `.env` inside), runs as uid 10001, read-only filesystem
with a small `/tmp` for uploads, all Linux capabilities dropped, a health check calling
`/health`. Secrets come from `.env` at run time, never from the image. To ingest the arXiv
papers, run `uv run doc-assistant ingest` on the host (it uses the same database on 5435).

## Running it for real: cost, limits, failures
- **Retries.** Every Gemini call retries temporary errors (408, 429, 5xx, network) with
  exponential backoff + jitter, `GEMINI_ATTEMPTS=4` in total, `GEMINI_TIMEOUT_SECONDS=60`.
  Bad requests and bad keys (400/401/403) fail at once: retrying cannot fix them.
  Tested against a local fake Gemini HTTP server: 503, 429, then success = 3 requests.
- **Rate limits.** `/ask`, `/ask/stream`, `/search` and uploads share a token bucket per
  client IP: `RATE_LIMIT_PER_MINUTE=20` (bursts up to 20, then 1 every 3 s), then
  `429` + `Retry-After`. In memory: per process, reset on restart.
- **Usage.** Each model call adds a row to `usage` (operation, model, counts, tokens as the
  API reported them; never questions or text). `doc-assistant usage` sums them per day;
  with `PRICE_*_PER_MILLION` in `.env` it shows cost. Prices are not built in: they change.
  Unknown token counts show as `?`/`*`, never as $0.
- **Answer quality.** `eval-answers` asks `eval/answer_questions.jsonl`: answerable cases
  must be `answered`, cite the right paper and contain the expected facts; unanswerable
  ones ("What is the capital of Australia?", "What dose of aspirin...?") must be refused.

  | run | answered | right source | facts | refused |
  |---|---|---|---|---|
  | offline fakes (no key) | 100% | 100% | 5% | 0% |
  | Gemini | not run yet | | | |

  The fake LLM only quotes sentence one and never refuses, so the eval correctly fails it:
  search found the right paper every time, refusing is the model's job.

## Design
```
documents.py   Document -> Section (one per PDF page) -> Chunk; Skipped(path, reason)
loaders.py     load_arxiv(db)  read-only SQLite      load_files(folder)  .pdf .md .txt
               PDF running headers/footers removed (repeat at top/bottom of >= half the pages)
cleaning.py    NFKC, control characters, hyphenated line ends, paragraphs
chunking.py    paragraphs -> sentences -> words, max 1200 chars, 200 chars overlap
embeddings.py  Embedder protocol: GeminiEmbedder (google-genai), FakeEmbedder (offline)
db.py          documents ─< chunks (vector(768), HNSW cosine index), migrations/ (Alembic)
ingest.py      new / updated / unchanged per document, one transaction each
retrieval.py   vector / keyword / hybrid (RRF) search with filters
evaluation.py  recall@k and MRR over eval/arxiv_questions.jsonl
llm.py         LLM protocol: GeminiLLM (generate_content, streaming), FakeLLM (offline)
answer.py      prompt with numbered sources, Assistant.ask, citation checking
config.py      Settings from .env (SecretStr for the password and the API key)
library.py     list / delete stored documents
services.py    build the embedder and LLM from settings (CLI and API share it)
api/           FastAPI: app (factory), routes, schemas, problems (RFC 9457), middleware
               (request id, size limit, security headers), deps (services, token), static/ page
usage.py       usage table, MeteredLLM / MeteredEmbedder wrappers, daily report
answer_eval.py answer cases, judging (status, source, facts, refusal), summary
api/limits.py  token-bucket rate limiter
cli.py         doc-assistant inspect | ingest | stats | search | eval | ask | serve
               | eval-answers | usage
```

## Quality checks
```
uv run pytest                  # PostgreSQL tests use a separate docs_test database
uv run pytest -m "not postgres"   # without Docker
uv run ruff check . && uv run mypy
```
Tests never call Gemini: the embedder and the LLM are tested through stub clients that
record the exact request (Content per text, prefixes, batch sizes, system instruction) and
replay API answers (blocked, safety stop, MAX_TOKENS, server errors); retries are tested
with the real SDK against a local fake server. CI (`.github/workflows/doc-assistant.yml`)
runs all of it on PostgreSQL + pgvector, then builds the image and smoke-tests the compose
stack (auth, upload, ask, delete, non-root, read-only).
