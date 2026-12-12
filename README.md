# erasure-proof

Deletes one person from every store of a RAG stack (the vector index and its old versions, the response cache, request logs, eval sets and backups), then tries to recover them from each store and reports what it finds. The stack is [retrieval-ci](https://github.com/AmithChatriki/retrieval-ci), and every person is synthetic.

There are no results yet. The first end-to-end evaluation run is step 8 of the build order.

## Where it stands

- retrieval-ci now tags each chunk with a `subject_ids` list, so a chunk from a ticket that names two customers can be erased for either.
- A spike on lancedb 0.42.1 settled how deletion behaves on disk: [docs/spike-lancedb.md](docs/spike-lancedb.md).

## How to run the spike

```
pip install -e .
python spikes/lancedb_deletion.py
```
