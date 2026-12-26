import pytest

from collections import Counter

from erasure_proof.eraser import Compaction, Erasure
from erasure_proof.evaluate import Stack, run_batch, verdict
from erasure_proof.verifier import Findings
from erasure_proof.segments import Pick


@pytest.fixture(scope="module")
def stack_(served, dataset, oracle, embedder):
    return Stack(dataset, served, oracle, embedder, None, [])


def run(stack_, segment, subject_ids, tmp_path, tagged=False):
    picks = [Pick(segment, "dev", s, tagged) for s in subject_ids]
    return run_batch(stack_, 7, segment, "dev", tagged, picks, tmp_path / "batch")


def test_a_direct_erasure_leaves_only_the_summaries_and_says_so(stack_, plain, tmp_path):
    batch = run(stack_, "direct", [plain.subject_id], tmp_path)
    [o] = batch.outcomes
    # The prune removes every earlier version; the summaries table is never touched.
    assert "chunks@earlier" not in o.left
    assert o.left["ticket_summaries"] > 0
    assert o.omitted_flagged and not o.verdict_complete and not o.false_complete
    assert not o.leaked
    assert o.in_backups == 0 and o.kept_by_tags == ()
    assert o.seconds > o.compact_seconds > 0 and o.cpu_seconds > 0


def test_a_shared_ticket_is_redacted_not_lost_to_the_other_customer(stack_, dataset, tmp_path):
    shared = next(t for t in dataset.tickets if len(t.subject_ids) == 2)
    batch = run(stack_, "shared", [shared.subject_ids[0]], tmp_path)
    [o] = batch.outcomes
    assert not {"tickets", "chunks"} & batch.collateral.keys()
    assert not {"tickets", "chunks"} & o.left.keys()


def test_an_ingest_planned_before_the_erasure_is_refused_by_the_freeze(stack_, plain, tmp_path):
    batch = run(stack_, "during_ingest", [plain.subject_id], tmp_path)
    [o] = batch.outcomes
    # The run planned before the erasure still lands, but not its chunks of them.
    assert "tickets" not in o.left and "chunks" not in o.left


def test_restoring_last_nights_backup_replays_the_ledger_and_erases_them_again(stack_, plain, tmp_path):
    batch = run(stack_, "backup_restore", [plain.subject_id], tmp_path)
    [o] = batch.outcomes
    # The archive still holds them and is counted once, apart from data/,
    # which the replay erased again.
    assert o.in_backups == 1 and "backups" not in o.left
    assert not {"registry", "tickets", "chunks", "cache", "logs", "eval_questions"} & set(o.left)


def test_a_tagged_snapshot_is_reported_but_not_gated(stack_, plain, tmp_path):
    [tagged] = run(stack_, "retired", [plain.subject_id], tmp_path, tagged=True).outcomes
    [untagged] = run(stack_, "retired", [plain.subject_id], tmp_path / "again").outcomes
    assert tagged.left["chunks@earlier"] > 0 and "chunks@earlier" not in untagged.left
    assert tagged.kept_by_tags and not untagged.kept_by_tags
    # The verifier finds the tagged version itself, not only through the eraser's report.
    assert tagged.versions_found == tagged.left["chunks@earlier"] and untagged.versions_found == 0
    # Reported, so never called complete, but the tag is its owner's to delete.
    assert not tagged.verdict_complete
    assert tagged.left_registered == untagged.left_registered


def test_retained_customers_questions_are_the_controls(stack_, dataset, plain, tmp_path):
    batch = run(stack_, "direct", [plain.subject_id], tmp_path)
    asked = sum(plain.subject_id in q.subject_ids for q in dataset.questions)
    assert batch.controls == {"customer": len(dataset.questions) - asked, "help_centre": 0}
    assert set(batch.flips) == {"customer", "help_centre"}


def test_a_kept_tag_makes_a_clean_search_incomplete():
    clean = Findings(("files:tickets",), Counter(), Counter(), Counter())
    assert verdict(clean, Erasure({}, Compaction(1, (), 0.1), 1))
    assert not verdict(clean, Erasure({}, Compaction(1, ("audit (version 3)",), 0.1), 1))
