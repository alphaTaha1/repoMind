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
    """What one import changed, compared with the previous import."""

    repository: Repository
    added: int
    modified: int
    removed: int
    unchanged: int
    skipped: dict[SkipReason, int]
