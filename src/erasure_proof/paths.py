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
    def customers(self) -> Path:
        return self.root / "customers.jsonl"

    @property
    def tickets(self) -> Path:
        return self.root / "tickets"

    @property
    def eval_questions(self) -> Path:
        return self.root / "eval" / "customer_questions.jsonl"

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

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
