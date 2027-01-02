"""Canonical typed intermediate representation for HTMLK (Issue #118, N0).

This module is the **front half** of a future direct native backend: it lowers
the one canonical checked AST (``compiler.language.parse``) into an explicit,
immutable typed IR with resolved scopes, resolved integer types, conversions,
wrapping/fault rules, array-bound guards, work budgets and target privileges.

The frozen IR node model (``Type``, ``ExprIR``/``StmtIR`` nodes, ``ProgramIR``,
``PRIVILEGES`` and the shared helpers) and the expression type checker/builder
live in ``compiler/ir_expr.py`` and are re-exported here, so every caller keeps
importing the one canonical typed-IR module. This file keeps the lowering
driver: scopes, hidden temporaries, whole struct values, short-circuit
guards, statement lowering and the public entry points.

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
        BYTES_LENGTH_TYPE_ERROR, BYTES_LINUX_ONLY, BYTES_OFFSET_TYPE_ERROR, BYTES_REF,
        BYTES_STORE_LITERAL_ERROR,
        BYTES_TYPE, CONDITIONS, CompileError, FIELD_ACCESS_ERROR, FunctionDef,
        function_costs, MAX_OUTPUT_BYTES, MAX_RUNTIME_STEPS, MAX_SOURCE_BYTES, MAX_LINUX_SOURCE_BYTES, Node,
        NUMBER_NOT_BOOL, Program, READ_LINUX_ONLY, READ_MODES, MAX_STRUCT_DEPTH, MAX_LINUX_STRUCT_DEPTH,
        INPUT_ARG_LIMIT, SCALAR_TYPES, UINT64_MAX,
        MAX_EXPRESSION_BYTES, MAX_EXPRESSION_AST_NODES,
        array_code, array_is_ref, bytes_code, bytes_index_out_of_bounds, bytes_is_ref,
        bytes_length_out_of_bounds, bytes_offset_out_of_bounds, bytes_print_value_error,
        bytes_set_error, bytes_slice_out_of_bounds,
        bytes_text_literal, bytes_used_as_number, check_bytes_count_target, check_input_ok,
        is_bytes_kind, value_kind_text,
        check_read_targets, comparison_symbol,
        described_kind, estimate_bounds, fail, halt_code_literal, literal_constant_u64,
        parse, parse_expression_ast, print_newline, print_stream, print_text_payload,
        set_target,
        leaf_not_struct_error, struct_code, struct_comparison, struct_details,
        struct_path_error,
        struct_value_as_number, validate_name,
    )
    from .numeric_types import INTEGER_TYPE_SET, NOT_AN_ARRAY_READ, NOT_AN_ARRAY_STORE
    from .language import deep_recursion
else:
    from language import (
        BOOL_LITERALS, BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE, BYTES_INDEX_TYPE_ERROR,
        ARRAY_INDEX_TYPE_ERROR, VOID_TYPE, CALL_STATEMENT_ERROR, VOID_VALUE_ERROR,
        STRUCT_CALL_STATEMENT_ERROR, RETURN_VALUE_REQUIRED_ERROR, HALT_CODE_TARGET_ERROR,
        BYTES_LENGTH_TYPE_ERROR, BYTES_LINUX_ONLY, BYTES_OFFSET_TYPE_ERROR, BYTES_REF,
        BYTES_STORE_LITERAL_ERROR,
        BYTES_TYPE, CONDITIONS, CompileError, FIELD_ACCESS_ERROR, FunctionDef,
        function_costs, MAX_OUTPUT_BYTES, MAX_RUNTIME_STEPS, MAX_SOURCE_BYTES, MAX_LINUX_SOURCE_BYTES, Node,
        NUMBER_NOT_BOOL, Program, READ_LINUX_ONLY, READ_MODES, MAX_STRUCT_DEPTH, MAX_LINUX_STRUCT_DEPTH,
        INPUT_ARG_LIMIT, SCALAR_TYPES, UINT64_MAX,
        MAX_EXPRESSION_BYTES, MAX_EXPRESSION_AST_NODES,
        array_code, array_is_ref, bytes_code, bytes_index_out_of_bounds, bytes_is_ref,
        bytes_length_out_of_bounds, bytes_offset_out_of_bounds, bytes_print_value_error,
        bytes_set_error, bytes_slice_out_of_bounds,
        bytes_text_literal, bytes_used_as_number, check_bytes_count_target, check_input_ok,
        is_bytes_kind, value_kind_text,
        check_read_targets, comparison_symbol,
        described_kind, estimate_bounds, fail, halt_code_literal, literal_constant_u64,
        parse, parse_expression_ast, print_newline, print_stream, print_text_payload,
        set_target,
        leaf_not_struct_error, struct_code, struct_comparison, struct_details,
        struct_path_error,
        struct_value_as_number, validate_name,
    )
    from numeric_types import INTEGER_TYPE_SET, NOT_AN_ARRAY_READ, NOT_AN_ARRAY_STORE
    from language import deep_recursion

if __package__:
    from .ir_expr import (
        TARGETS, LITERAL_KINDS, Type, ArrayType, BytesType, StructType, TypeRef, Pos,
        Binding, Target, Privilege, Budget, UnaryOp, BinaryOp, CompareOp, BoolOpKind,
        OverflowRule, FaultRule, BoundsRule, ShiftRule, ConversionRule, ExprIR, LiteralIR,
        VarIR, ArrayLoadIR, FieldIR, ArrayFieldIR, CallIR, ConvertIR, UnaryIR, BinaryIR,
        CompareIR, BoolOpIR, NotIR, StmtIR, PrintTextIR, PrintValueIR, PrintBytesIR, LetIR,
        InputIR, ReadIR, SetIR, ArrayDeclIR, StructDeclIR, SetFieldIR, ArraySetFieldIR,
        StoreIR, IfIR, RepeatIR, WhileIR, BreakIR, ContinueIR, ReturnIR, CallStmtIR,
        HaltIR, FunctionIR, ProgramIR, PRIVILEGES, PRIVILEGES_BY_NAME, _pos, _wrap,
        _truncating_divmod, conversion_rule, _check_set_path, _nested_member,
        _simple_index_ast, _walk_stmts, _ExpressionLowering,
    )
else:
    from ir_expr import (
        TARGETS, LITERAL_KINDS, Type, ArrayType, BytesType, StructType, TypeRef, Pos,
        Binding, Target, Privilege, Budget, UnaryOp, BinaryOp, CompareOp, BoolOpKind,
        OverflowRule, FaultRule, BoundsRule, ShiftRule, ConversionRule, ExprIR, LiteralIR,
        VarIR, ArrayLoadIR, FieldIR, ArrayFieldIR, CallIR, ConvertIR, UnaryIR, BinaryIR,
        CompareIR, BoolOpIR, NotIR, StmtIR, PrintTextIR, PrintValueIR, PrintBytesIR, LetIR,
        InputIR, ReadIR, SetIR, ArrayDeclIR, StructDeclIR, SetFieldIR, ArraySetFieldIR,
        StoreIR, IfIR, RepeatIR, WhileIR, BreakIR, ContinueIR, ReturnIR, CallStmtIR,
        HaltIR, FunctionIR, ProgramIR, PRIVILEGES, PRIVILEGES_BY_NAME, _pos, _wrap,
        _truncating_divmod, conversion_rule, _check_set_path, _nested_member,
        _simple_index_ast, _walk_stmts, _ExpressionLowering,
    )


#: Root expression kinds the generated-C checker accepts for a bytes print
#: length (``checked_count``) and a bytes store index (``checked_index``).
BYTES_LENGTH_KINDS = frozenset({"u32", "u64", "literal"})
BYTES_INDEX_KINDS = frozenset({"u32", "u64", "i32", "i64", "literal", "negative_literal"})


class _Lowerer(_ExpressionLowering):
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

    def _lower_bytes_operand(self, source: str, node: Node,
                             allowed: frozenset[str], error: str) -> ExprIR:
        """Lower one bytes length/index operand under the C path's kind rule.

        ``compiler.language.checked_count``/``checked_index`` classify the raw
        expression kind first and quote the bytes-specific message for every
        other kind (a bool variable, literal or call, a comparison, a whole
        struct value). Gate that same root kind before ``_lower_expr`` so
        ``ir.lower`` reports the identical message instead of the generic
        "expected number expression" or whole-struct wording.
        """
        root_kind = self._symbolic_kind(parse_expression_ast(node, source).body,
                                        node)
        if root_kind not in allowed:
            fail(node, error)
        return self._lower_expr(source, node)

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

    def _struct_element(self, item: ast.Subscript, node: Node, required: str):
        """Resolve one ``name[index]`` struct array element and its index."""
        if not isinstance(item.value, ast.Name):
            fail(node, "only a declared array can be indexed")
        binding = self._lookup(item.value.id)
        if binding is None:
            fail(node, f"undefined array {item.value.id!r}; declare <array> first")
        if isinstance(binding.type, BytesType):
            # The C path indexes the bytes byte (u64) and refuses the struct copy.
            fail(node, self._not_a_struct_value(item, node, required))
        if not isinstance(binding.type, ArrayType):
            fail(node, NOT_AN_ARRAY_READ.format(name=item.value.id))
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
            binding, index, element = self._struct_element(item, node, required)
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
        if not source or len(source.encode("utf-8")) > MAX_EXPRESSION_BYTES:
            fail(node, f"expression must contain 1..{MAX_EXPRESSION_BYTES} UTF-8 bytes")
        try:
            tree = ast.parse(source, mode="eval")
        except SyntaxError as exc:
            fail(node, f"invalid expression {source!r}: {exc.msg}")
        if sum(1 for _ in ast.walk(tree)) > MAX_EXPRESSION_AST_NODES:
            fail(node, f"expression too complex (over {MAX_EXPRESSION_AST_NODES} AST nodes)")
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
                length = self._lower_bytes_operand(node.attrs["length"], node,
                                                   BYTES_LENGTH_KINDS,
                                                   BYTES_LENGTH_TYPE_ERROR)
                if length.type not in (Type.U32, Type.U64):
                    fail(node, BYTES_LENGTH_TYPE_ERROR)
                constant = self._constant(length)
                offset: ExprIR | None = None
                offset_constant: int | None = None
                if "offset" in node.attrs:
                    offset = self._lower_bytes_operand(node.attrs["offset"], node,
                                                       BYTES_LENGTH_KINDS,
                                                       BYTES_OFFSET_TYPE_ERROR)
                    if offset.type not in (Type.U32, Type.U64):
                        fail(node, BYTES_OFFSET_TYPE_ERROR)
                    offset_constant = self._constant(offset)
                capacity = buffer.type.length
                if capacity is None:
                    bounds = BoundsRule.RUNTIME_CHECKED
                elif offset is None:
                    if constant is not None and not 0 <= constant <= capacity:
                        fail(node, bytes_length_out_of_bounds(constant, capacity))
                    bounds = (BoundsRule.STATIC_IN_RANGE if constant is not None
                              else BoundsRule.RUNTIME_CHECKED)
                elif offset_constant is not None:
                    if not 0 <= offset_constant <= capacity:
                        fail(node, bytes_offset_out_of_bounds(offset_constant, capacity))
                    if constant is not None:
                        if not 0 <= constant <= capacity - offset_constant:
                            fail(node, bytes_slice_out_of_bounds(
                                offset_constant, constant, capacity))
                        bounds = BoundsRule.STATIC_IN_RANGE
                    else:
                        bounds = BoundsRule.RUNTIME_CHECKED
                else:
                    if constant is not None and not 0 <= constant <= capacity:
                        fail(node, bytes_length_out_of_bounds(constant, capacity))
                    bounds = BoundsRule.RUNTIME_CHECKED
                return PrintBytesIR(pos, scope, weight, buffer, length, bounds,
                                    FaultRule.ARRAY_BOUNDS, newline, stderr, offset)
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
                        or "want" in node.attrs or "truncated" in node.attrs
                        or not re.fullmatch(r"[1-9][0-9]{0,9}", arg_text)
                        or int(arg_text) > INPUT_ARG_LIMIT):  # pragma: no cover
                    fail(node, "<read> arg= needs a positive decimal integer "
                               "literal and cannot be combined with mode=, "
                               "eof=, want= or truncated=")
                mode = None
                eof_name = None
                want_name = None
                truncated_name = None
            else:
                mode = node.attrs["mode"]
                if mode not in READ_MODES:  # pragma: no cover - parser gate
                    fail(node, f'<read> mode must be "line", "word" or "bytes" '
                               f'(got {mode!r})')
                eof_name = node.attrs.get("eof")
                want_name = node.attrs.get("want")
                truncated_name = node.attrs.get("truncated")
            named = {node.attrs["into"], node.attrs["count"]}
            for extra_name in (eof_name, want_name, truncated_name):
                if extra_name is not None:
                    named.add(extra_name)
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
            want = self._lookup(want_name) if want_name is not None else None
            truncated = (self._lookup(truncated_name)
                         if truncated_name is not None else None)
            assert buffer is not None and count is not None
            return ReadIR(pos, scope, weight, buffer, count, mode, eof,
                          want, truncated,
                          arg=int(arg_text) if arg_text is not None else None)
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
            if array is None:
                fail(node, f"undefined array {name!r}; declare <array> first")
            if not isinstance(array.type, (ArrayType, BytesType)):
                fail(node, NOT_AN_ARRAY_STORE.format(name=name))
            if isinstance(array.type, BytesType):
                index = self._lower_bytes_operand(node.attrs["index"], node,
                                                  BYTES_INDEX_KINDS,
                                                  BYTES_INDEX_TYPE_ERROR)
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
            text = node.attrs.get("code")
            if text is None:
                return HaltIR(pos, scope, weight, None)
            if halt_code_literal(text):
                return HaltIR(pos, scope, weight, int(text))
            # Linux only: the parser lets a non-literal code= through and the
            # one typed expression checker owns syntax, type and the 0..255
            # literal bound (u64 value; exit status = v & 0xFF).
            if self.target is not Target.LINUX:  # pragma: no cover - parser gate
                fail(node, "halt code must be a decimal integer between 0 and 255")
            expr = self._lower_expr(text, node, expected=Type.U64, halt_code=True)
            return HaltIR(pos, scope, weight, None, expr)
        fail(node, f"compiler does not implement <{tag}>")

    def _block(self, nodes: list[Node], weight: int) -> tuple[StmtIR, ...]:
        self._push_scope()
        try:
            return self._stmts(nodes, weight=weight)
        finally:
            self._pop_scope()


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
