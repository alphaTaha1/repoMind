"""Data types shared by ingestion, storage and the API."""

from dataclasses import dataclass
from enum import StrEnum


class Language(StrEnum):
    PYTHON = "python"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"


class SkipReason(StrEnum):
    EXCLUDED_DIRECTORY = "excluded_directory"
    IGNORED = "ignored"
    LINK = "link"
    UNSUPPORTED_TYPE = "unsupported_type"
    TOO_LARGE = "too_large"
    BINARY = "binary"
    NOT_UTF8 = "not_utf8"
    UNREADABLE = "unreadable"
    INVALID_IGNORE_RULE = "invalid_ignore_rule"


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A supported file. ``path`` is relative to the repository and uses ``/``."""

    path: str
    language: Language
    size_bytes: int
    content_hash: str


class SymbolKind(StrEnum):
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    INTERFACE = "interface"
    ENUM = "enum"
    TYPE = "type"
    NAMESPACE = "namespace"


@dataclass(frozen=True, slots=True)
class Symbol:
    """A named definition. Lines start at 1, include both ends and cover decorators."""

    name: str
    qualified_name: str
    kind: SymbolKind
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Chunk:
    """A piece of source code. ``content`` is exactly the text of the given lines.

    The one exception is a single line above the size limit, which becomes several
    chunks with the same line number. ``symbol`` is the qualified name of the innermost
    definition that owns the chunk, or ``None`` for code at the top of a file.
    """

    content: str
    start_line: int
    end_line: int
    symbol: str | None


@dataclass(frozen=True, slots=True)
class ParsedFile:
    symbols: list[Symbol]
    chunks: list[Chunk]
    syntax_error_line: int | None


@dataclass(frozen=True, slots=True)
class ImportedFile:
    """A stored file. ``syntax_error_line`` is the first line the parser did not understand."""

    path: str
    language: Language
    size_bytes: int
    content_hash: str
    syntax_error_line: int | None


@dataclass(frozen=True, slots=True)
class FileOutline:
    file: ImportedFile
    symbols: list[Symbol]
    chunks: list[Chunk]


@dataclass(frozen=True, slots=True)
class StoredChunk:
    """A chunk with its place in the repository. ``key`` also identifies its vector."""

    key: str
    path: str
    symbol: str | None
    start_line: int
    end_line: int
    content: str


class IndexState(StrEnum):
    RUNNING = "running"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class IndexFailure:
    """A chunk that could not be embedded."""

    path: str
    start_line: int
    error: str


@dataclass(frozen=True, slots=True)
class IndexStatus:
    state: IndexState
    total_chunks: int
    indexed_chunks: int
    failures: list[IndexFailure]
    error: str | None


@dataclass(frozen=True, slots=True)
class SkippedPath:
    """A file or folder that was not imported. A folder stands for everything inside it."""

    path: str
    reason: SkipReason
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class Repository:
    id: int
    name: str
    root_path: str
    created_at: str
    last_imported_at: str


@dataclass(frozen=True, slots=True)
class ImportReport:
    """What one import changed, compared with the previous import.

    ``parsed`` can exceed ``added + modified`` after an upgrade of the parser.
    ``files_with_syntax_errors`` counts all current files, not only changed ones.
    """

    repository: Repository
    added: int
    modified: int
    removed: int
    unchanged: int
    parsed: int
    files_with_syntax_errors: int
    skipped: dict[SkipReason, int]
