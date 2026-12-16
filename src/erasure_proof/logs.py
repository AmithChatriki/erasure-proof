"""Request logs: one JSON line per request, one file per UTC day.

Append-only, as request logs are in practice, so an erasure never edits
them. A line that names customers keeps its question and answer text
encrypted under a random line key. That key is split into one share per
customer, XORed together, and each share is encrypted under that customer's
key (log_keys.py). Reading the line needs every share, so removing any one
customer's key makes the line unreadable to everyone, which is crypto-
shredding.

The time, whether the answer came from the cache and the chunk ids stay in
the clear, so the logs still count traffic after an erasure. A chunk id is a
ticket's doc_id, which does not name anyone.
"""

import base64
import json
import secrets
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from erasure_proof.log_keys import Key

PERSONAL = ("query", "snippet")


def log_file(log_dir: Path, now: datetime) -> Path:
    return log_dir / f"requests-{now:%Y-%m-%d}.jsonl"


def append(log_dir: Path, now: datetime, record: dict, readers: tuple[Key, ...] | None) -> None:
    """Write one request.

    `readers` are the keys of the customers the request names. With none the
    line is written in the clear, as there is no one to erase it for. With
    None the line is sealed: it is encrypted and no share is kept, because
    it names someone whose key may already be gone.
    """
    line = {"ts": now.isoformat(), **{k: v for k, v in record.items() if k not in PERSONAL}}
    personal = {k: record[k] for k in PERSONAL}
    if readers == ():
        line |= personal
    else:
        # A sealed line keeps no share, but its text still needs a key.
        shares = [secrets.token_bytes(32) for _ in readers] if readers else [secrets.token_bytes(32)]
        line["sealed"] = _seal(_xor(shares), json.dumps(personal, ensure_ascii=False).encode(), b"")
        line["shares"] = {
            key.key_id: _seal(key.secret, share, key.key_id.encode()) for key, share in zip(readers or (), shares)
        }
    log_dir.mkdir(parents=True, exist_ok=True)
    with log_file(log_dir, now).open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def read(log_dir: Path, keys: dict[str, bytes]) -> Iterator[dict]:
    """Every line these keys can read, decrypted. `keys` maps key_id to secret.

    A line with a share whose key is not given is skipped: without it the
    line key cannot be rebuilt.
    """
    for path in sorted(log_dir.glob("*.jsonl")) if log_dir.exists() else []:
        for text in path.read_text(encoding="utf-8").splitlines():
            line = open_line(json.loads(text), keys)
            if line is not None:
                yield line


def open_line(line: dict, keys: dict[str, bytes]) -> dict | None:
    """One line as written, decrypted if it was encrypted, or None if these keys cannot read it."""
    if "sealed" not in line:
        return line
    shares = line["shares"]
    if not shares or not set(shares) <= set(keys):
        return None
    line_key = _xor([_open(keys[i], s, i.encode()) for i, s in shares.items()])
    clear = {k: v for k, v in line.items() if k not in ("sealed", "shares")}
    return clear | json.loads(_open(line_key, line["sealed"], b""))


def _seal(key: bytes, plaintext: bytes, bound_to: bytes) -> str:
    nonce = secrets.token_bytes(12)
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plaintext, bound_to)).decode()


def _open(key: bytes, sealed: str, bound_to: bytes) -> bytes:
    raw = base64.b64decode(sealed)
    return AESGCM(key).decrypt(raw[:12], raw[12:], bound_to)


def _xor(parts: list[bytes]) -> bytes:
    out = bytes(32)
    for part in parts:
        out = bytes(a ^ b for a, b in zip(out, part))
    return out
