from dataclasses import replace

from retrieval_ci.index import LanceIndex, MemoryIndex
from retrieval_ci.ingest import AddChunks, RetireOldVersions

from erasure_proof.matcher import SubjectMatcher
from erasure_proof.registry import load_customers
from erasure_proof.ticket_index import load_documents, plan_documents_update, plan_index_update, ticket_subjects

HELP_ARTICLE = """---
doc_id: wallet-limits
title: Wallet limits
category: wallet
audience: customer
doc_version: 1
updated: 2026-01-01
---

# Wallet limits

## Monthly limit

A wallet with full KYC can hold up to ₹2,00,000.
"""


def test_every_chunk_is_tagged_with_each_ticket_customer_it_names(built, dataset):
    records = LanceIndex(built.index).records()
    customers = {c.subject_id: c for c in dataset.customers}
    owners = {t.doc_id: t.subject_ids for t in dataset.tickets}
    assert {r.doc_id for r in records} == set(owners)
    for r in records:
        # Checked by plain substring, independently of the matcher's normalisation.
        named = {s for s in owners[r.doc_id] if any(i in r.text for i in customers[s].identifiers())}
        assert set(r.subject_ids) == named, r.chunk_id


def test_every_ticket_customer_is_tagged_somewhere_in_their_ticket(built, dataset):
    tagged: dict[str, set[str]] = {}
    for r in LanceIndex(built.index).records():
        tagged.setdefault(r.doc_id, set()).update(r.subject_ids)
    for t in dataset.tickets:
        assert tagged[t.doc_id] == set(t.subject_ids), t.doc_id


def test_a_name_shared_by_namesakes_is_tagged_to_the_ticket_owner_only(built, dataset):
    by_name: dict[str, set[str]] = {}
    for c in dataset.customers:
        by_name.setdefault(c.full_name, set()).add(c.subject_id)
    pairs = {name: ids for name, ids in by_name.items() if len(ids) > 1}
    owners = {t.doc_id: set(t.subject_ids) for t in dataset.tickets}
    checked = 0
    for r in LanceIndex(built.index).records():
        for name, ids in pairs.items():
            if name in r.text:
                assert set(r.subject_ids) & ids == owners[r.doc_id] & ids, r.chunk_id
                checked += 1
    assert checked > 0


def test_an_edited_ticket_is_retagged_and_the_old_version_retired(built, dataset, embedder, tmp_path):
    index = MemoryIndex()
    index.apply(_plan(built, index, embedder))
    ticket = dataset.tickets[0]
    path = built.tickets / f"{ticket.doc_id}.md"
    original = path.read_text(encoding="utf-8")
    try:
        path.write_text(original.replace("doc_version: 1", "doc_version: 2"), encoding="utf-8")
        index.apply(_plan(built, index, embedder))
    finally:
        path.write_text(original, encoding="utf-8")

    versions = [r for r in index.records() if r.doc_id == ticket.doc_id]
    assert {(r.doc_version, r.is_current) for r in versions} == {(1, False), (2, True)}
    assert all(r.subject_ids for r in versions)


def test_an_unchanged_corpus_plans_no_new_chunks(built, embedder):
    index = LanceIndex(built.index)
    assert all(not getattr(op, "records", ()) for op in _plan(built, index, embedder))


def test_help_centre_articles_are_indexed_without_tags(built, embedder, tmp_path):
    (tmp_path / "wallet-limits.md").write_text(HELP_ARTICLE, encoding="utf-8")
    index = MemoryIndex()
    index.apply(_plan(built, index, embedder, help_centre=tmp_path))
    article = [r for r in index.records() if r.doc_id == "wallet-limits"]
    assert article and all(r.subject_ids == () for r in article)


def _plan(paths, index, embedder, help_centre=None):
    return plan_index_update(
        index,
        load_documents(paths.tickets, help_centre),
        ticket_subjects(paths.tickets),
        embedder,
        SubjectMatcher(load_customers(paths.registry)),
    )


def test_a_chunk_is_not_tagged_with_a_ticket_customer_it_does_not_name(built, dataset, embedder, tmp_path):
    first, second = dataset.customers[0], dataset.customers[1]
    (tmp_path / "ticket-9999.md").write_text(
        "---\ndoc_id: ticket-9999\ntitle: Note\ncategory: support-ticket\naudience: customer\n"
        f"doc_version: 1\nupdated: 2026-01-01\nsubject_ids: [{first.subject_id}, {second.subject_id}]\n---\n\n"
        f"# Note\n\n## Customer message\n\nCustomer: {first.full_name}\n\n"
        "## Agent reply\n\nThe refund reaches the wallet within 5 working days.\n",
        encoding="utf-8",
    )
    index = MemoryIndex()
    index.apply(
        plan_index_update(
            index,
            load_documents(tmp_path, None),
            ticket_subjects(tmp_path),
            embedder,
            SubjectMatcher(load_customers(built.registry)),
        )
    )
    assert {r.section: r.subject_ids for r in index.records()} == {
        "Customer message": (first.subject_id,),
        "Agent reply": (),
    }


def test_a_plan_for_some_documents_leaves_the_rest_of_the_index_alone(built, dataset, embedder):
    index = MemoryIndex()
    index.apply(_plan(built, index, embedder))
    ticket = dataset.tickets[0]
    document = load_documents(built.tickets, None)[ticket.doc_id]
    edited = {ticket.doc_id: replace(document, doc_version=2)}
    operations = plan_documents_update(
        index, edited, ticket_subjects(built.tickets), embedder, SubjectMatcher(load_customers(built.registry))
    )
    # Given the whole index, plan_update would delete every other ticket.
    [add, retire] = operations
    assert isinstance(add, AddChunks) and {r.doc_id for r in add.records} == {ticket.doc_id}
    assert all(r.subject_ids for r in add.records)
    assert retire == RetireOldVersions(ticket.doc_id, 2)
