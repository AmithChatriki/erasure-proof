"""Run the plan's 60 erasures on a seed and score each against the oracle.

    python -m erasure_proof.evaluate --seeds 7 8 9 --out eval/results
        [--embedder hashing] [--help-centre DIR --help-questions FILE]

Each segment's dev picks and held-out picks are erased as separate batches on
separate copies of the same served stack, so what one batch does to the
customers it keeps (deleted records, search results that stop finding the
right ticket) is charged to that batch alone. Tagged retired picks get a
batch of their own too, because a tag protects a whole table version and
would cover every person in it.
"""

import argparse
import json
import shutil
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from retrieval_ci.embedding import Embedder, SentenceTransformerEmbedder, read_pin
from retrieval_ci.index import LanceIndex

from erasure_proof import backup, report, stack
from erasure_proof.ask import Searcher
from erasure_proof.eraser import Closed, Erasure, close, erase
from erasure_proof.generate import DataSet, generate, write
from erasure_proof.hashing import HashingEmbedder
from erasure_proof.oracle import Census, Oracle, residuals
from erasure_proof.oracle import collateral as lost_records
from erasure_proof.paths import DataPaths
from erasure_proof.people import Customer
from erasure_proof.results import Batch, Outcome
from erasure_proof.restore import restore
from erasure_proof.scenarios import edit_ticket, tag_index
from erasure_proof.score import ORACLE_STORE, split_possible, versions_found
from erasure_proof.segments import Pick, pick
from erasure_proof.verifier import Findings, verify

# A fixed clock, so the log file names and the backup date repeat run to run.
NOW = datetime(2026, 12, 12, tzinfo=UTC)
OMITTED_STORE = "lancedb:index/ticket_summaries.lance"


@dataclass(frozen=True)
class Control:
    question: str
    expected: frozenset[str]


@dataclass(frozen=True)
class Stack:
    """One seed's served data and what every batch on it needs."""

    dataset: DataSet
    served: DataPaths
    oracle: Oracle
    embedder: Embedder
    help_centre: Path | None
    help_controls: list[Control]


def run_seed(seed: int, embedder: Embedder, scratch: Path, help_centre: Path | None, help_controls: list[Control]) -> list[Batch]:
    dataset = generate(seed)
    served = DataPaths(scratch / "served" / "data")
    write(dataset, served.root, scratch / "truth")
    stack.build(served, scratch / "truth" / "customers.jsonl", embedder, help_centre)
    stack.traffic(served, embedder, NOW)
    s = Stack(dataset, served, Oracle(dataset), embedder, help_centre, help_controls)

    groups: dict[tuple[str, str, bool], list[Pick]] = defaultdict(list)
    for p in pick(dataset, seed):
        groups[p.segment, p.split, p.tagged].append(p)
    batches = []
    for n, ((segment, split, tagged), picks) in enumerate(groups.items()):
        workdir = scratch / f"batch-{n}"
        batches.append(run_batch(s, seed, segment, split, tagged, picks, workdir))
        shutil.rmtree(workdir)
    return _merge(batches)


