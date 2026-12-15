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



@pytest.fixture
def data(served_copy):
    return served_copy


def test_the_report_counts_what_each_store_deleted(data, dataset, plain):
    report = erase(data, plain.subject_id).deleted
    tickets = [t for t in dataset.tickets if plain.subject_id in t.subject_ids]
    questions = [q for q in dataset.questions if plain.subject_id in q.subject_ids]
    assert report["tickets"] == len(tickets)
    # The generator writes every ticket as two sections, so two chunks each.
    assert report["chunks"] == 2 * len(tickets)
    assert report["eval_questions"] == len(questions)
    assert report["registry"] == 1
    # Every question that names them was asked once, so it left one cache row and one log line.
    # The cache also loses answers that quote their tickets under other questions.
    named = sum(1 for q in questions if plain.full_name in q.question)
    assert report["logs"] >= named and report["cache"] >= named >= 1


def test_a_plain_customer_leaves_every_record_store_and_takes_no_one_else(oracle, data, plain):
    before = oracle.census(data)
    erase(data, plain.subject_id)
    after = oracle.census(data)
    assert not RECORD_STORES & residuals(after, plain.subject_id).keys()
    lost = collateral(before, after, erased={plain.subject_id})
    assert not {store for store, _ in lost} & RECORD_STORES


def test_compaction_leaves_no_earlier_version_or_free_page(oracle, data, plain):
    erasure = erase(data, plain.subject_id)
    left = residuals(oracle.census(data), plain.subject_id)
    assert not {"chunks@earlier", "registry.sqlite bytes", "cache.sqlite bytes"} & left.keys()
    assert erasure.compaction.versions_pruned >= 1 and erasure.compaction.kept_by_tags == ()
    # Still no knowledge of the summaries table.
    assert "ticket_summaries" in left


def test_deleted_rows_are_rewritten_out_of_the_data_files(data, plain):
    erase(data, plain.subject_id)
    table = lancedb.connect(str(data.index)).open_table(TABLE)
    # Lance's default would keep one person's rows behind a deletion marker.
    assert table.stats()["num_deleted_rows"] == 0
    assert len(table.list_versions()) == 1


def test_a_tagged_version_is_kept_and_reported_never_deleted(data, plain):
    version = tag_index(data, "audit")
    erasure = erase(data, plain.subject_id)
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


def test_no_cached_question_still_names_the_person(data, dataset, plain):
    erase(data, plain.subject_id)
    matcher = SubjectMatcher(dataset.customers)
    with closing(cache.connect(data.cache)) as conn:
        queries = [q for (q,) in conn.execute("SELECT query FROM responses")]
    assert all(plain.subject_id not in matcher.find(q) for q in queries)


def test_retired_rows_of_an_edited_ticket_survive(oracle, data, dataset, embedder, plain):
    ticket = next(t for t in dataset.tickets if plain.subject_id in t.subject_ids)
    edit_ticket(data, ticket.doc_id)
    stack.reindex(data, embedder)
    erase(data, plain.subject_id)
    # The eraser deletes current rows only, so version 1's two chunks stay.
    assert residuals(oracle.census(data), plain.subject_id)["chunks"] == 2


def test_v0_deletes_a_shared_ticket_from_the_other_customer_too(oracle, data, dataset):
    ticket = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    sender, receiver = ticket.subject_ids
    before = oracle.census(data)
    erase(data, sender)
    lost = collateral(before, oracle.census(data), erased={sender})
    assert lost[("tickets", receiver)] >= 1


def test_an_erased_or_malformed_subject_is_refused(data, plain):
    erase(data, plain.subject_id)
    with pytest.raises(UnknownSubject):
        erase(data, plain.subject_id)
    with pytest.raises(ValueError, match="not a subject_id"):
        erase(data, "x'] OR true OR array_has_any(subject_ids, ['y")


def test_a_cached_answer_that_quotes_them_under_another_question_goes(oracle, data, dataset):
    # Someone whose ticket a cached answer quotes under a question about someone else.
    matcher = SubjectMatcher(dataset.customers)
    with closing(sqlite3.connect(data.cache)) as conn:
        rows = conn.execute("SELECT query, subject_ids FROM responses").fetchall()
    person, query = next(
        (s, query) for query, tags in rows for s in tags.split() if s not in matcher.find(query)
    )
    erasure = erase(data, person).deleted
    with closing(sqlite3.connect(data.cache)) as conn:
        assert conn.execute("SELECT count(*) FROM responses WHERE query = ?", (query,)).fetchone() == (0,)
    assert erasure["cache"] >= 1
    assert "cache" not in residuals(oracle.census(data), person)
