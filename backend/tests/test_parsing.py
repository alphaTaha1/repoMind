import ast
from pathlib import Path

import pytest

from repomind.core.models import ParsedFile
from repomind.parsing.parser import parse_file

BACKEND = Path(__file__).resolve().parents[1]
OWN_SOURCES = sorted([*(BACKEND / "src").rglob("*.py"), *(BACKEND / "tests").glob("*.py")])

PYTHON = '''\
"""Module."""
import os

LIMIT = 1


# Explains Greeter.
@decorate
class Greeter(Base):
    """Greets."""

    @property
    async def name(self):
        def inner():
            pass
        return inner


if LIMIT:
    def conditional(): ...
'''

TYPESCRIPT = """\
@Component()
export class View<T> {
  handler = () => {};
  count = 1;

  @Input()
  get value(): T { return this.v; }
}
export const load = async () => {}, other = 2;
interface Shape { area(): number }
enum Color { Red }
type Id = string;
namespace App.Core { export function start() {} }
export abstract class Base { abstract run(): void }
export const Card = React.memo(forwardRef((props) => null));
const api = { get() {}, nested: { post: () => 1 } } as const;
register({ onClick: () => {}, close() {} });
"""

JAVASCRIPT = """\
module.exports = { first() {}, second: function () {} };
exports.third = function () {};
Widget.prototype.draw = () => {};
const Local = class { run() {} };
function* items() {}
export default () => {};
"""


def parse(path: str, text: str, limit: int = 2000) -> ParsedFile:
    return parse_file(path, text.encode("utf-8"), limit)


def outline(parsed: ParsedFile) -> list[tuple[str, str, int, int]]:
    return [(s.kind.value, s.qualified_name, s.start_line, s.end_line) for s in parsed.symbols]


def test_python_symbols() -> None:
    assert outline(parse("a.py", PYTHON)) == [
        ("class", "Greeter", 8, 16),
        ("method", "Greeter.name", 12, 16),
        ("function", "Greeter.name.inner", 14, 15),
        ("function", "conditional", 20, 20),
    ]


@pytest.mark.parametrize("path", ["a.ts", "a.tsx"])
def test_typescript_symbols(path: str) -> None:
    parsed = parse(path, TYPESCRIPT)
    assert parsed.syntax_error_line is None
    assert outline(parsed) == [
        ("class", "View", 1, 8),
        ("method", "View.handler", 3, 3),
        ("method", "View.value", 6, 7),
        ("function", "load", 9, 9),
        ("interface", "Shape", 10, 10),
        ("method", "Shape.area", 10, 10),
        ("enum", "Color", 11, 11),
        ("type", "Id", 12, 12),
        ("namespace", "App.Core", 13, 13),
        ("function", "App.Core.start", 13, 13),
        ("class", "Base", 14, 14),
        ("method", "Base.run", 14, 14),
        ("function", "Card", 15, 15),
        ("method", "api.get", 16, 16),
        ("function", "api.nested.post", 16, 16),
    ]


def test_javascript_symbols() -> None:
    assert outline(parse("a.js", JAVASCRIPT)) == [
        ("method", "first", 1, 1),
        ("function", "second", 1, 1),
        ("function", "third", 2, 2),
        ("function", "Widget.draw", 3, 3),
        ("class", "Local", 4, 4),
        ("method", "Local.run", 4, 4),
        ("function", "items", 5, 5),
        ("function", "default", 6, 6),
    ]


def test_jsx_is_supported() -> None:
    source = "const App = () => <a href='x'>hi</a>;\n"
    for path in ("a.jsx", "a.js", "a.tsx"):
        parsed = parse(path, source)
        assert parsed.syntax_error_line is None
        assert [symbol.name for symbol in parsed.symbols] == ["App"]


def test_syntax_error_is_reported_and_the_rest_is_kept() -> None:
    parsed = parse("a.py", "def good():\n    pass\n\ndef bad(:\n    pass\n")
    assert parsed.syntax_error_line == 4
    assert parsed.symbols[0].name == "good"
    assert "def bad(:" in "\n".join(chunk.content for chunk in parsed.chunks)


