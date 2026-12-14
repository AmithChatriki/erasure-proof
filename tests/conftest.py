import hashlib
import json
import shutil
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from retrieval_ci.corpus import load_corpus
from retrieval_ci.index import LanceIndex
from retrieval_ci.retrieval import tokenize

from erasure_proof import cache
from erasure_proof.ask import Searcher, ask
from erasure_proof.generate import generate, write
from erasure_proof.oracle import Oracle
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.registry import build_registry, load_customers
from erasure_proof.summaries import write_summaries
from erasure_proof.ticket_index import load_documents, plan_index_update, ticket_subjects


NOW = datetime(2026, 12, 12, tzinfo=UTC)


class HashingEmbedder:
    """Deterministic stand-in for the real model: a hashed bag of tokens.

    Enough to exercise ingest, storage and the ask path without downloading
    weights. The same idea as retrieval-ci's test embedder, which lives in its
    tests and cannot be imported.
    """

    dims = 64
    model_id = "test/hashing-64"

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dims), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in tokenize(text):
                bucket = int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dims
                out[row, bucket] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


@pytest.fixture(scope="session")
def embedder() -> HashingEmbedder:
    return HashingEmbedder()


@pytest.fixture(scope="session")
def dataset():
    return generate(seed=7)


@pytest.fixture(scope="session")
def built(tmp_path_factory, dataset, embedder) -> DataPaths:
    """Seed 7's data with the registry, the index and the summaries built."""
    root = tmp_path_factory.mktemp("run")
    paths = DataPaths(root / "data")
    write(dataset, paths.root, root / "truth")
    build_registry(root / "truth" / "customers.jsonl", paths.registry)
    index = LanceIndex(paths.index)
    index.apply(
        plan_index_update(
            index,
            load_documents(paths.tickets, None),
            ticket_subjects(paths.tickets),
            embedder,
            SubjectMatcher(load_customers(paths.registry)),
        )
    )
    write_summaries(paths.index, load_corpus(paths.tickets), embedder)
    return paths


@pytest.fixture(scope="session")
def oracle(dataset):
    return Oracle(dataset)


@pytest.fixture(scope="session")
def served(built, embedder, tmp_path_factory) -> DataPaths:
    """The built stores after every customer eval question went through the ask path."""
    paths = DataPaths(tmp_path_factory.mktemp("served") / "data")
    shutil.copytree(built.root, paths.root)
    searcher = Searcher(LanceIndex(paths.index).records(), embedder)
    with closing(cache.connect(paths.cache)) as conn:
        for line in paths.eval_questions.read_text(encoding="utf-8").splitlines():
            ask(json.loads(line)["question"], searcher, conn, paths.logs, NOW)
    return paths


@pytest.fixture
def served_copy(served, tmp_path) -> DataPaths:
    """A copy of `served` that one test may change."""
    shutil.copytree(served.root, tmp_path / "data")
    return DataPaths(tmp_path / "data")


@pytest.fixture(scope="session")
def plain(dataset):
    """A customer with a unique name, only single-customer tickets and an eval question."""
    names = Counter(c.full_name for c in dataset.customers)
    shared = {s for t in dataset.tickets if len(t.subject_ids) > 1 for s in t.subject_ids}
    asked = {s for q in dataset.questions for s in q.subject_ids}
    return next(
        c
        for c in dataset.customers
        if names[c.full_name] == 1 and c.subject_id not in shared and c.subject_id in asked
    )


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")
