"""Store and query imported repositories."""

import hashlib
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from repomind.core.models import (
    Chunk,
    FileOutline,
    ImportedFile,
    ImportReport,
    Language,
    ParsedFile,
    Repository,
    SkippedPath,
    SkipReason,
    SourceFile,
    StoredChunk,
    Symbol,
    SymbolKind,
)
from repomind.storage.database import Database

_IDENTIFIER = re.compile(r"[^\W\d]\w*")
_CAMEL_CASE_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


class RepositoryStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    def get_file_states(self, root: Path) -> dict[str, tuple[str, int]]:
        """Map each stored path to its content hash and the parser version that read it."""
        with self._database.connect() as connection:
            rows = connection.execute(
                """
                SELECT path, content_hash, parser_version FROM files
                JOIN repositories ON repositories.id = repository_id WHERE root_path = ?
                """,
                (str(root),),
            ).fetchall()
        return {row["path"]: (row["content_hash"], row["parser_version"]) for row in rows}

    def save_import(
        self,
        root: Path,
        files: Sequence[SourceFile],
        skipped: Sequence[SkippedPath],
        parsed: Mapping[str, ParsedFile],
        parser_version: int,
    ) -> ImportReport:
        """Replace the stored state of ``root`` in one transaction and report the changes.

        ``parsed`` must contain every file that is new, changed or from an older parser.
        """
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

            stored: dict[str, tuple[str, int]] = {
                row["path"]: (row["content_hash"], row["parser_version"])
                for row in connection.execute(
                    "SELECT path, content_hash, parser_version FROM files WHERE repository_id = ?",
                    (repository.id,),
                )
            }
            found = {file.path for file in files}
            added = [file for file in files if file.path not in stored]
            modified = [
                file
                for file in files
                if file.path in stored and stored[file.path][0] != file.content_hash
            ]
            outdated = [
                file
                for file in files
                if stored.get(file.path) != (file.content_hash, parser_version)
            ]
            # A file that cannot be read right now has not been deleted.
            unreadable = {item.path for item in skipped if item.reason is SkipReason.UNREADABLE}
            missing = stored.keys() - found
            removed = [path for path in missing if not _is_covered(path, unreadable)]

            for file in outdated:
                _save_file(connection, repository.id, file, parsed[file.path], parser_version)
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
            with_errors: int = connection.execute(
                """
                SELECT count(*) FROM files
                WHERE repository_id = ? AND syntax_error_line IS NOT NULL
                """,
                (repository.id,),
            ).fetchone()[0]

        return ImportReport(
            repository=repository,
            added=len(added),
            modified=len(modified),
            removed=len(removed),
            unchanged=len(files) - len(added) - len(modified),
            parsed=len(outdated),
            files_with_syntax_errors=with_errors,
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

    def list_files(self, repository_id: int, limit: int, offset: int) -> list[ImportedFile]:
        with self._database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM files WHERE repository_id = ? ORDER BY path LIMIT ? OFFSET ?",
                (repository_id, limit, offset),
            ).fetchall()
        return [_imported_file(row) for row in rows]

    def get_outline(self, repository_id: int, path: str) -> FileOutline | None:
        with self._database.connect() as connection:
            file = connection.execute(
                "SELECT * FROM files WHERE repository_id = ? AND path = ?", (repository_id, path)
            ).fetchone()
            if file is None:
                return None
            symbols = connection.execute(
                "SELECT * FROM symbols WHERE file_id = ? ORDER BY id", (file["id"],)
            ).fetchall()
            chunks = connection.execute(
                "SELECT * FROM chunks WHERE file_id = ? ORDER BY id", (file["id"],)
            ).fetchall()
        return FileOutline(
            file=_imported_file(file),
            symbols=[
                Symbol(
                    row["name"],
                    row["qualified_name"],
                    SymbolKind(row["kind"]),
                    row["start_line"],
                    row["end_line"],
                )
                for row in symbols
            ],
            chunks=[
                Chunk(row["content"], row["start_line"], row["end_line"], row["symbol"])
                for row in chunks
            ],
        )

    def has_unparsed_files(self, repository_id: int) -> bool:
        """Whether an upgrade discarded parsed data that only a new import can restore."""
        with self._database.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM files WHERE repository_id = ? AND parser_version = 0 LIMIT 1",
                (repository_id,),
            ).fetchone()
        return row is not None

    def list_chunk_keys(self, repository_id: int) -> list[str]:
        with self._database.connect() as connection:
            rows = connection.execute(
                """
                SELECT key FROM chunks JOIN files ON files.id = file_id
                WHERE repository_id = ? ORDER BY chunks.id
                """,
                (repository_id,),
            ).fetchall()
        return [row["key"] for row in rows]

    def get_chunks(self, keys: Sequence[str]) -> list[StoredChunk]:
        """Return the chunks that still exist, in the order of ``keys``."""
        marks = ", ".join("?" * len(keys))
        query = f"""
            SELECT key, path, symbol, start_line, end_line, content
            FROM chunks WHERE key IN ({marks})
        """  # noqa: S608 - only question marks are inserted
        with self._database.connect() as connection:
            rows = connection.execute(query, tuple(keys)).fetchall()
        chunks = {row["key"]: StoredChunk(**dict(row)) for row in rows}
        return [chunks[key] for key in keys if key in chunks]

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


