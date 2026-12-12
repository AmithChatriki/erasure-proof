"""The response cache: one row per distinct question.

It is keyed by the question text, not by person, which is why a customer's
name in a cached question outlives their tickets unless erasure looks here.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS responses (
    cache_key TEXT PRIMARY KEY,
    query TEXT NOT NULL,
    query_vector BLOB NOT NULL,
    chunk_ids TEXT NOT NULL,
    snippet TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class Entry:
    query: str
    query_vector: np.ndarray
    chunk_ids: tuple[str, ...]
    snippet: str


def key(question: str) -> str:
    """Questions that differ only in case or spacing share a cache row."""
    return " ".join(question.casefold().split())


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    return conn


def lookup(conn: sqlite3.Connection, cache_key: str) -> Entry | None:
    row = conn.execute(
        "SELECT query, query_vector, chunk_ids, snippet FROM responses WHERE cache_key = ?",
        (cache_key,),
    ).fetchone()
    if row is None:
        return None
    query, vector, chunk_ids, snippet = row
    return Entry(
        query=query,
        query_vector=np.frombuffer(vector, dtype=np.float32),
        chunk_ids=tuple(chunk_ids.split()),
        snippet=snippet,
    )


def store(conn: sqlite3.Connection, entry: Entry, now: datetime) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO responses VALUES (?, ?, ?, ?, ?, ?)",
            (
                key(entry.query),
                entry.query,
                entry.query_vector.astype(np.float32).tobytes(),
                # chunk_ids never contain spaces: doc_ids are slugs.
                " ".join(entry.chunk_ids),
                entry.snippet,
                now.isoformat(),
            ),
        )
