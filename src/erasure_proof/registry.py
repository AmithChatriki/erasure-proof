"""The identity registry: the one table that links a subject_id to a person.

It is a SQLite table rather than the generator's JSONL file because erasure
deletes one row from it, and a deleted SQLite row leaves bytes in free pages
that the verifier has to look for.
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from erasure_proof.people import Customer

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    subject_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    mobile TEXT NOT NULL,
    email TEXT NOT NULL,
    aliases TEXT NOT NULL,
    -- Set by the eraser before it touches any store; see freeze.py.
    erasing INTEGER NOT NULL DEFAULT 0
)
"""


def build_registry(customers_file: Path, db_file: Path) -> int:
    """Load the generator's customers into the registry. Returns the row count."""
    rows = [json.loads(line) for line in customers_file.read_text(encoding="utf-8").splitlines()]
    with closing(sqlite3.connect(db_file)) as conn, conn:
        conn.execute(SCHEMA)
        conn.executemany(
            "INSERT OR REPLACE INTO customers (subject_id, full_name, mobile, email, aliases) VALUES (?, ?, ?, ?, ?)",
            [
                (r["subject_id"], r["full_name"], r["mobile"], r["email"], json.dumps(r["aliases"]))
                for r in rows
            ],
        )
    return len(rows)


def load_customers(db_file: Path) -> list[Customer]:
    with closing(sqlite3.connect(db_file)) as conn:
        rows = conn.execute(
            "SELECT subject_id, full_name, mobile, email, aliases FROM customers ORDER BY rowid"
        ).fetchall()
    return [
        Customer(subject_id, full_name, mobile, email, tuple(json.loads(aliases)))
        for subject_id, full_name, mobile, email, aliases in rows
    ]
