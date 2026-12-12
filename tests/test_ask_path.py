import json
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from retrieval_ci.index import LanceIndex

from erasure_proof import cache
from erasure_proof.ask import Searcher, ask, extract_snippet
from erasure_proof.logs import log_file

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)


@pytest.fixture(scope="module")
def searcher(built, embedder):
    return Searcher(LanceIndex(built.index).records(), embedder)


def test_a_repeated_question_is_answered_from_the_cache(dataset, embedder, searcher, tmp_path):
    question = dataset.questions[0].question
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        first = ask(question, searcher, conn, tmp_path / "logs", NOW)
        again = ask(f"  {question.upper()} ", searcher, conn, tmp_path / "logs", NOW)
        rows = conn.execute("SELECT query, length(query_vector) FROM responses").fetchall()

    assert not first.cached and again.cached
    assert (again.chunk_ids, again.snippet) == (first.chunk_ids, first.snippet)
    # One row, holding the question as first asked and a float32 vector.
    assert rows == [(question, 4 * embedder.dims)]


def test_every_request_is_logged_in_that_day_s_file(dataset, searcher, tmp_path):
    question = dataset.questions[1].question
    with closing(cache.connect(tmp_path / "cache.sqlite")) as conn:
        ask(question, searcher, conn, tmp_path / "logs", NOW)
        ask(question, searcher, conn, tmp_path / "logs", NOW + timedelta(days=1))

    today = log_file(tmp_path / "logs", NOW).read_text(encoding="utf-8").splitlines()
    tomorrow = log_file(tmp_path / "logs", NOW + timedelta(days=1)).read_text(encoding="utf-8")
    line = json.loads(today[0])
    assert len(today) == 1 and json.loads(tomorrow)["cached"] is True
    assert line["query"] == question and line["ts"] == NOW.isoformat()
    assert line["snippet"] and len(line["chunk_ids"]) == 5


def test_a_snippet_starts_after_the_title_and_heading_and_ends_on_a_sentence():
    body = "First sentence here. " * 30
    snippet = extract_snippet(f"Refund not received\nAgent reply\n{body}")
    assert snippet.startswith("First sentence here.") and snippet.endswith(".")
    assert len(snippet) <= 300

