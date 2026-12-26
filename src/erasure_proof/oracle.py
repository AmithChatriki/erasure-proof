"""The answer key: how many records of each person every store still holds.

The evaluation scores the eraser and the verifier against these counts, so the
oracle must not share their blind spots. It reads every LanceDB table under
the index folder and every earlier version of it, every SQLite file both as
rows and as raw bytes, every log line the current log keys can still read,
every ticket file, the eval questions and every backup archive. It decides who a record holds from what the
generator wrote, never from subject tags or the matcher.

A record holds a person when it contains their mobile number or email, which
no one else has, or when it contains one of their names and is attributable
to them: a ticket that mentions them, a chunk or summary of such a ticket, a
cached or logged answer drawn from one, or one of their eval questions. The
second condition is the plan's namesake rule. Two customers share a name, and
the name alone inside the other one's ticket is not a residual.

Most stores count records. Two count something else: `<table>@earlier`
counts the earlier LanceDB versions in which the person can still be read,
and `backups` counts the archives that hold them anywhere.
"""

import json
import sqlite3
import tarfile
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import lancedb

from erasure_proof import log_keys, logs
from erasure_proof.generate import DataSet
from erasure_proof.paths import DataPaths

# A store name and a subject_id.
Census = Counter[tuple[str, str]]

# What build, traffic and the eraser write under data/. Anything else makes
# the census fail rather than skip a store nobody counted.
KNOWN = {"registry.sqlite", "cache.sqlite", "tickets", "eval", "logs", "index"}


class UnknownStore(Exception):
    pass


@dataclass(frozen=True)
class Person:
    subject_id: str
    # Identifiers no other customer has.
    unique: tuple[str, ...]
    # The full name and aliases, which a namesake may share.
    names: tuple[str, ...]


@dataclass(frozen=True)
class Record:
    store: str
    text: str
    # People whose names in this record count as theirs.
    owners: frozenset[str]


