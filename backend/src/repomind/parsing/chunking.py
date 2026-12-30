"""Cut source code into chunks that follow its structure.

Chunks consist of whole lines and never overlap, so their line numbers can be cited as they
are. Together they contain every line, except blank lines at the edge of a chunk and leftovers
without a letter or digit, such as the closing bracket of a class whose methods were cut out.
"""

from bisect import bisect_right
from collections import defaultdict
from itertools import accumulate

from tree_sitter import Node

from repomind.core.models import Chunk, SymbolKind
from repomind.parsing.symbols import Definition, last_line

# Ollama gives nomic-embed-text a window of 2048 tokens by default. Code usually needs
# one token for two to four characters, so this leaves a margin.
MAX_CHUNK_CHARS = 2000

_CALLABLE = {SymbolKind.FUNCTION, SymbolKind.METHOD}


def build_chunks(
    text: str, root: Node, definitions: list[Definition], max_chars: int = MAX_CHUNK_CHARS
) -> list[Chunk]:
    return _Chunker(text, root, definitions, max_chars).run()


class _Chunker:
    """All line numbers start at 1 and all ranges include both ends."""

    def __init__(
        self, text: str, root: Node, definitions: list[Definition], max_chars: int
    ) -> None:
        # Not splitlines(): it also splits at characters that editors do not count as lines.
        self._lines = text.split("\n")
        self._offsets = [0, *accumulate(len(line) + 1 for line in self._lines)]
        self._definitions = definitions
        self._max_chars = max_chars
        self._chunks: list[Chunk] = []
        self._children: defaultdict[int | None, list[int]] = defaultdict(list)
        for index, definition in enumerate(definitions):
            self._children[definition.parent].append(index)
        # Lines that belong to the line below them: comments and decorators.
        self._attached: set[int] = set()
        # For each line that starts a syntax node, how deeply that node is nested.
        self._depths: dict[int, int] = {}
        self._read_layout(root)

    def run(self) -> list[Chunk]:
        pending: list[tuple[int, int, int | None]] = [(1, len(self._lines), None)]
        while pending:
            start, end, owner = pending.pop()
            if owner is not None and (start == end or self._fits(start, end)):
                self._add_code(start, end, owner)
                continue
            is_callable = owner is not None and self._definitions[owner].symbol.kind in _CALLABLE
            position = start
            for child in self._children[owner]:
                child_start = max(self._block_start(child), position)
                child_end = min(self._definitions[child].symbol.end_line, end)
                if child_start > child_end:  # shares its line with the previous definition
                    continue
                # Small helpers are easier to understand inside their function.
                if is_callable and self._fits(child_start, child_end):
                    continue
                self._add_code(position, child_start - 1, owner)
                pending.append((child_start, child_end, child))
                position = child_end + 1
            self._add_code(position, end, owner)
        # A stable sort keeps the pieces of one very long line in order.
        return sorted(self._chunks, key=lambda chunk: chunk.start_line)

    def _read_layout(self, root: Node) -> None:
        pending = [(root, 0)]
        while pending:
            node, depth = pending.pop()
            line = node.start_point.row + 1
            if node.is_named and self._starts_line(node):
                self._depths[line] = min(depth, self._depths.get(line, depth))
                if node.type in {"comment", "decorator"}:
                    self._attached.update(range(line, last_line(node) + 1))
            pending.extend((child, depth + 1) for child in node.children)

    def _starts_line(self, node: Node) -> bool:
        line = self._lines[node.start_point.row]
        # Columns count bytes, but indentation is ASCII in nearly all code.
        return node.start_point.column == len(line) - len(line.lstrip())

    def _block_start(self, index: int) -> int:
        """The first line of a definition, including comments directly above it."""
        line = self._definitions[index].symbol.start_line
        while line - 1 in self._attached:
            line -= 1
        return line

    def _size(self, start: int, end: int) -> int:
        return self._offsets[end] - self._offsets[start - 1] - 1

    def _fits(self, start: int, end: int) -> bool:
        return self._size(start, end) <= self._max_chars

    def _add_code(self, start: int, end: int, owner: int | None) -> None:
        """Add lines that belong to one owner, split at statements if there are too many."""
        while True:
            while start <= end and not self._lines[start - 1].strip():
                start += 1
            while start <= end and not self._lines[end - 1].strip():
                end -= 1
            if start > end:
                return
            if self._fits(start, end):
                content = "\n".join(self._lines[start - 1 : end])
                if _has_text(content):
                    self._add_chunk(content, start, end, owner)
                return
            if not self._fits(start, start):
                line = self._lines[start - 1]
                # Checked for the whole line, so that no piece of it can go missing.
                if not _has_text(line):
                    line = ""
                for offset in range(0, len(line), self._max_chars):
                    self._add_chunk(line[offset : offset + self._max_chars], start, start, owner)
                start += 1
                continue
            split = self._find_split(start)
            self._add_code(start, split - 1, owner)
            start = split

    def _find_split(self, start: int) -> int:
        """Return the line that should begin the next chunk.

        The best place is the least nested statement. Splits in the second half of the
        available space are preferred, so that chunks do not become needlessly small.
        """
        limit = self._offsets[start - 1] + self._max_chars + 1
        latest = bisect_right(self._offsets, limit)
        candidates = [
            line
            for line in range(start + 1, latest + 1)
            if line in self._depths and line - 1 not in self._attached
        ]
        large = [line for line in candidates if self._size(start, line - 1) * 2 >= self._max_chars]
        if not candidates:
            return latest
        return min(large or candidates, key=lambda line: (self._depths[line], -line))

    def _add_chunk(self, content: str, start: int, end: int, owner: int | None) -> None:
        symbol = None if owner is None else self._definitions[owner].symbol.qualified_name
        self._chunks.append(Chunk(content, start, end, symbol))


def _has_text(content: str) -> bool:
    return any(character.isalnum() for character in content)
