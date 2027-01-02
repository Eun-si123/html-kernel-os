"""Syntax core of the HTMLK front-end: tables, node model and HTML parser.

Extracted unchanged from compiler/language.py (M2-UX27 file-size headroom under
the 128 KiB browser compiler cap) so the canonical front end stays below
MAX_COMPILER_FILE. Everything here keeps its exact wording, ordering and
behaviour: the allowed-tag tables, limits and message constants, the Node /
StructDef / FunctionDef / Program model, KernelParser, and the parse-time
struct-use checks it calls from finish(). language.py re-exports every name
and keeps parse() and expression(); this module imports nothing from
language.py at module load (expression_byte_limit() reads the shared
expression byte bound on demand).
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
import html
from html.parser import HTMLParser
import keyword
import re

if __package__:
    from .numeric_types import (
        BOOLEAN_TYPE, HALT_CODE_TARGET_ERROR, INTEGER_TYPE_SET, MAX_LINUX_ARRAY_LENGTH,
        MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_ARGS, MAX_LINUX_LOCAL_ARRAY_LENGTH,
        MAX_LINUX_NESTING, MAX_LINUX_NODES, MAX_LINUX_PRINT_TEXT_BYTES,
        MAX_LINUX_STATIC_BYTES, MAX_LINUX_STRUCTS, MAX_LINUX_STRUCT_DEPTH,
        MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_SWITCH_CASES, MAX_NESTING,
        PRINT_STREAM_ERROR, PRINT_STREAM_LINUX_ONLY, RETURN_VALUE_REQUIRED_ERROR,
        VOID_RETURN_ERROR, VOID_TYPE, apply_linux_recursion, estimate_bounds,
        halt_code_literal, linux_limit, linux_stack_array_error, linux_static_error,
    )
    from .value_types import (
        SET_NAME_ERROR, bytes_text_size, gather_name, input_ok_name_error,
        parse_set_target, read_attr_name_error, set_target_depth_error, struct_code,
        struct_cycle_error, struct_details, struct_member,
    )
else:
    from numeric_types import (
        BOOLEAN_TYPE, HALT_CODE_TARGET_ERROR, INTEGER_TYPE_SET, MAX_LINUX_ARRAY_LENGTH,
        MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_ARGS, MAX_LINUX_LOCAL_ARRAY_LENGTH,
        MAX_LINUX_NESTING, MAX_LINUX_NODES, MAX_LINUX_PRINT_TEXT_BYTES,
        MAX_LINUX_STATIC_BYTES, MAX_LINUX_STRUCTS, MAX_LINUX_STRUCT_DEPTH,
        MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_SWITCH_CASES, MAX_NESTING,
        PRINT_STREAM_ERROR, PRINT_STREAM_LINUX_ONLY, RETURN_VALUE_REQUIRED_ERROR,
        VOID_RETURN_ERROR, VOID_TYPE, apply_linux_recursion, estimate_bounds,
        halt_code_literal, linux_limit, linux_stack_array_error, linux_static_error,
    )
    from value_types import (
        SET_NAME_ERROR, bytes_text_size, gather_name, input_ok_name_error,
        parse_set_target, read_attr_name_error, set_target_depth_error, struct_code,
        struct_cycle_error, struct_details, struct_member,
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
# The Kernel/Ring3/browser <print> text byte cap. The Linux target swaps in
# numeric_types.MAX_LINUX_PRINT_TEXT_BYTES in the same check below; describe()
# publishes this constant as limits.print_text_bytes and
# tests/test_describe_limit_notes.py pins the parser boundary to it, so the
# published limit cannot drift from what compiles.
MAX_PRINT_TEXT_BYTES = 4096
MAX_RUNTIME_STEPS = 20000
MAX_LOOP_TIMES = 64
#: Linux and Ring3 lift the flat 64-iteration cap and the 20,000-step work
#: budget (Ring3 runs under a mandatory x2APIC CPU-time limit); only ring0
#: Kernel keeps them. One loop fits a signed 32-bit counter in the backends.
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
#: Optional <input ok="flag"/> names a declared bool set true on a successful
#: token and false on any failure (x becomes 0) instead of exiting 67.

#: <read> reads one line, one whitespace-separated word, or up to want= raw
#: bytes of stdin, or copies argv[k] (arg="k") into a bytes buffer (Linux
#: only). EOF before any content byte is either done=true (when eof= names a
#: bool variable) or this shared input failure; arg= reads argv[k] directly and
#: cannot take mode=, eof=, want= or truncated=. mode="bytes" adds an optional
#: want= (declared u64, default the buffer capacity) raw byte limit, and
#: mode="line" adds an optional truncated= (declared bool) flag that discards
#: the rest of an over-capacity line instead of exiting 67.
READ_LINUX_ONLY = "<read> is only supported on the Linux target"
READ_MODES = ("line", "word", "bytes")
READ_MODE_ERROR = '<read> mode must be "line", "word" or "bytes" (got {value!r})'
READ_ARG_ERROR = ("<read> arg must be a positive decimal integer argv index "
                  "from 1 to 2147483647 (got {value!r}); argv[0] is the "
                  "program name and is not accepted")
READ_ARG_MODE_ERROR = ('<read> arg= reads argv[k] directly and cannot be combined '
                       'with mode=; write <read into="buf" count="n" arg="1"/>')
READ_ARG_EOF_ERROR = ('<read> arg= reads argv[k] directly and cannot be combined '
                      'with eof=; write <read into="buf" count="n" arg="1"/>')
READ_ARG_WANT_ERROR = ('<read> arg= reads argv[k] directly and cannot be combined '
                       'with want=; write <read into="buf" count="n" mode="bytes" '
                       'want="limit"/> to read raw bytes from stdin')
READ_ARG_TRUNCATED_ERROR = ('<read> arg= reads argv[k] directly and cannot be '
                            'combined with truncated=; write <read into="buf" '
                            'count="n" mode="line" truncated="cut"/> to read '
                            'stdin')
READ_WANT_MODE_ERROR = ('<read> want= is only valid with mode="bytes"; write '
                        '<read into="buf" count="n" mode="bytes" '
                        'want="limit"/>')
READ_TRUNCATED_MODE_ERROR = ('<read> truncated= is only valid with '
                             'mode="line"; write <read into="buf" count="n" '
                             'mode="line" truncated="cut"/>')
READ_WANT_COUNT_ALIAS_ERROR = ("<read> want= and count= cannot name the same "
                               "variable {name!r}; declare two u64 variables")
READ_EOF_TRUNCATED_ALIAS_ERROR = ("<read> eof= and truncated= cannot name the "
                                   "same variable {name!r}; declare two bool "
                                   "variables")
READ_MODE_REQUIRED_ERROR = ('<read> needs mode="line|word|bytes" or arg="k": '
                            'write <read into="buf" count="n" mode="line"/> to '
                            'read stdin, or <read into="buf" count="n" arg="1"/> '
                            'to copy argv[1]')
INPUT_BYTES_ERROR = ("<input> reads one numeric token and cannot read a bytes "
                     'buffer: declare <let name="buf" type="bytes" length="64"/> '
                     'and read text with <read into="buf" count="n" '
                     'mode="line|word"/>')
BYTES_STORE_LITERAL_ERROR = ("bytes store literal value must be in 0..255 "
                             "(got {value}); store a u64 value or expression to "
                             "write its low 8 bits (v mod 256)")
MAX_ARRAY_LENGTH = 64
MAX_ARRAY_DECLS = 16
MAX_LINUX_ARRAY_DECLS = 65536
ARRAY_REF_LINUX_ONLY = "array reference parameters are only supported on the Linux target"
#: Fixed-length byte buffers (<let type="bytes" length="N"/>), Linux only:
#: one byte per element in a stack block, bounded so a frame stays small.
MAX_BYTES_LENGTH = 65536
MAX_BYTES_DECLS = 65536
BYTES_TYPE = "bytes"
#: Symbolic type of a by-reference bytes parameter (Linux only): capacity is
#: the caller's runtime value, carried in the C view struct / N2 frame pair.
BYTES_REF = "bytes:*"
DYNAMIC_LENGTH = -1
BYTES_LINUX_ONLY = "bytes is only supported on the Linux target"
BYTES_INDEX_TYPE_ERROR = "bytes index must be u32/u64/i32/i64 or an integer literal"
ARRAY_INDEX_TYPE_ERROR = "array index must be u32/u64/i32/i64 or an integer literal"
BYTES_LENGTH_TYPE_ERROR = ("bytes length must be u32/u64 or a non-negative "
                           "integer literal")
BYTES_OFFSET_TYPE_ERROR = ("bytes print offset must be u32/u64 or a non-negative "
                           "integer literal")
#: Every <print> form appends a trailing LF unless newline="false" (Linux/kernel).
PRINT_NEWLINE_ERROR = 'newline must be "true" or "false" (got {value!r})'
PRINT_NEWLINE_USER_ERROR = ("<print newline=\"false\"> is not supported on the "
                            "Ring3 user target; every report must end with a newline")
PRINT_TEXT_ATTR_ERROR = ("<print> has no text= attribute: write <print>text</print>, "
                         'or <print newline="false">text</print> to omit the '
                         "trailing newline")
PRINT_OFFSET_LENGTH_ERROR = ('<print offset=...> needs length=: write '
                             '<print value="s" offset="k" length="n"/>')
#: The four backslash escapes allowed in a bytes text="..." literal.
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
MAX_STRUCT_DEPTH = 4
# One <switch> lowers to one <if> per <case>, so the case count also bounds the
# depth of the statement tree the parser builds (and every backend walks).
MAX_SWITCH_CASES = 64
# A flat <elseif> chain lowers to one nested <if>/<else> per clause, the same
# depth a <switch> gets from its <case> count. Cap the chain at the Linux
# <case> ceiling so a huge chain is refused while parsing, before synthetic
# nesting can exhaust time or memory (Kernel/Ring3 stay far below this through
# MAX_NODES and MAX_SOURCE_BYTES).
MAX_ELSEIF_CLAUSES = MAX_LINUX_SWITCH_CASES
ELSEIF_CHAIN_ERROR = (
    "an <elseif> chain supports at most {limit} clauses: every clause lowers "
    "to a nested <if>/<else>, so a longer chain nests too deeply for the "
    "compiler; split it with <switch> or functions")
MAX_FUNCTIONS = 32
MAX_FUNCTION_ARGS = 4
MAX_FUNCTION_DEPTH = 8
#: Linux-only bounded recursion: a 4 MiB stack budget shared by both backends.
MAX_STACK_BUDGET = 4194304
MAX_DEFAULT_DEPTH = 16384
MAX_DEPTH_LINUX_ONLY = "max_depth is only supported on the Linux target"
MAX_DEPTH_ERROR = "max_depth must be a positive decimal integer literal (got {value!r})"
NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*\Z")
CHILDREN = {"kernel": {None}, "onboot": {"kernel"},
            "program": {None}, "main": {"program"},
            "print": {"onboot", "function", "if", "repeat", "while", "else"},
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
# Linux-only: <halt> is accepted in every statement position (<if>/<else>,
# loops, <switch> cases, <function> bodies) so it can end the process early.
# The other targets keep the legacy onboot-only placement (checked below).
CHILDREN["halt"] = set(CHILDREN["print"])
# A flat branch chain: <elseif> continues the nearest preceding </if> or
# </elseif>; both forms lower into the existing <if>/<else> statement tree.
CHILDREN["elseif"] = set(CHILDREN["if"])
CHILDREN["else"] = set(CHILDREN["if"])
# <input> is a declaration statement like <let>: it binds a new local to one
# token read from stdin (or argv[k]), so it may sit anywhere a <let> may.
CHILDREN["input"] = set(CHILDREN["let"])
# <read> is a statement that fills a pre-declared bytes buffer from stdin; it
# may sit anywhere <let>/<store> may.
CHILDREN["read"] = set(CHILDREN["let"])
CHILDREN["call"] = set(CHILDREN["let"])
# A <switch> is a statement where an <if> may appear; it lowers as read.
CHILDREN["switch"] = set(CHILDREN["if"])
CHILDREN["case"] = {"switch"}
CHILDREN["default"] = {"switch"}
ALLOWED = {"kernel": {"arch"}, "onboot": set(),
           "program": {"arch"}, "main": set(),
           "print": {"value", "length", "offset", "newline", "stream"},
           "let": {"name", "type", "value", "length", "text", "count"}, "set": {"name", "value"},
           "struct": {"name"}, "field": {"name", "type"},
           "array": {"name", "type", "length", "values"}, "store": {"name", "index", "value"},
           "if": {"test"}, "repeat": {"times"}, "for": {"name", "from", "to"}, "while": {"test", "max"}, "halt": {"code"},
           "function": {"name", "params", "returns", "max_depth"}, "return": {"value"},
           "elseif": {"test"},
           "switch": {"expr"}, "case": {"value"}, "default": set(),
           "input": {"name", "type", "arg", "ok"},
           "read": {"into", "count", "mode", "eof", "arg", "want", "truncated"},
           "call": {"value"},
           "else": set(), "break": set(), "continue": set()}
REQUIRED = {"let": {"name"}, "set": {"name", "value"},
            "struct": {"name"}, "field": {"name", "type"},
            "array": {"name"}, "store": {"name", "index", "value"},
            "if": {"test"}, "repeat": {"times"}, "for": {"name", "from", "to"}, "while": {"test", "max"},
            "elseif": {"test"},
            "input": {"name", "type"},
            "read": {"into", "count"}, "call": {"value"},
            "switch": {"expr"}, "case": {"value"},
            "function": {"name", "params", "returns"}}
# Surface spelling -> canonical tag for true aliases: another spelling of the
# same tag with the same attributes and behaviour. <elif> is an accepted alias
# of <elseif>; <program> and <main> are the native spellings of <kernel> and
# <onboot>. The original spelling is kept in Node.source_tag for diagnostics and
# fmt. `describe` publishes this table as the alias list, so a tag with its own
# table row and semantics (<for>) must never appear here.
TAG_ALIASES = {"program": "kernel", "main": "onboot", "elif": "elseif"}
# Surface spelling -> AST tag for a form that keeps its own table row and
# attributes but reuses another node's analysis: <for name= from= to=> lowers
# to the <repeat> node (source_tag="for") with pairs["from"]/pairs["times"]
# filled in. It is a distinct loop form, not an alias: <for times="3"> is
# refused because <for> requires name/from/to.
TAG_NODE_TAGS = {**TAG_ALIASES, "for": "repeat"}
# Placement message for a chain element with no branch directly before it.
CHAIN_NEEDS_HEAD = ("an <{tag}> must directly follow an </if>, </elseif> or "
                    "</elif> in the same block")
# One <case> value is an integer literal, never an expression: a case has to be
# settled before the program runs, exactly like C's constant-expression or
# Zig's comptime-known prong.
CASE_VALUE_ERROR = ("<case> value {text!r} must be an integer literal "
                    "(decimal or 0x hexadecimal)")
# A subject that is one bare name or one optionally signed decimal literal is
# compared in place; anything else is bound to one temporary <let> first. A
# literal's value (not its digit count) is bounded by u64 when the switch is
# lowered, reading an optional sign (with any spaces after it, as case_literal
# does) and leading zeros by value like a <case>.
SIMPLE_SWITCH_EXPR = re.compile(r"(?:[A-Za-z_][A-Za-z_0-9]*|[+-]?\s*[0-9]+)\Z")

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

    True for == / != between one declared struct type, None when neither is a
    struct, and one positioned refusal otherwise (a value struct has no order).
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


#: case_literal's answer for a well-formed decimal or 0x literal whose
#: magnitude is past UINT64_MAX. The caller reports that as the ordinary
#: ``integer literal outside u64 range`` a 20-digit decimal already gets,
#: never as "must be an integer literal".
CASE_LITERAL_OUT_OF_RANGE = UINT64_MAX + 1


def case_literal(text: str) -> int | None:
    """The integer value of one <case value="..."> literal, or None.

    Decimal and 0x hexadecimal literals are read by value, both optionally
    signed and with leading zeros ("02" is 2, "0x10" is 16). The bound is
    the value, not the digit count: a magnitude past UINT64_MAX returns
    CASE_LITERAL_OUT_OF_RANGE with the same sign so the range error is the
    one every other integer literal gets.
    """
    body = text.strip()
    sign = 1
    if body[:1] in {"+", "-"}:
        sign = -1 if body[0] == "-" else 1
        body = body[1:].strip()
    if not body.isascii():
        return None
    if re.fullmatch(r"[0-9]+", body):
        digits, base, most = body.lstrip("0") or "0", 10, 20
    elif re.fullmatch(r"0[xX][0-9a-fA-F]+", body):
        digits, base, most = body[2:].lstrip("0") or "0", 16, 16
    else:
        return None
    if len(digits) > most:  # 10**20 and 16**16 digits already exceed u64
        return sign * CASE_LITERAL_OUT_OF_RANGE
    return sign * int(digits, base)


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
    inner: bool = False  # synthetic <else> of an <elseif> written inside its <if>


def fail(node: Node, message: str) -> None:
    raise CompileError(f"line {node.line}, column {node.col + 1}: {message}")


def fail_at(line: int, column: int, message: str) -> None:
    """Raise a positioned whole-document error (line and column are 1-based)."""
    raise CompileError(f"line {line}, column {column}: {message}")


def source_size_error(limit: int = MAX_SOURCE_BYTES) -> CompileError:
    """The one source-size diagnostic, shared by every caller."""
    return CompileError(f"line 1, column 1: source exceeds {limit} bytes")


def expression_byte_limit() -> int:
    """The attribute-expression byte bound owned by compiler/language.py.

    ``language.py`` imports and re-exports this module, so the constant is
    read from it on demand (the same pattern as
    ``diagnostics._native_runtime_module``) rather than at import time: one
    constant still governs ``parse_expression_ast()``, the IR struct-value
    check and the ``<switch expr>`` subject check.
    """
    if __package__:
        from .language import MAX_EXPRESSION_BYTES
    else:
        from language import MAX_EXPRESSION_BYTES
    return MAX_EXPRESSION_BYTES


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
    max_depth: int = 0
    recursive: bool = False
    frame_size: int = 0


@dataclass
class StructDef:
    """One top-level value type: a name plus ordered, unique members."""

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
        self.static_bytes = 0
        self.source_lines: list[str] = []
        self.root_form = "kernel"
        self.implicit_main = False
        # Node id -> innermost <if> a chain element belongs to.
        self.chain_target: dict[int, Node] = {}
        # _chain_tail memo per inner mode: chains only grow at the tail.
        self.chain_tails = ({}, {})
        # Node id of one chain tail -> total clauses (head <if> + <elseif>s).
        self.chain_clauses: dict[int, int] = {}
        # <switch> expression temporaries get a deterministic unique name.
        self.switch_counter = 0
        self.unescaped_source: str | None = None

    def limit(self, bounded: int, linux: int) -> int:
        return linux_limit(self.target, bounded, linux)

    def linux_hint(self) -> str:
        return "" if self.target == "linux" else "; the Linux target allows far more"

    def check_nodes(self, node: Node, where: str = "or deeply nested elements") -> None:
        limit = self.limit(MAX_NODES, MAX_LINUX_NODES)
        if self.nodes > limit:
            fail(node, f"source contains too many nodes {where} (at most {limit} "
                       f"nodes on this target{self.linux_hint()})")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line, col = self.getpos()
        pairs = {k: v for k, v in attrs}
        # Normalize surface aliases into the original checked statement tree.
        # The for node retains its source tag for the local index binding.
        canonical = TAG_NODE_TAGS.get(tag, tag)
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
        if tag == "halt" and self.target != "linux" and parent != "onboot":
            # Only Linux runs <halt> inside blocks/functions; ring3/browser and
            # kernel keep the legacy top-level placement and HK101_TAG message.
            fail(node, f"<{tag}> is not allowed under <{source_parent}>")
        branch = bool(self.stack) and self.stack[-1].tag in {"if", "elseif"}
        if branch and self.stack[-1].children and self.stack[-1].children[-1].inner:
            if tag not in {"elseif", "elif", "else"}:
                top = self.stack[-1].source_tag
                fail(node, f"<elseif> must be the final child of <{top}>")
        if canonical == "elseif":
            last = self.stack[-1].children[-1] if branch and self.stack[-1].children else None
            if branch and (last is None or last.tag not in {"if", "else"}):
                node.inner = True
                previous = self.stack[-1]
            else:
                node.inner = bool(last is not None and last.inner)
                previous = self._chain_head(node)
            self.chain_target[id(node)] = previous
            # Count this clause before the chain is materialised as synthetic
            # nesting; the head <if> itself is clause 1.
            clauses = self.chain_clauses.get(id(previous), 1) + 1
            if clauses > MAX_ELSEIF_CLAUSES:
                fail(node, ELSEIF_CHAIN_ERROR.format(limit=MAX_ELSEIF_CLAUSES))
            self.chain_clauses[id(node)] = clauses
        elif canonical == "else" and parent != "if":
            self.chain_target[id(node)] = self._chain_head(node)
        elif canonical == "else" and self._continues_chain(parent):
            self.chain_target[id(node)] = self._chain_head(node)
        inside_function = any(item.tag == "function" for item in self.stack)
        if tag == "print" and inside_function and "length" not in pairs:
            fail(node, "<print> text and numeric output is not allowed inside a "
                       "<function>; only bytes <print value=\"buf\" length=\"n\"/> "
                       "is supported there")
        if self.halted and (direct or any(item.tag == "onboot" for item in self.stack)):
            fail(node, "no statements are allowed after <halt/>")
        if tag == "return":
            if not inside_function:
                fail(node, "<return> is only allowed inside a <function>")
            returns = next(i.attrs.get("returns") for i in reversed(self.stack)
                           if i.tag == "function")
            if returns == VOID_TYPE:
                if "value" in pairs:
                    fail(node, VOID_RETURN_ERROR)
            elif "value" not in pairs:
                fail(node, RETURN_VALUE_REQUIRED_ERROR)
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
        if table_tag == "while" and self.target != "kernel":
            # Linux and timed Ring3 loops run until their guard is false:
            # max= is optional and, when written, stays an iteration cap.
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
            if "max_depth" in pairs:
                if self.target != "linux":
                    fail(node, MAX_DEPTH_LINUX_ONLY)
                depth = pairs["max_depth"]
                if not depth.isascii() or not depth.isdecimal() or not depth.strip("0"):
                    fail(node, MAX_DEPTH_ERROR.format(value=depth))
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
                    fail(node, "returns= takes u32/u64/i32/i64, bool, void or a declared "
                               "<struct> name")
        elif tag == "struct":
            name = validate_name(node)
            if name in SCALAR_TYPES:
                fail(node, "type names are reserved: u32/u64/i32/i64/bool cannot "
                           "name a <function> or <struct>")
            self.struct_declarations += 1
            struct_limit = self.limit(MAX_STRUCTS, MAX_LINUX_STRUCTS)
            if self.struct_declarations > struct_limit:
                fail(node, f"at most {struct_limit} <struct> definitions are supported"
                           f"{self.linux_hint()}")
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
                digits = (size.lstrip("0") if size.isascii() and size.isdecimal() else "")
                if (not digits or len(digits) > 5 or not 1 <= int(digits) <= MAX_BYTES_LENGTH):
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
                raw_values = pairs["values"]
                values_limit = self.limit(MAX_ARRAY_LENGTH, MAX_LINUX_LOCAL_ARRAY_LENGTH)
                if not raw_values.strip():
                    fail(node, f"array values is empty; list 1..{values_limit} decimal "
                               "integer literals separated by commas, e.g. "
                               'values="1,2,3"')
                values = [v.strip() for v in raw_values.split(",")]
                if "" in values:
                    fail(node, "array values has an empty item; separate decimal integer "
                               "literals by single commas without gaps "
                               f"(got {raw_values!r})")
                if not 1 <= len(values) <= values_limit or any(
                    not re.fullmatch(r"-?[0-9]{1,20}", v) for v in values
                ):
                    fail(node, f"array values require 1..{values_limit} decimal integer "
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
            numeric = pairs["type"] in INT_TYPES
            top = bool(self.stack) and self.stack[-1].tag in {"onboot", "kernel"}
            big = self.target == "linux" and numeric and top
            limit = (MAX_LINUX_ARRAY_LENGTH if big else
                     self.limit(MAX_ARRAY_LENGTH, MAX_LINUX_LOCAL_ARRAY_LENGTH))
            digits = size.lstrip("0") if size.isascii() and size.isdecimal() else ""
            if (not digits or len(digits) > len(str(limit))
                    or not 1 <= int(digits) <= limit):
                if self.target == "linux" and not big and digits:
                    fail(node, linux_stack_array_error(limit, size))
                fail(node, "array length must be a decimal integer between 1 and "
                           f"{limit} (got {size!r})")
            if big and int(digits) > MAX_ARRAY_LENGTH:  # .bss, as in N2
                self.static_bytes += 8 * int(digits)
                if self.static_bytes > MAX_LINUX_STATIC_BYTES:
                    fail(node, linux_static_error(self.static_bytes))
            self.array_declarations += 1
            decl_limit = MAX_LINUX_ARRAY_DECLS if self.target == "linux" else MAX_ARRAY_DECLS
            if self.array_declarations > decl_limit:
                fail(node, f"at most {decl_limit} bounded arrays are supported "
                           f"(this program declares {self.array_declarations})")
        elif tag == "print":
            if "stream" in pairs:
                stream = pairs["stream"]
                if stream not in ("stdout", "stderr"):
                    fail(node, PRINT_STREAM_ERROR.format(value=stream))
                if stream == "stderr" and self.target != "linux":
                    fail(node, PRINT_STREAM_LINUX_ONLY)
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
            elif "offset" in pairs:
                fail(node, PRINT_OFFSET_LENGTH_ERROR)
        elif tag == "case":
            # Placement is checked by CHILDREN; the value must be a literal that
            # the switch compares against, not a second expression. A decimal
            # or 0x literal too large for u64 is a range error, not a malformed
            # literal, whichever base it is written in.
            value = case_literal(node.attrs["value"])
            if value is None:
                fail(node, CASE_VALUE_ERROR.format(text=node.attrs["value"]))
            if abs(value) > UINT64_MAX:
                fail(node, "integer literal outside u64 range")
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
            if "ok" in pairs:
                ok = pairs["ok"]
                if (not NAME.fullmatch(ok) or keyword.iskeyword(ok)
                        or ok in BOOL_LITERALS):
                    fail(node, input_ok_name_error(ok))
        elif tag == "read":
            if self.target != "linux":
                fail(node, READ_LINUX_ONLY)
            if "arg" in pairs:
                if "mode" in pairs:
                    fail(node, READ_ARG_MODE_ERROR)
                if "eof" in pairs:
                    fail(node, READ_ARG_EOF_ERROR)
                if "want" in pairs:
                    fail(node, READ_ARG_WANT_ERROR)
                if "truncated" in pairs:
                    fail(node, READ_ARG_TRUNCATED_ERROR)
                arg = pairs["arg"]
                if (not re.fullmatch(r"[1-9][0-9]{0,9}", arg)
                        or int(arg) > INPUT_ARG_LIMIT):
                    fail(node, READ_ARG_ERROR.format(value=arg))
            elif "mode" not in pairs:
                fail(node, READ_MODE_REQUIRED_ERROR)
            else:
                mode = pairs["mode"]
                if mode not in READ_MODES:
                    fail(node, READ_MODE_ERROR.format(value=mode))
                if mode != "bytes" and "want" in pairs:
                    fail(node, READ_WANT_MODE_ERROR)
                if mode != "line" and "truncated" in pairs:
                    fail(node, READ_TRUNCATED_MODE_ERROR)
            for attr in ("into", "count", "eof", "want", "truncated"):
                if attr in pairs:
                    value = pairs[attr]
                    if (not NAME.fullmatch(value) or keyword.iskeyword(value)
                            or value in BOOL_LITERALS):
                        fail(node, read_attr_name_error(attr, value))
            if ("want" in pairs and "count" in pairs
                    and pairs["want"] == pairs["count"]):
                fail(node, READ_WANT_COUNT_ALIAS_ERROR.format(name=pairs["want"]))
            if ("eof" in pairs and "truncated" in pairs
                    and pairs["eof"] == pairs["truncated"]):
                fail(node, READ_EOF_TRUNCATED_ALIAS_ERROR.format(name=pairs["eof"]))
        elif tag in {"set", "store"}:
            if tag == "store":
                validate_name(node)
            else:
                # <set> names one variable, one struct field (name.field) or one
                # field of one struct array element (name[index].field).
                depth_limit = self.limit(MAX_STRUCT_DEPTH, MAX_LINUX_STRUCT_DEPTH)
                if parse_set_target(node.attrs["name"], depth_limit) is None:
                    deep = set_target_depth_error(node.attrs["name"], depth_limit)
                    if deep is not None:
                        fail(node, deep)
                    fail(node, SET_NAME_ERROR.format(name=node.attrs["name"]))
        elif tag == "halt" and "code" in pairs:
            # M5-F4: bounded numeric Ring3 user exit status, shared by Linux.
            # The kernel target rejects the attribute, never silently ignores.
            # On Linux only, a non-literal value is a canonical u64 expression
            # checked by the one typed frontend (exit status = v & 0xFF).
            value = pairs["code"]
            if not halt_code_literal(value):
                if self.target != "linux":
                    fail(node, "halt code must be a decimal integer between 0 and 255")
            elif self.target == "kernel":
                fail(node, HALT_CODE_TARGET_ERROR)
        elif tag == "for":
            validate_name(node)
            start, end = pairs["from"], pairs["to"]
            if any(not re.fullmatch(r"[0-9]{1,20}", v) for v in (start, end)):
                fail(node, "for from/to must be unsigned decimal integer literals")
            first, last = int(start), int(end)
            loop_limit = (MAX_LOOP_TIMES if self.target == "kernel"
                          else MAX_LINUX_LOOP_TIMES)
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
                loop_limit = (MAX_LOOP_TIMES if self.target == "kernel"
                              else MAX_LINUX_LOOP_TIMES)
                digits = 3 if self.target == "kernel" else 10
                if (not count.isascii() or not count.isdecimal()
                        or len(count) > digits):
                    fail(node, f"{tag} {limit_attr} must be a decimal integer "
                               f"between 0 and {loop_limit}")
                if int(count) > loop_limit:
                    fail(node, f"{tag} {limit_attr} must be between 0 and {loop_limit} "
                               f"(got {count})")
        self.nodes += 1
        self.check_nodes(node)
        nesting = self.limit(MAX_NESTING, MAX_LINUX_NESTING)
        if len(self.stack) + int(self.implicit_main) >= nesting:
            fail(node, "source contains too many nodes or deeply nested elements "
                       f"(element nesting is limited to {nesting} levels on this target"
                       f"{self.linux_hint()}; move inner work into a <function>)")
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
        # A declaration written after this <switch> in the same block has not
        # been parsed yet, so also avoid every name in that internal shape
        # that the source text spells anywhere. Attribute values are entity-
        # decoded by the HTML parser, so scan the decoded text too
        # (htmlk_switch_&#48; is the same name as htmlk_switch_0).
        if self.unescaped_source is None:
            self.unescaped_source = html.unescape("\n".join(self.source_lines))
        used.update(re.findall(r"(?<![A-Za-z0-9_])htmlk_switch_[0-9]+",
                               self.unescaped_source))
        while True:
            name = f"htmlk_switch_{self.switch_counter}"
            self.switch_counter += 1
            if name not in used:
                return name

    def _lower_switch(self, node: Node) -> Node:
        """Lower one <switch> into the <if>/<else> tree every backend already has."""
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
        case_limit = self.limit(MAX_SWITCH_CASES, MAX_LINUX_SWITCH_CASES)
        if len(cases) > case_limit:
            fail(node, f"a <switch> supports at most {case_limit} <case> "
                       "elements, which also bounds the lowered branch depth")
        subject = expr.strip()
        simple = SIMPLE_SWITCH_EXPR.match(subject) is not None
        if simple and (subject[0].isdigit() or subject[0] in "+-"):
            # A numeric subject is compared by value, like a <case> value:
            # leading zeros stay decimal ("02" is 2, "00" is 0) and an
            # optional sign is kept by value ("-02" is -2, "+08" is 8),
            # so the lowered comparison is built from canonical digits.
            sign = "-" if subject[0] == "-" else ""
            digits = subject.lstrip("+-").strip().lstrip("0") or "0"
            if len(digits) > 20 or int(digits) > UINT64_MAX:
                fail(node, "integer literal outside u64 range")
            # A negative subject is compared through an i64 negative
            # literal, so past INT64_MIN it is refused here, at the
            # <switch>, with the same message the literal itself gets.
            if sign and digits != "0" and (len(digits) > 19
                                            or int(digits) > (1 << 63)):
                fail(node, f"negative integer literal -{digits} outside "
                           "i64 range")
            subject = "0" if digits == "0" else sign + digits
        # The whole attribute text counts, spaces included, exactly as
        # parse_expression_ast() measures every other attribute expression: a
        # simple subject never reaches that parser, so the bound is checked
        # here. A numeric literal past u64/i64 keeps its range error above.
        byte_limit = expression_byte_limit()
        if len(expr.encode("utf-8")) > byte_limit:
            fail(node, f"expression must contain 1..{byte_limit} UTF-8 bytes")
        if not simple:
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
        self.check_nodes(node, "after lowering a <switch>")
        return head

    def _chain_tail(self, node: Node, inner: bool = False) -> Node:
        """Innermost <if> of the chain that starts at this <if> element.

        Only synthetic branches are followed. ``inner`` also crosses wrappers
        of <elseif> clauses written inside their <if>.

        A lookup resumes from the memoised tail (path compression) instead of
        re-walking the chain from its head, so n clauses cost O(n), not O(n²).
        """
        cache = self.chain_tails[bool(inner)]
        trail = [node]
        node = cache.get(id(node), node)
        trail.append(node)
        while (node.tag == "if" and node.children and
               node.children[-1].tag == "else" and
               node.children[-1].desugared and
               (inner or not node.children[-1].inner) and
               len(node.children[-1].children) == 1 and
               node.children[-1].children[0].tag == "if"):
            node = node.children[-1].children[0]
            trail.append(node)
        for seen in trail:
            cache[id(seen)] = node
        return node

    def _continues_chain(self, parent: str | None) -> bool:
        """True when this <else> closes a sibling <elseif> chain."""
        if parent != "if":
            return False
        siblings = self.stack[-1].children
        last = siblings[-1] if siblings else None
        if last is not None and last.desugared and last.inner:
            return self._chain_tail(last.children[0], True).source_tag in {"elseif", "elif"}
        return bool(last is not None and last.tag == "if" and
                    self._chain_tail(last).source_tag in {"elseif", "elif"})

    def _chain_head(self, node: Node) -> Node:
        """Check branch placement and return the <if> this element continues."""
        siblings = self.stack[-1].children if self.stack else []
        previous = siblings[-1] if siblings else None
        if previous is not None and previous.inner:
            tail = self._chain_tail(previous.children[0], True)
        elif previous is None or previous.tag not in {"if", "else"}:
            if node.tag == "else":
                fail(node, "a top-level <else> must directly follow an </if>, "
                           "</elseif> or </elif> in the same block")
            fail(node, CHAIN_NEEDS_HEAD.format(tag=node.source_tag))
        elif previous.tag == "else":
            tail = previous
        elif previous.lowered:
            fail(node, f"an <{node.source_tag}> cannot continue a <switch>; "
                       "put at most one final <default> inside that switch")
        else:
            tail = self._chain_tail(previous)
        ended = tail if tail.tag == "else" else (
            tail.children[-1] if tail.children and tail.children[-1].tag == "else" else None)
        if ended is not None:
            mix = ended.inner or not ended.desugared
            note = ("do not mix <elseif>/<else> written inside <if> with a sibling "
                    "<elseif>/<else> after </if>" if mix else
                    "put every <elseif> before the <else> that closes the branch")
            if node.tag == "else":
                fail(node, "the branch before this <else> already ends with <else>; "
                           + (note if mix else "remove the duplicate <else>"))
            fail(node, f"an <{node.source_tag}> cannot follow a final <else>; " + note)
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
            elif not value or len(value.encode("utf-8")) > self.limit(
                    MAX_PRINT_TEXT_BYTES, MAX_LINUX_PRINT_TEXT_BYTES):
                fail(node, "<print> must contain 1..{} UTF-8 bytes".format(
                    self.limit(MAX_PRINT_TEXT_BYTES, MAX_LINUX_PRINT_TEXT_BYTES)))
            self.saw_print = True
        elif node.text:
            fail(node, f"text is only permitted inside <print>, not <{tag}>")
        if tag == "struct":
            if not node.children:
                fail(node, f"<struct> requires at least one <field>")
            field_limit = self.limit(MAX_STRUCT_FIELDS, MAX_LINUX_STRUCT_FIELDS)
            if len(node.children) > field_limit:
                fail(node, f"<struct> supports at most {field_limit} fields")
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
            if node.attrs.get("returns") != VOID_TYPE and (
                    not node.children or node.children[-1].tag != "return"):
                fail(node, '<function> must end with a top-level <return value="..."/>')
            self.functions.append(node)
            function_limit = self.limit(MAX_FUNCTIONS, MAX_LINUX_FUNCTIONS)
            if len(self.functions) > function_limit:
                fail(node, f"at most {function_limit} functions are supported"
                           f"{self.linux_hint()}")
        elif tag == "halt":
            # Only a top-level unconditional halt ends the reachable program.
            # A nested <halt/> (Linux) lets the enclosing block carry on.
            below = self.stack[-1] if self.stack else None
            if below is not None and (below.tag == "onboot"
                    or (below.source_tag == "program" and self.implicit_main)):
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
                wrapper.inner = node.inner
                node.inner = False
                target.children.append(wrapper)
            else:
                node.desugared = True
                target.children.append(node)
        elif self.stack:
            self.stack[-1].children.append(node)
            if tag == "array" and "values" in node.attrs:
                values = node.attrs.pop("values").split(",")
                self.nodes += len(values)
                self.check_nodes(node, "after array initialization")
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
            # Only ring0 Kernel keeps the static output and work caps: Linux
            # and Ring3 run preemptible (Ring3 under a mandatory x2APIC timer).
            if self.target == "kernel" and output > MAX_OUTPUT_BYTES:
                fail(node, f"estimated output exceeds {MAX_OUTPUT_BYTES} bytes "
                           f"(worst case {output}: {output - MAX_OUTPUT_BYTES} over)")
            if self.target == "kernel" and steps > MAX_RUNTIME_STEPS:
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
        flatten_structs(structs, target=self.target)
        funcs: dict[str, FunctionDef] = {}
        for fn in self.functions:
            name = validate_name(fn)
            if name in funcs:
                fail(fn, f"function {name!r} already defined")
            if name in structs:
                fail(fn, f"function {name!r} conflicts with struct {name!r}")
            raw = fn.attrs["params"].strip()
            parts = [] if not raw else [part.strip() for part in raw.split(",")]
            limit = MAX_LINUX_FUNCTION_ARGS if self.target == "linux" else MAX_FUNCTION_ARGS
            if len(parts) > limit:
                fail(fn, f"function parameters exceed limit of {limit}")
            params: list[str] = []
            types: dict[str, str] = {}
            for part in parts:
                bits = [bit.strip() for bit in part.split(":")]
                entered = (f"bad typed parameter {part!r}; expected "
                           "name:u32/u64/i32/i64, name:bool, name:StructName or name:u64[]")
                if len(bits) != 2 or not NAME.fullmatch(bits[0]) or keyword.iskeyword(bits[0]):
                    fail(fn, entered)
                if bits[0] in BOOL_LITERALS:
                    fail(fn, f"parameter name {bits[0]!r} is a bool literal, not a name; "
                             f"rename it, e.g. is_{bits[0]}")
                declared = bits[1]
                if declared == BYTES_TYPE:
                    if self.target != "linux":
                        fail(fn, BYTES_LINUX_ONLY)
                    param_type = BYTES_REF
                elif declared.endswith("[]") and declared[:-2] in INT_TYPES:
                    if self.target != "linux":
                        fail(fn, ARRAY_REF_LINUX_ONLY)
                    param_type = f"array:{declared[:-2]}:*"
                elif declared in SCALAR_TYPES:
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
            if returned == VOID_TYPE:
                return_type = VOID_TYPE
            elif returned in SCALAR_TYPES:
                return_type = returned
            elif returned in structs:
                # A struct return value is built by the callee and copied out of
                # the call, exactly as a struct parameter is copied into it.
                return_type = struct_code(returned)
            else:
                fail(fn, f"unknown struct type {returned!r} in returns=; "
                         "only returns=u32/u64/i32/i64, bool, void or a declared <struct> "
                         "name is implemented")
            funcs[name] = FunctionDef(name, tuple(params), (fn.children[-1] if fn.children else fn),
                                      fn, fn.children, types, return_type)
        if self.target == "linux":
            apply_linux_recursion(funcs, structs, self.program)
        check_struct_uses(self.program, structs)
        for function in funcs.values():
            check_struct_uses(function.body, structs)
        return Program(self.program, funcs, self.root_form, structs)


def check_struct_uses(nodes: list[Node], structs: dict[str, StructDef]) -> None:
    """Reject struct uses the declaration table itself can settle."""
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


def flatten_structs(structs: dict[str, StructDef], *, target: str = "kernel") -> None:
    """Give every declared struct its flattened leaf slot table (M2-UX24)."""
    state: dict[str, int] = {}  # 1 = being built, 2 = finished
    linux = target == "linux"
    depth_limit = MAX_LINUX_STRUCT_DEPTH if linux else MAX_STRUCT_DEPTH
    slot_limit = MAX_LINUX_STRUCT_FIELDS if linux else MAX_STRUCT_FIELDS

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
                if nested.count(".") + 1 > depth_limit:
                    fail(definition.source_node,
                         f"field {nested!r} of struct {name!r} nests "
                         f"{nested.count('.') + 1} structs deep; a value struct "
                         f"may nest at most {depth_limit} levels")
                paths[nested] = leaf_type
                leaves.append((nested, leaf_type))
        if len(leaves) > slot_limit:
            fail(definition.source_node,
                 f"struct {name!r} has {len(leaves)} field slots once nested "
                 f"structs are expanded; a value struct may hold at most "
                 f"{slot_limit} integer fields in total")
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
    """Refuse two nested members whose generated C helper names would collide."""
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


