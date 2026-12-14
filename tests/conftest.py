import hashlib
from pathlib import Path

import numpy as np
import pytest
from retrieval_ci.corpus import load_corpus
from retrieval_ci.index import LanceIndex
from retrieval_ci.retrieval import tokenize

from erasure_proof.generate import generate, write
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.registry import build_registry, load_customers
from erasure_proof.summaries import write_summaries
from erasure_proof.ticket_index import load_documents, plan_index_update, ticket_subjects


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


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")
