"""Look for an erased person in whatever the data folder now holds.

The verifier is the eraser's check, so it shares none of the eraser's
shortcuts. It does not read the eraser's list of stores: it walks the data
folder and probes every LanceDB table, every table in every SQLite file and
every other file it finds, so a store nobody registered is searched anyway.
It does not read subject tags either, including the subject_ids line in a
ticket's front matter: it looks for the person's identifiers in the text.

A record that holds the person's email, mobile or a name only they have is a
residual. A record that holds only a name the person shares with a customer
being kept is ambiguous, and the verifier fails closed on it: it counts as a
possible residual, which keeps the erasure incomplete until a person reviews
it, unless other clues settle it. The clues are identifiers of either person
anywhere in the same document: a doc_id column, or the file a ticket lives
in. The document link uses the record's own key, never a subject tag. A
record that is not one document, such as a cached question and its answer,
gets no such clue and stays possible.

Probes are exact matches after the matcher's normalisation. Retired rows
still sitting in a table's current version are found. Every earlier version
of every LanceDB table is checked out and probed the same way, as a store of
its own named `<table>@v<n>`: a deleted row stays one checkout away until the
version is pruned, and a tag keeps a version for good. The verifier finds
those versions itself rather than trusting the eraser to say they are gone.
A request log line is read with the log keys kept beside the data folder,
since anyone holding those keys can read it: the person is gone from the
logs only once no key left opens a line about them. A line no key opens is
searched as the ciphertext it is.

Three probes look past what a table shows. A deleted row stays in a SQLite
free page until VACUUM, and in a Lance data file, behind a deletion marker,
until compaction rewrites the file. So every SQLite file is read as raw
bytes, as one record named `<store> bytes`. Lance compresses its data files,
so a byte scan finds nothing in them: each one is read through the Lance
file reader instead, every row it physically holds, deleted or not, as
`<store> files`. The rest of a table's folder (manifests, transactions) is
read as raw bytes, as `<store> bytes`. These views repeat rows the tables
already showed, so only identifiers the person alone has count in them.

The vector check reads every stored vector as wide as the embedding model's
and embeds the strings stored beside it. A vector that matches none of them
was made from text the verifier cannot read, such as a row whose text was
redacted in place, and the verifier cannot tell whose text it was. Each one
counts as a possible residual in `<store> vectors`, so no erasure is called
complete while one exists. A vector of another width is not checked.

Backups are not searched yet; that is a later change.

Every store is opened read-only and no probe goes through the ask path, so
verifying writes nothing back.
"""

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import lancedb
import numpy as np
import pyarrow as pa
from lance.file import LanceFileReader
from retrieval_ci.embedding import Embedder

from erasure_proof import log_keys, logs
from erasure_proof.matcher import mobile_pattern, normalise, prepare, words_pattern
from erasure_proof.paths import DataPaths
from erasure_proof.people import Customer

SQLITE_HEADER = b"SQLite format 3\x00"
# Cosine similarity at which a stored vector counts as the embedding of a
# string beside it. The same model gives the same vector up to float noise.
MATCH = 0.999


@dataclass(frozen=True)
class Record:
    store: str
    text: str
    # The document the record belongs to, where the store says so.
    doc: str | None
    # A whole file read as bytes, not a row: a shared name there says nothing.
    raw: bool = False


@dataclass(frozen=True)
class Probes:
    # Identifiers only the person has: their email, mobile and unshared names.
    own: re.Pattern[str]
    # Names and aliases the person shares with a customer being kept.
    shared: re.Pattern[str] | None
    # Identifiers only those kept namesakes have, which settle a shared name as theirs.
    rival: re.Pattern[str] | None


@dataclass(frozen=True)
class Findings:
    # Every store discovered, whether or not it held the person.
    stores: tuple[str, ...]
    # Records per store that hold the person.
    residuals: Counter[str]
    # Records per store that hold only a shared name and nothing that settles whose it is.
    possible: Counter[str]
    # Records per store whose shared name was settled as a kept namesake's.
    settled: Counter[str]

    @property
    def complete(self) -> bool:
        return not self.residuals and not self.possible

    @property
    def open_stores(self) -> list[str]:
        """Stores that keep the erasure from being complete."""
        return sorted(set(self.residuals) | set(self.possible))


