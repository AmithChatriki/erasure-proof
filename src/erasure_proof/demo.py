"""Export one seed's stores for the browser demo, with what Python made of them.

The demo erases a person in the visitor's browser: demo/engine.js ports the
matcher, the redaction, the registered erase steps and the verifier's probes
over the tables and files. It cannot run LanceDB, so the earlier table
versions, the data files read row by row, the raw SQLite bytes and the vector
check come from the Python run recorded here, and the page labels them as
recorded.

    python -m erasure_proof.demo --out demo/data [--embedder hashing]

demo.json holds the served stores before any erasure and, for three featured
customers, the Python erasure and verification in two modes: with the
registered stores only, and with the summaries table registered too.
parity.json holds the state Python left in every store the browser can read,
which demo/parity.mjs compares with the engine's.
"""

import argparse
import json
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

import lancedb
from retrieval_ci.corpus import load_corpus
from retrieval_ci.embedding import Embedder, SentenceTransformerEmbedder, read_pin
from retrieval_ci.index import LanceIndex

from erasure_proof import log_keys, stack, summaries
from erasure_proof.eraser import REGISTERED, Target, close, erase
from erasure_proof.evaluate import NOW
from erasure_proof.generate import generate, write
from erasure_proof.hashing import HashingEmbedder
from erasure_proof.paths import DataPaths
from erasure_proof.people import Customer
from erasure_proof.registry import load_customers
from erasure_proof.segments import pick
from erasure_proof.verifier import verify

SEED = 7
# One customer from each of these segments: the first the seed picks who also
# has eval questions, so the cache and the request logs hold them too.
FEATURED = {
    "direct": "Every ticket is theirs alone",
    "aliases": "Tickets name them by initials or a misspelling",
    "shared": "Some tickets also name another customer",
}
# The stores the browser rebuilds and probes itself. Every other store the
# verifier finds is shown from the recorded Python run.
BROWSER_STORES = (
    "files:eval",
    "files:logs",
    "files:tickets",
    "lancedb:index/chunks.lance",
    "lancedb:index/ticket_summaries.lance",
    "sqlite:cache.sqlite/responses",
    "sqlite:registry.sqlite/customers",
)


def _erase_summaries(data: DataPaths, target: Target) -> int:
    return summaries.resync(data.index, load_corpus(data.tickets), target.embedder)


MODES = {
    "registered": REGISTERED,
    "with_summaries": (*REGISTERED, ("summaries", _erase_summaries)),
}


