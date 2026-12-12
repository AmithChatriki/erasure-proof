import tarfile
from datetime import date, timedelta

import lancedb

from erasure_proof.backup import KEEP_DAYS, archive_path, run_nightly
from erasure_proof.summaries import TABLE


def test_every_ticket_gets_a_summary_that_names_its_customer_and_carries_no_tag(built, dataset):
    table = lancedb.connect(str(built.index)).open_table(TABLE)
    rows = {r["doc_id"]: r["summary"] for r in table.to_arrow().to_pylist()}
    assert set(rows) == {t.doc_id for t in dataset.tickets}
    customers = {c.subject_id: c for c in dataset.customers}
    for t in dataset.tickets:
        owner = customers[t.subject_ids[0]]
        assert any(i in rows[t.doc_id] for i in owner.identifiers()), t.doc_id
    # The eraser finds records by tag. This table has none, by design.
    assert "subject_ids" not in table.schema.names


def test_a_month_of_nights_keeps_the_last_thirty_archives(built, tmp_path):
    start = date(2026, 11, 1)
    for night in range(40):
        archive, _ = run_nightly(built.root, tmp_path, start + timedelta(days=night))
    last = start + timedelta(days=39)
    kept = sorted(p.name for p in tmp_path.iterdir())
    assert len(kept) == KEEP_DAYS
    assert kept[0] == archive_path(tmp_path, last - timedelta(days=KEEP_DAYS - 1)).name
    assert archive == archive_path(tmp_path, last)


def test_an_archive_restores_the_registry_byte_for_byte(built, tmp_path):
    archive, _ = run_nightly(built.root, tmp_path / "backups", date(2026, 12, 12))
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "restore", filter="data")
    restored = tmp_path / "restore" / "data" / built.registry.name
    assert restored.read_bytes() == built.registry.read_bytes()


def test_files_that_are_not_archives_are_never_deleted(built, tmp_path):
    keep = tmp_path / "notes.txt"
    keep.write_text("operator notes", encoding="utf-8")
    run_nightly(built.root, tmp_path, date(2027, 6, 1))
    assert keep.exists()
