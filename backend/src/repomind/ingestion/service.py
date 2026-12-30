"""Import a local folder and record what changed since the previous import."""

import logging
from pathlib import Path
from threading import Lock

from repomind.core.models import ImportReport, ParsedFile, SkipReason, SourceFile
from repomind.ingestion.discovery import discover
from repomind.parsing.parser import PARSER_VERSION, parse_file
from repomind.storage.repositories import RepositoryStore

logger = logging.getLogger(__name__)


class InvalidRepositoryPathError(Exception):
    """The given path cannot be imported. The message is safe to show to the user."""


class ImportService:
    def __init__(self, store: RepositoryStore, max_file_bytes: int) -> None:
        self._store = store
        self._max_file_bytes = max_file_bytes
        # One import at a time, so a slow, older scan cannot overwrite a newer one.
        self._lock = Lock()

    def import_repository(self, path: str) -> ImportReport:
        root = _resolve_root(path)
        with self._lock:
            stored = self._store.get_file_states(root)
            parsed: dict[str, ParsedFile] = {}

            def parse_if_changed(file: SourceFile, content: bytes) -> None:
                if stored.get(file.path) != (file.content_hash, PARSER_VERSION):
                    parsed[file.path] = parse_file(file.path, content)

            try:
                discovery = discover(root, self._max_file_bytes, parse_if_changed)
            except OSError as exc:
                raise InvalidRepositoryPathError(
                    f"The folder cannot be read: {exc.strerror or type(exc).__name__}"
                ) from exc
            report = self._store.save_import(
                root, discovery.files, discovery.skipped, parsed, PARSER_VERSION
            )

        for skipped in discovery.skipped:
            if skipped.reason in (SkipReason.UNREADABLE, SkipReason.INVALID_IGNORE_RULE):
                logger.warning("%s: %s (%s)", skipped.reason, skipped.path, skipped.detail)
        return report


def _resolve_root(path: str) -> Path:
    try:
        candidate = Path(path)
        if not candidate.is_absolute():
            raise InvalidRepositoryPathError("The path must be absolute")
        root = candidate.resolve(strict=True)
        str(root).encode("utf-8")
    except FileNotFoundError as exc:
        raise InvalidRepositoryPathError("The folder does not exist") from exc
    except (OSError, ValueError) as exc:
        raise InvalidRepositoryPathError("The path is not valid or cannot be read") from exc
    if not root.is_dir():
        raise InvalidRepositoryPathError("The path is not a folder")
    if root == Path(root.anchor):
        raise InvalidRepositoryPathError("Choose a project folder, not a whole drive")
    return root
