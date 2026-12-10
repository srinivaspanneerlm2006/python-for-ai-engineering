# Document Assistant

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
- M4 answers with citations · M5 API · M6 ship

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
that answer it. Result so far, with the **offline fake embedder** (no Gemini key yet):

| mode | recall@5 | MRR |
|---|---|---|
| vector (fake) | 75% | 0.59 |
| keyword | 96% | 0.88 |
| hybrid (fake) | 93% | 0.80 |

Bag-of-words "vectors" pull hybrid below keyword alone; this must be measured again with
Gemini embeddings before choosing the default. The questions were written after reading the
abstracts, so they share words with them: a sanity check, not a neutral benchmark.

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
config.py      Settings from .env (SecretStr for the password and the API key)
cli.py         doc-assistant inspect | ingest | stats | search | eval
```

## Quality checks
```
uv run pytest                  # PostgreSQL tests use a separate docs_test database
uv run pytest -m "not postgres"   # without Docker
uv run ruff check . && uv run mypy
```
Tests never call Gemini: its embedder is tested through a stub client that records the
exact request (Content per text, prefixes, batch sizes, 768 dimensions).
