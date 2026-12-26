import hashlib
import sqlite3
from collections import Counter
from contextlib import closing

import lancedb
import pytest
from retrieval_ci.index import TABLE

from erasure_proof.eraser import erase
from erasure_proof.oracle import residuals
from erasure_proof.scenarios import tag_index
from erasure_proof.score import CHUNKS, ORACLE_STORE, PossibleSplit, split_possible, versions_found
from erasure_proof.verifier import Findings, verify

def as_oracle(counts) -> dict[str, int]:
    # Current stores only; earlier versions are compared as a count of versions.
    return {ORACLE_STORE[store]: n for store, n in counts.items() if n and store in ORACLE_STORE}


def current_only(census_left) -> dict[str, int]:
    # Record counts of the stores as they stand: no earlier versions, no raw bytes, no backups.
    return {store: n for store, n in census_left.items() if store in ORACLE_STORE.values()}


@pytest.fixture(scope="module")
def namesakes(dataset):
    by_name: dict[str, list] = {}
    for c in dataset.customers:
        by_name.setdefault(c.full_name, []).append(c)
    return next(pair for pair in by_name.values() if len(pair) == 2)


def test_discovery_finds_every_store_the_service_writes(served, dataset, plain, embedder):
    findings = verify(served.root, plain, dataset.customers, embedder)
    tables = ("lancedb:index/chunks.lance", "lancedb:index/ticket_summaries.lance")
    probed = {
        *(f"{t} {view}" for t in tables for view in ("files", "bytes", "vectors")),
        "sqlite:cache.sqlite/responses vectors",
    }
    assert set(findings.stores) == ORACLE_STORE.keys() | probed


def test_before_erasure_it_finds_what_the_oracle_counts(oracle, served, dataset, plain, embedder):
    findings = verify(served.root, plain, dataset.customers, embedder)
    assert as_oracle(findings.residuals) == current_only(residuals(oracle.census(served), plain.subject_id))


def test_after_v0_it_reports_the_store_the_eraser_never_heard_of(oracle, served_copy, dataset, plain, embedder):
    erase(served_copy, plain.subject_id, embedder)
    findings = verify(served_copy.root, plain, dataset.customers, embedder)
    assert not findings.complete
    assert "lancedb:index/ticket_summaries.lance" in findings.residuals
    assert as_oracle(findings.residuals) == current_only(residuals(oracle.census(served_copy), plain.subject_id))


@pytest.fixture(scope="module")
def pairs(dataset):
    by_name: dict[str, list] = {}
    for c in dataset.customers:
        by_name.setdefault(c.full_name, []).append(c)
    return [pair for pair in by_name.values() if len(pair) == 2]


def test_nothing_of_a_namesake_slips_past_unflagged(oracle, served, dataset, pairs, embedder):
    census = oracle.census(served)
    for person in [c for pair in pairs for c in pair]:
        findings = verify(served.root, person, dataset.customers, embedder)
        left = current_only(residuals(census, person.subject_id))
        for store, name in ORACLE_STORE.items():
            # Everything confirmed is really theirs, and everything really
            # theirs is either confirmed or flagged as possible.
            assert findings.residuals[store] <= left.get(name, 0), (person.full_name, store)
            assert findings.residuals[store] + findings.possible[store] >= left.get(name, 0), (person.full_name, store)
        assert not findings.complete


def test_a_document_link_confirms_a_chunk_that_names_them_only_by_the_shared_name(served, dataset, namesakes, embedder):
    person, _ = namesakes
    findings = verify(served.root, person, dataset.customers, embedder)
    # Each ticket is two chunks, and only the first carries the contact line.
    # The second greets the customer by a shared alias and is confirmed
    # through its doc_id.
    assert findings.residuals["files:tickets"] > 0
    assert findings.residuals["lancedb:index/chunks.lance"] == 2 * findings.residuals["files:tickets"]


def test_the_kept_namesakes_own_identifier_settles_a_shared_name(served, dataset, namesakes, embedder):
    person, kept = namesakes
    findings = verify(served.root, person, dataset.customers, embedder)
    contactable = [
        t
        for t in dataset.tickets
        if person.subject_id not in t.mentions and {"mobile", "email"} & set(t.mentions.get(kept.subject_id, ()))
    ]
    assert contactable
    assert findings.settled["files:tickets"] >= len(contactable)
    # Each settled ticket's reply chunk greets the customer by the shared
    # alias and nothing else, so only its doc_id can settle it.
    assert findings.settled["lancedb:index/chunks.lance"] >= findings.settled["files:tickets"]


def test_after_erasing_a_namesake_the_check_stays_open_until_reviewed(oracle, served_copy, dataset, namesakes, embedder):
    person, _ = namesakes
    erase(served_copy, person.subject_id, embedder)
    findings = verify(served_copy.root, person, dataset.customers, embedder)
    left = residuals(oracle.census(served_copy), person.subject_id)
    # Without the tickets there is nothing to confirm the summaries by, but
    # they are still the person's, and the check does not pass.
    # Only the registry still confirms them, and it keeps its row until the erasure closes.
    assert set(findings.residuals) <= {"sqlite:registry.sqlite/customers", "sqlite:registry.sqlite bytes"}
    assert not findings.complete
    split = split_possible(findings, left)
    assert split["lancedb:index/ticket_summaries.lance"].theirs == left["ticket_summaries"]
    assert split["files:tickets"] == PossibleSplit(0, findings.possible["files:tickets"])


