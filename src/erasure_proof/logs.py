"""Request logs: one JSON line per request, one file per UTC day.

Append-only, as request logs are in practice. A line holds the question and
the answer text verbatim, so the log holds every customer anyone asked about.
"""

import json
from datetime import datetime
from pathlib import Path


def log_file(log_dir: Path, now: datetime) -> Path:
    return log_dir / f"requests-{now:%Y-%m-%d}.jsonl"


def append(log_dir: Path, now: datetime, record: dict) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    with log_file(log_dir, now).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": now.isoformat(), **record}, ensure_ascii=False) + "\n")
