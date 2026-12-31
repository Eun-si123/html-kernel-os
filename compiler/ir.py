"""Canonical typed intermediate representation for HTMLK (Issue #118, N0).

This module is the **front half** of a future direct native backend: it lowers
the one canonical checked AST (``compiler.language.parse``) into an explicit,
immutable typed IR with resolved scopes, resolved integer types, conversions,
wrapping/fault rules, array-bound guards, work budgets and target privileges.

It emits no code and changes no existing compiler module. The generated-C
backend (``compiler.htmlk`` + ``compiler.function_codegen``) remains the
authoritative semantic oracle and the only path that is verified to boot.
Direct native code generation (N2+), object/machine-code emission and any
browser-hosted backend are **not** implemented here; nothing in this module
claims a native artifact, a QEMU boot or physical-hardware execution.

Design boundaries
-----------------
* One parser: this module never parses HTML. It consumes ``language.Program``
  (``Node`` statements, ``FunctionDef`` signatures) unchanged.
* No C emission: expression checking is re-expressed over the typed IR so that
  types/limits live in one place; the C path's own checker is kept untouched
  and is used as a differential oracle by ``tests/test_typed_ir.py``.
* Immutable output: every IR node is a frozen dataclass. Lowering the same
  source twice yields equal, structurally identical programs.
* Explicit everything: every expression carries one of ``u32``/``u64``/``i32``/
  ``i64``/``bool``; every name reference points at a unique ``Binding`` so
  shadowing is visible instead of being flattened into a string map.
* Evaluation order: operands and call arguments are stored in source order and
  are evaluated left to right, matching the C backend's emission. Boolean
  operators are marked ``short_circuit=True``. The language's only side effects
  are I/O statements and traps, so operand order changes no result except which
  fault is reported first.

Known limits of this prototype (see ``docs/NATIVE_BACKEND.md``):
* Budgets use conservative source-level costs, including expanded calls.
  They do not predict elapsed time or machine instruction counts.
* Target-level report budgets/ASCII limits are re-checked here for parity, but
  the C path stays authoritative until a later change routes its checking
  through this IR (deliberately out of scope for a conflict-free N0 PR).
"""
from __future__ import annotations

import ast
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import re
from typing import Iterator

if __package__:
    from .language import (
        BOOL_LITERALS, BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE, BYTES_INDEX_TYPE_ERROR,
        ARRAY_INDEX_TYPE_ERROR, VOID_TYPE, CALL_STATEMENT_ERROR, VOID_VALUE_ERROR,
        STRUCT_CALL_STATEMENT_ERROR, RETURN_VALUE_REQUIRED_ERROR, HALT_CODE_TARGET_ERROR,
        BYTES_LENGTH_TYPE_ERROR, BYTES_LINUX_ONLY, BYTES_REF, BYTES_STORE_LITERAL_ERROR,
        BYTES_TYPE, CONDITIONS, CompileError, FIELD_ACCESS_ERROR, FunctionDef,
        function_costs, MAX_OUTPUT_BYTES, MAX_RUNTIME_STEPS, MAX_SOURCE_BYTES, MAX_LINUX_SOURCE_BYTES, Node,
        NUMBER_NOT_BOOL, Program, READ_LINUX_ONLY, READ_MODES, MAX_STRUCT_DEPTH, MAX_LINUX_STRUCT_DEPTH,
        INPUT_ARG_LIMIT, SCALAR_TYPES, UINT64_MAX,
        array_code, array_is_ref, bytes_code, bytes_index_out_of_bounds, bytes_is_ref,
        bytes_length_out_of_bounds, bytes_print_value_error, bytes_set_error,
        bytes_text_literal, bytes_used_as_number, check_bytes_count_target, check_input_ok,
        is_bytes_kind, value_kind_text,
        check_read_targets, comparison_symbol,
        described_kind, estimate_bounds, fail, literal_constant_u64, parse,
        parse_expression_ast, print_newline, print_stream, print_text_payload,
        set_target,
        leaf_not_struct_error, struct_code, struct_comparison, struct_details,
        struct_path_error,
        struct_value_as_number, validate_name,
    )
    from .numeric_types import INTEGER_TYPE_SET
    from .language import deep_recursion
else:
    from language import (
        BOOL_LITERALS, BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE, BYTES_INDEX_TYPE_ERROR,
        ARRAY_INDEX_TYPE_ERROR, VOID_TYPE, CALL_STATEMENT_ERROR, VOID_VALUE_ERROR,
        STRUCT_CALL_STATEMENT_ERROR, RETURN_VALUE_REQUIRED_ERROR, HALT_CODE_TARGET_ERROR,
        BYTES_LENGTH_TYPE_ERROR, BYTES_LINUX_ONLY, BYTES_REF, BYTES_STORE_LITERAL_ERROR,
        BYTES_TYPE, CONDITIONS, CompileError, FIELD_ACCESS_ERROR, FunctionDef,
        function_costs, MAX_OUTPUT_BYTES, MAX_RUNTIME_STEPS, MAX_SOURCE_BYTES, MAX_LINUX_SOURCE_BYTES, Node,
        NUMBER_NOT_BOOL, Program, READ_LINUX_ONLY, READ_MODES, MAX_STRUCT_DEPTH, MAX_LINUX_STRUCT_DEPTH,
        INPUT_ARG_LIMIT, SCALAR_TYPES, UINT64_MAX,
        array_code, array_is_ref, bytes_code, bytes_index_out_of_bounds, bytes_is_ref,
        bytes_length_out_of_bounds, bytes_print_value_error, bytes_set_error,
        bytes_text_literal, bytes_used_as_number, check_bytes_count_target, check_input_ok,
        is_bytes_kind, value_kind_text,
        check_read_targets, comparison_symbol,
        described_kind, estimate_bounds, fail, literal_constant_u64, parse,
        parse_expression_ast, print_newline, print_stream, print_text_payload,
        set_target,
        leaf_not_struct_error, struct_code, struct_comparison, struct_details,
        struct_path_error,
        struct_value_as_number, validate_name,
    )
    from numeric_types import INTEGER_TYPE_SET
    from language import deep_recursion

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
    """

    buffer: Binding
    length: ExprIR
    bounds: BoundsRule
    fault: FaultRule
    newline: bool = True
    stderr: bool = False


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
    """``<read into="buf" count="n" mode="line|word" eof="done"/>``.

    Linux only. Reads one line (trailing LF or CRLF stripped) or one ASCII
    whitespace-separated word from stdin into the pre-declared bytes buffer
    ``buffer``, then writes the number of stored bytes into the u64 variable
    ``count``. When ``eof`` names a bool variable, an EOF before any content
    byte sets it true with count 0; without it that EOF is the exit-67
    ``HTMLK_INPUT_ERROR: EOF`` failure shared with <input>. Input that does
    not fit the buffer's capacity is always exit 67 with
    ``HTMLK_INPUT_ERROR: OUT_OF_RANGE``.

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
                yield from walk_expr(node.length)
            elif isinstance(node, (LetIR, SetIR, ReturnIR, CallStmtIR)):
                if node.value is not None:
                    yield from walk_expr(node.value)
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


