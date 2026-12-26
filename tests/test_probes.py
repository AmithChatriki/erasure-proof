"""The byte scan and the vector check: the probes that do not read records."""

import shutil
import sqlite3
from contextlib import closing

import lancedb
from retrieval_ci.index import TABLE

from erasure_proof.eraser import close, compact, erase
from erasure_proof.verifier import verify

CHUNKS = "lancedb:index/chunks.lance"
CACHE = "sqlite:cache.sqlite/responses"


def _tagged(person):
    return f"array_has_any(subject_ids, ['{person.subject_id}'])"


def test_a_deleted_row_left_in_a_lance_data_file_is_found_until_compaction(served_copy, dataset, plain, embedder):
    table = lancedb.connect(str(served_copy.index)).open_table(TABLE)
    table.delete(_tagged(plain))
    found = verify(served_copy.root, plain, dataset.customers, embedder)
    assert found.residuals[CHUNKS] == 0
    assert found.residuals[f"{CHUNKS} files"] >= 1

    compact(served_copy)
    assert verify(served_copy.root, plain, dataset.customers, embedder).residuals[f"{CHUNKS} files"] == 0


def test_a_deleted_registry_row_in_a_sqlite_free_page_is_found_until_vacuum(served_copy, dataset, plain, embedder):
    with closing(sqlite3.connect(served_copy.registry)) as conn, conn:
        # Off, as it is in many SQLite builds: a deleted row's bytes stay in the page.
        conn.execute("PRAGMA secure_delete = OFF")
        conn.execute("DELETE FROM customers WHERE subject_id = ?", (plain.subject_id,))
    found = verify(served_copy.root, plain, dataset.customers, embedder)
    assert found.residuals["sqlite:registry.sqlite/customers"] == 0
    assert found.residuals["sqlite:registry.sqlite bytes"] == 1

    with closing(sqlite3.connect(served_copy.registry)) as conn:
        conn.execute("VACUUM")
    assert verify(served_copy.root, plain, dataset.customers, embedder).residuals["sqlite:registry.sqlite bytes"] == 0


def test_after_an_erasure_closes_no_byte_scan_finds_them(served_copy, dataset, plain, embedder):
    # Without the unregistered summaries table, the erasure can close complete.
    shutil.rmtree(served_copy.index / "ticket_summaries.lance")
    erased = erase(served_copy, plain.subject_id, embedder)
    assert close(served_copy, erased, verify(served_copy.root, plain, dataset.customers, embedder)).complete
    found = verify(served_copy.root, plain, dataset.customers, embedder)
    assert not {s for s in found.residuals if s.endswith((" bytes", " files"))}


def test_a_shared_name_in_raw_bytes_is_not_a_possible_residual(served, dataset, embedder):
    by_name: dict[str, list] = {}
    for c in dataset.customers:
        by_name.setdefault(c.full_name, []).append(c)
    person = next(pair for pair in by_name.values() if len(pair) == 2)[0]
    found = verify(served.root, person, dataset.customers, embedder)
    assert not any(store.endswith((" bytes", " files")) for store in found.possible)


def test_every_vector_the_service_writes_matches_the_text_beside_it(served, dataset, plain, embedder):
    found = verify(served.root, plain, dataset.customers, embedder)
    assert not any(store.endswith(" vectors") for store in found.possible)


def test_a_chunk_redacted_in_place_keeps_a_vector_of_the_old_text(served_copy, dataset, plain, embedder):
    table = lancedb.connect(str(served_copy.index)).open_table(TABLE)
    # A redaction that rewrites the text column and keeps the old embedding.
    table.update(where=_tagged(plain), values={"text": "[removed]"})
    found = verify(served_copy.root, plain, dataset.customers, embedder)
    assert found.residuals[CHUNKS] == 0
    tagged = len(table.search().where(_tagged(plain)).limit(None).to_list())
    assert found.possible[f"{CHUNKS} vectors"] == tagged
    assert not found.complete


def test_a_cached_question_rewritten_in_place_keeps_a_vector_of_the_old_question(
    served_copy, dataset, plain, embedder
):
    with closing(sqlite3.connect(served_copy.cache)) as conn, conn:
        conn.execute("UPDATE responses SET query = 'redacted', snippet = 'redacted', cache_key = 'redacted' WHERE rowid = 1")
    found = verify(served_copy.root, plain, dataset.customers, embedder)
    assert found.possible[f"{CACHE} vectors"] == 1


def test_a_vector_of_another_width_is_not_checked(served_copy, dataset, plain, embedder):
    with closing(sqlite3.connect(served_copy.cache)) as conn, conn:
        conn.execute("CREATE TABLE other_model (vector BLOB)")
        conn.execute("INSERT INTO other_model VALUES (?)", (bytes(4 * (embedder.dims + 1)),))
    found = verify(served_copy.root, plain, dataset.customers, embedder)
    assert "sqlite:cache.sqlite/other_model vectors" not in found.stores


class _ProtocolOnly:
    """An embedder with only what retrieval-ci's Embedder protocol promises, as the pinned model has."""

    def __init__(self, inner):
        self.model_id = inner.model_id
        self.embed = inner.embed


def test_the_vector_check_needs_only_the_embedder_protocol(served_copy, dataset, plain, embedder):
    found = verify(served_copy.root, plain, dataset.customers, _ProtocolOnly(embedder))
    assert f"{CHUNKS} vectors" in found.stores
