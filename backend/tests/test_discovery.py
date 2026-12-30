import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from helpers import link_folder, write
from repomind.core.models import Language, SkipReason
from repomind.ingestion import discovery
from repomind.ingestion.discovery import Discovery, discover

LIMIT = 1000


def paths(result: Discovery) -> list[str]:
    return [file.path for file in result.files]


def reasons(result: Discovery) -> dict[str, SkipReason]:
    return {item.path: item.reason for item in result.skipped}


def test_finds_supported_files_with_metadata(tmp_path: Path) -> None:
    write(tmp_path, {"b.TSX": "x", "pkg/ünï.py": "é = 1\r\n", "a.mjs": "", "readme.md": "hi"})
    result = discover(tmp_path, LIMIT)
    assert [(file.path, file.language) for file in result.files] == [
        ("a.mjs", Language.JAVASCRIPT),
        ("b.TSX", Language.TYPESCRIPT),
        ("pkg/ünï.py", Language.PYTHON),
    ]
    content = "é = 1\r\n".encode()
    assert result.files[2].size_bytes == len(content)
    assert result.files[2].content_hash == hashlib.sha256(content).hexdigest()
    assert reasons(result) == {"readme.md": SkipReason.UNSUPPORTED_TYPE}


def test_reports_unusable_content(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "exact.py": b"#" * LIMIT,
            "large.py": b"#" * (LIMIT + 1),
            "binary.py": b"a\0b",
            "latin1.py": "é".encode("latin-1"),
        },
    )
    result = discover(tmp_path, LIMIT)
    assert paths(result) == ["exact.py"]
    assert reasons(result) == {
        "large.py": SkipReason.TOO_LARGE,
        "binary.py": SkipReason.BINARY,
        "latin1.py": SkipReason.NOT_UTF8,
    }


def test_excluded_folders_are_reported_once(tmp_path: Path) -> None:
    write(tmp_path, {"node_modules/a/i.js": "", "src/node_modules/b.js": "", "build/real.py": ""})
    result = discover(tmp_path, LIMIT)
    assert paths(result) == ["build/real.py"]
    assert reasons(result) == {
        "node_modules": SkipReason.EXCLUDED_DIRECTORY,
        "src/node_modules": SkipReason.EXCLUDED_DIRECTORY,
    }


GITIGNORE_FILES: dict[str, str | bytes] = {
    ".gitignore": "/root_only.py\n*.gen.py\nout/\n!keep.gen.py\n",
    "root_only.py": "",
    "a.gen.py": "",
    "keep.gen.py": "",
    "out/inside.py": "",
    "sub/.gitignore": "!b.gen.py\nlocal.py\n",
    "sub/root_only.py": "",
    "sub/b.gen.py": "",
    "sub/c.gen.py": "",
    "sub/local.py": "",
    "local.py": "",
}


def test_nested_gitignore_rules(tmp_path: Path) -> None:
    write(tmp_path, GITIGNORE_FILES)
    result = discover(tmp_path, LIMIT)
    assert paths(result) == ["keep.gen.py", "local.py", "sub/b.gen.py", "sub/root_only.py"]
    assert reasons(result)["out"] is SkipReason.IGNORED


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed")
def test_gitignore_rules_agree_with_git(tmp_path: Path) -> None:
    write(tmp_path, GITIGNORE_FILES)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True)  # noqa: S603
    listed = subprocess.run(  # noqa: S603
        [git, "-C", str(tmp_path), "ls-files", "--others", "--exclude-standard", "*.py"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert paths(discover(tmp_path, LIMIT)) == sorted(listed)


def test_invalid_gitignore_rule_is_reported_and_others_apply(tmp_path: Path) -> None:
    write(tmp_path, {".gitignore": "!\nsecret.py\n", "secret.py": "", "a.py": ""})
    result = discover(tmp_path, LIMIT)
    assert paths(result) == ["a.py"]
    invalid = [item for item in result.skipped if item.reason is SkipReason.INVALID_IGNORE_RULE]
    assert [item.detail for item in invalid] == ["Ignored invalid rules on lines: 1"]


def test_links_are_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    write(root, {"a.py": ""})
    write(tmp_path / "outside", {"secret.py": ""})
    link_folder(tmp_path / "outside", root / "outside")
    link_folder(root, root / "loop")
    result = discover(root, LIMIT)
    assert paths(result) == ["a.py"]
    assert reasons(result) == {"loop": SkipReason.LINK, "outside": SkipReason.LINK}


def test_unreadable_file_does_not_stop_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path, {"a.py": "", "locked.py": ""})
    read = discovery._read

    def deny(path: Path, limit: int) -> bytes:
        if path.name == "locked.py":
            raise PermissionError(13, "Permission denied")
        return read(path, limit)

    monkeypatch.setattr(discovery, "_read", deny)
    result = discover(tmp_path, LIMIT)
    assert paths(result) == ["a.py"]
    assert result.skipped[0].reason is SkipReason.UNREADABLE
    assert result.skipped[0].detail == "Permission denied"


def test_missing_root_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        discover(tmp_path / "missing", LIMIT)
