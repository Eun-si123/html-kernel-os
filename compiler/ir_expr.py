"""Typed HTMLK IR node model and expression lowering (split from compiler/ir.py).

Everything that was the top half of ``compiler/ir.py`` lives here: the frozen
IR schema (``Type``, the operation enums, every ``ExprIR``/``StmtIR`` node,
``ProgramIR`` and the target ``PRIVILEGES`` table), the shared IR helpers
(``_pos``, ``_wrap``, ``_truncating_divmod``, ``conversion_rule`` and the
struct path predicates) and ``_ExpressionLowering``, the expression type
checker and ``ExprIR`` builder mixed into ``ir._Lowerer``.

``compiler/ir.py`` re-exports every name defined here, so callers keep
importing the same canonical typed-IR module. The split is purely structural
to keep each published compiler module under ``MAX_COMPILER_FILE`` (131,072 B);
no behavior changed.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from enum import Enum
from typing import Iterator

if __package__:
    from .language import (
        BOOL_LITERALS, BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE,
        BYTES_INDEX_TYPE_ERROR, ARRAY_INDEX_TYPE_ERROR, VOID_TYPE, CALL_STATEMENT_ERROR,
        VOID_VALUE_ERROR, STRUCT_CALL_STATEMENT_ERROR, BYTES_REF, CONDITIONS,
        FIELD_ACCESS_ERROR, Node, NUMBER_NOT_BOOL, MAX_STRUCT_DEPTH,
        MAX_LINUX_STRUCT_DEPTH, UINT64_MAX, array_is_ref, bytes_index_out_of_bounds,
        bytes_used_as_number, comparison_symbol, described_kind, fail,
        parse_expression_ast, leaf_not_struct_error, struct_code, struct_comparison,
        struct_details, struct_path_error, struct_value_as_number,
    )
    from .numeric_types import INTEGER_TYPE_SET, NOT_AN_ARRAY_READ, literal_unary_value
else:
    from language import (
        BOOL_LITERALS, BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE,
        BYTES_INDEX_TYPE_ERROR, ARRAY_INDEX_TYPE_ERROR, VOID_TYPE, CALL_STATEMENT_ERROR,
        VOID_VALUE_ERROR, STRUCT_CALL_STATEMENT_ERROR, BYTES_REF, CONDITIONS,
        FIELD_ACCESS_ERROR, Node, NUMBER_NOT_BOOL, MAX_STRUCT_DEPTH,
        MAX_LINUX_STRUCT_DEPTH, UINT64_MAX, array_is_ref, bytes_index_out_of_bounds,
        bytes_used_as_number, comparison_symbol, described_kind, fail,
        parse_expression_ast, leaf_not_struct_error, struct_code, struct_comparison,
        struct_details, struct_path_error, struct_value_as_number,
    )
    from numeric_types import INTEGER_TYPE_SET, NOT_AN_ARRAY_READ, literal_unary_value

TARGETS = ("kernel", "linux", "user")
LITERAL_KINDS = ("literal", "negative_literal")


class Type(Enum):
    """Every value type the checked front end can produce."""

    U32 = "u32"
    U64 = "u64"
    I32 = "i32"
    I64 = "i64"
    BOOL = "bool"
    VOID = "void"

    @property
    def width(self) -> int:
        if self in (Type.BOOL, Type.VOID):
            raise ValueError("boolean or void has no integer width")
        return 32 if self.name.endswith("32") else 64

    @property
    def signed(self) -> bool:
        return self.name.startswith("I")

    @property
    def integer(self) -> bool:
        return self not in (Type.BOOL, Type.VOID)


@dataclass(frozen=True)
class ArrayType:
    """Fixed-length array type; ``length`` None is a by-reference param view."""

    element: TypeRef
    length: int | None


@dataclass(frozen=True)
class BytesType:
    """Fixed-length stack byte buffer, or a by-reference parameter view.

    ``length`` is the declared capacity of a local buffer, or None for a Linux
    function's ``bytes`` parameter: its pointer and caller capacity travel
    together in the callee frame (``ceil(length / 8)`` words, or 2 words for a
    parameter) and every access carries the same bounds guard as an array.
    """

    length: int | None


@dataclass(frozen=True)
class StructType:
    """Declared value struct: ordered, unique scalar fields in 8-byte slots.

    Every field occupies one 8-byte slot holding its canonical value form
    (unsigned zero-extended, signed sign-extended), so the C backend and the
    direct machine-code backend address the same field the same way.
    """

    name: str
    fields: tuple[tuple[str, Type], ...]

    @property
    def field_types(self) -> dict[str, Type]:
        return dict(self.fields)

    def field_index(self, name: str) -> int:
        for index, (field, _type) in enumerate(self.fields):
            if field == name:
                return index
        raise KeyError(name)

    def leaf_paths(self) -> tuple[str, ...]:
        return tuple(field for field, _type in self.fields)

    def member_span(self, path: str) -> tuple[int, int]:
        """(first slot, slot count) of one whole nested member ``r.tl``.

        The flattened table keeps a member's leaves consecutive in declaration
        order, so a whole nested value is one run of slots and every backend
        copies it without a second layout.
        """
        prefix = path + "."
        indexes = [index for index, (field, _type) in enumerate(self.fields)
                   if field.startswith(prefix)]
        if not indexes:  # pragma: no cover - callers check the member table
            raise KeyError(path)
        return indexes[0], len(indexes)


TypeRef = Type | ArrayType | StructType | BytesType


@dataclass(frozen=True)
class Pos:
    """1-based source position, matching compiler diagnostics."""

    line: int
    column: int


@dataclass(frozen=True)
class Binding:
    """One declared variable, parameter, array or loop index.

    Value equality (including the deterministic ``id``) makes two lowerings of
    the same source compare equal; ``is`` still distinguishes live bindings and
    shadowed declarations always differ in ``id``/``scope_id``/``pos``.
    """

    id: int
    name: str
    type: TypeRef
    scope_id: int
    kind: str  # "param" | "local" | "array" | "index" | "bytes"
    pos: Pos


class Target(Enum):
    KERNEL = "kernel"
    LINUX = "linux"
    RING3 = "user"


@dataclass(frozen=True)
class Privilege:
    """Target privileges and ABI facts the IR is allowed to assume."""

    target: Target
    ring: str
    abi: str
    io: tuple[str, ...]
    report_budget: int | None = None
    text_byte_limit: int | None = None


@dataclass(frozen=True)
class Budget:
    """Conservative work/output metadata plus the canonical hard limits.

    Includes expanded function calls, the larger of exclusive branches,
    and every bounded evaluation of a loop guard.
    """

    estimated_output_bytes: int
    estimated_steps: int
    # None on the Linux target, which lifts the 16384-byte static output cap.
    max_output_bytes: int | None
    max_runtime_steps: int
    max_function_steps: int


# --------------------------------------------------------------------------
# Expression nodes
# --------------------------------------------------------------------------

class UnaryOp(Enum):
    NEG = "neg"
    POS = "pos"
    INVERT = "invert"


class BinaryOp(Enum):
    ADD = "+"
    SUB = "-"
    MUL = "*"
    DIV = "/"
    MOD = "%"
    AND = "&"
    OR = "|"
    XOR = "^"
    SHL = "<<"
    SHR = ">>"


class CompareOp(Enum):
    EQ = "=="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="


class BoolOpKind(Enum):
    AND = "and"
    OR = "or"


class OverflowRule(Enum):
    NONE = "none"
    UNSIGNED_WRAP = "wrap_mod_2**width"
    SIGNED_TWOS_COMPLEMENT = "wrap_twos_complement_2**width"
    SIGNED_MIN_DIV = "int_min_div_-1_is_int_min"
    SIGNED_MIN_MOD = "int_min_mod_-1_is_0"
    BITWISE_NOT = "bitwise_not_mod_2**width"


class FaultRule(Enum):
    NONE = "none"
    DIVIDE_BY_ZERO = "fault_on_zero_divisor"
    ARRAY_BOUNDS = "fault_on_index_out_of_range"


class BoundsRule(Enum):
    NONE = "none"
    STATIC_IN_RANGE = "proven_by_literal"
    RUNTIME_CHECKED = "checked_before_access"


class ShiftRule(Enum):
    NONE = "none"
    OVERSHIFT_ZERO = "shift>=width_yields_zero"


class ConversionRule(Enum):
    IDENTITY = "same_type"
    ZERO_EXTEND = "zero_extend"
    SIGN_EXTEND = "sign_extend"
    TRUNCATE = "truncate_low_bits"
    BIT_REINTERPRET = "reinterpret_unsigned_bits_as_signed"
    UNSIGNED_WRAP = "wrap_two_complement_to_unsigned"


@dataclass(frozen=True)
class ExprIR:
    """Common expression metadata: the value's type and its source position.

    ``type`` is a scalar ``Type`` for every arithmetic value. One expression
    shape denotes a *whole struct value* instead, and then ``type`` is the
    declared ``StructType``: a struct variable, one struct array element, a
    whole nested member such as ``r.tl`` and a struct-returning call. Those
    shapes name an addressable block of slots rather than a scalar in RAX, and
    only the positions the language gives a struct value (a copy source or
    target, a struct parameter, `<return>` and struct equality) accept them.
    """

    type: Type | StructType
    pos: Pos

    def children(self) -> tuple["ExprIR", ...]:
        return ()

    @property
    def struct_type(self) -> StructType | None:
        """The declared struct this expression denotes, or None for a scalar."""
        return self.type if isinstance(self.type, StructType) else None


@dataclass(frozen=True)
class LiteralIR(ExprIR):
    value: int


@dataclass(frozen=True)
class VarIR(ExprIR):
    binding: Binding

    def children(self) -> tuple[ExprIR, ...]:
        return ()


@dataclass(frozen=True)
class ArrayLoadIR(ExprIR):
    array: Binding
    index: "ExprIR"
    bounds: BoundsRule
    fault: FaultRule

    def children(self) -> tuple[ExprIR, ...]:
        return (self.index,)


@dataclass(frozen=True)
class FieldIR(ExprIR):
    """One struct field read: ``binding.field`` stored in slot ``index``."""

    binding: Binding
    field: str
    index: int

    def children(self) -> tuple[ExprIR, ...]:
        return ()


@dataclass(frozen=True)
class ArrayFieldIR(ExprIR):
    """One field of one struct array element: ``p[i].x``."""

    array: Binding
    index: "ExprIR"
    field: str
    field_index: int
    bounds: BoundsRule
    fault: FaultRule

    def children(self) -> tuple[ExprIR, ...]:
        return (self.index,)


@dataclass(frozen=True)
class CallIR(ExprIR):
    name: str
    args: tuple["ExprIR", ...]
    argument_types: tuple[Type | StructType, ...]

    def children(self) -> tuple[ExprIR, ...]:
        return self.args


@dataclass(frozen=True)
class ConvertIR(ExprIR):
    argument: "ExprIR"
    source_type: Type
    rule: ConversionRule

    def children(self) -> tuple[ExprIR, ...]:
        return (self.argument,)


@dataclass(frozen=True)
class UnaryIR(ExprIR):
    op: UnaryOp
    operand: "ExprIR"
    overflow: OverflowRule

    def children(self) -> tuple[ExprIR, ...]:
        return (self.operand,)


@dataclass(frozen=True)
class BinaryIR(ExprIR):
    op: BinaryOp
    left: "ExprIR"
    right: "ExprIR"
    overflow: OverflowRule = OverflowRule.NONE
    fault: FaultRule = FaultRule.NONE
    shift: ShiftRule = ShiftRule.NONE

    def children(self) -> tuple[ExprIR, ...]:
        return (self.left, self.right)


@dataclass(frozen=True)
class CompareIR(ExprIR):
    op: CompareOp
    left: "ExprIR"
    right: "ExprIR"
    operand_type: Type

    def children(self) -> tuple[ExprIR, ...]:
        return (self.left, self.right)


@dataclass(frozen=True)
class BoolOpIR(ExprIR):
    op: BoolOpKind
    operands: tuple["ExprIR", ...]
    short_circuit: bool = True

    def children(self) -> tuple[ExprIR, ...]:
        return self.operands


@dataclass(frozen=True)
class NotIR(ExprIR):
    operand: "ExprIR"

    def children(self) -> tuple[ExprIR, ...]:
        return (self.operand,)


# --------------------------------------------------------------------------
# Statement nodes
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class StmtIR:
    """Common statement metadata.

    ``scope`` is the enclosing block-id chain (outermost first) at the point of
    the statement, so a test can prove every referenced binding is an ancestor
    declaration. ``weight`` is the static expansion multiplier used by the
    canonical work budget (loop nesting).
    """

    pos: Pos
    scope: tuple[int, ...]
    weight: int


@dataclass(frozen=True)
class PrintTextIR(StmtIR):
    text: str
    payload: bytes
    newline: bool = True
    stderr: bool = False


@dataclass(frozen=True)
class PrintValueIR(StmtIR):
    value: ExprIR
    signed_output: bool
    newline: bool = True
    stderr: bool = False


@dataclass(frozen=True)
class PrintBytesIR(StmtIR):
    """``<print value="s" length="n"/>``: raw bytes from a Linux bytes buffer.

    ``length`` is a u32/u64 value (or literal) equal to how many leading bytes
    to write; a count above the buffer's capacity faults with the same exit 66
    ``HTMLK_ARRAY_BOUNDS`` contract as an out-of-range array index. Like every
    other <print>, the default appends a trailing LF; newline="false" omits it.
    "stderr" selects stream="stderr" (Linux only): buffered stdout is flushed
    before the bytes reach file descriptor 2.
    ``offset`` (optional) is the u32/u64 start byte of the slice
    ``buf[offset .. offset+length)``; when it is None the slice starts at byte
    0. An out-of-range offset faults exactly like an out-of-range length.
    """

    buffer: Binding
    length: ExprIR
    bounds: BoundsRule
    fault: FaultRule
    newline: bool = True
    stderr: bool = False
    offset: ExprIR | None = None


@dataclass(frozen=True)
class LetIR(StmtIR):
    binding: Binding
    value: ExprIR


@dataclass(frozen=True)
class InputIR(StmtIR):
    """``<input name="n" type="u64" [arg="k"] [ok="flag"]/>``: one Linux token.

    ``source`` is "stdin" (no ``arg``) or "arg" (the 1-based argv index in
    ``arg``). The binding holds the canonical 64-bit value of its type. When
    ``ok`` names a declared bool variable, a failed read does not exit 67 or
    write stderr: it stores 0 (false) in the binding, sets ``ok`` false and
    continues. Without ``ok`` every input failure is the same stderr marker
    and exit status 67 on both C and the direct x86-64 backend.
    """

    binding: Binding
    source: str
    arg: int | None
    ok: Binding | None = None


@dataclass(frozen=True)
class ReadIR(StmtIR):
    """``<read into="buf" count="n" mode="line|word|bytes" eof="done"/>``.

    Linux only. Reads one line (trailing LF or CRLF stripped), one ASCII
    whitespace-separated word, or up to ``want`` raw bytes of stdin into the
    pre-declared bytes buffer ``buffer``, then writes the number of stored
    bytes into the u64 variable ``count``. When ``eof`` names a bool variable,
    an EOF before any content byte sets it true with count 0; without it that
    EOF is the exit-67 ``HTMLK_INPUT_ERROR: EOF`` failure shared with <input>.
    Input that does not fit the buffer's capacity is always exit 67 with
    ``HTMLK_INPUT_ERROR: OUT_OF_RANGE``, except for mode="line" with a
    ``truncated`` bool binding: the buffer is filled to capacity, the flag is
    set true and the rest of the line is discarded through its LF/CRLF/EOF.

    mode="bytes" stores every raw stdin byte unchanged (0x00, LF, CR and
    0x80..0xFF included) up to ``want`` bytes; without ``want`` the limit is
    the buffer capacity. want=0 reads no byte and reports count=0, eof=false;
    want greater than the runtime capacity exits 67 with OUT_OF_RANGE before
    consuming stdin; a partial read before EOF returns count<want, eof=false
    and the next read starts at EOF. The bytes at count..capacity are left
    untouched.

    ``<read into="buf" count="n" arg="k"/>`` instead copies the raw bytes of
    argv[k] (the 1-based literal ``arg``, ``mode`` is None) into ``buffer`` and
    stores its byte count in ``count``. A missing argv[k] exits 67 with
    ``HTMLK_INPUT_ERROR: MISSING_ARG`` and argv[k] longer than the capacity
    exits 67 with ``HTMLK_INPUT_ERROR: OUT_OF_RANGE``.
    """

    buffer: Binding
    count: Binding
    mode: str | None
    eof: Binding | None
    want: Binding | None = None
    truncated: Binding | None = None
    arg: int | None = None


@dataclass(frozen=True)
class SetIR(StmtIR):
    binding: Binding
    value: ExprIR


@dataclass(frozen=True)
class ArrayDeclIR(StmtIR):
    """An array or bytes declaration; ``initial`` holds literal bytes (bytes only).

    ``count`` is the pre-declared u64 binding that a bytes text literal's
    optional count="n" attribute receives: the encoded UTF-8 byte length of
    ``initial``. It is None when count= was not written.
    """

    binding: Binding
    initial: bytes = b""
    count: Binding | None = None


@dataclass(frozen=True)
class StructDeclIR(StmtIR):
    """A zero-initialised struct local; it has no initialiser expression."""

    binding: Binding


@dataclass(frozen=True)
class SetFieldIR(StmtIR):
    """``<set name="p.x" .../>``: write one checked field of one struct."""

    binding: Binding
    field: str
    index: int
    value: ExprIR


@dataclass(frozen=True)
class ArraySetFieldIR(StmtIR):
    """``<set name="p[i].x" .../>``: write one field of one struct array element."""

    array: Binding
    index: ExprIR
    field: str
    field_index: int
    value: ExprIR
    bounds: BoundsRule
    fault: FaultRule


@dataclass(frozen=True)
class StoreIR(StmtIR):
    array: Binding
    index: ExprIR
    value: ExprIR
    bounds: BoundsRule
    fault: FaultRule


@dataclass(frozen=True)
class IfIR(StmtIR):
    test: ExprIR
    body: tuple[StmtIR, ...]
    alternative: tuple[StmtIR, ...]


@dataclass(frozen=True)
class RepeatIR(StmtIR):
    count: int
    body: tuple[StmtIR, ...]
    index: Binding | None
    source_form: str  # "repeat" or "for"
    first: int | None = None  # inclusive first value of a <for> index


@dataclass(frozen=True)
class WhileIR(StmtIR):
    # None means an unbounded Linux <while test="..."> with no max= attribute.
    max_iterations: int | None
    test: ExprIR
    body: tuple[StmtIR, ...]


@dataclass(frozen=True)
class BreakIR(StmtIR):
    pass


@dataclass(frozen=True)
class ContinueIR(StmtIR):
    pass


@dataclass(frozen=True)
class ReturnIR(StmtIR):
    value: ExprIR | None


@dataclass(frozen=True)
class CallStmtIR(StmtIR):
    """<call value="f(...)"/>: run one call and discard any scalar result."""

    value: ExprIR


@dataclass(frozen=True)
class HaltIR(StmtIR):
    code: int | None
    #: Linux runtime exit expression (u64; status = v & 0xFF), or None for the
    #: legacy literal/no-code forms.
    code_expr: ExprIR | None = None


@dataclass(frozen=True)
class FunctionIR:
    name: str
    params: tuple[Binding, ...]
    return_type: Type | StructType
    body: tuple[StmtIR, ...]
    pos: Pos
    estimated_steps: int
    recursive: bool = False
    max_depth: int = 0
    frame_size: int = 0


@dataclass(frozen=True)
class ProgramIR:
    target: Target
    root_form: str
    entry: tuple[StmtIR, ...]
    functions: tuple[FunctionIR, ...]
    privilege: Privilege
    budget: Budget
    source_sha256: str
    structs: tuple[StructType, ...] = ()

    def function(self, name: str) -> FunctionIR:
        for function in self.functions:
            if function.name == name:
                return function
        raise KeyError(name)

    def statements(self) -> Iterator[StmtIR]:
        yield from _walk_stmts(self.entry)
        for function in self.functions:
            yield from _walk_stmts(function.body)

    def expressions(self) -> Iterator[ExprIR]:
        def walk_expr(expr: ExprIR) -> Iterator[ExprIR]:
            yield expr
            for child in expr.children():
                yield from walk_expr(child)

        for node in self.statements():
            if isinstance(node, PrintValueIR):
                yield from walk_expr(node.value)
            elif isinstance(node, PrintBytesIR):
                if node.offset is not None:
                    yield from walk_expr(node.offset)
                yield from walk_expr(node.length)
            elif isinstance(node, (LetIR, SetIR, ReturnIR, CallStmtIR)):
                if node.value is not None:
                    yield from walk_expr(node.value)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    yield from walk_expr(node.code_expr)
            elif isinstance(node, SetFieldIR):
                yield from walk_expr(node.value)
            elif isinstance(node, ArraySetFieldIR):
                yield from walk_expr(node.index)
                yield from walk_expr(node.value)
            elif isinstance(node, StoreIR):
                yield from walk_expr(node.index)
                yield from walk_expr(node.value)
            elif isinstance(node, IfIR):
                yield from walk_expr(node.test)
            elif isinstance(node, WhileIR):
                yield from walk_expr(node.test)

    def bindings(self) -> Iterator[Binding]:
        """Declarations only (references are reachable from statements/exprs)."""
        for node in self.statements():
            if isinstance(node, (LetIR, InputIR, ArrayDeclIR, StructDeclIR)):
                yield node.binding
            elif isinstance(node, RepeatIR) and node.index is not None:
                yield node.index
        for function in self.functions:
            yield from function.params


PRIVILEGES = {
    Target.KERNEL: Privilege(
        Target.KERNEL,
        ring="ring0",
        abi="kernel_main(void)",
        io=("outb to COM1 0x3f8", "outb to QEMU debugcon 0xe9",
            "optional mapped RGB framebuffer"),
    ),
    Target.LINUX: Privilege(
        Target.LINUX,
        ring="host-user",
        abi="int main(void)",
        io=("stdout bytes",),
    ),
    Target.RING3: Privilege(
        Target.RING3,
        ring="ring3",
        abi="int 0x80 register ABI (id, arg)",
        io=("bounded numeric report syscall", "bounded text report syscall",
            "exit status syscall"),
        report_budget=None,
        text_byte_limit=95,
    ),
}

PRIVILEGES_BY_NAME = {t.value: p for t, p in PRIVILEGES.items()}


def _pos(node: Node) -> Pos:
    return Pos(node.line, node.col + 1)


def _wrap(type_: Type, value: int) -> int:
    """Wrap a mathematical integer into the type's value range."""
    bits = type_.width
    value %= 1 << bits
    if type_.signed and value >= 1 << (bits - 1):
        value -= 1 << bits
    return value


