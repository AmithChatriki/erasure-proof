"""Look for an erased person in whatever the data folder now holds. Version 0.

The verifier is the eraser's check, so it shares none of the eraser's
shortcuts. It does not read the eraser's list of stores: it walks the data
folder and probes every LanceDB table, every table in every SQLite file and
every other file it finds, so a store nobody registered is searched anyway.
It does not read subject tags either: it looks for the person's identifiers in
the text itself.

v0 probes each store as it stands now, with exact matches after the matcher's
normalisation. Retired rows still sitting in a table's current version are
found; earlier table versions, SQLite free pages, vectors and backups are not
searched yet. Those probes are later changes, each measured on its own.

Every store is opened read-only and no probe goes through the ask path, so
verifying writes nothing back.
"""

import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import lancedb
import pyarrow as pa

from erasure_proof.matcher import mobile_pattern, normalise, prepare, words_pattern
from erasure_proof.people import Customer

SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass(frozen=True)
class Probe:
    pattern: re.Pattern[str]
    # A name or alias another customer also has. A record that matches only
    # shared probes may be about the namesake, so it is reported apart.
    shared: bool


@dataclass(frozen=True)
class Findings:
    # Every store discovered, whether or not it held the person.
    stores: tuple[str, ...]
    # Records per store that hold the person.
    residuals: Counter[str]
    # Records per store that hold only a name the person shares with someone kept.
    namesake_hits: Counter[str]

    @property
    def complete(self) -> bool:
        return not self.residuals


def probes(person: Customer, others: list[Customer]) -> list[Probe]:
    """One probe per identifier. `others` are the customers who are being kept."""
    taken = {normalise(w) for c in others if c.subject_id != person.subject_id for w in (c.full_name, *c.aliases)}
    words = [person.full_name, *person.aliases]
    return [
        *(Probe(re.compile(words_pattern([w])), normalise(w) in taken) for w in words),
        Probe(re.compile(words_pattern([person.email])), False),
        Probe(re.compile(mobile_pattern(person.mobile)), False),
    ]


def verify(root: Path, person: Customer, others: list[Customer]) -> Findings:
    found = probes(person, others)
    stores: set[str] = set()
    residuals: Counter[str] = Counter()
    namesake_hits: Counter[str] = Counter()
    for store, text in records(root):
        stores.add(store)
        prepared = prepare(text)
        hits = [p for p in found if p.pattern.search(prepared)]
        if any(not p.shared for p in hits):
            residuals[store] += 1
        elif hits:
            namesake_hits[store] += 1
    return Findings(tuple(sorted(stores)), residuals, namesake_hits)


def records(root: Path) -> Iterator[tuple[str, str]]:
    """Every record under `root`, discovered from the folder itself, as (store, text)."""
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
            for record in text.splitlines() if path.suffix == ".jsonl" else [text]:
                yield store, record


def _lance_records(path: Path, store: str) -> Iterator[tuple[str, str]]:
    table = lancedb.connect(str(path.parent)).open_table(path.stem).to_arrow()
    columns = [f.name for f in table.schema if pa.types.is_string(f.type) or pa.types.is_large_string(f.type)]
    for row in table.select(columns).to_pylist():
        yield store, "\n".join(v for v in row.values() if v is not None)


def _sqlite_records(path: Path, store: str) -> Iterator[tuple[str, str]]:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            for row in conn.execute(f"SELECT * FROM {quoted}"):
                yield f"{store}/{table}", "\n".join(v for v in row if isinstance(v, str))


def _is_sqlite(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(len(SQLITE_HEADER)) == SQLITE_HEADER
