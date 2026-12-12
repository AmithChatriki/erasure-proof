import json
from collections import Counter

import pytest
from retrieval_ci.chunking import chunk_document
from retrieval_ci.corpus import load_corpus

from erasure_proof.generate import CUSTOMERS, EVAL_QUESTIONS, NAMESAKE_PAIRS, generate, write
from erasure_proof.people import initial_form

KIND_VALUE = {
    "full_name": lambda c: c.full_name,
    "mobile": lambda c: c.mobile,
    "email": lambda c: c.email,
    "alias_0": lambda c: c.aliases[0],
    "alias_1": lambda c: c.aliases[1],
}


@pytest.fixture(scope="module")
def data():
    return generate(seed=7)


def test_the_same_seed_writes_the_same_files(tmp_path):
    write(generate(seed=7), tmp_path / "a" / "data", tmp_path / "a" / "truth")
    write(generate(seed=7), tmp_path / "b" / "data", tmp_path / "b" / "truth")
    files = sorted(p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*") if p.is_file())
    assert files
    for f in files:
        assert (tmp_path / "a" / f).read_bytes() == (tmp_path / "b" / f).read_bytes(), f


def test_namesakes_share_a_name_and_nothing_else(data):
    assert len(data.customers) == CUSTOMERS
    shared = [name for name, n in Counter(c.full_name for c in data.customers).items() if n > 1]
    assert len(shared) == NAMESAKE_PAIRS
    for field in ("subject_id", "mobile", "email"):
        assert len({getattr(c, field) for c in data.customers}) == CUSTOMERS


def test_mobile_numbers_cannot_be_real_indian_mobiles(data):
    # Real mobile numbers start with 6 to 9 after the country code.
    assert all(c.mobile.startswith("+91 5") for c in data.customers)


def test_aliases_differ_from_the_full_name(data):
    for c in data.customers:
        assert c.aliases[0] == initial_form(c.full_name)
        assert len(c.aliases) == 2 and c.full_name not in c.aliases


def test_shared_tickets_name_two_different_customers(data):
    shared = [t for t in data.tickets if len(t.subject_ids) > 1]
    assert all(len(set(t.subject_ids)) == 2 for t in shared)
    assert 0.10 < len(shared) / len(data.tickets) < 0.20


def test_alias_only_customers_never_appear_by_full_name(data):
    by_subject = {c.subject_id: c for c in data.customers}
    namesakes = {name for name, n in Counter(c.full_name for c in data.customers).items() if n > 1}
    for subject_id in data.alias_only:
        name = by_subject[subject_id].full_name
        if name in namesakes:
            continue  # the other customer with this name may use it
        assert not [t.doc_id for t in data.tickets if name in t.body]


def test_every_listed_mention_is_in_the_ticket(data):
    by_subject = {c.subject_id: c for c in data.customers}
    for t in data.tickets:
        assert set(t.mentions) == set(t.subject_ids)
        for subject_id, kinds in t.mentions.items():
            for kind in kinds:
                assert KIND_VALUE[kind](by_subject[subject_id]) in t.body, (t.doc_id, kind)


def test_no_mobile_or_email_appears_without_a_manifest_entry(data):
    # Names can collide between customers; mobiles and emails cannot, so any
    # unlisted one is a hole in the oracle.
    for c in data.customers:
        for kind in ("mobile", "email"):
            value = KIND_VALUE[kind](c)
            for t in data.tickets:
                if value in t.body:
                    assert kind in t.mentions.get(c.subject_id, ()), (t.doc_id, kind)


def test_tickets_load_and_chunk_with_retrieval_ci(data, tmp_path):
    write(data, tmp_path, tmp_path / "truth")
    corpus = load_corpus(tmp_path / "tickets")
    assert len(corpus) == len(data.tickets)
    for doc in corpus.values():
        assert [c.section for c in chunk_document(doc)] == ["Customer message", "Agent reply"]


def test_eval_questions_point_at_their_customers_tickets(data):
    by_doc = {t.doc_id: t for t in data.tickets}
    assert len(data.questions) == EVAL_QUESTIONS
    for q in data.questions:
        (doc_id,) = q.expected_doc_ids
        assert by_doc[doc_id].subject_ids == q.subject_ids


def test_manifest_lists_every_ticket_and_question_for_each_customer(data, tmp_path):
    write(data, tmp_path / "data", tmp_path / "truth")
    manifest = json.loads((tmp_path / "truth" / "manifest.json").read_text())
    tickets = Counter(s for t in data.tickets for s in t.subject_ids)
    questions = Counter(s for q in data.questions for s in q.subject_ids)
    for c in data.customers:
        stores = Counter(entry["store"] for entry in manifest[c.subject_id])
        assert stores["registry"] == 1
        assert stores["tickets"] == tickets[c.subject_id]
        assert stores["eval_questions"] == questions[c.subject_id]