def _truncating_divmod(a: int, b: int) -> tuple[int, int]:
    """C-style division: quotient truncates toward zero, remainder follows a."""
    quotient = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        quotient = -quotient
    return quotient, a - quotient * b


def conversion_rule(source: Type, target: Type) -> ConversionRule:
    if source is target:
        return ConversionRule.IDENTITY
    if source.integer and target.integer:
        if source.width == target.width:
            return (ConversionRule.BIT_REINTERPRET if target.signed
                    else ConversionRule.UNSIGNED_WRAP)
        if source.width < target.width:
            return ConversionRule.SIGN_EXTEND if source.signed else ConversionRule.ZERO_EXTEND
        return ConversionRule.TRUNCATE
    raise ValueError(f"no integer conversion {source} -> {target}")


def _check_set_path(node: Node, fields: dict, struct_name: str, path: str,
                    base: str) -> None:
    """Reject a ``<set>`` member path the flattened table cannot store.

    A path that walks through an integer field has no slots to write; the
    message agrees with the generated-C path. A whole nested member is a legal
    copy target and is resolved before this check runs.
    """
    current = ""
    parts = path.split(".")
    for depth, part in enumerate(parts):
        current = part if not current else f"{current}.{part}"
        if current in fields:
            if depth != len(parts) - 1:
                fail(node, leaf_not_struct_error(struct_name, current,
                                                 fields[current].value, base))
            return
        if _nested_member(fields, current):
            if depth != len(parts) - 1:
                continue
            return
        return


