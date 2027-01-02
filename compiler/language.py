"""Strict, tiny HTML-shaped systems language front-end (M2 subset).

The syntax tables, node model, HTML parser and parse-time struct checks live in
compiler/parser_core.py and are re-exported here so every caller keeps
importing from the one canonical front end; this module keeps parse() and the
expression type checker.
"""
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
        HALT_CODE_LITERAL_ERROR,
        width, c_type, literal_macro, estimate_bounds, apply_linux_recursion,
        MAX_NESTING, MAX_LINUX_NODES, MAX_LINUX_NESTING, MAX_LINUX_STRUCTS,
        MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_STRUCT_DEPTH, MAX_LINUX_SWITCH_CASES,
        MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_DEPTH, MAX_LINUX_PRINT_TEXT_BYTES,
        MAX_LINUX_SOURCE_BYTES, MAX_LINUX_STATIC_BYTES, MAX_LINUX_ARRAY_LENGTH,
        MAX_LINUX_LOCAL_ARRAY_LENGTH, MAX_LINUX_CHAIN_STACK, COMPILER_RECURSION_LIMIT,
        DEEP_NESTING_ERROR, deep_recursion, source_size_limit, linux_stack_array_error,
        linux_static_error, linux_limit, function_costs, literal_unary_value,
        NOT_AN_ARRAY_READ, NOT_AN_ARRAY_STORE,
    )
    from .value_types import (
        SET_NAME_ERROR, array_code, array_details, array_element, array_is_ref, bytes_code,
        bytes_index_out_of_bounds, bytes_is_ref, bytes_length, bytes_length_out_of_bounds,
        bytes_offset_out_of_bounds, bytes_print_value_error, bytes_set_error,
        bytes_slice_out_of_bounds, bytes_text_literal, bytes_text_size,
        bytes_used_as_number, c_declaration, check_bytes_count_target, check_input_ok,
        check_read_targets, input_ok_name_error,
        element_code, gather_name, is_bytes_kind, leaf_not_struct_error,
        literal_constant_u64, nested_member_helpers, nested_member_leaves,
        nested_member_source, nested_member_suffix, parse_set_target, print_newline,
        print_stream, print_text_payload, read_attr_name_error, read_count_not_u64,
        read_count_undeclared,
        read_eof_not_bool, read_eof_undeclared, read_into_not_bytes, read_into_undeclared,
        read_truncated_not_bool, read_truncated_undeclared, read_want_not_u64,
        read_want_undeclared,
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
        HALT_CODE_LITERAL_ERROR,
        width, c_type, literal_macro, estimate_bounds, apply_linux_recursion,
        MAX_NESTING, MAX_LINUX_NODES, MAX_LINUX_NESTING, MAX_LINUX_STRUCTS,
        MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_STRUCT_DEPTH, MAX_LINUX_SWITCH_CASES,
        MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_DEPTH, MAX_LINUX_PRINT_TEXT_BYTES,
        MAX_LINUX_SOURCE_BYTES, MAX_LINUX_STATIC_BYTES, MAX_LINUX_ARRAY_LENGTH,
        MAX_LINUX_LOCAL_ARRAY_LENGTH, MAX_LINUX_CHAIN_STACK, COMPILER_RECURSION_LIMIT,
        DEEP_NESTING_ERROR, deep_recursion, source_size_limit, linux_stack_array_error,
        linux_static_error, linux_limit, function_costs, literal_unary_value,
        NOT_AN_ARRAY_READ, NOT_AN_ARRAY_STORE,
    )
    from value_types import (
        SET_NAME_ERROR, array_code, array_details, array_element, array_is_ref, bytes_code,
        bytes_index_out_of_bounds, bytes_is_ref, bytes_length, bytes_length_out_of_bounds,
        bytes_offset_out_of_bounds, bytes_print_value_error, bytes_set_error,
        bytes_slice_out_of_bounds, bytes_text_literal, bytes_text_size,
        bytes_used_as_number, c_declaration, check_bytes_count_target, check_input_ok,
        check_read_targets, input_ok_name_error,
        element_code, gather_name, is_bytes_kind, leaf_not_struct_error,
        literal_constant_u64, nested_member_helpers, nested_member_leaves,
        nested_member_source, nested_member_suffix, parse_set_target, print_newline,
        print_stream, print_text_payload, read_attr_name_error, read_count_not_u64,
        read_count_undeclared,
        read_eof_not_bool, read_eof_undeclared, read_into_not_bytes, read_into_undeclared,
        read_truncated_not_bool, read_truncated_undeclared, read_want_not_u64,
        read_want_undeclared,
        scatter_name, set_target, set_target_depth_error, struct_code, struct_cycle_error, struct_details,
        struct_eq_name, struct_equality_helpers, struct_load, struct_member,
        struct_path_error, struct_store, struct_target_type, value_kind_text,
    )

