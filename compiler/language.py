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
        BOOLEAN_TYPE, INTEGER_TYPE_SET, SIGNED_TYPES, UNSIGNED_TYPES, VOID_TYPE,
        MAX_LINUX_FUNCTION_ARGS, CALL_STATEMENT_ERROR, VOID_VALUE_ERROR,
        STRUCT_CALL_STATEMENT_ERROR, VOID_RETURN_ERROR, RETURN_VALUE_REQUIRED_ERROR,
        PRINT_STREAM_ERROR, PRINT_STREAM_LINUX_ONLY, HALT_CODE_TARGET_ERROR,
        width, c_type, literal_macro, estimate_bounds, apply_linux_recursion,
        MAX_NESTING, MAX_LINUX_NODES, MAX_LINUX_NESTING, MAX_LINUX_STRUCTS,
        MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_STRUCT_DEPTH, MAX_LINUX_SWITCH_CASES,
        MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_DEPTH, MAX_LINUX_PRINT_TEXT_BYTES,
        MAX_LINUX_SOURCE_BYTES, MAX_LINUX_STATIC_BYTES, MAX_LINUX_ARRAY_LENGTH,
        MAX_LINUX_LOCAL_ARRAY_LENGTH, MAX_LINUX_CHAIN_STACK, COMPILER_RECURSION_LIMIT,
        DEEP_NESTING_ERROR, deep_recursion, source_size_limit, linux_stack_array_error,
        linux_static_error, linux_limit, function_costs,
    )
    from .value_types import (
        SET_NAME_ERROR, array_code, array_details, array_element, array_is_ref, bytes_code,
        bytes_index_out_of_bounds, bytes_is_ref, bytes_length, bytes_length_out_of_bounds,
        bytes_print_value_error, bytes_set_error, bytes_text_literal, bytes_text_size,
        bytes_used_as_number, c_declaration, check_bytes_count_target, check_input_ok,
        check_read_targets, input_ok_name_error,
        element_code, gather_name, is_bytes_kind, leaf_not_struct_error,
        literal_constant_u64, nested_member_helpers, nested_member_leaves,
        nested_member_source, nested_member_suffix, parse_set_target, print_newline,
        print_stream, print_text_payload, read_attr_name_error, read_count_not_u64,
        read_count_undeclared,
        read_eof_not_bool, read_eof_undeclared, read_into_not_bytes, read_into_undeclared,
        scatter_name, set_target, set_target_depth_error, struct_code, struct_cycle_error, struct_details,
        struct_eq_name, struct_equality_helpers, struct_load, struct_member,
        struct_path_error, struct_store, struct_target_type, value_kind_text,
    )
