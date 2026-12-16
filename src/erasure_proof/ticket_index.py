"""Index support tickets with retrieval-ci, tagging each chunk with the people it names.

retrieval-ci decides what changed and builds the records. It leaves
`subject_ids` empty, because its own corpus names no one, so this module fills
it in. A ticket's front matter says which customers the ticket is about, and
the matcher narrows that to the ones each chunk actually names: erasing a
person should not remove a chunk that never mentions them.
"""

from dataclasses import replace
from pathlib import Path

import yaml
from retrieval_ci.corpus import FRONT_MATTER, Document, load_corpus
from retrieval_ci.embedding import Embedder
from retrieval_ci.index import Index, current_versions
from retrieval_ci.ingest import AddChunks, Operation, plan_update

from erasure_proof.matcher import SubjectMatcher


def ticket_subjects(directory: Path) -> dict[str, tuple[str, ...]]:
    """doc_id to the subject_ids listed in each ticket's front matter."""
    return files_subjects(sorted(directory.glob("*.md")))


def files_subjects(paths: list[Path]) -> dict[str, tuple[str, ...]]:
    subjects = {}
    for path in paths:
        match = FRONT_MATTER.match(path.read_text(encoding="utf-8"))
        meta = yaml.safe_load(match.group(1)) if match else None
        if meta and "doc_id" in meta:
            subjects[str(meta["doc_id"])] = tuple(str(s) for s in meta.get("subject_ids") or ())
    return subjects


def load_documents(tickets: Path, help_centre: Path | None) -> dict[str, Document]:
    corpus = load_corpus(tickets)
    if help_centre is not None:
        articles = load_corpus(help_centre)
        clash = sorted(corpus.keys() & articles.keys())
        if clash:
            raise ValueError(f"help-centre doc_ids also used by tickets: {', '.join(clash)}")
        corpus |= articles
    return corpus


def plan_index_update(
    index: Index,
    corpus: dict[str, Document],
    subjects: dict[str, tuple[str, ...]],
    embedder: Embedder,
    matcher: SubjectMatcher,
) -> list[Operation]:
    """retrieval-ci's update plan, with subject_ids set on every new chunk.

    On an empty index this is a full build. Documents without front-matter
    subjects, such as help-centre articles, get no tags.
    """
    operations = plan_update(current_versions(index.records()), corpus, embedder)
    return _tag_all(operations, subjects, matcher)


def plan_documents_update(
    index: Index,
    documents: dict[str, Document],
    subjects: dict[str, tuple[str, ...]],
    embedder: Embedder,
    matcher: SubjectMatcher,
) -> list[Operation]:
    """The same plan for these documents alone, leaving the rest of the index as it is.

    plan_update deletes every indexed document missing from the corpus it is
    given, so the indexed versions it sees are narrowed to the same documents.
    """
    indexed = {d: v for d, v in current_versions(index.records()).items() if d in documents}
    return _tag_all(plan_update(indexed, documents, embedder), subjects, matcher)


def _tag_all(
    operations: list[Operation], subjects: dict[str, tuple[str, ...]], matcher: SubjectMatcher
) -> list[Operation]:
    return [_tagged(op, subjects, matcher) if isinstance(op, AddChunks) else op for op in operations]


def _tagged(
    op: AddChunks, subjects: dict[str, tuple[str, ...]], matcher: SubjectMatcher
) -> AddChunks:
    return AddChunks(
        records=tuple(
            replace(r, subject_ids=matcher.find(r.text, subjects.get(r.doc_id, ())))
            for r in op.records
        )
    )
