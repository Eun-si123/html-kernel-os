#!/usr/bin/env python3
"""Export the canonical typed HTMLK IR as bounded JSON for a browser backend.

Issue #118 N0 added :mod:`compiler.ir` as the one checked, typed front half.
This module **only serialises** that immutable IR; it does not parse HTML, does
not add a second language front end and does not change the authoritative
generated-C backend. The JSON is consumed by ``site/live/x86.mjs`` (a real
x86-64 code generator) in the browser Worker and by ``scripts/build_browser_hkex.mjs``
in tests/CI, so a browser compiler and the local proof compile the *same*
front-end program instead of sharing a hand-written JS parser.

Everything here is data-only: no code is executed, no native tools are used and
no image is claimed. Limits are enforced before serialisation so a hostile
source cannot force an unbounded browser payload.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.ir import (  # noqa: E402
    ArrayDeclIR, ArrayFieldIR, ArrayLoadIR, ArraySetFieldIR, ArrayType, BinaryIR,
    BoolOpIR, BreakIR, CallIR, CallStmtIR, CompareIR, ContinueIR, ConvertIR, FieldIR, HaltIR,
    IfIR, LetIR, LiteralIR, NotIR, PrintTextIR, PrintValueIR, ProgramIR, RepeatIR,
    ReturnIR, SetFieldIR, SetIR, StoreIR, StructDeclIR, StructType, Type, UnaryIR,
    VarIR, WhileIR, lower,
)

SCHEMA_VERSION = 2
MAX_IR_JSON_BYTES = 262144


class ExportError(ValueError):
    """The IR cannot be represented in the bounded browser JSON schema."""


def _type_ref(type_ref) -> dict:
    if isinstance(type_ref, ArrayType):
        # A scalar array keeps the compact string element the schema always
        # published (M2-UX28's struct arrays add the object form below), so a
        # program without struct arrays exports byte-identically to before.
        element = type_ref.element
        return {'kind': 'array',
                'element': (_type_ref(element) if isinstance(element, StructType)
                            else element.value),
                'length': type_ref.length}
    if isinstance(type_ref, StructType):
        # M2-UX22: a value struct is carried into the browser as its declared
        # ordered fields, the same 8-byte-slot layout the C and native backends
        # use. The browser backend refuses an unknown field instead of guessing
        # a width, so this describes the type exactly and adds no semantics.
        return {'kind': 'struct', 'name': type_ref.name,
                'fields': [{'name': field, 'type': _type_ref(typ)}
                           for field, typ in type_ref.fields]}
    if isinstance(type_ref, Type):
        # A bool is a declaration type, not a number: it is published by its own
        # kind (one canonical 0/1 slot) so the browser backend refuses to treat
        # it as an integer rather than silently narrowing it to one.
        return {'kind': 'bool'} if type_ref is Type.BOOL else {
            'kind': 'int', 'name': type_ref.value}
    raise ExportError(f'unsupported IR type reference: {type_ref!r}')


def _binding(binding) -> dict:
    return {'id': binding.id, 'name': binding.name,
            'type': _type_ref(binding.type), 'kind': binding.kind,
            'scope_id': binding.scope_id,
            'pos': {'line': binding.pos.line, 'column': binding.pos.column}}


def _param(binding) -> dict:
    # M2-UX28: a by-value struct parameter is a pointer to the caller's slot
    # block, exactly as the C path copies a struct argument; the browser schema
    # describes the same value, so it needs no separate node.
    return _binding(binding)


def _pos(node) -> dict:
    return {'line': node.pos.line, 'column': node.pos.column}


def _expr_type(type_ref) -> str:
    """One expression's result type: its scalar name or ``struct:Name``."""
    if isinstance(type_ref, StructType):
        return f'struct:{type_ref.name}'
    return type_ref.value


