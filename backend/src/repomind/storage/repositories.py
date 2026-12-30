"""Store and query imported repositories."""

import sqlite3
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from repomind.core.models import (
    ImportReport,
    Language,
    Repository,
    SkippedPath,
    SkipReason,
    SourceFile,
)
from repomind.storage.database import Database


class RepositoryStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    def save_import(
        self, root: Path, files: Sequence[SourceFile], skipped: Sequence[SkippedPath]
    ) -> ImportReport:
        """Replace the stored state of ``root`` in one transaction and report the changes."""
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self._database.transaction() as connection:
            row = connection.execute(
                """
                INSERT INTO repositories (name, root_path, created_at, last_imported_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (root_path) DO UPDATE SET last_imported_at = excluded.last_imported_at
                RETURNING *
                """,
                (root.name, str(root), now, now),
            ).fetchone()
            repository = _repository(row)

            stored: dict[str, str] = {
                row["path"]: row["content_hash"]
                for row in connection.execute(
                    "SELECT path, content_hash FROM files WHERE repository_id = ?",
                    (repository.id,),
                )
            }
            found = {file.path for file in files}
            added = [file for file in files if file.path not in stored]
            modified = [
                file
                for file in files
                if file.path in stored and stored[file.path] != file.content_hash
            ]
            # A file that cannot be read right now has not been deleted.
            unreadable = {item.path for item in skipped if item.reason is SkipReason.UNREADABLE}
            missing = stored.keys() - found
            removed = [path for path in missing if not _is_covered(path, unreadable)]

            connection.executemany(
                """
                INSERT INTO files (repository_id, path, language, size_bytes, content_hash)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (repository_id, path) DO UPDATE SET
                    language = excluded.language,
                    size_bytes = excluded.size_bytes,
                    content_hash = excluded.content_hash
                """,
                [
                    (repository.id, file.path, file.language, file.size_bytes, file.content_hash)
                    for file in (*added, *modified)
                ],
            )
            connection.executemany(
                "DELETE FROM files WHERE repository_id = ? AND path = ?",
                [(repository.id, path) for path in removed],
            )
            connection.execute(
                "DELETE FROM skipped_paths WHERE repository_id = ?", (repository.id,)
            )
            connection.executemany(
                """
                INSERT INTO skipped_paths (repository_id, path, reason, detail)
                VALUES (?, ?, ?, ?)
                """,
                [(repository.id, item.path, item.reason, item.detail) for item in skipped],
            )

        return ImportReport(
            repository=repository,
            added=len(added),
            modified=len(modified),
            removed=len(removed),
            unchanged=len(files) - len(added) - len(modified),
            skipped=dict(Counter(item.reason for item in skipped)),
        )

    def list_repositories(self) -> list[Repository]:
        with self._database.connect() as connection:
            rows = connection.execute("SELECT * FROM repositories ORDER BY name, id").fetchall()
        return [_repository(row) for row in rows]

    def get_repository(self, repository_id: int) -> Repository | None:
        with self._database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM repositories WHERE id = ?", (repository_id,)
            ).fetchone()
        return None if row is None else _repository(row)

    def list_files(self, repository_id: int, limit: int, offset: int) -> list[SourceFile]:
        with self._database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM files WHERE repository_id = ? ORDER BY path LIMIT ? OFFSET ?",
                (repository_id, limit, offset),
            ).fetchall()
        return [
            SourceFile(
                row["path"], Language(row["language"]), row["size_bytes"], row["content_hash"]
            )
            for row in rows
        ]

    def list_skipped(self, repository_id: int, limit: int, offset: int) -> list[SkippedPath]:
        with self._database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM skipped_paths WHERE repository_id = ?
                ORDER BY path, id LIMIT ? OFFSET ?
                """,
                (repository_id, limit, offset),
            ).fetchall()
        return [SkippedPath(row["path"], SkipReason(row["reason"]), row["detail"]) for row in rows]


def _repository(row: sqlite3.Row) -> Repository:
    return Repository(**dict(row))


def _is_covered(path: str, unreadable: set[str]) -> bool:
    """Whether ``path`` or one of its parent folders could not be read."""
    parts = path.split("/")
    return any("/".join(parts[:end]) in unreadable for end in range(1, len(parts) + 1))