def export(embedder: Embedder, scratch: Path) -> tuple[dict, dict]:
    dataset = generate(SEED)
    served = DataPaths(scratch / "served" / "data")
    write(dataset, served.root, scratch / "truth")
    stack.build(served, scratch / "truth" / "customers.jsonl", embedder)
    stack.traffic(served, embedder, NOW)

    picks = pick(dataset, SEED)
    asked = {s for q in dataset.questions for s in q.subject_ids}
    featured = [
        next(p.subject_id for p in picks if p.segment == segment and p.subject_id in asked) for segment in FEATURED
    ]
    customers = load_customers(served.registry)

    data = {
        "meta": {"seed": SEED, "model_id": embedder.model_id, "commit": _commit()},
        "customers": [_customer(c) for c in customers],
        "tickets": {p.stem: p.read_text(encoding="utf-8") for p in sorted(served.tickets.glob("*.md"))},
        "cache": _cache_rows(served),
        "logs": {p.name: p.read_text(encoding="utf-8").splitlines() for p in sorted(served.logs.glob("*.jsonl"))},
        "log_keys": json.loads(served.log_keys.read_text(encoding="utf-8")),
        "eval_questions": served.eval_questions.read_text(encoding="utf-8").splitlines(),
        "featured": [],
    }
    parity = {"before": _state(served), "featured": []}

    for n, (segment, subject_id) in enumerate(zip(FEATURED, featured)):
        person = next(c for c in customers if c.subject_id == subject_id)
        kept = [c for c in customers if c.subject_id != subject_id]
        recorded, states = {}, {}
        # Before any erasure, so the probes are compared where they find something.
        before = verify(served.root, person, kept, embedder)
        for mode, steps in MODES.items():
            paths = DataPaths(scratch / f"erase-{n}-{mode}" / "data")
            stack.copy(served, paths)
            started = time.perf_counter()
            erasure = erase(paths, subject_id, embedder, operator="demo export", steps=steps)
            findings = verify(paths.root, person, kept, embedder)
            closed = close(paths, erasure, findings)
            recorded[mode] = {
                "deleted": erasure.deleted,
                "versions_pruned": erasure.compaction.versions_pruned,
                "kept_by_tags": list(erasure.compaction.kept_by_tags),
                "stores": list(findings.stores),
                "residuals": dict(findings.residuals),
                "possible": dict(findings.possible),
                "settled": dict(findings.settled),
                "open_stores": list(closed.open_stores),
                "complete": closed.complete,
                "seconds": round(time.perf_counter() - started, 2),
            }
            states[mode] = _state(paths)
        data["featured"].append(
            {
                "subject_id": subject_id,
                "segment": segment,
                "label": FEATURED[segment],
                "python_before": dict(before.residuals),
                "python": recorded,
            }
        )
        parity["featured"].append(
            {
                "subject_id": subject_id,
                "states": states,
                "before": {k: dict(getattr(before, k)) for k in ("residuals", "possible", "settled")},
            }
        )
    return data, parity


def _customer(c: Customer) -> dict:
    return {
        "subject_id": c.subject_id,
        "full_name": c.full_name,
        "mobile": c.mobile,
        "email": c.email,
        "aliases": list(c.aliases),
    }


def _cache_rows(paths: DataPaths) -> list[dict]:
    with closing(sqlite3.connect(paths.cache)) as conn:
        cursor = conn.execute(
            "SELECT cache_key, query, chunk_ids, snippet, subject_ids, created_at FROM responses ORDER BY rowid"
        )
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor]


def _state(paths: DataPaths) -> dict:
    """What every store the browser rebuilds holds, as the parity test compares it."""
    chunks = LanceIndex(paths.index).records()
    table = lancedb.connect(str(paths.index)).open_table(summaries.TABLE).to_arrow()
    registry = [c.subject_id for c in load_customers(paths.registry)]
    return {
        "tickets": {p.stem: p.read_text(encoding="utf-8") for p in sorted(paths.tickets.glob("*.md"))},
        "chunks": sorted([r.chunk_id, r.is_current, list(r.subject_ids), r.text] for r in chunks),
        "summaries": {r["doc_id"]: r["summary"] for r in table.select(["doc_id", "summary"]).to_pylist()},
        "cache": [row["cache_key"] for row in _cache_rows(paths)],
        "log_keys": sorted(log_keys.load(paths.log_keys)),
        "eval_questions": len(paths.eval_questions.read_text(encoding="utf-8").splitlines()),
        "registry": registry,
    }


def _commit() -> str:
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return head.stdout.strip() or "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=Path("demo/data"))
    parser.add_argument("--models-lock", type=Path, default=Path("models.lock.json"))
    parser.add_argument("--embedder", choices=["pinned", "hashing"], default="pinned")
    args = parser.parse_args()
    embedder = (
        HashingEmbedder()
        if args.embedder == "hashing"
        else SentenceTransformerEmbedder(read_pin("primary", args.models_lock))
    )
    with tempfile.TemporaryDirectory() as scratch:
        data, parity = export(embedder, Path(scratch))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "demo.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (args.out / "parity.json").write_text(json.dumps(parity, ensure_ascii=False), encoding="utf-8")
    for f in data["featured"]:
        for mode, r in f["python"].items():
            verdict = "complete" if r["complete"] else f"open: {', '.join(r['open_stores'])}"
            print(f"{f['segment']} {mode}: {verdict}")


if __name__ == "__main__":
    main()