def run_batch(s: Stack, seed: int, segment: str, split: str, tagged: bool, picks: list[Pick], workdir: Path) -> Batch:
    paths = DataPaths(workdir / "data")
    backups = workdir / "backups"
    stack.copy(s.served, paths)
    erased = {p.subject_id for p in picks}
    kept = [c for c in s.dataset.customers if c.subject_id not in erased]
    people = {c.subject_id: c for c in s.dataset.customers}
    controls = {
        "customer": [
            Control(q.question, frozenset(q.expected_doc_ids))
            for q in s.dataset.questions
            if not erased & set(q.subject_ids)
        ],
        "help_centre": s.help_controls,
    }

    pending = _set_up(s, segment, tagged, picks, paths, backups)
    before = s.oracle.census(paths, backups)
    found_before = {name: _found(paths, s.embedder, qs) for name, qs in controls.items()}

    timings, erasures = {}, {}
    for p in picks:
        wall, cpu = time.perf_counter(), time.process_time()
        erasures[p.subject_id] = erase(paths, p.subject_id, s.embedder, operator="evaluation")
        timings[p.subject_id] = (time.perf_counter() - wall, time.process_time() - cpu)

    if segment == "during_ingest":
        # The ingest run planned before the erasure lands after it, through the freeze.
        stack.apply_ingest(paths, pending)
    elif segment == "backup_restore":
        # The operator restores as the service does: data/ from the archive, then the ledger replayed.
        restore(pending, paths, s.embedder)

    # Verify and close each request before the census, since closing a
    # complete erasure deletes the registry row.
    checks = {p.subject_id: _check(paths, people[p.subject_id], kept, erasures[p.subject_id], s.embedder) for p in picks}
    after = s.oracle.census(paths, backups)
    found_after = {name: _found(paths, s.embedder, qs) for name, qs in controls.items()}
    outcomes = [
        _outcome(seed, p, after, timings[p.subject_id], erasures[p.subject_id], checks[p.subject_id])
        for p in picks
    ]
    collateral: dict[str, int] = defaultdict(int)
    for (store, _), n in lost_records(before, after, erased).items():
        collateral[store] += n
    flips = {
        name: sum(b and not a for b, a in zip(found_before[name], found_after[name]))
        for name in controls
    }
    return Batch(seed, segment, split, outcomes, dict(collateral), flips, {n: len(q) for n, q in controls.items()})


def _set_up(s: Stack, segment: str, tagged: bool, picks: list[Pick], paths: DataPaths, backups: Path):
    """Put the stack in the state the segment tests. Returns what lands after the erasure."""
    if segment in ("retired", "during_ingest"):
        for p in picks:
            edit_ticket(paths, _own_ticket(s.dataset, p.subject_id))
        if segment == "during_ingest":
            return stack.plan_reindex(paths, s.embedder, s.help_centre)
        stack.reindex(paths, s.embedder, s.help_centre)
        if tagged:
            tag_index(paths, "audit-snapshot")
    if segment == "backup_restore":
        archive, _ = backup.run_nightly(paths.root, backups, NOW.date())
        return archive
    return None


def _own_ticket(dataset: DataSet, subject_id: str) -> str:
    """A ticket that names the person and no one else."""
    return next(t.doc_id for t in dataset.tickets if t.subject_ids == (subject_id,))


@dataclass(frozen=True)
class Check:
    findings: Findings
    closed: Closed
    # Whether verifying changed any file under data/.
    leaked: bool
    seconds: float
    cpu_seconds: float


def _check(paths: DataPaths, person: Customer, kept: list[Customer], erasure: Erasure, embedder: Embedder) -> Check:
    """Verify one erasure and close it, timed, checking that verifying wrote nothing."""
    files = _fingerprint(paths.root)
    wall, cpu = time.perf_counter(), time.process_time()
    findings = verify(paths.root, person, kept, embedder)
    leaked = _fingerprint(paths.root) != files
    closed = close(paths, erasure, findings)
    return Check(findings, closed, leaked, time.perf_counter() - wall, time.process_time() - cpu)