def _nested_member(paths, path: str) -> bool:
    """True when ``path`` names an intermediate struct member, not a field.

    The IR carries one flattened slot table, so an intermediate member such as
    ``p.inner`` appears only as the prefix of its leaves (``inner.x``). Reading
    or writing it as a whole value is exactly the aggregate this IR refuses.
    """
    prefix = path + "."
    return any(name.startswith(prefix) for name in paths)


def _simple_index_ast(item: ast.AST) -> bool:
    """An index AST that builds to a plain variable or literal, never re-read."""
    return isinstance(item, ast.Name) or (
        isinstance(item, ast.Constant) and type(item.value) is int)


def _walk_stmts(nodes: tuple[StmtIR, ...]) -> Iterator[StmtIR]:
    for node in nodes:
        yield node
        if isinstance(node, IfIR):
            yield from _walk_stmts(node.body)
            yield from _walk_stmts(node.alternative)
        elif isinstance(node, (RepeatIR, WhileIR)):
            yield from _walk_stmts(node.body)


class _ExpressionLowering:
    """Expression typing and ExprIR building, mixed into ``ir._Lowerer``."""

    # -- expressions ----------------------------------------------------
    def _lower_expr(self, source: str, node: Node, *, boolean: bool = False,
                    expected: str | Type | None = None,
                    byte_store: bool = False, statement_call: bool = False,
                    halt_code: bool = False) -> ExprIR:
        tree = parse_expression_ast(node, source, statement_call=statement_call,
                                    byte_store=byte_store, halt_code=halt_code)
        expected_type = expected if isinstance(expected, Type) else (
            Type(expected) if expected is not None else None)
        if (expected_type is not None and expected_type is not Type.BOOL
                and (not expected_type.integer
                     or expected_type.value not in INTEGER_TYPE_SET)):
            fail(node, f"unsupported expression type {expected!r}")
        root_kind = self._kind(tree.body, node, allow_void=statement_call)
        if boolean:
            if root_kind not in CONDITIONS:
                fail(node, "expected boolean expression, got number")
        elif expected_type is Type.BOOL:
            if root_kind not in CONDITIONS:
                fail(node, NUMBER_NOT_BOOL)
        elif root_kind == "boolean":
            fail(node, "expected number expression, got boolean")
        elif root_kind == BOOL_TYPE:
            fail(node, BOOL_NOT_NUMBER)
        elif (expected_type is not None and root_kind not in LITERAL_KINDS
              and Type(root_kind) is not expected_type):
            fail(node, f"expected {expected_type.value} expression but got "
                       f"{root_kind}; use explicit {expected_type.value}(...) conversion")
        if boolean or expected_type is Type.BOOL:
            expr = self._bool_expr_root(tree.body, node)
        else:
            with self._sequenced(tree.body):
                expr = self._build(tree.body, node, preferred=expected_type,
                                   allow_void=statement_call)
        if boolean and expr.type is not Type.BOOL:
            fail(node, "expected boolean expression, got number")
        return expr

    def _resolve_literal(self, kind: str, preferred: Type | None) -> Type:
        if kind == "literal":
            return preferred or Type.U64
        return preferred or Type.I64

    def _field_info(self, item: ast.Attribute, node: Node,
                    *, allow_member: bool = False
                    ) -> tuple[Binding, str, TypeRef, int, ExprIR | None, StructType | None]:
        """Resolve ``name.field``, ``name.inner.field`` or ``name[index].field``.

        Returns (binding, dotted member path, field type, slot, index
        expression or None, struct type). One dotted path is walked through the
        declared member table, so a nested field is one flattened slot exactly
        like a flat one; the index is built here so a struct array element
        field obeys the canonical index rule and static bounds check.

        With ``allow_member`` the last component may be a whole nested member
        such as ``r.tl``: it is then one ``StructType`` value at its first slot,
        the same block the generated C gathers or scatters slot by slot. Without
        it a whole member is refused exactly as the C path refuses to use one as
        a number.
        """
        parts: list[str] = []
        head: ast.AST = item
        while isinstance(head, ast.Attribute):
            parts.append(head.attr)
            head = head.value
        parts.reverse()
        if isinstance(head, ast.Name):
            base, index_ast = head.id, None
        elif isinstance(head, ast.Subscript):
            subscript = head
            if not isinstance(subscript.value, ast.Name):
                fail(node, "only a declared array can be indexed")
            base, index_ast = subscript.value.id, subscript.slice
        else:
            fail(node, FIELD_ACCESS_ERROR)
        binding = self._lookup(base)
        if binding is None:
            fail(node, f"undefined variable {base!r}")
        index: ExprIR | None = None
        struct_type: StructType | None = None
        if index_ast is not None:
            if not isinstance(binding.type, ArrayType):
                fail(node, f"variable {base!r} is not an array; only an array "
                           f"element takes an index")
            element = binding.type.element
            if not isinstance(element, StructType):
                fail(node, f"array {base!r} holds {element.value} elements and no "
                           f"struct fields; read {base}[index]")
            struct_type = element
            index = self._build_index(index_ast, node, binding.type.length)
        elif isinstance(binding.type, StructType):
            struct_type = binding.type
        if struct_type is None:
            fail(node, f"variable {base!r} is not a struct; field access needs "
                       f'<let name="{base}" type="StructName"/>')
        depth_limit = (MAX_LINUX_STRUCT_DEPTH if self.target is Target.LINUX
                       else MAX_STRUCT_DEPTH)
        if len(parts) > depth_limit:
            fail(node, f"{base}.{'.'.join(parts)} nests deeper than "
                       f"{depth_limit} struct levels")
        shown = base if index is None else f"{base}[index]"
        fields = struct_type.field_types
        path = ""
        for depth, part in enumerate(parts):
            path = part if not path else f"{path}.{part}"
            if path in fields:
                if depth != len(parts) - 1:
                    fail(node, leaf_not_struct_error(struct_type.name, path,
                                                     fields[path].value, shown))
                break
            if _nested_member(fields, path):
                # An intermediate struct member: descend while components
                # remain, and stop here when the member itself is the value.
                if depth != len(parts) - 1:
                    continue
                member = self._member_struct(struct_type, path)
                if not allow_member:
                    fail(node, struct_value_as_number(member.name))
                return (binding, path, member, struct_type.member_span(path)[0],
                        index, struct_type)
            fail(node, struct_path_error(struct_type, path))
        return (binding, path, fields[path],
                struct_type.field_index(path), index, struct_type)

    def _checked_index_ir(self, index: ExprIR, node: Node, length: int | None,
                           *, label: str = "array") -> ExprIR:
        """Apply the one documented index rule and static bounds check."""
        if index.type not in (Type.U32, Type.U64, Type.I32, Type.I64):
            fail(node, BYTES_INDEX_TYPE_ERROR if label == "bytes" else ARRAY_INDEX_TYPE_ERROR)
        constant = self._constant(index)
        if constant is not None and length is not None and not 0 <= constant < length:
            if label == "bytes":
                fail(node, bytes_index_out_of_bounds(constant, length))
            fail(node, f"array index {constant} out of bounds for length {length} "
                           f"(valid indexes are 0..{length - 1})")
        return index

    def _build_index(self, item: ast.AST, node: Node, length: int,
                     *, label: str = "array") -> ExprIR:
        """Build one array index expression (from `p[i].x`) under that rule."""
        return self._checked_index_ir(self._build(item, node), node, length, label=label)

    def _lower_index_source(self, source: str, node: Node, length: int) -> ExprIR:
        """Build one array index written as text (`<set name="p[i].x">`)."""
        return self._checked_index_ir(self._lower_expr(source, node), node, length)

    def _bounds_rule(self, index: ExprIR, length: int | None) -> BoundsRule:
        if length is None:
            return BoundsRule.RUNTIME_CHECKED
        return (BoundsRule.STATIC_IN_RANGE if self._constant(index) is not None
                else BoundsRule.RUNTIME_CHECKED)

    def _comparison_struct_name(self, item: ast.AST, node: Node) -> str | None:
        """The declared struct type of one comparison operand, if it is one whole.

        Every shape the generated-C path compares answers here: a struct
        variable, a whole nested member, one struct array element and a call
        that returns the struct. The reader that turns a shape into per-slot
        expressions is ``_struct_operand``; this one only classifies.
        """
        self._probe_depth += 1
        try:
            return self._comparison_struct_name_inner(item, node)
        finally:
            self._probe_depth -= 1

    def _comparison_struct_name_inner(self, item: ast.AST, node: Node) -> str | None:
        if isinstance(item, ast.Name):
            binding = self._lookup(item.id)
            if binding is not None and isinstance(binding.type, StructType):
                return binding.type.name
            return None
        if isinstance(item, ast.Subscript):
            if not isinstance(item.value, ast.Name):
                return None
            binding = self._lookup(item.value.id)
            if (binding is not None and isinstance(binding.type, ArrayType)
                    and isinstance(binding.type.element, StructType)):
                return binding.type.element.name
            return None
        if isinstance(item, ast.Attribute):
            field_type = self._field_info(item, node, allow_member=True)[2]
            return field_type.name if isinstance(field_type, StructType) else None
        if isinstance(item, ast.Call):
            name = item.func.id if isinstance(item.func, ast.Name) else None
            definition = self.functions.get(name) if name is not None else None
            if definition is None or item.keywords:
                return None
            return struct_details(definition.return_type)
        return None

    def _comparison_kind(self, item: ast.AST, node: Node) -> str:
        """One comparison operand as a symbolic kind, struct or scalar."""
        struct_name = self._comparison_struct_name(item, node)
        return struct_code(struct_name) if struct_name else self._kind(item, node)

    def _struct_operand(self, item: ast.AST, node: Node, required: str):
        """One struct-equality operand as a slot reader (field, slot, type) -> IR.

        The reader is built once, so a struct variable contributes one binding
        and every slot of the comparison reads that same binding. A struct array
        element keeps its one checked index and a whole nested member reads the
        run of slots under that member; a struct-returning call is bound to one
        hidden local first so the call still runs exactly once.
        """
        pos = _pos(node)
        if isinstance(item, ast.Name):
            binding = self._lookup(item.id)
            if binding is None:
                fail(node, f"undefined variable {item.id!r}")
            if (not isinstance(binding.type, StructType)
                    or binding.type.name != required):
                fail(node, f"variable {item.id!r} is not a {required} value")
            return lambda field, slot, type_: FieldIR(type_, pos, binding,
                                                      field, slot)
        if isinstance(item, ast.Attribute):
            binding, path, type_ref, first, index, _struct = self._field_info(
                item, node, allow_member=True)
            if not isinstance(type_ref, StructType) or type_ref.name != required:
                fail(node, f"that member is not a whole {required} value")
            if index is None:
                return lambda field, slot, type_: FieldIR(
                    type_, pos, binding, f"{path}.{field}", first + slot)
            bounds = self._bounds_rule(index, binding.type.length)
            # One index evaluation feeds every slot comparison (Bug C).
            index = self._materialize(node, index)
            return lambda field, slot, type_: ArrayFieldIR(
                type_, pos, binding, index, f"{path}.{field}", first + slot,
                bounds, FaultRule.ARRAY_BOUNDS)
        if isinstance(item, ast.Subscript):
            binding, index, element = self._struct_element(item, node, required)
            if not isinstance(element, StructType) or element.name != required:
                fail(node, f"that array element is not a whole {required} value")
            bounds = self._bounds_rule(index, binding.type.length)
            # One index evaluation feeds every slot comparison (Bug C).
            index = self._materialize(node, index)
            return lambda field, slot, type_: ArrayFieldIR(
                type_, pos, binding, index, field, slot, bounds,
                FaultRule.ARRAY_BOUNDS)
        if isinstance(item, ast.Call):
            actual = self._kind(item, node)
            if struct_details(actual) != required:
                fail(node, f"that call returns {described_kind(actual)}, not a "
                           f"whole {required} value")
            value = self._struct_temp(node, self._call_ir(item, node))
            binding = value.binding
            return lambda field, slot, type_: FieldIR(type_, pos, binding,
                                                      field, slot)
        # Validate any other shape first, so a wrong argument count or an
        # undefined function is still reported as that, not as this message.
        self._kind(item, node)
        fail(node, f"struct equality compares two {required} values")

    def _struct_equality(self, item: ast.Compare, node: Node, struct_name: str,
                         equal: bool) -> ExprIR:
        """Lower one == / != between two struct variables, slot by slot.

        A value struct *is* its flattened slot table, so equality is exactly the
        conjunction of the per-slot comparisons (and != is their disjunction).
        No new IR node and no aggregate channel: the direct machine-code
        backends and the browser already compare integers, so they compare
        structs with no change of their own.
        """
        left = self._struct_operand(item.left, node, struct_name)
        right = self._struct_operand(item.comparators[0], node, struct_name)
        pos = _pos(node)
        op = CompareOp.EQ if equal else CompareOp.NE
        # A bool slot is canonical 0/1, so it compares like a bool-vs-bool
        # comparison above: as one 64-bit unsigned slot.  Type.BOOL has no
        # integer width, which the direct backends read from operand_type.
        slots = tuple(CompareIR(Type.BOOL, pos, op,
                                left(field, slot, type_),
                                right(field, slot, type_),
                                Type.U64 if type_ is Type.BOOL else type_)
                      for slot, (field, type_) in
                      enumerate(self.structs[struct_name].fields))
        if len(slots) == 1:
            return slots[0]
        return BoolOpIR(Type.BOOL, pos,
                        BoolOpKind.AND if equal else BoolOpKind.OR, slots, True)

    def _kind(self, item: ast.AST, node: Node, *, allow_void: bool = False) -> str:
        """Type-or-literal classification, mirroring the canonical checker.

        May build an index to inspect it, so it runs as a probe: hidden temporaries
        there are throwaway placeholders with no statement, binding or call count.
        """
        self._probe_depth += 1
        try:
            return self._kind_inner(item, node, allow_void=allow_void)
        finally:
            self._probe_depth -= 1

    def _kind_inner(self, item: ast.AST, node: Node, *, allow_void: bool = False) -> str:
        if isinstance(item, ast.Attribute):
            type_ref = self._field_info(item, node, allow_member=True)[2]
            return (type_ref.value if isinstance(type_ref, Type)
                    else struct_code(type_ref.name))
        if isinstance(item, ast.Subscript):
            if not isinstance(item.value, ast.Name):
                fail(node, "only a declared array can be indexed")
            binding = self._lookup(item.value.id)
            if binding is None:
                fail(node, f"undefined array {item.value.id!r}; declare <array> first")
            if not isinstance(binding.type, (ArrayType, BytesType)):
                fail(node, NOT_AN_ARRAY_READ.format(name=item.value.id))
            index_kind = self._kind(item.slice, node)
            if isinstance(binding.type, BytesType):
                if index_kind not in ("u32", "u64", "i32", "i64", "literal", "negative_literal"):
                    fail(node, BYTES_INDEX_TYPE_ERROR)
                # One byte read is an unsigned 0..255 value, typed u64.
                return "u64"
            if index_kind not in ("u32", "u64", "i32", "i64", "literal", "negative_literal"):
                fail(node, ARRAY_INDEX_TYPE_ERROR)
            element = binding.type.element
            # A whole element of a struct array is one struct value, the same
            # shape a struct variable has; only a struct context accepts it.
            return (element.value if isinstance(element, Type)
                    else struct_code(element.name))
        if isinstance(item, ast.Constant) and type(item.value) is int:
            if not 0 <= item.value <= UINT64_MAX:
                fail(node, "integer literal outside u64 range")
            return "literal"
        if isinstance(item, ast.Name):
            if item.id in BOOL_LITERALS:
                return BOOL_TYPE
            binding = self._lookup(item.id)
            if binding is None:
                fail(node, f"undefined variable {item.id!r}")
            if isinstance(binding.type, ArrayType):
                fail(node, f"array {item.id!r} requires an indexed element; "
                           f"use {item.id}[index]")
            if isinstance(binding.type, BytesType):
                fail(node, bytes_used_as_number(item.id))
            # A struct name is a whole struct value here; a context that needs
            # a number refuses it in ``_build`` with the C path's own words.
            if isinstance(binding.type, StructType):
                return struct_code(binding.type.name)
            return binding.type.value
        if isinstance(item, ast.Call):
            if not isinstance(item.func, ast.Name) or item.keywords:
                fail(node, "unsupported function call; expected a plain name "
                           "and positional integer arguments")
            name = item.func.id
            if name in INTEGER_TYPE_SET:
                if allow_void:
                    fail(node, CALL_STATEMENT_ERROR)
                if len(item.args) != 1:
                    fail(node, f"{name}(...) conversion expects exactly 1 argument")
                if self._kind(item.args[0], node) in CONDITIONS:
                    fail(node, f"{name}(...) conversion requires an integer; a "
                               f"bool is a condition, not a number, so act on it "
                               f'with <if test="flag"> instead')
                inner = struct_details(self._kind(item.args[0], node))
                if inner is not None:
                    fail(node, f"{name}(...) conversion requires an integer; a whole "
                               f"struct {inner} value is not a number, so read "
                               f"one field (p.field)")
                return name
            definition = self.functions.get(name)
            if definition is None:
                fail(node, f"undefined function {name!r}")
            if definition.return_type == VOID_TYPE and not allow_void:
                fail(node, VOID_VALUE_ERROR.format(name=name))
            if allow_void and struct_details(definition.return_type) is not None:
                fail(node, STRUCT_CALL_STATEMENT_ERROR)
            if len(item.args) != len(definition.params):
                fail(node, f"function {name!r} expects {len(definition.params)} "
                           f"arguments; got {len(item.args)}")
            for argument, param in zip(item.args, definition.params):
                required = definition.param_types.get(param, "u64")
                if required == BYTES_REF:
                    self._bytes_argument(argument, node, name, param)
                    continue
                if array_is_ref(required):
                    self._array_ref_argument(argument, node, name, param, required)
                    continue
                if isinstance(argument, ast.Name):
                    existing = self._lookup(argument.id)
                    if existing is not None and isinstance(existing.type, BytesType):
                        fail(node, f"function {name!r} parameter {param!r} requires "
                                   f"{required}; pass a {required} value, not bytes "
                                   f"buffer {argument.id!r}")
                struct_name = struct_details(required)
                if struct_name is not None:
                    self._check_struct_argument(argument, node, name, param,
                                                struct_name)
                    continue
                actual = self._kind(argument, node)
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
                if actual not in LITERAL_KINDS and actual != required:
                    fail(node, f"function {name!r} parameter {param!r} requires "
                               f"{required}; use explicit {required}(...) conversion")
            return definition.return_type
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.USub):
            inner = self._kind(item.operand, node)
            if inner == "literal":
                return "negative_literal"
            if inner == "negative_literal":
                # -(-1) is the positive literal +1 (folded at build time).
                return "literal"
            if inner in ("i32", "i64"):
                return inner
            fail(node, "unary minus requires a signed i32/i64 value or literal")
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.UAdd):
            inner = self._kind(item.operand, node)
            if inner in CONDITIONS:
                fail(node, "unary plus requires an integer")
            return inner
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Invert):
            inner = self._kind(item.operand, node)
            if inner not in ("u32", "u64", "literal"):
                fail(node, "bitwise NOT requires an unsigned integer; cast using "
                           "u32(...) or u64(...)")
            return inner
        if isinstance(item, ast.BinOp):
            operator = type(item.op)
            if operator not in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
                                ast.BitAnd, ast.BitOr, ast.BitXor,
                                ast.LShift, ast.RShift):
                fail(node, "unsupported binary operator")
            result = self._require_pair(self._kind(item.left, node),
                                        self._kind(item.right, node), node, "arithmetic")
            if operator in (ast.Div, ast.Mod) and self._explicit_zero(item.right):
                fail(node, "division or remainder by zero literal")
            if operator in (ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift):
                if result in ("i32", "i64", "negative_literal"):
                    fail(node, "bitwise operations require unsigned integers; "
                               "cast using u32(...) or u64(...)")
            return result
        if isinstance(item, ast.Compare) and len(item.ops) == 1:
            left_kind = self._comparison_kind(item.left, node)
            right_kind = self._comparison_kind(item.comparators[0], node)
            if struct_comparison(node, left_kind, right_kind,
                                 comparison_symbol(item.ops[0])):
                return "boolean"
            if left_kind in CONDITIONS and right_kind in CONDITIONS:
                if type(item.ops[0]) not in (ast.Eq, ast.NotEq):
                    fail(node, BOOL_ORDER_ERROR)
                return "boolean"
            self._require_pair(left_kind, right_kind, node, "comparison")
            if type(item.ops[0]) not in (ast.Eq, ast.NotEq, ast.Lt, ast.LtE,
                                         ast.Gt, ast.GtE):
                fail(node, "comparison operator is not supported")
            return "boolean"
        if isinstance(item, ast.BoolOp) and type(item.op) in (ast.And, ast.Or):
            if any(self._kind(value, node) not in CONDITIONS for value in item.values):
                fail(node, "boolean operators require comparisons")
            return "boolean"
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Not):
            if self._kind(item.operand, node) not in CONDITIONS:
                fail(node, "'not' requires a comparison")
            return "boolean"
        fail(node, f"unsupported expression syntax: {type(item).__name__}")

    def _require_pair(self, a: str, b: str, node: Node, operation: str) -> str:
        for operand in (a, b):
            struct_name = struct_details(operand)
            if struct_name is not None:
                fail(node, struct_value_as_number(struct_name))
        if a in CONDITIONS or b in CONDITIONS:
            fail(node, f"{operation} operands must be integers, not boolean")
        if a not in LITERAL_KINDS and b not in LITERAL_KINDS and a != b:
            fail(node, f"cannot mix {a} and {b} without an explicit conversion")
        if a in LITERAL_KINDS and b in LITERAL_KINDS:
            return "negative_literal" if "negative_literal" in (a, b) else "literal"
        return a if a not in LITERAL_KINDS else b

    def _explicit_zero(self, item: ast.AST) -> bool:
        if isinstance(item, ast.Constant) and type(item.value) is int:
            return item.value == 0
        if isinstance(item, ast.UnaryOp) and isinstance(item.op, (ast.UAdd, ast.USub)):
            return self._explicit_zero(item.operand)
        if (isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                and item.func.id in INTEGER_TYPE_SET and len(item.args) == 1
                and not item.keywords):
            return self._explicit_zero(item.args[0])
        return False

    def _build(self, item: ast.AST, node: Node,
               preferred: Type | None = None, allow_void: bool = False) -> ExprIR:
        pos = _pos(node)
        inferred = self._kind(item, node, allow_void=allow_void)
        if struct_details(inferred) is not None:
            # A whole struct value has no scalar form; the positions that accept
            # one build it through ``_struct_value`` and this path is never one.
            fail(node, struct_value_as_number(struct_details(inferred)))
        if (inferred not in (*LITERAL_KINDS, "boolean")
                and preferred is not None and Type(inferred) is not preferred):
            fail(node, f"expected {preferred.value} expression but got {inferred}; "
                       f"use explicit {preferred.value}(...) conversion")

        if isinstance(item, ast.Constant) and type(item.value) is int:
            type_ = self._resolve_literal("literal", preferred)
            limit = (1 << (type_.width - (1 if type_.signed else 0))) - 1
            if item.value > limit:
                fail(node, f"integer literal {item.value} outside {type_.value} "
                           f"range; use an explicit numeric conversion")
            return LiteralIR(type_, pos, item.value)

        if isinstance(item, ast.Attribute):
            binding, field, field_type, slot, index, _struct = self._field_info(item, node)
            assert isinstance(field_type, Type)
            if index is None:
                return FieldIR(field_type, pos, binding, field, slot)
            assert isinstance(binding.type, ArrayType)
            return ArrayFieldIR(field_type, pos, binding, index, field, slot,
                                self._bounds_rule(index, binding.type.length),
                                FaultRule.ARRAY_BOUNDS)

        if isinstance(item, ast.Subscript):
            binding = self._lookup(item.value.id)
            if isinstance(binding.type, BytesType):
                index = self._build(item.slice, node,
                                    preferred=Type.U64 if self._kind(item.slice, node) == "literal"
                                    else None)
                checked = self._checked_index_ir(index, node, binding.type.length,
                                                 label="bytes")
                bounds = self._bounds_rule(checked, binding.type.length)
                return ArrayLoadIR(Type.U64, checked.pos, binding, checked, bounds,
                                   FaultRule.ARRAY_BOUNDS)
            assert binding is not None and isinstance(binding.type, ArrayType)
            index = self._build(item.slice, node,
                                preferred=Type.U64 if self._kind(item.slice, node) == "literal"
                                else None)
            return self._array_load(node, binding, index)

        if isinstance(item, ast.Name):
            if item.id in BOOL_LITERALS:
                return LiteralIR(Type.BOOL, pos, BOOL_LITERALS[item.id])
            binding = self._lookup(item.id)
            assert binding is not None and not isinstance(binding.type, (ArrayType, StructType))
            return VarIR(binding.type, pos, binding)

        if isinstance(item, ast.Call):
            name = item.func.id
            if name in INTEGER_TYPE_SET:
                argument = self._build(item.args[0], node)
                target = Type(name)
                return ConvertIR(target, pos, argument, argument.type,
                                 conversion_rule(argument.type, target))
            return self._call_ir(item, node)

        if isinstance(item, ast.UnaryOp):
            if isinstance(item.op, ast.USub):
                literal = self._negative_literal(item, node, preferred)
                if literal is not None:
                    return literal
                operand = self._build(item.operand, node, preferred=preferred)
                if not operand.type.signed:
                    fail(node, "unary minus requires signed type")
                return UnaryIR(operand.type, pos, UnaryOp.NEG, operand,
                               OverflowRule.SIGNED_TWOS_COMPLEMENT)
            if isinstance(item.op, ast.UAdd):
                type_ = (preferred if inferred in LITERAL_KINDS
                         else Type(inferred))
                operand = self._build(item.operand, node, preferred=type_)
                return UnaryIR(operand.type, pos, UnaryOp.POS, operand,
                               OverflowRule.NONE)
            if isinstance(item.op, ast.Invert):
                type_ = (preferred if inferred in LITERAL_KINDS else Type(inferred))
                if type_ is None:
                    type_ = Type.U64
                if not type_.integer or type_.signed:
                    fail(node, "bitwise NOT requires unsigned u32/u64")
                operand = self._build(item.operand, node, preferred=type_)
                return UnaryIR(type_, pos, UnaryOp.INVERT, operand,
                               OverflowRule.BITWISE_NOT)
            if isinstance(item.op, ast.Not):
                if self._may_create_temp(item.operand):
                    return NotIR(Type.BOOL, pos,
                                 self._bool_expr_root(item.operand, node))
                operand = self._build(item.operand, node)
                return NotIR(Type.BOOL, pos, operand)

        if isinstance(item, ast.BinOp):
            operator = type(item.op)
            result = self._require_pair(self._kind(item.left, node),
                                        self._kind(item.right, node), node, "arithmetic")
            type_ = (preferred if result in LITERAL_KINDS else Type(result))
            if type_ is None:
                type_ = Type.I64 if result == "negative_literal" else Type.U64
            right_temp = self._may_create_temp(item.right)
            left = self._operand(item.left, node, preferred=type_, spill=right_temp)
            right = self._build(item.right, node, preferred=type_)
            op = {ast.Add: BinaryOp.ADD, ast.Sub: BinaryOp.SUB, ast.Mult: BinaryOp.MUL,
                  ast.Div: BinaryOp.DIV, ast.Mod: BinaryOp.MOD,
                  ast.BitAnd: BinaryOp.AND, ast.BitOr: BinaryOp.OR,
                  ast.BitXor: BinaryOp.XOR, ast.LShift: BinaryOp.SHL,
                  ast.RShift: BinaryOp.SHR}[operator]
            overflow = OverflowRule.NONE
            fault = FaultRule.NONE
            shift = ShiftRule.NONE
            if op in (BinaryOp.ADD, BinaryOp.SUB, BinaryOp.MUL):
                overflow = (OverflowRule.SIGNED_TWOS_COMPLEMENT if type_.signed
                            else OverflowRule.UNSIGNED_WRAP)
            elif op in (BinaryOp.DIV, BinaryOp.MOD):
                fault = FaultRule.DIVIDE_BY_ZERO
                if type_.signed:
                    overflow = (OverflowRule.SIGNED_MIN_DIV if op is BinaryOp.DIV
                                else OverflowRule.SIGNED_MIN_MOD)
            elif op in (BinaryOp.SHL, BinaryOp.SHR):
                shift = ShiftRule.OVERSHIFT_ZERO
            return BinaryIR(type_, pos, op, left, right, overflow, fault, shift)

        if isinstance(item, ast.Compare):
            symbol = comparison_symbol(item.ops[0])
            left_kind = self._comparison_kind(item.left, node)
            right_kind = self._comparison_kind(item.comparators[0], node)
            if struct_comparison(node, left_kind, right_kind, symbol):
                return self._struct_equality(item, node,
                                            struct_details(left_kind),
                                            symbol == "==")
            if left_kind in CONDITIONS and right_kind in CONDITIONS:
                # A bool slot is canonical 0/1, so the signed-free 64-bit
                # compare every backend already emits is exactly flag equality.
                if symbol not in ("==", "!="):
                    fail(node, BOOL_ORDER_ERROR)
                op = CompareOp.EQ if symbol == "==" else CompareOp.NE
                right_temp = self._may_create_temp(item.comparators[0])
                return CompareIR(Type.BOOL, pos, op,
                                 self._operand(item.left, node, spill=right_temp),
                                 self._build(item.comparators[0], node), Type.U64)
            operand_kind = self._require_pair(left_kind, right_kind, node,
                                             "comparison")
            operand_type = (Type(operand_kind) if operand_kind not in LITERAL_KINDS
                            else Type.I64 if operand_kind == "negative_literal"
                            else Type.U64)
            right_temp = self._may_create_temp(item.comparators[0])
            left = self._operand(item.left, node, preferred=operand_type,
                                 spill=right_temp)
            right = self._build(item.comparators[0], node, preferred=operand_type)
            op = {ast.Eq: CompareOp.EQ, ast.NotEq: CompareOp.NE,
                  ast.Lt: CompareOp.LT, ast.LtE: CompareOp.LE,
                  ast.Gt: CompareOp.GT, ast.GtE: CompareOp.GE}[type(item.ops[0])]
            return CompareIR(Type.BOOL, pos, op, left, right, operand_type)

        if isinstance(item, ast.BoolOp):
            if self._may_create_temp(item):
                return self._bool_expr_root(item, node)
            operands = tuple(self._build(value, node) for value in item.values)
            kind = BoolOpKind.AND if isinstance(item.op, ast.And) else BoolOpKind.OR
            return BoolOpIR(Type.BOOL, pos, kind, operands, True)

        fail(node, f"unsupported expression syntax: {type(item).__name__}")

    def _negative_literal(self, item: ast.AST, node: Node,
                          preferred: Type | None) -> ExprIR | None:
        value = literal_unary_value(item)
        if value is None:
            return None
        if value >= 0:
            type_ = preferred or Type.U64
            limit = (1 << (type_.width - (1 if type_.signed else 0))) - 1
            if value > limit:
                fail(node, f"integer literal {value} outside {type_.value} range; "
                           "use an explicit numeric conversion")
            return LiteralIR(type_, _pos(node), value)
        type_ = preferred or Type.I64
        if not type_.signed:
            fail(node, "negative literal requires signed i32/i64 type or an "
                       "explicit conversion")
        magnitude = -value
        limit = 1 << (type_.width - 1)
        if magnitude > limit:
            fail(node, f"negative integer literal -{magnitude} outside "
                       f"{type_.value} range")
        return LiteralIR(type_, _pos(node), -magnitude)

    def _array_load(self, node: Node, binding: Binding,
                    index: ExprIR) -> ArrayLoadIR:
        assert isinstance(binding.type, ArrayType)
        element, length = binding.type.element, binding.type.length
        constant = self._constant(index)
        if length is not None and constant is not None and not 0 <= constant < length:
            fail(node, f"array index {constant} out of bounds for length {length} "
                           f"(valid indexes are 0..{length - 1})")
        bounds = (BoundsRule.STATIC_IN_RANGE if length is not None and constant is not None
                  else BoundsRule.RUNTIME_CHECKED)
        return ArrayLoadIR(element, index.pos, binding, index, bounds,
                           FaultRule.ARRAY_BOUNDS)

    def _lower_index(self, node: Node, binding: Binding, source: str) -> ArrayLoadIR:
        """Parse a <store> index on its own, under the same rule the C path uses."""
        assert isinstance(binding.type, ArrayType)
        tree = parse_expression_ast(node, source)
        index_type = self._kind(tree.body, node)
        if index_type not in INTEGER_TYPE_SET and index_type not in LITERAL_KINDS:
            fail(node, ARRAY_INDEX_TYPE_ERROR)
        with self._sequenced(tree.body):
            index = self._build(tree.body, node,
                                preferred=Type.U64 if index_type == "literal" else None)
        return self._array_load(node, binding, index)

    def _constant(self, expr: ExprIR) -> int | None:
        """Literal-only constant evaluation with the IR's own wrap semantics."""
        if isinstance(expr, LiteralIR):
            return expr.value
        if isinstance(expr, ConvertIR):
            value = self._constant(expr.argument)
            return None if value is None else _wrap(expr.type, value)
        if isinstance(expr, UnaryIR):
            value = self._constant(expr.operand)
            if value is None:
                return None
            if expr.op is UnaryOp.NEG:
                return _wrap(expr.type, -value)
            if expr.op is UnaryOp.POS:
                return _wrap(expr.type, value)
            return _wrap(expr.type, ~value)
        if isinstance(expr, BinaryIR):
            left = self._constant(expr.left)
            right = self._constant(expr.right)
            if left is None or right is None:
                return None
            if expr.op in (BinaryOp.DIV, BinaryOp.MOD):
                if right == 0:
                    return None
                quotient, remainder = _truncating_divmod(left, right)
                return _wrap(expr.type, quotient if expr.op is BinaryOp.DIV
                             else remainder)
            if expr.op in (BinaryOp.SHL, BinaryOp.SHR):
                if right >= expr.type.width or right < 0:
                    return 0
                return _wrap(expr.type, left << right if expr.op is BinaryOp.SHL
                             else left >> right)
            operations = {
                BinaryOp.ADD: lambda: left + right,
                BinaryOp.SUB: lambda: left - right,
                BinaryOp.MUL: lambda: left * right,
                BinaryOp.AND: lambda: left & right,
                BinaryOp.OR: lambda: left | right,
                BinaryOp.XOR: lambda: left ^ right,
            }
            return _wrap(expr.type, operations[expr.op]())
        return None
