"""Where each store lives inside the data folder.

The eraser, the verifier and the oracle all open the same files, so the
layout is written down once.
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DataPaths:
    root: Path

    @property
    def tickets(self) -> Path:
        return self.root / "tickets"

    @property
    def eval_questions(self) -> Path:
        return self.root / "eval" / "customer_questions.jsonl"

    @property
    def registry(self) -> Path:
        return self.root / "registry.sqlite"

    @property
    def index(self) -> Path:
        return self.root / "index"

    @property
    def cache(self) -> Path:
        return self.root / "cache.sqlite"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def log_keys(self) -> Path:
        # Beside data/, not in it: the nightly backup archives data/, and an
        # archive must not hold the keys to its own logs (log_keys.py).
        return self.root.parent / "log-keys.json"
