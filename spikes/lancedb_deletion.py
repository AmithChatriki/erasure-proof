"""Spike: can a person's rows be removed from a LanceDB table for good?

Answers the four questions the plan leaves open, on the pinned lancedb and
on retrieval-ci's own chunk schema:

1. Does a delete by `array_has_any` on the `subject_ids` list column work?
2. Are text columns stored so that a byte scan of the data files sees them,
   at the table's real size as well as at a few rows?
3. After a delete, do the person's bytes stay in the files, and can an
   earlier version still return their rows?
4. Does `optimize` with a zero retention window remove both, and what does
   a tagged earlier version do to it?

Run: python spikes/lancedb_deletion.py
"""

import random
import string
import tempfile
from datetime import timedelta
from pathlib import Path

import lancedb
import numpy as np
import pyarrow as pa
from retrieval_ci.index import TABLE, schema, to_row
from retrieval_ci.records import ChunkRecord

ERASED = "subj-erased"
KEPT = "subj-kept"
# A string that appears only in the erased person's chunk text.
MARKER = "Ravindra Kalappa Menon 9845012345"


def chunk(n: int, text: str, subjects: tuple[str, ...]) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=f"ticket-{n}@1#00",
        doc_id=f"ticket-{n}",
        doc_version=1,
        section="body",
        text=text,
        content_hash=str(n),
        embed_model_id="spike",
        is_current=True,
        vector=np.full(8, n, dtype=np.float32),
        subject_ids=subjects,
    )


def rows(records: list[ChunkRecord]) -> pa.Table:
    return pa.Table.from_pylist([to_row(r) for r in records], schema=schema(8))


def bytes_on_disk(table_dir: Path, needle: str) -> int:
    """Files under the table directory that contain the needle as UTF-8."""
    raw = needle.encode("utf-8")
    return sum(1 for f in table_dir.rglob("*") if f.is_file() and raw in f.read_bytes())


def erased_rows(table) -> int:
    return table.count_rows(f"array_has_any(subject_ids, ['{ERASED}'])")


def build(db_path: Path):
    db = lancedb.connect(str(db_path))
    table = db.create_table(
        TABLE,
        data=rows(
            [
                chunk(1, f"Refund for {MARKER} is pending.", (ERASED,)),
                chunk(2, f"Transfer dispute between {MARKER} and Asha Rao.", (ERASED, KEPT)),
                chunk(3, "Asha Rao asked about the daily limit.", (KEPT,)),
            ]
        ),
    )
    # A second write so the table has more than one version and more than one fragment.
    table.add(rows([chunk(4, "General question about KYC.", ())]))
    return db, table


def run(label: str, tag_before_delete: bool) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db, table = build(Path(tmp))
        table_dir = Path(tmp) / f"{TABLE}.lance"
        if tag_before_delete:
            table.tags.create("release", table.version)

        print(f"\n## {label}")
        print(f"files holding the marker after writes: {bytes_on_disk(table_dir, MARKER)}")

        before_delete = table.version
        result = table.delete(f"array_has_any(subject_ids, ['{ERASED}'])")
        print(f"delete result: {result}")
        print(f"rows tagged to the erased subject, latest version: {erased_rows(table)}")
        print(f"rows left: {sorted(r['doc_id'] for r in table.to_arrow().to_pylist())}")
        print(f"files holding the marker after delete: {bytes_on_disk(table_dir, MARKER)}")

        old = db.open_table(TABLE)
        old.checkout(before_delete)
        print(f"rows tagged to the erased subject at version {before_delete}: {erased_rows(old)}")

        table.optimize(cleanup_older_than=timedelta(0))
        print(f"tags: {list(table.tags.list())}")

        print(f"versions left: {[v['version'] for v in table.list_versions()]}")
        print(f"files holding the marker after optimize: {bytes_on_disk(table_dir, MARKER)}")
        old = db.open_table(TABLE)
        try:
            old.checkout(before_delete)
            print(f"checkout {before_delete} after optimize: {erased_rows(old)} erased rows")
        except ValueError:
            print(f"checkout {before_delete} after optimize: version no longer exists")


def byte_scan_at_scale(n_rows: int) -> None:
    """The project's table holds a few thousand chunks, not four."""
    rng = random.Random(1)
    words = ["".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 9))) for _ in range(3000)]
    records = []
    for n in range(n_rows):
        text = " ".join(rng.choices(words, k=120))
        if n == n_rows // 2:
            text = f"{text} {MARKER}"
        records.append(chunk(n, text, (f"subj-{n % 700}",)))
    with tempfile.TemporaryDirectory() as tmp:
        lancedb.connect(tmp).create_table(TABLE, data=rows(records))
        found = bytes_on_disk(Path(tmp) / f"{TABLE}.lance", MARKER)
        print(f"\n## Byte scan at {n_rows} rows\nfiles holding the marker: {found}")


if __name__ == "__main__":
    print(f"lancedb {lancedb.__version__}")
    run("Untagged table", tag_before_delete=False)
    run("Earlier version tagged", tag_before_delete=True)
    byte_scan_at_scale(5000)
