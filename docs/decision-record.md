# ADR-001: Erase a person from every store of a RAG stack, and prove it with a verifier that does not trust the eraser

Status: Accepted. The plan was approved on 2026-12-12; this record describes what is built as of 2026-12-26.

## Context

GDPR Article 17 gives a person the right to have their personal data erased. In a RAG system that data is copied, not stored once: into chunk text and embeddings, into cached answers, into request logs, into eval rows and into nightly backups. The stack this project erases from, [retrieval-ci](https://github.com/AmithChatriki/retrieval-ci), adds two more copies on purpose. It keeps every retired version of a document in the index with `is_current` false, and LanceDB keeps every earlier table version readable until it is pruned. A row deleted today can still be read by checking out yesterday's version.

Deleting the source row leaves all of these behind, and nothing errors. An erasure that nobody checks cannot be trusted, and a check that reads the eraser's own tags is circular.

## Decision

1. **A separate repository that depends on retrieval-ci, pinned to a commit.** It reuses retrieval-ci's records, chunker, ingest operations and retriever, and adds the stores a deployed service would also hold: an identity registry, customer tickets, a response cache, request logs, customer eval questions, nightly backups and a `ticket_summaries` table that is never registered with the eraser. retrieval-ci got one upstream change: `subject_id` became a `subject_ids` list, because a disputed transfer names two customers.
2. **Every write is tagged with the customers it names.** A deterministic matcher finds each registered customer's full name, aliases, email and mobile number after case and whitespace normalisation. Chunks carry `subject_ids`; a cached answer carries the customers its question names and every customer its retrieved chunks name. The eraser selects by tag and never parses content to find its targets.
3. **Each store is erased in the way its structure allows.**
   - Single-customer tickets are deleted. A shared ticket has the person replaced by `[removed]` and is ingested again as its next `doc_version` through retrieval-ci's update path, before any chunk is deleted, so the other customer always has a current copy. If the redacted text would still name the person, the ticket is deleted instead.
   - Chunks are deleted by `array_has_any(subject_ids, [id])` across every `doc_version`, retired ones included. Then the table is compacted with a zero deletion threshold and every earlier version is pruned, so no checkout can read the deleted rows. A tagged version survives pruning; the eraser reports the tag and never deletes it.
   - Cached answers are deleted by tag. SQLite files get VACUUM.
   - Request logs are crypto-shredded. A line that names customers keeps its question and answer encrypted under a line key split into one share per customer, and each share is encrypted under that customer's key. The eraser removes the person's key and never edits a log file.
   - Backups are never edited. Every erasure is a row in a ledger beside `data/`, and a restore replays it.
4. **A freeze comes first.** Before any store is touched the person is marked `erasing` in the registry. From then on an ingest or a cached answer that would tag them is refused, even one planned before the erasure started, and a log line naming them is sealed with no share.
5. **The registry row goes last, and only on a clean verdict.** After the eraser, the verifier runs. If it finds the person nowhere outside the registry and the eraser kept no tagged version, the row is deleted and the registry vacuumed, which also ends the freeze. Otherwise the row and the freeze stay, the ledger names the stores that kept the erasure open, and the operator can fix the cause and erase again. The evaluation counts a row kept this way as held for review, not as left behind.
6. **The ledger names no one.** A row holds who asked, when, the counts each store deleted and the verifier's verdict, never content or record ids. The person is named by an HMAC-SHA256 of their subject_id under the ledger key. The ledger and its key, like the log keys, sit beside `data/`, so no backup holds them and no restore rolls them back. A restore computes the HMAC of every subject_id in the restored registry and erases each match again.
7. **The verifier trusts neither the eraser's store list nor the tags.** It walks `data/`, opens every LanceDB table and every earlier version that remains, every table in every SQLite file and every other file, and looks for the person's identifiers in the text. Log lines are read with the current log keys, since anyone holding them can read them. Past what a table shows, it reads every SQLite file as raw bytes, free pages included, and every Lance data file row by row through the Lance file reader, deleted rows included. It embeds the strings beside every stored vector again, and a vector that matches none of them counts as a possible residual. A name the person shares with a kept customer counts as possible unless the same document settles whose it is, so the verifier fails closed on namesakes.
8. **An oracle that shares no code path with either scores the evaluation.** It counts each customer's records from what the generator wrote, not from tags or the matcher. Results are reported per segment on the worst of three seeds, and the gates run on held-out customers only.

## Where the build differs from the plan

- **No byte scan of Lance data files.** The spike found that at 5,000 rows Lance stores text compressed, so a scan finds nothing even when the row is there. The verifier reads each data file through the Lance file reader instead, which returns every row the file physically holds.
- **No nearest-neighbour probes.** The plan ran a nearest-neighbour search with the person's identifiers embedded. A nearest neighbour is a ranking, not evidence: something is always nearest. The verifier checks instead that every stored vector is the embedding of a string stored beside it, which finds the case a vector probe exists for, a vector whose text is gone.
- **No retrieval probes.** The verifier does not run BM25 or dense retrieval with the person's identifiers as queries. It already reads every record in full, so a query would only rank records it has read, and the partial matches a query adds, such as a surname alone, say nothing about whose record it is.
- **No step checkpoints.** A crash partway is recovered by running the erasure again: every step can run twice, and the ledger row is written before the first store is touched, so a restore replays it too.

## Alternatives rejected

| Option | Why not |
|---|---|
| Build erasure into retrieval-ci | Two projects' stories in one README and one CI, and a slower CI for changes that have nothing to do with erasure. A pinned dependency shows the reuse and keeps each repository readable on its own. |
| Copy retrieval-ci's code into this repository | The two copies drift, and a fix in one never reaches the other. |
| Search by name at erasure time, no tags | Misses mentions by alias, deletes namesakes and scans every store on every request. |
| Delete rows and stop there | LanceDB keeps deleted rows in its data files and in every earlier version. The person stays one checkout away. |
| Mark rows not current, as retrieval-ci does for edits | Retired rows are in the table by design. That is versioning, not erasure. |
| Rewrite log files and backups in place | Backups are meant to be immutable, and rewriting log history costs more as it grows. |
| A verifier that checks by subject_id | Circular. It would report the unregistered summaries table as clean. |
| Store the subject_id in the ledger | A stolen ledger would list everyone who asked to be forgotten. |

## Consequences

- Pruning after an erasure removes every earlier version of the chunks table, not only the person's rows. Rolling back to a version from before the erasure is no longer possible, which is the point.
- Every ingest path has to write tags. A path that skips them writes data the eraser cannot see. The summaries table is that case, and the verifier reports it in every erasure.
- A log line about two customers becomes unreadable for both when either is erased. Logs are for operations, and the line was going to go dark at the other customer's erasure anyway.
- With the unregistered summaries table in place, no erasure in the evaluation closes complete: every registry row is held for review, by design.
- Erased data stays in backup archives until they age out after 30 days. A restore runs the ledger replay itself, so the person never comes back into a running service.
- The verifier shows that its probes found nothing. It cannot show that nothing exists: a mention that shares no identifier with the person is out of its reach, and the README says so.
- Checking every stored vector means embedding every row again on each verify. On the hashing embedder that took p95 from 0.63 s to 0.88 s. With the pinned model on a GitHub runner, erase plus verify takes 1.98 s at p95 and 1.58 CPU-seconds; caching embeddings by content hash would bring it back down.
