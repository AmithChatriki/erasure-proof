"""Nightly backup of the data folder: one compressed tar per day, kept for KEEP_DAYS.

A scheduler runs it once a night. The date is an argument so a test can run a
month of nights in a second.
"""

import re
import tarfile
from datetime import date
from pathlib import Path

# Settled with the project owner: 30 days. Erased data stays in backups until
# its archive ages out, so this number bounds how long an erasure takes to
# reach every copy.
KEEP_DAYS = 30
ARCHIVE = re.compile(r"data-(\d{4}-\d{2}-\d{2})\.tar\.gz")


def archive_path(backups_dir: Path, day: date) -> Path:
    return backups_dir / f"data-{day.isoformat()}.tar.gz"


def run_nightly(data_dir: Path, backups_dir: Path, today: date) -> tuple[Path, list[Path]]:
    """Write today's archive, then delete archives KEEP_DAYS old or older.

    Returns the new archive and the deleted ones.
    """
    backups_dir.mkdir(parents=True, exist_ok=True)
    archive = archive_path(backups_dir, today)
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(data_dir, arcname="data")

    expired = []
    for path in sorted(backups_dir.iterdir()):
        match = ARCHIVE.fullmatch(path.name)
        if match and (today - date.fromisoformat(match.group(1))).days >= KEEP_DAYS:
            path.unlink()
            expired.append(path)
    return archive, expired
