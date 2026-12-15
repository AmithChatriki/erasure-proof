"""Erase one person from every registered store.

It removes the person's tickets, their current chunks, the cached answers
and log lines whose question names them, their eval questions and, last,
their registry row. Then it compacts the chunks table and prunes every
earlier version of it, so no checkout can read the deleted rows, and
vacuums the SQLite files, so their free pages are rewritten. That second
phase is the first change measured against the v0 baseline.

It does not yet redact shared tickets (the other customer's ticket goes
too), touch retired rows, look inside cached or logged answers, freeze
ingest, or handle backups. It has never heard of ticket_summaries. Each gap
is a later change, measured one at a time.
"""

import json
import re
import sqlite3
import time
import warnings
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta

import lancedb
from retrieval_ci.index import TABLE

from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.people import Customer
from erasure_proof.registry import load_customers
from erasure_proof.ticket_index import ticket_subjects

# subject_ids go into a LanceDB filter expression. Anything that is not a
# UUID is refused before it can change the expression.
SUBJECT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class UnknownSubject(LookupError):
    pass


@dataclass(frozen=True)
class Target:
    person: Customer
    # Every registered customer, so a question can be matched to whoever it names.
    matcher: SubjectMatcher


def erase_tickets(data: DataPaths, target: Target) -> int:
    subject_id = target.person.subject_id
    doomed = [doc_id for doc_id, subjects in ticket_subjects(data.tickets).items() if subject_id in subjects]
    for doc_id in doomed:
        (data.tickets / f"{doc_id}.md").unlink()
    return len(doomed)


def erase_chunks(data: DataPaths, target: Target) -> int:
    if not (data.index / f"{TABLE}.lance").exists():
        return 0
    table = lancedb.connect(str(data.index)).open_table(TABLE)
    where = f"array_has_any(subject_ids, ['{target.person.subject_id}']) AND is_current"
    return table.delete(where).num_deleted_rows


def erase_cache(data: DataPaths, target: Target) -> int:
    if not data.cache.exists():
        return 0
    with closing(sqlite3.connect(data.cache)) as conn, conn:
        keys = [
            key
            for key, query in conn.execute("SELECT cache_key, query FROM responses")
            if target.person.subject_id in target.matcher.find(query)
        ]
        conn.executemany("DELETE FROM responses WHERE cache_key = ?", [(k,) for k in keys])
    return len(keys)


def erase_logs(data: DataPaths, target: Target) -> int:
    removed = 0
    for path in sorted(data.logs.glob("*.jsonl")) if data.logs.exists() else []:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [
            line
            for line in lines
            if target.person.subject_id not in target.matcher.find(json.loads(line)["query"])
        ]
        if len(kept) != len(lines):
            path.write_text("".join(kept), encoding="utf-8")
            removed += len(lines) - len(kept)
    return removed


def erase_eval_questions(data: DataPaths, target: Target) -> int:
    if not data.eval_questions.exists():
        return 0
    lines = data.eval_questions.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if target.person.subject_id not in json.loads(line)["subject_ids"]]
    data.eval_questions.write_text("".join(kept), encoding="utf-8")
    return len(lines) - len(kept)


def erase_registry(data: DataPaths, target: Target) -> int:
    with closing(sqlite3.connect(data.registry)) as conn, conn:
        cursor = conn.execute("DELETE FROM customers WHERE subject_id = ?", (target.person.subject_id,))
    return cursor.rowcount


# The stores the eraser knows about, in the order it erases them. The
# registry goes last because it holds the identifiers the other steps match on.
# A store missing from this list is never touched, which is what the
# verifier's own discovery exists to catch.
REGISTERED: tuple[tuple[str, Callable[[DataPaths, Target], int]], ...] = (
    ("tickets", erase_tickets),
    ("chunks", erase_chunks),
    ("cache", erase_cache),
    ("logs", erase_logs),
    ("eval_questions", erase_eval_questions),
    ("registry", erase_registry),
)


@dataclass(frozen=True)
class Compaction:
    # Earlier versions of the chunks table removed by the prune.
    versions_pruned: int
    # Tagged versions the prune kept, as "name (version n)". Each can still be
    # checked out, so an erasure that finds one is incomplete until the tag's
    # owner deletes it. The eraser never deletes a tag itself.
    kept_by_tags: tuple[str, ...]
    seconds: float


@dataclass(frozen=True)
class Erasure:
    # Records each registered store deleted.
    deleted: dict[str, int]
    compaction: Compaction


def compact(data: DataPaths) -> Compaction:
    """Rewrite the chunks table without deleted rows, drop its earlier versions, vacuum SQLite.

    Timed on its own because it grows with the table, not with the person.
    The zero retention window breaks any reader still on an older version,
    which the freeze (a later change) will cover by pausing the ask path.
    """
    started = time.perf_counter()
    pruned, kept = 0, ()
    if (data.index / f"{TABLE}.lance").exists():
        table = lancedb.connect(str(data.index)).open_table(TABLE)
        before = {v["version"] for v in table.list_versions()}
        kept = tuple(f"{name} (version {tag['version']})" for name, tag in sorted(table.tags.list().items()))
        # By default Lance rewrites a fragment only once a tenth of its rows
        # are deleted. One person is far below that, so their rows would stay
        # in the data file behind a deletion marker. A zero threshold rewrites
        # every fragment that has a deleted row.
        with warnings.catch_warnings():
            # lancedb warns that a zero window breaks readers on older
            # versions. Breaking them is the point; the freeze pauses them.
            warnings.filterwarnings("ignore", message=r"optimize\(cleanup_older_than=0\)", category=UserWarning)
            table.optimize(
                cleanup_older_than=timedelta(0),
                compaction_options={"materialize_deletions_threshold": 0.0},
            )
        pruned = len(before - {v["version"] for v in table.list_versions()})
    for path in (data.registry, data.cache):
        if path.exists():
            with closing(sqlite3.connect(path)) as conn:
                conn.execute("VACUUM")
    return Compaction(pruned, kept, time.perf_counter() - started)


def erase(data: DataPaths, subject_id: str) -> Erasure:
    """Erase one person: delete from each registered store, then compact."""
    if not SUBJECT_ID.fullmatch(subject_id):
        raise ValueError(f"{subject_id!r} is not a subject_id")
    customers = load_customers(data.registry)
    person = next((c for c in customers if c.subject_id == subject_id), None)
    if person is None:
        raise UnknownSubject(f"{subject_id} is not in the registry")
    target = Target(person, SubjectMatcher(customers))
    deleted = {store: step(data, target) for store, step in REGISTERED}
    return Erasure(deleted, compact(data))
