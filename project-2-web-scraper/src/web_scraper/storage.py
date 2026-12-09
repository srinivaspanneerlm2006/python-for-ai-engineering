"""SQLite storage for scraped records (M5).

One table for every source: each row is one validated record stored as JSON.

    records(source, key, data, content_hash, first_seen, last_seen)
            UNIQUE(source, key)   <- the database itself refuses duplicates

Upsert = "INSERT, or UPDATE if it already exists", in ONE statement:

    INSERT INTO records ... VALUES (...)
    ON CONFLICT(source, key) DO UPDATE SET data = excluded.data, ...

So running the same scrape twice never creates duplicate rows: the second run
only touches last_seen (and the data, if the website changed it).
content_hash tells us whether the data really changed: new / updated / unchanged.

A `runs` table keeps one line per scrape: when, which source, how many records.
"""

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from web_scraper.models import Record

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    source       TEXT NOT NULL,
    key          TEXT NOT NULL,
    data         TEXT NOT NULL,          -- the record as JSON
    content_hash TEXT NOT NULL,
    first_seen   TEXT NOT NULL,          -- ISO 8601, UTC
    last_seen    TEXT NOT NULL,
    UNIQUE (source, key)
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    source      TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    pages       INTEGER NOT NULL,
    new         INTEGER NOT NULL,
    updated     INTEGER NOT NULL,
    unchanged   INTEGER NOT NULL,
    rejected    INTEGER NOT NULL,
    error       TEXT                     -- NULL when the run finished cleanly
);
"""


@dataclass(slots=True)
class SaveCounts:
    new: int = 0
    updated: int = 0
    unchanged: int = 0

    def add(self, other: SaveCounts) -> None:
        self.new += other.new
        self.updated += other.updated
        self.unchanged += other.unchanged


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def record_json(record: Record) -> str:
    # model_dump keeps the model's field order, so the same data always gives the
    # same text (a stable hash) and exports list columns in a readable order.
    return json.dumps(record.model_dump(mode="json"), ensure_ascii=False)


class Repository:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Repository:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def save(self, source: str, records: Iterable[Record]) -> SaveCounts:
        """Upsert records in one transaction: all of them are saved, or none."""
        counts = SaveCounts()
        now = _now()
        with self.conn:  # commits at the end, rolls back on an exception
            for record in records:
                data = record_json(record)
                digest = hashlib.sha256(data.encode()).hexdigest()
                old = self.conn.execute(
                    "SELECT content_hash FROM records WHERE source = ? AND key = ?",
                    (source, record.key),
                ).fetchone()
                # "?" placeholders: values are sent separately, never pasted into the SQL
                self.conn.execute(
                    """
                    INSERT INTO records (source, key, data, content_hash, first_seen, last_seen)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (source, key) DO UPDATE SET
                        data = excluded.data,
                        content_hash = excluded.content_hash,
                        last_seen = excluded.last_seen
                    """,
                    (source, record.key, data, digest, now, now),
                )
                if old is None:
                    counts.new += 1
                elif old["content_hash"] != digest:
                    counts.updated += 1
                else:
                    counts.unchanged += 1
        return counts

    def log_run(
        self, source: str, started_at: str, pages: int, counts: SaveCounts, rejected: int,
        error: str | None = None,
    ) -> None:  # fmt: skip
        with self.conn:
            self.conn.execute(
                "INSERT INTO runs (source, started_at, finished_at, pages, new, updated,"
                " unchanged, rejected, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (source, started_at, _now(), pages, counts.new, counts.updated,
                 counts.unchanged, rejected, error),
            )  # fmt: skip

    def iter_records(self, source: str) -> Iterator[dict[str, Any]]:
        """Stored records of one source, oldest first, as plain dicts."""
        with closing(self.conn.execute(
            "SELECT data FROM records WHERE source = ? ORDER BY first_seen, rowid", (source,)
        )) as cursor:  # fmt: skip
            for row in cursor:
                yield json.loads(row["data"])

    def count(self, source: str | None = None) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT source, COUNT(*) AS n FROM records"
            + (" WHERE source = ?" if source else "")
            + " GROUP BY source ORDER BY source",
            (source,) if source else (),
        ).fetchall()
        return {row["source"]: row["n"] for row in rows}

    def recent_runs(self, limit: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
