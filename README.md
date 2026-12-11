# Python for AI Engineering: 5-Project Roadmap

My learning path from core Python to AI systems. There are five projects, and each one
builds on the previous one. Every project is production-style: layered architecture,
type hints, tests, linting and documentation.

| # | Project | What it teaches | Status |
|---|---------|-----------------|--------|
| 1 | [Expense Tracker](project-1-expense-tracker/) | Core Python, data modelling, SQLite, file handling (CSV/JSON/PDF), CLI + local web UI, testing | ✅ Done |
| 2 | [Professional Web Scraper](project-2-web-scraper/) | HTTP, HTML parsing, retries, rate limits, data pipelines | ✅ Done |
| 3 | [Expense API](project-3-expense-api/) | FastAPI, the Project 1 domain exposed as an API, auth, PostgreSQL | ✅ Done |
| 4 | [AI Document Assistant (RAG)](project-4-doc-assistant/) | Document loading, embeddings, retrieval, LLM answers with sources | ✅ v1.0.0 (Gemini retrieval measured; answer eval pending quota) |
| 5 | [AI Automation System](project-5-automation/) | LangGraph agent (Gemini) over the Project 3 API, approvals on Telegram, research digest | ✅ v1.0.0 (Gemini/Telegram run pending keys) |

## Project 1: Expense Tracker

A personal finance tracker that keeps income and expenses in separate categories. It has
budgets, month-versus-month reports with 12-month trend charts, CSV/JSON import and export,
and Google Pay statement (PDF) import with category rules it remembers.

- **Architecture:** cli / web → service → repository → SQLite. Reports are pure functions.
- **Stack:** Python 3.14, the standard library (sqlite3, decimal, csv, json, argparse,
  http.server) and pypdf. The browser UI uses vanilla JS with hand-drawn SVG charts.
- **Quality:** 143 pytest tests, ruff, mypy `--strict`.

```bash
cd project-1-expense-tracker
uv sync
uv run expense-tracker ui        # web dashboard
uv run pytest                    # tests
```

See [project-1-expense-tracker/README.md](project-1-expense-tracker/README.md) for full usage, and
[the complete guide (PDF)](project-1-expense-tracker/docs/Expense_Tracker_Project1_Complete_Guide.pdf)
for a beginner-friendly walkthrough written in Tanglish.

## Common tooling

Every project uses the same tools: [uv](https://docs.astral.sh/uv/) for Python and
dependencies, pytest for tests, ruff for linting and formatting, and mypy for types.
