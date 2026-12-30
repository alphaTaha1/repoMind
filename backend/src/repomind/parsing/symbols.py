"""Find named definitions in a syntax tree.

Python and JavaScript/TypeScript grammars use different node names, so one set of rules
covers all of them. Traversal uses an explicit stack because generated code can be nested
more deeply than Python's recursion limit.
"""

import re
from dataclasses import dataclass

from tree_sitter import Node

from repomind.core.models import Symbol, SymbolKind

# Definitions whose node has a "name" field.
_NAMED = {
    "function_definition": SymbolKind.FUNCTION,
    "class_definition": SymbolKind.CLASS,
    "function_declaration": SymbolKind.FUNCTION,
    "generator_function_declaration": SymbolKind.FUNCTION,
    "function_signature": SymbolKind.FUNCTION,
    "class_declaration": SymbolKind.CLASS,
    "abstract_class_declaration": SymbolKind.CLASS,
    "interface_declaration": SymbolKind.INTERFACE,
    "enum_declaration": SymbolKind.ENUM,
    "type_alias_declaration": SymbolKind.TYPE,
    "internal_module": SymbolKind.NAMESPACE,
    "module": SymbolKind.NAMESPACE,
}
_METHODS = {"method_definition", "method_signature", "abstract_method_signature"}
_FUNCTION_VALUES = {"arrow_function", "function_expression", "generator_function"}
_TRANSPARENT = {"parenthesized_expression", "as_expression", "satisfies_expression"}
# Calls that return their function argument in a usable form.
_FUNCTION_WRAPPERS = {"memo", "forwardRef", "useCallback"}
# Statements that belong to the definition inside them.
_OUTER = {
    "decorated_definition",
    "lexical_declaration",
    "variable_declaration",
    "expression_statement",
    "export_statement",
    "ambient_declaration",
}
_TYPE_BODIES = {SymbolKind.CLASS, SymbolKind.INTERFACE}
_DOTTED_NAME = re.compile(r"[\w$#]+(\.[\w$#]+)*")


@dataclass(frozen=True, slots=True)
class Definition:
    symbol: Symbol
    parent: int | None  # position of the enclosing definition in the result list


@dataclass(frozen=True, slots=True)
class _Scope:
    names: tuple[str, ...] = ()
    definition: int | None = None
    kind: SymbolKind | None = None
    # True directly inside an object that has a name, such as "const api = { ... }".
    # Functions in other objects, for example call arguments, are not definitions.
    in_named_object: bool = False


@dataclass(frozen=True, slots=True)
class _Match:
    name: str
    kind: SymbolKind | None  # None: an object that only adds its name to the scope


def extract_definitions(root: Node) -> list[Definition]:
    """Return definitions in source order; a parent always comes before its children."""
    definitions: list[Definition] = []
    pending = [(child, _Scope()) for child in reversed(root.children)]
    while pending:
        node, scope = pending.pop()
        match = _match(node, scope)
        if match is None:
            # Only an object literal and the wrappers around it keep the named state.
            keeps_name = node.type == "object" or node.type in _TRANSPARENT
            if scope.in_named_object and not keeps_name:
                scope = _Scope(scope.names, scope.definition, scope.kind)
        elif match.kind is None:
            names = (*scope.names, match.name) if match.name else scope.names
            scope = _Scope(names, scope.definition, scope.kind, in_named_object=True)
        else:
            names = (*scope.names, match.name)
            start, end = _line_range(node)
            symbol = Symbol(match.name.split(".")[-1], ".".join(names), match.kind, start, end)
            definitions.append(Definition(symbol, scope.definition))
            scope = _Scope(names, len(definitions) - 1, match.kind)
        pending.extend((child, scope) for child in reversed(node.children))
    return definitions


