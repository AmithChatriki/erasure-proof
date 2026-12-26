import sqlite3
from contextlib import closing

import lancedb
import pytest
from retrieval_ci.index import TABLE

from erasure_proof import cache, stack
from erasure_proof.eraser import UnknownSubject, compact, erase
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.oracle import collateral, residuals
from erasure_proof.paths import DataPaths
from erasure_proof.results import RECORD_STORES
from erasure_proof.scenarios import edit_ticket, tag_index

# The record stores the eraser itself empties. The registry row goes when
# the erasure closes (test_close.py).
ERASED = RECORD_STORES - {"registry"}



@pytest.fixture
def data(served_copy):
    return served_copy


def test_the_report_counts_what_each_store_deleted(data, dataset, plain, embedder):
    report = erase(data, plain.subject_id, embedder).deleted
    tickets = [t for t in dataset.tickets if plain.subject_id in t.subject_ids]
    questions = [q for q in dataset.questions if plain.subject_id in q.subject_ids]
    assert report["tickets"] == len(tickets)
    # The generator writes every ticket as two sections, so two chunks each.
    assert report["chunks"] == 2 * len(tickets)
    assert report["eval_questions"] == len(questions)
    # The registry row is not the eraser's: it goes when the erasure closes.
    assert "registry" not in report
    # Every question that names them was asked once, so it left one cache row.
    # The cache also loses answers that quote their tickets under other questions.
    named = sum(1 for q in questions if plain.full_name in q.question)
    assert report["cache"] >= named >= 1
    # The logs lose their one key, not lines.
    assert report["logs"] == 1


def test_a_plain_customer_leaves_every_record_store_and_takes_no_one_else(oracle, data, plain, embedder):
    before = oracle.census(data)
    erase(data, plain.subject_id, embedder)
    after = oracle.census(data)
    # The registry row stays until the erasure closes (test_close.py).
    assert not ERASED & residuals(after, plain.subject_id).keys()
    lost = collateral(before, after, erased={plain.subject_id})
    assert not {store for store, _ in lost} & RECORD_STORES


def test_compaction_leaves_no_earlier_version_or_free_page(oracle, data, plain, embedder):
    erasure = erase(data, plain.subject_id, embedder)
    left = residuals(oracle.census(data), plain.subject_id)
    assert not {"chunks@earlier", "cache.sqlite bytes"} & left.keys()
    assert erasure.compaction.versions_pruned >= 1 and erasure.compaction.kept_by_tags == ()
    # Still no knowledge of the summaries table.
    assert "ticket_summaries" in left


def test_deleted_rows_are_rewritten_out_of_the_data_files(data, plain, embedder):
    erase(data, plain.subject_id, embedder)
    table = lancedb.connect(str(data.index)).open_table(TABLE)
    # Lance's default would keep one person's rows behind a deletion marker.
    assert table.stats()["num_deleted_rows"] == 0
    assert len(table.list_versions()) == 1


def test_a_tagged_version_is_kept_and_reported_never_deleted(data, plain, embedder):
    version = tag_index(data, "audit")
    erasure = erase(data, plain.subject_id, embedder)
    table = lancedb.connect(str(data.index)).open_table(TABLE)
    assert erasure.compaction.kept_by_tags == (f"audit (version {version})",)
    assert table.tags.get_version("audit") == version
    table.checkout(version)
    assert any(plain.subject_id in row["subject_ids"] for row in table.to_arrow().to_pylist())


def test_vacuum_rewrites_free_pages_where_sqlite_keeps_them(tmp_path):
    # This build zeroes deleted rows by default, so the test turns that off
    # to stand in for builds that do not.
    db = tmp_path / "registry.sqlite"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA secure_delete = OFF")
        conn.execute("CREATE TABLE customers (subject_id TEXT, email TEXT)")
        conn.execute("INSERT INTO customers VALUES ('a', 'kept.on.disk@example.com')")
        conn.execute("DELETE FROM customers")
    assert b"kept.on.disk@example.com" in db.read_bytes()
    compact(DataPaths(tmp_path))
    assert b"kept.on.disk@example.com" not in db.read_bytes()


