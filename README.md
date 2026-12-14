# erasure-proof

Deletes one person from every store of a RAG stack (the vector index and its old versions, the response cache, request logs, eval sets and backups), then tries to recover them from each store and reports what it finds. The stack is [retrieval-ci](https://github.com/AmithChatriki/retrieval-ci), and every person is synthetic.

There are no results yet. The first end-to-end evaluation run is step 8 of the build order.

## Where it stands

- retrieval-ci now tags each chunk with a `subject_ids` list, so a chunk from a ticket that names two customers can be erased for either.
- A spike on lancedb 0.42.1 settled how deletion behaves on disk: [docs/spike-lancedb.md](docs/spike-lancedb.md).
- The generator writes 200 synthetic customers, about 900 support tickets (about 13% shared between two customers), 120 customer eval questions and a manifest of every place each customer appears.
- The stores a deployed service would hold are built from that data: an identity registry (SQLite), the tickets indexed into LanceDB through retrieval-ci with every chunk tagged with the customers it names, a response cache (SQLite) and daily request logs written by the ask path, nightly backups kept 30 days, and a `ticket_summaries` table that is deliberately never registered with the eraser.
- The oracle is the evaluation's answer key. For every customer it counts the records each store still holds, earlier LanceDB versions and SQLite free pages included, and it counts records of other customers lost by mistake. On seed 7 a full census takes about a second.
- The v0 eraser is the baseline the eval starts from. It deletes the person's tickets, their current chunks, cached answers and log lines whose question names them, their eval questions and, last, their registry row. It leaves retired chunks, earlier LanceDB versions, SQLite free pages, backups and the summaries table, and it deletes a shared ticket for both customers. The tests pin down each of those gaps, so every later change has to close one on purpose.
- The v0 verifier checks the eraser without trusting it. It ignores the eraser's store list and the subject tags: it walks `data/`, opens every LanceDB table, every table in every SQLite file and every other file, and looks for the person's name, aliases, email and mobile number in the text. After a v0 erasure it reports the summaries table the eraser never heard of, and on seed 7 a full search takes under half a second. It does not yet search earlier table versions, free pages, vectors or backups. It fails closed on namesakes. A record that holds only a name the person shares with a kept customer is a possible residual, and the erasure stays incomplete until a person reviews it, unless the same document holds an identifier of one of them. On seed 7's 20 namesake customers, a v0 erasure leaves 117 records the oracle says are still theirs. The verifier confirms 13 and flags 313 as possible, 104 of which are theirs. Under a rule that let shared-name hits pass, 12 of those 20 erasures would have been reported complete with records still in place.

## How to run

```
pip install -e ".[dev]"
python -m erasure_proof.generate --seed 7 --out data --truth truth
python -m erasure_proof.cli build      # registry, tagged index, summaries
python -m erasure_proof.cli traffic    # asks every customer eval question: fills the cache and logs
python -m erasure_proof.cli backup     # tonight's archive in backups/
python -m erasure_proof.cli erase SUBJECT_ID   # v0 eraser, then v0 verifier: what was deleted and what is left
python -m pytest
python spikes/lancedb_deletion.py
```

`data/`, `truth/` and `backups/` are git-ignored. `data/` holds what the service stores; `truth/` holds the generator's customer list and manifest, kept apart so they are not one more store to erase. The same seed always writes the same files. `build` downloads the embedding model pinned in `models.lock.json` (the same revision retrieval-ci pins) on first use; the tests use a hashing embedder and need no download.
