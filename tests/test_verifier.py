import hashlib
import sqlite3
from contextlib import closing

import pytest

from erasure_proof.eraser import erase
from erasure_proof.oracle import residuals
from erasure_proof.verifier import verify

# The oracle's name for each store the verifier discovers in a built data folder.
ORACLE_NAME = {
    "sqlite:registry.sqlite/customers": "registry",
    "files:tickets": "tickets",
    "lancedb:index/chunks.lance": "chunks",
    "lancedb:index/ticket_summaries.lance": "ticket_summaries",
    "sqlite:cache.sqlite/responses": "cache",
    "files:logs": "logs",
    "files:eval": "eval_questions",
}


def as_oracle(counts) -> dict[str, int]:
    return {ORACLE_NAME[store]: n for store, n in counts.items() if n}


def current_only(census_left) -> dict[str, int]:
    # v0 probes stores as they stand: no earlier versions, no raw bytes, no backups.
    return {store: n for store, n in census_left.items() if store in ORACLE_NAME.values()}


@pytest.fixture(scope="module")
def namesakes(dataset):
    by_name: dict[str, list] = {}
    for c in dataset.customers:
        by_name.setdefault(c.full_name, []).append(c)
    return next(pair for pair in by_name.values() if len(pair) == 2)


def test_discovery_finds_every_store_the_service_writes(served, dataset, plain):
    findings = verify(served.root, plain, dataset.customers)
    assert set(findings.stores) == ORACLE_NAME.keys()


def test_before_erasure_it_finds_what_the_oracle_counts(oracle, served, dataset, plain):
    findings = verify(served.root, plain, dataset.customers)
    assert as_oracle(findings.residuals) == current_only(residuals(oracle.census(served), plain.subject_id))


def test_after_v0_it_reports_the_store_the_eraser_never_heard_of(oracle, served_copy, dataset, plain):
    erase(served_copy, plain.subject_id)
    findings = verify(served_copy.root, plain, dataset.customers)
    assert not findings.complete
    assert "lancedb:index/ticket_summaries.lance" in findings.residuals
    assert as_oracle(findings.residuals) == current_only(residuals(oracle.census(served_copy), plain.subject_id))


def test_a_name_shared_with_someone_kept_is_reported_apart(served, dataset, namesakes):
    erased, kept = namesakes
    findings = verify(served.root, erased, dataset.customers)
    own = [t for t in dataset.tickets if erased.subject_id in t.mentions]
    theirs = [t for t in dataset.tickets if kept.subject_id in t.mentions and erased.subject_id not in t.mentions]
    # A ticket counts as a residual only on an identifier the namesake lacks.
    # The kept customer's tickets name them by the shared name at most.
    assert findings.residuals["files:tickets"] <= len(own)
    assert findings.residuals["files:tickets"] + findings.namesake_hits["files:tickets"] >= len(own)
    assert findings.namesake_hits["files:tickets"] >= len(theirs)


def test_a_store_nobody_registered_is_searched(served_copy, dataset, plain):
    exports = served_copy.root / "exports"
    exports.mkdir()
    (exports / "march.csv").write_text(f"id,contact\n1,{plain.email.upper()}\n", encoding="utf-8")
    digits = "".join(ch for ch in plain.mobile if ch.isdigit())[-10:]
    with closing(sqlite3.connect(served_copy.root / "analytics.db")) as conn, conn:
        conn.execute("CREATE TABLE events (note TEXT, n INTEGER)")
        conn.execute("INSERT INTO events VALUES (?, 1)", (f"callback to {digits[:5]}-{digits[5:]}",))
    findings = verify(served_copy.root, plain, dataset.customers)
    assert findings.residuals["files:exports"] == 1
    assert findings.residuals["sqlite:analytics.db/events"] == 1


def test_verifying_writes_nothing(served_copy, dataset, plain):
    def digest():
        return {
            p.relative_to(served_copy.root): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in served_copy.root.rglob("*")
            if p.is_file()
        }

    before = digest()
    verify(served_copy.root, plain, dataset.customers)
    assert digest() == before


def test_each_line_of_a_jsonl_file_is_its_own_record(served_copy, dataset, plain):
    before = verify(served_copy.root, plain, dataset.customers).residuals["files:logs"]
    extra = served_copy.logs / "requests-2026-12-13.jsonl"
    extra.write_text(f'{{"query": "{plain.full_name}"}}\n{{"query": "{plain.email}"}}\n', encoding="utf-8")
    assert verify(served_copy.root, plain, dataset.customers).residuals["files:logs"] == before + 2
