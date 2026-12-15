import lancedb
from retrieval_ci.index import TABLE, LanceIndex

from erasure_proof import backup, stack
from erasure_proof.evaluate import NOW
from erasure_proof.scenarios import edit_ticket, restore, tag_index


def read(path):
    return path.read_text(encoding="utf-8")


def test_an_edited_ticket_reindexes_as_its_next_version(served_copy, dataset, embedder, plain):
    ticket = next(t for t in dataset.tickets if t.subject_ids == (plain.subject_id,))
    edit_ticket(served_copy, ticket.doc_id)
    assert "doc_version: 2" in read(served_copy.tickets / f"{ticket.doc_id}.md")
    stack.reindex(served_copy, embedder)
    rows = [r for r in LanceIndex(served_copy.index).records() if r.doc_id == ticket.doc_id]
    assert {(r.doc_version, r.is_current) for r in rows} == {(1, False), (2, True)}


def test_a_tag_names_the_current_version(served_copy):
    version = tag_index(served_copy, "audit")
    table = lancedb.connect(str(served_copy.index)).open_table(TABLE)
    assert table.tags.get_version("audit") == version == table.version


def test_restore_brings_back_what_the_archive_held(served_copy, tmp_path):
    archive, _ = backup.run_nightly(served_copy.root, tmp_path / "backups", NOW.date())
    before = read(served_copy.eval_questions)
    served_copy.eval_questions.unlink()
    (served_copy.root / "stray.txt").write_text("written after the backup")
    restore(archive, served_copy)
    assert read(served_copy.eval_questions) == before
    assert not (served_copy.root / "stray.txt").exists()
