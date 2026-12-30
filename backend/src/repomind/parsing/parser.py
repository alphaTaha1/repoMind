"""Entry point of the parsing package: source bytes in, symbols and chunks out."""

from functools import lru_cache
from pathlib import PurePosixPath

import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from repomind.core.models import ParsedFile
from repomind.parsing.chunking import MAX_CHUNK_CHARS, build_chunks
from repomind.parsing.symbols import extract_definitions

# Increase this whenever symbols or chunks change for the same source code.
# The next import then parses every file again, even if its content did not change.
PARSER_VERSION = 1


@lru_cache
def _grammar(suffix: str) -> Language:
    if suffix in {".py", ".pyi"}:
        return Language(tree_sitter_python.language())
    if suffix in {".js", ".jsx", ".mjs", ".cjs"}:
        return Language(tree_sitter_javascript.language())
    if suffix in {".ts", ".mts", ".cts"}:
        return Language(tree_sitter_typescript.language_typescript())
    if suffix == ".tsx":
        return Language(tree_sitter_typescript.language_tsx())
    raise ValueError(f"No grammar for {suffix!r} files")


def parse_file(path: str, content: bytes, max_chunk_chars: int = MAX_CHUNK_CHARS) -> ParsedFile:
    """Parse UTF-8 ``content``. Code with syntax errors still yields what can be recognised."""
    # Windows line endings are normalised. This does not change any line number.
    text = content.decode("utf-8-sig").replace("\r\n", "\n")
    root = Parser(_grammar(PurePosixPath(path).suffix.lower())).parse(text.encode()).root_node
    definitions = extract_definitions(root)
    return ParsedFile(
        symbols=[definition.symbol for definition in definitions],
        chunks=build_chunks(text, root, definitions, max_chunk_chars),
        syntax_error_line=_first_error_line(root),
    )


def _first_error_line(root: Node) -> int | None:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.is_error or node.is_missing:
            return node.start_point.row + 1
        pending.extend(child for child in reversed(node.children) if child.has_error)
    return None
