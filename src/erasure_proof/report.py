"""Write the evaluation's results: latest.md, latest.json and a row in history.md.

Every number is reported per segment and split, from the worst seed, never
as one total across segments: a clean result on the easy cases must not hide
a failure on the hard ones. The gates run on the held-out split only.
"""

import json
import sqlite3
import statistics
import subprocess
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from erasure_proof.results import EARLIER_VERSIONS, RECORD_STORES, Batch, Outcome
from erasure_proof.segments import SEGMENTS, SPLITS

# The plan's control-flip limit: two or more flips in one segment fail.
FLIP_LIMIT = 2


@dataclass(frozen=True)
class Row:
    """One segment and split on its worst seed."""

    seed: int
    erasures: int
    # Erasures that left records in a store the eraser answers for.
    incomplete: int
    current_records: int
    # Erasures whose person can still be read in an earlier version of the chunks table.
    in_earlier_versions: int
    # Of those, the ones held by a tagged version that the eraser reported.
    reported_tags: int
    left_unregistered: int
    in_backups: int
    # Erasures that closed incomplete and kept the registry row for review.
    held: int
    false_complete: int
    missed: int
    # Earlier versions of the chunks table that held the person, and how many of those the verifier found.
    versions_held: int
    versions_missed: int
    possible: int
    possible_theirs: int
    collateral: int
    customer_flips: int
    help_flips: int

    def badness(self) -> tuple:
        return (
            self.incomplete,
            self.false_complete,
            self.missed + self.versions_missed,
            self.collateral,
            self.customer_flips + self.help_flips,
            self.current_records,
        )


@dataclass(frozen=True)
class Gate:
    name: str
    passed: bool
    detail: str


def row(batch: Batch) -> Row:
    o = batch.outcomes
    return Row(
        seed=batch.seed,
        erasures=len(o),
        incomplete=sum(x.left_registered > 0 for x in o),
        current_records=sum(x.current_records for x in o),
        in_earlier_versions=sum(x.left.get(EARLIER_VERSIONS, 0) > 0 for x in o),
        reported_tags=sum(x.left.get(EARLIER_VERSIONS, 0) > 0 and bool(x.kept_by_tags) for x in o),
        left_unregistered=sum(x.left_unregistered > 0 for x in o),
        in_backups=sum(x.in_backups > 0 for x in o),
        held=sum(x.held for x in o),
        false_complete=sum(x.false_complete for x in o),
        missed=sum(x.missed for x in o),
        versions_held=sum(x.left.get(EARLIER_VERSIONS, 0) for x in o),
        versions_missed=sum(x.versions_missed for x in o),
        possible=sum(x.possible for x in o),
        possible_theirs=sum(x.possible_theirs for x in o),
        collateral=sum(n for store, n in batch.collateral.items() if store in RECORD_STORES),
        customer_flips=batch.flips["customer"],
        help_flips=batch.flips["help_centre"],
    )


def worst(batches: list[Batch]) -> dict[tuple[str, str], Row]:
    by_cell: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for b in batches:
        by_cell[b.segment, b.split].append(row(b))
    return {cell: max(rows, key=Row.badness) for cell, rows in by_cell.items()}


def gates(batches: list[Batch]) -> list[Gate]:
    held_out = [b for b in batches if b.split == "held_out"]
    outcomes = [o for b in held_out for o in b.outcomes]
    seeds = len({b.seed for b in held_out})
    incomplete = [o for o in outcomes if o.left_registered]
    omitted = [o for b in held_out if b.segment == "omitted" for o in b.outcomes if o.left_unregistered]
    detected = sum(o.omitted_flagged for o in omitted)
    leaked = sum(o.leaked for o in outcomes)
    false_complete = sum(o.false_complete for o in outcomes)
    flips = max((n, b.segment, name) for b in held_out for name, n in b.flips.items())
    return [
        Gate(
            "nothing left in registered stores",
            not incomplete,
            f"{len(incomplete)} of {len(outcomes)} erasures across {seeds} seeds left records",
        ),
        Gate("omitted store detected", detected == len(omitted), f"{detected} of {len(omitted)}"),
        Gate("verifying writes nothing", leaked == 0, f"{leaked} of {len(outcomes)} checks changed a file"),
        Gate(
            "control flips under 2 per segment",
            flips[0] < FLIP_LIMIT,
            f"most: {flips[0]} ({flips[1]}, {flips[2].replace('_', '-')} questions)",
        ),
        Gate("no false complete verdicts", false_complete == 0, f"{false_complete} of {len(outcomes)}"),
    ]


