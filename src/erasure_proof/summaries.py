"""The ticket summaries feature: one line per ticket, for an agent skimming a queue.

It writes its own LanceDB table beside the chunks and, like a feature added
after the privacy work was designed, it is never registered with the eraser
and carries no subject tags. The table exists so the evaluation can check
that the verifier finds what the eraser was never told about.
"""

import re
import warnings
from datetime import timedelta
from pathlib import Path

import lancedb
import pyarrow as pa
from retrieval_ci.corpus import Document
from retrieval_ci.embedding import Embedder

TABLE = "ticket_summaries"
CUSTOMER_LINE = re.compile(r"^Customer: (.+)$", re.MULTILINE)
# A full stop after a single capital is an initial ("R. Menon"), not the end of a sentence.
FIRST_SENTENCE = re.compile(r"## Customer message\s+(.+?(?<!\b[A-Z])[.!?])(?=\s|$)", re.DOTALL)


def summarise(ticket: Document) -> str:
    parts = [ticket.title]
    if sentence := FIRST_SENTENCE.search(ticket.body):
        parts.append(sentence.group(1))
    if customer := CUSTOMER_LINE.search(ticket.body):
        parts.append(f"Customer: {customer.group(1)}")
    return ". ".join(parts)


def write_summaries(index_dir: Path, tickets: dict[str, Document], embedder: Embedder) -> int:
    """Replace the summaries table with one row per ticket. Returns the row count."""
    doc_ids = sorted(tickets)
    texts = [summarise(tickets[d]) for d in doc_ids]
    vectors = embedder.embed(texts)
    rows = pa.table(
        {
            "doc_id": pa.array(doc_ids, pa.string()),
            "summary": pa.array(texts, pa.string()),
            "vector": pa.FixedSizeListArray.from_arrays(
                pa.array(vectors.ravel(), pa.float32()), vectors.shape[1]
            ),
        }
    )
    lancedb.connect(str(index_dir)).create_table(TABLE, data=rows, mode="overwrite")
    return len(doc_ids)


def resync(index_dir: Path, tickets: dict[str, Document], embedder: Embedder) -> int:
    """Bring the summaries up to date with the tickets and drop every earlier version.

    What an erasure would have to do here if this table were registered: a
    deleted ticket's row goes, a redacted ticket's row is written again from
    the redacted text, and pruning removes the versions that still hold the
    old rows. Nothing calls it in the evaluation, where the table stays
    unregistered; the demo uses it to show an erasure that closes. Returns
    how many rows were removed or rewritten.
    """
    table = lancedb.connect(str(index_dir)).open_table(TABLE)
    before = {row["doc_id"]: row["summary"] for row in table.to_arrow().select(["doc_id", "summary"]).to_pylist()}
    after = {d: summarise(tickets[d]) for d in tickets}
    changed = sum(1 for d, text in before.items() if after.get(d) != text)
    if changed:
        write_summaries(index_dir, tickets, embedder)
        table = lancedb.connect(str(index_dir)).open_table(TABLE)
        with warnings.catch_warnings():
            # A zero window breaks readers on older versions, which is the point here.
            warnings.filterwarnings("ignore", message=r"optimize\(cleanup_older_than=0\)", category=UserWarning)
            table.optimize(cleanup_older_than=timedelta(0), compaction_options={"materialize_deletions_threshold": 0.0})
    return changed
