# erasure-proof

Deletes one person from every store of a RAG stack (the vector index and its old versions, the response cache, request logs, eval sets and backups), then tries to recover them from each store and reports what it finds. The stack is [retrieval-ci](https://github.com/AmithChatriki/retrieval-ci), and every person is synthetic.

61 of 90 held-out erasures across three seeds now leave nothing in the stores the eraser answers for, up from 0 of 90 at the baseline. Compacting and pruning the index after each erasure took earlier versions from 84 erasures to 3, and those 3 are versions a tag keeps, which the eraser reports and never deletes. The verifier now checks out every earlier version itself and found all 3. The 29 that still leave records are retired chunks, an ingest planned before the erasure, a backup restored after it, and cached answers or log lines whose question does not name the person. The unregistered summaries table still holds the person in all 90, and the verifier called none of them complete. Erase plus verify takes 0.71 s at p95, compaction 0.02 s of it, and a successful erasure costs 0.90 CPU-seconds with no model spend. Full results by segment: [eval/results/latest.md](eval/results/latest.md); one row per change: [eval/results/history.md](eval/results/history.md). These numbers come from the hashing embedder, because the pinned model could not be downloaded where they were produced.

## Where it stands

- retrieval-ci now tags each chunk with a `subject_ids` list, so a chunk from a ticket that names two customers can be erased for either.
- A spike on lancedb 0.42.1 settled how deletion behaves on disk: [docs/spike-lancedb.md](docs/spike-lancedb.md).
- The generator writes 200 synthetic customers, about 900 support tickets (about 13% shared between two customers), 120 customer eval questions and a manifest of every place each customer appears.
- The stores a deployed service would hold are built from that data: an identity registry (SQLite), the tickets indexed into LanceDB through retrieval-ci with every chunk tagged with the customers it names, a response cache (SQLite) and daily request logs written by the ask path, nightly backups kept 30 days, and a `ticket_summaries` table that is deliberately never registered with the eraser.
- The oracle is the evaluation's answer key. For every customer it counts the records each store still holds, earlier LanceDB versions and SQLite free pages included, and it counts records of other customers lost by mistake. On seed 7 a full census takes about a second.
- The eraser deletes the person's tickets, their current chunks, cached answers and log lines whose question names them, their eval questions and, last, their registry row. Then it compacts the chunks table so deleted rows are rewritten out of the data files, prunes every earlier version, and runs VACUUM on the SQLite files. LanceDB only rewrites a fragment once a tenth of its rows are deleted, which one person's rows never reach, so the eraser sets that threshold to zero. A version that a tag holds survives pruning; the eraser lists the tag in its report, never deletes it, and the erasure is not called complete. It still leaves retired chunks, backups and the summaries table, and it still deletes a shared ticket for both customers. The tests pin down each of those gaps, so every later change has to close one on purpose.
- The evaluation erases 60 customers per seed in eight segments (direct, aliases, shared tickets, namesakes, retired versions, the omitted store, an ingest planned before the erasure, a backup restored after it), split evenly into dev and held-out. Each segment's batch runs on its own copy of the served stack, and the oracle scores what is left, what kept customers lost, and whether control questions still find their documents. Results are reported per segment on the worst of three seeds, and the gates run on held-out only.
- The verifier checks the eraser without trusting it. It ignores the eraser's store list and the subject tags: it walks `data/`, opens every LanceDB table, every table in every SQLite file and every other file, and looks for the person's name, aliases, email and mobile number in the text. After an erasure it reports the summaries table the eraser never heard of, and on seed 7 a full search takes under half a second. It also checks out every earlier version of every LanceDB table and probes it the same way, so a version the eraser forgot to prune, or a tag kept, is found without the eraser's word for it. It does not yet search SQLite free pages, vectors or backups. It fails closed on namesakes. A record that holds only a name the person shares with a kept customer is a possible residual, and the erasure stays incomplete until a person reviews it, unless the same document holds an identifier of one of them. On seed 7's 20 namesake customers, a v0 erasure leaves 117 records the oracle says are still theirs. The verifier confirms 13 and flags 313 as possible, 104 of which are theirs. Under a rule that let shared-name hits pass, 12 of those 20 erasures would have been reported complete with records still in place.

## How to run

```
pip install -e ".[dev]"
python -m erasure_proof.generate --seed 7 --out data --truth truth
python -m erasure_proof.cli build      # registry, tagged index, summaries
python -m erasure_proof.cli traffic    # asks every customer eval question: fills the cache and logs
python -m erasure_proof.cli backup     # tonight's archive in backups/
python -m erasure_proof.cli erase SUBJECT_ID   # erase, compact and prune, then verify: what was deleted and what is left
python -m erasure_proof.evaluate --seeds 7 8 9 --out eval/results \
    --help-centre ../retrieval-ci/corpus --help-questions ../retrieval-ci/eval/labels/questions.jsonl
python -m pytest
python spikes/lancedb_deletion.py
```

`data/`, `truth/` and `backups/` are git-ignored. `data/` holds what the service stores; `truth/` holds the generator's customer list and manifest, kept apart so they are not one more store to erase. The same seed always writes the same files. `build` downloads the embedding model pinned in `models.lock.json` (the same revision retrieval-ci pins) on first use; the tests use a hashing embedder and need no download. The evaluation uses the pinned model unless given `--embedder hashing`, and its report names the one it used. It builds every seed in a temporary folder and takes about two minutes per seed; `--record "what changed"` also adds a row to `history.md`.
