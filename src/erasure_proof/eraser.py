"""Erase one person from every registered store.

It deletes the person's own tickets and redacts them from tickets they
share, which go back into the index as new versions through retrieval-ci's
update path. Then it deletes every chunk tagged with them in every
doc_version, retired ones included, every cached answer tagged with them
(the question names them or a retrieved chunk is theirs), their log key,
which leaves every log line written under it unreadable, and their eval
questions. Then it compacts the chunks table and prunes every earlier
version of it, so no checkout can read the deleted rows, and vacuums the
SQLite files, so their free pages are rewritten.

Before any of that it marks them `erasing` in the registry, and from then
on an ingest or a cached answer that would tag them is refused (freeze.py).

The registry row goes last, in `close`, and only once the verifier finds
the person nowhere else. Until then the row and the freeze stay, so the
operator can fix the cause and erase again. A backup restored later is
covered by the ledger (restore.py). The eraser has never heard of
ticket_summaries.
"""

import json
import re
import sqlite3
import time
import warnings
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import lancedb
from retrieval_ci.corpus import parse_document
from retrieval_ci.embedding import Embedder
from retrieval_ci.index import TABLE, LanceIndex

from erasure_proof import cache, freeze, ledger, log_keys
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.people import Customer
from erasure_proof.redaction import redact_ticket
from erasure_proof.registry import load_customers
from erasure_proof.ticket_index import files_subjects, plan_documents_update, ticket_subjects
from erasure_proof.verifier import Findings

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
    # The model the index was built with, for redacted tickets going back in.
    embedder: Embedder


def erase_tickets(data: DataPaths, target: Target) -> int:
    """Delete the person's own tickets and redact them from shared ones. Returns how many changed."""
    subject_id = target.person.subject_id
    involved = [(d, s) for d, s in ticket_subjects(data.tickets).items() if subject_id in s]
    for doc_id, subjects in involved:
        path = data.tickets / f"{doc_id}.md"
        redacted = None if subjects == (subject_id,) else redact_ticket(
            path.read_text(encoding="utf-8"), subject_id, target.matcher
        )
        if redacted is None:
            path.unlink()
        else:
            path.write_text(redacted, encoding="utf-8")
    return len(involved)


def erase_chunks(data: DataPaths, target: Target) -> int:
    if not (data.index / f"{TABLE}.lance").exists():
        return 0
    db = lancedb.connect(str(data.index))
    tagged = f"array_has_any(subject_ids, ['{target.person.subject_id}'])"
    # A shared ticket's current chunks carry both customers' tags, so the
    # delete below would take the other customer's only copy. Its redacted
    # version goes in first, through retrieval-ci's update path.
    rows = db.open_table(TABLE).search().where(f"{tagged} AND is_current").select(["doc_id"]).limit(None).to_list()
    # Read only those files: parsing every ticket again would double the erase time.
    redacted = sorted(p for p in {data.tickets / f"{row['doc_id']}.md" for row in rows} if p.exists())
    if redacted:
        index = LanceIndex(data.index)
        documents = {p.stem: parse_document(p.read_text(encoding="utf-8"), p.name) for p in redacted}
        subjects = files_subjects(redacted)
        index.apply(plan_documents_update(index, documents, subjects, target.embedder, target.matcher))
    # Every doc_version: a retired row is still a copy of them. Opened again
    # so the delete sees the version the ingest just wrote.
    return db.open_table(TABLE).delete(tagged).num_deleted_rows


def erase_cache(data: DataPaths, target: Target) -> int:
    if not data.cache.exists():
        return 0
    # By the row's provenance tags, not its question: an answer can quote the
    # person's ticket under a question that never names them.
    with closing(sqlite3.connect(data.cache)) as conn:
        return cache.delete_subject(conn, target.person.subject_id)


def erase_logs(data: DataPaths, target: Target) -> int:
    """Remove the person's log key. Returns 1, or 0 if they had none.

    The log files are not touched: every line naming them was encrypted
    under a share of this key, so without it no one can read those lines,
    including the copies in backups.
    """
    return log_keys.shred(data.log_keys, target.person.subject_id)


