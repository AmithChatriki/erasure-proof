"""Build the stores a deployed service would hold, and send it traffic.

The CLI, the evaluation and the tests all build the same stack, so the steps
are written once.
"""

import json
import shutil
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from retrieval_ci.corpus import load_corpus
from retrieval_ci.embedding import Embedder
from retrieval_ci.index import LanceIndex
from retrieval_ci.ingest import Operation

from erasure_proof import cache, freeze
from erasure_proof.ask import Searcher, ask
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.registry import build_registry, load_customers
from erasure_proof.summaries import write_summaries
from erasure_proof.ticket_index import load_documents, plan_index_update, ticket_subjects


@dataclass(frozen=True)
class Built:
    customers: int
    chunks: int
    tagged: int
    summaries: int


def build(paths: DataPaths, customers_file: Path, embedder: Embedder, help_centre: Path | None = None) -> Built:
    """Load the registry, index the tickets (and help-centre articles) and write the summaries."""
    customers = build_registry(customers_file, paths.registry)
    reindex(paths, embedder, help_centre)
    summaries = write_summaries(paths.index, load_corpus(paths.tickets), embedder)
    records = LanceIndex(paths.index).records()
    return Built(customers, len(records), sum(1 for r in records if r.subject_ids), summaries)


def reindex(paths: DataPaths, embedder: Embedder, help_centre: Path | None = None) -> tuple[str, ...]:
    """Bring the index up to date with the tickets folder, as the ingest job does. Returns refused doc_ids."""
    return apply_ingest(paths, plan_reindex(paths, embedder, help_centre))


def copy(source: DataPaths, target: DataPaths) -> None:
    """Copy a deployment: the data folder and what is kept beside it."""
    shutil.copytree(source.root, target.root)
    for path, copy in zip(source.beside, target.beside):
        if path.exists():
            shutil.copy2(path, copy)


def apply_ingest(paths: DataPaths, operations: list[Operation]) -> tuple[str, ...]:
    """Apply an ingest plan, however long ago it was made, past the freeze. Returns refused doc_ids.

    The registry is read now, not when the plan was made, because the plan
    may predate an erasure.
    """
    admitted = freeze.admit(operations, freeze.live_subjects(paths.registry))
    LanceIndex(paths.index).apply(admitted.operations)
    return admitted.refused


def plan_reindex(paths: DataPaths, embedder: Embedder, help_centre: Path | None = None) -> list[Operation]:
    """The operations an ingest run would apply now, without applying them."""
    return plan_index_update(
        LanceIndex(paths.index),
        load_documents(paths.tickets, help_centre),
        ticket_subjects(paths.tickets),
        embedder,
        SubjectMatcher(load_customers(paths.registry)),
    )


def traffic(paths: DataPaths, embedder: Embedder, now: datetime) -> int:
    """Send every customer eval question through the ask path. Returns how many."""
    searcher = Searcher(LanceIndex(paths.index).records(), embedder)
    matcher = SubjectMatcher(load_customers(paths.registry))
    questions = [
        json.loads(line)["question"]
        for line in paths.eval_questions.read_text(encoding="utf-8").splitlines()
    ]
    with closing(cache.connect(paths.cache)) as conn:
        for question in questions:
            ask(question, searcher, matcher, conn, paths.logs, now, paths.registry, paths.log_keys)
    return len(questions)