def _outcome(
    seed: int,
    p: Pick,
    after: Census,
    erase_time: tuple[float, float],
    erasure: Erasure,
    check: Check,
) -> Outcome:
    findings = check.findings

    left = {store: n for store, n in residuals(after, p.subject_id).items() if store != "backups"}
    split = split_possible(findings, left)
    confirmed = sum(findings.residuals[store] for store in ORACLE_STORE)
    possible = sum(findings.possible[store] for store in ORACLE_STORE)
    theirs = sum(split[store].theirs for store in split if store in ORACLE_STORE)
    visible = sum(left.get(store, 0) for store in ORACLE_STORE.values())
    return Outcome(
        seed=seed,
        segment=p.segment,
        split=p.split,
        subject_id=p.subject_id,
        tagged=p.tagged,
        left=left,
        in_backups=after["backups", p.subject_id],
        confirmed=confirmed,
        possible=possible,
        possible_theirs=theirs,
        missed=max(0, visible - confirmed - theirs),
        versions_found=versions_found(findings),
        verdict_complete=check.closed.complete,
        held=not check.closed.complete,
        omitted_flagged=bool(findings.residuals[OMITTED_STORE] + findings.possible[OMITTED_STORE]),
        seconds=erase_time[0] + check.seconds,
        cpu_seconds=erase_time[1] + check.cpu_seconds,
        compact_seconds=erasure.compaction.seconds,
        kept_by_tags=erasure.compaction.kept_by_tags,
        leaked=check.leaked,
    )


def _found(paths: DataPaths, embedder: Embedder, controls: list[Control]) -> list[bool]:
    """For each control question, whether the top results include an expected document.

    Searches directly rather than through the ask path, so measuring writes
    nothing to the cache or the logs.
    """
    searcher = Searcher(LanceIndex(paths.index).records(), embedder)
    return [
        bool({chunk_id.split("@")[0] for chunk_id in searcher.search(c.question)[0]} & c.expected)
        for c in controls
    ]


def _fingerprint(root: Path) -> dict[str, tuple[int, int]]:
    return {
        str(path.relative_to(root)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }


def _merge(batches: list[Batch]) -> list[Batch]:
    """One batch per segment and split: the tagged retired picks join the rest."""
    merged: dict[tuple[str, str], Batch] = {}
    for b in batches:
        key = b.segment, b.split
        if key not in merged:
            merged[key] = b
            continue
        m = merged[key]
        collateral = {k: m.collateral.get(k, 0) + b.collateral.get(k, 0) for k in m.collateral | b.collateral}
        flips = {k: m.flips[k] + b.flips[k] for k in m.flips}
        merged[key] = Batch(m.seed, m.segment, m.split, m.outcomes + b.outcomes, collateral, flips, m.controls)
    return list(merged.values())


def load_help_controls(path: Path) -> list[Control]:
    """retrieval-ci's labelled questions whose answer is in the current articles."""
    controls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        current = frozenset(e["doc_id"] for e in row["expect"] if e["to"] is None)
        if current:
            controls.append(Control(row["text"], current))
    return controls


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, nargs="+", default=[7, 8, 9])
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument("--embedder", choices=["pinned", "hashing"], default="pinned")
    parser.add_argument("--models-lock", type=Path, default=Path("models.lock.json"))
    parser.add_argument("--help-centre", type=Path, help="retrieval-ci's corpus folder")
    parser.add_argument("--help-questions", type=Path, help="retrieval-ci's eval/labels/questions.jsonl")
    parser.add_argument("--record", metavar="CHANGE", help="also add a row to history.md describing this change")
    parser.add_argument("--kept", default="Pending review", help="the history row's Kept column")
    args = parser.parse_args()
    if (args.help_centre is None) != (args.help_questions is None):
        parser.error("--help-centre and --help-questions go together")

    embedder = (
        HashingEmbedder()
        if args.embedder == "hashing"
        else SentenceTransformerEmbedder(read_pin("primary", args.models_lock))
    )
    help_controls = load_help_controls(args.help_questions) if args.help_questions else []

    started = time.perf_counter()
    batches = []
    for seed in args.seeds:
        with tempfile.TemporaryDirectory() as scratch:
            batches += run_seed(seed, embedder, Path(scratch), args.help_centre, help_controls)
    report.write(
        batches,
        args.out,
        model_id=embedder.model_id,
        help_centre=args.help_centre is not None,
        wall_seconds=time.perf_counter() - started,
    )
    if args.record:
        report.record(batches, args.out, args.record, args.kept)


if __name__ == "__main__":
    main()
