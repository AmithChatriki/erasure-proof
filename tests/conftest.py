import shutil
from collections import Counter

import pytest

from erasure_proof import stack
from erasure_proof.evaluate import NOW
from erasure_proof.generate import generate, write
from erasure_proof.hashing import HashingEmbedder
from erasure_proof.oracle import Oracle
from erasure_proof.paths import DataPaths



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
    stack.build(paths, root / "truth" / "customers.jsonl", embedder)
    return paths


@pytest.fixture(scope="session")
def oracle(dataset):
    return Oracle(dataset)


@pytest.fixture(scope="session")
def served(built, embedder, tmp_path_factory) -> DataPaths:
    """The built stores after every customer eval question went through the ask path."""
    paths = DataPaths(tmp_path_factory.mktemp("served") / "data")
    shutil.copytree(built.root, paths.root)
    stack.traffic(paths, embedder, NOW)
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