def probes(person: Customer, others: list[Customer]) -> Probes:
    """`others` are the customers being kept; the person may be among them."""
    kept = [c for c in others if c.subject_id != person.subject_id]
    names = {normalise(w) for w in (person.full_name, *person.aliases)}
    rivals = [c for c in kept if names & {normalise(w) for w in (c.full_name, *c.aliases)}]
    taken = {normalise(w) for c in kept for w in (c.full_name, *c.aliases)}
    shared = sorted(names & taken)
    rival_words = [
        w for c in rivals for w in (c.full_name, *c.aliases, c.email) if normalise(w) not in names
    ]
    own = [*sorted(names - taken), person.email]
    return Probes(
        own=re.compile(f"{words_pattern(own)}|{mobile_pattern(person.mobile)}"),
        shared=re.compile(words_pattern(shared)) if shared else None,
        rival=re.compile("|".join([words_pattern(rival_words), *(mobile_pattern(c.mobile) for c in rivals)]))
        if rivals
        else None,
    )


def verify(root: Path, person: Customer, others: list[Customer], embedder: Embedder) -> Findings:
    """`embedder` is the model the stores were embedded with, for the vector check."""
    p = probes(person, others)
    stores: set[str] = set()
    residuals: Counter[str] = Counter()
    settled: Counter[str] = Counter()
    person_docs: set[str] = set()
    rival_docs: set[str] = set()
    # Shared-name records with no clue of their own, settled once every document is seen.
    unsettled: list[Record] = []

    for record in records(root):
        stores.add(record.store)
        text = prepare(record.text)
        own = bool(p.own.search(text))
        rival = bool(p.rival and p.rival.search(text))
        if record.doc is not None:
            if own:
                person_docs.add(record.doc)
            if rival:
                rival_docs.add(record.doc)
        if own:
            residuals[record.store] += 1
        elif p.shared and not record.raw and p.shared.search(text):
            # Inside one document the name and the namesake's identifier
            # describe the same customer. A cached answer is a question joined
            # to a snippet of some other ticket, so there they may not.
            if rival and record.doc is not None:
                settled[record.store] += 1
            else:
                unsettled.append(record)

    possible: Counter[str] = Counter()
    for record in unsettled:
        theirs = record.doc in person_docs
        rivals = record.doc in rival_docs
        if theirs and not rivals:
            residuals[record.store] += 1
        elif rivals and not theirs:
            settled[record.store] += 1
        else:
            possible[record.store] += 1
    for store, n in unexplained_vectors(root, embedder).items():
        stores.add(store)
        if n:
            possible[store] += n
    return Findings(tuple(sorted(stores)), residuals, possible, settled)


def records(root: Path) -> Iterator[Record]:
    """Every record under `root`, discovered from the folder itself."""
    keys = {k.key_id: k.secret for k in log_keys.load(DataPaths(root).log_keys).values()}
    for path in sorted(root.rglob("*")):
        if any(part.endswith(".lance") for part in path.relative_to(root).parent.parts):
            continue
        name = path.relative_to(root).as_posix()
        if path.is_dir() and path.suffix == ".lance":
            yield from _lance_records(path, f"lancedb:{name}")
            for part in sorted(p for p in path.rglob("*") if p.is_file()):
                if part.parent == path / "data":
                    yield from _data_file_records(part, f"lancedb:{name} files")
                else:
                    yield _raw_record(part, f"lancedb:{name} bytes")
        elif path.is_file() and _is_sqlite(path):
            yield from _sqlite_records(path, f"sqlite:{name}")
            yield _raw_record(path, f"sqlite:{name} bytes")
        elif path.is_file():
            # Files are grouped by their top folder: one store for tickets/,
            # one for logs/, and a stray top-level file is a store of its own.
            store = f"files:{path.relative_to(root).parts[0]}"
            text = path.read_bytes().decode("utf-8", errors="replace")
            if path.suffix == ".jsonl":
                for line in text.splitlines():
                    yield Record(store, _readable(line, keys), None)
            else:
                # A whole file is one document, named like a ticket's doc_id.
                yield Record(store, text, path.stem)


def _readable(line: str, keys: dict[str, bytes]) -> str:
    """A JSON line as the key holders can read it: decrypted where the log keys open it."""
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError:
        # Any file under data/ is searched, including one that is not JSON.
        return line
    if not isinstance(parsed, dict) or "sealed" not in parsed:
        return line
    opened = logs.open_line(parsed, keys)
    return line if opened is None else json.dumps(opened, ensure_ascii=False)


def _raw_record(path: Path, store: str) -> Record:
    # Invalid UTF-8 becomes a replacement character, so an identifier is still
    # found between binary fields. SQLite never compresses a page.
    return Record(store, path.read_bytes().decode("utf-8", errors="replace"), None, raw=True)


