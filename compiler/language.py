"""Strict, tiny HTML-shaped systems language front-end (M2 subset)."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
import keyword
import re

if __package__:
    from .numeric_types import (
        BOOLEAN_TYPE, INTEGER_TYPE_SET, SIGNED_TYPES, UNSIGNED_TYPES,
        width, c_type, literal_macro,
    )
else:
    from numeric_types import (
        BOOLEAN_TYPE, INTEGER_TYPE_SET, SIGNED_TYPES, UNSIGNED_TYPES,
        width, c_type, literal_macro,
    )

UINT64_MAX = (1 << 64) - 1
UINT32_MAX = (1 << 32) - 1
INT_TYPES = INTEGER_TYPE_SET
#: The value types a <let>, <field>, parameter or returns= may declare: the
#: four integers plus bool. A bool is a condition, not a number: it may be
#: stored, assigned, passed, returned and read, and never used in arithmetic,
#: a <print value="..."> or a numeric conversion (each refusal is named).
BOOL_TYPE = BOOLEAN_TYPE
SCALAR_TYPES = INT_TYPES | {BOOL_TYPE}
#: Expression kinds that *are* a condition: a comparison/logical expression
#: ("boolean") or a stored bool value (BOOL_TYPE). test=... accepts both.
CONDITIONS = frozenset({"boolean", BOOL_TYPE})
BOOL_LITERALS = {"true": 1, "false": 0}
#: One message per bool misuse, so the C front half and the typed IR quote the
#: same text and diagnostics.py can key one hint on each.
BOOL_NOT_NUMBER = ("expected number expression, got bool: a stored bool is a "
                   "condition, not a number")
NUMBER_NOT_BOOL = ("expected bool expression, got number: a bool needs a "
                   "condition, not a number")
BOOL_ORDER_ERROR = ("bool values are compared with == and != only: < and > "
                    "have no meaning for a condition")
MAX_SOURCE_BYTES = 131072
MAX_NODES = 1024
MAX_OUTPUT_BYTES = 16384
MAX_RUNTIME_STEPS = 20000
MAX_LOOP_TIMES = 64
#: The Linux target lifts the flat 64-iteration cap and the 20,000-step work
#: budget: a Linux program reads its own runtime input and loops over it. One
#: loop still has to fit a signed 32-bit counter in the direct backend.
MAX_LINUX_LOOP_TIMES = 2147483647
#: <input> type -> the numeric kind the generated C and direct backend pass to
#: their shared token reader. bool reads 0 or 1 as its one canonical slot value.
INPUT_KIND = {"u32": 0, "u64": 1, "i32": 2, "i64": 3, "bool": 4}
INPUT_LINUX_ONLY = "<input> is only supported on the Linux target"
INPUT_TYPE_ERROR = ("<input> type must be one of u32, u64, i32, i64, bool "
                    "(got {value!r})")
INPUT_ARG_ERROR = ("<input> arg must be a positive decimal integer argv index "
                   "from 1 to 2147483647 (got {value!r}); argv[0] is the "
                   "program name and is not accepted")
INPUT_ARG_LIMIT = 2147483647
#: <read> reads one line or one whitespace-separated word of stdin into a
#: bytes buffer (Linux only). EOF before any content byte is either done=true
#: (when eof= names a bool variable) or this shared input failure.
READ_LINUX_ONLY = "<read> is only supported on the Linux target"
READ_MODES = ("line", "word")
READ_MODE_ERROR = '<read> mode must be "line" or "word" (got {value!r})'
INPUT_BYTES_ERROR = ("<input> reads one numeric token and cannot read a bytes "
                     'buffer: declare <let name="buf" type="bytes" length="64"/> '
                     'and read text with <read into="buf" count="n" '
                     'mode="line|word"/>')
BYTES_STORE_LITERAL_ERROR = ("bytes store literal value must be in 0..255 "
                             "(got {value}); store a u64 value or expression to "
                             "write its low 8 bits (v mod 256)")
MAX_ARRAY_LENGTH = 64
MAX_ARRAY_DECLS = 16
#: Fixed-length byte buffers (<let type="bytes" length="N"/>), Linux only:
#: one byte per element in a stack block, bounded so a frame stays small.
MAX_BYTES_LENGTH = 65536
MAX_BYTES_DECLS = 16
BYTES_TYPE = "bytes"
BYTES_LINUX_ONLY = "bytes is only supported on the Linux target"
BYTES_INDEX_TYPE_ERROR = ("bytes index must be u32/u64 or a non-negative "
                          "integer literal")
BYTES_LENGTH_TYPE_ERROR = ("bytes length must be u32/u64 or a non-negative "
                           "integer literal")
#: Every <print> form (numeric value, text body, raw bytes) appends a trailing
#: LF by default (newline="true"); newline="false" omits it on Linux and
#: kernel. Ring3 text/numeric reports are line-oriented syscalls, so the user
#: target refuses newline="false" instead of silently ignoring it.
PRINT_NEWLINE_ERROR = 'newline must be "true" or "false" (got {value!r})'
PRINT_NEWLINE_USER_ERROR = ("<print newline=\"false\"> is not supported on the "
                            "Ring3 user target; every report must end with a newline")
PRINT_TEXT_ATTR_ERROR = ("<print> has no text= attribute: write <print>text</print>, "
                         'or <print newline="false">text</print> to omit the '
                         "trailing newline")
#: The four backslash escapes allowed in a bytes text="..." literal. Any other
#: escape, or a trailing lone backslash, is a compile error.
BYTES_TEXT_ESCAPES = {"n": b"\n", "t": b"\t", "\\": b"\\", '"': b'"'}
BYTES_TEXT_ESCAPE_ERROR = ("bytes text has unsupported escape '{escape}'; "
                           "supported escapes are \\n, \\t, \\\\ and \\\"")
BYTES_TEXT_TRAILING = ("bytes text ends with a lone backslash; write \\\\ for one "
                       "backslash, or \\n / \\t for a newline or tab")
BYTES_TEXT_TOO_LONG = ("bytes text encodes to {size} UTF-8 bytes, which exceeds "
                       "length {length}; count encoded UTF-8 bytes (e.g. '가' is 3)")
BYTES_VALUE_TEXT_ERROR = ("a bytes buffer cannot take both value= and text=; use "
                          'text="..." for a literal initializer or <store> for bytes')
LET_TEXT_ERROR = ('text= is only valid with type="bytes"; write <let name="s" '
                  'type="bytes" length="64" text="..."/>')
#: Optional count="n" on a bytes text literal (Linux only, like bytes).
BYTES_COUNT_LINUX_ONLY = "bytes count= is only supported on the Linux target"
LET_COUNT_ERROR = ('count= is only valid with type="bytes" and text="..."; write '
                   '<let name="s" type="bytes" length="16" text="hello" count="n"/>')
LET_COUNT_REQUIRES_TEXT = ('bytes count= needs a text="..." literal to count: write '
                           '<let name="s" type="bytes" length="16" text="hello" count="n"/>')
MAX_STRUCTS = 16
MAX_STRUCT_FIELDS = 8
# A value struct nests by value: a declared <struct> may be a <field> type, and
# the flattened leaf table (the slots every backend lays out) is what the field
# and depth limits bound.
MAX_STRUCT_DEPTH = 4
# One <switch> lowers to one <if> per <case>, so the case count also bounds the
# depth of the statement tree the parser builds (and every backend walks).
MAX_SWITCH_CASES = 64
MAX_FUNCTIONS = 32
MAX_FUNCTION_ARGS = 4
MAX_FUNCTION_DEPTH = 8
NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*\Z")
CHILDREN = {"kernel": {None}, "onboot": {"kernel"},
            "program": {None}, "main": {"program"},
            "print": {"onboot", "if", "repeat", "while", "else"},
            "let": {"onboot", "function", "if", "repeat", "while", "else"},
            "struct": {"kernel", "program"},
            "field": {"struct"},
            "array": {"onboot", "function", "if", "repeat", "while", "else"},
            "store": {"onboot", "function", "if", "repeat", "while", "else"},
            "set": {"onboot", "function", "if", "repeat", "while", "else"},
            "if": {"onboot", "function", "if", "repeat", "while", "else"},
            "repeat": {"onboot", "function", "if", "repeat", "while", "else"},
            "while": {"onboot", "function", "if", "repeat", "while", "else"},
            "halt": {"onboot"},
            "function": {"kernel", "program"},
            "return": {"function", "if", "repeat", "while", "else"},
            "else": {"if"},
            "break": {"repeat", "while", "if", "else"},
            "continue": {"repeat", "while", "if", "else"}}
CHILDREN["for"] = set(CHILDREN["repeat"])
for parents in CHILDREN.values():
    if "repeat" in parents:
        parents.add("for")
# A flat branch chain: <elseif> continues the nearest preceding </if> or
# </elseif> in the same block, and <else> may close that chain at the same
# level instead of nesting <else><if>. Both are lowered in the parser into the
# existing <if>/<else> statement tree, so every backend sees one shape.
CHILDREN["elseif"] = set(CHILDREN["if"])
CHILDREN["else"] = set(CHILDREN["if"])
# <input> is a declaration statement like <let>: it binds a new local to one
# token read from stdin (or argv[k]), so it may sit anywhere a <let> may.
CHILDREN["input"] = set(CHILDREN["let"])
# <read> is a statement that fills a pre-declared bytes buffer from stdin; it
# may sit anywhere <let>/<store> may.
CHILDREN["read"] = set(CHILDREN["let"])
# A <switch> is a statement where an <if> may appear, and only <case>/<default>
# may appear inside it. It is lowered as it is read, so no backend knows it.
CHILDREN["switch"] = set(CHILDREN["if"])
CHILDREN["case"] = {"switch"}
CHILDREN["default"] = {"switch"}
ALLOWED = {"kernel": {"arch"}, "onboot": set(),
           "program": {"arch"}, "main": set(), "print": {"value", "length", "newline"},
           "let": {"name", "type", "value", "length", "text", "count"}, "set": {"name", "value"},
           "struct": {"name"}, "field": {"name", "type"},
           "array": {"name", "type", "length", "values"}, "store": {"name", "index", "value"},
           "if": {"test"}, "repeat": {"times"}, "for": {"name", "from", "to"}, "while": {"test", "max"}, "halt": {"code"},
           "function": {"name", "params", "returns"}, "return": {"value"},
           "elseif": {"test"},
           "switch": {"expr"}, "case": {"value"}, "default": set(),
           "input": {"name", "type", "arg"},
           "read": {"into", "count", "mode", "eof"},
           "else": set(), "break": set(), "continue": set()}
REQUIRED = {"let": {"name"}, "set": {"name", "value"},
            "struct": {"name"}, "field": {"name", "type"},
            "array": {"name"}, "store": {"name", "index", "value"},
            "if": {"test"}, "repeat": {"times"}, "for": {"name", "from", "to"}, "while": {"test", "max"},
            "elseif": {"test"},
            "input": {"name", "type"},
            "read": {"into", "count", "mode"},
            "switch": {"expr"}, "case": {"value"},
            "function": {"name", "params", "returns"}, "return": {"value"}}
# Surface spelling -> canonical tag. <elif> is an accepted alias of <elseif>;
# the original spelling is kept in Node.source_tag for diagnostics and fmt.
TAG_ALIASES = {"program": "kernel", "main": "onboot", "for": "repeat",
               "elif": "elseif"}
# Placement message for a chain element with no branch directly before it.
CHAIN_NEEDS_HEAD = ("an <{tag}> must directly follow an </if>, </elseif> or "
                    "</elif> in the same block")
# One <case> value is an integer literal, never an expression: a case has to be
# settled before the program runs, exactly like C's constant-expression or
# Zig's comptime-known prong.
CASE_VALUE_ERROR = ("<case> value {text!r} must be an integer literal "
                    "(decimal or 0x hexadecimal)")
SIMPLE_SWITCH_EXPR = re.compile(r"(?:[A-Za-z_][A-Za-z_0-9]*|[0-9]{1,20})\Z")

#: The one comparison spelling table both front halves share.
COMPARISON_SYMBOLS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<",
                      ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}


def comparison_symbol(operator) -> str | None:
    """The source spelling of one comparison operator, or None."""
    return COMPARISON_SYMBOLS.get(type(operator))


def described_kind(kind: str) -> str:
    """One comparison operand as the user meets it in a diagnostic."""
    if kind in {"literal", "negative_literal"}:
        return "a number"
    if kind == "boolean":
        return "a comparison"
    struct_name = struct_details(kind)
    return f"struct {struct_name}" if struct_name else kind


def struct_comparison(node: Node, left_kind: str, right_kind: str,
                      symbol: str | None) -> bool | None:
    """Decide one comparison whose operands may be declared structs.

    True for ``==`` / ``!=`` between two values of one declared struct type,
    None when neither operand is a struct, and one positioned refusal
    otherwise. Both front halves call it, so the same mistake reads the same
    way whichever artifact is built; a value struct has no field order, so
    ``<`` is refused by name.
    """
    left_struct = struct_details(left_kind)
    right_struct = struct_details(right_kind)
    if left_struct is None and right_struct is None:
        return None
    if left_struct != right_struct:
        wanted = left_struct or right_struct
        fail(node, f"cannot compare {described_kind(left_kind)} with "
                   f"{described_kind(right_kind)}: struct equality compares two "
                   f"values of one declared struct type, so read one field "
                   f"(p.x) or compare another {wanted} value")
    if symbol not in ("==", "!="):
        fail(node, f"struct {left_struct} values are compared with == and != "
                   f"only: a value struct has no field order, so {symbol} is "
                   f"undefined; compare one field (p.x) instead")
    return True


def struct_value_as_number(name: str) -> str:
    """The one message for a whole struct value used where a number is required.

    Both front halves (generated C and the typed IR) quote this text, so the
    same mistake reads the same way whichever artifact the user builds.
    """
    return (f"a whole struct {name} value is not a number: read one field "
            f"(p.field, p.inner.field, p[index].field), or use it where a "
            f"{name} value belongs: <let type=\"{name}\" value=\"...\">, "
            f"<set name=\"name\" value=\"...\">, <set name=\"name[index]\" "
            f"value=\"...\">, a parameter or <return> of a function that takes "
            f"or returns {name}")


FIELD_ACCESS_ERROR = ("only a struct variable field (name.field or "
                      "name.inner.field) or a struct array element field "
                      "(name[index].field or name[index].inner.field) can be "
                      "accessed")


def case_literal(text: str) -> int | None:
    """The integer value of one <case value="..."> literal, or None."""
    body = text.strip()
    sign = 1
    if body[:1] in {"+", "-"}:
        sign = -1 if body[0] == "-" else 1
        body = body[1:].strip()
    if re.fullmatch(r"[0-9]{1,20}", body):
        return sign * int(body, 10)
    if re.fullmatch(r"0[xX][0-9a-fA-F]{1,16}", body):
        return sign * int(body, 16)
    return None


class CompileError(ValueError):
    """Invalid user source; includes a useful source position."""


@dataclass
class Node:
    tag: str
    attrs: dict[str, str]
    line: int
    col: int
    children: list["Node"] = field(default_factory=list)
    text: list[str] = field(default_factory=list)
    source_tag: str = ""  # preserve original closing-tag spelling for aliases
    desugared: bool = False  # synthetic <else> created for a flat branch chain
    lowered: bool = False  # synthetic tree a <switch> was lowered into


def fail(node: Node, message: str) -> None:
    raise CompileError(f"line {node.line}, column {node.col + 1}: {message}")


def fail_at(line: int, column: int, message: str) -> None:
    """Raise a positioned whole-document error (line and column are 1-based)."""
    raise CompileError(f"line {line}, column {column}: {message}")


def source_size_error() -> CompileError:
    """The one source-size diagnostic, shared by every caller."""
    return CompileError(f"line 1, column 1: source exceeds {MAX_SOURCE_BYTES} bytes")


def validate_name(node: Node) -> str:
    name = node.attrs["name"]
    if not NAME.fullmatch(name) or keyword.iskeyword(name):
        fail(node, f"invalid variable name {name!r}; use ASCII letters, digits, underscore")
    if name in BOOL_LITERALS:
        fail(node, f"{name!r} is a bool literal, not a name; rename it, e.g. "
                   f"is_{name}")
    return name


@dataclass
class FunctionDef:
    name: str
    params: tuple[str, ...]
    return_node: Node
    source_node: Node
    body: list[Node]
    param_types: dict[str, str] = field(default_factory=dict)
    return_type: str = "u64"


@dataclass
class StructDef:
    """One top-level value type: a name plus ordered, unique members.

    A member is one integer field **or** another declared value struct, so a
    value struct nests by value (M2-UX24). ``members`` is what the source
    declares; ``leaves`` is the flattened slot table every backend lays out —
    one 8-byte slot per integer field, reached by its dotted path
    (``inner.x``). ``paths`` maps every member path, intermediate or leaf, to
    its declared type text, so one lookup answers ``p.inner`` (a struct) and
    ``p.inner.x`` (an integer) the same way.
    """

    name: str
    members: tuple[tuple[str, str], ...]
    source_node: Node
    # Filled in by the document pass, once every <struct> is known.
    leaves: tuple[tuple[str, str], ...] = ()
    paths: dict[str, str] = field(default_factory=dict)

    @property
    def fields(self) -> tuple[tuple[str, str], ...]:
        """The flattened leaves: (dotted path, integer type), in slot order."""
        return self.leaves or self.members

    @property
    def field_types(self) -> dict[str, str]:
        return dict(self.fields)

    def field_index(self, name: str) -> int:
        for index, (field, _typ) in enumerate(self.fields):
            if field == name:
                return index
        raise KeyError(name)

    def member_type(self, path: str) -> str | None:
        """The declared type text of one member path, or None if it is absent."""
        table = self.paths or self.field_types
        return table.get(path)

    def leaf_paths(self) -> tuple[str, ...]:
        return tuple(field for field, _typ in self.fields)


@dataclass
class Program:
    statements: list[Node]
    functions: dict[str, FunctionDef]
    root_form: str = "kernel"  # syntax form, not target executable semantics
    structs: dict[str, StructDef] = field(default_factory=dict)


def array_code(kind: str, length: int) -> str:
    """Internal-only symbolic type, never accepted as a user scalar type."""
    return f"array:{kind}:{length}"


def bytes_code(length: int) -> str:
    """Internal-only symbolic type of a fixed-length bytes buffer."""
    return f"bytes:{length}"


def bytes_length(kind: str) -> int | None:
    """The capacity of a bytes buffer type, or None for any other type."""
    if not kind.startswith("bytes:"):
        return None
    return int(kind[len("bytes:"):])


def bytes_used_as_number(name: str) -> str:
    """The one message for a bytes buffer read or used where a number belongs."""
    return (f"bytes buffer {name!r} requires an indexed byte; use {name}[index] "
            f"or <print value=\"{name}\" length=\"n\"/>")


def bytes_set_error(base: str) -> str:
    """The one message for a <set> that targets a bytes buffer."""
    return (f"bytes buffer {base!r} holds raw bytes, not a scalar or struct: "
            f"write one byte with <store name=\"{base}\" index=\"i\" "
            f"value=\"...\"/> and read {base}[index]")


def bytes_print_value_error(text: str) -> str:
    """The one message for a bytes <print> whose value= is not a buffer name."""
    return (f"<print length=...> needs the name of a declared bytes buffer in "
            f"value= (got {text!r}); write <print value=\"s\" length=\"n\"/>")


def bytes_index_out_of_bounds(constant: int, length: int) -> str:
    return (f"bytes index {constant} out of bounds for length {length} "
            f"(valid indexes are 0..{length - 1})")


def bytes_length_out_of_bounds(constant: int, length: int) -> str:
    return (f"bytes length {constant} out of bounds for length {length} "
            f"(valid lengths are 0..{length})")


def bytes_text_literal(node: Node) -> bytes:
    """Decode the text="..." literal of a bytes <let> into its UTF-8 bytes.

    HTML character references in the attribute are already decoded by the HTML
    parser; this one pass then handles the four supported backslash escapes
    (\\n, \\t, \\\\, \\") and encodes every other character verbatim as UTF-8.
    Called by the parser for validation and by both code generators, so one
    rule decides every diagnostic.
    """
    text = node.attrs["text"]
    out = bytearray()
    index = 0
    while index < len(text):
        character = text[index]
        if character != "\\":
            end = index
            while end < len(text) and text[end] != "\\":
                end += 1
            out.extend(text[index:end].encode("utf-8"))
            index = end
            continue
        if index + 1 == len(text):
            fail(node, BYTES_TEXT_TRAILING)
        escaped = text[index + 1]
        if escaped not in BYTES_TEXT_ESCAPES:
            fail(node, BYTES_TEXT_ESCAPE_ERROR.format(escape="\\" + escaped))
        out.extend(BYTES_TEXT_ESCAPES[escaped])
        index += 2
    return bytes(out)


def bytes_text_size(node: Node) -> int:
    """Encoded UTF-8 byte length of a bytes text="..." literal (validated)."""
    literal = bytes_text_literal(node)
    capacity = int(node.attrs["length"])
    if len(literal) > capacity:
        fail(node, BYTES_TEXT_TOO_LONG.format(size=len(literal), length=capacity))
    return len(literal)


def print_newline(node: Node) -> bool:
    """True unless <print newline="false"> was written (validated at parse)."""
    return node.attrs.get("newline", "true") != "false"


def print_text_payload(node: Node) -> bytes:
    """The bytes a text <print> body emits: UTF-8 text plus its newline."""
    return ("".join(node.text) + ("\n" if print_newline(node) else "")).encode("utf-8")


def value_kind_text(kind: str) -> str:
    """What one declared binding's internal type reads as in a diagnostic."""
    if bytes_length(kind) is not None:
        return "a bytes buffer"
    if array_details(kind) is not None:
        return "an array"
    struct_name = struct_details(kind)
    if struct_name is not None:
        return f"struct {struct_name}"
    return kind


def read_attr_name_error(attr: str, value: str) -> str:
    return (f"<read> {attr}= must be the plain name of a declared variable "
            f"(got {value!r}); write {attr}=\"name\", not an expression")


def read_into_undeclared(name: str) -> str:
    return (f"<read> into= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="bytes" length="64"/> before it')


def read_into_not_bytes(name: str, kind: str) -> str:
    return (f"<read> into= must name a declared bytes buffer; {name!r} is "
            f"{value_kind_text(kind)}, not a bytes buffer")


def read_count_undeclared(name: str) -> str:
    return (f"<read> count= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="u64" value="0"/> before it')


def read_count_not_u64(name: str, kind: str) -> str:
    return (f"<read> count= must name a declared u64 variable; {name!r} is "
            f"{value_kind_text(kind)}, not u64")


def read_eof_undeclared(name: str) -> str:
    return (f"<read> eof= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="bool" value="false"/> before it')


def read_eof_not_bool(name: str, kind: str) -> str:
    return (f"<read> eof= must name a declared bool variable; {name!r} is "
            f"{value_kind_text(kind)}, not bool")


def check_bytes_count_target(node: Node, types: dict[str, str], buffer_name: str) -> str:
    """Validate a bytes text literal's count="n" u64 target (C and typed IR)."""
    count = node.attrs["count"]
    if count == buffer_name:
        fail(node, f"<let> count= cannot name the bytes buffer {count!r} itself; "
                   "declare another u64 variable before it")
    if count not in types:
        fail(node, f"<let> count= names {count!r}, which is not declared here; "
                   "declare a u64 variable before it")
    if types[count] != "u64":
        fail(node, f"<let> count= must name a declared u64 variable; {count!r} is "
                   f"{value_kind_text(types[count])}, not u64")
    return count


def check_read_targets(node: Node, types: dict[str, str]) -> tuple[int, str, str | None]:
    """Validate one <read>'s names against a scope table; return its targets.

    Both the generated-C path and the typed-IR lowerer call this so a bad
    into=/count=/eof= reads the same whichever artifact is built. Returns
    (buffer capacity, count variable name, optional eof variable name).
    """
    into = node.attrs["into"]
    if into not in types:
        fail(node, read_into_undeclared(into))
    capacity = bytes_length(types[into])
    if capacity is None:
        fail(node, read_into_not_bytes(into, types[into]))
    count = node.attrs["count"]
    if count not in types:
        fail(node, read_count_undeclared(count))
    if types[count] != "u64":
        fail(node, read_count_not_u64(count, types[count]))
    eof = node.attrs.get("eof")
    if eof is not None:
        if eof not in types:
            fail(node, read_eof_undeclared(eof))
        if types[eof] != "bool":
            fail(node, read_eof_not_bool(eof, types[eof]))
    return capacity, count, eof


def literal_constant_u64(item: ast.AST) -> int | None:
    """Evaluate a variable-free integer literal expression, or None.

    Only literal constants (optional signs, + - * / % bitwise/shift operators
    and explicit integer conversions) are answered; anything naming a variable,
    a function or a boolean literal returns None. Unsigned arithmetic wraps
    modulo 2**64 and signed conversions keep their own width, matching the C
    front half's constant folding, so both front halves classify one literal
    store the same way.
    """
    literals = ("literal", "negative_literal")

    def kind_of(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return "literal" if 0 <= node.value <= UINT64_MAX else None
        if isinstance(node, ast.Call):
            if (isinstance(node.func, ast.Name) and len(node.args) == 1
                    and not node.keywords and node.func.id in INT_TYPES):
                if kind_of(node.args[0]) is not None:
                    return node.func.id
            return None
        if isinstance(node, ast.UnaryOp):
            inner = kind_of(node.operand)
            if inner is None or inner == BOOL_TYPE:
                return None
            if isinstance(node.op, ast.USub):
                if inner == "literal":
                    return "negative_literal"
                return inner if inner in ("i32", "i64") else None
            if isinstance(node.op, ast.UAdd):
                return inner
            if isinstance(node.op, ast.Invert):
                return inner if inner in ("literal", "u32", "u64") else None
            return None
        if isinstance(node, ast.BinOp):
            if type(node.op) not in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
                                     ast.BitAnd, ast.BitOr, ast.BitXor,
                                     ast.LShift, ast.RShift):
                return None
            left, right = kind_of(node.left), kind_of(node.right)
            if left is None or right is None or left == BOOL_TYPE or right == BOOL_TYPE:
                return None
            if left not in literals and right not in literals and left != right:
                return None
            if left in literals and right in literals:
                result = ("negative_literal" if "negative_literal" in (left, right)
                          else "literal")
            else:
                result = left if left not in literals else right
            if (type(node.op) in (ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift)
                    and result in ("i32", "i64", "negative_literal")):
                return None
            return result
        return None

    def evaluate(node: ast.AST, preferred: str | None = None) -> int | None:
        inferred = kind_of(node)
        if inferred is None:
            return None
        typ = inferred if inferred not in literals else (
            preferred or ("i64" if inferred == "negative_literal" else "u64"))
        bits = width(typ)

        def wrap(value: int) -> int:
            value %= 1 << bits
            if typ in ("i32", "i64") and value >= 1 << (bits - 1):
                value -= 1 << bits
            return value

        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
                return wrap(-node.operand.value)
            if isinstance(node.op, ast.UAdd):
                return evaluate(node.operand, preferred)
            value = evaluate(node.operand, typ)
            if value is None:
                return None
            return wrap(-value if isinstance(node.op, ast.USub) else ~value)
        if isinstance(node, ast.Call):
            value = evaluate(node.args[0])
            return None if value is None else wrap(value)
        left = evaluate(node.left, typ)
        right = evaluate(node.right, typ)
        if left is None or right is None:
            return None
        op = type(node.op)
        if op in (ast.Div, ast.Mod):
            if right == 0:
                return None
            quotient = abs(left) // abs(right)
            if (left < 0) != (right < 0):
                quotient = -quotient
            return wrap(quotient if op is ast.Div else left - quotient * right)
        if op in (ast.LShift, ast.RShift):
            if right >= bits:
                return 0
            return wrap(left << right if op is ast.LShift else left >> right)
        operations = {ast.Add: lambda: left + right, ast.Sub: lambda: left - right,
                      ast.Mult: lambda: left * right, ast.BitAnd: lambda: left & right,
                      ast.BitOr: lambda: left | right, ast.BitXor: lambda: left ^ right}
        if op in operations:
            return wrap(operations[op]())
        return None

    return evaluate(item, "u64")


def element_code(declared: str) -> str:
    """The internal element type name of one array declaration.

    A scalar keeps its own name; a declared struct becomes the same symbolic
    struct type a <let> of that struct uses, so an array element is typed by
    exactly the table that types a struct variable.
    """
    return declared if declared in INTEGER_TYPE_SET else struct_code(declared)


def array_details(kind: str) -> tuple[str, int] | None:
    if not kind.startswith("array:"):
        return None
    # The element may itself be a symbolic type ("struct:Point"), so the length
    # is split from the right: "array:struct:Point:4" -> ("struct:Point", 4).
    element, _, length = kind[len("array:"):].rpartition(":")
    return element, int(length)


def struct_code(name: str) -> str:
    """Internal-only symbolic type for a declared value struct."""
    return f"struct:{name}"


def struct_details(kind: str) -> str | None:
    if not kind.startswith("struct:"):
        return None
    return kind.split(":", 1)[1]


def struct_member(field: str) -> str:
    """The generated C member name of one field slot.

    User field names never become C identifiers directly: a field called
    ``int`` or ``__x`` would otherwise be a keyword or a reserved identifier in
    the generated C while the direct machine-code backend accepted it. A nested
    field keeps its whole dotted path, joined with ``__``, so one struct stays
    a flat record of 8-byte slots and a slot never depends on a C aggregate.
    """
    return "htmlk_f_" + field.replace(".", "__")


def struct_path_error(definition: "StructDef", path: str) -> str:
    """The one message for a member path a declared struct does not have."""
    known = ", ".join(definition.leaf_paths())
    return (f"struct {definition.name} has no field {path!r}; it declares "
            f"{known}")


def leaf_not_struct_error(struct_name: str, path: str, leaf_type: str,
                         base: str) -> str:
    """The one message for a member path that walks through an integer field.

    Both front halves quote this text, so ``p.x.y`` reads the same way in the
    generated-C and the typed-IR path.
    """
    return (f"field {path!r} of struct {struct_name} is {leaf_type}, not a "
            f"struct; {base}.{path} has no fields")


def struct_target_type(node: Node, definition: "StructDef", path: str,
                       *symbol_text: str) -> str:
    """Resolve one member path to an integer field type or a struct member.

    An integer field is written into its one slot. A path that ends at a member
    whose type is another declared struct is a whole nested value: it is
    gathered from, or scattered to, every slot under that path (M2-UX25). Both
    answers name a type from the same flattened table, so the caller decides
    which copy shape to emit.

    ``symbol_text`` is how the target reads in the diagnostic, because a nested
    path is reported as the user wrote it (``p.inner.x``).
    """
    base = symbol_text[0] if symbol_text else path.split(".")[0]
    current = ""
    parts = path.split(".")
    for depth, part in enumerate(parts):
        current = part if not current else f"{current}.{part}"
        member_type = definition.member_type(current)
        if member_type is None:
            fail(node, struct_path_error(definition, current))
        if member_type in SCALAR_TYPES and depth != len(parts) - 1:
            fail(node, leaf_not_struct_error(definition.name, current,
                                             member_type, base))
    return member_type


def nested_member_leaves(definition: "StructDef", path: str
                         ) -> tuple[tuple[str, str], ...]:
    """Every integer slot under one whole nested member, in declaration order.

    ``r.tl`` on a four-slot ``Rect`` is its first two slots; the tuple keeps
    each slot's own path fragment (``x``) with its integer type so generated C
    copies the exact leaves, never a guessed C sub-object.
    """
    prefix = path + "."
    return tuple((leaf_path[len(prefix):], leaf_type)
                 for leaf_path, leaf_type in definition.leaves
                 if leaf_path.startswith(prefix))


def nested_member_suffix(path: str) -> str:
    """One C identifier fragment for a whole nested member path (r.tl -> tl)."""
    return path.replace(".", "__")


def gather_name(struct_name: str, path: str) -> str:
    """The generated C helper that reads one whole nested member by value."""
    return f"htmlk_gather_{struct_name}_{nested_member_suffix(path)}"


def scatter_name(struct_name: str, path: str) -> str:
    """The generated C helper that writes one whole nested member by value."""
    return f"htmlk_scatter_{struct_name}_{nested_member_suffix(path)}"


def nested_member_source(struct_name: str, path: str, parent: str) -> str:
    """One whole nested member as a C value, read from its parent object.

    ``parent`` is the lvalue that holds the struct (a variable or one checked
    array element), so the index is evaluated exactly once here and the helper
    copies each leaf slot by name. No C sub-object is assumed, so this works
    for a member nested any number of levels deep.
    """
    return f"{gather_name(struct_name, path)}(&({parent}))"


def nested_member_helpers(structs: dict[str, "StructDef"]) -> list[str]:
    """The generated C helpers that carry one whole nested member as a value.

    A value struct is a flat record of 8-byte slots, so ``r.tl`` is not a C
    sub-object and C's own aggregate assignment cannot move it. Two helpers per
    nested member do it by name instead: ``htmlk_gather_Rect_tl`` reads the
    member's slots into ``struct htmlk_struct_Point`` and
    ``htmlk_scatter_Rect_tl`` writes a value back into those same slots. Both
    walk the flattened table the front end already built, so the copy never
    guesses a layout, holds at any nesting depth and keeps value semantics.

    They are ``static inline``, which also keeps a member nobody copies from
    producing an unused-function warning under ``-Werror``.
    """
    lines: list[str] = []
    for definition in structs.values():
        for path, member_type in definition.paths.items():
            if member_type in INT_TYPES or member_type not in structs:
                continue
            leaves = nested_member_leaves(definition, path)
            if not leaves:  # pragma: no cover - flatten_structs guarantees slots
                continue
            lines.append(f"/* M2-UX25: {definition.name}.{path} as one "
                         f"{member_type} value. */")
            lines.append(f"static inline struct htmlk_struct_{member_type} "
                         f"{gather_name(definition.name, path)}"
                         f"(const struct htmlk_struct_{definition.name} *source) {{")
            lines.append(f"  struct htmlk_struct_{member_type} value;")
            for suffix, _leaf_type in leaves:
                lines.append(f"  value.{struct_member(suffix)} = "
                             f"source->{struct_member(f'{path}.{suffix}')};")
            lines += ["  return value;", "}"]
            lines.append(f"static inline void "
                         f"{scatter_name(definition.name, path)}"
                         f"(struct htmlk_struct_{definition.name} *target, "
                         f"struct htmlk_struct_{member_type} value) {{")
            for suffix, _leaf_type in leaves:
                lines.append(f"  target->{struct_member(f'{path}.{suffix}')} = "
                             f"value.{struct_member(suffix)};")
            lines.append("}")
    return lines


def struct_eq_name(struct_name: str) -> str:
    """The generated C helper that compares two values of one declared struct."""
    return f"htmlk_struct_eq_{struct_name}"


def struct_equality_helpers(structs: dict[str, "StructDef"]) -> list[str]:
    """The generated C helpers that compare two whole struct values.

    Every write stores one canonical 64-bit slot form, so two values are equal
    exactly when every slot is bit-identical. One comparison is one call with
    two by-value arguments, as a struct parameter already is: each operand is
    built once and no aggregate ABI is implied.
    """
    lines: list[str] = []
    for definition in structs.values():
        lines.append(f"/* M2-UX26: equality of one {definition.name} value, "
                     f"slot by slot. */")
        lines.append(f"static inline int {struct_eq_name(definition.name)}"
                     f"(struct htmlk_struct_{definition.name} left, "
                     f"struct htmlk_struct_{definition.name} right) {{")
        tests = [f"(left.{struct_member(path)} == right.{struct_member(path)})"
                 for path, _typ in definition.leaves]
        lines += ["  return " + "\n         && ".join(tests) + ";", "}"]
    return lines


def struct_cycle_error(chain: tuple[str, ...]) -> str:
    """A value struct that contains itself has no finite slot table."""
    return ("a struct type cannot contain itself by value: "
            + " -> ".join(chain)
            + "; a value struct nests as its fields' slots, so give one of "
              "these structs integer fields instead")


def struct_store(typ: str, value: str) -> str:
    """Store a checked value into a struct field's canonical 64-bit slot.

    Every field keeps one 8-byte slot holding the value's canonical form:
    unsigned values zero-extended, signed values sign-extended, bool 1 or 0.
    Both the C path and the direct machine-code path use that one layout, so a
    field read/write pair is identical on every target.
    """
    if typ in SIGNED_TYPES:
        return f"(uint64_t)(int64_t)({value})"
    return f"(uint64_t)({value})"


def struct_load(typ: str, raw: str) -> str:
    """Read a struct field's canonical slot as a C value of its own type."""
    if typ == "i32":
        return f"htmlk_from_bits_i32((uint32_t)({raw}))"
    if typ == "i64":
        return f"htmlk_from_bits_i64({raw})"
    if typ == "u32":
        return f"((uint32_t)({raw}))"
    return f"({raw})"


def c_declaration(kind: str, name: str) -> str:
    """The C declaration of one local or parameter of an internal type name.

    A scalar keeps its fixed-width type; a struct value keeps the canonical
    ``struct htmlk_struct_Name`` type, so the generated C copies exactly the
    slots a value struct owns, by value, at every call.
    """
    struct_name = struct_details(kind)
    if struct_name is not None:
        return f"struct htmlk_struct_{struct_name} {name}"
    return f"{c_type(kind)} {name}"


def array_element(symbol: str, index_c: str, length: int) -> str:
    """One bounds-checked array element, shared by loads and stores."""
    return (f"{symbol}[htmlk_checked_index((uint64_t)({index_c}), "
            f"UINT64_C({length}))]")


def set_target(node: Node) -> tuple[str, str | None, str | None]:
    """Split a <set> target into a base name, an optional index and a field.

    Accepted spellings are ``name``, ``name.field``, ``name[index]`` and
    ``name[index].field``. The index keeps its source text and is type-checked
    by the same expression checker as every other index, so an arbitrary index
    costs no new grammar. ``parse_set_target`` is the only parser of this
    spelling; the parser uses it to reject a malformed name before code
    generation.
    """
    parsed = parse_set_target(node.attrs["name"])
    if parsed is None:  # pragma: no cover - the parser rejects this earlier
        fail(node, SET_NAME_ERROR.format(name=node.attrs["name"]))
    return parsed


SET_NAME_ERROR = ("invalid variable name {name!r}; use a name, a struct field "
                  "name.field (nested: name.inner.field), or an array element "
                  "name[index].field")


def parse_set_target(text: str) -> tuple[str, str | None, str | None] | None:
    """Return (base, index source, field) or None when the target is malformed."""
    depth = 0
    field_at = -1
    for position, character in enumerate(text):
        if character == "[":
            depth += 1
        elif character == "]":
            depth -= 1
            if depth < 0:
                return None
        elif character == "." and depth == 0:
            # Split at the first top-level dot: the head is the base (name or
            # name[index]) and the field is the whole dotted member path.
            field_at = position
            break
    if depth != 0:
        return None
    head = text if field_at < 0 else text[:field_at]
    field = None if field_at < 0 else text[field_at + 1:]
    index: str | None = None
    if head.endswith("]"):
        opened = head.find("[")
        if opened <= 0:
            return None
        index = head[opened + 1:-1]
        head = head[:opened]
    if "[" in head or "]" in head or not head:
        return None
    if not NAME.fullmatch(head) or keyword.iskeyword(head):
        return None
    if field is not None:
        # One dotted path of member names: p.x, p.inner.x, pts[i].inner.x. Each
        # component is one declared member, so the split itself adds no grammar.
        parts = field.split(".")
        if (len(parts) > MAX_STRUCT_DEPTH
                or not all(NAME.fullmatch(part) and not keyword.iskeyword(part)
                           for part in parts)):
            return None
    if index is not None and not index.strip():
        return None
    return head, index, field


class KernelParser(HTMLParser):
    def __init__(self, target: str = "kernel") -> None:
        super().__init__(convert_charrefs=True)
        self.target = target
        self.stack: list[Node] = []
        self.root_seen = False
        self.boot_seen = False
        self.halted = False
        self.program: list[Node] = []
        self.functions: list[Node] = []
        self.structs: list[Node] = []
        self.struct_declarations = 0
        self.nodes = 0
        self.saw_print = False
        self.array_declarations = 0
        self.bytes_declarations = 0
        self.source_lines: list[str] = []
        self.root_form = "kernel"
        self.implicit_main = False
        # Node id -> innermost <if> a chain element belongs to.
        self.chain_target: dict[int, Node] = {}
        # <switch> expression temporaries get a deterministic unique name.
        self.switch_counter = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line, col = self.getpos()
        pairs = {k: v for k, v in attrs}
        # Normalize surface aliases into the original checked statement tree.
        # The for node retains its source tag for the local index binding.
        canonical = TAG_ALIASES.get(tag, tag)
        # The original spelling owns the table row when it has one (<for>,
        # <main>, <program> keep their own attributes); only a pure alias such
        # as <elif> borrows the canonical row.
        table_tag = tag if tag in CHILDREN else canonical
        node = Node(canonical, pairs, line, col, source_tag=tag)
        parent = self.stack[-1].tag if self.stack else None
        source_parent = self.stack[-1].source_tag if self.stack else None
        # An <elseif> body holds the same statements as an <if> body; only the
        # element itself is new, so children are checked against "if". A
        # <case>/<default> body is an ordinary statement block too, so a branch
        # written inside one follows the same placement rules.
        parent = {"elseif": "if", "case": "if", "default": "if"}.get(parent, parent)
        # Direct program statements are an implicit entrypoint, never a kernel
        # entrypoint. Do not permit mixing direct statements with explicit main
        # or functions (keep the short form deliberately unambiguous).
        direct = (source_parent == "program" and canonical in CHILDREN
                  and "onboot" in CHILDREN[canonical])
        if direct:
            if (self.boot_seen and not self.implicit_main) or self.functions:
                fail(node, "implicit program statements cannot mix with <main> or <function>")
            if not self.implicit_main:
                self.nodes += 1  # count the implicit entrypoint too
            self.implicit_main = self.boot_seen = True
            parent = "onboot"
        if source_parent == "program" and self.implicit_main and tag in {"main", "function"}:
            fail(node, "implicit program statements cannot mix with <main> or <function>")
        if tag in {"program", "main"}:
            if not ((tag == "program" and source_parent is None) or
                    (tag == "main" and source_parent == "program")):
                fail(node, f"<{tag}> is not allowed under <{source_parent}>")
        elif (tag == "onboot" and source_parent == "program") or (
                table_tag not in CHILDREN or parent not in CHILDREN[table_tag]):
            fail(node, f"<{tag}> is not allowed under <{source_parent}>")
        # A flat branch chain lowers into the existing <if>/<else> tree here,
        # so the C backend, the typed IR and every native backend agree by
        # construction: no second conditional form exists below the parser.
        if canonical == "elseif":
            self.chain_target[id(node)] = self._chain_head(node)
        elif canonical == "else" and parent != "if":
            self.chain_target[id(node)] = self._chain_head(node)
        elif canonical == "else" and self._continues_chain(parent):
            # <if> body: <else> is either this <if>'s alternative or the end of
            # a chain that started as a sibling; a chain wins when one exists,
            # because that is the nearest preceding <if> (as in C and Python).
            self.chain_target[id(node)] = self._chain_head(node)
        inside_function = any(item.tag == "function" for item in self.stack)
        if self.halted and (direct or any(item.tag == "onboot" for item in self.stack)):
            fail(node, "no statements are allowed after <halt/>")
        if tag == "return" and not inside_function:
            fail(node, "<return> is only allowed inside a <function>")
        if tag in {"break", "continue"} and not any(item.tag in {"repeat", "while"} for item in self.stack):
            fail(node, f"<{tag}> requires an enclosing <repeat> or <while>")
        if len(pairs) != len(attrs):
            fail(node, f"duplicate attributes on <{tag}>")
        if table_tag == "print" and "text" in pairs:
            # There is no text= attribute on <print>: the literal goes in the
            # element body so HTML entities and UTF-8 text stay natural.
            fail(node, PRINT_TEXT_ATTR_ERROR)
        # A bare allowed name such as <print value> carries no value at all;
        # name it instead of a generic summary with empty unknown/missing lists.
        valueless = sorted(name for name, value in pairs.items()
                           if value is None and name in ALLOWED[table_tag])
        if len(valueless) == 1:
            name = valueless[0]
            fail(node, f"missing value for attribute {name!r} on <{tag}>; "
                       f'write {name}="..."')
        if valueless:
            fail(node, "missing values for attributes "
                       + ", ".join(repr(name) for name in valueless) + f" on <{tag}>")
        unknown = set(pairs) - ALLOWED[table_tag]
        required = REQUIRED.get(table_tag, set())
        if table_tag == "while" and self.target == "linux":
            # Linux loops run until their guard is false: max= is optional
            # and, when written, stays a compile-time iteration cap.
            required = required - {"max"}
        missing = required - set(pairs)
        if unknown or missing:
            fail(node, f"invalid attributes on <{tag}>; unknown={sorted(unknown)}, missing={sorted(missing)}")
        if canonical == "kernel":
            if self.root_seen:
                fail(node, "only one x86_64 <kernel> or <program> root is supported")
            if pairs.get("arch", "x86_64") != "x86_64":
                fail(node, f"unsupported <{tag}> arch {pairs['arch']!r}; "
                           "only x86_64 is supported")
            self.root_seen = True
            self.root_form = tag
        elif canonical == "onboot":
            if self.boot_seen:
                fail(node, "only one <onboot> is allowed")
            self.boot_seen = True
        elif tag == "function":
            if validate_name(node) in SCALAR_TYPES:
                fail(node, "type names are reserved: u32/u64/i32/i64/bool cannot "
                           "name a <function> or <struct>")
            returned = pairs["returns"]
            if returned == BYTES_TYPE:
                fail(node, "bytes is not a function return type: declare "
                           '<let name="s" type="bytes" length="64"/> inside the '
                           "function that uses it")
            if returned not in SCALAR_TYPES:
                # A struct return type is resolved in finish(), because a
                # <struct> may be declared after the function that returns it.
                if re.fullmatch(r"[ui][0-9]{1,3}", returned):
                    fail(node, "only returns=u32/u64/i32/i64/bool is implemented; "
                               "other widths need an explicit conversion")
                if not NAME.fullmatch(returned) or keyword.iskeyword(returned):
                    fail(node, "returns= takes u32/u64/i32/i64, bool or a declared "
                               "<struct> name")
        elif tag == "struct":
            name = validate_name(node)
            if name in SCALAR_TYPES:
                fail(node, "type names are reserved: u32/u64/i32/i64/bool cannot "
                           "name a <function> or <struct>")
            self.struct_declarations += 1
            if self.struct_declarations > MAX_STRUCTS:
                fail(node, f"at most {MAX_STRUCTS} <struct> definitions are supported")
        elif tag == "field":
            validate_name(node)
            if pairs["type"] == BYTES_TYPE:
                fail(node, "a bytes buffer cannot be a struct field: declare "
                           '<let name="s" type="bytes" length="64"/> in the '
                           "function that uses it")
            if pairs["type"] not in SCALAR_TYPES:
                # A struct field type is resolved in finish(), because a
                # <struct> may be declared after the struct that nests it.
                declared = pairs["type"]
                if (re.fullmatch(r"[ui][0-9]{1,3}", declared)
                        or not NAME.fullmatch(declared) or keyword.iskeyword(declared)):
                    fail(node, "field type must be u32/u64/i32/i64, bool or a "
                               "declared <struct> name")
        elif tag == "let":
            validate_name(node)
            declared = pairs.get("type")
            if "count" in pairs:
                if self.target != "linux": fail(node, BYTES_COUNT_LINUX_ONLY)
                count_name = pairs["count"]
                if (not NAME.fullmatch(count_name) or keyword.iskeyword(count_name)
                        or count_name in BOOL_LITERALS):
                    fail(node, f'<let> count= must be the plain name of a declared '
                               f'u64 variable (got {count_name!r}); write count="n"')
            if declared == BYTES_TYPE:
                if self.target != "linux":
                    fail(node, BYTES_LINUX_ONLY)
                if "length" not in pairs:
                    fail(node, "bytes buffer requires length=: write "
                               '<let name="s" type="bytes" length="64"/>')
                if "value" in pairs:
                    if "text" in pairs:
                        fail(node, BYTES_VALUE_TEXT_ERROR)
                    fail(node, "a bytes buffer is zero-initialised and takes no "
                               "value=; write bytes with <store name=\"s\" "
                               'index="i" value="65"/> or initialise it with text="..."')
                size = pairs["length"]
                if (not size.isascii() or not size.isdecimal()
                        or len(size) > 5 or not 1 <= int(size) <= MAX_BYTES_LENGTH):
                    fail(node, "bytes length must be a decimal integer between 1 "
                               f"and {MAX_BYTES_LENGTH} (got {size!r})")
                if "text" in pairs:
                    # Decode and check the UTF-8 byte count, not characters.
                    bytes_text_size(node)
                elif "count" in pairs:
                    fail(node, LET_COUNT_REQUIRES_TEXT)
                self.bytes_declarations += 1
                if self.bytes_declarations > MAX_BYTES_DECLS:
                    fail(node, f"at most {MAX_BYTES_DECLS} bytes buffers are "
                               f"supported (this program declares "
                               f"{self.bytes_declarations})")
            else:
                if "count" in pairs:
                    fail(node, LET_COUNT_ERROR)
                if "text" in pairs:
                    fail(node, LET_TEXT_ERROR)
                if "length" in pairs:
                    fail(node, "length= is only valid with type=\"bytes\"; "
                               f'write <let name="{node.attrs["name"]}" '
                               'type="bytes" length="64"/>')
                if declared is not None and declared not in SCALAR_TYPES:
                    if re.fullmatch(r"[ui][0-9]{1,3}", declared):
                        fail(node, "only type=u32/u64/i32/i64/bool is implemented")
                    if not NAME.fullmatch(declared) or keyword.iskeyword(declared):
                        fail(node, f"invalid type {declared!r}; use u32/u64/i32/i64, "
                                   "bool or a declared <struct> name")
                if declared is None and "value" not in pairs:
                    fail(node, "<let> requires value= or a struct type=")
                if declared in SCALAR_TYPES and "value" not in pairs:
                    fail(node, f"<let> of scalar type {declared!r} requires value=; "
                               "only a declared struct type is zero-initialised")
        elif tag == "array":
            validate_name(node)
            if "values" in pairs:
                if "length" in pairs:
                    fail(node, "array values and length are mutually exclusive")
                values = [v.strip() for v in pairs["values"].split(",")]
                if not 1 <= len(values) <= MAX_ARRAY_LENGTH or any(
                    not re.fullmatch(r"-?[0-9]{1,20}", v) for v in values
                ):
                    # The count is part of the message: an agent that wrote 101
                    # values needs the headroom (101 - 64) to plan a split, not
                    # only the rule it broke.
                    fail(node, "array values require 1..64 decimal integer "
                               f"literals (this list has {len(values)})")
                pairs["type"] = pairs.get("type", "i64" if any(v.startswith("-") for v in values) else "u64")
                pairs["length"] = str(len(values))
                # Store canonical decimal spelling; Python AST rejects leading zeros.
                pairs["values"] = ",".join(str(int(v)) for v in values)
            elif not {"type", "length"} <= pairs.keys():
                fail(node, "array requires type and length, or values with optional type")
            if pairs["type"] == BOOL_TYPE:
                # A bool has no numeric literal list and no element width: keep
                # one named gap instead of inventing a second slot layout.
                fail(node, "bool is not an array element type; keep one <let "
                           'type="bool"> per flag, or store 0/1 in <array '
                           'type="u64"> and compare a[i] with 1')
            if pairs["type"] == BYTES_TYPE:
                fail(node, "bytes is not an array element type: declare a fixed "
                           'byte buffer with <let name="s" type="bytes" '
                           'length="64"/> and write it with <store')
            if pairs["type"] not in INT_TYPES:
                # A struct element type is a declared <struct> name. The name is
                # resolved after the whole document is read, because a <struct>
                # may be declared after the code that uses it.
                declared = pairs["type"]
                if re.fullmatch(r"[ui][0-9]{1,3}", declared) or not NAME.fullmatch(declared) \
                        or keyword.iskeyword(declared):
                    fail(node, "array type must be u32/u64/i32/i64 or a declared "
                               "<struct> name")
                if "values" in pairs:
                    fail(node, f"a struct array ({declared}) needs length= and no "
                               "values=; every element is a zero-initialised "
                               "struct value")
            size = pairs["length"]
            if not size.isascii() or not size.isdecimal() or len(size) > 3 or not 1 <= int(size) <= MAX_ARRAY_LENGTH:
                fail(node, "array length must be a decimal integer between 1 and "
                           f"{MAX_ARRAY_LENGTH} (got {size!r})")
            self.array_declarations += 1
            if self.array_declarations > MAX_ARRAY_DECLS:
                fail(node, f"at most {MAX_ARRAY_DECLS} bounded arrays are supported "
                           f"(this program declares {self.array_declarations})")
        elif tag == "print":
            if "newline" in pairs:
                if pairs["newline"] not in ("true", "false"):
                    fail(node, PRINT_NEWLINE_ERROR.format(value=pairs["newline"]))
                if pairs["newline"] == "false" and self.target == "user":
                    fail(node, PRINT_NEWLINE_USER_ERROR)
            if "length" in pairs:
                if self.target != "linux":
                    fail(node, BYTES_LINUX_ONLY)
                if "value" not in pairs:
                    fail(node, "bytes print requires value= naming the buffer: "
                               '<print value="s" length="n"/>')
        elif tag == "case":
            # Placement is checked by CHILDREN; the value must be a literal that
            # the switch compares against, not a second expression.
            if case_literal(node.attrs["value"]) is None:
                fail(node, CASE_VALUE_ERROR.format(text=node.attrs["value"]))
        elif tag == "input":
            validate_name(node)
            if self.target != "linux":
                fail(node, INPUT_LINUX_ONLY)
            declared = pairs["type"]
            if declared == BYTES_TYPE:
                fail(node, INPUT_BYTES_ERROR)
            if declared not in SCALAR_TYPES:
                fail(node, INPUT_TYPE_ERROR.format(value=declared))
            if "arg" in pairs:
                arg = pairs["arg"]
                if (not re.fullmatch(r"[1-9][0-9]{0,9}", arg)
                        or int(arg) > INPUT_ARG_LIMIT):
                    fail(node, INPUT_ARG_ERROR.format(value=arg))
        elif tag == "read":
            if self.target != "linux":
                fail(node, READ_LINUX_ONLY)
            for attr in ("into", "count", "eof"):
                if attr in pairs:
                    value = pairs[attr]
                    if (not NAME.fullmatch(value) or keyword.iskeyword(value)
                            or value in BOOL_LITERALS):
                        fail(node, read_attr_name_error(attr, value))
            mode = pairs["mode"]
            if mode not in READ_MODES:
                fail(node, READ_MODE_ERROR.format(value=mode))
        elif tag in {"set", "store"}:
            if tag == "store":
                validate_name(node)
            else:
                # <set> names one variable, one struct field (name.field) or one
                # field of one struct array element (name[index].field).
                if parse_set_target(node.attrs["name"]) is None:
                    fail(node, SET_NAME_ERROR.format(name=node.attrs["name"]))
        elif tag == "halt" and "code" in pairs:
            # M5-F4: bounded numeric user exit status. The backend rejects
            # the attribute on kernel/Linux targets, never silently ignores.
            value = pairs["code"]
            if not (value.isascii() and value.isdecimal() and
                    len(value) <= 3 and 0 <= int(value) <= 255):
                fail(node, "halt code must be a decimal integer between 0 and 255")
        elif tag == "for":
            validate_name(node)
            start, end = pairs["from"], pairs["to"]
            if any(not re.fullmatch(r"[0-9]{1,20}", v) for v in (start, end)):
                fail(node, "for from/to must be unsigned decimal integer literals")
            first, last = int(start), int(end)
            loop_limit = (MAX_LINUX_LOOP_TIMES if self.target == "linux"
                          else MAX_LOOP_TIMES)
            if not 0 <= first <= last <= UINT64_MAX:
                fail(node, "for requires ascending inclusive u64 bounds and at most "
                           f"{loop_limit} iterations (got from={first} to={last})")
            if last - first + 1 > loop_limit:
                fail(node, "for requires ascending inclusive u64 bounds and at most "
                           f"{loop_limit} iterations (from={first} to={last} "
                           f"spans {last - first + 1}, "
                           f"{last - first + 1 - loop_limit} over the limit)")
            # Reuse every existing repeat analysis; internal fields are not
            # accepted in source repeat attributes.
            pairs["from"] = str(first)
            pairs["times"] = str(last - first + 1)
        elif tag in {"repeat", "while"}:
            limit_attr = "times" if tag == "repeat" else "max"
            if limit_attr in pairs:
                count = pairs[limit_attr]
                loop_limit = (MAX_LINUX_LOOP_TIMES if self.target == "linux"
                              else MAX_LOOP_TIMES)
                digits = 10 if self.target == "linux" else 3
                if (not count.isascii() or not count.isdecimal()
                        or len(count) > digits):
                    fail(node, f"{tag} {limit_attr} must be a decimal integer "
                               f"between 0 and {loop_limit}")
                if int(count) > loop_limit:
                    fail(node, f"{tag} {limit_attr} must be between 0 and {loop_limit} "
                               f"(got {count})")
        self.nodes += 1
        if self.nodes > MAX_NODES or len(self.stack) + int(self.implicit_main) >= 16:
            fail(node, "source contains too many nodes or deeply nested elements")
        self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def _free_switch_name(self) -> str:
        """A temporary binding name no sibling declaration in this block uses."""
        used: set[str | None] = set()
        if self.stack:
            parent = self.stack[-1]
            used = {child.attrs.get("name") for child in parent.children}
            for part in parent.attrs.get("params", "").split(","):
                if part.strip():
                    used.add(part.split(":")[0].strip())
        while True:
            name = f"htmlk_switch_{self.switch_counter}"
            self.switch_counter += 1
            if name not in used:
                return name

    def _lower_switch(self, node: Node) -> Node:
        """Lower one <switch> into the <if>/<else> tree every backend already has.

        The subject expression is bound to one temporary <let> before the chain
        unless it is already a bare variable or literal, so a call or arithmetic
        subject is evaluated exactly once, as in C and Zig. Each <case> becomes
        one <if> comparing that subject with a literal and <default> becomes the
        final <else>, so no backend learns a second conditional form.
        """
        expr = node.attrs["expr"]
        cases: list[Node] = []
        values: dict[int, int] = {}
        default: Node | None = None
        seen: dict[int, Node] = {}
        for child in node.children:
            if child.tag == "case":
                if default is not None:
                    fail(child, "<case> cannot follow the final <default>; put "
                               "every <case> before the <default> that ends "
                               "the switch")
                value = case_literal(child.attrs["value"])
                assert value is not None  # rejected when the element was opened
                if value in seen:
                    fail(child, f"duplicate <case> value "
                               f"{child.attrs['value'].strip()} in one <switch>; "
                               "every case value must be different, as in C and Zig")
                seen[value] = child
                cases.append(child)
                values[id(child)] = value
            elif child.tag == "default":
                if default is not None:
                    fail(child, "a <switch> may contain at most one <default>")
                default = child
        if not cases:
            fail(node, "a <switch> needs at least one <case>; write "
                       '<case value="..."> or use <if>/<elseif>')
        if len(cases) > MAX_SWITCH_CASES:
            fail(node, f"a <switch> supports at most {MAX_SWITCH_CASES} <case> "
                       "elements, which also bounds the lowered branch depth")
        if SIMPLE_SWITCH_EXPR.match(expr.strip()):
            subject = expr.strip()
        else:
            subject = self._free_switch_name()
            self.stack[-1].children.append(
                Node("let", {"name": subject, "value": expr}, node.line,
                     node.col, source_tag="let"))
            self.nodes += 1
        branch: list[Node] | None = (default.children if default is not None else None)
        head: Node | None = None
        for case in reversed(cases):
            children = list(case.children)
            if branch is not None:
                children.append(Node("else", {}, case.line, case.col, branch,
                                     source_tag="else"))
                self.nodes += 1
            head = Node("if", {"test": f"({subject}) == ({str(values[id(case)])})"},
                        case.line, case.col, children, source_tag="if",
                        lowered=True)
            branch = [head]
        assert head is not None
        if self.nodes > MAX_NODES:
            fail(node, "source contains too many nodes after lowering a <switch>")
        return head

    def _chain_tail(self, node: Node) -> Node:
        """Innermost <if> of the chain that starts at this <if> element.

        Only synthetic branches are followed, so an <else> body that happens to
        hold exactly one user-written <if> is never mistaken for a chain.
        """
        while (node.tag == "if" and node.children and
               node.children[-1].tag == "else" and
               node.children[-1].desugared and
               len(node.children[-1].children) == 1 and
               node.children[-1].children[0].tag == "if"):
            node = node.children[-1].children[0]
        return node

    def _continues_chain(self, parent: str | None) -> bool:
        """True when this <else> closes a sibling <elseif> chain.

        Inside an <if> body, <else> keeps its original meaning (this <if>'s
        alternative) unless an <elseif> chain was actually opened there, which
        is the nearest preceding <if> rule C and Python readers expect.
        """
        if parent != "if":
            return False
        siblings = self.stack[-1].children
        return bool(siblings and siblings[-1].tag == "if" and
                    self._chain_tail(siblings[-1]).source_tag in {"elseif", "elif"})

    def _chain_head(self, node: Node) -> Node:
        """Check branch placement and return the <if> this element continues.

        A flat <else> is accepted here on purpose. Without an <elseif> before
        it, `<if>...</if><else>...</else>` can only mean that <if>'s
        alternative, so refusing it would reject an unambiguous source; the
        older nested spelling keeps working beside it.
        """
        siblings = self.stack[-1].children if self.stack else []
        previous = siblings[-1] if siblings else None
        if previous is not None and previous.tag == "else":
            if node.tag == "else":
                fail(node, "the branch before this <else> already ends with "
                           "<else>; remove the duplicate <else>")
            fail(node, f"an <{node.source_tag}> cannot follow a final <else>; "
                       "put every <elseif> before the <else> that closes the branch")
        if previous is None or previous.tag != "if":
            if node.tag == "else":
                fail(node, "a top-level <else> must directly follow an </if>, "
                           "</elseif> or </elif> in the same block")
            fail(node, CHAIN_NEEDS_HEAD.format(tag=node.source_tag))
        if previous.lowered:
            fail(node, f"an <{node.source_tag}> cannot continue a <switch>; "
                       "put at most one final <default> inside that switch")
        tail = self._chain_tail(previous)
        if tail.children and tail.children[-1].tag == "else":
            if node.tag == "else":
                fail(node, "the branch before this <else> already ends with "
                           "<else>; remove the duplicate <else>")
            fail(node, f"an <{node.source_tag}> cannot follow a final <else>; "
                       "put every <elseif> before the <else> that closes the branch")
        return tail

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack[-1].source_tag != tag:
            line, col = self.getpos()
            raise CompileError(f"line {line}, column {col + 1}: unexpected closing tag </{tag}>")
        node = self.stack.pop()
        if tag == "print":
            value = "".join(node.text)
            if "value" in node.attrs:
                if value:
                    fail(node, "<print value=\"...\"/> cannot contain text")
            elif not value or len(value.encode("utf-8")) > 4096:
                fail(node, "<print> must contain 1..4096 UTF-8 bytes")
            self.saw_print = True
        elif node.text:
            fail(node, f"text is only permitted inside <print>, not <{tag}>")
        if tag == "struct":
            if not node.children:
                fail(node, f"<struct> requires at least one <field>")
            if len(node.children) > MAX_STRUCT_FIELDS:
                fail(node, f"<struct> supports at most {MAX_STRUCT_FIELDS} fields")
            seen_fields: set[str] = set()
            for field in node.children:
                field_name = field.attrs["name"]
                if field_name in seen_fields:
                    fail(field, f"field {field_name!r} is already defined in "
                                f"struct {node.attrs['name']!r}")
                seen_fields.add(field_name)
            self.structs.append(node)
        if tag in {"if", "elseif", "elif"}:
            else_positions = [i for i, child in enumerate(node.children)
                              if child.tag == "else"]
            if len(else_positions) > 1:
                fail(node, f"<{tag}> may contain at most one <else>")
            if else_positions and else_positions[0] != len(node.children) - 1:
                fail(node, f"<else> must be the final child of <{tag}>")
        if tag == "program" and self.implicit_main:
            self.program = [child for child in node.children if child.tag != "struct"]
        elif node.tag == "onboot":
            self.program = node.children
        elif tag == "function":
            if not node.children or node.children[-1].tag != "return":
                fail(node, '<function> must end with a top-level <return value="..."/>')
            self.functions.append(node)
            if len(self.functions) > MAX_FUNCTIONS:
                fail(node, f"at most {MAX_FUNCTIONS} functions are supported")
        elif tag == "halt":
            self.halted = True
        if tag == "switch":
            node = self._lower_switch(node)
        target = self.chain_target.pop(id(node), None)
        if target is not None:
            # <elseif> becomes the <if> of a synthetic <else> branch, and a
            # statement-level <else> closes the chain it was opened from.
            if node.tag == "elseif":
                node.tag = "if"
                wrapper = Node("else", {}, node.line, node.col, [node],
                               source_tag="else")
                wrapper.desugared = True
                target.children.append(wrapper)
            else:
                node.desugared = True
                target.children.append(node)
        elif self.stack:
            self.stack[-1].children.append(node)
            if tag == "array" and "values" in node.attrs:
                values = node.attrs.pop("values").split(",")
                self.nodes += len(values)
                if self.nodes > MAX_NODES:
                    fail(node, "source contains too many nodes after array initialization")
                self.stack[-1].children.extend(
                    Node("store", {"name": node.attrs["name"], "index": str(i), "value": value},
                         node.line, node.col, source_tag="store")
                    for i, value in enumerate(values)
                )

    def handle_data(self, data: str) -> None:
        if self.stack and self.stack[-1].tag == "print":
            self.stack[-1].text.append(data)
        elif data.strip():
            line, col = self.getpos()
            raise CompileError(f"line {line}, column {col + 1}: text is only allowed inside <print>")

    def handle_comment(self, data: str) -> None:
        # HTMLParser calls handle_comment for malformed <!bogus> too.
        line, col = self.getpos()
        offset = sum(len(part) + 1 for part in self.source_lines[:line - 1]) + col
        tail = "\n".join(self.source_lines)[offset:]
        if not tail.startswith("<!--") or "-->" not in tail:
            fail_at(line, col + 1, "only complete <!-- ... --> comments are supported")
        if self.stack and self.stack[-1].tag == "print":
            fail(self.stack[-1], "comments within <print> are not supported")

    def handle_decl(self, decl: str) -> None:
        line, col = self.getpos()
        fail_at(line, col + 1, "declarations / DOCTYPE are not valid kernel source")

    def handle_pi(self, data: str) -> None:
        line, col = self.getpos()
        fail_at(line, col + 1, "processing instructions are not valid kernel source")

    def unknown_decl(self, data: str) -> None:
        line, col = self.getpos()
        fail_at(line, col + 1, "unknown declarations are not valid kernel source")

    def finish(self) -> Program:
        if self.stack:
            # Report the innermost still-open element, which is where the
            # missing closing tag was expected.
            unclosed = self.stack[-1]
            root = "program" if self.root_form == "program" else "kernel"
            entry = "main" if root == "program" else "onboot"
            fail(unclosed, f"expected closed <{root}><{entry}>...</{entry}></{root}>; "
                           f"<{unclosed.source_tag}> is not closed")
        if not (self.root_seen and self.boot_seen):
            fail_at(1, 1, "expected a <kernel> or <program> root element with "
                          "<onboot> or <main>, e.g. <kernel><onboot>...</onboot></kernel>")
        if not self.saw_print:
            raise CompileError("at least one <print> is required")
        # Both branches are still parsed and type-checked. The bound counts
        # the largest possible path, not the sum of mutually exclusive paths.
        def enforce(node: Node, output: int, steps: int) -> None:
            # The Linux target lifts the static output cap along with the step
            # budget: a process writes to stdout and may print in a loop or an
            # unbounded <while> for as long as it runs. Kernel and Ring3 keep
            # MAX_OUTPUT_BYTES unchanged.
            if self.target != "linux" and output > MAX_OUTPUT_BYTES:
                fail(node, f"estimated output exceeds {MAX_OUTPUT_BYTES} bytes "
                           f"(worst case {output}: {output - MAX_OUTPUT_BYTES} over)")
            if self.target != "linux" and steps > MAX_RUNTIME_STEPS:
                fail(node, f"estimated work exceeds {MAX_RUNTIME_STEPS} steps "
                           f"(worst case {steps}: {steps - MAX_RUNTIME_STEPS} over)")
        estimate_bounds(self.program, enforce=enforce)
        structs: dict[str, StructDef] = {}
        for declaration in self.structs:
            struct_name = validate_name(declaration)
            if struct_name in structs:
                fail(declaration, f"struct {struct_name!r} is already defined")
            structs[struct_name] = StructDef(
                struct_name,
                tuple((field.attrs["name"], field.attrs["type"])
                      for field in declaration.children),
                declaration)
        flatten_structs(structs)
        funcs: dict[str, FunctionDef] = {}
        for fn in self.functions:
            name = validate_name(fn)
            if name in funcs:
                fail(fn, f"function {name!r} already defined")
            if name in structs:
                fail(fn, f"function {name!r} conflicts with struct {name!r}")
            raw = fn.attrs["params"].strip()
            parts = [] if not raw else [part.strip() for part in raw.split(",")]
            if len(parts) > MAX_FUNCTION_ARGS:
                fail(fn, f"function parameters exceed limit of {MAX_FUNCTION_ARGS}")
            params: list[str] = []
            types: dict[str, str] = {}
            for part in parts:
                bits = [bit.strip() for bit in part.split(":")]
                entered = (f"bad typed parameter {part!r}; expected "
                           "name:u32/u64/i32/i64, name:bool or name:StructName")
                if len(bits) != 2 or not NAME.fullmatch(bits[0]) or keyword.iskeyword(bits[0]):
                    fail(fn, entered)
                declared = bits[1]
                if declared == BYTES_TYPE:
                    fail(fn, "bytes is not a function parameter type: declare "
                             '<let name="s" type="bytes" length="64"/> inside '
                             "the function that uses it")
                if declared in SCALAR_TYPES:
                    param_type = declared
                elif declared in structs:
                    # A value struct parameter is passed by value: the callee
                    # owns a copy of every slot, exactly as C copies a struct.
                    param_type = struct_code(declared)
                elif re.fullmatch(r"[ui][0-9]{1,3}", declared):
                    fail(fn, entered)
                elif NAME.fullmatch(declared) and not keyword.iskeyword(declared):
                    fail(fn, f"unknown struct type {declared!r} in parameter "
                             f"{part!r}; declare <struct name=\"{declared}\"> first")
                else:
                    fail(fn, entered)
                if bits[0] in params:
                    fail(fn, f"duplicate parameter {bits[0]!r}")
                params.append(bits[0])
                types[bits[0]] = param_type
            # A top-level final return guarantees a value even when earlier
            # conditional branches or zero-iteration repeats do not execute.
            def check_return_order(nodes: list[Node]) -> None:
                # An <else> is a sibling marker within <if>, not a statement
                # executed after the then-branch. A branch ending in <return>
                # may legally have a following <else>.
                has_else = bool(nodes and nodes[-1].tag == "else")
                branch = nodes[:-1] if has_else else nodes
                for index, item in enumerate(branch):
                    if item.tag in {"return", "break", "continue"} and index + 1 != len(branch):
                        fail(item, f"statements after <{item.tag}> are unreachable")
                    if item.tag in {"if", "repeat", "while"}:
                        check_return_order(item.children)
                if has_else:
                    check_return_order(nodes[-1].children)
            check_return_order(fn.children)
            returned = fn.attrs["returns"]
            if returned in SCALAR_TYPES:
                return_type = returned
            elif returned in structs:
                # A struct return value is built by the callee and copied out of
                # the call, exactly as a struct parameter is copied into it.
                return_type = struct_code(returned)
            else:
                fail(fn, f"unknown struct type {returned!r} in returns=; "
                         "only returns=u32/u64/i32/i64 or a declared <struct> "
                         "name is implemented")
            funcs[name] = FunctionDef(name, tuple(params), fn.children[-1], fn,
                                      fn.children, types, return_type)
        check_struct_uses(self.program, structs)
        for function in funcs.values():
            check_struct_uses(function.body, structs)
        return Program(self.program, funcs, self.root_form, structs)


def check_struct_uses(nodes: list[Node], structs: dict[str, StructDef]) -> None:
    """Reject struct uses that the declaration table itself can settle.

    Scope resolution and field typing live in the two backends (both read the
    same table); this pass only answers the whole-document questions: does the
    named type exist, and is a struct array written without element values (a
    struct is zero-initialised, never built from a numeric literal list).
    """
    for node in nodes:
        if node.tag == "let":
            declared = node.attrs.get("type")
            if declared is not None and declared not in SCALAR_TYPES and declared != BYTES_TYPE:
                if declared not in structs:
                    fail(node, f"unknown struct type {declared!r}; "
                               f'declare <struct name="{declared}"> first')
        if node.tag == "array":
            declared = node.attrs.get("type")
            if declared is not None and declared not in INT_TYPES:
                if declared not in structs:
                    fail(node, f"unknown array element type {declared!r}; use "
                               "u32/u64/i32/i64 or a declared <struct> name")
                if "values" in node.attrs:  # pragma: no cover - rejected by open
                    fail(node, f"a struct array ({declared}) needs length= and no "
                               "values=; every element is zero-initialised")
        check_struct_uses(node.children, structs)


def estimate_bounds(nodes: list[Node], *, call_cost=None, enforce=None) -> tuple[int, int]:
    """Conservative path bound for output bytes and source-level work.

    The optional call_cost(node) is the sum of already type-checked direct
    callee costs in that statement's expressions, not its children.
    No constant condition, early return, break or short circuit is assumed.
    """
    output = steps = 0
    for node in nodes:
        tag = node.tag
        direct = call_cost(node) if call_cost is not None else 0
        nout, nsteps = 0, 1 + direct
        if tag == "print":
            # Every <print> form appends a trailing LF unless newline="false".
            tail = 1 if print_newline(node) else 0
            if "length" in node.attrs:
                size = node.attrs["length"]
                nout = (int(size) if size.isascii() and size.isdecimal()
                        else MAX_OUTPUT_BYTES + 1) + tail
            elif "value" in node.attrs:
                nout = 21 if tail else 20
            else:
                nout = len("".join(node.text).encode("utf-8")) + tail
        elif tag == "if":
            alternate = (node.children[-1] if node.children and
                         node.children[-1].tag == "else" else None)
            positive = node.children[:-1] if alternate else node.children
            aout, asteps = estimate_bounds(positive, call_cost=call_cost, enforce=enforce)
            bout, bsteps = (estimate_bounds(alternate.children, call_cost=call_cost, enforce=enforce)
                            if alternate else (0, 0))
            nout = max(aout, bout)
            nsteps += max(asteps, bsteps)
        elif tag in {"repeat", "while"}:
            nested_out, nested_steps = estimate_bounds(
                node.children, call_cost=call_cost, enforce=enforce)
            if tag == "repeat":
                count = int(node.attrs["times"])
            elif "max" in node.attrs:
                count = int(node.attrs["max"])
            else:
                # A Linux <while> with no max= runs until its guard is false.
                # Its static step count stays a one-pass lower bound (the
                # Linux target does not enforce the step budget), and printing
                # inside an unbounded loop has no finite static output bound.
                # The sentinel keeps the kernel/Ring3 output refusal while the
                # Linux target, which checks neither budget, accepts it.
                count = None
            if count is None:
                nout = 0 if nested_out == 0 else MAX_OUTPUT_BYTES + 1 + nested_out
                nsteps = 1 + 1 + direct + nested_steps
            else:
                nout = count * nested_out
                if tag == "while":
                    # The guard, including calls, may execute count times.
                    nsteps = 1 + count * (1 + direct + nested_steps)
                else:
                    nsteps += count * (nested_steps + (1 if node.source_tag == "for" else 0))
        output += nout
        steps += nsteps
        if enforce is not None:
            enforce(node, output, steps)
    return output, steps


def function_costs(functions: dict[str, FunctionDef],
                   calls_by_function: dict[str, dict[int, Counter[str]]],
                   *, target: str = "kernel") -> dict[str, int]:
    """Validate the call graph and expand calls at their source statements.

    Each checker records calls independently, keyed by the source node's
    identity. Multiplicity matters for work, but only distinct callees matter
    for depth. Branches and loops use the same estimate as the entry block.
    """
    costs: dict[str, tuple[int, int]] = {}

    def visit(name: str, chain: tuple[str, ...] = ()) -> tuple[int, int]:
        if name in chain:
            fail(functions[name].source_node,
                 "recursive function calls: " + " -> ".join((*chain, name)))
        if name not in costs:
            # Recursion and depth checks include zero-trip and unreachable calls.
            callees = {callee for calls in calls_by_function[name].values()
                       for callee in calls}
            children = {child: visit(child, (*chain, name)) for child in sorted(callees)}
            depth = 1 + max((height for _, height in children.values()), default=0)
            def call_cost(node):
                return sum(count * children[callee][0] for callee, count in
                           calls_by_function[name].get(id(node), {}).items())
            _, steps = estimate_bounds(functions[name].body, call_cost=call_cost)
            if target != "linux" and steps > MAX_RUNTIME_STEPS:
                fail(functions[name].source_node, "function invocation work limit exceeded")
            costs[name] = (steps, depth)
        if len(chain) + costs[name][1] > MAX_FUNCTION_DEPTH:
            fail(functions[name].source_node,
                 f"function call depth exceeds {MAX_FUNCTION_DEPTH}")
        return costs[name]

    for name in functions:
        visit(name)
    return {name: steps for name, (steps, _) in costs.items()}


def flatten_structs(structs: dict[str, StructDef]) -> None:
    """Give every declared struct its flattened leaf slot table (M2-UX24).

    A value struct nests by value: one struct's slot table is its members'
    tables in declaration order, where an integer member is one slot and a
    struct member contributes that struct's leaves under its own name. This is
    the only place nesting is expanded; both front halves and every backend
    then read one flat table of 8-byte slots, so a nested field costs exactly
    what a flat field costs and no backend grows a second aggregate shape.

    Refused here, before any code generation: a member of an undeclared struct
    type, a struct that contains itself by value (no finite slot table), a leaf
    deeper than ``MAX_STRUCT_DEPTH``, more than ``MAX_STRUCT_FIELDS`` leaves, and
    two member paths whose generated slot names would collide.
    """
    state: dict[str, int] = {}  # 1 = being built, 2 = finished

    def build(name: str, chain: tuple[str, ...]) -> None:
        if state.get(name) == 2:
            return
        definition = structs[name]
        if state.get(name) == 1:
            cycle = chain[chain.index(name):] + (name,)
            fail(definition.source_node, struct_cycle_error(cycle))
        state[name] = 1
        paths: dict[str, str] = {}
        leaves: list[tuple[str, str]] = []
        for member, text in definition.members:
            if text in SCALAR_TYPES:
                paths[member] = text
                leaves.append((member, text))
                continue
            inner = structs.get(text)
            if inner is None:
                fail(definition.source_node,
                     f"unknown struct type {text!r} in field {member!r} of "
                     f"struct {name!r}; field type must be u32/u64/i32/i64 "
                     f"or a declared <struct name=\"{text}\">")
            if state.get(text) != 2:
                build(text, (*chain, name))
            # Every intermediate member of the nested struct is reachable under
            # this member name too (c.b is a B inside a C inside a D).
            for inner_path, inner_type in structs[text].paths.items():
                paths[f"{member}.{inner_path}"] = inner_type
            paths[member] = text
            for path, leaf_type in structs[text].leaves:
                nested = f"{member}.{path}"
                if nested.count(".") + 1 > MAX_STRUCT_DEPTH:
                    fail(definition.source_node,
                         f"field {nested!r} of struct {name!r} nests "
                         f"{nested.count('.') + 1} structs deep; a value struct "
                         f"may nest at most {MAX_STRUCT_DEPTH} levels")
                paths[nested] = leaf_type
                leaves.append((nested, leaf_type))
        if len(leaves) > MAX_STRUCT_FIELDS:
            fail(definition.source_node,
                 f"struct {name!r} has {len(leaves)} field slots once nested "
                 f"structs are expanded; a value struct may hold at most "
                 f"{MAX_STRUCT_FIELDS} integer fields in total")
        slots: dict[str, str] = {}
        for path, _leaf_type in leaves:
            slot = struct_member(path)
            if slot in slots:
                fail(definition.source_node,
                     f"fields {slots[slot]!r} and {path!r} of struct {name!r} "
                     f"would share the generated slot name {slot!r}; rename one "
                     f"so every flattened field stays distinguishable")
            slots[slot] = path
        definition.leaves = tuple(leaves)
        definition.paths = paths
        state[name] = 2

    for struct_name in structs:
        build(struct_name, ())
    check_nested_helper_names(structs)


def check_nested_helper_names(structs: dict[str, StructDef]) -> None:
    """Refuse two nested members whose generated C helper names would collide.

    A whole nested member is copied by ``htmlk_gather_<Struct>_<path>`` (M2-UX25),
    where the path joins its parts with ``__``. Struct and field names may
    themselves contain underscores, so ``A.b__c`` and ``A_b.c`` would otherwise
    name one helper twice and fail inside the generated C, far from the source.
    The declaration is refused here instead, next to the struct that completed
    the collision.
    """
    used: dict[str, tuple[str, str]] = {}
    for definition in structs.values():
        for path, member_type in definition.paths.items():
            if member_type in INT_TYPES or member_type not in structs:
                continue
            name = gather_name(definition.name, path)
            first = used.get(name)
            if first is not None:
                fail(definition.source_node,
                     f"nested members {first[0]}.{first[1]} and "
                     f"{definition.name}.{path} would share the generated "
                     f"helper name {name!r}; rename one struct or field so "
                     f"every whole nested member stays distinguishable")
            used[name] = (definition.name, path)


def parse(source: str, *, target: str = "kernel") -> Program:
    if target not in ("kernel", "linux", "user"):
        raise CompileError(f"unknown compiler target {target!r}")
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise source_size_error()
    parser = KernelParser(target=target)
    parser.source_lines = source.split("\n")
    parser.feed(source)
    parser.close()
    return parser.finish()


def expression(source: str, node: Node, variables: set[str] | dict[str, str],
               *, boolean: bool = False,
               functions: dict[str, FunctionDef] | None = None,
               calls: list[str] | None = None,
               variable_types: dict[str, str] | None = None,
               expected_type: str | None = None,
               type_out: list[str] | None = None,
               structs: dict[str, StructDef] | None = None,
               struct_expected: str | None = None,
               index_only: int | None = None,
               index_label: str = "array",
               count_only: int | None = None,
               byte_store: bool = False) -> str:
    """Typecheck/emit arithmetic as C11 without overflowing signed C integers.

    Unsigned values use modulo-2**width; signed i32/i64 arithmetic uses the
    same bit-pattern wrap with explicit signed interpretation. Conversions
    between all four widths require i32(...), i64(...), u32(...) or u64(...).

    ``struct_expected`` names one declared struct (its symbolic
    ``struct:Name`` type): the expression must then be a whole struct value —
    a struct variable, a declared struct array element or a call that returns
    that struct — and the returned C text copies it by value. Without it a
    whole struct value is refused, because a struct is never a number.
    """
    if not source or len(source.encode("utf-8")) > 256:
        fail(node, "expression must contain 1..256 UTF-8 bytes")
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        fail(node, f"invalid expression {source!r}: {exc.msg}")
    if sum(1 for _ in ast.walk(tree)) > 64:
        fail(node, "expression too complex (over 64 AST nodes)")
    if byte_store:
        # A bytes <store> literal is checked before code generation: only a
        # runtime value keeps the low-8-bit truncation (v mod 256).
        constant = literal_constant_u64(tree.body)
        if constant is not None and not 0 <= constant <= 255:
            fail(node, BYTES_STORE_LITERAL_ERROR.format(value=constant))
    if expected_type is not None and expected_type not in SCALAR_TYPES:
        fail(node, f"unsupported expression type {expected_type!r}")
    types = variable_types or {}
    funcs = functions or {}
    struct_table = structs or {}
    literals = {"literal", "negative_literal"}
    signed = {"i32", "i64"}
    unsigned = {"u32", "u64"}

    def field_info(item: ast.Attribute) -> tuple[str, str, str, str, ast.AST | None]:
        """Resolve ``name.field``, ``name.inner.field`` or ``name[index].field``.

        Returns (base, struct name, dotted member path, field type, index
        expression or None). One dotted path is walked member by member through
        the declared table, so ``p.inner.x`` is one read of one 8-byte slot and
        a struct array element field is still one checked access: the index is
        checked by the same rules and guard as a scalar array element.
        """
        parts: list[str] = []
        head: ast.AST = item
        while isinstance(head, ast.Attribute):
            parts.append(head.attr)
            head = head.value
        parts.reverse()
        if isinstance(head, ast.Name):
            base, index = head.id, None
        elif isinstance(head, ast.Subscript):
            subscript = head
            if not isinstance(subscript.value, ast.Name):
                fail(node, "only a declared array can be indexed")
            base, index = subscript.value.id, subscript.slice
        else:
            fail(node, FIELD_ACCESS_ERROR)
        if base not in variables:
            fail(node, f"undefined variable {base!r}")
        declared = types.get(base, "")
        struct_name = struct_details(declared)
        if index is not None:
            detail = array_details(declared)
            if struct_name is not None or detail is None:
                fail(node, f"variable {base!r} is not an array; only an array "
                           f"element takes an index")
            struct_name = struct_details(detail[0])
            if struct_name is None:
                fail(node, f"array {base!r} holds {detail[0]} elements and no "
                           f"struct fields; read {base}[index]")
        if struct_name is None:
            fail(node, f"variable {base!r} is not a struct; field access needs "
                       f'<let name="{base}" type="StructName"/>')
        definition = struct_table.get(struct_name)
        if definition is None:  # pragma: no cover - the parser fills this table
            fail(node, f"unknown struct type {struct_name!r}")
        if len(parts) > MAX_STRUCT_DEPTH:
            fail(node, f"{base}.{'.'.join(parts)} nests deeper than "
                       f"{MAX_STRUCT_DEPTH} struct levels")
        shown = base if index is None else f"{base}[index]"
        path = ""
        member_type = ""
        for depth, part in enumerate(parts):
            path = part if not path else f"{path}.{part}"
            resolved = definition.member_type(path)
            if resolved is None:
                fail(node, struct_path_error(definition, path))
            member_type = resolved
            if member_type in SCALAR_TYPES:
                if depth != len(parts) - 1:
                    fail(node, leaf_not_struct_error(definition.name, path,
                                                     member_type, shown))
                break
            if depth == len(parts) - 1:
                # A whole nested member is a value of its declared struct type,
                # exactly like a struct variable: legal where a value of that
                # type belongs and not a number anywhere else (M2-UX25).
                break
        return base, struct_name, path, member_type, index

    def struct_argument(arg: ast.AST, name: str, param: str,
                        required: str) -> None:
        """Check one by-value struct argument and its value semantics.

        A value struct is copied into the parameter exactly as C copies a
        struct argument: the callee may read and write its own fields and the
        caller's value never changes. A whole variable is the short spelling; a
        whole *nested* member (``r.tl``) is accepted too, because it is one
        value of that declared struct type, and it is gathered slot by slot so
        no C sub-object is implied. A field or a number is never copied into a
        struct parameter implicitly.
        """
        if isinstance(arg, ast.Attribute):
            actual = kind(arg)
            if struct_details(actual) != required:
                fail(node, f"function {name!r} parameter {param!r} requires "
                           f"struct {required}; that member is "
                           f"{struct_details(actual) or actual}, not a whole "
                           f"{required} value")
            return
        if isinstance(arg, ast.Call):
            # A call that returns the struct is one value of that type, exactly
            # as it is for <let value="make()"/>, so it is passed by value here
            # instead of needing a named copy first (M2-UX26).
            actual = kind(arg)
            if struct_details(actual) != required:
                fail(node, f"function {name!r} parameter {param!r} requires "
                           f"struct {required}; that call returns "
                           f"{described_kind(actual)}, not a whole {required} "
                           f"value")
            return
        if not isinstance(arg, ast.Name):
            fail(node, f"function {name!r} parameter {param!r} takes a struct "
                       f"{required} value; pass a {required} variable")
        base = arg.id
        if base not in variables:
            fail(node, f"undefined variable {base!r}")
        actual = struct_details(types.get(base, ""))
        if actual != required:
            fail(node, f"function {name!r} parameter {param!r} requires struct "
                       f"{required}; pass a {required} variable")

    def require_pair(a: str, b: str, operation: str) -> str:
        for operand in (a, b):
            struct_name = struct_details(operand)
            if struct_name is not None:
                fail(node, struct_value_as_number(struct_name))
        if a in CONDITIONS or b in CONDITIONS:
            fail(node, f"{operation} operands must be integers, not boolean")
        if a not in literals and b not in literals and a != b:
            fail(node, f"cannot mix {a} and {b} without an explicit conversion")
        if a in literals and b in literals:
            return "negative_literal" if "negative_literal" in (a, b) else "literal"
        return a if a not in literals else b

    def explicit_zero(item: ast.AST) -> bool:
        """Recognize literal zero, parentheses, signs and explicit width casts."""
        if isinstance(item, ast.Constant) and type(item.value) is int:
            return item.value == 0
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, (ast.UAdd, ast.USub)):
            return explicit_zero(item.operand)
        if (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                and item.func.id in INT_TYPES and len(item.args) == 1
                and not item.keywords):
            return explicit_zero(item.args[0])
        return False

    def kind(item: ast.AST) -> str:
        if isinstance(item, ast.Attribute):
            member_type = field_info(item)[3]
            # A whole nested member (r.tl) is one value of its declared struct
            # type, so a struct context accepts it and a number context refuses
            # it with the same message a whole struct variable gets.
            return member_type if member_type in SCALAR_TYPES else struct_code(member_type)
        if isinstance(item, ast.Subscript):
            if not isinstance(item.value, ast.Name):
                fail(node, "only a declared array can be indexed")
            name = item.value.id
            declared = types.get(name, "")
            detail = array_details(declared)
            capacity = bytes_length(declared)
            if name not in variables or (detail is None and capacity is None):
                fail(node, f"undefined array {name!r}; declare <array> first")
            index_type = kind(item.slice)
            if index_type not in unsigned | {"literal"}:
                if capacity is not None:
                    fail(node, BYTES_INDEX_TYPE_ERROR)
                fail(node, "array index must be u32/u64 or a non-negative integer literal")
            if capacity is not None:
                # One byte read is an unsigned 0..255 value, typed u64.
                return "u64"
            element, length = detail
            # A whole element of a struct array is one struct value, the same
            # shape a struct variable has; only a struct context accepts it.
            return element
        if isinstance(item, ast.Constant) and type(item.value) is int:
            if not 0 <= item.value <= UINT64_MAX:
                fail(node, "integer literal outside u64 range")
            return "literal"
        if isinstance(item, ast.Name):
            if item.id in BOOL_LITERALS:
                return BOOL_TYPE
            if item.id not in variables:
                fail(node, f"undefined variable {item.id!r}")
            item_type = types.get(item.id, "u64")
            if array_details(item_type) is not None:
                fail(node, f"array {item.id!r} requires an indexed element; use {item.id}[index]")
            if bytes_length(item_type) is not None:
                fail(node, bytes_used_as_number(item.id))
            # A struct name is a whole struct value here; a context that needs
            # a number refuses it with one message (see the root check).
            return item_type
        if isinstance(item, ast.Call):
            if not isinstance(item.func, ast.Name) or item.keywords:
                fail(node, "unsupported function call; expected a plain name and positional integer arguments")
            name = item.func.id
            if name in INT_TYPES:
                if len(item.args) != 1:
                    fail(node, f"{name}(...) conversion expects exactly 1 argument")
                inner = kind(item.args[0])
                if inner in CONDITIONS:
                    fail(node, f"{name}(...) conversion requires an integer; a "
                               f"bool is a condition, not a number, so act on it "
                               f'with <if test="flag"> instead')
                struct_name = struct_details(inner)
                if struct_name is not None:
                    fail(node, f"{name}(...) conversion requires an integer; a whole "
                               f"struct {struct_name} value is not a number, so read "
                               f"one field (p.field)")
                return name
            func = funcs.get(name)
            if func is None:
                fail(node, f"undefined function {name!r}")
            if len(item.args) != len(func.params):
                fail(node, f"function {name!r} expects {len(func.params)} arguments; got {len(item.args)}")
            for arg, param in zip(item.args, func.params):
                required = func.param_types.get(param, "u64")
                required_struct = struct_details(required)
                if required_struct is not None:
                    struct_argument(arg, name, param, required_struct)
                    continue
                actual = kind(arg)
                if required == BOOL_TYPE:
                    if actual not in CONDITIONS:
                        fail(node, NUMBER_NOT_BOOL)
                elif actual in CONDITIONS:
                    fail(node, f"function arguments must be {required}")
                if struct_details(actual) is not None:
                    fail(node, f"function {name!r} parameter {param!r} requires "
                               f"{required}; a whole struct "
                               f"{struct_details(actual)} value is not a number, "
                               f"so read one field (p.field)")
                if actual not in literals and actual != required:
                    fail(node, f"function {name!r} parameter {param!r} requires {required}; use explicit {required}(...) conversion")
            return func.return_type
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.USub):
            inner = kind(item.operand)
            if inner == "literal":
                return "negative_literal"
            if inner in signed:
                return inner
            fail(node, "unary minus requires a signed i32/i64 value or literal")
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.UAdd):
            inner = kind(item.operand)
            if inner in CONDITIONS:
                fail(node, "unary plus requires an integer")
            return inner
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Invert):
            inner = kind(item.operand)
            if inner not in unsigned and inner != "literal":
                fail(node, "bitwise NOT requires an unsigned integer; cast using u32(...) or u64(...)")
            return inner
        if isinstance(item, ast.BinOp):
            op = type(item.op)
            if op not in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.BitAnd,
                          ast.BitOr, ast.BitXor, ast.LShift, ast.RShift):
                fail(node, "unsupported binary operator")
            result = require_pair(kind(item.left), kind(item.right), "arithmetic")
            if op in (ast.Div, ast.Mod) and explicit_zero(item.right):
                fail(node, "division or remainder by zero literal")
            if op in (ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift):
                if result in signed or result == "negative_literal":
                    fail(node, "bitwise operations require unsigned integers; cast using u32(...) or u64(...)")
            return result
        if isinstance(item, ast.Compare) and len(item.ops) == 1:
            left_kind, right_kind = kind(item.left), kind(item.comparators[0])
            # A whole struct value is legal in exactly one comparison: == / !=
            # between two values of one declared struct type (M2-UX26).
            if struct_comparison(node, left_kind, right_kind,
                                 comparison_symbol(item.ops[0])):
                return "boolean"
            # Two conditions compare with == and != only: a flag has no order.
            if left_kind in CONDITIONS and right_kind in CONDITIONS:
                if type(item.ops[0]) not in (ast.Eq, ast.NotEq):
                    fail(node, BOOL_ORDER_ERROR)
                return "boolean"
            require_pair(left_kind, right_kind, "comparison")
            if type(item.ops[0]) not in (ast.Eq, ast.NotEq, ast.Lt, ast.LtE,
                                         ast.Gt, ast.GtE):
                fail(node, "comparison operator is not supported")
            return "boolean"
        if isinstance(item, ast.BoolOp) and type(item.op) in (ast.And, ast.Or):
            if any(kind(value) not in CONDITIONS for value in item.values):
                fail(node, "boolean operators require comparisons")
            return "boolean"
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Not):
            if kind(item.operand) not in CONDITIONS:
                fail(node, "'not' requires a comparison")
            return "boolean"
        fail(node, f"unsupported expression syntax: {type(item).__name__}")

    root_kind = None
    actual_type = None
    if index_only is None and count_only is None:
        root_kind = kind(tree.body)
        root_struct = struct_details(root_kind)
        if root_struct is not None:
            # A whole struct value is legal only where one is expected. The
            # message names every legal context, because the alternative — a
            # C-level aggregate assignment — would fail far from the source.
            if struct_expected != root_kind:
                if struct_expected is not None:
                    expected_struct = struct_details(struct_expected)
                    fail(node, f"expected a whole {expected_struct} value but got "
                               f"struct {root_struct}; copy a {expected_struct} "
                               f"value, never a {root_struct} one")
                fail(node, struct_value_as_number(root_struct))
            actual_type = root_kind
        else:
            if struct_expected is not None:
                expected_struct = struct_details(struct_expected)
                fail(node, f"expected a whole {expected_struct} value but got "
                           f"{root_kind}; copy a {expected_struct} variable, a call "
                           f"that returns {expected_struct}, a {expected_struct} "
                           f"array element or a whole {expected_struct} member "
                           f"(r.tl)")
            actual_type = (root_kind if root_kind not in literals
                           else expected_type or ("i64" if root_kind == "negative_literal" else "u64"))
            if root_kind in CONDITIONS:
                # A stored bool and a comparison are the same kind of value: a
                # condition. It is typed bool so a <let>/<set>/<return> of it
                # declares one bool, never an integer that looks like 0/1.
                actual_type = BOOL_TYPE
            if boolean:
                if root_kind not in CONDITIONS:
                    fail(node, "expected boolean expression, got number")
            elif expected_type == BOOL_TYPE:
                if root_kind not in CONDITIONS:
                    fail(node, NUMBER_NOT_BOOL)
            elif root_kind == "boolean":
                fail(node, "expected number expression, got boolean")
            elif root_kind == BOOL_TYPE:
                fail(node, BOOL_NOT_NUMBER)
            elif expected_type is not None and root_kind not in literals and root_kind != expected_type:
                fail(node, f"expected {expected_type} expression but got {root_kind}; use explicit {expected_type}(...) conversion")

    def constant_integer(item: ast.AST, preferred: str | None = None) -> int | None:
        """Evaluate validated, literal-only integer expressions for index checks.

        Unknown values and runtime faults stay unknown; this is not an optimizer.
        Match emit's contextual widths and native wrapping, never Python floor
        division or unbounded shift semantics.
        """
        inferred = kind(item)
        if inferred in CONDITIONS or struct_details(inferred) is not None:
            return None
        typ = inferred if inferred not in literals else (
            preferred or ("i64" if inferred == "negative_literal" else "u64"))
        bits = width(typ)

        def wrap(value: int) -> int:
            value %= 1 << bits
            return value - (1 << bits) if typ in signed and value >= 1 << (bits - 1) else value

        if isinstance(item, ast.Constant) and type(item.value) is int:
            return item.value
        if isinstance(item, ast.UnaryOp):
            if isinstance(item.op, ast.USub) and isinstance(item.operand, ast.Constant):
                return wrap(-item.operand.value)
            if isinstance(item.op, ast.UAdd):
                # Unary plus passes the original contextual preference through.
                return constant_integer(item.operand, preferred)
            value = constant_integer(item.operand, typ)
            if value is None:
                return None
            if isinstance(item.op, ast.USub):
                return wrap(-value)
            if isinstance(item.op, ast.Invert):
                return wrap(~value)
        if isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id in INT_TYPES:
            value = constant_integer(item.args[0])
            return None if value is None else wrap(value)
        if isinstance(item, ast.BinOp):
            left = constant_integer(item.left, typ)
            right = constant_integer(item.right, typ)
            if left is None or right is None:
                return None
            op = type(item.op)
            if op in (ast.Div, ast.Mod):
                if right == 0:
                    return None
                quotient = abs(left) // abs(right)
                if (left < 0) != (right < 0):
                    quotient = -quotient
                return wrap(quotient if op is ast.Div else left - quotient * right)
            if op in (ast.LShift, ast.RShift):
                if right >= bits:
                    return 0
                return wrap(left << right if op is ast.LShift else left >> right)
            operations = {ast.Add: lambda: left + right, ast.Sub: lambda: left - right,
                          ast.Mult: lambda: left * right, ast.BitAnd: lambda: left & right,
                          ast.BitOr: lambda: left | right, ast.BitXor: lambda: left ^ right}
            if op in operations:
                return wrap(operations[op]())
        return None

    def checked_index(item: ast.AST, length: int, label: str = "array") -> str:
        """Emit one array or bytes index under the one documented index rule.

        A struct array element field goes through exactly the same rule and the
        same runtime guard as a scalar element, so `p[i].x` can never be less
        checked than `a[i]`.
        """
        index_type = kind(item)
        if index_type not in unsigned | {"literal"}:
            if label == "bytes":
                fail(node, BYTES_INDEX_TYPE_ERROR)
            fail(node, "array index must be u32/u64 or a non-negative integer literal")
        preferred_index = "u64" if index_type == "literal" else None
        emitted = emit(item, preferred_index)
        constant = constant_integer(item, preferred_index)
        if constant is not None and not 0 <= constant < length:
            if label == "bytes":
                fail(node, bytes_index_out_of_bounds(constant, length))
            fail(node, f"array index {constant} out of bounds for length {length} "
                       f"(valid indexes are 0..{length - 1})")
        return emitted

    def checked_count(item: ast.AST, capacity: int) -> str:
        """Emit one raw-bytes print length under the buffer's capacity rule."""
        count_type = kind(item)
        if count_type not in unsigned | {"literal"}:
            fail(node, BYTES_LENGTH_TYPE_ERROR)
        preferred_count = "u64" if count_type == "literal" else None
        emitted = emit(item, preferred_count)
        constant = constant_integer(item, preferred_count)
        if constant is not None and not 0 <= constant <= capacity:
            fail(node, bytes_length_out_of_bounds(constant, capacity))
        return emitted

    def emit(item: ast.AST, preferred: str | None = None) -> str:
        inferred = kind(item)
        if inferred not in literals | CONDITIONS and preferred not in (None, inferred):
            fail(node, f"expected {preferred} expression but got {inferred}; use explicit {preferred}(...) conversion")
        if isinstance(item, ast.Attribute):
            base, struct_name, _path, field_type, index_item = field_info(item)
            symbol = variables[base] if isinstance(variables, dict) else "htmlk_" + base
            if index_item is None:
                parent = symbol
            else:
                _, length = array_details(types[base])
                parent = array_element(symbol, checked_index(index_item, length), length)
            if field_type not in SCALAR_TYPES:
                # A whole nested member is one value gathered from every slot
                # under its path; the parent lvalue (and so its one checked
                # index) is written once.
                return nested_member_source(struct_name, _path, parent)
            return struct_load(field_type, f"{parent}.{struct_member(_path)}")
        if isinstance(item, ast.Constant) and type(item.value) is int:
            resolved = preferred or "u64"
            limit = (1 << (width(resolved) - (1 if resolved in signed else 0))) - 1
            if item.value > limit:
                fail(node, f"integer literal {item.value} outside {resolved} range; use an explicit numeric conversion")
            return f"{literal_macro(resolved)}({item.value})"
        if isinstance(item, ast.Subscript):
            name = item.value.id  # kind() already restricted this to a declared array.
            symbol = variables[name] if isinstance(variables, dict) else "htmlk_" + name
            capacity = bytes_length(types[name])
            if capacity is not None:
                index_c = checked_index(item.slice, capacity, "bytes")
                return (f"((uint64_t)({symbol}[htmlk_checked_index((uint64_t)("
                        f"{index_c}), UINT64_C({capacity}))]))")
            _, length = array_details(types[name])
            return array_element(symbol, checked_index(item.slice, length), length)
        if isinstance(item, ast.Name):
            if item.id in BOOL_LITERALS:
                return f"UINT64_C({BOOL_LITERALS[item.id]})"
            return variables[item.id] if isinstance(variables, dict) else "htmlk_" + item.id
        if isinstance(item, ast.UnaryOp):
            if isinstance(item.op, ast.USub):
                resolved = inferred if inferred not in literals else (preferred or "i64")
                if resolved not in signed:
                    fail(node, "negative literal requires signed i32/i64 type or an explicit conversion")
                if isinstance(item.operand, ast.Constant) and type(item.operand.value) is int:
                    value = item.operand.value
                    limit = 1 << (width(resolved) - 1)
                    if value > limit:
                        fail(node, f"negative integer literal -{value} outside {resolved} range")
                    # -INT{width}_MIN cannot be represented as a positive C literal.
                    if value == limit:
                        largest = limit - 1
                        macro = literal_macro(resolved)
                        return f"(-{macro}({largest}) - {macro}(1))"
                    return f"(-{literal_macro(resolved)}({value}))"
                if inferred not in signed:
                    fail(node, "unary minus requires signed type")
                return f"htmlk_neg_{resolved}({emit(item.operand, resolved)})"
            if isinstance(item.op, ast.UAdd):
                return emit(item.operand, preferred)
            if isinstance(item.op, ast.Invert):
                resolved = inferred if inferred not in literals else (preferred or "u64")
                if resolved not in unsigned:
                    fail(node, "bitwise NOT requires unsigned u32/u64")
                return f"(({c_type(resolved)})(~{emit(item.operand, resolved)}))"
        if isinstance(item, ast.Call):
            name = item.func.id
            if name in INT_TYPES:
                argument = emit(item.args[0], None)
                if name in signed:
                    return f"htmlk_from_bits_{name}((uint{width(name)}_t)({argument}))"
                # Keep legacy u32/u64 codegen shape stable.
                return f"(({c_type(name)})({argument}))"
            func = funcs[name]
            arguments: list[str] = []
            for arg, param in zip(item.args, func.params):
                required = func.param_types.get(param, "u64")
                required_struct = struct_details(required)
                if required_struct is not None:
                    struct_argument(arg, name, param, required_struct)
                    arguments.append(emit(arg))
                    continue
                arguments.append(emit(arg, required))
            if calls is not None:
                calls.append(name)
            return f"htmlk_fn_{name}(" + ", ".join(arguments) + ")"
        if isinstance(item, ast.BinOp):
            resolved = inferred if inferred not in literals else (
                preferred or ("i64" if inferred == "negative_literal" else "u64")
            )
            left = emit(item.left, resolved)
            right = emit(item.right, resolved)
            operator = type(item.op)
            if operator in (ast.Add, ast.Sub, ast.Mult):
                op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}[operator]
                if resolved in signed:
                    helper = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul"}[operator]
                    return f"htmlk_{helper}_{resolved}({left}, {right})"
                return f"(({c_type(resolved)})({left} {op} {right}))"
            if operator in (ast.Div, ast.Mod):
                helper = "div" if operator == ast.Div else "mod"
                return f"htmlk_{helper}_{resolved}({left}, {right})"
            if resolved not in unsigned:
                fail(node, "bitwise operations require u32/u64; use an explicit conversion")
            op = {ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^"}.get(operator)
            if op is not None:
                return f"(({c_type(resolved)})({left} {op} {right}))"
            helper = "shl" if operator == ast.LShift else "shr"
            return f"htmlk_{helper}_{resolved}({left}, {right})"
        if isinstance(item, ast.Compare):
            left_kind, right_kind = kind(item.left), kind(item.comparators[0])
            symbol = comparison_symbol(item.ops[0])
            if struct_comparison(node, left_kind, right_kind, symbol):
                # One call, two by-value arguments: each operand is built once,
                # so `make(...)` or `r.tl` copies its slots exactly once.
                struct_name = struct_details(left_kind)
                call = (f"{struct_eq_name(struct_name)}"
                        f"({emit(item.left)}, {emit(item.comparators[0])})")
                return call if symbol == "==" else f"(!{call})"
            if left_kind in CONDITIONS and right_kind in CONDITIONS:
                # Both operands are canonical 1/0 slots, so the integer compare
                # the C front half always emits is exactly equality of flags.
                operator = "==" if symbol == "==" else "!="
                return f"({emit(item.left)} {operator} {emit(item.comparators[0])})"
            inferred_operand = require_pair(left_kind, right_kind, "comparison")
            operand_type = inferred_operand if inferred_operand not in literals else (
                "i64" if inferred_operand == "negative_literal" else "u64"
            )
            left = emit(item.left, operand_type)
            right = emit(item.comparators[0], operand_type)
            ops = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<",
                   ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
            return f"({left} {ops[type(item.ops[0])]} {right})"
        if isinstance(item, ast.BoolOp):
            op = " && " if isinstance(item.op, ast.And) else " || "
            return "(" + op.join(emit(value) for value in item.values) + ")"
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Not):
            return f"(!{emit(item.operand)})"
        fail(node, f"unsupported expression syntax: {type(item).__name__}")

    if index_only is not None:
        # <set name="p[i].x">: the index obeys the same rule and guard a load uses.
        return checked_index(tree.body, index_only, index_label)
    if count_only is not None:
        # <print value="s" length="n"/>: the count obeys the buffer capacity.
        return checked_count(tree.body, count_only)
    output = emit(tree.body, expected_type if struct_expected is None else struct_expected)
    if type_out is not None:
        type_out.append(actual_type)
    return output