else:
    from numeric_types import (
        BOOLEAN_TYPE, INTEGER_TYPE_SET, SIGNED_TYPES, UNSIGNED_TYPES, VOID_TYPE,
        MAX_LINUX_FUNCTION_ARGS, CALL_STATEMENT_ERROR, VOID_VALUE_ERROR,
        STRUCT_CALL_STATEMENT_ERROR, VOID_RETURN_ERROR, RETURN_VALUE_REQUIRED_ERROR,
        PRINT_STREAM_ERROR, PRINT_STREAM_LINUX_ONLY, HALT_CODE_TARGET_ERROR,
        width, c_type, literal_macro, estimate_bounds, apply_linux_recursion,
        MAX_NESTING, MAX_LINUX_NODES, MAX_LINUX_NESTING, MAX_LINUX_STRUCTS,
        MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_STRUCT_DEPTH, MAX_LINUX_SWITCH_CASES,
        MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_DEPTH, MAX_LINUX_PRINT_TEXT_BYTES,
        MAX_LINUX_SOURCE_BYTES, MAX_LINUX_STATIC_BYTES, MAX_LINUX_ARRAY_LENGTH,
        MAX_LINUX_LOCAL_ARRAY_LENGTH, MAX_LINUX_CHAIN_STACK, COMPILER_RECURSION_LIMIT,
        DEEP_NESTING_ERROR, deep_recursion, source_size_limit, linux_stack_array_error,
        linux_static_error, linux_limit, function_costs,
    )
    from value_types import (
        SET_NAME_ERROR, array_code, array_details, array_element, array_is_ref, bytes_code,
        bytes_index_out_of_bounds, bytes_is_ref, bytes_length, bytes_length_out_of_bounds,
        bytes_print_value_error, bytes_set_error, bytes_text_literal, bytes_text_size,
        bytes_used_as_number, c_declaration, check_bytes_count_target, check_input_ok,
        check_read_targets, input_ok_name_error,
        element_code, gather_name, is_bytes_kind, leaf_not_struct_error,
        literal_constant_u64, nested_member_helpers, nested_member_leaves,
        nested_member_source, nested_member_suffix, parse_set_target, print_newline,
        print_stream, print_text_payload, read_attr_name_error, read_count_not_u64,
        read_count_undeclared,
        read_eof_not_bool, read_eof_undeclared, read_into_not_bytes, read_into_undeclared,
        scatter_name, set_target, set_target_depth_error, struct_code, struct_cycle_error, struct_details,
        struct_eq_name, struct_equality_helpers, struct_load, struct_member,
        struct_path_error, struct_store, struct_target_type, value_kind_text,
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

#: <read> reads one line or one whitespace-separated word of stdin, or copies
#: argv[k] (arg="k") into a bytes buffer (Linux only). EOF before any content
#: byte is either done=true (when eof= names a bool variable) or this shared
#: input failure; arg= reads argv[k] directly and cannot take mode= or eof=.
READ_LINUX_ONLY = "<read> is only supported on the Linux target"
READ_MODES = ("line", "word")
READ_MODE_ERROR = '<read> mode must be "line" or "word" (got {value!r})'
READ_ARG_ERROR = ("<read> arg must be a positive decimal integer argv index "
                  "from 1 to 2147483647 (got {value!r}); argv[0] is the "
                  "program name and is not accepted")
READ_ARG_MODE_ERROR = ('<read> arg= reads argv[k] directly and cannot be combined '
                       'with mode=; write <read into="buf" count="n" arg="1"/>')
READ_ARG_EOF_ERROR = ('<read> arg= reads argv[k] directly and cannot be combined '
                      'with eof=; write <read into="buf" count="n" arg="1"/>')
READ_MODE_REQUIRED_ERROR = ('<read> needs mode="line|word" or arg="k": write '
                            '<read into="buf" count="n" mode="line"/> to read '
                            'stdin, or <read into="buf" count="n" arg="1"/> to '
                            'copy argv[1]')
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
#: Every <print> form appends a trailing LF unless newline="false" (Linux/kernel).
PRINT_NEWLINE_ERROR = 'newline must be "true" or "false" (got {value!r})'
PRINT_NEWLINE_USER_ERROR = ("<print newline=\"false\"> is not supported on the "
                            "Ring3 user target; every report must end with a newline")
PRINT_TEXT_ATTR_ERROR = ("<print> has no text= attribute: write <print>text</print>, "
                         'or <print newline="false">text</print> to omit the '
                         "trailing newline")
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
           "print": {"value", "length", "newline", "stream"},
           "let": {"name", "type", "value", "length", "text", "count"}, "set": {"name", "value"},
           "struct": {"name"}, "field": {"name", "type"},
           "array": {"name", "type", "length", "values"}, "store": {"name", "index", "value"},
           "if": {"test"}, "repeat": {"times"}, "for": {"name", "from", "to"}, "while": {"test", "max"}, "halt": {"code"},
           "function": {"name", "params", "returns", "max_depth"}, "return": {"value"},
           "elseif": {"test"},
           "switch": {"expr"}, "case": {"value"}, "default": set(),
           "input": {"name", "type", "arg", "ok"},
           "read": {"into", "count", "mode", "eof", "arg"}, "call": {"value"},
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
    inner: bool = False  # synthetic <else> of an <elseif> written inside its <if>


def fail(node: Node, message: str) -> None:
    raise CompileError(f"line {node.line}, column {node.col + 1}: {message}")


def fail_at(line: int, column: int, message: str) -> None:
    """Raise a positioned whole-document error (line and column are 1-based)."""
    raise CompileError(f"line {line}, column {column}: {message}")


def source_size_error(limit: int = MAX_SOURCE_BYTES) -> CompileError:
    """The one source-size diagnostic, shared by every caller."""
    return CompileError(f"line 1, column 1: source exceeds {limit} bytes")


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
        # <switch> expression temporaries get a deterministic unique name.
        self.switch_counter = 0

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
        branch = bool(self.stack) and self.stack[-1].tag in {"if", "elseif"}
        if branch and self.stack[-1].children and self.stack[-1].children[-1].inner:
            if tag not in {"elseif", "elif", "else"}:
                top = self.stack[-1].source_tag
                fail(node, f"<elseif> must be the final child of <{top}>")
        if canonical == "elseif":
            last = self.stack[-1].children[-1] if branch and self.stack[-1].children else None
            if branch and (last is None or last.tag not in {"if", "else"}):
                node.inner = True
                self.chain_target[id(node)] = self.stack[-1]
            else:
                node.inner = bool(last is not None and last.inner)
                self.chain_target[id(node)] = self._chain_head(node)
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
                values = [v.strip() for v in pairs["values"].split(",")]
                values_limit = self.limit(MAX_ARRAY_LENGTH, MAX_LINUX_LOCAL_ARRAY_LENGTH)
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
            for attr in ("into", "count", "eof"):
                if attr in pairs:
                    value = pairs[attr]
                    if (not NAME.fullmatch(value) or keyword.iskeyword(value)
                            or value in BOOL_LITERALS):
                        fail(node, read_attr_name_error(attr, value))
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
            value = pairs["code"]
            if not (value.isascii() and value.isdecimal() and
                    len(value) <= 3 and 0 <= int(value) <= 255):
                fail(node, "halt code must be a decimal integer between 0 and 255")
            if self.target == "kernel":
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
        # that the source text spells anywhere.
        used.update(re.findall(r"(?<![A-Za-z0-9_])htmlk_switch_[0-9]+",
                               "\n".join(self.source_lines)))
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
                    4096, MAX_LINUX_PRINT_TEXT_BYTES):
                fail(node, f"<print> must contain 1..{self.limit(4096, MAX_LINUX_PRINT_TEXT_BYTES)} UTF-8 bytes")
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


