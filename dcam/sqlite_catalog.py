"""SQLite storage with transactional row writes and persistent memory search.

The Arrow table interface keeps existing DCAM features usable. Memory operations
also have a row-oriented path so recall, discovery and revisions need not load
or replace the entire memory table.
"""

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pyarrow as pa


def _quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def _sql_table(name):
    return _quote("dcam_" + name)


class SQLiteCatalog:
    """One local database per storage root; namespaces remain isolated."""

    def __init__(self, root):
        if sqlite3.sqlite_version_info < (3, 24, 0):
            raise RuntimeError("The SQLite backend requires SQLite 3.24 or newer with FTS5")
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "dcam.sqlite3"
        self._lock = threading.RLock()
        self._savepoint = 0
        self.connection = sqlite3.connect(
            str(self.path), timeout=15, isolation_level=None, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("dcam_lower", 1, lambda v: (v or "").lower(),
                                        deterministic=True)
        self.connection.create_function(
            "dcam_alias", 2,
            lambda aliases, query: int(query.strip().casefold() in
                                      [v.casefold() for v in json.loads(aliases)]),
            deterministic=True)
        self.connection.create_function(
            "dcam_epoch", 1, lambda v: datetime.fromisoformat(v).timestamp() if v else 0,
            deterministic=True)
        try:
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError(f"Unsupported DCAM SQLite schema version: {version}")
            if version == 1:
                self.connection.execute("SELECT 1 FROM _dcam_catalog LIMIT 1")
                self.connection.execute("SELECT 1 FROM _dcam_sequences LIMIT 1")
                return
            # Use rollback journaling, including on runtimes affected by the
            # SQLite WAL-reset bug. Never change a live database's journal mode.
            with self.transaction():
                self.connection.execute(
                    "CREATE TABLE IF NOT EXISTS _dcam_catalog "
                    "(namespace TEXT, name TEXT, schema BLOB NOT NULL, "
                    "PRIMARY KEY(namespace, name))")
                self.connection.execute(
                    "CREATE TABLE IF NOT EXISTS _dcam_sequences "
                    "(namespace TEXT, name TEXT, value INTEGER NOT NULL, "
                    "PRIMARY KEY(namespace, name))")
                self.connection.execute("PRAGMA user_version=1")
        except BaseException:
            self.connection.close()
            raise

    def close(self):
        with self._lock:
            self.connection.close()

    @contextmanager
    def transaction(self):
        """Serialize writers across processes, with nested rollback support."""
        with self._lock:
            nested = self.connection.in_transaction
            self._savepoint += 1
            point = f"dcam_{self._savepoint}"
            self.connection.execute(f"SAVEPOINT {point}" if nested else "BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                if nested:
                    self.connection.execute(f"ROLLBACK TO {point}")
                    self.connection.execute(f"RELEASE {point}")
                else:
                    self.connection.rollback()
                raise
            else:
                try:
                    if nested:
                        self.connection.execute(f"RELEASE {point}")
                    else:
                        self.connection.commit()
                except BaseException:
                    if not nested:
                        self.connection.rollback()
                    raise

    def ensure_namespace(self, namespace):
        # Namespace membership is recorded together with each table definition.
        pass

    def _schema(self, namespace, name):
        row = self.connection.execute(
            "SELECT schema FROM _dcam_catalog WHERE namespace=? AND name=?",
            (namespace, name)).fetchone()
        return pa.ipc.read_schema(pa.BufferReader(row[0])) if row else None

    def table_exists(self, namespace, table_name):
        with self._lock:
            return self._schema(namespace, table_name) is not None

    def create_table(self, namespace, table_name, schema):
        with self.transaction():
            existing = self._schema(namespace, table_name)
            if existing is not None and existing.equals(schema):
                return
            table = _sql_table(table_name)
            self.connection.execute(
                f"CREATE TABLE IF NOT EXISTS {table} "
                "(_rowid INTEGER PRIMARY KEY, _namespace TEXT NOT NULL)")
            columns = {r["name"] for r in self.connection.execute(f"PRAGMA table_info({table})")}
            for field in schema:
                if field.name not in columns:
                    sql_type = "INTEGER" if (pa.types.is_integer(field.type) or
                                              pa.types.is_boolean(field.type)) else "TEXT"
                    self.connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN {_quote(field.name)} {sql_type}")
            self.connection.execute(
                "INSERT INTO _dcam_catalog VALUES (?, ?, ?) "
                "ON CONFLICT(namespace, name) DO UPDATE SET schema=excluded.schema",
                (namespace, table_name, schema.serialize().to_pybytes()))
            for column in ("id", "session_id", "source_session_id", "name", "chunk_id"):
                if column in schema.names:
                    self.connection.execute(
                        f"CREATE INDEX IF NOT EXISTS {_quote('idx_' + table_name + '_' + column)} "
                        f"ON {table} (_namespace, {_quote(column)})")
            if table_name == "memories":
                self._create_memory_indexes(columns)

    def _create_memory_indexes(self, old_columns):
        if "_aliases" not in old_columns:
            self.connection.execute(
                "ALTER TABLE dcam_memories ADD COLUMN _aliases TEXT NOT NULL DEFAULT '[]'")
        for name, columns in (
                ("uid", "_namespace, memory_uid"),
                ("scope", "_namespace, type, active, scope, topic"),
                ("replacement", "_namespace, supersedes_uid, active"),
                ("updated", "_namespace, type, active, dcam_epoch(updated_at) DESC")):
            unique = "UNIQUE " if name == "uid" else ""
            self.connection.execute(
                f"CREATE {unique}INDEX IF NOT EXISTS idx_memories_{name} "
                f"ON dcam_memories ({columns})")
        try:
            self.connection.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS _dcam_memory_fts USING fts5("
                "search_text, tokenize=\"unicode61 remove_diacritics 0 tokenchars '_'\")")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("The SQLite backend requires a Python SQLite build with FTS5") from exc

    @staticmethod
    def _encode(value, field):
        if value is None:
            return None
        if pa.types.is_list(field.type):
            return json.dumps(value, ensure_ascii=False)
        return value

    def _arrow(self, namespace, name, rows):
        schema = self._schema(namespace, name)
        if schema is None:
            return None
        records = []
        for row in rows:
            record = {}
            for field in schema:
                value = row[field.name]
                if value is not None:
                    if pa.types.is_list(field.type):
                        value = json.loads(value)
                    elif pa.types.is_boolean(field.type):
                        value = bool(value)
                record[field.name] = value
            records.append(record)
        return pa.Table.from_pylist(records, schema=schema)

    def read_table(self, namespace, table_name):
        with self._lock:
            if not self.table_exists(namespace, table_name):
                return None
            rows = self.connection.execute(
                f"SELECT * FROM {_sql_table(table_name)} WHERE _namespace=? ORDER BY _rowid",
                (namespace,)).fetchall()
            return self._arrow(namespace, table_name, rows)

    def write_table(self, namespace, table_name, table, append=False):
        with self.transaction():
            self.create_table(namespace, table_name, table.schema)
            if not append:
                self._delete_rows(namespace, table_name)
            self._insert(namespace, table_name, table)
            if table_name == "memories":
                self._refresh_search(namespace)

    def _insert(self, namespace, name, table, upsert=False):
        fields = list(table.schema)
        columns = ", ".join(["_namespace"] + [_quote(f.name) for f in fields])
        placeholders = ", ".join("?" for _ in range(len(fields) + 1))
        suffix = ""
        if upsert:
            assignments = ", ".join(
                f"{_quote(f.name)}=excluded.{_quote(f.name)}" for f in fields)
            suffix = f" ON CONFLICT(_namespace, memory_uid) DO UPDATE SET {assignments}"
        self.connection.executemany(
            f"INSERT INTO {_sql_table(name)} ({columns}) VALUES ({placeholders}){suffix}",
            [(namespace, *(self._encode(record.get(f.name), f) for f in fields))
             for record in table.to_pylist()])

    def _delete_rows(self, namespace, name):
        if name == "memories":
            self.connection.execute(
                "DELETE FROM _dcam_memory_fts WHERE rowid IN "
                "(SELECT _rowid FROM dcam_memories WHERE _namespace=?)", (namespace,))
        self.connection.execute(
            f"DELETE FROM {_sql_table(name)} WHERE _namespace=?", (namespace,))

    def truncate_table(self, namespace, table_name, schema):
        self.write_table(namespace, table_name, pa.Table.from_pylist([], schema=schema))

    def next_id(self, namespace, name):
        column = "chunk_id" if name == "compact_chunks" else "id"
        with self.transaction():
            maximum = 0
            if self.table_exists(namespace, name):
                maximum = self.connection.execute(
                    f"SELECT COALESCE(MAX({_quote(column)}), 0) FROM {_sql_table(name)} "
                    "WHERE _namespace=?", (namespace,)).fetchone()[0]
            row = self.connection.execute(
                "SELECT value FROM _dcam_sequences WHERE namespace=? AND name=?",
                (namespace, name)).fetchone()
            value = max(maximum, row[0] if row else 0) + 1
            self.connection.execute(
                "INSERT INTO _dcam_sequences VALUES (?, ?, ?) "
                "ON CONFLICT(namespace, name) DO UPDATE SET value=excluded.value",
                (namespace, name, value))
            return value

    def upsert_memory(self, namespace, table):
        with self.transaction():
            self.create_table(namespace, "memories", table.schema)
            self._insert(namespace, "memories", table, upsert=True)
            self._refresh_search(namespace, table.column("memory_uid").to_pylist())

    def _refresh_search(self, namespace, changed=None):
        if changed is None:
            rows = self.connection.execute(
                "SELECT memory_uid FROM dcam_memories WHERE _namespace=?", (namespace,))
            changed = [r[0] for r in rows]
        # A changed predecessor can change the aliases of its descendants.
        pending, affected = list(changed), set()
        while pending:
            uid = pending.pop()
            if uid in affected:
                continue
            affected.add(uid)
            pending.extend(r[0] for r in self.connection.execute(
                "SELECT memory_uid FROM dcam_memories "
                "WHERE _namespace=? AND supersedes_uid=?", (namespace, uid)))
        for uid in affected:
            row = self.connection.execute(
                "SELECT * FROM dcam_memories WHERE _namespace=? AND memory_uid=?",
                (namespace, uid)).fetchone()
            if row is None:
                continue
            aliases, seen, cursor = [], set(), row
            while cursor is not None and cursor["memory_uid"] not in seen:
                seen.add(cursor["memory_uid"])
                aliases.extend(json.loads(cursor["keywords"] or "[]"))
                if cursor["name"]:
                    aliases.append(cursor["name"])
                cursor = self.connection.execute(
                    "SELECT name, keywords, memory_uid, supersedes_uid FROM dcam_memories "
                    "WHERE _namespace=? AND memory_uid=?",
                    (namespace, cursor["supersedes_uid"])).fetchone()
            aliases = list(dict.fromkeys(aliases))
            text = "\n".join(str(v) for v in (
                row["name"], row["topic"], row["category"], row["scope"],
                " ".join(aliases), row["source"], row["content"]) if v)
            self.connection.execute(
                "UPDATE dcam_memories SET _aliases=? WHERE _rowid=?",
                (json.dumps(aliases), row["_rowid"]))
            self.connection.execute(
                "DELETE FROM _dcam_memory_fts WHERE rowid=?", (row["_rowid"],))
            self.connection.execute(
                "INSERT INTO _dcam_memory_fts(rowid, search_text) VALUES (?, ?)",
                (row["_rowid"], text))

    def memory_rows(self, namespace, where="1", parameters=(), order="_rowid", limit=None):
        with self._lock:
            if not self.table_exists(namespace, "memories"):
                return None
            sql = f"SELECT * FROM dcam_memories WHERE _namespace=? AND ({where}) ORDER BY {order}"
            values = (namespace, *parameters)
            if limit is not None:
                sql += " LIMIT ?"
                values += (limit,)
            return self._arrow(namespace, "memories", self.connection.execute(sql, values))

    def recall_rows(self, namespace, reference):
        reference = str(reference)
        for where, values in (("active=1 AND name=?", (reference,)),
                              ("memory_uid=?", (reference,))):
            rows = self.memory_rows(namespace, where, values)
            if rows is not None and rows.num_rows:
                return rows
        if reference.isdigit():
            return self.memory_rows(namespace, "id=?", (int(reference),))
        return None

    def edit_context(self, namespace, name, supersedes):
        """Only same-name records and a proposed predecessor's ancestor chain."""
        rows = self.memory_rows(namespace, "active=1 AND name=?", (name,))
        if supersedes is None:
            return rows
        previous = self.recall_rows(namespace, supersedes)
        if previous is None or previous.num_rows != 1:
            return rows
        result = [] if rows is None else rows.to_pylist()
        seen = {r["memory_uid"] for r in result}
        cursor = previous.to_pylist()[0]
        while cursor and cursor["memory_uid"] not in seen:
            seen.add(cursor["memory_uid"])
            result.append(cursor)
            parent = self.memory_rows(
                namespace, "memory_uid=?", (cursor["supersedes_uid"],))
            cursor = parent.to_pylist()[0] if parent is not None and parent.num_rows else None
        return pa.Table.from_pylist(result, schema=self._schema(namespace, "memories"))

    def related_rows(self, namespace, memories):
        """Small presentation context for ambiguity and replacement warnings."""
        records = {m.memory_uid: m for m in memories}
        tables = []
        for memory in records.values():
            table = self.memory_rows(
                namespace, "id=? OR (active=1 AND supersedes_uid=?)",
                (memory.id, memory.memory_uid))
            if table is not None:
                tables.append(table)
        return pa.concat_tables(tables) if tables else None

    def list_memories(self, namespace, limit, topic=None, scope=None, session_id=None,
                      include_history=False):
        conditions, values = ["active=1"], []
        if session_id is None:
            conditions.append("type='project'")
        else:
            conditions.append("source_session_id=?")
            values.append(session_id)
        for column, value in (("topic", topic), ("scope", scope)):
            if value is not None:
                conditions.append(f"{column}=?")
                values.append(value)
        if not include_history:
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM dcam_memories newer WHERE "
                "newer._namespace=dcam_memories._namespace AND newer.active=1 "
                "AND newer.supersedes_uid=dcam_memories.memory_uid)")
        return self.memory_rows(namespace, " AND ".join(conditions), tuple(values),
                                "dcam_epoch(updated_at) DESC, _rowid", limit)

    def search_memories(self, namespace, query, limit, backend="bm25", topic=None,
                        category=None, scope=None, project_only=False, include_history=False):
        with self._lock:
            if not self.table_exists(namespace, "memories"):
                return None
            conditions, values = ["m._namespace=?", "m.active=1"], [namespace]
            if project_only:
                conditions.append("m.type='project'")
            for column, value in (("topic", topic), ("category", category), ("scope", scope)):
                if value is not None:
                    conditions.append(f"m.{column}=?")
                    values.append(value)
            if not include_history:
                conditions.append(
                    "NOT EXISTS (SELECT 1 FROM dcam_memories newer WHERE "
                    "newer._namespace=m._namespace AND newer.active=1 "
                    "AND newer.supersedes_uid=m.memory_uid)")
            if backend == "substring":
                conditions.append("instr(dcam_lower(f.search_text), ?)>0")
                values.append(query.lower())
                ranking = "m._rowid"
            else:
                terms = re.findall(r"\w{2,}", query.lower())
                if not terms:
                    return None
                conditions.append("_dcam_memory_fts MATCH ?")
                values.append(" OR ".join('"' + term.replace('"', '""') + '"' for term in terms))
                ranking = "bm25(_dcam_memory_fts), m._rowid"
            values.extend((query, limit))
            rows = self.connection.execute(
                "SELECT m.* FROM dcam_memories m JOIN _dcam_memory_fts f ON f.rowid=m._rowid "
                f"WHERE {' AND '.join(conditions)} "
                f"ORDER BY dcam_alias(m._aliases, ?) DESC, {ranking} LIMIT ?", values)
            return self._arrow(namespace, "memories", rows)
