"""Erase one person from every registered store. Version 0.

This is the baseline the first evaluation run measures, built to the plan's
v0 scope: it deletes what a straightforward implementation would delete and
stops there. It removes the person's tickets, their current chunks, the
cached answers and log lines whose question names them, their eval
questions and, last, their registry row.

It does not redact shared tickets (the other customer's ticket goes too),
touch retired rows or earlier table versions, compact LanceDB or vacuum
SQLite, look inside cached or logged answers, freeze ingest, or handle
backups. It has never heard of ticket_summaries. Each gap is a later change,
measured against this baseline one at a time.
"""

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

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


def erase(data: DataPaths, subject_id: str) -> dict[str, int]:
    """Erase one person. Returns how many records each store deleted."""
    if not SUBJECT_ID.fullmatch(subject_id):
        raise ValueError(f"{subject_id!r} is not a subject_id")
    customers = load_customers(data.registry)
    person = next((c for c in customers if c.subject_id == subject_id), None)
    if person is None:
        raise UnknownSubject(f"{subject_id} is not in the registry")
    target = Target(person, SubjectMatcher(customers))
    return {store: step(data, target) for store, step in REGISTERED}
