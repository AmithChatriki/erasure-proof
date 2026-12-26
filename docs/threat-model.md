# Threat model: Erasure Proof

## Scope

The main threat is not an attacker. It is an erasure that reports success while a copy of the person remains, or one that deletes another customer's records along the way. The second threat is someone who gets hold of a by-product of erasure, such as the ledger or a backup, and learns who asked to be forgotten. Attacks on the operating system, on storage below the file system and on the people who run the service are out of scope.

Every person in this repository is synthetic, generated from a seed. No real personal data enters git, the evaluation or the results.

## Assets

| ID | Asset | Why it matters |
|---|---|---|
| A1 | The person's records in every store, and every copy derived from them | What the erasure has to reach. The copies are listed below. |
| A2 | Kept customers' records | An erasure that deletes them is a data loss of its own. |
| A3 | The identity registry | Links a subject_id to a name, mobile number, email and aliases. |
| A4 | Log keys (`log-keys.json`) | Whoever holds a key reads every log line about that customer. |
| A5 | The erasure ledger and its key | The ledger must prove what was done without naming anyone; the key links it back to a registry. |
| A6 | The verifier's probe strings | The person's identifiers, held in memory during a check. Written anywhere, they are a new copy. |
| A7 | The pinned retrieval-ci commit and embedding model | A changed chunker or model changes what gets tagged and what the vector check expects. |

## Trust boundaries

| ID | Boundary | What crosses it |
|---|---|---|
| TB1 | Operator to the eraser | A subject_id and the operator's name. Checking that the requester is the person, or that the request is lawful, is out of scope. |
| TB2 | The eraser to the stores | Delete rights on every registered store and the right to prune LanceDB versions: the most privileged role in the system. |
| TB3 | `data/` to the files beside it | Log keys, the ledger and the ledger key live outside `data/`, so destroying a key or keeping the ledger never depends on the data folder. |
| TB4 | The live system to backups | Nightly archives of `data/`, offline and never edited. They hold nothing from beside `data/`. |
| TB5 | Package and model registries to this repository | retrieval-ci, LanceDB and the embedding model, pulled at install time and pinned. |

## Derived copies

| Copy | How it holds the person | Why deleting the source misses it | Handling |
|---|---|---|---|
| Retired row | A ticket's earlier version, kept with `is_current` false | retrieval-ci keeps retired rows on purpose | Delete by tag covers every `doc_version` |
| Earlier table version | Any LanceDB version committed before the delete | `checkout` reads it back | Compact, then prune every earlier version; a tagged version is reported, never deleted |
| Deleted row in a data file | A delete writes a deletion file; the row stays in the fragment | Invisible to queries, present on disk | Compaction with a zero threshold rewrites the fragment; the verifier reads data files row by row |
| Embedding | A vector of text that named the person | A vector can be inverted back to much of its text | Deleted with its row; the verifier flags any vector that matches no text beside it |
| Shared ticket | A disputed transfer names two customers | Deleting it removes the other customer's record | Redacted and ingested again as the next `doc_version` before any delete |
| Cached answer | A question and a snippet of a retrieved ticket | Keyed by question, not by person | Tagged with every customer its question or chunks name; deleted by tag |
| Log line | A question and a snippet, in an append-only file | No row to delete | Crypto-shredded: the person's key is removed |
| Eval question | A question about the person | A file outside the index | Deleted by tag |
| SQLite free page | A deleted row's bytes left in the file | SQLite may reuse pages without clearing them | VACUUM after every erasure; the verifier scans the raw bytes |
| Backup | A full copy of `data/` from before the erasure | Offline and immutable | Ledger replay on every restore; archives age out after 30 days |
| Verifier probe | The person's identifiers in the verifier's own search | A probe through the ask path would be cached and logged | Probes never use the ask path; the evaluation fingerprints `data/` around every check |

## Threats

| ID | Threat | Boundary | Mitigation | Residual risk |
|---|---|---|---|---|
| T1 | The eraser misses a store nobody registered with it | TB2 | The verifier discovers stores from the folder, not from the eraser's list; the evaluation keeps an unregistered table to prove it | A store outside `data/` is not discovered. |
| T2 | A copy stays readable in an earlier LanceDB version | TB2 | Prune after every erasure; the verifier checks out every version that remains | A tagged version is kept and reported; its owner has to delete the tag. |
| T3 | Redaction deletes or damages the other customer's record | TB2 | Redacted version ingested before the delete; collateral is measured per segment and gated at 0 | A redacted dispute keeps its amount, date and reference, which may still point to the person. Not measured. |
| T4 | An ingest or a cache write puts the person back during the erasure | TB2 | The `erasing` mark is set before any store is touched and checked at write time | A reader that loaded the index before the erasure still answers from memory, without caching. |
| T5 | A restored backup brings the person back | TB4 | The restore command replays the ledger before the data is used | A restore done by hand, without the command, skips the replay. |
| T6 | A stolen ledger lists who asked to be erased | TB3 | Rows hold an HMAC of the subject_id, counts and store names only | A thief with the ledger, its key and a backup's registry can match rows to people. The key is a file with owner-only permissions, not a secret store. |
| T7 | A log key leaks | TB3 | Keys sit outside `data/`, owner-only, never in a backup | A leaked key opens every line about that customer until they are erased. |
| T8 | The verifier writes the person somewhere new | TB2 | Probes read stores read-only and never go through the ask path; the evaluation fails a check that changes any file | Probe strings are in memory during a check. |
| T9 | The verifier calls a namesake's record the person's, or the reverse | TB2 | A shared name counts only when the same document settles whose it is; otherwise it is possible and the erasure stays incomplete | Fails closed: some erasures need a person to review possible matches. |
| T10 | Text redacted in place leaves its embedding behind | TB2 | The verifier embeds the strings beside every vector and flags a vector that matches none | A vector of another width than the pinned model's is not checked. |
| T11 | A dependency or model update changes tagging or the vector check | TB5 | retrieval-ci pinned by commit, LanceDB and the model pinned by version | An upgrade needs the evaluation rerun before it is trusted. |
| T12 | Old blocks survive on disk after a file is rewritten | Below TB2 | None in software. VACUUM, compaction and key removal rewrite files, but SSDs and file system snapshots can keep the old blocks | Stated as a limit. |

## What it cannot do

- Find a mention that shares no identifier with the person, such as "my brother" or a job title and a village.
- Erase copies outside the system: mail already sent, exports someone downloaded, git history if records were ever committed.
- Prune a LanceDB version someone has tagged. It reports the tag instead.
- Verify that the requester is the person, or decide whether a request is lawful. This is architecture, not legal advice.
