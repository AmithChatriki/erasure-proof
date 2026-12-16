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

SQLite free pages, vectors and backups are not searched yet. Those probes are
later changes, each measured on its own.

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
import pyarrow as pa

from erasure_proof import log_keys, logs
from erasure_proof.matcher import mobile_pattern, normalise, prepare, words_pattern
from erasure_proof.paths import DataPaths
from erasure_proof.people import Customer

SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass(frozen=True)
class Record:
    store: str
    text: str
    # The document the record belongs to, where the store says so.
    doc: str | None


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


def verify(root: Path, person: Customer, others: list[Customer]) -> Findings:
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
        elif p.shared and p.shared.search(text):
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
        elif path.is_file() and _is_sqlite(path):
            yield from _sqlite_records(path, f"sqlite:{name}")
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


def _lance_records(path: Path, store: str) -> Iterator[Record]:
    table = lancedb.connect(str(path.parent)).open_table(path.stem)
    *earlier, _ = sorted(v["version"] for v in table.list_versions())
    yield from _rows(table.to_arrow(), store)
    for version in earlier:
        # A checkout only moves this handle; nothing on disk changes.
        table.checkout(version)
        yield from _rows(table.to_arrow(), f"{store}@v{version}")


def _rows(table: pa.Table, store: str) -> Iterator[Record]:
    columns = [f.name for f in table.schema if pa.types.is_string(f.type) or pa.types.is_large_string(f.type)]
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
