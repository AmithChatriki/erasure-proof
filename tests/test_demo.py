"""The browser demo runs the erasure in JavaScript. These tests hold it to the
Python: the same stores after each erasure, the same counts deleted and the
same findings, for every featured customer in both modes."""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import lancedb
import pytest
from retrieval_ci.corpus import load_corpus

from erasure_proof import demo, summaries

REPO = Path(__file__).parent.parent
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@pytest.fixture(scope="module")
def export(tmp_path_factory, embedder):
    data, parity = demo.export(embedder, tmp_path_factory.mktemp("demo-scratch"))
    out = tmp_path_factory.mktemp("demo-data")
    (out / "demo.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (out / "parity.json").write_text(json.dumps(parity, ensure_ascii=False), encoding="utf-8")
    return out, data


def test_resync_drops_a_deleted_tickets_row_and_rewrites_a_redacted_one(served_copy, embedder):
    tickets = load_corpus(served_copy.tickets)
    gone, edited = sorted(tickets)[:2]
    (served_copy.tickets / f"{gone}.md").unlink()
    path = served_copy.tickets / f"{edited}.md"
    path.write_text(path.read_text(encoding="utf-8").replace("Customer: ", "Customer: [removed] was "), encoding="utf-8")

    changed = summaries.resync(served_copy.index, load_corpus(served_copy.tickets), embedder)

    table = lancedb.connect(str(served_copy.index)).open_table(summaries.TABLE)
    rows = {r["doc_id"]: r["summary"] for r in table.to_arrow().select(["doc_id", "summary"]).to_pylist()}
    assert changed == 2
    assert gone not in rows
    assert "[removed] was" in rows[edited]
    # The rows that held the old text are in no version that can still be checked out.
    assert len(table.list_versions()) == 1


def test_resync_changes_nothing_when_the_summaries_are_current(served_copy, embedder):
    table = lancedb.connect(str(served_copy.index)).open_table(summaries.TABLE)
    versions = len(table.list_versions())
    assert summaries.resync(served_copy.index, load_corpus(served_copy.tickets), embedder) == 0
    assert len(table.list_versions()) == versions


def test_a_featured_erasure_closes_only_once_the_summaries_are_registered(export):
    _, data = export
    assert [f["segment"] for f in data["featured"]] == list(demo.FEATURED)
    for featured in data["featured"]:
        registered, with_summaries = featured["python"]["registered"], featured["python"]["with_summaries"]
        assert not registered["complete"]
        assert all("ticket_summaries" in s for s in registered["open_stores"]), registered["open_stores"]
        assert with_summaries["complete"], with_summaries["open_stores"]
        # The cache and the logs held them before, so the demo shows those steps working.
        assert featured["python_before"]["sqlite:cache.sqlite/responses"] > 0
        assert featured["python_before"]["files:logs"] > 0


@needs_node
def test_engine_matches_python_for_every_featured_erasure(export):
    out, _ = export
    run = subprocess.run(
        [NODE, str(REPO / "demo" / "parity.mjs"), str(out)], capture_output=True, text=True, timeout=600
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "6 erasures compared, 0 mismatch" in run.stdout


def test_the_committed_export_is_the_one_the_page_reads():
    data = json.loads((REPO / "demo" / "data" / "demo.json").read_text(encoding="utf-8"))
    assert [f["segment"] for f in data["featured"]] == list(demo.FEATURED)
    assert {c["subject_id"] for c in data["customers"]} >= {f["subject_id"] for f in data["featured"]}


def test_the_page_builds_with_every_marker_filled(tmp_path):
    spec = importlib.util.spec_from_file_location("demo_build", REPO / "demo" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    out = tmp_path / "page.html"
    build.main(out)
    page = out.read_text(encoding="utf-8")
    assert "/*@" not in page
    assert "import {" not in page and "\nexport " not in page
