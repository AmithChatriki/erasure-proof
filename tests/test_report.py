from erasure_proof import report
from erasure_proof.results import Batch, Outcome


def outcome(seed=7, split="held_out", left=None, tagged=False, complete=False, flagged=True, leaked=False, tags=(), found=0):
    return Outcome(
        seed=seed,
        segment="direct",
        split=split,
        subject_id="x",
        tagged=tagged,
        left=left if left is not None else {},
        in_backups=0,
        confirmed=0,
        possible=0,
        possible_theirs=0,
        missed=0,
        versions_found=found,
        verdict_complete=complete,
        held=not complete,
        omitted_flagged=flagged,
        seconds=0.5,
        cpu_seconds=0.4,
        compact_seconds=0.1,
        kept_by_tags=tags,
        leaked=leaked,
    )


def batch(outcomes, segment="direct", split="held_out", seed=7, collateral=None, flips=0):
    return Batch(seed, segment, split, outcomes, collateral or {}, {"customer": flips, "help_centre": 0}, {})


def gate(batches, name):
    return next(g for g in report.gates(batches) if g.name == name)


def test_earlier_versions_count_as_left_unless_tagged():
    left = {"chunks@earlier": 3}
    assert outcome(left=left).left_registered == 3
    assert outcome(left=left, tagged=True).left_registered == 0
    assert outcome(left=left).current_records == 0


def test_summaries_are_left_but_not_in_a_registered_store():
    o = outcome(left={"ticket_summaries": 2})
    assert o.left_registered == 0 and o.left_unregistered == 2


def test_complete_is_false_only_when_something_is_left():
    assert outcome(left={"ticket_summaries": 1}, complete=True).false_complete
    assert not outcome(left={}, complete=True).false_complete
    assert not outcome(left={"ticket_summaries": 1}).false_complete


def test_the_worst_seed_is_reported_per_segment():
    clean = batch([outcome(seed=7)], seed=7)
    dirty = batch([outcome(seed=8, left={"chunks": 1})], seed=8)
    assert report.worst([clean, dirty])["direct", "held_out"].seed == 8


def test_collateral_counts_record_stores_only():
    b = batch([outcome()], collateral={"tickets": 1, "chunks": 2, "cache": 5, "logs": 5})
    assert report.row(b).collateral == 3


def test_gates_run_on_held_out_only():
    dev = batch([outcome(split="dev", left={"chunks": 1}, complete=True, leaked=True)], split="dev", flips=5)
    held = batch([outcome()])
    assert all(g.passed for g in report.gates([dev, held]))


def test_two_flips_in_a_segment_fail_and_one_does_not():
    assert gate([batch([outcome()], flips=1)], "control flips under 2 per segment").passed
    assert not gate([batch([outcome()], flips=2)], "control flips under 2 per segment").passed


def test_an_unflagged_omitted_store_fails_detection():
    missed = batch([outcome(left={"ticket_summaries": 1}, flagged=False)], segment="omitted")
    assert gate([missed], "omitted store detected").detail == "0 of 1"
    assert not gate([missed], "omitted store detected").passed


def test_history_rows_are_numbered_in_order(tmp_path):
    batches = [batch([outcome(left={"chunks@earlier": 1})])]
    report.record(batches, tmp_path, "Baseline", "Yes, as the baseline.")
    report.record(batches, tmp_path, "Next change", "Pending review")
    rows = [line for line in (tmp_path / "history.md").read_text().splitlines() if line.startswith("| 1 |") or line.startswith("| 2 |")]
    assert [r.split(" | ")[3] for r in rows] == ["Baseline", "Next change"]
    assert "1 of 1" in rows[0]


def test_only_versions_held_by_a_reported_tag_are_counted_as_reported():
    left = {"chunks@earlier": 2}
    b = batch([outcome(left=left, tagged=True, tags=("audit (version 3)",)), outcome(left=left)])
    r = report.row(b)
    assert r.in_earlier_versions == 2 and r.reported_tags == 1


def test_history_collateral_is_the_most_on_any_seed_not_the_worst_seeds(tmp_path):
    # Seed 8 leaves more records, so it is the worst seed, but seed 7 lost more of other customers.
    batches = [
        batch([outcome(seed=7)], segment="shared", seed=7, collateral={"chunks": 21}),
        batch([outcome(seed=8, left={"chunks": 1})], segment="shared", seed=8, collateral={"chunks": 18}),
    ]
    report.record(batches, tmp_path, "Change", "Pending review")
    cells = (tmp_path / "history.md").read_text().splitlines()[-1].split(" | ")
    assert "21 (shared)" in cells


def test_earlier_versions_the_verifier_did_not_find_are_counted_as_missed():
    held = {"chunks@earlier": 2}
    r = report.row(batch([outcome(left=held, found=1), outcome(left=held, found=2), outcome(found=1)]))
    assert (r.versions_held, r.versions_missed) == (4, 1)


def test_history_counts_earlier_versions_the_verifier_found(tmp_path):
    held = {"chunks@earlier": 2}
    report.record([batch([outcome(left=held, found=1), outcome(found=0)])], tmp_path, "Change", "Pending review")
    assert "| 1 of 2 |" in (tmp_path / "history.md").read_text()


def test_a_registry_row_kept_for_review_is_held_not_left():
    left = {"registry": 1, "registry.sqlite bytes": 1}
    held = outcome(left=left)
    assert held.left_registered == 0 and held.current_records == 0
    # A complete erasure deletes the row, so one still there is left behind.
    assert outcome(left=left, complete=True).left_registered == 2
    assert report.row(batch([held, outcome()])).held == 2


def test_the_run_line_names_the_model_without_a_gap_when_it_has_no_note(tmp_path):
    batches = [batch([outcome(split=split)], segment=segment, split=split) for segment in report.SEGMENTS for split in ("dev", "held_out")]
    report.write(batches, tmp_path, model_id="sentence-transformers/all-MiniLM-L6-v2@x", help_centre=False, wall_seconds=1.0)
    run = next(line for line in (tmp_path / "latest.md").read_text().splitlines() if line.startswith("Run "))
    assert "`. This SQLite build" in run
