"""The ask path: answer a support question from the index, through a cache, with a request log.

This is the path a deployed service runs, and it is why erasure is more than
deleting chunks. Every question copies a customer's name or number into the
cache and the log, and every answer copies ticket text into the cached snippet.
The log keeps that text encrypted under the keys of the customers it names.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from retrieval_ci.embedding import Embedder
from retrieval_ci.records import ChunkRecord
from retrieval_ci.retrieval import Retriever

from erasure_proof import cache, freeze, log_keys, logs
from erasure_proof.matcher import SubjectMatcher

TOP_K = 5
# How many hits each retriever puts into the fusion.
CANDIDATES = 20
# The constant from the reciprocal rank fusion paper (Cormack et al., 2009).
RRF_K = 60
SNIPPET_CHARS = 300


@dataclass(frozen=True)
class Answer:
    chunk_ids: tuple[str, ...]
    snippet: str
    cached: bool


class Searcher:
    """Hybrid search over the index's current records, built once per process.

    BM25 is what finds a customer by name or phone number; the embedding model
    barely separates one name from another. Dense retrieval covers questions
    worded unlike the ticket. Reciprocal rank fusion combines the two rankings
    without weights to tune.
    """

    def __init__(self, records: list[ChunkRecord], embedder: Embedder):
        self._retriever = Retriever(records)
        self._texts = {r.chunk_id: r.text for r in records if r.is_current}
        self._subjects = {r.chunk_id: r.subject_ids for r in records if r.is_current}
        self._embedder = embedder

    def search(self, question: str) -> tuple[tuple[str, ...], np.ndarray]:
        """The top chunk_ids and the question's vector."""
        vector = self._embedder.embed([question])[0]
        scores: dict[str, float] = {}
        for hits in (
            self._retriever.bm25(question, CANDIDATES),
            self._retriever.dense(vector, CANDIDATES),
        ):
            for hit in hits:
                scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + hit.rank)
        ranked = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))
        return tuple(ranked[:TOP_K]), vector

    def text(self, chunk_id: str) -> str:
        return self._texts[chunk_id]

    def subjects(self, chunk_id: str) -> tuple[str, ...]:
        return self._subjects[chunk_id]


def extract_snippet(chunk_text: str) -> str:
    """The opening sentences of a chunk's body, up to SNIPPET_CHARS.

    retrieval-ci writes the title and the section heading as a chunk's first
    two lines, so the body starts on the third.
    """
    body = " ".join(" ".join(chunk_text.split("\n")[2:]).split())
    if len(body) <= SNIPPET_CHARS:
        return body
    cut = body.rfind(". ", 0, SNIPPET_CHARS)
    return body[: cut + 1] if cut > 0 else body[:SNIPPET_CHARS]


def ask(
    question: str,
    searcher: Searcher,
    matcher: SubjectMatcher,
    conn: sqlite3.Connection,
    log_dir: Path,
    now: datetime,
    registry: Path,
    keys: Path,
) -> Answer:
    live = freeze.live_subjects(registry)
    cached = cache.lookup(conn, cache.key(question))
    if cached is not None:
        answer = Answer(cached.chunk_ids, cached.snippet, cached=True)
        subjects = set(cached.subject_ids)
    else:
        chunk_ids, vector = searcher.search(question)
        snippet = extract_snippet(searcher.text(chunk_ids[0])) if chunk_ids else ""
        # Every retrieved chunk, not only the one the snippet quotes: the row
        # stores all their ids, and an answer built from it would show them.
        subjects = {s for c in chunk_ids for s in searcher.subjects(c)} | set(matcher.find(question))
        # A searcher loaded before an erasure still holds the person's chunks.
        # The answer goes back, but it is not cached under their name again.
        if freeze.allowed(subjects, live):
            cache.store(conn, cache.Entry(question, vector, chunk_ids, snippet, tuple(subjects)), now)
        answer = Answer(chunk_ids, snippet, cached=False)
    # The same customers the cache row is tagged with. A line naming someone
    # being erased is sealed, since a key issued for them now would outlive
    # the erasure.
    readers = log_keys.issue(keys, sorted(subjects)) if freeze.allowed(subjects, live) else None
    logs.append(
        log_dir,
        now,
        {
            "query": question,
            "chunk_ids": list(answer.chunk_ids),
            "snippet": answer.snippet,
            "cached": answer.cached,
        },
        readers,
    )
    return answer