def headline(batches: list[Batch]) -> str:
    held_out = [o for b in batches if b.split == "held_out" for o in b.outcomes]
    n = len(held_out)
    clean = sum(o.left_registered == 0 for o in held_out)
    earlier = sum(o.left.get(EARLIER_VERSIONS, 0) > 0 for o in held_out)
    current = sum(o.current_records > 0 for o in held_out)
    seeds = len({o.seed for o in held_out})
    return (
        f"{clean} of {n} held-out erasures across {seeds} seeds left nothing behind in the stores the "
        f"eraser answers for. Earlier index versions still held the person in {earlier} of {n}, and "
        f"current records remained in {current} of {n}. The verifier called "
        f"{sum(o.false_complete for o in held_out)} of {n} complete while records remained."
    )


def write(batches: list[Batch], out: Path, *, model_id: str, help_centre: bool, wall_seconds: float) -> None:
    out.mkdir(parents=True, exist_ok=True)
    cells = worst(batches)
    outcomes = [o for b in batches for o in b.outcomes]
    seeds = sorted({b.seed for b in batches})
    lines = [
        "# Evaluation results",
        "",
        headline(batches),
        "",
        f"Run {date.today().isoformat()} on commit {commit()}, seeds {', '.join(map(str, seeds))}, "
        f"embedding model `{model_id}`. " + " ".join(n for n in (_model_note(model_id), _sqlite_note()) if n),
        "",
        "Each row is the segment's worst seed, named in its second column. A record counts as left when "
        "the oracle finds it. The stores the eraser answers for are the ones it registers, the registry, "
        "the earlier versions of its chunks table and the free pages of its SQLite files; earlier versions "
        "in a tagged snapshot are reported but not gated. An erasure the verifier finds incomplete keeps "
        "the registry row so it can be run again: that row is held for review, counted in its own column "
        "and not as left behind. The unregistered store is `ticket_summaries`, which the "
        "eraser is never told about and the verifier has to find. Earlier versions found counts the "
        "versions of the chunks table that the oracle says still hold the person and the verifier "
        "found by checking each one out. Collateral counts records of kept "
        "customers lost from the registry, tickets, chunks and eval questions; cached answers and log "
        "lines are copies the service writes again.",
    ]
    for split in SPLITS:
        lines += ["", f"## Erasures, {split.replace('_', '-')}", "", *_erasure_table(cells, split)]
    for split in SPLITS:
        lines += ["", f"## Verifier and collateral, {split.replace('_', '-')}", "", *_verifier_table(cells, split, help_centre)]
    lines += ["", "## Latency and cost", "", *_latency(outcomes)]
    lines += ["", "## Gates (held-out)", "", "| Gate | Result |", "|---|---|"]
    lines += [f"| {g.name} | {'pass' if g.passed else 'fail'}: {g.detail} |" for g in gates(batches)]
    if not help_centre:
        lines += ["", "Help-centre control questions were not run: pass `--help-centre` and `--help-questions`."]
    lines += ["", f"Model spend per run: $0. Harness wall time: {wall_seconds:.0f} s."]
    (out / "latest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    (out / "latest.json").write_text(
        json.dumps(
            {
                "commit": commit(),
                "model_id": model_id,
                "seeds": seeds,
                "headline": headline(batches),
                "worst": {f"{seg}/{split}": asdict(r) for (seg, split), r in sorted(cells.items())},
                "gates": [asdict(g) for g in gates(batches)],
                "batches": [asdict(b) for b in batches],
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )


HISTORY_HEADER = """# Results history

One row per change to the eraser, the verifier or the eval, measured on all 60 erasures for each seed. Every column is held-out: counts are across every seed, collateral and flips are the most any one segment had on any one seed, and the p95 is the worst seed's. The current full report is in [latest.md](latest.md).

| # | Date | Commit | Change | Erasures leaving records | False complete | Omitted store detected | Earlier versions found by the verifier | Collateral records (worst segment) | Control flips (worst segment) | p95 erase and verify | Kept |
|---|---|---|---|---|---|---|---|---|---|---|---|
"""


def record(batches: list[Batch], out: Path, change: str, kept: str) -> None:
    path = out / "history.md"
    text = path.read_text(encoding="utf-8") if path.exists() else HISTORY_HEADER
    number = sum(1 for line in text.splitlines() if line[:2] == "| " and line[2:3].isdigit()) + 1
    held_out = [o for b in batches if b.split == "held_out" for o in b.outcomes]
    g = {gate.name: gate for gate in gates(batches)}
    # The most on any seed, not the figure from each segment's worst seed: which seed is worst
    # follows records left, so taking collateral from it would move when collateral did not.
    rows = [(row(b), b.segment) for b in batches if b.split == "held_out"]
    collateral = max((r.collateral, segment) for r, segment in rows)
    flips = max((r.customer_flips + r.help_flips, segment) for r, segment in rows)
    _, _, p95 = latency([o for b in batches for o in b.outcomes])
    cells_text = [
        str(number),
        date.today().isoformat(),
        commit(),
        change,
        f"{sum(o.left_registered > 0 for o in held_out)} of {len(held_out)}",
        f"{sum(o.false_complete for o in held_out)} of {len(held_out)}",
        g["omitted store detected"].detail,
        f"{sum(o.left.get(EARLIER_VERSIONS, 0) - o.versions_missed for o in held_out)} of "
        f"{sum(o.left.get(EARLIER_VERSIONS, 0) for o in held_out)}",
        f"{collateral[0]} ({collateral[1]})",
        f"{flips[0]} ({flips[1]})",
        f"{p95:.2f} s",
        kept,
    ]
    path.write_text(text + "| " + " | ".join(cells_text) + " |\n", encoding="utf-8")


def commit() -> str:
    head = _git("rev-parse", "--short", "HEAD")
    dirty = _git("status", "--porcelain", "--", "src", "tests")
    return f"`{head}`" + (" plus this change" if dirty else "")


def _erasure_table(cells: dict[tuple[str, str], Row], split: str) -> list[str]:
    lines = [
        "| Segment | Worst seed | Left something behind | Current records left | Readable in earlier index versions | Left in the unregistered store | Registry row held for review | Held in backups |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for segment in SEGMENTS:
        r = cells[segment, split]
        lines.append(
            f"| {segment} | {r.seed} | {r.incomplete} of {r.erasures} | {r.current_records} "
            f"| {r.in_earlier_versions} of {r.erasures}{_tags(r)} | {r.left_unregistered} of {r.erasures} "
            f"| {r.held} of {r.erasures} | {r.in_backups} of {r.erasures} |"
        )
    return lines


def _tags(r: Row) -> str:
    return f", {r.reported_tags} kept by a tag and reported" if r.reported_tags else ""


def _verifier_table(cells: dict[tuple[str, str], Row], split: str, help_centre: bool) -> list[str]:
    lines = [
        "| Segment | Worst seed | False complete | Records missed | Earlier versions found | Possible: theirs of flagged | Collateral records | Flips: customer | Flips: help-centre |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for segment in SEGMENTS:
        r = cells[segment, split]
        help_flips = str(r.help_flips) if help_centre else "not run"
        lines.append(
            f"| {segment} | {r.seed} | {r.false_complete} of {r.erasures} | {r.missed} "
            f"| {r.versions_held - r.versions_missed} of {r.versions_held} "
            f"| {r.possible_theirs} of {r.possible} | {r.collateral} | {r.customer_flips} | {help_flips} |"
        )
    return lines


def latency(outcomes: list[Outcome]) -> tuple[int, float, float]:
    """The seed with the slowest p95 erase and verify, with its p50 and p95 in seconds."""
    by_seed: dict[int, list[float]] = defaultdict(list)
    for o in outcomes:
        by_seed[o.seed].append(o.seconds)
    seed = max(by_seed, key=lambda s: _p95(by_seed[s]))
    return seed, statistics.median(by_seed[seed]), _p95(by_seed[seed])


def _latency(outcomes: list[Outcome]) -> list[str]:
    seed, p50, p95 = latency(outcomes)
    compact = sorted(o.compact_seconds for o in outcomes if o.seed == seed)
    clean = [o for o in outcomes if o.left_registered == 0]
    cpu = sum(o.cpu_seconds for o in outcomes)
    # With no success the cost per success is undefined, so the cost per
    # attempt is given too: it is the floor the later steps will add to.
    per_success = f"{cpu / len(clean):.2f} CPU-seconds" if clean else "undefined, as none succeeded"
    return [
        "| Step | p50 | p95 |",
        "|---|---|---|",
        f"| erase and verify, one person (worst seed: {seed}) | {p50:.2f} s | {p95:.2f} s |",
        f"| of which compact and prune (same seed) | {statistics.median(compact):.2f} s | {_p95(compact):.2f} s |",
        "",
        f"Cost per successful erasure: {per_success}. {len(clean)} of {len(outcomes)} erasures left nothing "
        f"in the stores the eraser answers for. Each attempt took {cpu / len(outcomes):.2f} CPU-seconds "
        "on average, erasing and verifying. No model API is called.",
    ]


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


def _model_note(model_id: str) -> str:
    if model_id.startswith("erasure-proof/hashing"):
        return (
            "This is the hashing embedder, not the pinned model: search quality is lower, which changes "
            "which tickets cached answers quote and how many control questions find their document."
        )
    return ""


def _sqlite_note() -> str:
    with closing(sqlite3.connect(":memory:")) as conn:
        on = conn.execute("PRAGMA secure_delete").fetchone()[0]
    if on:
        return "This SQLite build zeroes deleted rows by default (`secure_delete` on), so free pages hold nothing here."
    return "This SQLite build keeps deleted rows in free pages (`secure_delete` off)."


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
