"""Explicit, verified imports into an empty SQLite namespace."""

from pathlib import Path

import pyarrow as pa

from dcam.store import ALL_TABLES, DeltaStore


def migrate_to_sqlite(target, source_root, source_catalog="local",
                      source_namespace=None, source_branch="main"):
    """Read a source without modifying it; publish all destination rows atomically.

    Stop source writers first: file-based backends do not provide a transaction
    spanning all their files. Existing destination records are never overwritten.
    """
    if target.catalog_backend != "sqlite":
        raise ValueError("Migration destination must use --catalog sqlite")
    if source_catalog not in ("local", "delta", "branch"):
        raise ValueError("Migration supports local, delta, and branch sources")
    root = Path(source_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Source storage root does not exist: {root}")
    source = DeltaStore(
        namespace=source_namespace or target.namespace, catalog_backend=source_catalog,
        branch=source_branch, storage_root=str(root))
    snapshots = {}
    for name, schema in ALL_TABLES.items():
        if not source.catalog.table_exists(source.namespace, name):
            continue
        table = source._read_table(name)
        if table is None:
            if source_catalog in ("delta", "branch"):
                # These readers return None for initialized empty directories.
                # Parquet/JSON readers also use None for corruption, so those
                # sources must fail rather than silently importing an empty table.
                table = pa.Table.from_pylist([], schema=schema)
            else:
                raise ValueError(f"Cannot read source table: {name}")
        unknown = set(table.column_names) - set(schema.names)
        if unknown:
            raise ValueError(f"Unsupported source columns in {name}: {sorted(unknown)}")
        if name == "memories":
            table = source._memories_to_table(source._decode_memories(table))
        else:
            table = pa.Table.from_pylist(table.to_pylist(), schema=schema)
        snapshots[name] = table
    if not snapshots:
        raise ValueError("No DCAM tables found at the source root")
    with target.catalog.transaction():
        existing = target.catalog.connection.execute(
            "SELECT name FROM _dcam_catalog WHERE namespace=?", (target.namespace,)).fetchall()
        for row in existing:
            table = target._read_table(row["name"])
            if table is not None and table.num_rows:
                raise ValueError(
                    "Destination namespace is not empty; use a new root or namespace")
        for name, table in snapshots.items():
            target._write_table(name, table)
            stored = target._read_table(name)
            if stored is None or not stored.equals(table):
                raise RuntimeError(f"Migration verification failed for table: {name}")
    return {
        "source": {"root": str(root), "catalog": source_catalog, "namespace": source.namespace},
        "destination": {"root": str(target.storage_root), "catalog": "sqlite",
                        "namespace": target.namespace},
        "tables": {name: table.num_rows for name, table in snapshots.items()},
        "verified": True,
    }
