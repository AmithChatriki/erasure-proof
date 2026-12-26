# Spike: removing a person from LanceDB

Run on 12 December 2026 with lancedb 0.42.1 and retrieval-ci at `a599b64`, using retrieval-ci's own chunk schema. Script: `spikes/lancedb_deletion.py`. The table has four chunks: one naming only the erased person, one shared ticket naming them and a retained customer, one naming only the retained customer, and one naming nobody.

## Results

| Question | Result |
| --- | --- |
| Does `delete("array_has_any(subject_ids, [...])")` work on the list column? | Yes. It removed the 2 chunks tagged to the erased person, including the shared one, and left the other 2. |
| After the delete, is the person still on disk? | Yes. Their text is still in the data file, and `checkout` of the version before the delete returns both rows. |
| Does `optimize(cleanup_older_than=timedelta(0))` remove that? | Yes. Only the newest version is left, the text is gone from every file, and checking out the old version fails. |
| What does a tagged earlier version do? | `optimize` raises nothing. It keeps the tagged version and its data files without saying so: the text stays on disk and `checkout` of that version still returns both rows. |
| Can a byte scan of the data files see a person's text? | At 4 rows, yes. At 5,000 rows, no: the text is stored compressed, so a scan for the person's name finds nothing even though the row is there. |

## What this changes in the plan

1. **Tags are checked, not caught.** The plan expected cleanup to fail on a tagged version. It does not, so the eraser lists `table.tags` before pruning and closes the request `incomplete`, naming the tag, if any tagged version is older than the delete.
2. **No byte scan of LanceDB files.** A scan that finds nothing proves nothing at the project's table size, so the verifier does not use it as evidence. It proves absence by reading every version that `list_versions` still returns, and by checking that only the newest version remains after pruning. The byte scan stays for SQLite files, which store text as written.
3. **Shared tickets need the redacted version first.** The delete removes the shared chunk outright, so the retained customer loses it unless the redacted ticket is ingested as a new version before the delete runs. That is the order the plan already uses; the spike shows it is needed.
4. **Pruning needs the freeze to cover readers.** lancedb warns that a zero retention window breaks any reader still on an older version. During the prune step the ask path is paused, not only blocked from writing.

Update, 26 December 2026: the verifier now reads every Lance data file through the Lance file reader (`pylance`), which returns every row the file holds, deleted or not. That covers what the byte scan was meant to catch, without depending on how the text is stored.