@pytest.mark.parametrize("path", OWN_SOURCES, ids=lambda path: path.name)
def test_agrees_with_python_ast(path: Path) -> None:
    expected = []
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            start = min([node.lineno, *(item.lineno for item in node.decorator_list)])
            expected.append((node.name, start, node.end_lineno))
    parsed = parse_file(path.name, path.read_bytes())
    actual = [(symbol.name, symbol.start_line, symbol.end_line) for symbol in parsed.symbols]
    assert sorted(actual) == sorted(expected)


def assert_chunks_match_source(text: str, parsed: ParsedFile, limit: int) -> None:
    """Check the guarantees that citations rely on."""
    lines = text.split("\n")
    covered: set[int] = set()
    split_lines: dict[int, str] = {}
    for chunk in parsed.chunks:
        assert len(chunk.content) <= limit
        numbers = set(range(chunk.start_line, chunk.end_line + 1))
        if len(lines[chunk.start_line - 1]) > limit:
            split_lines[chunk.start_line] = split_lines.get(chunk.start_line, "") + chunk.content
        else:
            assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
            assert not covered & numbers, "chunks overlap"
        covered |= numbers
    for number, line in enumerate(lines, start=1):
        if any(character.isalnum() for character in line):
            assert number in covered, f"line {number} is in no chunk"
    for number, content in split_lines.items():
        assert content == lines[number - 1]


@pytest.mark.parametrize("limit", [40, 200, 2000])
def test_chunks_match_source(limit: int) -> None:
    samples = {"a.py": PYTHON, "a.ts": TYPESCRIPT, "a.js": JAVASCRIPT}
    samples |= {f"{i}.py": path.read_text("utf-8") for i, path in enumerate(OWN_SOURCES)}
    for path, text in samples.items():
        assert_chunks_match_source(text, parse(path, text, limit), limit)


def test_small_class_stays_whole_with_its_comment() -> None:
    parsed = parse("a.py", PYTHON)
    assert [(c.start_line, c.end_line, c.symbol) for c in parsed.chunks] == [
        (1, 4, None),
        (7, 16, "Greeter"),
        (19, 19, None),
        (20, 20, "conditional"),
    ]


def test_large_class_is_split_at_methods() -> None:
    body = "        value = 1\n" * 5
    source = (
        f"class A:\n    x = 1\n\n    def a(self):\n{body}\n    # Note.\n    def b(self):\n{body}"
    )
    parsed = parse("a.py", source, limit=130)
    assert [(c.start_line, c.end_line, c.symbol) for c in parsed.chunks] == [
        (1, 2, "A"),
        (4, 9, "A.a"),
        (11, 17, "A.b"),
    ]


def test_large_function_is_split_between_statements() -> None:
    call = "    call(\n        1,\n        2,\n    )\n"
    parsed = parse("a.py", "def f():\n" + call * 6, limit=100)
    assert len(parsed.chunks) > 1
    assert {chunk.symbol for chunk in parsed.chunks} == {"f"}
    assert all(chunk.content.startswith("    call(") for chunk in parsed.chunks[1:])


def test_line_numbers_survive_unusual_text() -> None:
    source = "\ufeffa = 'x\u2028y\x0c'\r\n\r\ndef f():\r\n    return 'é'\r\n"
    parsed = parse("a.py", source)
    assert outline(parsed) == [("function", "f", 3, 4)]
    assert parsed.chunks[-1].content == "def f():\n    return 'é'"


def test_very_long_line_is_kept() -> None:
    source = "x = '" + "a" * 500 + "'\ny = 2\n"
    parsed = parse("a.py", source, limit=100)
    assert_chunks_match_source(source, parsed, 100)
    assert parsed.chunks[-1].content == "y = 2"


@pytest.mark.parametrize("text", ["", "\n\n", "}\n"])
def test_files_without_code_have_no_chunks(text: str) -> None:
    assert parse("a.js", text).chunks == []


def test_deep_nesting_does_not_overflow() -> None:
    depth = 3000
    source = "function f() {\n" * depth + "}\n" * depth
    parsed = parse("a.js", source, limit=100)
    assert len(parsed.symbols) == depth
    assert_chunks_match_source(source, parsed, 100)
