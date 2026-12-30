import sqlite3
from pathlib import Path

import pytest

from repomind.core.models import Language, SkippedPath, SkipReason, SourceFile
from repomind.storage.database import MIGRATIONS, Database, DatabaseVersionError
from repomind.storage.repositories import RepositoryStore


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "new" / "test.sqlite3")
    database.migrate()
    return database


def source(path: str, content_hash: str = "1") -> SourceFile:
    return SourceFile(path, Language.PYTHON, 1, content_hash)


def test_migrating_twice_keeps_data(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    store.save_import(tmp_path, [source("a.py")], [])
    database.migrate()
    assert len(store.list_repositories()) == 1


def test_refuses_a_newer_schema(database: Database) -> None:
    with database.connect() as connection:
        connection.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(DatabaseVersionError):
        database.migrate()


def test_failed_import_changes_nothing(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    repository = store.save_import(tmp_path, [source("a.py")], []).repository
    broken = SkippedPath("x", SkipReason.IGNORED, detail=object())  # type: ignore[arg-type]
    with pytest.raises(sqlite3.Error):
        store.save_import(tmp_path, [source("a.py", "2"), source("b.py")], [broken])
    assert store.list_files(repository.id, 10, 0) == [source("a.py")]


def test_unreadable_paths_are_not_removed(database: Database, tmp_path: Path) -> None:
    store = RepositoryStore(database)
    files = [source("a.py"), source("dir/b.py"), source("dir2/c.py")]
    store.save_import(tmp_path, files, [])
    unreadable = [SkippedPath(path, SkipReason.UNREADABLE) for path in ("a.py", "dir")]
    report = store.save_import(tmp_path, [], unreadable)
    assert report.removed == 1
    kept = store.list_files(report.repository.id, 10, 0)
    assert [file.path for file in kept] == ["a.py", "dir/b.py"]
