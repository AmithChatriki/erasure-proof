"""The erasure ledger: one row per erasure, kept beside data/.

A restored backup brings back people who were erased after it was taken.
The ledger is how a restore finds them again, so it lives outside data/,
where no restore can roll it back, as does its key.

A row holds what was done, by whom and when: counts per store and the
verifier's verdict, never content or record ids. The person is named by an
HMAC of their subject_id under the ledger key. A stolen ledger alone links
to no one; a restore that has the key computes the HMAC of every subject_id
in the restored registry and erases the matches.
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime

from erasure_proof.paths import DataPaths

SCHEMA = """
CREATE TABLE IF NOT EXISTS erasures (
    request_id INTEGER PRIMARY KEY,
    subject_hmac TEXT NOT NULL,
    operator TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    deleted TEXT,
    verdict TEXT
)
"""


def subject_hmac(key: bytes, subject_id: str) -> str:
    return hmac.new(key, subject_id.encode(), hashlib.sha256).hexdigest()


def key(paths: DataPaths) -> bytes | None:
    """The ledger key, or None if no erasure has made one."""
    return paths.ledger_key.read_bytes() if paths.ledger_key.exists() else None


def open_request(paths: DataPaths, subject_id: str, operator: str, now: datetime) -> int:
    """Record that an erasure has started. Returns its request_id."""
    with closing(_connect(paths)) as conn, conn:
        cursor = conn.execute(
            "INSERT INTO erasures (subject_hmac, operator, started_at) VALUES (?, ?, ?)",
            (subject_hmac(_key_or_new(paths), subject_id), operator, now.isoformat()),
        )
    return cursor.lastrowid


def finish_request(paths: DataPaths, request_id: int, deleted: Mapping[str, int], now: datetime) -> None:
    with closing(_connect(paths)) as conn, conn:
        conn.execute(
            "UPDATE erasures SET finished_at = ?, deleted = ? WHERE request_id = ?",
            (now.isoformat(), json.dumps(dict(deleted)), request_id),
        )


def record_verdict(paths: DataPaths, request_id: int, residual_stores: list[str]) -> None:
    """What the verifier found after the erasure: complete, or the stores that still hold the person."""
    verdict = "incomplete: " + ", ".join(residual_stores) if residual_stores else "complete"
    with closing(_connect(paths)) as conn, conn:
        conn.execute("UPDATE erasures SET verdict = ? WHERE request_id = ?", (verdict, request_id))


def erased(paths: DataPaths) -> frozenset[str]:
    """The HMAC of everyone an erasure was started for, finished or not."""
    if not paths.ledger.exists():
        return frozenset()
    with closing(_connect(paths)) as conn:
        return frozenset(h for (h,) in conn.execute("SELECT subject_hmac FROM erasures"))


def _connect(paths: DataPaths) -> sqlite3.Connection:
    conn = sqlite3.connect(paths.ledger)
    conn.execute(SCHEMA)
    return conn


def _key_or_new(paths: DataPaths) -> bytes:
    existing = key(paths)
    if existing is not None:
        return existing
    new = secrets.token_bytes(32)
    paths.ledger_key.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(paths.ledger_key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(new)
    return new
