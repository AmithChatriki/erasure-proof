"""Refuse writes that would tag someone who is being erased or is already gone.

The eraser marks the person `erasing` in the registry before it touches any
store and deletes their row last. Between the two, and after, an ingest job or
an ask request can still hold their chunks: an ingest planned from the
tickets before the erasure, or a search index loaded before it. Either would
write them back after their rows were deleted. So a write that tags a
subject_id the registry does not list as live is refused. Writes that tag no
one, such as help-centre articles, always pass.
"""

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from retrieval_ci.ingest import AddChunks, Operation, RetireOldVersions


def mark_erasing(registry: Path, subject_id: str) -> None:
    with closing(sqlite3.connect(registry)) as conn, conn:
        conn.execute("UPDATE customers SET erasing = 1 WHERE subject_id = ?", (subject_id,))


def live_subjects(registry: Path) -> frozenset[str]:
    """Registered customers who are not being erased."""
    with closing(sqlite3.connect(registry)) as conn:
        return frozenset(s for (s,) in conn.execute("SELECT subject_id FROM customers WHERE erasing = 0"))


def allowed(subject_ids: Iterable[str], live: frozenset[str]) -> bool:
    return set(subject_ids) <= live


@dataclass(frozen=True)
class Admitted:
    operations: list[Operation]
    # Documents whose update was dropped whole.
    refused: tuple[str, ...]


def admit(operations: list[Operation], live: frozenset[str]) -> Admitted:
    """The operations an ingest may apply, with every document that tags someone not live left out.

    A document is refused whole, its retirement of the old version included,
    so the index keeps the version it had rather than half of a new one.
    Deletions always pass: they cannot put anyone back.
    """
    refused = {
        r.doc_id
        for op in operations
        if isinstance(op, AddChunks)
        for r in op.records
        if not allowed(r.subject_ids, live)
    }
    kept: list[Operation] = []
    for op in operations:
        match op:
            case AddChunks(records=records):
                kept.append(AddChunks(records=tuple(r for r in records if r.doc_id not in refused)))
            case RetireOldVersions(doc_id=doc_id) if doc_id in refused:
                pass
            case _:
                kept.append(op)
    return Admitted(kept, tuple(sorted(refused)))