if __package__:
    from .parser_core import (
        ALLOWED, ARRAY_INDEX_TYPE_ERROR, ARRAY_REF_LINUX_ONLY, BOOL_LITERALS,
        BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE, BYTES_COUNT_LINUX_ONLY,
        BYTES_INDEX_TYPE_ERROR, BYTES_LENGTH_TYPE_ERROR, BYTES_LINUX_ONLY,
        BYTES_OFFSET_TYPE_ERROR, BYTES_REF,
        BYTES_STORE_LITERAL_ERROR, BYTES_TEXT_ESCAPES, BYTES_TEXT_ESCAPE_ERROR,
        BYTES_TEXT_TOO_LONG, BYTES_TEXT_TRAILING, BYTES_TYPE, BYTES_VALUE_TEXT_ERROR,
        CASE_VALUE_ERROR, CHAIN_NEEDS_HEAD, CHILDREN, COMPARISON_SYMBOLS, CONDITIONS,
        CompileError, DYNAMIC_LENGTH, FIELD_ACCESS_ERROR, FunctionDef, INPUT_ARG_ERROR,
        INPUT_ARG_LIMIT, INPUT_BYTES_ERROR, INPUT_KIND, INPUT_LINUX_ONLY, INPUT_TYPE_ERROR,
        INT_TYPES, KernelParser, LET_COUNT_ERROR, LET_COUNT_REQUIRES_TEXT, LET_TEXT_ERROR,
        MAX_ARRAY_DECLS, MAX_ARRAY_LENGTH, MAX_BYTES_DECLS, MAX_BYTES_LENGTH,
        MAX_DEFAULT_DEPTH, MAX_DEPTH_ERROR, MAX_DEPTH_LINUX_ONLY, MAX_ELSEIF_CLAUSES,
        MAX_FUNCTIONS,
        MAX_FUNCTION_ARGS, MAX_FUNCTION_DEPTH, MAX_LINUX_ARRAY_DECLS, MAX_LINUX_LOOP_TIMES,
        MAX_LOOP_TIMES, MAX_NODES, MAX_OUTPUT_BYTES, MAX_PRINT_TEXT_BYTES,
        MAX_RUNTIME_STEPS, MAX_SOURCE_BYTES,
        MAX_STACK_BUDGET, MAX_STRUCTS, MAX_STRUCT_DEPTH, MAX_STRUCT_FIELDS,
        MAX_SWITCH_CASES, NAME, NUMBER_NOT_BOOL, Node, PRINT_NEWLINE_ERROR,
        PRINT_NEWLINE_USER_ERROR, PRINT_TEXT_ATTR_ERROR, Program, READ_ARG_EOF_ERROR,
        READ_ARG_ERROR, READ_ARG_MODE_ERROR, READ_ARG_TRUNCATED_ERROR,
        READ_ARG_WANT_ERROR, READ_EOF_TRUNCATED_ALIAS_ERROR, READ_LINUX_ONLY,
        READ_MODES, READ_MODE_ERROR, READ_MODE_REQUIRED_ERROR,
        READ_TRUNCATED_MODE_ERROR, READ_WANT_COUNT_ALIAS_ERROR,
        READ_WANT_MODE_ERROR, REQUIRED, SCALAR_TYPES, SIMPLE_SWITCH_EXPR, StructDef,
        TAG_ALIASES, TAG_NODE_TAGS, UINT32_MAX, UINT64_MAX, case_literal,
        check_nested_helper_names, check_struct_uses, comparison_symbol, described_kind,
        fail, fail_at, flatten_structs, halt_code_literal, source_size_error,
        struct_comparison, struct_value_as_number, validate_name,
    )