def _expr(expr) -> dict:
    # M2-UX28: a whole struct value (a struct variable, one struct array
    # element, a whole nested member or a struct-returning call) is exported as
    # its own place: the type is ``struct:Name`` and the node names the block of
    # slots, never a scalar in a register.
    base = {'type': _expr_type(expr.type), 'pos': _pos(expr)}
    if isinstance(expr, FieldIR):
        # The checked field's own type is ``expr.type``; ``index`` is its
        # position in the declared struct, never a byte offset. A whole nested
        # member is the same node with a ``struct:Name`` result type, so its
        # first slot and its slot count come from the declared table.
        return {**base, 'kind': 'struct_field', 'binding': expr.binding.id,
                'field': expr.field, 'index': expr.index}
    if isinstance(expr, ArrayFieldIR):
        # ``p[i].x`` (a scalar) and ``p[i].inner`` (a whole nested member).
        return {**base, 'kind': 'array_field', 'array': expr.array.id,
                'index': _expr(expr.index), 'field': expr.field,
                'field_index': expr.field_index, 'bounds': expr.bounds.value,
                'fault': expr.fault.value}
    if isinstance(expr, LiteralIR):
        return {**base, 'kind': 'literal', 'value': str(expr.value)}
    if isinstance(expr, VarIR):
        return {**base, 'kind': 'var', 'binding': expr.binding.id}
    if isinstance(expr, ArrayLoadIR):
        return {**base, 'kind': 'array_load', 'array': expr.array.id,
                'index': _expr(expr.index), 'bounds': expr.bounds.value,
                'fault': expr.fault.value}
    if isinstance(expr, CallIR):
        return {**base, 'kind': 'call', 'name': expr.name,
                'args': [_expr(arg) for arg in expr.args],
                'argument_types': [_expr_type(t) for t in expr.argument_types]}
    if isinstance(expr, ConvertIR):
        return {**base, 'kind': 'convert', 'argument': _expr(expr.argument),
                'source_type': expr.source_type.value, 'rule': expr.rule.value}
    if isinstance(expr, UnaryIR):
        return {**base, 'kind': 'unary', 'op': expr.op.value,
                'operand': _expr(expr.operand), 'overflow': expr.overflow.value}
    if isinstance(expr, BinaryIR):
        return {**base, 'kind': 'binary', 'op': expr.op.value,
                'left': _expr(expr.left), 'right': _expr(expr.right),
                'overflow': expr.overflow.value, 'fault': expr.fault.value,
                'shift': expr.shift.value}
    if isinstance(expr, CompareIR):
        return {**base, 'kind': 'compare', 'op': expr.op.value,
                'left': _expr(expr.left), 'right': _expr(expr.right),
                'operand_type': expr.operand_type.value}
    if isinstance(expr, BoolOpIR):
        return {**base, 'kind': 'bool_op', 'op': expr.op.value,
                'operands': [_expr(operand) for operand in expr.operands],
                'short_circuit': expr.short_circuit}
    if isinstance(expr, NotIR):
        return {**base, 'kind': 'not', 'operand': _expr(expr.operand)}
    raise ExportError(f'unsupported IR expression node: {type(expr).__name__}')