@deep_recursion
def parse(source: str, *, target: str = "kernel") -> Program:
    if target not in ("kernel", "linux", "user"):
        raise CompileError(f"unknown compiler target {target!r}")
    if len(source.encode("utf-8")) > source_size_limit(target):
        raise source_size_error(source_size_limit(target))
    parser = KernelParser(target=target)
    parser.source_lines = source.split("\n")
    parser.feed(source)
    parser.close()
    return parser.finish()


def parse_expression_ast(node: Node, source: str, *,
                         statement_call: bool = False,
                         byte_store: bool = False) -> ast.Expression:
    """Parse one expression source under the shared size and AST limits."""
    if not source or len(source.encode("utf-8")) > 256:
        fail(node, "expression must contain 1..256 UTF-8 bytes")
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        fail(node, f"invalid expression {source!r}: {exc.msg}")
    if sum(1 for _ in ast.walk(tree)) > 64:
        fail(node, "expression too complex (over 64 AST nodes)")
    if statement_call and not (isinstance(tree.body, ast.Call)
                               and isinstance(tree.body.func, ast.Name)
                               and not tree.body.keywords):
        fail(node, CALL_STATEMENT_ERROR)
    if byte_store:
        # A bytes <store> literal must be 0..255; only a runtime value keeps
        # the low-8-bit truncation (v mod 256).
        constant = literal_constant_u64(tree.body)
        if constant is not None and not 0 <= constant <= 255:
            fail(node, BYTES_STORE_LITERAL_ERROR.format(value=constant))
    return tree