else:
    from parser_core import (
        ALLOWED, ARRAY_INDEX_TYPE_ERROR, ARRAY_REF_LINUX_ONLY, BOOL_LITERALS,
        BOOL_NOT_NUMBER, BOOL_ORDER_ERROR, BOOL_TYPE, BYTES_COUNT_LINUX_ONLY,
        BYTES_INDEX_TYPE_ERROR, BYTES_LENGTH_TYPE_ERROR, BYTES_LINUX_ONLY,
        BYTES_OFFSET_TYPE_ERROR, BYTES_REF,
        BYTES_STORE_LITERAL_ERROR, BYTES_TEXT_ESCAPES, BYTES_TEXT_ESCAPE_ERROR,
        BYTES_TEXT_TOO_LONG, BYTES_TEXT_TRAILING, BYTES_TYPE, BYTES_VALUE_TEXT_ERROR,
        CASE_VALUE_ERROR, CHAIN_NEEDS_HEAD, CHILDREN, COMPARISON_SYMBOLS, CONDITIONS,
        CompileError, DYNAMIC_LENGTH, FIELD_ACCESS_ERROR, FunctionDef, INPUT_ARG_ERROR,
        INPUT_ARG_LIMIT, INPUT_BYTES_ERROR, INPUT_KIND, INPUT_LINUX_ONLY, INPUT_TYPE_ERROR,
        INT_TYPES, KernelParser, LET_COUNT_ERROR, LET_COUNT_REQUIRES_TEXT, LET_TEXT_ERROR,
        MAX_ARRAY_DECLS, MAX_ARRAY_LENGTH, MAX_BYTES_DECLS, MAX_BYTES_LENGTH,
        MAX_DEFAULT_DEPTH, MAX_DEPTH_ERROR, MAX_DEPTH_LINUX_ONLY, MAX_ELSEIF_CLAUSES,
        MAX_FUNCTIONS,
        MAX_FUNCTION_ARGS, MAX_FUNCTION_DEPTH, MAX_LINUX_ARRAY_DECLS, MAX_LINUX_LOOP_TIMES,
        MAX_LOOP_TIMES, MAX_NODES, MAX_OUTPUT_BYTES, MAX_PRINT_TEXT_BYTES,
        MAX_RUNTIME_STEPS, MAX_SOURCE_BYTES,
        MAX_STACK_BUDGET, MAX_STRUCTS, MAX_STRUCT_DEPTH, MAX_STRUCT_FIELDS,
        MAX_SWITCH_CASES, NAME, NUMBER_NOT_BOOL, Node, PRINT_NEWLINE_ERROR,
        PRINT_NEWLINE_USER_ERROR, PRINT_TEXT_ATTR_ERROR, Program, READ_ARG_EOF_ERROR,
        READ_ARG_ERROR, READ_ARG_MODE_ERROR, READ_ARG_TRUNCATED_ERROR,
        READ_ARG_WANT_ERROR, READ_EOF_TRUNCATED_ALIAS_ERROR, READ_LINUX_ONLY,
        READ_MODES, READ_MODE_ERROR, READ_MODE_REQUIRED_ERROR,
        READ_TRUNCATED_MODE_ERROR, READ_WANT_COUNT_ALIAS_ERROR,
        READ_WANT_MODE_ERROR, REQUIRED, SCALAR_TYPES, SIMPLE_SWITCH_EXPR, StructDef,
        TAG_ALIASES, TAG_NODE_TAGS, UINT32_MAX, UINT64_MAX, case_literal,
        check_nested_helper_names, check_struct_uses, comparison_symbol, described_kind,
        fail, fail_at, flatten_structs, halt_code_literal, source_size_error,
        struct_comparison, struct_value_as_number, validate_name,
    )


