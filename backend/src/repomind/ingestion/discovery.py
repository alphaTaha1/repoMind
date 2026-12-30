"""Find supported source files in a folder and explain everything that is left out."""

import hashlib
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from pathspec import GitIgnoreSpec

from repomind.core.models import Language, SkippedPath, SkipReason, SourceFile

LANGUAGES = {
    ".py": Language.PYTHON,
    ".pyi": Language.PYTHON,
    ".js": Language.JAVASCRIPT,
    ".jsx": Language.JAVASCRIPT,
    ".mjs": Language.JAVASCRIPT,
    ".cjs": Language.JAVASCRIPT,
    ".ts": Language.TYPESCRIPT,
    ".tsx": Language.TYPESCRIPT,
    ".mts": Language.TYPESCRIPT,
    ".cts": Language.TYPESCRIPT,
}

# Never source code, even in projects without a .gitignore. Ambiguous names such as
# "build" are left to .gitignore because some projects keep real code there.
EXCLUDED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".next",
    }
)


@dataclass(slots=True)
class Discovery:
    files: list[SourceFile] = field(default_factory=list)
    skipped: list[SkippedPath] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _IgnoreFile:
    folder: str  # "" for the root, otherwise "some/folder/"
    spec: GitIgnoreSpec


FileHandler = Callable[[SourceFile, bytes], None]


def discover(root: Path, max_file_bytes: int, on_file: FileHandler | None = None) -> Discovery:
    """Walk ``root``. Raises ``OSError`` only if ``root`` itself cannot be listed.

    ``on_file`` receives the exact bytes that were hashed, so a file that is edited during
    the import cannot end up with a hash and a content that disagree.
    """
    result = Discovery()
    pending: list[tuple[str, tuple[_IgnoreFile, ...]]] = [("", ())]
    while pending:
        folder, ignore_files = pending.pop()
        try:
            with os.scandir(root / folder) as iterator:
                entries = list(iterator)
        except OSError as exc:
            if folder == "":
                raise
            result.skipped.append(_unreadable(folder.rstrip("/"), exc))
            continue

        if any(entry.name == ".gitignore" for entry in entries):
            ignore_files = (*ignore_files, *_load_ignore_file(root, folder, result))

        for entry in entries:
            path = folder + entry.name
            try:
                path.encode("utf-8")
            except UnicodeEncodeError:
                shown = path.encode("utf-8", "backslashreplace").decode("utf-8")
                detail = "The name is not valid Unicode"
                result.skipped.append(SkippedPath(shown, SkipReason.UNREADABLE, detail))
                continue
            try:
                outcome = _visit(entry, path, ignore_files, max_file_bytes, on_file)
            except OSError as exc:
                outcome = _unreadable(path, exc)
            if outcome is None:
                pending.append((path + "/", ignore_files))
            elif isinstance(outcome, SourceFile):
                result.files.append(outcome)
            else:
                result.skipped.append(outcome)

    result.files.sort(key=lambda file: file.path)
    result.skipped.sort(key=lambda skipped: skipped.path)
    return result


def _visit(
    entry: os.DirEntry[str],
    path: str,
    ignore_files: tuple[_IgnoreFile, ...],
    max_file_bytes: int,
    on_file: FileHandler | None,
) -> SourceFile | SkippedPath | None:
    """Classify one entry. ``None`` means a folder that should be walked."""
    # Links can form cycles or lead outside the repository.
    if entry.is_symlink() or entry.is_junction():
        return SkippedPath(path, SkipReason.LINK)
    is_folder = entry.is_dir(follow_symlinks=False)
    if is_folder and entry.name in EXCLUDED_DIRECTORIES:
        return SkippedPath(path, SkipReason.EXCLUDED_DIRECTORY)
    if _is_ignored(path, is_folder, ignore_files):
        return SkippedPath(path, SkipReason.IGNORED)
    if is_folder:
        return None

    language = LANGUAGES.get(PurePosixPath(path).suffix.lower())
    if language is None or not entry.is_file(follow_symlinks=False):
        return SkippedPath(path, SkipReason.UNSUPPORTED_TYPE)

    # Reading one byte past the limit also catches files that grow during the walk.
    content = _read(Path(entry.path), max_file_bytes + 1)
    if len(content) > max_file_bytes:
        return SkippedPath(path, SkipReason.TOO_LARGE, f"Larger than {max_file_bytes} bytes")
    if b"\0" in content:
        return SkippedPath(path, SkipReason.BINARY)
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        return SkippedPath(path, SkipReason.NOT_UTF8, f"Invalid byte at offset {exc.start}")
    file = SourceFile(path, language, len(content), hashlib.sha256(content).hexdigest())
    if on_file is not None:
        on_file(file, content)
    return file


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as file:
        return file.read(limit)


def _unreadable(path: str, error: OSError) -> SkippedPath:
    return SkippedPath(path, SkipReason.UNREADABLE, error.strerror or type(error).__name__)


def _load_ignore_file(root: Path, folder: str, result: Discovery) -> Iterator[_IgnoreFile]:
    path = f"{folder}.gitignore"
    try:
        text = (root / path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        result.skipped.append(_unreadable(path, exc))
        return

    valid: list[str] = []
    invalid: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        try:
            GitIgnoreSpec.from_lines([line])
        except ValueError:
            invalid.append(str(number))
        else:
            valid.append(line)
    if invalid:
        detail = f"Ignored invalid rules on lines: {', '.join(invalid)}"
        result.skipped.append(SkippedPath(path, SkipReason.INVALID_IGNORE_RULE, detail))
    yield _IgnoreFile(folder, GitIgnoreSpec.from_lines(valid))


def _is_ignored(path: str, is_folder: bool, ignore_files: tuple[_IgnoreFile, ...]) -> bool:
    """Apply Git's precedence: the deepest .gitignore with a matching rule decides."""
    for ignore_file in reversed(ignore_files):
        relative = path[len(ignore_file.folder) :] + ("/" if is_folder else "")
        include = ignore_file.spec.check_file(relative).include
        if include is not None:
            return include
    return False
