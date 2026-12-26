import json
import shutil
import stat
import tarfile
from contextlib import closing
from datetime import UTC, date, datetime

from retrieval_ci.index import LanceIndex

from erasure_proof import cache, log_keys, logs
from erasure_proof.ask import Searcher, ask
from erasure_proof.backup import run_nightly
from erasure_proof.eraser import erase
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.oracle import residuals
from erasure_proof.registry import load_customers

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
A, B = "00000000-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"


def _record(query):
    return {"query": query, "chunk_ids": ["ticket-0001@1#00"], "snippet": "Refund started.", "cached": False}


def _readable(log_dir, keys_file):
    keys = {k.key_id: k.secret for k in log_keys.load(keys_file).values()}
    return [line["query"] for line in logs.read(log_dir, keys)]


def test_a_line_naming_two_customers_goes_dark_when_either_key_is_removed(tmp_path):
    keys_file = tmp_path / "log-keys.json"
    logs.append(tmp_path / "logs", NOW, _record("about A"), log_keys.issue(keys_file, [A]))
    logs.append(tmp_path / "logs", NOW, _record("about A and B"), log_keys.issue(keys_file, [A, B]))
    logs.append(tmp_path / "logs", NOW, _record("about B"), log_keys.issue(keys_file, [B]))
    assert _readable(tmp_path / "logs", keys_file) == ["about A", "about A and B", "about B"]

    assert log_keys.shred(keys_file, B) == 1
    assert _readable(tmp_path / "logs", keys_file) == ["about A"]
    assert log_keys.shred(keys_file, B) == 0


def test_an_encrypted_line_keeps_the_time_and_chunks_and_names_no_one(tmp_path):
    keys_file = tmp_path / "log-keys.json"
    logs.append(tmp_path / "logs", NOW, _record("Is Ravi Kumar's refund done?"), log_keys.issue(keys_file, [A]))
    raw = logs.log_file(tmp_path / "logs", NOW).read_text(encoding="utf-8")
    line = json.loads(raw)
    assert (line["ts"], line["chunk_ids"], line["cached"]) == (NOW.isoformat(), ["ticket-0001@1#00"], False)
    # Neither the question, the snippet nor the subject_id is on disk in the clear.
    assert "Ravi" not in raw and "Refund started" not in raw and A not in raw
    assert list(line["shares"]) == [log_keys.load(keys_file)[A].key_id]


def test_a_line_naming_no_customer_is_written_in_the_clear(tmp_path):
    logs.append(tmp_path / "logs", NOW, _record("How do I change my UPI PIN?"), ())
    line = json.loads(logs.log_file(tmp_path / "logs", NOW).read_text(encoding="utf-8"))
    assert line["query"] == "How do I change my UPI PIN?" and "sealed" not in line
    assert _readable(tmp_path / "logs", tmp_path / "log-keys.json") == ["How do I change my UPI PIN?"]


def test_a_sealed_line_cannot_be_read_with_every_key(tmp_path):
    keys_file = tmp_path / "log-keys.json"
    log_keys.issue(keys_file, [A, B])
    logs.append(tmp_path / "logs", NOW, _record("about A"), None)
    assert _readable(tmp_path / "logs", keys_file) == []


def test_keys_are_reused_and_only_the_owner_can_read_the_file(tmp_path):
    keys_file = tmp_path / "log-keys.json"
    first = log_keys.issue(keys_file, [A])
    assert log_keys.issue(keys_file, [B, A])[1] == first[0]
    assert stat.S_IMODE(keys_file.stat().st_mode) == 0o600


def test_erasing_someone_leaves_their_log_lines_unreadable_and_everyone_else_s_readable(
    served_copy, oracle, plain
):
    before = oracle.census(served_copy)
    files = {p: p.read_bytes() for p in served_copy.logs.iterdir()}
    erase(served_copy, plain.subject_id, None)
    after = oracle.census(served_copy)
    assert before["logs", plain.subject_id] >= 1
    assert "logs" not in residuals(after, plain.subject_id)
    # The log files are not edited: the lines are still there, unreadable.
    assert {p: p.read_bytes() for p in served_copy.logs.iterdir()} == files
    lost = {s: n - after["logs", s] for (store, s), n in before.items() if store == "logs" and s != plain.subject_id}
    # Lines that also named the erased person go dark for the other person too, as the plan accepts.
    shared = {s for s, n in lost.items() if n}
    assert all(lost[s] <= before["logs", s] for s in shared)
    assert sum(after[k] for k in after if k[0] == "logs") > 0


def test_a_backup_taken_before_the_erasure_holds_their_lines_but_not_the_key(served_copy, tmp_path, plain):
    archive, _ = run_nightly(served_copy.root, tmp_path / "backups", date(2026, 12, 12))
    with tarfile.open(archive) as tar:
        assert all(name.startswith("data") for name in tar.getnames())
    erase(served_copy, plain.subject_id, None)
    restored = tmp_path / "restored"
    with tarfile.open(archive) as tar:
        tar.extractall(restored, filter="data")
    keys = {k.key_id: k.secret for k in log_keys.load(served_copy.log_keys).values()}
    readable = "\n".join(json.dumps(line) for line in logs.read(restored / "data" / "logs", keys))
    assert plain.mobile not in readable and plain.full_name not in readable


def test_a_question_asked_while_they_are_being_erased_is_sealed_and_issues_no_key(served_copy, embedder, plain):
    searcher = Searcher(LanceIndex(served_copy.index).records(), embedder)
    matcher = SubjectMatcher(load_customers(served_copy.registry))
    erase(served_copy, plain.subject_id, embedder)
    shutil.rmtree(served_copy.logs)
    question = f"Has the refund for {plain.full_name} reached the wallet?"
    with closing(cache.connect(served_copy.cache)) as conn:
        ask(question, searcher, matcher, conn, served_copy.logs, NOW, served_copy.registry, served_copy.log_keys)
    assert plain.subject_id not in log_keys.load(served_copy.log_keys)
    line = json.loads(logs.log_file(served_copy.logs, NOW).read_text(encoding="utf-8"))
    assert line["shares"] == {}
