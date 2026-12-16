import sqlite3
from contextlib import closing

from retrieval_ci.index import LanceIndex

from erasure_proof import cache, eraser, freeze, stack
from erasure_proof.ask import Searcher, ask
from erasure_proof.eraser import erase
from erasure_proof.evaluate import NOW
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.oracle import residuals
from erasure_proof.registry import load_customers
from erasure_proof.scenarios import edit_ticket


def _own_ticket(dataset, subject_id):
    return next(t.doc_id for t in dataset.tickets if t.subject_ids == (subject_id,))


def _versions(data, doc_id):
    return {(r.doc_version, r.is_current) for r in LanceIndex(data.index).records() if r.doc_id == doc_id}


def test_while_they_are_being_erased_an_ingest_for_them_is_refused_and_others_go_through(
    served_copy, dataset, embedder, plain
):
    other = next(c for c in dataset.customers if c.subject_id != plain.subject_id and _own(dataset, c))
    theirs, others = _own_ticket(dataset, plain.subject_id), _own_ticket(dataset, other.subject_id)
    edit_ticket(served_copy, theirs)
    edit_ticket(served_copy, others)
    freeze.mark_erasing(served_copy.registry, plain.subject_id)

    refused = stack.reindex(served_copy, embedder)

    assert refused == (theirs,)
    # Refused whole: version 1 stays current rather than being retired for nothing.
    assert _versions(served_copy, theirs) == {(1, True)}
    assert _versions(served_copy, others) == {(1, False), (2, True)}
    # The row is still there; only the mark keeps them out.
    assert plain.subject_id in {c.subject_id for c in load_customers(served_copy.registry)}


def test_an_ingest_planned_before_the_erasure_cannot_put_them_back(served_copy, oracle, dataset, embedder, plain):
    edit_ticket(served_copy, _own_ticket(dataset, plain.subject_id))
    pending = stack.plan_reindex(served_copy, embedder)
    erase(served_copy, plain.subject_id, embedder)
    stack.apply_ingest(served_copy, pending)
    assert "chunks" not in residuals(oracle.census(served_copy), plain.subject_id)


def test_a_searcher_loaded_before_the_erasure_answers_but_does_not_cache_them(served_copy, dataset, embedder, plain):
    searcher = Searcher(LanceIndex(served_copy.index).records(), embedder)
    matcher = SubjectMatcher(load_customers(served_copy.registry))
    erase(served_copy, plain.subject_id, embedder)
    question = f"Has the refund for {plain.full_name} reached the wallet?"
    with closing(cache.connect(served_copy.cache)) as conn:
        answer = ask(question, searcher, matcher, conn, served_copy.logs, NOW, served_copy.registry, served_copy.log_keys)
        assert answer.chunk_ids and not answer.cached
        assert cache.lookup(conn, cache.key(question)) is None
    with closing(sqlite3.connect(served_copy.cache)) as conn:
        tags = [t for (t,) in conn.execute("SELECT subject_ids FROM responses")]
    assert not any(plain.subject_id in t.split() for t in tags)


def test_a_planned_update_of_a_shared_ticket_is_refused_and_the_redacted_version_stays(
    served_copy, oracle, dataset, embedder
):
    ticket = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    sender, receiver = ticket.subject_ids
    edit_ticket(served_copy, ticket.doc_id)
    # Planned from version 2, which still names both of them.
    pending = stack.plan_reindex(served_copy, embedder)
    erase(served_copy, sender, embedder)
    assert stack.apply_ingest(served_copy, pending) == (ticket.doc_id,)
    assert "chunks" not in residuals(oracle.census(served_copy), sender)
    rows = [r for r in LanceIndex(served_copy.index).records() if r.doc_id == ticket.doc_id]
    assert {(r.doc_version, r.is_current, r.subject_ids) for r in rows} == {(3, True, (receiver,))}


def test_they_are_out_of_the_live_set_before_the_first_store_is_touched(served_copy, embedder, plain, monkeypatch):
    seen = []
    (name, first), *rest = eraser.REGISTERED

    def watched(data, target):
        seen.append(plain.subject_id in freeze.live_subjects(data.registry))
        return first(data, target)

    monkeypatch.setattr(eraser, "REGISTERED", ((name, watched), *rest))
    erase(served_copy, plain.subject_id, embedder)
    assert seen == [False]


def _own(dataset, customer):
    return any(t.subject_ids == (customer.subject_id,) for t in dataset.tickets)