def test_split_possible_counts_what_the_verifier_could_not_confirm():
    findings = Findings(("files:tickets",), Counter({"files:tickets": 2}), Counter({"files:tickets": 5}), Counter())
    assert split_possible(findings, {"tickets": 4}) == {"files:tickets": PossibleSplit(2, 3)}
    assert split_possible(findings, {"tickets": 2}) == {"files:tickets": PossibleSplit(0, 5)}


def test_a_store_nobody_registered_is_searched(served_copy, dataset, plain, embedder):
    exports = served_copy.root / "exports"
    exports.mkdir()
    (exports / "march.csv").write_text(f"id,contact\n1,{plain.email.upper()}\n", encoding="utf-8")
    digits = "".join(ch for ch in plain.mobile if ch.isdigit())[-10:]
    with closing(sqlite3.connect(served_copy.root / "analytics.db")) as conn, conn:
        conn.execute("CREATE TABLE events (note TEXT, n INTEGER)")
        conn.execute("INSERT INTO events VALUES (?, 1)", (f"callback to {digits[:5]}-{digits[5:]}",))
    findings = verify(served_copy.root, plain, dataset.customers, embedder)
    assert findings.residuals["files:exports"] == 1
    assert findings.residuals["sqlite:analytics.db/events"] == 1


def test_verifying_writes_nothing(served_copy, dataset, plain, embedder):
    def digest():
        return {
            p.relative_to(served_copy.root): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in served_copy.root.rglob("*")
            if p.is_file()
        }

    before = digest()
    verify(served_copy.root, plain, dataset.customers, embedder)
    assert digest() == before


def test_each_line_of_a_jsonl_file_is_its_own_record(served_copy, dataset, plain, embedder):
    before = verify(served_copy.root, plain, dataset.customers, embedder).residuals["files:logs"]
    extra = served_copy.logs / "requests-2026-12-13.jsonl"
    extra.write_text(f'{{"query": "{plain.full_name}"}}\n{{"query": "{plain.email}"}}\n', encoding="utf-8")
    assert verify(served_copy.root, plain, dataset.customers, embedder).residuals["files:logs"] == before + 2


def test_a_namesakes_identifier_in_a_cached_answer_settles_nothing(served_copy, dataset, namesakes, embedder):
    person, kept = namesakes
    before = verify(served_copy.root, person, dataset.customers, embedder)
    with closing(sqlite3.connect(served_copy.cache)) as conn, conn:
        conn.execute(
            "INSERT INTO responses VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("k", f"Is the refund for {person.full_name} done?", b"", "ticket-9999@1#00", f"Registered mobile: {kept.mobile}.", "", "2026-12-12"),
        )
    after = verify(served_copy.root, person, dataset.customers, embedder)
    # The question may be about the person and the snippet about the namesake.
    store = "sqlite:cache.sqlite/responses"
    assert after.possible[store] == before.possible[store] + 1
    assert after.settled[store] == before.settled[store]


def delete_without_compacting(data, person, batches=2):
    """Delete the person's chunks in `batches` commits and leave every earlier version in place."""
    table = lancedb.connect(str(data.index)).open_table(TABLE)
    doc_ids = sorted({r["doc_id"] for r in table.to_arrow().to_pylist() if person.subject_id in r["subject_ids"]})
    for part in (doc_ids[i::batches] for i in range(batches)):
        table.delete("doc_id IN (" + ", ".join(f"'{d}'" for d in part) + ")")


def test_every_earlier_version_is_probed_and_matches_the_oracle(oracle, served_copy, dataset, plain, embedder):
    delete_without_compacting(served_copy, plain)
    # One more commit, about someone else, so one earlier version no longer holds the person.
    table = lancedb.connect(str(served_copy.index)).open_table(TABLE)
    other = next(r["doc_id"] for r in table.to_arrow().to_pylist() if plain.subject_id not in r["subject_ids"])
    table.delete(f"doc_id = '{other}'")
    findings = verify(served_copy.root, plain, dataset.customers, embedder)
    held = residuals(oracle.census(served_copy), plain.subject_id)["chunks@earlier"]
    assert held == 2
    assert versions_found(findings) == held
    assert {f"{CHUNKS}@v1", f"{CHUNKS}@v2", f"{CHUNKS}@v3"} <= set(findings.stores)
    # The current version no longer holds them; only the checkouts do.
    assert findings.residuals[CHUNKS] == 0 and not findings.complete


def test_after_an_erasure_no_earlier_version_is_left_to_probe(served_copy, dataset, plain, embedder):
    erase(served_copy, plain.subject_id, embedder)
    findings = verify(served_copy.root, plain, dataset.customers, embedder)
    assert not [store for store in findings.stores if "@v" in store]


def test_a_tagged_version_is_found_without_the_erasers_report(served_copy, dataset, plain, embedder):
    version = tag_index(served_copy, "audit")
    erase(served_copy, plain.subject_id, embedder)
    findings = verify(served_copy.root, plain, dataset.customers, embedder)
    assert findings.residuals[f"{CHUNKS}@v{version}"] > 0
    assert versions_found(findings) == 1 and not findings.complete


def test_checking_out_earlier_versions_writes_nothing(served_copy, dataset, plain, embedder):
    delete_without_compacting(served_copy, plain)
    before = {p: p.read_bytes() for p in served_copy.index.rglob("*") if p.is_file()}
    verify(served_copy.root, plain, dataset.customers, embedder)
    assert {p: p.read_bytes() for p in served_copy.index.rglob("*") if p.is_file()} == before