def test_no_cached_question_still_names_the_person(data, dataset, plain, embedder):
    erase(data, plain.subject_id, embedder)
    matcher = SubjectMatcher(dataset.customers)
    with closing(cache.connect(data.cache)) as conn:
        queries = [q for (q,) in conn.execute("SELECT query FROM responses")]
    assert all(plain.subject_id not in matcher.find(q) for q in queries)


def test_retired_rows_of_an_edited_ticket_go_too(oracle, data, dataset, embedder, plain):
    ticket = next(t for t in dataset.tickets if plain.subject_id in t.subject_ids)
    edit_ticket(data, ticket.doc_id)
    stack.reindex(data, embedder)
    erase(data, plain.subject_id, embedder)
    assert "chunks" not in residuals(oracle.census(data), plain.subject_id)
    rows = lancedb.connect(str(data.index)).open_table(TABLE).to_arrow().to_pylist()
    assert not [r for r in rows if r["doc_id"] == ticket.doc_id]


def test_a_shared_ticket_is_redacted_and_the_other_customer_keeps_it(oracle, data, dataset, embedder):
    ticket = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    sender, receiver = ticket.subject_ids
    before = oracle.census(data)
    erase(data, sender, embedder)
    after = oracle.census(data)
    # Cached answers that quoted the ticket go with the sender's tag; the cache refills.
    lost = collateral(before, after, erased={sender})
    assert not {store for store, _ in lost} & RECORD_STORES
    assert not ERASED & residuals(after, sender).keys()
    assert _ticket_rows(data, ticket.doc_id) == {(2, True, (receiver,))}


def test_no_version_of_an_edited_shared_ticket_keeps_the_person(data, dataset, embedder):
    ticket = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    sender, receiver = ticket.subject_ids
    edit_ticket(data, ticket.doc_id)
    stack.reindex(data, embedder)
    erase(data, sender, embedder)
    # Version 1 is retired and names both, so it goes whole: the receiver
    # keeps only the redacted version, which is the one search serves.
    assert _ticket_rows(data, ticket.doc_id) == {(3, True, (receiver,))}
    matcher = SubjectMatcher(dataset.customers)
    texts = [r["text"] for r in lancedb.connect(str(data.index)).open_table(TABLE).to_arrow().to_pylist()]
    assert all(sender not in matcher.find(text) for text in texts)


def _ticket_rows(data, doc_id):
    rows = lancedb.connect(str(data.index)).open_table(TABLE).to_arrow().to_pylist()
    return {(r["doc_version"], r["is_current"], tuple(r["subject_ids"])) for r in rows if r["doc_id"] == doc_id}


def test_erasing_both_customers_of_a_shared_ticket_removes_it(oracle, data, dataset, embedder):
    ticket = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    for subject_id in ticket.subject_ids:
        erase(data, subject_id, embedder)
    # The second erasure finds a ticket that names only them, so it deletes it.
    assert not (data.tickets / f"{ticket.doc_id}.md").exists()
    census = oracle.census(data)
    assert all(not ERASED & residuals(census, s).keys() for s in ticket.subject_ids)


def test_an_unknown_or_malformed_subject_is_refused(data, embedder):
    with pytest.raises(UnknownSubject):
        erase(data, "00000000-0000-4000-8000-000000000000", embedder)
    with pytest.raises(ValueError, match="not a subject_id"):
        erase(data, "x'] OR true OR array_has_any(subject_ids, ['y", embedder)


def test_a_cached_answer_that_quotes_them_under_another_question_goes(oracle, data, dataset, embedder):
    # Someone whose ticket a cached answer quotes under a question about someone else.
    matcher = SubjectMatcher(dataset.customers)
    with closing(sqlite3.connect(data.cache)) as conn:
        rows = conn.execute("SELECT query, subject_ids FROM responses").fetchall()
    person, query = next(
        (s, query) for query, tags in rows for s in tags.split() if s not in matcher.find(query)
    )
    erasure = erase(data, person, embedder).deleted
    with closing(sqlite3.connect(data.cache)) as conn:
        assert conn.execute("SELECT count(*) FROM responses WHERE query = ?", (query,)).fetchone() == (0,)
    assert erasure["cache"] >= 1
    assert "cache" not in residuals(oracle.census(data), person)
