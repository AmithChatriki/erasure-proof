import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import lancedb
import numpy as np
import pytest

from erasure_proof import cache, logs
from erasure_proof.backup import run_nightly
from erasure_proof.oracle import Oracle, UnknownStore, collateral, residuals
from erasure_proof.paths import DataPaths

NOW = datetime(2026, 12, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def oracle(dataset):
    return Oracle(dataset)


@pytest.fixture
def data(built, tmp_path) -> DataPaths:
    """A private copy of the built stores, safe to delete from."""
    shutil.copytree(built.root, tmp_path / "data")
    return DataPaths(tmp_path / "data")


@pytest.fixture(scope="module")
def namesakes(dataset):
    by_name: dict[str, list] = {}
    for c in dataset.customers:
        by_name.setdefault(c.full_name, []).append(c)
    return next(pair for pair in by_name.values() if len(pair) == 2)


def tickets_of(dataset, subject_id):
    return [t for t in dataset.tickets if subject_id in t.mentions]


def test_a_fresh_build_holds_every_customer_where_the_generator_put_them(oracle, built, dataset):
    census = oracle.census(built)
    questions = Counter(s for q in dataset.questions for s in q.subject_ids)
    for c in dataset.customers:
        assert census["registry", c.subject_id] == 1
        assert census["registry.sqlite bytes", c.subject_id] == 1
        assert census["tickets", c.subject_id] == len(tickets_of(dataset, c.subject_id))
        assert census["chunks", c.subject_id] >= 1
        assert census["ticket_summaries", c.subject_id] >= 1
        assert census["eval_questions", c.subject_id] == questions[c.subject_id]


def test_a_namesake_s_ticket_is_not_counted_for_the_other_namesake(oracle, built, dataset, namesakes):
    census = oracle.census(built)
    for person in namesakes:
        assert census["tickets", person.subject_id] == len(tickets_of(dataset, person.subject_id))


def test_a_deleted_sqlite_row_stays_in_the_file_until_vacuum(oracle, data, namesakes):
    person = namesakes[0]
    with closing(sqlite3.connect(data.registry)) as conn, conn:
        conn.execute("PRAGMA secure_delete = OFF")
        conn.execute("DELETE FROM customers WHERE subject_id = ?", (person.subject_id,))
    left = residuals(oracle.census(data), person.subject_id)
    assert "registry" not in left and left["registry.sqlite bytes"] == 1

    with closing(sqlite3.connect(data.registry)) as conn:
        conn.execute("VACUUM")
    assert "registry.sqlite bytes" not in residuals(oracle.census(data), person.subject_id)


def test_deleted_chunks_stay_readable_in_earlier_versions_until_pruned(oracle, data, dataset, namesakes):
    person = namesakes[0]
    table = lancedb.connect(str(data.index)).open_table("chunks")
    table.delete(f"array_has_any(subject_ids, ['{person.subject_id}'])")
    left = residuals(oracle.census(data), person.subject_id)
    assert "chunks" not in left and left["chunks@earlier"] >= 1

    with pytest.warns(UserWarning, match="removes every version"):
        table.optimize(cleanup_older_than=timedelta(0))
    assert "chunks@earlier" not in residuals(oracle.census(data), person.subject_id)


def test_deleting_a_shared_ticket_is_collateral_for_the_other_customer(oracle, data, dataset):
    ticket = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    sender, receiver = ticket.subject_ids
    before = oracle.census(data)
    (data.tickets / f"{ticket.doc_id}.md").unlink()
    lost = collateral(before, oracle.census(data), erased={sender})
    assert lost == {("tickets", receiver): 1}


def test_a_backup_taken_before_erasure_still_holds_the_person(oracle, data, tmp_path, namesakes):
    person = namesakes[0]
    backups = tmp_path / "backups"
    run_nightly(data.root, backups, date(2026, 12, 11))
    with closing(sqlite3.connect(data.registry)) as conn, conn:
        conn.execute("DELETE FROM customers WHERE subject_id = ?", (person.subject_id,))
    assert residuals(oracle.census(data, backups), person.subject_id)["backups"] == 1


def test_cached_and_logged_questions_count_for_who_they_name(oracle, data, dataset):
    customers = {c.subject_id: c for c in dataset.customers}
    # An eval question that names its customer by full name only, so only the
    # question's owner can make the name count.
    question, customer = next(
        (q.question, customers[q.subject_ids[0]])
        for q in dataset.questions
        if customers[q.subject_ids[0]].full_name in q.question
    )
    adhoc = f"Is the account with mobile {customer.mobile} still limited?"
    unrelated = ("ticket-0000@1#00",)
    with closing(cache.connect(data.cache)) as conn:
        for q in (question, adhoc):
            cache.store(conn, cache.Entry(q, np.zeros(4, np.float32), unrelated, "Refund started.", ()), NOW)
            logs.append(data.logs, NOW, {"query": q, "chunk_ids": list(unrelated), "snippet": ""}, ())
    census = oracle.census(data)
    # The eval question counts by its owner, the ad hoc one by the mobile number in it.
    assert census["cache", customer.subject_id] == 2
    assert census["logs", customer.subject_id] == 2


def test_a_file_the_oracle_does_not_know_stops_the_census(oracle, data):
    (data.root / "export.csv").write_text("name,mobile\n", encoding="utf-8")
    with pytest.raises(UnknownStore, match="export.csv"):
        oracle.census(data)
