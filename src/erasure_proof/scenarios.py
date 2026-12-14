"""What the evaluation does to a built stack around an erasure.

Some segments need the stack in a particular state: a ticket edited so that
retired rows and earlier table versions exist, a version tagged so that
pruning cannot remove it, or a backup restored over the erased data. Each is
a plain operation on the data folder, written the way the service itself
would do it.
"""

import re
import shutil
import tarfile
import tempfile
from pathlib import Path

import lancedb
from retrieval_ci.index import TABLE

from erasure_proof.paths import DataPaths

DOC_VERSION = re.compile(r"^doc_version: (\d+)$", re.MULTILINE)


def edit_ticket(paths: DataPaths, doc_id: str) -> None:
    """A follow-up from the agent, saved as the ticket's next doc_version."""
    path = paths.tickets / f"{doc_id}.md"
    text = path.read_text(encoding="utf-8")
    version = int(DOC_VERSION.search(text).group(1))
    text = DOC_VERSION.sub(f"doc_version: {version + 1}", text, count=1)
    path.write_text(text + "\nFollow-up: the agent confirmed the case is closed.\n", encoding="utf-8")


def tag_index(paths: DataPaths, tag: str) -> int:
    """Tag the chunk table's current version, as a release or audit snapshot would. Returns it."""
    table = lancedb.connect(str(paths.index)).open_table(TABLE)
    table.tags.create(tag, table.version)
    return table.version


def restore(archive: Path, paths: DataPaths) -> None:
    """Replace the data folder with the one inside a nightly archive."""
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(archive) as tar:
        tar.extractall(scratch, filter="data")
        shutil.rmtree(paths.root)
        shutil.move(Path(scratch) / "data", paths.root)
