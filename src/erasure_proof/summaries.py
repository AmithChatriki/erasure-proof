"""The ticket summaries feature: one line per ticket, for an agent skimming a queue.

It writes its own LanceDB table beside the chunks and, like a feature added
after the privacy work was designed, it is never registered with the eraser
and carries no subject tags. The table exists so the evaluation can check
that the verifier finds what the eraser was never told about.
"""

import re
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
