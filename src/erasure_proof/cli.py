"""Build and use the stores from the generated data.

    python -m erasure_proof.cli build [--help-centre DIR]
    python -m erasure_proof.cli traffic
    python -m erasure_proof.cli ask "Has the refund for Ravi Menon reached the wallet?"
    python -m erasure_proof.cli backup
    python -m erasure_proof.cli erase SUBJECT_ID

`build` loads the registry, indexes the tickets (and help-centre articles, if
given) and writes the summaries table. `traffic` sends every customer eval
question through the ask path, which fills the cache and the request log.
`erase` runs the eraser, compaction included, then the verifier, and prints what each store
lost and where the person can still be found.
"""

import argparse
import json
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from retrieval_ci.embedding import SentenceTransformerEmbedder, read_pin
from retrieval_ci.index import LanceIndex

from erasure_proof import backup, cache, ledger, stack
from erasure_proof.ask import Searcher, ask
from erasure_proof.eraser import UnknownSubject, erase
from erasure_proof.matcher import SubjectMatcher
from erasure_proof.paths import DataPaths
from erasure_proof.registry import load_customers
from erasure_proof.restore import restore
from erasure_proof.verifier import verify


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
    erase_cmd.add_argument("--operator", required=True, help="who asked for the erasure, for the ledger")
    restore_cmd = commands.add_parser("restore")
    restore_cmd.add_argument("archive", type=Path)
    args = parser.parse_args()

    paths = DataPaths(args.data)
    if args.command == "erase":
        # A wrong or already-erased id is an operator mistake, not a crash.
        # The probes need the person's identifiers, and v0 deletes the
        # registry row, so they are read before erasing.
        customers = load_customers(paths.registry)
        # Shared tickets are redacted and indexed again, with the model the index was built with.
        embedder = SentenceTransformerEmbedder(read_pin("primary", args.models_lock))
        try:
            erased = erase(paths, args.subject_id, embedder, operator=args.operator)
        except (ValueError, UnknownSubject) as refused:
            parser.exit(1, f"erase refused: {refused}\n")
        person = next(c for c in customers if c.subject_id == args.subject_id)
        findings = verify(paths.root, person, customers, embedder)
        # A tagged version holds them too, though the verifier may count it under the table.
        ledger.record_verdict(paths, erased.request_id, [*findings.open_stores, *erased.compaction.kept_by_tags])
        report = {
            "erased": erased.deleted,
            "versions_pruned": erased.compaction.versions_pruned,
            # A tagged version still holds the person; its owner has to delete the tag.
            "kept_by_tags": erased.compaction.kept_by_tags,
            "complete": findings.complete and not erased.compaction.kept_by_tags,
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
        built = stack.build(paths, args.customers, embedder, args.help_centre)
        print(
            f"{built.customers} customers in the registry, {built.chunks} chunks "
            f"({built.tagged} tagged), {built.summaries} ticket summaries"
        )
    elif args.command == "traffic":
        print(f"{stack.traffic(paths, embedder, datetime.now(UTC))} questions asked")
    elif args.command == "restore":
        again = restore(args.archive, paths, embedder)
        print(f"restored {args.archive}; erased {len(again)} people again from the ledger")
    else:
        searcher = Searcher(LanceIndex(paths.index).records(), embedder)
        matcher = SubjectMatcher(load_customers(paths.registry))
        with closing(cache.connect(paths.cache)) as conn:
            answer = ask(
                args.question, searcher, matcher, conn, paths.logs, datetime.now(UTC), paths.registry, paths.log_keys
            )
        print(json.dumps(asdict(answer), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
