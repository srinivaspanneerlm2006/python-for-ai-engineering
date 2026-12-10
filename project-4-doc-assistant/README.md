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
- M2 embeddings + pgvector · M3 retrieval · M4 answers with citations · M5 API · M6 ship

## Run
Needs [uv](https://docs.astral.sh/uv/). M1 needs no API key and no database.
```
uv sync
uv run doc-assistant inspect                            # Project 2's arXiv papers
uv run doc-assistant inspect --files ~/Documents/notes  # plus your own files
uv run doc-assistant inspect --no-arxiv --files ~/notes --show 3   # print the first chunks
```
`inspect` shows how many documents and chunks there are, chunk sizes, and every file that
was skipped with the reason (encrypted PDF, scanned PDF without text, not UTF-8, empty, too big).

## Design
```
documents.py   Document -> Section (one per PDF page) -> Chunk; Skipped(path, reason)
loaders.py     load_arxiv(db)  read-only SQLite      load_files(folder)  .pdf .md .txt
cleaning.py    NFKC, control characters, hyphenated line ends, paragraphs
chunking.py    paragraphs -> sentences -> words, max 1200 chars, 200 chars overlap
cli.py         doc-assistant inspect
```

## Quality checks
```
uv run pytest
uv run ruff check . && uv run mypy
```
