"""Restore data/ from a nightly archive, then erase again everyone the ledger has erased.

The archive was taken before some erasures, so it brings those people back.
The replay finds them by the ledger's HMAC and runs each request again in
full, erase, verify and close, as a request of its own with the operator
`ledger replay`.
"""

import shutil
import tarfile
import tempfile
from pathlib import Path

from retrieval_ci.embedding import Embedder

from erasure_proof import ledger
from erasure_proof.eraser import close, erase
from erasure_proof.paths import DataPaths
from erasure_proof.registry import load_customers
from erasure_proof.verifier import verify

REPLAY = "ledger replay"


def restore(archive: Path, paths: DataPaths, embedder: Embedder) -> tuple[str, ...]:
    """Replace data/ with the archive's, then replay the ledger. Returns the subject_ids erased again."""
    unpack(archive, paths)
    return replay(paths, embedder)


def unpack(archive: Path, paths: DataPaths) -> None:
    """Replace the data folder with the one inside a nightly archive, and nothing else."""
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(archive) as tar:
        tar.extractall(scratch, filter="data")
        shutil.rmtree(paths.root)
        shutil.move(Path(scratch) / "data", paths.root)


def replay(paths: DataPaths, embedder: Embedder) -> tuple[str, ...]:
    """Erase everyone in the registry whose HMAC is in the ledger. Returns their subject_ids."""
    key, done = ledger.key(paths), ledger.erased(paths)
    if key is None or not done:
        return ()
    customers = load_customers(paths.registry)
    back = [c for c in customers if ledger.subject_hmac(key, c.subject_id) in done]
    for person in back:
        erased = erase(paths, person.subject_id, embedder, operator=REPLAY)
        close(paths, erased, verify(paths.root, person, customers, embedder))
    return tuple(c.subject_id for c in back)