def _match(node: Node, scope: _Scope) -> _Match | None:
    if not node.is_named:
        return None
    kind = _NAMED.get(node.type)
    if kind is not None:
        if kind is SymbolKind.FUNCTION and scope.kind is SymbolKind.CLASS:
            kind = SymbolKind.METHOD
        return _named(_text(node.child_by_field_name("name")).strip("\"'"), kind)

    if node.type in _METHODS:
        if scope.in_named_object or scope.kind in _TYPE_BODIES:
            return _named(_text(node.child_by_field_name("name")).strip("\"'"), SymbolKind.METHOD)
        return None
    if node.type == "variable_declarator":
        name = node.child_by_field_name("name")
        if name is None or name.type != "identifier":  # destructuring
            return None
        return _match_value(_text(name), node.child_by_field_name("value"))
    if node.type in {"public_field_definition", "field_definition"}:
        name = node.child_by_field_name("name") or node.child_by_field_name("property")
        found = _match_value(_text(name), node.child_by_field_name("value"))
        if found is not None and found.kind is SymbolKind.FUNCTION:
            return _named(found.name, SymbolKind.METHOD)
        return found
    if node.type == "pair" and scope.in_named_object:
        key = _text(node.child_by_field_name("key")).strip("\"'")
        return _match_value(key, node.child_by_field_name("value"))
    if node.type == "assignment_expression":
        return _match_assignment(node)
    if node.type == "export_statement":
        value = node.child_by_field_name("value")
        found = _match_value("default", value)
        return _Match("", None) if found is not None and found.kind is None else found
    return None


def _match_assignment(node: Node) -> _Match | None:
    """Match ``target.name = function ...`` in its common CommonJS and prototype forms."""
    target = _text(node.child_by_field_name("left"))
    if node.parent is None or node.parent.type != "expression_statement":
        return None
    if not _DOTTED_NAME.fullmatch(target):
        return None
    found = _match_value(target, node.child_by_field_name("right"))
    if found is None:
        return None
    if target in {"module.exports", "exports"}:
        return _Match("", None) if found.kind is None else found
    for prefix in ("module.exports.", "exports.", "this."):
        target = target.removeprefix(prefix)
    return _Match(target.replace(".prototype", ""), found.kind)


def _match_value(name: str, value: Node | None) -> _Match | None:
    while value is not None and value.type in _TRANSPARENT:
        value = value.named_child(0)
    if value is None or not name:
        return None
    if value.type in _FUNCTION_VALUES or _wraps_function(value):
        return _Match(name, SymbolKind.FUNCTION)
    if value.type == "class":
        return _Match(name, SymbolKind.CLASS)
    if value.type == "object":
        return _Match(name, None)
    return None


def _wraps_function(node: Node) -> bool:
    if node.type != "call_expression":
        return False
    arguments = node.child_by_field_name("arguments")
    callee = _text(node.child_by_field_name("function")).removeprefix("React.")
    if arguments is None or callee not in _FUNCTION_WRAPPERS:
        return False
    first = arguments.named_child(0)
    return first is not None and (first.type in _FUNCTION_VALUES or _wraps_function(first))


def _named(name: str, kind: SymbolKind) -> _Match | None:
    # The name is empty when the parser recovered from incomplete code.
    return _Match(name, kind) if name else None


def _text(node: Node | None) -> str:
    return "" if node is None or node.text is None else node.text.decode()


def _line_range(node: Node) -> tuple[int, int]:
    """Lines of a definition, including its export keyword and decorators."""
    while (parent := node.parent) is not None and parent.type in _OUTER:
        declarators = [child for child in parent.children if child.type == "variable_declarator"]
        if len(declarators) > 1:
            break
        node = parent
    first = node
    while (previous := first.prev_sibling) is not None and previous.type == "decorator":
        first = previous
    return first.start_point.row + 1, last_line(node)


def last_line(node: Node) -> int:
    """The last line with text of ``node``, for nodes that end with a line break."""
    end = node.end_point
    ends_with_line_break = end.column == 0 and end.row > node.start_point.row
    return end.row if ends_with_line_break else end.row + 1
