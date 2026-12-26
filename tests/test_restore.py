import json
import shutil
import sqlite3
import stat
import tarfile
from contextlib import closing

from erasure_proof import backup, ledger, stack
from erasure_proof.eraser import erase
from erasure_proof.evaluate import NOW
from erasure_proof.oracle import residuals
from erasure_proof.paths import DataPaths
from erasure_proof.registry import load_customers
from erasure_proof.restore import REPLAY, replay, restore, unpack
from erasure_proof.results import RECORD_STORES
from erasure_proof.verifier import verify

# The registry row is not among them: it is held while the erasure is incomplete.
RECORDS = {"tickets", "chunks", "cache", "logs", "eval_questions"}


def _rows(paths):
    with closing(sqlite3.connect(paths.ledger)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM erasures ORDER BY request_id")]


def test_unpack_brings_back_what_the_archive_held_and_nothing_else(served_copy, tmp_path):
    archive, _ = backup.run_nightly(served_copy.root, tmp_path / "backups", NOW.date())
    before = served_copy.eval_questions.read_text(encoding="utf-8")
    served_copy.eval_questions.unlink()
    (served_copy.root / "stray.txt").write_text("written after the backup")
    unpack(archive, served_copy)
    assert served_copy.eval_questions.read_text(encoding="utf-8") == before
    assert not (served_copy.root / "stray.txt").exists()


def test_a_ledger_row_names_no_one_and_says_what_was_done(served_copy, dataset, plain, embedder):
    erasure = erase(served_copy, plain.subject_id, embedder, operator="support desk")
    [row] = _rows(served_copy)
    key = ledger.key(served_copy)
    assert row["subject_hmac"] == ledger.subject_hmac(key, plain.subject_id)
    assert (row["operator"], json.loads(row["deleted"])) == ("support desk", erasure.deleted)
    assert row["finished_at"] >= row["started_at"]
    raw = served_copy.ledger.read_bytes().decode("latin-1")
    assert not any(s in raw for s in (plain.subject_id, plain.full_name, plain.email, plain.mobile))
    assert stat.S_IMODE(served_copy.ledger_key.stat().st_mode) == 0o600


def test_the_verifier_s_verdict_goes_on_the_row(served_copy, dataset, plain, embedder):
    erasure = erase(served_copy, plain.subject_id, embedder)
    findings = verify(served_copy.root, plain, dataset.customers, embedder)
    ledger.record_verdict(served_copy, erasure.request_id, findings.open_stores)
    [row] = _rows(served_copy)
    # The unregistered summaries table still holds them.
    assert row["verdict"] == "incomplete: " + ", ".join(findings.open_stores)
    assert "lancedb:index/ticket_summaries.lance" in row["verdict"]


def test_neither_the_ledger_nor_its_key_is_in_a_backup(served_copy, plain, embedder, tmp_path):
    erase(served_copy, plain.subject_id, embedder)
    archive, _ = backup.run_nightly(served_copy.root, tmp_path / "backups", NOW.date())
    with tarfile.open(archive) as tar:
        names = {n.rsplit("/", 1)[-1] for n in tar.getnames()}
    assert not names & {p.name for p in served_copy.beside}


def test_a_restore_erases_again_whoever_the_ledger_erased_and_no_one_else(
    served_copy, oracle, plain, embedder, tmp_path
):
    archive, _ = backup.run_nightly(served_copy.root, tmp_path / "backups", NOW.date())
    before = oracle.census(served_copy)
    erase(served_copy, plain.subject_id, embedder)

    assert restore(archive, served_copy, embedder) == (plain.subject_id,)
    after = oracle.census(served_copy)
    assert not RECORDS & set(residuals(after, plain.subject_id))
    # Cached answers and log lines that drew on them go too; those are copies, not records.
    kept = {(store, s): n for (store, s), n in before.items() if store in RECORD_STORES and s != plain.subject_id}
    assert all(after[k] == n for k, n in kept.items())
    rows = _rows(served_copy)
    assert rows[-1]["operator"] == REPLAY and rows[-1]["verdict"].startswith("incomplete")


def test_a_replay_runs_a_held_erasure_again_and_a_closed_one_no_more(served_copy, plain, embedder, tmp_path):
    archive, _ = backup.run_nightly(served_copy.root, tmp_path / "backups", NOW.date())
    erase(served_copy, plain.subject_id, embedder)
    # The archive brings back the unregistered summaries table too, so the
    # replayed erasure is incomplete and its row is held.
    assert restore(archive, served_copy, embedder) == (plain.subject_id,)
    assert plain.subject_id in {c.subject_id for c in load_customers(served_copy.registry)}
    # Once the cause is gone, the next replay closes it, and the one after finds no one.
    shutil.rmtree(served_copy.index / "ticket_summaries.lance")
    assert replay(served_copy, embedder) == (plain.subject_id,)
    assert _rows(served_copy)[-1]["verdict"] == "complete"
    assert replay(served_copy, embedder) == ()
    assert plain.subject_id not in {c.subject_id for c in load_customers(served_copy.registry)}


def test_a_restore_with_no_erasures_replays_nothing(served_copy, embedder, tmp_path):
    archive, _ = backup.run_nightly(served_copy.root, tmp_path / "backups", NOW.date())
    assert restore(archive, served_copy, embedder) == ()
    assert not served_copy.ledger.exists()


def test_copying_a_deployment_carries_the_ledger_and_its_key(served_copy, plain, embedder, tmp_path):
    erase(served_copy, plain.subject_id, embedder)
    copy = DataPaths(tmp_path / "copy" / "data")
    stack.copy(served_copy, copy)
    assert ledger.key(copy) == ledger.key(served_copy)
    assert ledger.erased(copy) == ledger.erased(served_copy)