# Shared attribute-expression bounds enforced by parse_expression_ast() below
# and by compiler/ir.py _lower_struct_value() on every target. describe()
# publishes them as limits.expression_bytes and limits.expression_ast_nodes,
# and tests/test_describe_limit_notes.py pins the parser boundary to them.
MAX_EXPRESSION_BYTES = 256
MAX_EXPRESSION_AST_NODES = 64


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
                         byte_store: bool = False,
                         halt_code: bool = False) -> ast.Expression:
    """Parse one expression source under the shared size and AST limits."""
    if not source or len(source.encode("utf-8")) > MAX_EXPRESSION_BYTES:
        fail(node, f"expression must contain 1..{MAX_EXPRESSION_BYTES} UTF-8 bytes")
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        fail(node, f"invalid expression {source!r}: {exc.msg}")
    if sum(1 for _ in ast.walk(tree)) > MAX_EXPRESSION_AST_NODES:
        fail(node, f"expression too complex (over {MAX_EXPRESSION_AST_NODES} AST nodes)")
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
    if halt_code:
        # Same rule as a bytes store: a constant <halt code="..."/> literal
        # must be 0..255; a runtime u64 expression exits with v mod 256.
        constant = literal_constant_u64(tree.body)
        if constant is not None and not 0 <= constant <= 255:
            fail(node, HALT_CODE_LITERAL_ERROR.format(value=constant))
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
               offset_only: int | None = None,
               slice_offset: str | None = None,
               byte_store: bool = False,
               halt_code: bool = False,
               sequence: bool = False,
               statement_call: bool = False,
               effect_out: list[bool] | None = None) -> str:
    """Typecheck/emit one expression as C11 with explicit wrap and conversions."""
    tree = parse_expression_ast(node, source, statement_call=statement_call,
                               byte_store=byte_store, halt_code=halt_code)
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
            if name not in variables:
                fail(node, f"undefined array {name!r}; declare <array> first")
            if detail is None and not is_bytes:
                fail(node, NOT_AN_ARRAY_READ.format(name=name))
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
            if inner == "negative_literal":
                # -(-1) is the positive literal +1 (folded at emission).
                return "literal"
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
    if index_only is None and count_only is None and offset_only is None:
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

    def checked_offset(item: ast.AST) -> str:
        """Emit one raw-bytes print offset; its range is checked by checked_slice."""
        offset_type = kind(item)
        if offset_type not in unsigned | {"literal"}:
            fail(node, BYTES_OFFSET_TYPE_ERROR)
        preferred_offset = "u64" if offset_type == "literal" else None
        return emit(item, preferred_offset)

    def checked_slice(offset_source: str, count_item: ast.AST,
                      capacity: int) -> str:
        """Emit one raw-bytes print length under the buffer's slice capacity rule.

        The count and the offset are classified exactly like a bytes length
        (u32/u64 or a non-negative integer literal). A constant offset must fit
        the buffer (0..capacity), and a constant offset with a constant count
        must stay inside it (offset + count <= capacity). Any runtime offset or
        count is guarded by htmlk_checked_slice at run time.
        """
        count_type = kind(count_item)
        if count_type not in unsigned | {"literal"}:
            fail(node, BYTES_LENGTH_TYPE_ERROR)
        preferred_count = "u64" if count_type == "literal" else None
        count_emitted = emit(count_item, preferred_count)
        count_constant = constant_integer(count_item, preferred_count)
        offset_item = parse_expression_ast(node, offset_source).body
        offset_type = kind(offset_item)
        if offset_type not in unsigned | {"literal"}:
            fail(node, BYTES_OFFSET_TYPE_ERROR)
        offset_constant = constant_integer(
            offset_item, "u64" if offset_type == "literal" else None)
        if capacity >= 0:
            if offset_constant is not None:
                if not 0 <= offset_constant <= capacity:
                    fail(node, bytes_offset_out_of_bounds(offset_constant, capacity))
                if (count_constant is not None
                        and not 0 <= count_constant <= capacity - offset_constant):
                    fail(node, bytes_slice_out_of_bounds(offset_constant, count_constant,
                                                         capacity))
            elif count_constant is not None and not 0 <= count_constant <= capacity:
                fail(node, bytes_length_out_of_bounds(count_constant, capacity))
        return count_emitted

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
                # A literal-only sign chain folds first: -(-1) is +1 and
                # -(-(-1)) is -1, range-checked against the resolved type.
                folded = literal_unary_value(item) if inferred in literals else None
                if folded is not None:
                    if folded >= 0:
                        resolved = preferred or "u64"
                        limit = (1 << (width(resolved)
                                       - (1 if resolved in signed else 0))) - 1
                        if folded > limit:
                            fail(node, f"integer literal {folded} outside {resolved} "
                                       f"range; use an explicit numeric conversion")
                        return f"{literal_macro(resolved)}({folded})"
                    resolved = preferred or "i64"
                    if resolved not in signed:
                        fail(node, "negative literal requires signed i32/i64 type or "
                                   "an explicit conversion")
                    value = -folded
                    limit = 1 << (width(resolved) - 1)
                    if value > limit:
                        fail(node, f"negative integer literal -{value} outside "
                                   f"{resolved} range")
                    # -INT{width}_MIN cannot be represented as a positive C literal.
                    if value == limit:
                        largest = limit - 1
                        macro = literal_macro(resolved)
                        return f"(-{macro}({largest}) - {macro}(1))"
                    return f"(-{literal_macro(resolved)}({value}))"
                resolved = inferred if inferred not in literals else (preferred or "i64")
                if resolved not in signed:
                    fail(node, "negative literal requires signed i32/i64 type or an explicit conversion")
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
    if offset_only is not None:
        # <print value="s" offset="k" length="n"/>: the slice start, emitted as
        # a u64; its range is checked with the count by checked_slice.
        emitted = checked_offset(tree.body)
        if effect_out is not None:
            effect_out.append(effect(tree.body)[0])
        return emitted
    if count_only is not None:
        # <print value="s" length="n"/>: the count obeys the buffer capacity.
        if slice_offset is not None:
            emitted = checked_slice(slice_offset, tree.body, count_only)
        else:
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