class Oracle:
    def __init__(self, dataset: DataSet):
        self._people = [
            Person(c.subject_id, (c.mobile, c.email), (c.full_name, *c.aliases))
            for c in dataset.customers
        ]
        self._doc_owners: dict[str, frozenset[str]] = {
            t.doc_id: frozenset(t.mentions) for t in dataset.tickets
        }
        self._question_owners: dict[str, frozenset[str]] = {}
        for q in dataset.questions:
            owners = self._question_owners.get(q.question, frozenset())
            self._question_owners[q.question] = owners | frozenset(q.subject_ids)
        # An archive never changes once written, but its logs go dark as keys
        # are removed, so each is read once per set of keys.
        self._archives: dict[tuple[str, int, frozenset[str]], frozenset[str]] = {}

    def census(self, data: DataPaths, backups: Path | None = None) -> Census:
        keys = {k.key_id: k.secret for k in log_keys.load(data.log_keys).values()}
        return self._census(data, backups, keys)

    def _census(self, data: DataPaths, backups: Path | None, keys: dict[str, bytes]) -> Census:
        counts: Census = Counter()
        for record in self._records(data, keys):
            for subject_id in self._held(record):
                counts[record.store, subject_id] += 1
        for table, subjects in self._earlier_versions(data.index):
            for subject_id in subjects:
                counts[f"{table}@earlier", subject_id] += 1
        if backups is not None and backups.exists():
            for archive in sorted(backups.glob("*.tar.gz")):
                for subject_id in self._archive_subjects(archive, keys):
                    counts["backups", subject_id] += 1
        return counts

    def _held(self, record: Record) -> set[str]:
        return {
            p.subject_id
            for p in self._people
            if any(u in record.text for u in p.unique)
            or (p.subject_id in record.owners and any(n in record.text for n in p.names))
        }

    def _owners_of_doc(self, doc_id: str) -> frozenset[str]:
        return self._doc_owners.get(doc_id, frozenset())

    def _records(self, data: DataPaths, keys: dict[str, bytes]) -> Iterator[Record]:
        unknown = sorted(p.name for p in data.root.iterdir() if p.name not in KNOWN)
        if unknown:
            raise UnknownStore(f"the oracle does not know how to count {', '.join(unknown)}")

        if data.registry.exists():
            with closing(sqlite3.connect(data.registry)) as conn:
                for row in conn.execute("SELECT subject_id, full_name, mobile, email, aliases FROM customers"):
                    yield Record("registry", " ".join(row), frozenset({row[0]}))
            yield Record("registry.sqlite bytes", _raw(data.registry), frozenset())

        if data.cache.exists():
            with closing(sqlite3.connect(data.cache)) as conn:
                for query, chunk_ids, snippet in conn.execute(
                    "SELECT query, chunk_ids, snippet FROM responses"
                ):
                    yield self._answer_record("cache", query, chunk_ids.split(), snippet)
            yield Record("cache.sqlite bytes", _raw(data.cache), frozenset())

        # A line no current key can read holds no one: the ciphertext is all
        # that is left of it.
        for entry in logs.read(data.logs, keys):
            yield self._answer_record("logs", entry["query"], entry["chunk_ids"], entry["snippet"])

        for path in sorted(data.tickets.glob("*.md")) if data.tickets.exists() else []:
            yield Record("tickets", path.read_text(encoding="utf-8"), self._owners_of_doc(path.stem))

        if data.eval_questions.exists():
            for line in data.eval_questions.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                yield Record("eval_questions", row["question"], frozenset(row["subject_ids"]))

        for table, rows in _latest_tables(data.index):
            for row in rows:
                yield Record(table, _row_text(row), self._owners_of_doc(row.get("doc_id", "")))

    def _answer_record(self, store: str, query: str, chunk_ids: list[str], snippet: str) -> Record:
        """A cached or logged answer: the question, and a snippet of the top chunk."""
        owners = self._question_owners.get(query, frozenset())
        if chunk_ids:
            owners |= self._owners_of_doc(chunk_ids[0].split("@")[0])
        return Record(store, f"{query}\n{snippet}", owners)

    def _earlier_versions(self, index: Path) -> Iterator[tuple[str, set[str]]]:
        if not index.exists():
            return
        db = lancedb.connect(str(index))
        for name in _table_names(index):
            table = db.open_table(name)
            versions = [v["version"] for v in table.list_versions()]
            for version in versions[:-1]:
                table.checkout(version)
                yield name, {
                    s
                    for row in table.to_arrow().to_pylist()
                    for s in self._held(Record(name, _row_text(row), self._owners_of_doc(row.get("doc_id", ""))))
                }

    def _archive_subjects(self, archive: Path, keys: dict[str, bytes]) -> frozenset[str]:
        # The live key file, not one beside the extracted copy: an archive
        # holds data/ only, and its logs are read with the keys that exist now.
        key = (archive.name, archive.stat().st_size, frozenset(keys))
        if key not in self._archives:
            with tempfile.TemporaryDirectory() as scratch, tarfile.open(archive) as tar:
                tar.extractall(scratch, filter="data")
                counts = self._census(DataPaths(Path(scratch) / "data"), None, keys)
            self._archives[key] = frozenset(subject_id for _, subject_id in counts)
        return self._archives[key]


def residuals(census: Census, subject_id: str) -> dict[str, int]:
    """Every store that still holds the person, with how much."""
    return {store: n for (store, s), n in sorted(census.items()) if s == subject_id and n}


def collateral(before: Census, after: Census, erased: set[str]) -> dict[tuple[str, str], int]:
    """Records of people who were not erased that went missing between two censuses."""
    return {
        (store, s): n - after[store, s]
        for (store, s), n in sorted(before.items())
        if s not in erased and after[store, s] < n
    }


def _raw(path: Path) -> str:
    # latin-1 maps every byte to one character, so an ASCII identifier is
    # found wherever its bytes are, free pages included.
    return path.read_bytes().decode("latin-1")


def _table_names(index: Path) -> list[str]:
    # Read from disk rather than the LanceDB catalogue, so the answer key does
    # not depend on the API it is checking.
    return sorted(p.name.removesuffix(".lance") for p in index.glob("*.lance"))


def _latest_tables(index: Path) -> Iterator[tuple[str, list[dict]]]:
    if not index.exists():
        return
    db = lancedb.connect(str(index))
    for name in _table_names(index):
        yield name, db.open_table(name).to_arrow().to_pylist()


def _row_text(row: dict) -> str:
    return "\n".join(str(v) for v in row.values() if isinstance(v, str))
