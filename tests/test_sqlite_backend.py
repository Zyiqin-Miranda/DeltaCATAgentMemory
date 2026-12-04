"""Storage parity, indexed retrieval, migration safety and concurrent revisions."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pytest

from dcam import cli
from dcam.migration import migrate_to_sqlite
from dcam.models import ChatMessage, ChatSession, Memory, MemoryType, MessageRole
from dcam.store import ALL_TABLES, DeltaStore, MEMORY_SCHEMA


@pytest.fixture
def store(tmp_path):
    result = DeltaStore(storage_root=str(tmp_path / "sqlite"), catalog_backend="sqlite")
    yield result
    result.catalog.close()


def test_all_tables_roundtrip_append_replace_and_namespace_isolation(store):
    store.init_tables()
    for name, schema in ALL_TABLES.items():
        # Use real memory rows below; this probes nullable values and Arrow types
        # in every other table without depending on model constructor defaults.
        if name == "memories":
            continue
        record = {f.name: (7 if pa.types.is_integer(f.type) else "value")
                  for f in schema}
        table = pa.Table.from_pylist([record], schema=schema)
        store._write_table(name, table)
        store._write_table(name, table, append=True)
        assert store._read_table(name).num_rows == 2
        store._write_table(name, table)
        assert store._read_table(name).equals(table)
        store.catalog.truncate_table(store.namespace, name, schema)
        assert store._read_table(name).num_rows == 0
    other = DeltaStore(storage_root=str(store.storage_root), catalog_backend="sqlite",
                       namespace="other")
    try:
        first = store.add_project_memory("private first", name="same", keywords=["providerId"])
        second = other.add_project_memory("private second", name="same", keywords=["providerId"])
        assert first.id == second.id == 1
        assert store.recall_memory("same").content == "private first"
        assert other.recall_memory("same").content == "private second"
        assert other.recall_memory(first.memory_uid) is None
        assert [m.content for m in other.search_memories("providerId")] == ["private second"]
    finally:
        other.catalog.close()


def test_indexed_paths_never_read_or_replace_the_whole_memory_table(store, monkeypatch):
    first = store.add_project_memory("Provider draft", name="draft", keywords=["providerId"])
    store.add_project_memory("Current provider contract", name="current", supersedes=first.memory_uid)

    def forbidden(*args, **kwargs):
        pytest.fail("Indexed memory operation scanned or replaced the memory table")

    monkeypatch.setattr(store, "read_memories", forbidden)
    monkeypatch.setattr(store, "write_memories", forbidden)
    monkeypatch.setattr(store.catalog, "read_table", forbidden)
    assert store.recall_memory("current").name == "current"
    assert store.recall_by_name("draft").memory_uid == first.memory_uid
    assert [m.name for m in store.search_memories("providerId")] == ["current"]
    assert store.memory_index("providerId")[0]["name"] == "current"
    assert store.memory_index(limit=1)[0]["name"] == "current"
    assert "current" in store.get_session_context(query="providerId")
    current = store.revise_memory("current", "Updated provider contract")
    assert current.revision == 2
    assert store.memory_history("current")["history"][0]["content"] == "Current provider contract"
    store.add_memory(Memory(type=MemoryType.SEMANTIC, content="unrelated"))


def test_startup_uses_no_table_scans(store, monkeypatch):
    from dcam.sqlite_catalog import SQLiteCatalog
    store.add_project_memory("existing", name="one")
    monkeypatch.setattr(SQLiteCatalog, "read_table", lambda *a: pytest.fail("Startup scan"))
    reopened = DeltaStore(storage_root=str(store.storage_root), catalog_backend="sqlite")
    try:
        assert reopened.recall_memory("one").content == "existing"
    finally:
        reopened.catalog.close()


@pytest.mark.parametrize("backend", ["bm25", "substring"])
def test_search_filters_alias_refresh_punctuation_and_unicode(tmp_path, backend):
    store = DeltaStore(storage_root=str(tmp_path), catalog_backend="sqlite", search_backend=backend)
    try:
        original = store.add_project_memory(
            "Original", name="old", keywords=["CR-123"], scope="old")
        replacement = store.add_project_memory(
            "Résumé providerId team_sales", name="new", scope="new", topic="andes",
            category="reference", supersedes=original.memory_uid)
        store.add_project_memory("unrelated", name="outsider", scope="other")
        assert [m.name for m in store.search_memories("CR-123", scope="new")] == ["new"]
        assert [m.name for m in store.search_memories(
            "PROVIDERID", topic="andes", category="reference")] == ["new"]
        assert store.search_memories("providerId", scope="other") == []
        assert store.search_memories('" OR *') == []
        assert [m.name for m in store.search_memories("résumé")] == ["new"]
        assert [m.name for m in store.search_memories("team_sales")] == ["new"]
        store.revise_memory("old", keywords=["changed-alias"])
        assert [m.name for m in store.search_memories("changed-alias")] == ["new"]
        assert store.search_memories("CR-123") == []
        assert store.recall_memory(replacement.memory_uid).scope == "new"
    finally:
        store.catalog.close()


def test_sqlite_reads_work_with_query_only_and_do_not_modify_database(store):
    first = store.add_project_memory("old", name="old", keywords=["identifier"])
    store.add_project_memory("new", name="new", supersedes=first.memory_uid)
    before = store.catalog.path.read_bytes()
    store.catalog.connection.execute("PRAGMA query_only=ON")
    assert store.memory_index("identifier")[0]["name"] == "new"
    assert store.recall_memory("new").content == "new"
    assert "new" in store.get_session_context(query="identifier")
    assert store.memory_history("new")["history"] == []
    assert store.catalog.path.read_bytes() == before


def test_failed_fts_update_rolls_back_content_and_history(store, monkeypatch):
    original = store.add_project_memory("initial", name="shared", keywords=["original"])
    refresh = store.catalog._refresh_search

    def fail(*args):
        refresh(*args)
        raise sqlite3.OperationalError("index write failed")

    monkeypatch.setattr(store.catalog, "_refresh_search", fail)
    with pytest.raises(sqlite3.OperationalError, match="index write failed"):
        store.revise_memory("shared", "replacement")
    current = store.recall_memory(original.memory_uid)
    assert current.content == "initial" and current.revision == 1 and current.history == []
    assert store.search_memories("original")[0].memory_uid == original.memory_uid
    assert store.search_memories("replacement") == []


def test_supersession_cycle_rejected_and_full_table_replacement_removes_old_fts(store):
    first = store.add_project_memory("first content", name="first")
    store.add_project_memory("second content", name="second", supersedes=first.memory_uid)
    with pytest.raises(ValueError, match="cycle"):
        store.add_project_memory("cycle", name="first", supersedes="second")
    store.write_memories([first])
    assert store.search_memories("second") == []
    assert store.search_memories("first")[0].memory_uid == first.memory_uid


def test_legacy_duplicate_ids_keep_distinct_stable_handles(store):
    from tests.test_memory_ux import seed_legacy
    seed_legacy(store)
    memories = store.read_memories()
    assert len(memories) == 2 and memories[0].memory_uid != memories[1].memory_uid
    with pytest.raises(ValueError, match="Ambiguous"):
        store.recall_memory("18")
    for memory in memories:
        assert store.recall_memory(memory.memory_uid).name == memory.name
    current = store.add_project_memory("updated", name="first")
    assert current.memory_uid == memories[0].memory_uid
    assert len(store.read_memories()) == 2
    assert store.memory_history("first")["current"]["legacy_id_ambiguous"]


def test_session_context_and_chat_roundtrip(store):
    session = ChatSession(session_id="session-a", title="SQLite session")
    store.write_sessions([session])
    store.append_message(ChatMessage(session_id="session-a", role=MessageRole.USER,
                                    content="hello provider"))
    store.append_message(ChatMessage(session_id="session-b", role=MessageRole.ASSISTANT,
                                    content="another session"))
    store.add_memory(Memory(type=MemoryType.SEMANTIC, content="session-specific",
                            source_session_id="session-a"))
    store.add_project_memory("unrelated project", name="project")
    assert len(store.read_messages("session-a")) == 1
    assert store.read_sessions()[0].title == "SQLite session"
    assert store.search_messages("provider")[0].content == "hello provider"
    context = store.get_session_context("session-a")
    assert "session-specific" in context and "unrelated project" not in context
    assert store.get_session_context() == ""


def test_concurrent_cli_revisions_and_id_allocation(store):
    original = store.add_project_memory("initial", name="shared")
    base = [sys.executable, "-m", "dcam.cli", "--root", str(store.storage_root),
            "--catalog", "sqlite", "memory"]
    env = {**os.environ, "PYTHONPATH": str(Path.cwd())}
    commands = [["update", "shared", "--content", f"revision-{i}"] for i in range(5)]
    commands += [["add", f"new-{i}", "--name", f"name-{i}"] for i in range(5)]
    processes = [subprocess.Popen(base + command, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) for command in commands]
    for process in processes:
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, (stdout, stderr)
    current = store.recall_memory(original.memory_uid)
    assert current.revision == 6
    assert {v["content"] for v in current.history} | {current.content} == {
        "initial", *(f"revision-{i}" for i in range(5))}
    memories = store.read_memories()
    assert len(memories) == len({m.id for m in memories}) == 6


@pytest.mark.parametrize("source_backend", ["local", "project", "delta", "branch"])
def test_migration_preserves_all_tables_and_legacy_identity(tmp_path, source_backend, monkeypatch):
    from dcam.project import init_project
    monkeypatch.setattr("dcam.project.is_project_root",
                        lambda path: source_backend == "project")
    root = tmp_path / "source"
    if source_backend == "project":
        root.mkdir()
        root = init_project(str(root), force=True)
    source = DeltaStore(storage_root=str(root), catalog_backend=(
        "local" if source_backend == "project" else source_backend))
    from tests.test_memory_ux import seed_legacy
    seed_legacy(source)
    first = source.recall_memory("first")
    source.add_project_memory("corrected", name="first", keywords=["providerId"],
                               scope="migration", source="source-code")
    source.init_tables()
    source.append_message(ChatMessage(session_id="session", content="migration chat"))
    source.write_sessions([ChatSession(session_id="session", title="saved session")])
    target = DeltaStore(storage_root=str(tmp_path / "target"), catalog_backend="sqlite")
    source_files = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    try:
        report = migrate_to_sqlite(
            target, root, "local" if source_backend == "project" else source_backend)
        assert report["verified"] and report["tables"]["memories"] == 2
        assert source_files == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
        copied = target.recall_memory(first.memory_uid)
        assert copied.content == "corrected" and copied.revision == 2
        assert copied.history[0]["content"] == "first"
        assert target.memory_index("providerId", scope="migration")[0]["memory_uid"] == first.memory_uid
        assert target.read_messages()[0].content == "migration chat"
        assert target.read_sessions()[0].title == "saved session"
        for name in ALL_TABLES:
            assert target._read_table(name) is not None
    finally:
        target.catalog.close()


def test_migration_refuses_overwrite_and_rolls_back_failed_verification(tmp_path, monkeypatch):
    source = DeltaStore(storage_root=str(tmp_path / "source"))
    source.add_project_memory("source", name="source")
    target = DeltaStore(storage_root=str(tmp_path / "target"), catalog_backend="sqlite")
    try:
        target.add_project_memory("keep", name="keep")
        with pytest.raises(ValueError, match="not empty"):
            migrate_to_sqlite(target, source.storage_root)
        assert target.recall_memory("keep").content == "keep"
        target.catalog.truncate_table(target.namespace, "memories", MEMORY_SCHEMA)
        original = target._read_table
        monkeypatch.setattr(target, "_read_table",
                            lambda name: None if name == "memories" else original(name))
        with pytest.raises(RuntimeError, match="verification failed"):
            migrate_to_sqlite(target, source.storage_root)
        monkeypatch.setattr(target, "_read_table", original)
        assert target.read_memories() == []
        assert target.search_memories("source") == []
    finally:
        target.catalog.close()


def test_migration_rejects_unreadable_source_and_unknown_columns(tmp_path):
    source = DeltaStore(storage_root=str(tmp_path / "source"))
    source.init_tables()
    path = source.storage_root / "tables" / "dcam" / "memories.parquet"
    path.write_bytes(b"corrupted")
    target = DeltaStore(storage_root=str(tmp_path / "target"), catalog_backend="sqlite")
    try:
        with pytest.raises(ValueError, match="Cannot read source table"):
            migrate_to_sqlite(target, source.storage_root)
        assert target.read_memories() == []
        with pytest.raises(ValueError, match="does not exist"):
            migrate_to_sqlite(target, tmp_path / "missing")
        with pytest.raises(ValueError, match="destination"):
            migrate_to_sqlite(source, source.storage_root)
        source._write_table("memories", pa.table({"future_field": ["unsupported"]}))
        with pytest.raises(ValueError, match="Unsupported source columns"):
            migrate_to_sqlite(target, source.storage_root)
    finally:
        target.catalog.close()


def test_newer_database_schema_is_rejected(tmp_path):
    from dcam.sqlite_catalog import SQLiteCatalog
    connection = sqlite3.connect(str(tmp_path / "dcam.sqlite3"))
    connection.execute("PRAGMA user_version=2")
    connection.close()
    with pytest.raises(ValueError, match="Unsupported DCAM SQLite schema version"):
        SQLiteCatalog(tmp_path)


def test_namespace_and_reference_strings_cannot_change_sql_scope(store):
    other = DeltaStore(storage_root=str(store.storage_root), catalog_backend="sqlite",
                       namespace="quoted'namespace")
    try:
        other.add_project_memory("quoted provider", name="x' OR 1=1 --")
        assert other.recall_memory("x' OR 1=1 --").content == "quoted provider"
        assert store.recall_memory("x' OR 1=1 --") is None
        assert store.search_memories("quoted") == []
    finally:
        other.catalog.close()


def test_cli_migration_and_mcp_dispatch(tmp_path, monkeypatch, capsys):
    source = DeltaStore(storage_root=str(tmp_path / "source"))
    memory = source.add_project_memory("Provider contract", name="provider", keywords=["providerId"])
    target_root = tmp_path / "target"
    monkeypatch.setattr(sys, "argv", [
        "dcam", "--catalog", "sqlite", "--root", str(target_root), "storage", "migrate",
        "--from-root", str(source.storage_root), "--json"])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["verified"] and report["tables"]["memories"] == 1
    monkeypatch.setattr(sys, "argv", [
        "dcam", "memory", "recall", memory.memory_uid, "--catalog", "sqlite",
        "--root", str(target_root), "--json"])
    cli.main()
    assert json.loads(capsys.readouterr().out)["memory"]["content"] == "Provider contract"
    from dcam import mcp_server
    server_store = DeltaStore(storage_root=str(target_root), catalog_backend="sqlite")
    monkeypatch.setattr(mcp_server, "_store", server_store)
    try:
        async def dispatch():
            result = await mcp_server.mcp.call_tool(
                "dcam_memory_index", {"query": "providerId", "limit": 1})
            assert memory.memory_uid in str(result)
        asyncio.run(dispatch())
        assert memory.memory_uid in mcp_server.dcam_recall_memory("provider")
    finally:
        server_store.catalog.close()
