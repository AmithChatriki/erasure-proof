"""The response cache: one row per distinct question.

It is keyed by the question text, not by person, which is why a customer's
name in a cached question outlives their tickets unless erasure looks here.
Each row carries the subject_ids it draws on: the customers the question
names and the customers tagged on every chunk it retrieved. An answer can
quote a customer's ticket without the question naming them, so the question
text alone cannot say whose data a row holds.

The tags are a column rather than a table of their own. The cache key is the
question text, so a separate table keyed by it would copy every question,
names included, into one more place to erase.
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
    subject_ids TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class Entry:
    query: str
    query_vector: np.ndarray
    chunk_ids: tuple[str, ...]
    snippet: str
    subject_ids: tuple[str, ...]


def key(question: str) -> str:
    """Questions that differ only in case or spacing share a cache row."""
    return " ".join(question.casefold().split())


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    return conn


def lookup(conn: sqlite3.Connection, cache_key: str) -> Entry | None:
    row = conn.execute(
        "SELECT query, query_vector, chunk_ids, snippet, subject_ids FROM responses WHERE cache_key = ?",
        (cache_key,),
    ).fetchone()
    if row is None:
        return None
    query, vector, chunk_ids, snippet, subject_ids = row
    return Entry(
        query=query,
        query_vector=np.frombuffer(vector, dtype=np.float32),
        chunk_ids=tuple(chunk_ids.split()),
        snippet=snippet,
        subject_ids=tuple(subject_ids.split()),
    )


def store(conn: sqlite3.Connection, entry: Entry, now: datetime) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO responses VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                key(entry.query),
                entry.query,
                entry.query_vector.astype(np.float32).tobytes(),
                # Neither chunk_ids nor subject_ids contain spaces: doc_ids are slugs, subject_ids UUIDs.
                " ".join(entry.chunk_ids),
                entry.snippet,
                " ".join(sorted(set(entry.subject_ids))),
                now.isoformat(),
            ),
        )


def delete_subject(conn: sqlite3.Connection, subject_id: str) -> int:
    """Delete every row tagged with `subject_id`. Returns how many."""
    with conn:
        cursor = conn.execute(
            "DELETE FROM responses WHERE instr(' ' || subject_ids || ' ', ' ' || ? || ' ') > 0",
            (subject_id,),
        )
    return cursor.rowcount
