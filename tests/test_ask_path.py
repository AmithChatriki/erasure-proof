import json
from contextlib import closing
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from retrieval_ci.index import LanceIndex

from erasure_proof import cache, log_keys, logs
from erasure_proof.ask import Searcher, ask, extract_snippet
from erasure_proof.logs import log_file
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.registry import load_customers

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)


@pytest.fixture(scope="module")
def searcher(built, embedder):
    return Searcher(LanceIndex(built.index).records(), embedder)


@pytest.fixture(scope="module")
def matcher(built):
    return SubjectMatcher(load_customers(built.registry))


def test_a_repeated_question_is_answered_from_the_cache(built, dataset, embedder, searcher, matcher, tmp_path):
    question = dataset.questions[0].question
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        first = ask(question, searcher, matcher, conn, tmp_path / "logs", NOW, built.registry, tmp_path / "log-keys.json")
        again = ask(f"  {question.upper()} ", searcher, matcher, conn, tmp_path / "logs", NOW, built.registry, tmp_path / "log-keys.json")
        rows = conn.execute("SELECT query, length(query_vector) FROM responses").fetchall()

    assert not first.cached and again.cached
    assert (again.chunk_ids, again.snippet) == (first.chunk_ids, first.snippet)
    # One row, holding the question as first asked and a float32 vector.
    assert rows == [(question, 4 * embedder.dims)]


def test_every_request_is_logged_in_that_day_s_file(built, dataset, searcher, matcher, tmp_path):
    question = dataset.questions[1].question
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        ask(question, searcher, matcher, conn, tmp_path / "logs", NOW, built.registry, tmp_path / "log-keys.json")
        ask(question, searcher, matcher, conn, tmp_path / "logs", NOW + timedelta(days=1), built.registry, tmp_path / "log-keys.json")

    today = log_file(tmp_path / "logs", NOW).read_text(encoding="utf-8").splitlines()
    tomorrow = log_file(tmp_path / "logs", NOW + timedelta(days=1)).read_text(encoding="utf-8")
    assert len(today) == 1 and json.loads(tomorrow)["cached"] is True
    keys = {k.key_id: k.secret for k in log_keys.load(tmp_path / "log-keys.json").values()}
    line = next(logs.read(tmp_path / "logs", keys))
    assert line["query"] == question and line["ts"] == NOW.isoformat()
    assert line["snippet"] and len(line["chunk_ids"]) == 5


def test_a_snippet_starts_after_the_title_and_heading_and_ends_on_a_sentence():
    body = "First sentence here. " * 30
    snippet = extract_snippet(f"Refund not received\nAgent reply\n{body}")
    assert snippet.startswith("First sentence here.") and snippet.endswith(".")
    assert len(snippet) <= 300



def test_a_cached_answer_is_tagged_with_whoever_it_draws_on(built, dataset, searcher, matcher, tmp_path):
    customers = {c.subject_id: c for c in dataset.customers}
    q = next(q for q in dataset.questions if customers[q.subject_ids[0]].full_name in q.question)
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        answer = ask(q.question, searcher, matcher, conn, tmp_path / "logs", NOW, built.registry, tmp_path / "log-keys.json")
        entry = cache.lookup(conn, cache.key(q.question))
    retrieved = {s for c in answer.chunk_ids for s in searcher.subjects(c)}
    assert set(entry.subject_ids) == retrieved | set(matcher.find(q.question))
    assert q.subject_ids[0] in entry.subject_ids


def test_deleting_a_subject_takes_only_rows_tagged_with_them(tmp_path):
    a, b = "00000000-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        for question, tags in (("one", (a,)), ("two", (a, b)), ("three", (b,))):
            cache.store(conn, cache.Entry(question, np.zeros(4, np.float32), (), "", tags), NOW)
        assert cache.delete_subject(conn, a) == 2
        assert [q for (q,) in conn.execute("SELECT query FROM responses")] == ["three"]


def test_a_question_is_tagged_with_whoever_it_names_even_if_none_of_their_chunks_come_back(
    built, embedder, dataset, matcher, tmp_path
):
    person = dataset.customers[0]
    others_only = Searcher(
        [r for r in LanceIndex(built.index).records() if person.subject_id not in r.subject_ids], embedder
    )
    question = f"Why is the account on {person.mobile} still limited?"
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        ask(question, others_only, matcher, conn, tmp_path / "logs", NOW, built.registry, tmp_path / "log-keys.json")
        entry = cache.lookup(conn, cache.key(question))
    assert person.subject_id in entry.subject_ids


def test_a_log_line_is_locked_by_everyone_its_answer_draws_on_not_only_who_it_names(
    built, dataset, searcher, matcher, tmp_path
):
    def drawn_on(question):
        return {s for c in searcher.search(question)[0] for s in searcher.subjects(c)}

    question = next(q.question for q in dataset.questions if drawn_on(q.question) - set(matcher.find(q.question)))
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        ask(question, searcher, matcher, conn, tmp_path / "logs", NOW, built.registry, tmp_path / "log-keys.json")
    line = json.loads(log_file(tmp_path / "logs", NOW).read_text(encoding="utf-8"))
    keys = log_keys.load(tmp_path / "log-keys.json")
    everyone = drawn_on(question) | set(matcher.find(question))
    assert set(line["shares"]) == {keys[s].key_id for s in everyone}
