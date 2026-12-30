import sqlite3
from pathlib import Path

import pytest

from repomind.core.models import (
    Chunk,
    ImportReport,
    Language,
    ParsedFile,
    SkippedPath,
    SkipReason,
    SourceFile,
    Symbol,
    SymbolKind,
)
from repomind.storage.database import MIGRATIONS, Database, DatabaseVersionError
from repomind.storage.repositories import RepositoryStore


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "new" / "test.sqlite3")
    database.migrate()
    return database


def source(path: str, content_hash: str = "1") -> SourceFile:
    return SourceFile(path, Language.PYTHON, 1, content_hash)


def parsed_file(name: str = "f") -> ParsedFile:
    return ParsedFile(
        [Symbol(name, name, SymbolKind.FUNCTION, 1, 1)], [Chunk(f"def {name}", 1, 1, name)], None
    )


def save(
    store: RepositoryStore,
    root: Path,
    files: list[SourceFile],
    skipped: list[SkippedPath],
    version: int = 1,
    name: str = "f",
) -> ImportReport:
    parsed = {file.path: parsed_file(name) for file in files}
    return store.save_import(root, files, skipped, parsed, version)


def stored_hashes(store: RepositoryStore, repository_id: int) -> dict[str, str]:
    return {file.path: file.content_hash for file in store.list_files(repository_id, 10, 0)}


def test_migrating_twice_keeps_data(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    save(store, tmp_path, [source("a.py")], [])
    database.migrate()
    assert len(store.list_repositories()) == 1


def test_refuses_a_newer_schema(database: Database) -> None:
    with database.connect() as connection:
        connection.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(DatabaseVersionError):
        database.migrate()


def test_failed_import_changes_nothing(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    repository = save(store, tmp_path, [source("a.py")], []).repository
    broken = SkippedPath("x", SkipReason.IGNORED, detail=object())  # type: ignore[arg-type]
    with pytest.raises(sqlite3.Error):
        save(store, tmp_path, [source("a.py", "2"), source("b.py")], [broken])
    assert stored_hashes(store, repository.id) == {"a.py": "1"}


def test_unreadable_paths_are_not_removed(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    files = [source("a.py"), source("dir/b.py"), source("dir2/c.py")]
    save(store, tmp_path, files, [])
    unreadable = [SkippedPath(path, SkipReason.UNREADABLE) for path in ("a.py", "dir")]
    report = save(store, tmp_path, [], unreadable)
    assert report.removed == 1
    assert list(stored_hashes(store, report.repository.id)) == ["a.py", "dir/b.py"]


def test_new_parser_version_replaces_symbols_and_chunks(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    save(store, tmp_path, [source("a.py")], [], name="old")
    report = save(store, tmp_path, [source("a.py")], [], version=2, name="new")
    assert (report.unchanged, report.parsed) == (1, 1)
    outline = store.get_outline(report.repository.id, "a.py")
    assert outline is not None
    assert [symbol.name for symbol in outline.symbols] == ["new"]
    assert [chunk.symbol for chunk in outline.chunks] == ["new"]


def test_removing_a_file_removes_its_symbols_and_chunks(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    save(store, tmp_path, [source("a.py")], [])
    save(store, tmp_path, [], [])
    with database.connect() as connection:
        for table in ("symbols", "chunks"):
            query = f"SELECT count(*) FROM {table}"  # noqa: S608
            assert connection.execute(query).fetchone()[0] == 0


def test_upgrade_from_phase_2_keeps_files_and_marks_them_unparsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(tmp_path / "old.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr("repomind.storage.database.MIGRATIONS", MIGRATIONS[:1])
        database.migrate()
    with database.connect() as connection:
        connection.execute("INSERT INTO repositories VALUES (1, 'r', ?, '', '')", (str(tmp_path),))
        connection.execute("INSERT INTO files VALUES (1, 1, 'a.py', 'python', 1, 'hash')")
    database.migrate()
    assert RepositoryStore(database).get_file_states(tmp_path) == {"a.py": ("hash", 0)}


def test_upgrade_from_phase_3_asks_for_a_new_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(tmp_path / "old.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr("repomind.storage.database.MIGRATIONS", MIGRATIONS[:2])
        database.migrate()
    with database.connect() as connection:
        connection.execute("INSERT INTO repositories VALUES (1, 'r', ?, '', '')", (str(tmp_path),))
        connection.execute("INSERT INTO files VALUES (1, 1, 'a.py', 'python', 1, '1', 1, NULL)")
        connection.execute("INSERT INTO chunks VALUES (1, 1, 'f', 1, 1, 'def f')")
    database.migrate()
    store = RepositoryStore(database)
    assert store.has_unparsed_files(1)
    save(store, tmp_path, [source("a.py")], [])
    assert not store.has_unparsed_files(1)
    assert len(store.list_chunk_keys(1)) == 1
