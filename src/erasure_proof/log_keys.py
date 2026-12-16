"""One key per customer for the request logs, kept in a file outside data/.

A log line that names customers can only be read with every one of their
keys, so erasing a customer removes their key here and leaves the log files
alone (logs.py). The file sits next to data/, not in it, because the nightly
backup archives data/: a backup must never hold the key that its own copies
of the logs were written under.

Each key has a random id, and a log line names the ids it was wrapped
under, never the subject_ids, so a line does not say who it is about.
"""

import base64
import json
import os
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Key:
    key_id: str
    secret: bytes


def load(path: Path) -> dict[str, Key]:
    """Every customer's key, by subject_id."""
    if not path.exists():
        return {}
    stored = json.loads(path.read_text(encoding="utf-8"))
    return {s: Key(k["id"], base64.b64decode(k["key"])) for s, k in stored.items()}


def issue(path: Path, subject_ids: Iterable[str]) -> tuple[Key, ...]:
    """The keys of these customers, making any that do not exist yet."""
    keys = load(path)
    missing = [s for s in subject_ids if s not in keys]
    for subject_id in missing:
        keys[subject_id] = Key(secrets.token_hex(8), secrets.token_bytes(32))
    if missing:
        _save(path, keys)
    return tuple(keys[s] for s in subject_ids)


def shred(path: Path, subject_id: str) -> int:
    """Remove the customer's key. Returns how many keys were removed: 1, or 0 if it was already gone."""
    keys = load(path)
    if keys.pop(subject_id, None) is None:
        return 0
    _save(path, keys)
    return 1


def _save(path: Path, keys: dict[str, Key]) -> None:
    # Written to a new file and renamed over the old one, so a crash leaves
    # either the old keys or the new ones, never half a file. The rename does
    # not wipe the old file's blocks on disk; the plan states that limit.
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.name + ".new")
    text = json.dumps({s: {"id": k.key_id, "key": base64.b64encode(k.secret).decode()} for s, k in keys.items()})
    fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(staged, path)
