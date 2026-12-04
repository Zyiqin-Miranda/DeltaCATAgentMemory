# SQLite backend

SQLite is an opt-in local backend:

```bash
dcam --catalog sqlite --root .dcam memory add \
  "Use canonical provider names" --name provider-contract --scope example
dcam --catalog sqlite --root .dcam memory index provider --scope example --limit 5 --json
dcam --catalog sqlite --root .dcam serve
```

The database is `<storage-root>/dcam.sqlite3`. Existing root discovery and
namespaces work as before. Python's SQLite build must be 3.24 or newer and include FTS5; no separate
database server or new Python dependency is required. PyArrow remains a DCAM
dependency for compatibility with its other storage and code-indexing APIs.

All DCAM tables are supported. The memory path uses indexed name/handle lookup,
scope/topic filters, persistent FTS5 search, and individual row upserts.
Memory content, revisions, supersession aliases, and the search index commit
in one transaction. New IDs are allocated transactionally across processes.
Other tables retain the existing Arrow table interface; append operations append
SQL rows, while APIs that replace a table still replace that namespace's rows.

Search preserves OR matching for query terms, exact-alias priority, scope/type
filters, and discovery through superseded names/keywords. FTS5 BM25 scores and
ties can differ from the Python BM25 backend. `--search-backend substring`
continues to support case-insensitive substring matching. Discovery results
remain bounded and omit full content/history.

## Import an existing store

Stop agents and other writers using the source during the import. Local and
delta files do not provide a transaction covering all source tables.

```bash
# Copy the current project's local JSON/Parquet tables into SQLite at the same root.
dcam --catalog sqlite --root .dcam storage migrate \
  --from-root .dcam --from-catalog local --json

# Or use a separate destination; this also works for the historical ~/.dcam store.
dcam --catalog sqlite --root /path/to/new-store storage migrate \
  --from-root ~/.dcam --from-catalog local --json
```

Sources can be `local` (project JSON/Parquet or global Parquet), `delta`, or
`branch`. Use `--from-namespace` and `--from-branch` to select non-default
source values; the destination namespace is the global `--namespace` option.
The full optional DeltaCAT service backend is not an import source in this
version.

The importer preserves stable handles, colliding legacy integer IDs, timestamps,
evidence metadata, revision history, and supersession. It copies every recognized
table, verifies the imported rows, and commits the destination data atomically.
Unreadable local source tables and unsupported fields fail the import. Any
nonempty destination namespace is rejected; retry a failed import into the same
empty destination, or choose a new root/namespace.

Source files stay unchanged. Migration does not select SQLite automatically:
continue using `--catalog sqlite` in CLI/MCP configurations. There is no automatic
synchronization between the local, SQLite, delta, and branch backends. In
particular, existing committable project JSON files are not updated by SQLite
writes. Keep the `local` workflow for records that must remain JSON-primary.

## Concurrency and durability

Transactions use SQLite's default rollback journal, a 15-second busy timeout,
and `BEGIN IMMEDIATE` for writes. Multiple processes on the same host can use
the database; concurrent writers serialize. Memory revisions retain all committed
versions. There is no network listener.

WAL is not enabled automatically. In particular, the Python SQLite 3.51.0 runtime
used during development predates the upstream WAL-reset corruption fix. Use a
patched SQLite runtime before considering WAL. A shared WAL file across hosts
is not supported.

Use SQLite's backup API for a live database, or stop writers before copying it.
Database files and journal/WAL sidecars are excluded from Git. No automatic
table-level time travel, distributed synchronization, or Git merge of database
files is provided; memory revision history remains available through
`dcam memory history`.