def report_budget(nodes: list[Node]) -> int:
    """Worst-case count of user report events a statement list can emit."""
    total = 0
    for node in nodes:
        if node.tag == "print":
            total += 1
        elif node.tag == "if":
            alternate = (node.children[-1] if node.children and
                         node.children[-1].tag == "else" else None)
            positive = node.children[:-1] if alternate else node.children
            total += max(report_budget(positive),
                         report_budget(alternate.children) if alternate else 0)
        elif node.tag in {"repeat", "while"}:
            count = int(node.attrs["times" if node.tag == "repeat" else "max"])
            total += count * report_budget(node.children)
        elif node.children:
            total += report_budget(node.children)
        if total > 8:
            fail(node, "user output budget exceeds 8 syscall reports")
    return total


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
               byte_store: bool = False,
               sequence: bool = False,
               statement_call: bool = False,
               effect_out: list[bool] | None = None) -> str:
    """Typecheck/emit one expression as C11 with explicit wrap and conversions."""
    tree = parse_expression_ast(node, source, statement_call=statement_call,
                               byte_store=byte_store)
    if expected_type is not None and expected_type not in SCALAR_TYPES:
        fail(node, f"unsupported expression type {expected_type!r}")
    types = variable_types or {}
    funcs = functions or {}
    struct_table = structs or {}
    literals = {"literal", "negative_literal"}
    signed = {"i32", "i64"}
    unsigned = {"u32", "u64"}

    def field_info(item: ast.Attribute) -> tuple[str, str, str, str, ast.AST | None]:
        """Resolve ``name.field``, ``name.inner.field`` or ``name[index].field``."""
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
        if len(parts) > MAX_LINUX_STRUCT_DEPTH:
            fail(node, f"{base}.{'.'.join(parts)} nests deeper than "
                       f"{MAX_LINUX_STRUCT_DEPTH} struct levels")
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
        """Check one by-value struct argument and its value semantics."""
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

    def bytes_argument(arg: ast.AST, name: str, param: str) -> tuple[str, str]:
        """Check one by-reference bytes argument; return its name and type."""
        if not isinstance(arg, ast.Name):
            fail(node, f"function {name!r} parameter {param!r} requires a bytes "
                       f"buffer variable; pass a bytes buffer name")
        if arg.id not in variables:
            fail(node, f"undefined variable {arg.id!r}")
        actual = types.get(arg.id, "u64")
        if not is_bytes_kind(actual):
            fail(node, f"function {name!r} parameter {param!r} requires a bytes "
                       f"buffer; {arg.id!r} is {value_kind_text(actual)}, not bytes")
        return arg.id, actual

    def array_ref_argument(arg: ast.AST, name: str, param: str, required: str) -> tuple[str, str]:
        """Check one by-reference numeric array argument; return its name and type."""
        element = required[len("array:"):-2]
        if not isinstance(arg, ast.Name):
            fail(node, f"function {name!r} parameter {param!r} requires a {element} "
                       f"array variable; pass an array name")
        if arg.id not in variables:
            fail(node, f"undefined variable {arg.id!r}")
        actual = types.get(arg.id, "u64")
        detail = array_details(actual)
        if detail is None:
            fail(node, f"function {name!r} parameter {param!r} requires a {element} "
                       f"array; {arg.id!r} is {value_kind_text(actual)}, not a {element} array")
        if detail[0] != element:
            fail(node, f"function {name!r} parameter {param!r} requires a {element} "
                       f"array; {arg.id!r} holds {detail[0]} elements, not {element}")
        return arg.id, actual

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
            is_bytes = is_bytes_kind(declared)
            if name not in variables or (detail is None and not is_bytes):
                fail(node, f"undefined array {name!r}; declare <array> first")
            index_type = kind(item.slice)
            if index_type not in unsigned | signed | literals:
                fail(node, BYTES_INDEX_TYPE_ERROR if is_bytes else ARRAY_INDEX_TYPE_ERROR)
            if is_bytes:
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
            if is_bytes_kind(item_type):
                fail(node, bytes_used_as_number(item.id))
            # A struct name is a whole struct value here; a context that needs
            # a number refuses it with one message (see the root check).
            return item_type
        if isinstance(item, ast.Call):
            if not isinstance(item.func, ast.Name) or item.keywords:
                fail(node, "unsupported function call; expected a plain name and positional integer arguments")
            name = item.func.id
            root_call = statement_call and item is tree.body
            if name in INT_TYPES:
                if root_call:
                    fail(node, CALL_STATEMENT_ERROR)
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
            if func.return_type == VOID_TYPE and not root_call:
                fail(node, VOID_VALUE_ERROR.format(name=name))
            if root_call and struct_details(func.return_type) is not None:
                fail(node, STRUCT_CALL_STATEMENT_ERROR)
            if len(item.args) != len(func.params):
                fail(node, f"function {name!r} expects {len(func.params)} arguments; got {len(item.args)}")
            for arg, param in zip(item.args, func.params):
                required = func.param_types.get(param, "u64")
                if required == BYTES_REF:
                    bytes_argument(arg, name, param)
                    continue
                if array_is_ref(required):
                    array_ref_argument(arg, name, param, required)
                    continue
                if isinstance(arg, ast.Name) and is_bytes_kind(types.get(arg.id, "")):
                    fail(node, f"function {name!r} parameter {param!r} requires "
                               f"{required}; pass a {required} value, not bytes "
                               f"buffer {arg.id!r}")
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
        """Evaluate validated, literal-only integer expressions for index checks."""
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
        if index_type not in unsigned | signed | literals:
            fail(node, BYTES_INDEX_TYPE_ERROR if label == "bytes" else ARRAY_INDEX_TYPE_ERROR)
        preferred_index = "u64" if index_type == "literal" else None
        emitted = emit(item, preferred_index)
        constant = constant_integer(item, preferred_index)
        if constant is not None and length >= 0 and not 0 <= constant < length:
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
        if constant is not None and capacity >= 0 and not 0 <= constant <= capacity:
            fail(node, bytes_length_out_of_bounds(constant, capacity))
        return emitted

    def side_effect(item: ast.AST) -> bool:
        if not (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                and item.func.id in funcs):
            return False
        return any(kind == BYTES_REF or array_is_ref(kind)
                   for kind in funcs[item.func.id].param_types.values())

    def effect(item: ast.AST) -> tuple[bool, bool]:
        """(can observably affect evaluation, needs left-to-right sequencing)."""
        if isinstance(item, ast.Call):
            parts = [effect(arg) for arg in item.args]
            return ((isinstance(item.func, ast.Name) and item.func.id in funcs)
                    or any(o for o, _ in parts),
                    sum(o for o, _ in parts) > 1 or any(n for _, n in parts))
        if isinstance(item, ast.Subscript):
            return True, effect(item.slice)[1]
        if isinstance(item, ast.Attribute):
            return effect(item.value) if isinstance(item.value, (ast.Subscript, ast.Attribute)) else (False, False)
        if isinstance(item, ast.BinOp):
            lo, ln = effect(item.left)
            ro, rn = effect(item.right)
            return (isinstance(item.op, (ast.Div, ast.Mod)) or lo or ro,
                    (lo and ro) or ln or rn)
        if isinstance(item, ast.UnaryOp):
            return effect(item.operand)
        if isinstance(item, ast.Compare):
            lo, ln = effect(item.left)
            ro, rn = effect(item.comparators[0])
            return lo or ro, (lo and ro) or ln or rn
        if isinstance(item, ast.BoolOp):
            parts = [effect(value) for value in item.values]
            return any(o for o, _ in parts), any(n for _, n in parts)
        return False, False

    ordered = sequence and effect(tree.body)[1]
    seq_counter = [0]

    def c_kind(kind_name: str) -> str:
        sname = struct_details(kind_name)
        if sname is not None:
            return f"struct htmlk_struct_{sname}"
        return c_type("u64" if kind_name == "boolean" else kind_name)

    def simple(item: ast.AST) -> bool:
        return (isinstance(item, (ast.Name, ast.Constant)) or
                (isinstance(item, ast.UnaryOp)
                 and isinstance(item.op, (ast.USub, ast.UAdd))
                 and isinstance(item.operand, ast.Constant)))

    def same_pure_expression(a: ast.AST, b: ast.AST) -> bool:
        """True when two operands are the same side-effect-free expression."""
        if ast.dump(a) != ast.dump(b):
            return False
        return not any(side_effect(part) for part in ast.walk(a))

    def contains_invert(item: ast.AST) -> bool:
        return any(isinstance(part, ast.UnaryOp) and isinstance(part.op, ast.Invert)
                   for part in ast.walk(item))

    def literal_operand(item: ast.AST, typ: str) -> bool:
        """True when a constant unsigned operand is emitted as a plain literal.

        Div/mod and shifts emit helper calls whose value GCC does not fold, and
        signed casts emit range helpers, so those comparisons still need the
        bit-mask decision. Literal-only C comparisons are accepted unwarned and
        keep their direct spelling.
        """
        if constant_integer(item, typ) is None:
            return False
        if isinstance(item, ast.Constant):
            return True
        if isinstance(item, ast.UnaryOp):
            return (isinstance(item.op, (ast.UAdd, ast.Invert))
                    and literal_operand(item.operand, typ))
        if isinstance(item, ast.BinOp):
            return (type(item.op) in (ast.Add, ast.Sub, ast.Mult,
                                     ast.BitAnd, ast.BitOr, ast.BitXor)
                    and literal_operand(item.left, typ)
                    and literal_operand(item.right, typ))
        if (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                and item.func.id in unsigned and len(item.args) == 1
                and not item.keywords):
            return literal_operand(item.args[0], typ)
        return False

    def unsigned_bit_masks(item: ast.AST, typ: str) -> tuple[int, int] | None:
        """Known-1 and known-0 bit masks for one unsigned comparison operand.

        Walks constants, bitwise operators, complements and shifts to learn
        which bits of the operand's value are fixed. Every value the operand
        can take has a 1 at each bit in ``ones`` and a 0 at each bit in
        ``zeros``; any other bit may hold either value. An operand shape the
        walk does not model (a call, index, field, arithmetic, cast, ...)
        simply has no known bits, so a mask applied around it is still known.
        """
        if typ not in unsigned:
            return None
        bits = width(typ)
        full = (1 << bits) - 1
        constant = constant_integer(item, typ)
        if constant is not None:
            value = constant & full
            return value, full ^ value
        if isinstance(item, ast.Name):
            return 0, 0
        if (isinstance(item, ast.Subscript) and isinstance(item.value, ast.Name)
                and is_bytes_kind(types.get(item.value.id, ""))):
            # A bytes element is one byte: every bit above bit 7 is 0.
            return 0, full & ~0xFF
        if (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                and item.func.id in INT_TYPES and len(item.args) == 1
                and not item.keywords):
            # An explicit unsigned cast truncates (u64 -> u32) or zero-extends
            # (u32 -> u64); anything else (signed casts, ...) has no known bit.
            target = item.func.id
            if target not in unsigned:
                return 0, 0
            inner_type = kind(item.args[0])
            inner_in_unsigned = inner_type in unsigned
            inner = (unsigned_bit_masks(item.args[0], inner_type)
                     if inner_in_unsigned else None) or (0, 0)
            out_bits = width(target)
            out_mask = (1 << out_bits) - 1
            inner_ones = inner[0] & out_mask
            inner_zeros = inner[1] & out_mask
            if inner_in_unsigned and out_bits > width(inner_type):
                # Zero-extension from a narrower unsigned operand.
                inner_zeros |= out_mask ^ ((1 << width(inner_type)) - 1)
            if width(typ) > out_bits:
                # Zero-extension to a wider comparison type.
                inner_zeros |= full ^ out_mask
            return inner_ones & full, inner_zeros & full
        if isinstance(item, ast.UnaryOp):
            if isinstance(item.op, ast.UAdd):
                return unsigned_bit_masks(item.operand, typ)
            if isinstance(item.op, ast.Invert):
                inner = unsigned_bit_masks(item.operand, typ) or (0, 0)
                ones, zeros = inner
                return zeros & full, ones & full
            return 0, 0
        if not isinstance(item, ast.BinOp):
            return 0, 0
        op = type(item.op)
        if op in (ast.BitAnd, ast.BitOr, ast.BitXor):
            l_ones, l_zeros = unsigned_bit_masks(item.left, typ) or (0, 0)
            r_ones, r_zeros = unsigned_bit_masks(item.right, typ) or (0, 0)
            if op is ast.BitOr:
                # A known 1 on either side stays 1; a 0 needs both sides 0.
                return l_ones | r_ones, l_zeros & r_zeros
            if op is ast.BitAnd:
                # A known 0 on either side stays 0; a 1 needs both sides 1.
                return l_ones & r_ones, l_zeros | r_zeros
            if same_pure_expression(item.left, item.right):
                # A value XOR itself is 0 (this is also what makes
                # ``(x ^ x) & mask <= ...`` fold).
                return 0, full
            # XOR needs both sides known, and yields 1 exactly when they differ.
            known = (l_ones | l_zeros) & (r_ones | r_zeros)
            ones = ((l_ones & r_zeros) | (l_zeros & r_ones)) & known
            zeros = ((l_ones & r_ones) | (l_zeros & r_zeros)) & known
            return ones, zeros
        if op in (ast.LShift, ast.RShift):
            ones, zeros = unsigned_bit_masks(item.left, typ) or (0, 0)
            shift = constant_integer(item.right, typ)
            if shift is None:
                # An unknown count can move any bit anywhere.
                return 0, 0
            if shift >= bits:
                # htmlk_shl_*/htmlk_shr_* return 0 for a count at or past width.
                return 0, full
            if op is ast.LShift:
                # The shifted-in low bits are 0.
                return ((ones << shift) & full,
                        ((zeros << shift) | ((1 << shift) - 1)) & full)
            # A logical right shift brings in 0 high bits.
            high = full ^ (full >> shift)
            return (ones >> shift) & full, ((zeros >> shift) | high) & full
        # Other arithmetic has no bit the walk can vouch for.
        return 0, 0

    def fixed_unsigned_comparison(left_item: ast.AST, right_item: ast.AST,
                                  typ: str, operator: type) -> int | None:
        """Decide one unsigned comparison its bit masks already fix.

        Returns 1 or 0 when every value the two operands can take makes the
        comparison true or false, otherwise None. Equality is decided by a bit
        known 1 on one side and 0 on the other (or both sides fully fixed);
        ordered comparisons use the interval that lies between the known-1
        low bound and the not-known-0 high bound. A comparison of two literal
        constants keeps its direct C spelling: GCC accepts those unwarned and
        existing generated output stays unchanged.
        """
        if literal_operand(left_item, typ) and literal_operand(right_item, typ):
            return None
        left = unsigned_bit_masks(left_item, typ)
        right = unsigned_bit_masks(right_item, typ)
        if left is None or right is None:
            return None
        l_ones, l_zeros = left
        r_ones, r_zeros = right
        bits = width(typ)
        full = (1 << bits) - 1
        differ = bool((l_ones & r_zeros) | (l_zeros & r_ones))
        if operator in (ast.Eq, ast.NotEq):
            if differ:
                return 0 if operator is ast.Eq else 1
            if ((l_ones | l_zeros) == full and (r_ones | r_zeros) == full):
                return 1 if operator is ast.Eq else 0
            return None
        l_lo, l_hi = l_ones, full ^ l_zeros
        r_lo, r_hi = r_ones, full ^ r_zeros
        if operator is ast.Lt:
            always_true, always_false = l_hi < r_lo, l_lo >= r_hi
        elif operator is ast.LtE:
            always_true, always_false = l_hi <= r_lo, l_lo > r_hi
        elif operator is ast.Gt:
            always_true, always_false = l_lo > r_hi, l_hi <= r_lo
        else:
            always_true, always_false = l_lo >= r_hi, l_hi < r_lo
        if always_true:
            return 1
        if always_false:
            return 0
        return None

    def seq_block(decls: list[str], text: str) -> str:
        if not decls:
            return text
        return "({ " + " ".join(decls) + " " + text + "; })"

    def seq_temp(decls: list[str], kind_name: str, text: str) -> str:
        name = f"htmlk_seq_{seq_counter[0]}"
        seq_counter[0] += 1
        decls.append(f"{c_kind(kind_name)} {name} = {text};")
        return name

    def emit(item: ast.AST, preferred: str | None = None) -> str:
        inferred = kind(item)
        if inferred not in literals | CONDITIONS and preferred not in (None, inferred):
            fail(node, f"expected {preferred} expression but got {inferred}; use explicit {preferred}(...) conversion")
        if isinstance(item, ast.Attribute):
            base, struct_name, _path, field_type, index_item = field_info(item)
            symbol = variables[base] if isinstance(variables, dict) else "htmlk_" + base
            decls: list[str] = []
            if index_item is None:
                parent = symbol
            else:
                _, length = array_details(types[base])
                index_c = checked_index(index_item, length)
                if ordered and not simple(index_item):
                    index_c = seq_temp(decls, "u64", index_c)
                parent = array_element(symbol, index_c, length)
            if field_type not in SCALAR_TYPES:
                # A whole nested member is one value gathered from every slot
                # under its path; the parent lvalue (and so its one checked
                # index) is written once.
                result = nested_member_source(struct_name, _path, parent)
            else:
                result = struct_load(field_type, f"{parent}.{struct_member(_path)}")
            return seq_block(decls, result)
        if isinstance(item, ast.Constant) and type(item.value) is int:
            resolved = preferred or "u64"
            limit = (1 << (width(resolved) - (1 if resolved in signed else 0))) - 1
            if item.value > limit:
                fail(node, f"integer literal {item.value} outside {resolved} range; use an explicit numeric conversion")
            return f"{literal_macro(resolved)}({item.value})"
        if isinstance(item, ast.Subscript):
            name = item.value.id  # kind() already restricted this to a declared array.
            symbol = variables[name] if isinstance(variables, dict) else "htmlk_" + name
            decls = []
            if is_bytes_kind(types[name]):
                if bytes_is_ref(types[name]):
                    index_c = checked_index(item.slice, DYNAMIC_LENGTH, "bytes")
                    if ordered and not simple(item.slice):
                        index_c = seq_temp(decls, "u64", index_c)
                    result = (f"((uint64_t)({symbol}.data[htmlk_checked_index((uint64_t)("
                              f"{index_c}), {symbol}.len)]))")
                else:
                    capacity = bytes_length(types[name])
                    index_c = checked_index(item.slice, capacity, "bytes")
                    if ordered and not simple(item.slice):
                        index_c = seq_temp(decls, "u64", index_c)
                    result = (f"((uint64_t)({symbol}[htmlk_checked_index((uint64_t)("
                              f"{index_c}), UINT64_C({capacity}))]))")
            else:
                _, length = array_details(types[name])
                index_c = checked_index(item.slice, length if length != DYNAMIC_LENGTH
                                        else DYNAMIC_LENGTH)
                if ordered and not simple(item.slice):
                    index_c = seq_temp(decls, "u64", index_c)
                if length == DYNAMIC_LENGTH:
                    result = (f"{symbol}.data[htmlk_checked_index((uint64_t)({index_c}), "
                              f"{symbol}.len)]")
                else:
                    result = array_element(symbol, index_c, length)
            return seq_block(decls, result)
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
            decls = []
            for arg, param in zip(item.args, func.params):
                required = func.param_types.get(param, "u64")
                if required == BYTES_REF:
                    arg_name, arg_kind = bytes_argument(arg, name, param)
                    symbol = variables[arg_name]
                    if bytes_is_ref(arg_kind):
                        arguments.append(symbol)
                    else:
                        arguments.append(f"htmlk_bytes_make({symbol}, "
                                         f"UINT64_C({bytes_length(arg_kind)}))")
                    continue
                if array_is_ref(required):
                    arg_name, arg_kind = array_ref_argument(arg, name, param, required)
                    symbol = variables[arg_name]
                    element, length = array_details(arg_kind)
                    if length == DYNAMIC_LENGTH:
                        arguments.append(symbol)
                    else:
                        arguments.append(f"htmlk_aref_{element}_make({symbol}, "
                                         f"UINT64_C({length}))")
                    continue
                required_struct = struct_details(required)
                if required_struct is not None:
                    struct_argument(arg, name, param, required_struct)
                    text = emit(arg)
                else:
                    text = emit(arg, required)
                if ordered and not simple(arg):
                    text = seq_temp(decls, required, text)
                arguments.append(text)
            if calls is not None:
                calls.append(name)
            result = f"htmlk_fn_{name}(" + ", ".join(arguments) + ")"
            return seq_block(decls, result)
        if isinstance(item, ast.BinOp):
            resolved = inferred if inferred not in literals else (
                preferred or ("i64" if inferred == "negative_literal" else "u64")
            )
            decls = []
            left = emit(item.left, resolved)
            right = emit(item.right, resolved)
            if ordered and not simple(item.left):
                left = seq_temp(decls, resolved, left)
            if ordered and not simple(item.right):
                right = seq_temp(decls, resolved, right)
            operator = type(item.op)
            if operator in (ast.Add, ast.Sub, ast.Mult):
                op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}[operator]
                if resolved in signed:
                    helper = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul"}[operator]
                    result = f"htmlk_{helper}_{resolved}({left}, {right})"
                else:
                    result = f"(({c_type(resolved)})({left} {op} {right}))"
            elif operator in (ast.Div, ast.Mod):
                helper = "div" if operator == ast.Div else "mod"
                result = f"htmlk_{helper}_{resolved}({left}, {right})"
            else:
                if resolved not in unsigned:
                    fail(node, "bitwise operations require u32/u64; use an explicit conversion")
                op = {ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^"}.get(operator)
                if op is not None:
                    result = f"(({c_type(resolved)})({left} {op} {right}))"
                else:
                    helper = "shl" if operator == ast.LShift else "shr"
                    result = f"htmlk_{helper}_{resolved}({left}, {right})"
            return seq_block(decls, result)
        if isinstance(item, ast.Compare):
            left_kind, right_kind = kind(item.left), kind(item.comparators[0])
            symbol = comparison_symbol(item.ops[0])
            decls = []
            if struct_comparison(node, left_kind, right_kind, symbol):
                # One call, two by-value arguments: each operand is built once,
                # so `make(...)` or `r.tl` copies its slots exactly once.
                struct_name = struct_details(left_kind)
                left = emit(item.left)
                right = emit(item.comparators[0])
                if ordered and not simple(item.left):
                    left = seq_temp(decls, left_kind, left)
                if ordered and not simple(item.comparators[0]):
                    right = seq_temp(decls, right_kind, right)
                call = f"{struct_eq_name(struct_name)}({left}, {right})"
                result = call if symbol == "==" else f"(!{call})"
            elif left_kind in CONDITIONS and right_kind in CONDITIONS:
                # Both operands are canonical 1/0 slots, so the integer compare
                # the C front half always emits is exactly equality of flags.
                operator = "==" if symbol == "==" else "!="
                left = emit(item.left)
                right = emit(item.comparators[0])
                if ordered and not simple(item.left):
                    left = seq_temp(decls, left_kind, left)
                if ordered and not simple(item.comparators[0]):
                    right = seq_temp(decls, right_kind, right)
                result = f"({left} {operator} {right})"
                if left == right:
                    # One flag compared with itself is always equal; GCC rejects
                    # the direct C comparison under -Werror=tautological-compare.
                    # Keep both operand evaluations and emit the fixed result.
                    result = (f"((void)({left}), (void)({right}), "
                              f"{1 if symbol == '==' else 0})")
            else:
                inferred_operand = require_pair(left_kind, right_kind, "comparison")
                operand_type = inferred_operand if inferred_operand not in literals else (
                    "i64" if inferred_operand == "negative_literal" else "u64"
                )
                left = emit(item.left, operand_type)
                right = emit(item.comparators[0], operand_type)
                if ordered and not simple(item.left):
                    left = seq_temp(decls, operand_type, left)
                if ordered and not simple(item.comparators[0]):
                    right = seq_temp(decls, operand_type, right)
                operator = type(item.ops[0])
                ops = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<",
                       ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
                result = f"({left} {ops[operator]} {right})"
                if left == right:
                    # Comparing one expression with itself is a constant; keep
                    # both evaluations without tripping -Wtautological-compare.
                    constant = 1 if operator in (ast.Eq, ast.LtE, ast.GtE) else 0
                    result = f"((void)({left}), (void)({right}), {constant})"
                elif operand_type in unsigned and (
                        (operator in (ast.Lt, ast.GtE) and
                         constant_integer(item.comparators[0], operand_type) == 0) or
                        (operator in (ast.Gt, ast.LtE) and
                         constant_integer(item.left, operand_type) == 0)):
                    # An unsigned value is never below zero and always at least
                    # zero: emit the constant result and evaluate the operand
                    # once instead of tripping -Wtype-limits in the generated C.
                    constant = 1 if operator in (ast.GtE, ast.LtE) else 0
                    evaluated = left if operator in (ast.Lt, ast.GtE) else right
                    result = f"((void)({evaluated}), {constant})"
                elif operand_type in unsigned:
                    # A bitwise mask can fix the outcome of a comparison, e.g.
                    # (x | 2) == 5 is always false. GCC's -Wtautological-compare
                    # rejects the direct C compare under -Werror, so decide it
                    # from the operands' known bits and keep both evaluations.
                    folded = fixed_unsigned_comparison(
                        item.left, item.comparators[0], operand_type, operator)
                    if folded is not None:
                        result = f"((void)({left}), (void)({right}), {folded})"
                    elif not ordered and (
                            contains_invert(item.left) or
                            contains_invert(item.comparators[0])):
                        # GCC's -Wsign-compare also warns when a promoted bitwise
                        # complement is compared with a constant. Bind such an
                        # operand to a temporary so the compare sees a value.
                        if contains_invert(item.left):
                            left = seq_temp(decls, operand_type, left)
                        if contains_invert(item.comparators[0]):
                            right = seq_temp(decls, operand_type, right)
                        result = f"({left} {ops[operator]} {right})"
            return seq_block(decls, result)
        if isinstance(item, ast.BoolOp):
            op = " && " if isinstance(item.op, ast.And) else " || "
            return "(" + op.join(emit(value) for value in item.values) + ")"
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Not):
            return f"(!{emit(item.operand)})"
        fail(node, f"unsupported expression syntax: {type(item).__name__}")

    if index_only is not None:
        # <set name="p[i].x">: the index obeys the same rule and guard a load uses.
        emitted = checked_index(tree.body, index_only, index_label)
        if effect_out is not None:
            preferred = "u64" if kind(tree.body) == "literal" else None
            constant = constant_integer(tree.body, preferred)
            effect_out.append(effect(tree.body)[0] or constant is None or index_only < 0
                              or not 0 <= constant < index_only)
        return emitted
    if count_only is not None:
        # <print value="s" length="n"/>: the count obeys the buffer capacity.
        emitted = checked_count(tree.body, count_only)
        if effect_out is not None:
            effect_out.append(effect(tree.body)[0])
        return emitted
    output = emit(tree.body, expected_type if struct_expected is None else struct_expected)
    if type_out is not None:
        type_out.append(actual_type)
    if effect_out is not None:
        effect_out.append(effect(tree.body)[0])
    return output
