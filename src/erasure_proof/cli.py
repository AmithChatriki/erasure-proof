"""Build and use the stores from the generated data.

    python -m erasure_proof.cli build [--help-centre DIR]
    python -m erasure_proof.cli traffic
    python -m erasure_proof.cli ask "Has the refund for Ravi Menon reached the wallet?"
    python -m erasure_proof.cli backup
    python -m erasure_proof.cli erase SUBJECT_ID

`build` loads the registry, indexes the tickets (and help-centre articles, if
given) and writes the summaries table. `traffic` sends every customer eval
question through the ask path, which fills the cache and the request log.
`erase` runs the v0 eraser, then the v0 verifier, and prints what each store
lost and where the person can still be found.
"""

import argparse
import json
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from retrieval_ci.corpus import load_corpus
from retrieval_ci.embedding import Embedder, SentenceTransformerEmbedder, read_pin
from retrieval_ci.index import LanceIndex

from erasure_proof import backup, cache
from erasure_proof.ask import Searcher, ask
from erasure_proof.eraser import UnknownSubject, erase
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.registry import build_registry, load_customers
from erasure_proof.summaries import write_summaries
from erasure_proof.ticket_index import load_documents, plan_index_update, ticket_subjects
from erasure_proof.verifier import verify


def build(paths: DataPaths, customers_file: Path, embedder: Embedder, help_centre: Path | None) -> None:
    customers = build_registry(customers_file, paths.registry)
    matcher = SubjectMatcher(load_customers(paths.registry))
    index = LanceIndex(paths.index)
    operations = plan_index_update(
        index,
        load_documents(paths.tickets, help_centre),
        ticket_subjects(paths.tickets),
        embedder,
        matcher,
    )
    index.apply(operations)
    summaries = write_summaries(paths.index, load_corpus(paths.tickets), embedder)
    records = index.records()
    tagged = sum(1 for r in records if r.subject_ids)
    print(
        f"{customers} customers in the registry, {len(records)} chunks "
        f"({tagged} tagged), {summaries} ticket summaries"
    )


def traffic(paths: DataPaths, embedder: Embedder) -> None:
    searcher = Searcher(LanceIndex(paths.index).records(), embedder)
    questions = [
        json.loads(line)["question"]
        for line in paths.eval_questions.read_text(encoding="utf-8").splitlines()
    ]
    with closing(cache.connect(paths.cache)) as conn:
        for question in questions:
            ask(question, searcher, conn, paths.logs, datetime.now(UTC))
    print(f"{len(questions)} questions asked")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--models-lock", type=Path, default=Path("models.lock.json"))
    commands = parser.add_subparsers(dest="command", required=True)
    build_cmd = commands.add_parser("build")
    build_cmd.add_argument("--help-centre", type=Path, help="a folder of retrieval-ci articles")
    build_cmd.add_argument("--customers", type=Path, default=Path("truth/customers.jsonl"))
    commands.add_parser("traffic")
    ask_cmd = commands.add_parser("ask")
    ask_cmd.add_argument("question")
    backup_cmd = commands.add_parser("backup")
    backup_cmd.add_argument("--backups", type=Path, default=Path("backups"))
    erase_cmd = commands.add_parser("erase")
    erase_cmd.add_argument("subject_id")
    args = parser.parse_args()

    paths = DataPaths(args.data)
    if args.command == "erase":
        # A wrong or already-erased id is an operator mistake, not a crash.
        # The probes need the person's identifiers, and v0 deletes the
        # registry row, so they are read before erasing.
        customers = load_customers(paths.registry)
        try:
            erased = erase(paths, args.subject_id)
        except (ValueError, UnknownSubject) as refused:
            parser.exit(1, f"erase refused: {refused}\n")
        person = next(c for c in customers if c.subject_id == args.subject_id)
        findings = verify(paths.root, person, customers)
        report = {
            "erased": erased,
            "complete": findings.complete,
            "residuals": findings.residuals,
            # Only a name shared with someone kept, and nothing to say whose: a person reviews these.
            "possible_residuals": findings.possible,
            "settled_as_namesake": findings.settled,
            "stores_searched": findings.stores,
        }
        print(json.dumps(report, indent=1))
        return
    if args.command == "backup":
        archive, expired = backup.run_nightly(paths.root, args.backups, datetime.now(UTC).date())
        print(f"wrote {archive}, deleted {len(expired)} expired archives")
        return

    embedder = SentenceTransformerEmbedder(read_pin("primary", args.models_lock))
    if args.command == "build":
        build(paths, args.customers, embedder, args.help_centre)
    elif args.command == "traffic":
        traffic(paths, embedder)
    else:
        searcher = Searcher(LanceIndex(paths.index).records(), embedder)
        with closing(cache.connect(paths.cache)) as conn:
            answer = ask(args.question, searcher, conn, paths.logs, datetime.now(UTC))
        print(json.dumps(asdict(answer), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