def erase_eval_questions(data: DataPaths, target: Target) -> int:
    if not data.eval_questions.exists():
        return 0
    lines = data.eval_questions.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if target.person.subject_id not in json.loads(line)["subject_ids"]]
    data.eval_questions.write_text("".join(kept), encoding="utf-8")
    return len(lines) - len(kept)


# The stores the eraser knows about, in the order it erases them. The
# registry is not among them: it holds the identifiers the other steps match
# on, and its row goes in `close`, once the verifier has found nothing else.
# A store missing from this list is never touched, which is what the
# verifier's own discovery exists to catch.
REGISTERED: tuple[tuple[str, Callable[[DataPaths, Target], int]], ...] = (
    ("tickets", erase_tickets),
    ("chunks", erase_chunks),
    ("cache", erase_cache),
    ("logs", erase_logs),
    ("eval_questions", erase_eval_questions),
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
    # Records each registered store deleted. For logs, the keys removed.
    deleted: dict[str, int]
    compaction: Compaction
    # The ledger row, where the verifier's verdict goes.
    request_id: int
    subject_id: str


def compact(data: DataPaths) -> Compaction:
    """Rewrite the chunks table without deleted rows, drop its earlier versions, vacuum SQLite.

    Timed on its own because it grows with the table, not with the person.
    The zero retention window breaks any reader still on an older version.
    The ask path is not one: its searcher holds its records in memory, and
    the freeze keeps it from caching the person again.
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
            # versions. Breaking them is the point: an older version is a copy.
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


def erase(
    data: DataPaths,
    subject_id: str,
    embedder: Embedder,
    operator: str = "not given",
    steps: tuple[tuple[str, Callable[[DataPaths, Target], int]], ...] | None = None,
) -> Erasure:
    """Erase one person: delete from each registered store, then compact.

    `steps` are the stores it erases, REGISTERED unless given. Only the demo
    passes more, to show an erasure that closes once the summaries table is
    registered too.

    The ledger row goes in first, so a crash partway still leaves a request
    that a restore will replay.
    """
    if not SUBJECT_ID.fullmatch(subject_id):
        raise ValueError(f"{subject_id!r} is not a subject_id")
    customers = load_customers(data.registry)
    person = next((c for c in customers if c.subject_id == subject_id), None)
    if person is None:
        raise UnknownSubject(f"{subject_id} is not in the registry")
    request_id = ledger.open_request(data, subject_id, operator, datetime.now(UTC))
    # Before any store: from here on, a write that tags them is refused.
    freeze.mark_erasing(data.registry, subject_id)
    target = Target(person, SubjectMatcher(customers), embedder)
    deleted = {store: step(data, target) for store, step in (REGISTERED if steps is None else steps)}
    compaction = compact(data)
    ledger.finish_request(data, request_id, deleted, datetime.now(UTC))
    return Erasure(deleted, compaction, request_id, subject_id)


@dataclass(frozen=True)
class Closed:
    # The registry row was deleted: nothing else holds the person.
    complete: bool
    # What kept the erasure open: stores the verifier found them in, and tagged versions.
    open_stores: tuple[str, ...]


def close(data: DataPaths, erasure: Erasure, findings: Findings) -> Closed:
    """Delete the registry row if the verifier found the person nowhere else, and record the verdict.

    The registry holds the person's identifiers until this step, so the
    verifier always finds them there; its stores do not keep the erasure
    open. Anything else does, a tagged version included, and then the row
    and the freeze stay so the operator can retry after fixing the cause.
    """
    registry = f"sqlite:{data.registry.relative_to(data.root).as_posix()}"
    own = {f"{registry}/customers", f"{registry} bytes"}
    open_stores = (*(s for s in findings.open_stores if s not in own), *erasure.compaction.kept_by_tags)
    if not open_stores:
        with closing(sqlite3.connect(data.registry)) as conn:
            with conn:
                conn.execute("DELETE FROM customers WHERE subject_id = ?", (erasure.subject_id,))
            conn.execute("VACUUM")
    ledger.record_verdict(data, erasure.request_id, list(open_stores))
    return Closed(not open_stores, open_stores)
