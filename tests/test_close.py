import shutil
import sqlite3
from collections import Counter
from contextlib import closing

import pytest

from erasure_proof import freeze
from erasure_proof.eraser import Compaction, Erasure, UnknownSubject, close, erase
from erasure_proof.registry import load_customers
from erasure_proof.verifier import Findings, verify

SUMMARIES = "lancedb:index/ticket_summaries.lance"


def _registered(paths, person):
    return person.subject_id in {c.subject_id for c in load_customers(paths.registry)}


def _verdicts(paths):
    with closing(sqlite3.connect(paths.ledger)) as conn:
        return [v for (v,) in conn.execute("SELECT verdict FROM erasures ORDER BY request_id")]


def _without_summaries(paths):
    # A stack whose every store is registered with the eraser.
    shutil.rmtree(paths.index / "ticket_summaries.lance")


def test_a_clean_erasure_closes_and_deletes_the_registry_row(served_copy, dataset, plain, embedder):
    _without_summaries(served_copy)
    erased = erase(served_copy, plain.subject_id, embedder)
    closed = close(served_copy, erased, verify(served_copy.root, plain, dataset.customers, embedder))
    assert closed.complete and closed.open_stores == ()
    assert not _registered(served_copy, plain)
    assert _verdicts(served_copy) == ["complete"]
    # Nothing is left anywhere, the registry's free pages included.
    assert verify(served_copy.root, plain, dataset.customers, embedder).complete
    # With the row gone, there is no one left to erase.
    with pytest.raises(UnknownSubject):
        erase(served_copy, plain.subject_id, embedder)


def test_an_incomplete_erasure_keeps_the_row_and_the_freeze(served_copy, dataset, plain, embedder):
    erased = erase(served_copy, plain.subject_id, embedder)
    closed = close(served_copy, erased, verify(served_copy.root, plain, dataset.customers, embedder))
    assert not closed.complete
    assert SUMMARIES in closed.open_stores
    assert not any("registry" in store for store in closed.open_stores)
    assert _registered(served_copy, plain)
    assert plain.subject_id not in freeze.live_subjects(served_copy.registry)
    assert _verdicts(served_copy) == ["incomplete: " + ", ".join(closed.open_stores)]


def test_a_retry_after_the_cause_is_fixed_closes_complete(served_copy, dataset, plain, embedder):
    erased = erase(served_copy, plain.subject_id, embedder)
    close(served_copy, erased, verify(served_copy.root, plain, dataset.customers, embedder))
    _without_summaries(served_copy)
    again = erase(served_copy, plain.subject_id, embedder)
    assert close(served_copy, again, verify(served_copy.root, plain, dataset.customers, embedder)).complete
    assert not _registered(served_copy, plain)


def test_a_tag_the_eraser_kept_keeps_the_erasure_open(served_copy, plain, embedder):
    registry_only = Counter({"sqlite:registry.sqlite/customers": 1, "sqlite:registry.sqlite bytes": 1})
    findings = Findings(("files:tickets",), registry_only, Counter(), Counter())
    tagged = Erasure({}, Compaction(1, ("audit (version 3)",), 0.1), 1, plain.subject_id)
    closed = close(served_copy, tagged, findings)
    assert closed.open_stores == ("audit (version 3)",) and _registered(served_copy, plain)
    untagged = Erasure({}, Compaction(1, (), 0.1), 1, plain.subject_id)
    assert close(served_copy, untagged, findings).complete
