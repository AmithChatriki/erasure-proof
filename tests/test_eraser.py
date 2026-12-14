import json
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime

import pytest
from retrieval_ci.index import LanceIndex

from erasure_proof import cache
from erasure_proof.ask import Searcher, ask
from erasure_proof.eraser import UnknownSubject, erase
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.oracle import Oracle, collateral, residuals
from erasure_proof.paths import DataPaths
from erasure_proof.registry import load_customers
from erasure_proof.ticket_index import load_documents, plan_index_update, ticket_subjects

NOW = datetime(2026, 12, 12, tzinfo=UTC)
# Stores that hold records, as opposed to derived copies that can be rebuilt.
RECORD_STORES = {"registry", "tickets", "chunks", "eval_questions"}


@pytest.fixture(scope="module")
def oracle(dataset):
    return Oracle(dataset)


@pytest.fixture(scope="module")
def served(built, embedder, tmp_path_factory) -> DataPaths:
    """The built stores after every customer eval question went through the ask path."""
    paths = DataPaths(tmp_path_factory.mktemp("served") / "data")
    shutil.copytree(built.root, paths.root)
    searcher = Searcher(LanceIndex(paths.index).records(), embedder)
    with closing(cache.connect(paths.cache)) as conn:
        for line in paths.eval_questions.read_text(encoding="utf-8").splitlines():
            ask(json.loads(line)["question"], searcher, conn, paths.logs, NOW)
    return paths


@pytest.fixture
def data(served, tmp_path) -> DataPaths:
    shutil.copytree(served.root, tmp_path / "data")
    return DataPaths(tmp_path / "data")


@pytest.fixture(scope="module")
def plain(dataset):
    """A customer with a unique name, only single-customer tickets and an eval question."""
    names = Counter(c.full_name for c in dataset.customers)
    shared = {s for t in dataset.tickets if len(t.subject_ids) > 1 for s in t.subject_ids}
    asked = {s for q in dataset.questions for s in q.subject_ids}
    return next(
        c
        for c in dataset.customers
        if names[c.full_name] == 1 and c.subject_id not in shared and c.subject_id in asked
    )


def test_the_report_counts_what_each_store_deleted(data, dataset, plain):
    report = erase(data, plain.subject_id)
    tickets = [t for t in dataset.tickets if plain.subject_id in t.subject_ids]
    questions = [q for q in dataset.questions if plain.subject_id in q.subject_ids]
    assert report["tickets"] == len(tickets)
    # The generator writes every ticket as two sections, so two chunks each.
    assert report["chunks"] == 2 * len(tickets)
    assert report["eval_questions"] == len(questions)
    assert report["registry"] == 1
    assert report["cache"] >= 1 and report["logs"] >= report["cache"]


def test_a_plain_customer_leaves_every_record_store_and_takes_no_one_else(oracle, data, plain):
    before = oracle.census(data)
    erase(data, plain.subject_id)
    after = oracle.census(data)
    assert not RECORD_STORES & residuals(after, plain.subject_id).keys()
    lost = collateral(before, after, erased={plain.subject_id})
    assert not {store for store, _ in lost} & RECORD_STORES


def test_v0_leaves_the_copies_the_plan_lists_as_later_changes(oracle, data, plain):
    erase(data, plain.subject_id)
    left = residuals(oracle.census(data), plain.subject_id)
    # No prune, and no knowledge of the summaries table.
    assert {"chunks@earlier", "ticket_summaries"} <= left.keys()
    # No VACUUM either, but whether the deleted row's bytes survive depends on
    # how SQLite was compiled: some builds default secure_delete on and zero
    # freed cells. The eval records this default next to its results.
    assert ("registry.sqlite bytes" in left) == (not secure_delete_default())


def secure_delete_default() -> bool:
    with closing(sqlite3.connect(":memory:")) as conn:
        return bool(conn.execute("PRAGMA secure_delete").fetchone()[0])


def test_no_cached_question_still_names_the_person(data, dataset, plain):
    erase(data, plain.subject_id)
    matcher = SubjectMatcher(dataset.customers)
    with closing(cache.connect(data.cache)) as conn:
        queries = [q for (q,) in conn.execute("SELECT query FROM responses")]
    assert all(plain.subject_id not in matcher.find(q) for q in queries)


def test_retired_rows_of_an_edited_ticket_survive_v0(oracle, data, dataset, embedder, plain):
    ticket = next(t for t in dataset.tickets if plain.subject_id in t.subject_ids)
    path = data.tickets / f"{ticket.doc_id}.md"
    path.write_text(path.read_text(encoding="utf-8").replace("doc_version: 1", "doc_version: 2"), encoding="utf-8")
    index = LanceIndex(data.index)
    index.apply(
        plan_index_update(
            index,
            load_documents(data.tickets, None),
            ticket_subjects(data.tickets),
            embedder,
            SubjectMatcher(load_customers(data.registry)),
        )
    )
    erase(data, plain.subject_id)
    # v0 deletes current rows only, so version 1's two chunks stay.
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