def _data_file_records(path: Path, store: str) -> Iterator[Record]:
    """Every row a Lance data file holds, including rows a deletion file hides."""
    rows = LanceFileReader(str(path)).read_all().to_table()
    for record in _rows(rows, store):
        yield Record(store, record.text, record.doc, raw=True)


def unexplained_vectors(root: Path, embedder: Embedder) -> Counter[str]:
    """Stored vectors, per store, that match no string stored in the same row.

    Every store holding a vector is a key, so a store with none unexplained counts 0.
    """
    # retrieval-ci's Embedder protocol has no width, so it is read off one vector.
    rows = list(_vectors(root, embedder.embed(["width"]).shape[1]))
    # Try each row's longest string first, since that is usually what was
    # embedded, and embed in batches: one call per round, not one per row.
    candidates = [sorted(texts, key=len, reverse=True) for _, _, texts in rows]
    pending = [i for i, c in enumerate(candidates) if c]
    unexplained = Counter({store: 0 for store, _, _ in rows})
    unexplained.update(rows[i][0] for i, c in enumerate(candidates) if not c)
    round_ = 0
    while pending:
        fresh = embedder.embed([candidates[i][round_] for i in pending])
        still = []
        for i, vector in zip(pending, fresh):
            if _cosine(rows[i][1], vector) >= MATCH:
                continue
            if round_ + 1 < len(candidates[i]):
                still.append(i)
            else:
                unexplained[rows[i][0]] += 1
        pending = still
        round_ += 1
    return unexplained


def _vectors(root: Path, dims: int) -> Iterator[tuple[str, np.ndarray, list[str]]]:
    """Every vector `dims` wide under `root`, with the strings stored in its row."""
    for path in sorted(root.rglob("*")):
        if any(part.endswith(".lance") for part in path.relative_to(root).parent.parts):
            continue
        name = path.relative_to(root).as_posix()
        if path.is_dir() and path.suffix == ".lance":
            table = lancedb.connect(str(path.parent)).open_table(path.stem).to_arrow()
            strings = [
                [v for v in row.values() if isinstance(v, str)]
                for row in table.select([f.name for f in table.schema if _is_string(f.type)]).to_pylist()
            ]
            for field in table.schema:
                if pa.types.is_fixed_size_list(field.type) and field.type.list_size == dims:
                    matrix = np.asarray(table[field.name].combine_chunks().flatten(), np.float32).reshape(-1, dims)
                    for vector, row in zip(matrix, strings):
                        yield f"lancedb:{name} vectors", vector, row
        elif path.is_file() and _is_sqlite(path):
            yield from _sqlite_vectors(path, f"sqlite:{name}", dims)


def _sqlite_vectors(path: Path, store: str, dims: int) -> Iterator[tuple[str, np.ndarray, list[str]]]:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            for row in conn.execute(f"SELECT * FROM {quoted}"):
                texts = [v for v in row if isinstance(v, str)]
                for value in row:
                    # SQLite has no vector type: a float32 vector is a blob of 4 bytes per dimension.
                    if isinstance(value, bytes) and len(value) == 4 * dims:
                        yield f"{store}/{table} vectors", np.frombuffer(value, np.float32), texts


def _is_string(kind: pa.DataType) -> bool:
    return pa.types.is_string(kind) or pa.types.is_large_string(kind)


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    norms = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / norms if norms else 0.0


def _lance_records(path: Path, store: str) -> Iterator[Record]:
    table = lancedb.connect(str(path.parent)).open_table(path.stem)
    *earlier, _ = sorted(v["version"] for v in table.list_versions())
    yield from _rows(table.to_arrow(), store)
    for version in earlier:
        # A checkout only moves this handle; nothing on disk changes.
        table.checkout(version)
        yield from _rows(table.to_arrow(), f"{store}@v{version}")


def _rows(table: pa.Table, store: str) -> Iterator[Record]:
    columns = [f.name for f in table.schema if _is_string(f.type)]
    for row in table.select(columns).to_pylist():
        yield Record(store, "\n".join(v for v in row.values() if v is not None), row.get("doc_id"))


def _sqlite_records(path: Path, store: str) -> Iterator[Record]:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            cursor = conn.execute(f"SELECT * FROM {quoted}")
            columns = [d[0] for d in cursor.description]
            for row in cursor:
                values = dict(zip(columns, row, strict=True))
                doc = values.get("doc_id")
                yield Record(
                    f"{store}/{table}",
                    "\n".join(v for v in row if isinstance(v, str)),
                    doc if isinstance(doc, str) else None,
                )


def _is_sqlite(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(len(SQLITE_HEADER)) == SQLITE_HEADER
