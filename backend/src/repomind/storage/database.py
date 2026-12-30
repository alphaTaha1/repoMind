"""SQLite connections and schema migrations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Append new migrations; never edit one that has been released.
# The position in this tuple is the schema version stored in PRAGMA user_version.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """
        CREATE TABLE repositories (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            root_path TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            last_imported_at TEXT NOT NULL
        ) STRICT
        """,
        """
        CREATE TABLE files (
            id INTEGER PRIMARY KEY,
            repository_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
            path TEXT NOT NULL,
            language TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            UNIQUE (repository_id, path)
        ) STRICT
        """,
        """
        CREATE TABLE skipped_paths (
            id INTEGER PRIMARY KEY,
            repository_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
            path TEXT NOT NULL,
            reason TEXT NOT NULL,
            detail TEXT
        ) STRICT
        """,
        "CREATE INDEX skipped_paths_by_repository ON skipped_paths (repository_id, path)",
    ),
    (
        # Version 0 marks files from before parsing existed; the next import parses them.
        "ALTER TABLE files ADD COLUMN parser_version INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE files ADD COLUMN syntax_error_line INTEGER",
        """
        CREATE TABLE symbols (
            id INTEGER PRIMARY KEY,
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            qualified_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            start_line INTEGER NOT NULL,
            end_line INTEGER NOT NULL
        ) STRICT
        """,
        "CREATE INDEX symbols_by_file ON symbols (file_id)",
        "CREATE INDEX symbols_by_name ON symbols (name)",
        """
        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY,
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            symbol TEXT,
            start_line INTEGER NOT NULL,
            end_line INTEGER NOT NULL,
            content TEXT NOT NULL
        ) STRICT
        """,
        "CREATE INDEX chunks_by_file ON chunks (file_id)",
    ),
    (
        # Chunks can be derived from the source again, so the table is replaced and
        # version 0 makes the next import parse every file.
        "DROP TABLE chunks",
        "UPDATE files SET parser_version = 0",
        """
        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY,
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            key TEXT NOT NULL UNIQUE,
            path TEXT NOT NULL,
            symbol TEXT,
            start_line INTEGER NOT NULL,
            end_line INTEGER NOT NULL,
            content TEXT NOT NULL,
            words TEXT NOT NULL
        ) STRICT
        """,
        "CREATE INDEX chunks_by_file ON chunks (file_id)",
        # The full text index reads its text from the chunks table instead of copying it.
        # Triggers keep both in step within the same transaction.
        """
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            path, symbol, content, words, content = 'chunks', content_rowid = 'id'
        )
        """,
        """
        CREATE TRIGGER chunks_after_insert AFTER INSERT ON chunks BEGIN
            INSERT INTO chunks_fts (rowid, path, symbol, content, words)
            VALUES (new.id, new.path, new.symbol, new.content, new.words);
        END
        """,
        """
        CREATE TRIGGER chunks_after_delete AFTER DELETE ON chunks BEGIN
            INSERT INTO chunks_fts (chunks_fts, rowid, path, symbol, content, words)
            VALUES ('delete', old.id, old.path, old.symbol, old.content, old.words);
        END
        """,
    ),
)


class DatabaseVersionError(Exception):
    """The database was created by a newer version of RepoMind."""


class Database:
    def __init__(self, path: Path) -> None:
        self._path = path

    def migrate(self) -> None:
        """Create the database if needed and bring its schema up to date."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as connection:
            version: int = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise DatabaseVersionError(
                    f"{self._path} has schema version {version}, "
                    f"but this version of RepoMind supports up to {len(MIGRATIONS)}"
                )
            for statements in MIGRATIONS[version:]:
                for statement in statements:
                    connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection for one unit of work and always close it."""
        connection = sqlite3.connect(self._path, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit on success and roll back on any error."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