class _Lowerer:
    """Lower one parsed ``Program`` into ``ProgramIR``."""

    def __init__(self, program: Program, *, target: Target, source: str) -> None:
        self.parsed = program
        self.target = target
        self.source = source
        self.functions: dict[str, FunctionDef] = program.functions
        # A value struct reaches the IR as its flattened leaf table: one
        # ordered 8-byte slot per integer field, each named by its dotted member
        # path. Nesting is expanded once by the front end (M2-UX24), so the IR
        # schema, the direct machine-code backends and the browser backend keep
        # exactly one aggregate shape.
        self.structs = {
            name: StructType(name, tuple((field, Type(typ))
                                         for field, typ in definition.fields))
            for name, definition in program.structs.items()
        }
        self._calls: dict[int, Counter[str]] = {}
        self._next_binding = 0
        self._next_scope = 0
        self._next_hidden = 0
        # Hidden temporaries for the statement being lowered (see ``_struct_temp``
        # and ``_materialize``); ``_stmts`` splices them in evaluation order.
        self._hoisted: list[StmtIR] = []
        # Non-zero while a type-only probe builds IR that is thrown away: hidden
        # temporaries must stay side-effect free there.
        self._probe_depth = 0
        # True while an expression that carries struct temporaries is lowered in
        # evaluation order (operands are captured before a later temporary runs).
        self._anf = False
        self._hidden_used: set[str] | None = None
        self._scopes: list[tuple[int, dict[str, Binding]]] = []
        self._return_type: Type | StructType | None = None  # while lowering a body

    # -- scopes ---------------------------------------------------------
    def _scope_path(self) -> tuple[int, ...]:
        return tuple(scope_id for scope_id, _ in self._scopes)

    def _push_scope(self) -> int:
        scope_id = self._next_scope
        self._next_scope += 1
        self._scopes.append((scope_id, {}))
        return scope_id

    def _pop_scope(self) -> None:
        self._scopes.pop()

    def _declare(self, node: Node, name: str, type_ref: TypeRef, kind: str) -> Binding:
        if name in self._scopes[-1][1]:
            fail(node, f"variable {name!r} is already declared in this scope")
        binding = Binding(self._next_binding, name, type_ref, self._scopes[-1][0],
                          kind, _pos(node))
        self._next_binding += 1
        self._scopes[-1][1][name] = binding
        return binding

    def _lookup(self, name: str) -> Binding | None:
        for _, scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        return None

    # -- hidden temporaries ---------------------------------------------
    def _identifier_tokens(self) -> set[str]:
        """Every name the source or parsed program spells, so a hidden binding never collides (Bug B)."""
        if self._hidden_used is None:
            tokens = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", self.source))

            def collect(nodes: list[Node]) -> None:
                for node in nodes:
                    for key in ("name", "params", "into", "count", "eof", "ok"):
                        value = node.attrs.get(key)
                        if value:
                            tokens.update(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", value))
                    collect(node.children)

            collect(self.parsed.statements)
            for definition in self.functions.values():
                collect(definition.body)
            self._hidden_used = tokens
        return self._hidden_used

    def _hidden_name(self) -> str:
        used = self._identifier_tokens()
        while True:
            name = f"htmlk_value_{self._next_hidden}"
            self._next_hidden += 1
            if name not in used:
                used.add(name)
                return name

    def _hidden_binding(self, node: Node, type_ref: TypeRef) -> Binding:
        return self._declare(node, self._hidden_name(), type_ref, "local")

    def _materialize(self, node: Node, expr: ExprIR) -> ExprIR:
        """Capture a non-trivial expression in a hidden local at this point in source order.

        Spills an operand before a later struct temporary and evaluates a
        struct-equality index once before its slot loop (Bug C).
        """
        if self._probe_depth > 0 or isinstance(expr, (LiteralIR, VarIR)):
            return expr
        binding = self._hidden_binding(node, expr.type)
        self._hoisted.append(LetIR(_pos(node), self._scope_path(), 1, binding, expr))
        return VarIR(expr.type, _pos(node), binding)

    @contextmanager
    def _sequenced(self, item: ast.AST):
        """Lower one expression in evaluation order when it can create a temporary."""
        previous = self._anf
        if self._may_create_temp(item):
            self._anf = True
        try:
            yield
        finally:
            self._anf = previous

    @contextmanager
    def _sink(self, target: list[StmtIR]):
        """Redirect hidden temporaries into one nested statement list."""
        previous = self._hoisted
        self._hoisted = target
        try:
            yield
        finally:
            self._hoisted = previous

    def _operand(self, item: ast.AST, node: Node,
                 preferred: Type | None = None, *, spill: bool = False) -> ExprIR:
        """Build one eagerly evaluated operand, capturing it when a later one carries a temporary."""
        expr = self._build(item, node, preferred=preferred)
        if spill and self._anf:
            return self._materialize(node, expr)
        return expr

    def _param_type(self, kind: str) -> TypeRef:
        """One declared parameter type: scalar, struct, bytes or array reference."""
        if kind == BYTES_REF:
            return BytesType(None)
        if array_is_ref(kind):
            return ArrayType(Type(kind[len("array:"):-2]), None)
        struct_name = struct_details(kind)
        if struct_name is not None:
            return self.structs[struct_name]
        return Type(kind)

    @staticmethod
    def _symbolic_type(type_ref: TypeRef) -> str:
        """The generated-C side's symbolic type string for one IR type."""
        if isinstance(type_ref, BytesType):
            return BYTES_REF if type_ref.length is None else bytes_code(type_ref.length)
        if isinstance(type_ref, ArrayType):
            element = type_ref.element
            element_kind = (element.value if isinstance(element, Type)
                            else struct_code(element.name))
            return array_code(element_kind, "*" if type_ref.length is None
                              else type_ref.length)
        if isinstance(type_ref, StructType):
            return struct_code(type_ref.name)
        return type_ref.value

    def _check_struct_argument(self, argument: ast.AST, node: Node, name: str,
                               param: str, required: str) -> None:
        """Check one by-value struct argument without building any IR.

        The generated-C path settles which shapes are one struct value in this
        position: a struct variable, a whole nested member and a call that
        returns that struct. A struct array element is refused there too, so it
        is refused here in the same words. Keeping this a pure classification
        lets ``_kind`` ask about a call without lowering it twice.
        """
        if isinstance(argument, ast.Call):
            actual = self._kind(argument, node)
            if struct_details(actual) != required:
                fail(node, f"function {name!r} parameter {param!r} requires "
                           f"struct {required}; that call returns "
                           f"{described_kind(actual)}, not a whole {required} "
                           f"value")
            return
        if isinstance(argument, ast.Attribute):
            actual = self._kind(argument, node)
            if struct_details(actual) != required:
                fail(node, f"function {name!r} parameter {param!r} requires "
                           f"struct {required}; that member is "
                           f"{struct_details(actual) or actual}, not a whole "
                           f"{required} value")
            return
        if not isinstance(argument, ast.Name):
            fail(node, f"function {name!r} parameter {param!r} takes a struct "
                       f"{required} value; pass a {required} variable")
        binding = self._lookup(argument.id)
        if binding is None:
            fail(node, f"undefined variable {argument.id!r}")
        if (not isinstance(binding.type, StructType)
                or binding.type.name != required):
            fail(node, f"function {name!r} parameter {param!r} requires struct "
                       f"{required}; pass a {required} variable")

    def _bytes_argument(self, argument: ast.AST, node: Node, name: str,
                        param: str) -> ExprIR:
        """Check one by-reference bytes argument and return its binding view."""
        if not isinstance(argument, ast.Name):
            fail(node, f"function {name!r} parameter {param!r} requires a bytes "
                       f"buffer variable; pass a bytes buffer name")
        binding = self._lookup(argument.id)
        if binding is None:
            fail(node, f"undefined variable {argument.id!r}")
        if not isinstance(binding.type, BytesType):
            actual = value_kind_text(self._symbolic_type(binding.type))
            fail(node, f"function {name!r} parameter {param!r} requires a bytes "
                       f"buffer; {argument.id!r} is {actual}, not bytes")
        return VarIR(binding.type, _pos(node), binding)

    def _array_ref_argument(self, argument: ast.AST, node: Node, name: str,
                            param: str, required: str) -> ExprIR:
        """Check one by-reference numeric array argument and return its binding view."""
        element = required[len("array:"):-2]
        if not isinstance(argument, ast.Name):
            fail(node, f"function {name!r} parameter {param!r} requires a {element} "
                       f"array variable; pass an array name")
        binding = self._lookup(argument.id)
        if binding is None:
            fail(node, f"undefined variable {argument.id!r}")
        if not isinstance(binding.type, ArrayType):
            actual = value_kind_text(self._symbolic_type(binding.type))
            fail(node, f"function {name!r} parameter {param!r} requires a {element} "
                       f"array; {argument.id!r} is {actual}, not a {element} array")
        actual_element = binding.type.element
        if not isinstance(actual_element, Type) or actual_element.value != element:
            found = (actual_element.value if isinstance(actual_element, Type)
                     else self._symbolic_type(actual_element))
            fail(node, f"function {name!r} parameter {param!r} requires a {element} "
                       f"array; {argument.id!r} holds {found} elements, not {element}")
        return VarIR(binding.type, _pos(node), binding)

    def _struct_argument_value(self, argument: ast.AST, node: Node, name: str,
                               param: str, required: str) -> ExprIR:
        """One checked by-value struct argument as a whole struct value."""
        self._check_struct_argument(argument, node, name, param, required)
        value = self._struct_value(argument, node, required)
        if isinstance(value, CallIR):
            # A parameter is handed a pointer to a slot block, so a struct
            # returned by a call needs a block of its own first.
            return self._struct_temp(node, value)
        return value

    # -- whole struct values --------------------------------------------
    def _member_struct(self, struct_type: StructType, path: str) -> StructType:
        """The declared struct type one whole nested member has."""
        definition = self.parsed.structs.get(struct_type.name)
        declared = definition.member_type(path) if definition is not None else None
        if declared is None or declared not in self.structs:
            raise AssertionError(
                f"member {path!r} of struct {struct_type.name} is not a struct")
        return self.structs[declared]

    def _symbolic_kind(self, item: ast.AST, node: Node) -> str:
        """The C front half's symbolic kind for any expression, structs included.

        ``_kind`` refuses a whole struct value because a struct is never a
        number; the diagnostics that quote the C path's wording need the kind
        itself, so the two struct shapes are classified here first.
        """
        self._probe_depth += 1
        try:
            return self._symbolic_kind_inner(item, node)
        finally:
            self._probe_depth -= 1

    def _symbolic_kind_inner(self, item: ast.AST, node: Node) -> str:
        if isinstance(item, ast.Attribute):
            type_ref = self._field_info(item, node, allow_member=True)[2]
            return (type_ref.value if isinstance(type_ref, Type)
                    else struct_code(type_ref.name))
        if isinstance(item, ast.Subscript) and isinstance(item.value, ast.Name):
            binding = self._lookup(item.value.id)
            if binding is not None and isinstance(binding.type, ArrayType):
                element = binding.type.element
                if isinstance(element, StructType):
                    return struct_code(element.name)
        return self._kind(item, node)

    def _not_a_struct_value(self, item: ast.AST, node: Node,
                            required: str) -> str:
        """The generated-C wording for an expression that is not a struct value."""
        actual = self._symbolic_kind(item, node)
        found = struct_details(actual)
        if found is not None:
            return (f"expected a whole {required} value but got struct {found}; "
                    f"copy a {required} value, never a {found} one")
        return (f"expected a whole {required} value but got {actual}; copy a "
                f"{required} variable, a call that returns {required}, a "
                f"{required} array element or a whole {required} member (r.tl)")

    def _struct_element(self, item: ast.Subscript, node: Node):
        """Resolve one ``name[index]`` struct array element and its index."""
        if not isinstance(item.value, ast.Name):
            fail(node, "only a declared array can be indexed")
        binding = self._lookup(item.value.id)
        if binding is None or not isinstance(binding.type, ArrayType):
            fail(node, f"undefined array {item.value.id!r}; declare <array> first")
        element = binding.type.element
        index = self._build_index(item.slice, node, binding.type.length)
        return binding, index, element

    def _struct_value(self, item: ast.AST, node: Node, required: str) -> ExprIR:
        """Build one whole struct value of declared type ``required``.

        The shapes are exactly the generated-C path's: a struct variable, one
        struct array element, a whole nested member such as ``r.tl`` and a call
        that returns the struct. Each one names a block of slots; nothing here
        invents a scalar form for a struct, and every other expression gets the
        C path's own wording.
        """
        pos = _pos(node)
        if isinstance(item, ast.Name):
            binding = self._lookup(item.id)
            if binding is None:
                fail(node, f"undefined variable {item.id!r}")
            if isinstance(binding.type, StructType) and binding.type.name == required:
                return VarIR(binding.type, pos, binding)
            fail(node, self._not_a_struct_value(item, node, required))
        if isinstance(item, ast.Subscript):
            binding, index, element = self._struct_element(item, node)
            if not isinstance(element, StructType) or element.name != required:
                fail(node, self._not_a_struct_value(item, node, required))
            return ArrayLoadIR(element, pos, binding, index,
                               self._bounds_rule(index, binding.type.length),
                               FaultRule.ARRAY_BOUNDS)
        if isinstance(item, ast.Attribute):
            binding, path, type_ref, slot, index, _struct = self._field_info(
                item, node, allow_member=True)
            if not isinstance(type_ref, StructType):
                fail(node, self._not_a_struct_value(item, node, required))
            if type_ref.name != required:
                fail(node, self._not_a_struct_value(item, node, required))
            if index is None:
                return FieldIR(type_ref, pos, binding, path, slot)
            return ArrayFieldIR(type_ref, pos, binding, index, path, slot,
                                self._bounds_rule(index, binding.type.length),
                                FaultRule.ARRAY_BOUNDS)
        if isinstance(item, ast.Call):
            actual = self._kind(item, node)
            found = struct_details(actual)
            if found is None:
                fail(node, self._not_a_struct_value(item, node, required))
            if found != required:
                fail(node, self._not_a_struct_value(item, node, required))
            return self._call_ir(item, node)
        fail(node, self._not_a_struct_value(item, node, required))

    def _lower_struct_value(self, source: str, node: Node,
                            required: str) -> ExprIR:
        """Parse and build one whole struct value written as source text.

        The bounds are the ones every expression is checked against, so a struct
        value cannot smuggle in a larger expression tree than a scalar can.
        """
        if not source or len(source.encode("utf-8")) > 256:
            fail(node, "expression must contain 1..256 UTF-8 bytes")
        try:
            tree = ast.parse(source, mode="eval")
        except SyntaxError as exc:
            fail(node, f"invalid expression {source!r}: {exc.msg}")
        if sum(1 for _ in ast.walk(tree)) > 64:
            fail(node, "expression too complex (over 64 AST nodes)")
        with self._sequenced(tree.body):
            return self._struct_value(tree.body, node, required)

    def _struct_equality_operand_index(self, item: ast.AST) -> ast.AST | None:
        """Index AST of a struct-equality operand that must be bound once (Bug C); pure classification."""
        if isinstance(item, ast.Subscript):
            if not isinstance(item.value, ast.Name) or _simple_index_ast(item.slice):
                return None
            binding = self._lookup(item.value.id)
            if (binding is not None and isinstance(binding.type, ArrayType)
                    and isinstance(binding.type.element, StructType)):
                return item.slice
            return None
        if isinstance(item, ast.Attribute):
            parts: list[str] = []
            head: ast.AST = item
            while isinstance(head, ast.Attribute):
                parts.append(head.attr)
                head = head.value
            parts.reverse()
            if not (isinstance(head, ast.Subscript) and isinstance(head.value, ast.Name)
                    and not _simple_index_ast(head.slice)):
                return None
            binding = self._lookup(head.value.id)
            if not (binding is not None and isinstance(binding.type, ArrayType)
                    and isinstance(binding.type.element, StructType)):
                return None
            definition = self.parsed.structs.get(binding.type.element.name)
            if definition is None:
                return None
            path = ".".join(parts)
            leaves = {leaf for leaf, _typ in definition.fields}
            if path in leaves:
                return None
            if any(leaf.startswith(path + ".") for leaf in leaves):
                return head.slice
            return None
        return None

    def _may_create_temp(self, item: ast.AST) -> bool:
        """True when lowering ``item`` emits a hidden temporary statement.

        That is a struct-returning call, or a struct equality whose array index
        must be evaluated once (Bugs A and C).
        """
        for node in ast.walk(item):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and not node.keywords:
                    definition = self.functions.get(node.func.id)
                    if (definition is not None
                            and struct_details(definition.return_type) is not None):
                        return True
            elif (isinstance(node, ast.Compare) and len(node.ops) == 1
                  and isinstance(node.ops[0], (ast.Eq, ast.NotEq))):
                if (self._struct_equality_operand_index(node.left) is not None
                        or self._struct_equality_operand_index(node.comparators[0])
                        is not None):
                    return True
        return False

    def _source_may_create_temp(self, node: Node, source: str) -> bool:
        """Whether one later expression source will emit a hidden temporary."""
        try:
            tree = parse_expression_ast(node, source)
        except CompileError:
            return False
        return self._may_create_temp(tree.body)

    def _index_before_value(self, node: Node, index: ExprIR, value_source: str) -> ExprIR:
        """Evaluate an array index before a value that emits a hidden temporary."""
        if self._source_may_create_temp(node, value_source):
            return self._materialize(node, index)
        return index

    # -- short-circuit lowerings for guarded expressions -----------------
    def _bool_expr_root(self, item: ast.AST, node: Node) -> ExprIR:
        """Build one boolean expression, lowering ``and``/``or`` to short-circuit blocks
        when a struct temporary would otherwise be hoisted ahead of the test (Bug A).
        """
        with self._sequenced(item):
            if isinstance(item, ast.BoolOp) and self._may_create_temp(item):
                return self._bool_chain_root(item, node)
            if (isinstance(item, ast.UnaryOp) and isinstance(item.op, ast.Not)
                    and self._may_create_temp(item)):
                return NotIR(Type.BOOL, _pos(node),
                             self._bool_expr_root(item.operand, node))
            return self._build(item, node)

    def _bool_chain_root(self, item: ast.BoolOp, node: Node) -> ExprIR:
        """One ``and``/``or`` chain computed into a hidden bool local."""
        if self._probe_depth > 0:
            # A probe build discards its IR; never leave a binding or statement.
            return LiteralIR(Type.BOOL, _pos(node), 0)
        kind = BoolOpKind.AND if isinstance(item.op, ast.And) else BoolOpKind.OR
        pos = _pos(node)
        result = self._hidden_binding(node, Type.BOOL)
        initial = 1 if kind is BoolOpKind.OR else 0
        self._hoisted.append(LetIR(pos, self._scope_path(), 1, result,
                                   LiteralIR(Type.BOOL, pos, initial)))
        self._bool_chain(item.values, node, kind, result)
        return VarIR(Type.BOOL, pos, result)

    def _bool_chain(self, values: list[ast.AST], node: Node, kind: BoolOpKind,
                    result: Binding) -> None:
        pos = _pos(node)
        value = self._bool_expr_root(values[0], node)
        if len(values) == 1:
            self._hoisted.append(SetIR(pos, self._scope_path(), 1, result, value))
            return
        inner: list[StmtIR] = []
        with self._sink(inner):
            self._bool_chain(values[1:], node, kind, result)
        if kind is BoolOpKind.AND:
            self._hoisted.append(IfIR(pos, self._scope_path(), 1, value,
                                      tuple(inner), ()))
        else:
            self._hoisted.append(IfIR(pos, self._scope_path(), 1, value,
                                      (), tuple(inner)))

    def _struct_temp(self, node: Node, call: CallIR) -> ExprIR:
        """Bind one struct-returning call to a hidden local, in source order.

        A struct value has no register form, and the two positions that read it
        as an operand (a by-value parameter and one side of ``==``) cannot hand
        the callee a destination block. One hidden ``<let>`` binds the result
        once, at the point the enclosing expression reaches it. A probe build
        only needs a placeholder binding because its IR is discarded.
        """
        struct_type = call.struct_type
        assert struct_type is not None
        if self._probe_depth > 0:
            return VarIR(struct_type, _pos(node),
                         Binding(-1, "htmlk_probe", struct_type, -1, "local",
                                 _pos(node)))
        binding = self._hidden_binding(node, struct_type)
        self._hoisted.append(LetIR(_pos(node), self._scope_path(), 1, binding,
                                   call))
        return VarIR(struct_type, _pos(node), binding)

    def _set_member(self, node: Node, struct_type: StructType, path: str,
                    base: str) -> tuple[int, StructType]:
        """Resolve a whole nested member written as one value, or refuse it."""
        definition = self.parsed.structs.get(struct_type.name)
        declared = definition.member_type(path) if definition is not None else None
        if declared is not None and declared in self.structs:
            first, _count = struct_type.member_span(path)
            return first, self.structs[declared]
        _check_set_path(node, struct_type.field_types, struct_type.name, path, base)
        fail(node, struct_path_error(definition, path))

    def _call_ir(self, item: ast.Call, node: Node) -> CallIR:
        """Build one checked call, carrying a whole struct return as a value."""
        name = item.func.id
        definition = self.functions[name]
        built: list[ExprIR] = []
        arguments = list(zip(item.args, definition.params))
        temps = [self._may_create_temp(argument) for argument, _param in arguments]
        spilled = [any(temps[index + 1:]) for index in range(len(temps))]
        for index, (argument, param) in enumerate(arguments):
            required = definition.param_types.get(param, "u64")
            if required == BYTES_REF:
                built.append(self._bytes_argument(argument, node, name, param))
                continue
            if array_is_ref(required):
                built.append(self._array_ref_argument(argument, node, name, param, required))
                continue
            struct_name = struct_details(required)
            if struct_name is not None:
                value = self._struct_argument_value(argument, node, name,
                                                    param, struct_name)
                built.append(self._operand_value(node, value, spill=spilled[index]))
                continue
            if required == BOOL_TYPE and temps[index]:
                value = self._bool_expr_root(argument, node)
                built.append(self._operand_value(node, value, spill=spilled[index]))
                continue
            if isinstance(argument, ast.Name):
                existing = self._lookup(argument.id)
                if existing is not None and isinstance(existing.type, BytesType):
                    fail(node, f"function {name!r} parameter {param!r} requires "
                               f"{required}; pass a {required} value, not bytes "
                               f"buffer {argument.id!r}")
            built.append(self._operand(argument, node, preferred=Type(required),
                                       spill=spilled[index]))
        args = tuple(built)
        return_name = struct_details(definition.return_type)
        return_type = (self.structs[return_name] if return_name is not None
                       else Type(definition.return_type))
        call = CallIR(return_type, _pos(node), name, args,
                      tuple(arg.type for arg in args))
        # Count each completed CallIR once here, so a call moved into a hidden
        # temporary or an operand spill is still in the call graph (Bug D).
        if self._probe_depth == 0:
            self._calls.setdefault(id(node), Counter())[name] += 1
        return call

    def _operand_value(self, node: Node, expr: ExprIR, *, spill: bool = True) -> ExprIR:
        """Capture an already built operand when the surrounding expression is sequenced."""
        if spill and self._anf:
            return self._materialize(node, expr)
        return expr

    # -- program --------------------------------------------------------
    def lower(self) -> ProgramIR:
        self._push_scope()
        try:
            entry = self._stmts(self.parsed.statements, weight=1)
        finally:
            self._pop_scope()
        entry_calls = self._calls
        functions: list[FunctionIR] = []
        calls_by_function = {}
        for name, definition in self.functions.items():
            self._calls = {}
            functions.append(self._function_ir(name, definition))
            calls_by_function[name] = self._calls
        costs = function_costs(self.functions, calls_by_function,
                               target=self.target.value)

        def call_cost(node: Node) -> int:
            return sum(count * costs[name] for name, count in
                       entry_calls.get(id(node), {}).items())

        output = steps = 0
        for node in self.parsed.statements:
            size, work = estimate_bounds([node], call_cost=call_cost)
            output += size
            steps += work
            if self.target is Target.KERNEL and steps > MAX_RUNTIME_STEPS:
                fail(node, "expanded function work budget exceeded")
        return ProgramIR(
            target=self.target,
            root_form=self.parsed.root_form,
            entry=entry,
            functions=tuple(replace(fn, estimated_steps=costs[fn.name])
                            for fn in functions),
            privilege=PRIVILEGES[self.target],
            budget=Budget(
                estimated_output_bytes=output,
                estimated_steps=steps,
                max_output_bytes=(MAX_OUTPUT_BYTES if self.target is Target.KERNEL
                                  else None),
                max_runtime_steps=MAX_RUNTIME_STEPS,
                max_function_steps=max(costs.values(), default=0),
            ),
            source_sha256=hashlib.sha256(
                self.source.encode("utf-8")).hexdigest(),
            structs=tuple(self.structs[name] for name in self._struct_order()),
        )

    def _struct_order(self) -> list[str]:
        """Declaration order, so two lowerings of one source compare equal."""
        return list(self.parsed.structs)

    def _function_ir(self, name: str, definition: FunctionDef) -> FunctionIR:
        self._push_scope()
        returned = struct_details(definition.return_type)
        self._return_type = (self.structs[returned] if returned is not None
                             else Type(definition.return_type))
        try:
            params = tuple(
                self._declare(definition.source_node, param,
                              self._param_type(definition.param_types.get(param, "u64")),
                              "param")
                for param in definition.params
            )
            body = self._stmts(definition.body, weight=1)
        finally:
            self._return_type = None
            self._pop_scope()
        return FunctionIR(
            name=name,
            params=params,
            return_type=self.structs[returned] if returned is not None else Type(definition.return_type),
            body=body,
            pos=_pos(definition.source_node),
            estimated_steps=0,  # resolved once all function bodies are typed
            recursive=definition.recursive,
            max_depth=definition.max_depth,
            frame_size=definition.frame_size,
        )

    # -- statements -----------------------------------------------------
    def _stmts(self, nodes: list[Node], *, weight: int) -> tuple[StmtIR, ...]:
        statements: list[StmtIR] = []
        for node in nodes:
            outer = self._hoisted
            self._hoisted = []
            statement = self._stmt(node, weight)
            statements.extend(self._hoisted)
            self._hoisted = outer
            statements.append(statement)
        return tuple(statements)

    def _stmt(self, node: Node, weight: int) -> StmtIR:
        tag = node.tag
        pos = _pos(node)
        scope = self._scope_path()
        if tag == "print":
            newline = print_newline(node)
            stderr = print_stream(node) == "stderr"
            if "length" in node.attrs:
                if self.target is not Target.LINUX:  # pragma: no cover - parser gate
                    fail(node, BYTES_LINUX_ONLY)
                text = node.attrs.get("value", "").strip()
                buffer = self._lookup(text) if text else None
                if buffer is None or not isinstance(buffer.type, BytesType):
                    fail(node, bytes_print_value_error(node.attrs.get("value", "")))
                length = self._lower_expr(node.attrs["length"], node)
                if length.type not in (Type.U32, Type.U64):
                    fail(node, BYTES_LENGTH_TYPE_ERROR)
                constant = self._constant(length)
                capacity = buffer.type.length
                if capacity is None:
                    bounds = BoundsRule.RUNTIME_CHECKED
                else:
                    if constant is not None and not 0 <= constant <= capacity:
                        fail(node, bytes_length_out_of_bounds(constant, capacity))
                    bounds = (BoundsRule.STATIC_IN_RANGE if constant is not None
                              else BoundsRule.RUNTIME_CHECKED)
                return PrintBytesIR(pos, scope, weight, buffer, length, bounds,
                                    FaultRule.ARRAY_BOUNDS, newline, stderr)
            if "value" in node.attrs:
                value = self._lower_expr(node.attrs["value"], node)
                return PrintValueIR(pos, scope, weight, value,
                                    value.type in (Type.I32, Type.I64), newline, stderr)
            text = "".join(node.text)
            return PrintTextIR(pos, scope, weight, text,
                               (text + ("\n" if newline else "")).encode("utf-8"),
                               newline, stderr)
        if tag == "let":
            name = validate_name(node)
            declared = node.attrs.get("type")
            if declared == BYTES_TYPE:
                if self.target is not Target.LINUX:  # pragma: no cover - parser gate
                    fail(node, BYTES_LINUX_ONLY)
                count_binding: Binding | None = None
                if "count" in node.attrs:
                    count_name = node.attrs["count"]
                    existing = self._lookup(count_name)
                    visible: dict[str, str] = {}
                    if existing is not None:
                        visible[count_name] = self._symbolic_type(existing.type)
                    check_bytes_count_target(node, visible, name)
                    count_binding = self._lookup(count_name)
                binding = self._declare(node, name,
                                        BytesType(int(node.attrs["length"])), "bytes")
                initial = (bytes_text_literal(node) if "text" in node.attrs else b"")
                return ArrayDeclIR(pos, scope, weight, binding, initial, count_binding)
            if declared is not None and declared not in SCALAR_TYPES:
                struct_type = self.structs.get(declared)
                if struct_type is None:
                    fail(node, f"unknown struct type {declared!r}; "
                               f'declare <struct name="{declared}"> first')
                binding = self._declare(node, name, struct_type, "local")
                if "value" not in node.attrs:
                    return StructDeclIR(pos, scope, weight, binding)
                value = self._lower_struct_value(node.attrs["value"], node, declared)
                return LetIR(pos, scope, weight, binding, value)
            value = self._lower_expr(node.attrs["value"], node, expected=declared)
            binding = self._declare(node, name, value.type, "local")
            return LetIR(pos, scope, weight, binding, value)
        if tag == "input":
            name = validate_name(node)
            declared = node.attrs["type"]
            if declared not in SCALAR_TYPES:  # pragma: no cover - parser checked
                fail(node, f"<input> type must be one of u32, u64, i32, i64, bool "
                           f"(got {declared!r})")
            ok_name = node.attrs.get("ok")
            ok_binding = None
            if ok_name is not None:
                ok_binding = self._lookup(ok_name)
                visible: dict[str, str] = {}
                if ok_binding is not None:
                    visible[ok_name] = self._symbolic_type(ok_binding.type)
                # One shared validator, so the C path and the IR quote one message.
                check_input_ok(node, visible)
            binding = self._declare(node, name, Type(declared), "local")
            if "arg" in node.attrs:
                return InputIR(pos, scope, weight, binding, "arg",
                               int(node.attrs["arg"]), ok_binding)
            return InputIR(pos, scope, weight, binding, "stdin", None, ok_binding)
        if tag == "read":
            if self.target is not Target.LINUX:  # pragma: no cover - parser gate
                fail(node, READ_LINUX_ONLY)
            arg_text = node.attrs.get("arg")
            if arg_text is not None:
                if ("mode" in node.attrs or "eof" in node.attrs
                        or not re.fullmatch(r"[1-9][0-9]{0,9}", arg_text)
                        or int(arg_text) > INPUT_ARG_LIMIT):  # pragma: no cover
                    fail(node, "<read> arg= needs a positive decimal integer "
                               "literal and cannot be combined with mode= or eof=")
                mode = None
                eof_name = None
            else:
                mode = node.attrs["mode"]
                if mode not in READ_MODES:  # pragma: no cover - parser gate
                    fail(node, f'<read> mode must be "line" or "word" (got {mode!r})')
                eof_name = node.attrs.get("eof")
            named = {node.attrs["into"], node.attrs["count"]}
            if eof_name is not None:
                named.add(eof_name)
            visible: dict[str, str] = {}
            for name in named:
                binding = self._lookup(name)
                if binding is not None:
                    visible[name] = self._symbolic_type(binding.type)
            # One shared validator, so the C path and the IR quote one message.
            check_read_targets(node, visible)
            buffer = self._lookup(node.attrs["into"])
            count = self._lookup(node.attrs["count"])
            eof = self._lookup(eof_name) if eof_name is not None else None
            assert buffer is not None and count is not None
            return ReadIR(pos, scope, weight, buffer, count, mode, eof,
                          int(arg_text) if arg_text is not None else None)
        if tag == "array":
            name = validate_name(node)
            declared = node.attrs["type"]
            element: TypeRef = (Type(declared) if declared in INTEGER_TYPE_SET
                                else self.structs[declared])
            type_ref = ArrayType(element, int(node.attrs["length"]))
            binding = self._declare(node, name, type_ref, "array")
            return ArrayDeclIR(pos, scope, weight, binding)
        if tag == "store":
            name = validate_name(node)
            array = self._lookup(name)
            if array is None or not isinstance(array.type, (ArrayType, BytesType)):
                fail(node, f"undefined array {name!r}; declare <array> first")
            if isinstance(array.type, BytesType):
                index = self._lower_expr(node.attrs["index"], node)
                index = self._checked_index_ir(index, node, array.type.length,
                                               label="bytes")
                bounds = self._bounds_rule(index, array.type.length)
                index = self._index_before_value(node, index, node.attrs["value"])
                value = self._lower_expr(node.attrs["value"], node,
                                         expected=Type.U64, byte_store=True)
                return StoreIR(pos, scope, weight, array, index, value,
                               bounds, FaultRule.ARRAY_BOUNDS)
            if isinstance(array.type.element, StructType):
                fail(node, f"array {name!r} holds struct "
                           f"{array.type.element.name} elements; write one field "
                           f'with <set name="{name}[index].field">')
            load = self._lower_index(node, array, node.attrs["index"])
            index = self._index_before_value(node, load.index, node.attrs["value"])
            value = self._lower_expr(node.attrs["value"], node,
                                     expected=array.type.element)
            return StoreIR(pos, scope, weight, array, index, value,
                           load.bounds, FaultRule.ARRAY_BOUNDS)
        if tag == "set":
            base, index_source, field = set_target(node)
            direct = self._lookup(base)
            if direct is not None and isinstance(direct.type, BytesType):
                fail(node, bytes_set_error(base))
            if index_source is not None:
                binding = self._lookup(base)
                if binding is None:
                    fail(node, f"undefined variable {base!r}")
                if not isinstance(binding.type, ArrayType):
                    fail(node, f"variable {base!r} is not an array; only an array "
                               f"element takes an index")
                element = binding.type.element
                if isinstance(element, StructType):
                    index = self._lower_index_source(index_source, node,
                                                     binding.type.length)
                    bounds = self._bounds_rule(index, binding.type.length)
                    index = self._index_before_value(node, index, node.attrs["value"])
                    if field is None:
                        # A whole struct array element is a copy target.
                        value = self._lower_struct_value(node.attrs["value"], node,
                                                   element.name)
                        return StoreIR(pos, scope, weight, binding, index, value,
                                       bounds, FaultRule.ARRAY_BOUNDS)
                    fields = element.field_types
                    if field in fields:
                        value = self._lower_expr(node.attrs["value"], node,
                                                 expected=fields[field])
                        return ArraySetFieldIR(
                            pos, scope, weight, binding, index, field,
                            element.field_index(field), value, bounds,
                            FaultRule.ARRAY_BOUNDS)
                    first, member = self._set_member(node, element, field,
                                                     f"{base}[index]")
                    value = self._lower_struct_value(node.attrs["value"], node,
                                               member.name)
                    return ArraySetFieldIR(pos, scope, weight, binding, index,
                                           field, first, value, bounds,
                                           FaultRule.ARRAY_BOUNDS)
                if field is None:
                    fail(node, f"array {base!r} holds {element.value} elements and "
                               f"no struct fields; store a value with <store>")
                fail(node, f"array {base!r} holds {element.value} elements and "
                           f"no struct fields; store a value with <store>")
            if field is not None:
                binding = self._lookup(base)
                if binding is None:
                    fail(node, f"undefined variable {base!r}")
                if not isinstance(binding.type, StructType):
                    fail(node, f"variable {base!r} is not a struct; field access "
                               f'needs <let name="{base}" type="StructName"/>')
                fields = binding.type.field_types
                if field in fields:
                    value = self._lower_expr(node.attrs["value"], node,
                                             expected=fields[field])
                    return SetFieldIR(pos, scope, weight, binding, field,
                                      binding.type.field_index(field), value)
                first, member = self._set_member(node, binding.type, field, base)
                value = self._lower_struct_value(node.attrs["value"], node,
                                           member.name)
                return SetFieldIR(pos, scope, weight, binding, field, first, value)
            name = base
            binding = self._lookup(name)
            if binding is None:
                fail(node, f"undefined variable {name!r}")
            if isinstance(binding.type, ArrayType):
                fail(node, f"array {name!r} requires an indexed element; use <store>")
            if isinstance(binding.type, StructType):
                value = self._lower_struct_value(node.attrs["value"], node,
                                           binding.type.name)
                return SetIR(pos, scope, weight, binding, value)
            value = self._lower_expr(node.attrs["value"], node,
                                     expected=binding.type)
            return SetIR(pos, scope, weight, binding, value)
        if tag == "if":
            test = self._lower_expr(node.attrs["test"], node, boolean=True)
            alternative: tuple[StmtIR, ...] = ()
            body_nodes = node.children
            if body_nodes and body_nodes[-1].tag == "else":
                alternative = self._block(body_nodes[-1].children, weight)
                body_nodes = body_nodes[:-1]
            body = self._block(body_nodes, weight)
            return IfIR(pos, scope, weight, test, body, alternative)
        if tag == "repeat":
            count = int(node.attrs["times"])
            scope_id = self._push_scope()
            try:
                index = None
                if node.source_tag == "for":
                    index = self._declare(node, node.attrs["name"],
                                          Type.U64, "index")
                body = self._stmts(node.children, weight=weight * count)
            finally:
                self._pop_scope()
            return RepeatIR(pos, tuple(scope) + (scope_id,), weight, count, body,
                            index, node.source_tag,
                            int(node.attrs["from"]) if node.source_tag == "for" else None)
        if tag == "while":
            maximum = int(node.attrs["max"]) if "max" in node.attrs else None
            if maximum is None and self.target is Target.KERNEL:  # pragma: no cover
                fail(node, "<while> requires max= on this target")
            tree = parse_expression_ast(node, node.attrs["test"])
            if self._kind(tree.body, node) not in CONDITIONS:
                fail(node, "expected boolean expression, got number")
            if not self._may_create_temp(tree.body):
                with self._sequenced(tree.body):
                    test = self._build(tree.body, node)
                if test.type is not Type.BOOL:
                    fail(node, "expected boolean expression, got number")
                body = self._block(node.children,
                                   weight * (maximum if maximum is not None else 1))
                return WhileIR(pos, scope, weight, maximum, test, body)
            # The guard carries a temporary, so recompute it at the top of every
            # iteration (including after <continue>) and break when it is false;
            # the iteration cap is unchanged.
            test_sink: list[StmtIR] = []
            with self._sink(test_sink):
                test = self._bool_expr_root(tree.body, node)
            if test.type is not Type.BOOL:
                fail(node, "expected boolean expression, got number")
            cond = self._hidden_binding(node, Type.BOOL)
            self._hoisted.append(LetIR(pos, scope, 1, cond,
                                       LiteralIR(Type.BOOL, pos, 1)))
            body = self._block(node.children,
                               weight * (maximum if maximum is not None else 1))
            guard = (SetIR(pos, scope, 1, cond, test),
                     IfIR(pos, scope, 1,
                          NotIR(Type.BOOL, pos, VarIR(Type.BOOL, pos, cond)),
                          (BreakIR(pos, scope, 1),), ()))
            return WhileIR(pos, scope, weight, maximum,
                           VarIR(Type.BOOL, pos, cond),
                           tuple(test_sink) + guard + body)
        if tag == "break":
            return BreakIR(pos, scope, weight)
        if tag == "continue":
            return ContinueIR(pos, scope, weight)
        if tag == "call":
            value = self._lower_expr(node.attrs["value"], node, statement_call=True)
            return CallStmtIR(pos, scope, weight, value)
        if tag == "return":
            # The parser already rejects <return> outside a <function>, value=
            # inside a void function and a bare <return/> elsewhere.
            if "value" not in node.attrs:
                if self._return_type not in (None, Type.VOID):  # pragma: no cover
                    fail(node, RETURN_VALUE_REQUIRED_ERROR)
                return ReturnIR(pos, scope, weight, None)
            if isinstance(self._return_type, StructType):
                value = self._lower_struct_value(node.attrs["value"], node,
                                           self._return_type.name)
            else:
                value = self._lower_expr(node.attrs["value"], node,
                                         expected=(self._return_type.value
                                                   if self._return_type else None))
            return ReturnIR(pos, scope, weight, value)
        if tag == "halt":
            code = int(node.attrs["code"]) if "code" in node.attrs else None
            return HaltIR(pos, scope, weight, code)
        fail(node, f"compiler does not implement <{tag}>")

    def _block(self, nodes: list[Node], weight: int) -> tuple[StmtIR, ...]:
        self._push_scope()
        try:
            return self._stmts(nodes, weight=weight)
        finally:
            self._pop_scope()

    # -- expressions ----------------------------------------------------
    def _lower_expr(self, source: str, node: Node, *, boolean: bool = False,
                    expected: str | Type | None = None,
                    byte_store: bool = False, statement_call: bool = False) -> ExprIR:
        tree = parse_expression_ast(node, source, statement_call=statement_call,
                                    byte_store=byte_store)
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
            binding, index, element = self._struct_element(item, node)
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
            if binding is None or not isinstance(binding.type, (ArrayType, BytesType)):
                fail(node, f"undefined array {item.value.id!r}; declare <array> first")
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
        operand = item.operand
        if not (isinstance(operand, ast.Constant) and type(operand.value) is int):
            return None
        type_ = preferred or Type.I64
        if not type_.signed:
            fail(node, "negative literal requires signed i32/i64 type or an "
                       "explicit conversion")
        limit = 1 << (type_.width - 1)
        if operand.value > limit:
            fail(node, f"negative integer literal -{operand.value} outside "
                       f"{type_.value} range")
        return LiteralIR(type_, _pos(node), -operand.value)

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


def _walk_stmts(nodes: tuple[StmtIR, ...]) -> Iterator[StmtIR]:
    for node in nodes:
        yield node
        if isinstance(node, IfIR):
            yield from _walk_stmts(node.body)
            yield from _walk_stmts(node.alternative)
        elif isinstance(node, (RepeatIR, WhileIR)):
            yield from _walk_stmts(node.body)


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------

def _check_target(program: Program, target: str) -> Target:
    if target not in TARGETS:
        raise CompileError(f"unknown compiler target {target!r}")
    target_type = Target(target)
    if target == "kernel" and program.root_form == "program":
        raise CompileError("<program><main> is for Linux or Ring3 user apps; "
                           "use <kernel><onboot> for native kernel code")
    statements = program.statements
    if target != "linux":
        def refuse_linux_only(nodes: list[Node]) -> None:
            for node in nodes:
                if node.tag == "input":
                    fail(node, "<input> is only supported on the Linux target")
                if node.tag == "read":
                    fail(node, READ_LINUX_ONLY)
                if ((node.tag == "let" and node.attrs.get("type") == BYTES_TYPE)
                        or (node.tag == "print" and "length" in node.attrs)):
                    fail(node, BYTES_LINUX_ONLY)
                refuse_linux_only(node.children)
        refuse_linux_only(statements)
        for definition in program.functions.values():
            refuse_linux_only(definition.body)
            if BYTES_REF in definition.param_types.values():
                fail(definition.source_node, BYTES_LINUX_ONLY)
    if target == "kernel" and statements and "code" in statements[-1].attrs:
        fail(statements[-1], HALT_CODE_TARGET_ERROR)
    if target == "user":
        # Same target-level contract the C path enforces for Ring3 apps.
        def ensure_bounded_reports(nodes: list[Node]) -> None:
            for node in nodes:
                if node.tag == "print" and "value" not in node.attrs:
                    payload = print_text_payload(node)
                    if len(payload) > 96 or any(b < 32 or b > 126 for b in payload[:-1]):
                        fail(node, "user text output allows only printable ASCII "
                                   "<=95 bytes")
                ensure_bounded_reports(node.children)

        ensure_bounded_reports(statements)

        if len(statements) < 2 or statements[-1].tag != "halt" or \
                statements[-2].tag != "print":
            raise CompileError("user target requires a final unconditional "
                               "top-level <print> before <halt/>")
    return target_type


def lower_program(program: Program, *, target: str = "kernel",
                  source: str | None = None) -> ProgramIR:
    """Lower one already-parsed canonical program (no second parser)."""
    target_type = _check_target(program, target)
    lowerer = _Lowerer(program, target=target_type, source=source or "")
    program_ir = lowerer.lower()
    return program_ir


@deep_recursion
def lower(source: str, *, target: str = "kernel") -> ProgramIR:
    """Parse with the one canonical parser, then lower to the typed IR."""
    limit = MAX_LINUX_SOURCE_BYTES if target == "linux" else MAX_SOURCE_BYTES
    if len(source.encode("utf-8")) > limit:
        raise CompileError(f"source exceeds {limit} bytes")
    return lower_program(parse(source, target=target), target=target, source=source)