def _stmt(stmt) -> dict:
    base = {'pos': _pos(stmt), 'weight': stmt.weight}
    if isinstance(stmt, StructDeclIR):
        return {**base, 'kind': 'struct_decl', 'binding': _binding(stmt.binding)}
    if isinstance(stmt, SetFieldIR):
        return {**base, 'kind': 'set_field', 'binding': stmt.binding.id,
                'field': stmt.field, 'index': stmt.index,
                'value': _expr(stmt.value)}
    if isinstance(stmt, ArraySetFieldIR):
        return {**base, 'kind': 'array_set_field', 'array': stmt.array.id,
                'index': _expr(stmt.index), 'field': stmt.field,
                'field_index': stmt.field_index, 'value': _expr(stmt.value),
                'bounds': stmt.bounds.value, 'fault': stmt.fault.value}
    if isinstance(stmt, PrintTextIR):
        return {**base, 'kind': 'print_text', 'text': stmt.text,
                'payload_hex': stmt.payload.hex()}
    if isinstance(stmt, PrintValueIR):
        return {**base, 'kind': 'print_value', 'value': _expr(stmt.value),
                'signed_output': stmt.signed_output}
    if isinstance(stmt, LetIR):
        return {**base, 'kind': 'let', 'binding': _binding(stmt.binding),
                'value': _expr(stmt.value)}
    if isinstance(stmt, SetIR):
        return {**base, 'kind': 'set', 'binding': stmt.binding.id,
                'value': _expr(stmt.value)}
    if isinstance(stmt, ArrayDeclIR):
        return {**base, 'kind': 'array_decl', 'binding': _binding(stmt.binding)}
    if isinstance(stmt, StoreIR):
        return {**base, 'kind': 'store', 'array': stmt.array.id,
                'index': _expr(stmt.index), 'value': _expr(stmt.value),
                'bounds': stmt.bounds.value, 'fault': stmt.fault.value}
    if isinstance(stmt, IfIR):
        return {**base, 'kind': 'if', 'test': _expr(stmt.test),
                'body': [_stmt(node) for node in stmt.body],
                'alternative': [_stmt(node) for node in stmt.alternative]}
    if isinstance(stmt, RepeatIR):
        return {**base, 'kind': 'repeat', 'count': stmt.count,
                'source_form': stmt.source_form, 'first': stmt.first,
                'index': (_binding(stmt.index) if stmt.index is not None else None),
                'body': [_stmt(node) for node in stmt.body]}
    if isinstance(stmt, WhileIR):
        return {**base, 'kind': 'while', 'max_iterations': stmt.max_iterations,
                'test': _expr(stmt.test),
                'body': [_stmt(node) for node in stmt.body]}
    if isinstance(stmt, BreakIR):
        return {**base, 'kind': 'break'}
    if isinstance(stmt, ContinueIR):
        return {**base, 'kind': 'continue'}
    if isinstance(stmt, CallStmtIR):
        return {**base, 'kind': 'call', 'value': _expr(stmt.value)}
    if isinstance(stmt, ReturnIR):
        return {**base, 'kind': 'return',
                'value': None if stmt.value is None else _expr(stmt.value)}
    if isinstance(stmt, HaltIR):
        return {**base, 'kind': 'halt', 'code': stmt.code}
    raise ExportError(f'unsupported IR statement node: {type(stmt).__name__}')


def export_program(program: ProgramIR) -> dict:
    """Serialise one already-lowered ``ProgramIR`` into bounded JSON data."""
    if program.target.value != 'user':
        raise ExportError('the browser x86-64 backend accepts only user-target IR')
    privilege = program.privilege
    document = {
        'schema_version': SCHEMA_VERSION,
        'target': program.target.value,
        'root_form': program.root_form,
        'source_sha256': program.source_sha256,
        'entry': [_stmt(node) for node in program.entry],
        'structs': [_type_ref(struct) for struct in program.structs],
        'functions': [
            {'name': function.name,
             'params': [_param(param) for param in function.params],
             'return_type': _expr_type(function.return_type),
             'pos': {'line': function.pos.line, 'column': function.pos.column},
             'body': [_stmt(node) for node in function.body]}
            for function in program.functions
        ],
        'report_budget': privilege.report_budget,
        'text_byte_limit': privilege.text_byte_limit,
        'budget': {
            'estimated_output_bytes': program.budget.estimated_output_bytes,
            'estimated_steps': program.budget.estimated_steps,
            'max_output_bytes': program.budget.max_output_bytes,
            'max_runtime_steps': program.budget.max_runtime_steps,
            'max_function_steps': program.budget.max_function_steps,
        },
    }
    return document


def export_source(source: str) -> dict:
    """Lower the one canonical parsed program and serialise it."""
    return export_program(lower(source, target='user'))


def to_json(document: dict) -> str:
    """Deterministic, size-bounded JSON text (stable hashes across runs)."""
    text = json.dumps(document, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'))
    if len(text.encode('utf-8')) > MAX_IR_JSON_BYTES:
        raise ExportError('IR JSON exceeds the bounded browser payload limit')
    return text


def ir_sha256(document: dict) -> str:
    return hashlib.sha256(to_json(document).encode('utf-8')).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    if args.source.is_symlink() or not args.source.is_file():
        parser.error('source must be a regular non-symlink file')
    if args.out.is_symlink():
        parser.error('refusing symlink output')
    text = to_json(export_source(args.source.read_text(encoding='utf-8')))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text + '\n', encoding='utf-8')
    print(f'HTMLK_IR_BYTES={len(text.encode("utf-8"))} '
          f'HTMLK_IR_SHA256={hashlib.sha256(text.encode("utf-8")).hexdigest()}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
