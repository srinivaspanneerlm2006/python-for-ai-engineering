"""Export stored records to JSON or CSV files (M5).

JSON keeps the nested shape:  {"author": {"name": "Albert Einstein", ...}, "tags": ["life"]}
CSV is a flat table, so nested data is flattened:
    author.name = "Albert Einstein",  tags = "change; life"

Files are written to a temporary name first and then renamed: a crash halfway
never leaves a half-written export behind (same idea as Project 1's JSON save).
"""

import csv
import io
import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

Format = Literal["json", "csv"]
LIST_SEPARATOR = "; "


def flatten(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """{"author": {"name": "X"}, "tags": ["a", "b"]} -> {"author.name": "X", "tags": "a; b"}"""
    flat: dict[str, str] = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(flatten(value, f"{name}."))
        elif isinstance(value, list | tuple):
            flat[name] = LIST_SEPARATOR.join(str(v) for v in value)
        elif value is None:
            flat[name] = ""
        else:
            flat[name] = str(value)
    return flat


def _safe_cell(text: str) -> str:
    """CSV/formula injection: Excel runs a cell starting with = + - @ as a formula.
    Scraped text is untrusted, so we prefix such cells with ' to keep them as text."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_text(rows: list[dict[str, Any]], fmt: Format) -> str:
    """Records -> the full JSON or CSV text (used for files and for web downloads)."""
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    flat_rows = [flatten(row) for row in rows]
    columns: list[str] = []
    for row in flat_rows:  # union of all keys, in first-seen order
        columns += [c for c in row if c not in columns]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    for row in flat_rows:
        writer.writerow({c: _safe_cell(row.get(c, "")) for c in columns})
    return buffer.getvalue()


def write_export(records: Iterable[dict[str, Any]], path: Path, fmt: Format) -> int:
    """Write records to `path`. Returns how many were written."""
    rows = list(records)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        handle.write(export_text(rows, fmt))
    os.replace(tmp, path)  # atomic rename
    return len(rows)