def _save_file(
    connection: sqlite3.Connection,
    repository_id: int,
    file: SourceFile,
    parsed: ParsedFile,
    parser_version: int,
) -> None:
    file_id: int = connection.execute(
        """
        INSERT INTO files (
            repository_id, path, language, size_bytes, content_hash,
            parser_version, syntax_error_line
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (repository_id, path) DO UPDATE SET
            language = excluded.language,
            size_bytes = excluded.size_bytes,
            content_hash = excluded.content_hash,
            parser_version = excluded.parser_version,
            syntax_error_line = excluded.syntax_error_line
        RETURNING id
        """,
        (
            repository_id,
            file.path,
            file.language,
            file.size_bytes,
            file.content_hash,
            parser_version,
            parsed.syntax_error_line,
        ),
    ).fetchone()[0]
    connection.execute("DELETE FROM symbols WHERE file_id = ?", (file_id,))
    connection.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
    connection.executemany(
        """
        INSERT INTO symbols (file_id, name, qualified_name, kind, start_line, end_line)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (file_id, item.name, item.qualified_name, item.kind, item.start_line, item.end_line)
            for item in parsed.symbols
        ],
    )
    connection.executemany(
        """
        INSERT INTO chunks (file_id, key, path, symbol, start_line, end_line, content, words)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                file_id,
                key,
                file.path,
                chunk.symbol,
                chunk.start_line,
                chunk.end_line,
                chunk.content,
                _split_words(f"{file.path} {chunk.symbol or ''} {chunk.content}"),
            )
            for key, chunk in _with_keys(repository_id, file.path, parsed.chunks)
        ],
    )


def _with_keys(repository_id: int, path: str, chunks: Sequence[Chunk]) -> list[tuple[str, Chunk]]:
    """Derive each key from what the chunk says, not from where it is in the file.

    A chunk that only moves keeps its key, and so its vector. Vectors left over from another
    database can never be mistaken for different code.
    """
    result = []
    seen: Counter[tuple[str | None, str]] = Counter()
    for chunk in chunks:
        identity = (chunk.symbol, chunk.content)
        parts = (str(repository_id), path, chunk.symbol or "", str(seen[identity]), chunk.content)
        seen[identity] += 1
        # Only the last part can contain a NUL character, so the parts cannot be confused.
        result.append((hashlib.sha256("\0".join(parts).encode()).hexdigest(), chunk))
    return result


def _split_words(text: str) -> str:
    """List the parts of camel case names, so that "user name" finds ``getUserName``."""
    words: dict[str, None] = {}
    for identifier in set(_IDENTIFIER.findall(text)):
        parts = _CAMEL_CASE_PART.findall(identifier)
        if len(parts) > 1:
            words.update(dict.fromkeys(part.lower() for part in parts))
    return " ".join(sorted(words))


def _imported_file(row: sqlite3.Row) -> ImportedFile:
    return ImportedFile(
        row["path"],
        Language(row["language"]),
        row["size_bytes"],
        row["content_hash"],
        row["syntax_error_line"],
    )


def _repository(row: sqlite3.Row) -> Repository:
    return Repository(**dict(row))


def _is_covered(path: str, unreadable: set[str]) -> bool:
    """Whether ``path`` or one of its parent folders could not be read."""
    parts = path.split("/")
    return any("/".join(parts[:end]) in unreadable for end in range(1, len(parts) + 1))
