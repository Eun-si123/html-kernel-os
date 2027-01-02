"""N0 typed-IR parity (Issue #118): types, scopes and semantics survive lowering.

What this proves
----------------
* ``compiler.ir.lower`` lowers every checked example with exactly the types,
  scopes and conversions the canonical C backend checks (differential oracle).
* Every IR expression has an explicit ``u32``/``u64``/``i32``/``i64``/``bool``
  type, every name reference points at one unique ``Binding`` (so shadowing is
  visible), and every array access carries its bounds/fault rule.
* Evaluating the IR reproduces the stdout recorded by the repository's native
  Linux/QEMU acceptance scripts, including div-by-zero and array-bound faults
  and the defined signed ``INT_MIN / -1`` wrap.

What this does NOT prove
------------------------
* No native artifact: this file emits no machine code and claims no boot.
  The reference evaluator below is a **test oracle only**; no backend uses it.
  ``test_linux_native_crosscheck`` additionally runs the unchanged C backend
  when a host ``gcc`` exists (CI), and is skipped otherwise.
* Budgets are recorded metadata; enforcement still lives in the C backend.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from compiler.htmlk import compile_html
from compiler.ir import (
    ArrayDeclIR, ArrayFieldIR, ArrayLoadIR, ArraySetFieldIR, ArrayType, BinaryIR,
    BinaryOp, BoolOpIR, BoundsRule, BreakIR, BytesType, CallIR, CallStmtIR, CompareIR, ContinueIR,
    ConvertIR, ConversionRule, ExprIR, FaultRule, FieldIR, HaltIR, IfIR, InputIR, LetIR,
    LiteralIR, NotIR, OverflowRule, PrintBytesIR, PrintTextIR, PrintValueIR, ProgramIR,
    ReadIR, RepeatIR, ReturnIR, SetFieldIR, SetIR, ShiftRule, StoreIR, StructDeclIR,
    StructType, Target, Type, UnaryIR, VarIR, WhileIR, lower,
)
from compiler.language import (CompileError, SCALAR_TYPES, array_code,
                               array_details, bytes_code, bytes_length, element_code,
                               expression, is_bytes_kind, parse, set_target, struct_code,
                               struct_details, MAX_BYTES_LENGTH)
from scripts.htmlk_bundle import bundle

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
ALL_TYPES = {Type.U32, Type.U64, Type.I32, Type.I64, Type.BOOL}

# Stdout recorded by the repository's own native acceptance scripts for the
# unmodified example files (Linux ELF and BIOS QEMU). Sources of record:
# scripts/test_linux.py, test_functions.py, test_else.py,
# test_scoped_functions.py, test_u32.py, test_signed_bits.py, test_while.py,
# test_arrays.py, test_division.py, test_m2_gate.py, test_entry_block_qemu.py,
# test_branch_bounds_qemu.py, agent-evals/language-usability.json, and
# tests/test_inferred_let.py / tests/test_program_root_alias.py.
NATIVE_VERIFIED_OUTPUT = {
    "kernel.html": "Hello from HTML Kernel!\nNative code, not a browser.\n",
    "math-kernel.html": ("Arithmetic in HTML Kernel!\n14\n16\n18\n"
                         "condition PASS\n18446744073709551615\n"),
    "functions-kernel.html": ("Functions in HTML Kernel!\n13\n17\n"
                              "function PASS\n10\n12\n"),
    "else-kernel.html": ("HTML if/else native!\nelse branch PASS\n8\n17\n222\n"
                         "nested PASS\nnested PASS\n"),
    "scoped-functions-kernel.html": ("Scoped functions in HTML Kernel!\n25\n10\n"
                                     "scoped function PASS\n"),
    "u32-kernel.html": ("Native u32 types in HTML Kernel!\n4294967295\n0\n1\n"
                        "4294967295\n4294967296\ntyped PASS\n"),
    "signed-bits-kernel.html": (
        "Typed signed integers and bitwise kernel!\n"
        "-2147483648\n2147483647\n1\n2\n"
        "-9223372036854775808\n9223372036854775807\n"
        "-1\n18446744073709551615\n43\n0\n4294967295\n"
        "1\n3\ntyped signed and loop PASS\n"),
    "while-kernel.html": ("Bounded while in HTML Kernel!\n0\n1\n2\n3\n5\n2\n"
                          "while PASS\n"),
    "array-kernel.html": ("Checked array native!\n0\n3\n6\n9\n17\narray PASS\n"),
    "structs-kernel.html": ("Struct value types in HTML Kernel!\n0\n0\n3\n-4\n25\n"
                            "15\n4294967295\n-1\n0\n18\nstruct PASS\n"),
    "division-kernel.html": ("Native division in HTML Kernel!\n-3\n-2\n"
                             "-2147483648\n0\n2147483647\n1\n"
                             "6148914691236517205\n0\n-4\ndivision PASS\n"),
    "m2-exercises-kernel.html": "M2 tasks\n14\n15\n120\nnegative\n12\nM2 PASS\n",
    "inferred-let.html": "6\n0\n",
    "ergonomic-program.html": "12\n",
    "block-locals.html": "26\n9\n12\n",
    "branch-budget.html": "12288\n",
    "human-agent-program.html": "6\n6\n6\n4294967296\n",
    "elseif-kernel.html": ("Flat branch chains!\nchain PASS\n4\n3\n2\n1\n22\n"),
}


def _natural_target(path: Path, root_form: str) -> str:
    if path.parent.name == "user-programs":
        return "user"
    return "kernel" if root_form == "kernel" else "linux"


def _example_paths() -> list[Path]:
    paths = sorted(EXAMPLES.glob("*.html")) + sorted((EXAMPLES / "user-programs").glob("*.html"))
    return [path for path in paths if path.name != "libraries-app.html"]


def _example_source(path: Path) -> tuple[str, str, ProgramIR]:
    source = path.read_text(encoding="utf-8")
    # Parse with the most permissive target so a Linux-only example still
    # yields its root form; the natural target decides the actual lowering.
    target = _natural_target(path, parse(source, target="linux").root_form)
    return source, target, lower(source, target=target)


def _expr_bindings(expr: ExprIR) -> list:
    found = []
    stack = [expr]
    while stack:
        current = stack.pop()
        if isinstance(current, VarIR):
            found.append(current.binding)
        elif isinstance(current, (ArrayLoadIR, ArrayFieldIR)):
            found.append(current.array)
        elif isinstance(current, FieldIR):
            found.append(current.binding)
        stack.extend(current.children())
    return found


def _statement_references(stmt) -> list:
    if isinstance(stmt, SetFieldIR):
        return [stmt.binding] + _expr_bindings(stmt.value)
    if isinstance(stmt, ArraySetFieldIR):
        return ([stmt.array] + _expr_bindings(stmt.index)
                + _expr_bindings(stmt.value))
    if isinstance(stmt, (LetIR, SetIR, ReturnIR, PrintValueIR, CallStmtIR)):
        expr = stmt.value
    elif isinstance(stmt, PrintBytesIR):
        return ([stmt.buffer] + _expr_bindings(stmt.length)
                + (_expr_bindings(stmt.offset) if stmt.offset is not None else []))
    elif isinstance(stmt, ReadIR):
        return ([stmt.buffer, stmt.count]
                + ([stmt.eof] if stmt.eof is not None else []))
    elif isinstance(stmt, ArrayDeclIR):
        return [stmt.binding] + ([stmt.count] if stmt.count is not None else [])
    elif isinstance(stmt, StoreIR):
        return [stmt.array] + _expr_bindings(stmt.index) + _expr_bindings(stmt.value)
    elif isinstance(stmt, (IfIR, WhileIR)):
        expr = stmt.test
    else:
        return []
    if isinstance(stmt, SetIR):
        return [stmt.binding] + _expr_bindings(expr)
    return _expr_bindings(expr)


class _Checker:
    """Canonical C-side expression checker re-exported as a test oracle."""

    def __init__(self, functions, structs=None):
        self.functions = functions
        self.structs = structs or {}
        self.scopes: list[tuple[dict[str, str], dict[str, str]]] = [({}, {})]
        self.return_type: str | None = None
        self.problems: list[str] = []
        self.where = "entry"

    def _env(self) -> tuple[dict[str, str], dict[str, str]]:
        variables: dict[str, str] = {}
        types: dict[str, str] = {}
        for names, kinds in self.scopes:
            variables.update(names)
            types.update(kinds)
        return variables, types

    def _type_of(self, source: str, node, *, boolean: bool = False,
                 expected: str | None = None, statement_call: bool = False) -> str:
        variables, types = self._env()
        found: list[str] = []
        # M2-UX28: a struct position is checked by the C path's own
        # ``struct_expected`` rule, so the oracle answers with ``struct:Name``
        # for a whole value exactly as it always did for a struct variable.
        struct_expected = None
        if expected is not None:
            struct_expected = (expected if struct_details(expected) is not None
                               else (struct_code(expected)
                                     if expected not in SCALAR_TYPES else None))
        expression(source, node, variables, boolean=boolean,
                   functions=self.functions, variable_types=types,
                   expected_type=None if struct_expected else expected,
                   type_out=found, structs=self.structs,
                   struct_expected=struct_expected, statement_call=statement_call)
        return found[0]

    def _expect(self, what: str, ir_type, oracle_type: str) -> None:
        if isinstance(ir_type, StructType):
            if struct_details(oracle_type) != ir_type.name:
                self.problems.append(
                    f"{self.where}: {what}: IR struct {ir_type.name} != C "
                    f"checker {oracle_type}")
            return
        expected = "bool" if oracle_type == "boolean" else oracle_type
        if ir_type.value != expected:
            self.problems.append(
                f"{self.where}: {what}: IR {ir_type.value} != C checker {oracle_type}")

    def compare(self, nodes: list, statements: tuple) -> None:
        if len(nodes) != len(statements):
            self.problems.append(
                f"{self.where}: {len(nodes)} source statements != "
                f"{len(statements)} IR statements")
            return
        for node, stmt in zip(nodes, statements):
            self.where = f"line {node.line}"
            tag = node.tag
            if tag == "print" and "length" in node.attrs:
                if not isinstance(stmt, PrintBytesIR):
                    self.problems.append(f"{self.where}: bytes print not PrintBytesIR")
                    continue
                if not isinstance(stmt.buffer.type, BytesType):
                    self.problems.append(f"{self.where}: bytes print buffer not BytesType")
                self._expect("print length", stmt.length.type,
                             self._type_of(node.attrs["length"], node))
            elif tag == "print" and "value" in node.attrs:
                if not isinstance(stmt, PrintValueIR):
                    self.problems.append(f"{self.where}: print value not PrintValueIR")
                    continue
                self._expect(f"print {node.attrs['value']!r}", stmt.value.type,
                             self._type_of(node.attrs["value"], node))
            elif tag == "let" and isinstance(stmt, StructDeclIR):
                declared = node.attrs["type"]
                self.scopes[-1][0][node.attrs["name"]] = node.attrs["name"]
                self.scopes[-1][1][node.attrs["name"]] = struct_code(declared)
                if not isinstance(stmt.binding.type, StructType):
                    self.problems.append(f"{self.where}: struct let not StructType")
                elif stmt.binding.type.name != declared:
                    self.problems.append(f"{self.where}: struct let type mismatch")
            elif tag == "let" and node.attrs.get("type") == "bytes":
                if (not isinstance(stmt, ArrayDeclIR)
                        or not isinstance(stmt.binding.type, BytesType)):
                    self.problems.append(f"{self.where}: bytes let not ArrayDeclIR(BytesType)")
                    continue
                if stmt.binding.type.length != int(node.attrs["length"]):
                    self.problems.append(f"{self.where}: bytes let length mismatch")
                names, kinds = self._env()
                if "count" in node.attrs:
                    count_name = node.attrs["count"]
                    if count_name not in kinds:
                        self.problems.append(
                            f"{self.where}: count target {count_name!r} not declared before")
                    elif kinds[count_name] != "u64":
                        self.problems.append(
                            f"{self.where}: count target {count_name!r} is not u64")
                    if stmt.count is None or stmt.count.name != count_name:
                        self.problems.append(
                            f"{self.where}: bytes let count binding missing or wrong")
                    elif stmt.count.type.value != "u64":
                        self.problems.append(f"{self.where}: bytes let count not u64")
                elif stmt.count is not None:
                    self.problems.append(
                        f"{self.where}: bytes let carries an unexpected count binding")
                self.scopes[-1][0][node.attrs["name"]] = node.attrs["name"]
                self.scopes[-1][1][node.attrs["name"]] = bytes_code(int(node.attrs["length"]))
            elif tag == "let":
                if not isinstance(stmt, LetIR):
                    self.problems.append(f"{self.where}: let not LetIR")
                    continue
                oracle = self._type_of(node.attrs["value"], node,
                                       expected=node.attrs.get("type"))
                self._expect(f"let {node.attrs['name']!r}", stmt.value.type, oracle)
                self.scopes[-1][0][node.attrs["name"]] = node.attrs["name"]
                self.scopes[-1][1][node.attrs["name"]] = oracle
            elif tag == "input":
                if not isinstance(stmt, InputIR):
                    self.problems.append(f"{self.where}: input not InputIR")
                    continue
                declared = node.attrs["type"]
                if stmt.binding.type.value != declared:
                    self.problems.append(f"{self.where}: input type mismatch")
                ok_name = node.attrs.get("ok")
                if ok_name is not None:
                    names, kinds = self._env()
                    if ok_name not in kinds:
                        self.problems.append(
                            f"{self.where}: input ok target {ok_name!r} not declared before")
                    elif kinds[ok_name] != "bool":
                        self.problems.append(
                            f"{self.where}: input ok target {ok_name!r} is not bool")
                    if stmt.ok is None or stmt.ok.name != ok_name:
                        self.problems.append(
                            f"{self.where}: input ok binding missing or wrong")
                    elif stmt.ok.type.value != "bool":
                        self.problems.append(f"{self.where}: input ok not bool")
                elif stmt.ok is not None:
                    self.problems.append(
                        f"{self.where}: input ok should be absent")
                self.scopes[-1][0][node.attrs["name"]] = node.attrs["name"]
                self.scopes[-1][1][node.attrs["name"]] = declared
            elif tag == "read":
                if not isinstance(stmt, ReadIR):
                    self.problems.append(f"{self.where}: read not ReadIR")
                    continue
                if not isinstance(stmt.buffer.type, BytesType):
                    self.problems.append(f"{self.where}: read buffer not BytesType")
                if stmt.count.type.value != "u64":
                    self.problems.append(f"{self.where}: read count not u64")
                if "arg" in node.attrs:
                    if stmt.arg != int(node.attrs["arg"]):
                        self.problems.append(f"{self.where}: read arg mismatch")
                    if stmt.mode is not None:
                        self.problems.append(f"{self.where}: read arg mode should be absent")
                else:
                    if stmt.arg is not None:
                        self.problems.append(f"{self.where}: read arg should be absent")
                    if stmt.mode != node.attrs["mode"]:
                        self.problems.append(f"{self.where}: read mode mismatch")
                if "eof" in node.attrs:
                    if stmt.eof is None or stmt.eof.type.value != "bool":
                        self.problems.append(f"{self.where}: read eof not bool")
                elif stmt.eof is not None:
                    self.problems.append(f"{self.where}: read eof should be absent")
            elif tag == "array":
                self.scopes[-1][0][node.attrs["name"]] = node.attrs["name"]
                self.scopes[-1][1][node.attrs["name"]] = array_code(
                    element_code(node.attrs["type"]), int(node.attrs["length"]))
            elif tag == "store":
                if not isinstance(stmt, StoreIR):
                    self.problems.append(f"{self.where}: store not StoreIR")
                    continue
                _, types = self._env()
                if is_bytes_kind(types[node.attrs["name"]]):
                    self._expect("store index", stmt.index.type,
                                 self._type_of(node.attrs["index"], node))
                    self._expect("store value", stmt.value.type,
                                 self._type_of(node.attrs["value"], node,
                                               expected="u64"))
                    continue
                element = array_details(types[node.attrs["name"]])[0]
                oracle = self._type_of(
                    f"{node.attrs['name']}[{node.attrs['index']}]", node,
                    expected=element)
                self._expect("store index", stmt.index.type, oracle)
                self._expect("store value", stmt.value.type,
                             self._type_of(node.attrs["value"], node,
                                           expected=element))
            elif tag == "set" and isinstance(stmt, ArraySetFieldIR):
                base, index, field = set_target(node)
                _, types = self._env()
                struct_name = array_details(types[base])[0].split(":", 1)[1]
                field_type = self.structs[struct_name].member_type(field)
                self._expect(f"set {node.attrs['name']!r}", stmt.value.type,
                             self._type_of(node.attrs["value"], node,
                                           expected=field_type))
                self._expect(f"index {index!r}", stmt.index.type,
                             self._type_of(index, node))
            elif tag == "set" and isinstance(stmt, SetFieldIR):
                base, field = node.attrs["name"].split(".", 1)
                _, types = self._env()
                struct_name = struct_details(types[base])
                field_type = self.structs[struct_name].member_type(field)
                self._expect(f"set {node.attrs['name']!r}", stmt.value.type,
                             self._type_of(node.attrs["value"], node,
                                           expected=field_type))
            elif tag == "set":
                if not isinstance(stmt, SetIR):
                    self.problems.append(f"{self.where}: set not SetIR")
                    continue
                _, types = self._env()
                self._expect(f"set {node.attrs['name']!r}", stmt.value.type,
                             self._type_of(node.attrs["value"], node,
                                           expected=types[node.attrs["name"]]))
            elif tag == "if":
                if not isinstance(stmt, IfIR):
                    self.problems.append(f"{self.where}: if not IfIR")
                    continue
                self._type_of(node.attrs["test"], node, boolean=True)
                self._expect("if test", stmt.test.type, "boolean")
                has_else = bool(node.children and node.children[-1].tag == "else")
                body = node.children[:-1] if has_else else node.children
                self.scopes.append(({}, {}))
                self.compare(body, stmt.body)
                self.scopes.pop()
                if has_else:
                    self.scopes.append(({}, {}))
                    self.compare(node.children[-1].children, stmt.alternative)
                    self.scopes.pop()
            elif tag == "repeat":
                if not isinstance(stmt, RepeatIR):
                    self.problems.append(f"{self.where}: repeat not RepeatIR")
                    continue
                self.scopes.append(({}, {}))
                if node.source_tag == "for":
                    self.scopes[-1][0][node.attrs["name"]] = node.attrs["name"]
                    self.scopes[-1][1][node.attrs["name"]] = "u64"
                self.compare(node.children, stmt.body)
                self.scopes.pop()
            elif tag == "while":
                if not isinstance(stmt, WhileIR):
                    self.problems.append(f"{self.where}: while not WhileIR")
                    continue
                self._type_of(node.attrs["test"], node, boolean=True)
                self._expect("while test", stmt.test.type, "boolean")
                self.scopes.append(({}, {}))
                self.compare(node.children, stmt.body)
                self.scopes.pop()
            elif tag == "call":
                if not isinstance(stmt, CallStmtIR):
                    self.problems.append(f"{self.where}: call not CallStmtIR")
                    continue
                self._expect("call", stmt.value.type,
                             self._type_of(node.attrs["value"], node,
                                           statement_call=True))
            elif tag == "return":
                if not isinstance(stmt, ReturnIR):
                    self.problems.append(f"{self.where}: return not ReturnIR")
                    continue
                self._expect("return", stmt.value.type,
                             self._type_of(node.attrs["value"], node,
                                           expected=self.return_type))
            elif tag in {"break", "continue", "halt"}:
                expected_class = {"break": BreakIR, "continue": ContinueIR,
                                  "halt": HaltIR}[tag]
                if not isinstance(stmt, expected_class):
                    self.problems.append(f"{self.where}: {tag} node mismatch")


class ExampleTypedIRTests(unittest.TestCase):
    def test_every_example_lowers_with_explicit_types_and_bindings(self):
        for path in _example_paths():
            with self.subTest(example=path.name):
                _, _, program = _example_source(path)
                self.assertEqual(program.source_sha256, hashlib.sha256(
                    path.read_text(encoding="utf-8").encode("utf-8")).hexdigest())
                self.assertGreater(program.budget.estimated_steps, 0)
                self.assertEqual(program.budget.max_runtime_steps, 20000)
                expressions = list(program.expressions())
                for expr in expressions:
                    if isinstance(expr.type, (BytesType, ArrayType)):
                        # A bytes or array reference argument names its binding.
                        self.assertIsInstance(expr, VarIR)
                        continue
                    if isinstance(expr.type, StructType):
                        # A value struct is a typed value, not an integer: one
                        # block of slots named by a variable, a struct array
                        # element, a whole nested member or a call (M2-UX28).
                        self.assertIsInstance(expr, (ArrayFieldIR, ArrayLoadIR,
                                                     CallIR, FieldIR, VarIR))
                        continue
                    self.assertIn(expr.type, ALL_TYPES | {Type.VOID})
                    if expr.type is Type.VOID:
                        self.assertIsInstance(expr, CallIR)
                    if not isinstance(expr, (LiteralIR, VarIR, ArrayLoadIR,
                                             ArrayFieldIR, CallIR, ConvertIR)):
                        self.assertIn(expr.type, (Type.BOOL, Type.U32, Type.U64,
                                                  Type.I32, Type.I64))
                    for child in expr.children():
                        self.assertIsInstance(child, ExprIR)
                bindings = list(program.bindings())
                self.assertEqual(len({id(b) for b in bindings}), len(bindings))
                ids = [b.id for b in bindings]
                self.assertEqual(len(ids), len(set(ids)))
                for binding in bindings:
                    self.assertIn(binding.kind, {"param", "local", "array", "index", "bytes"})
                    if isinstance(binding.type, BytesType):
                        if binding.kind == "param":
                            self.assertIsNone(binding.type.length)
                        else:
                            self.assertTrue(1 <= binding.type.length <= MAX_BYTES_LENGTH)
                    if isinstance(binding.type, ArrayType):
                        element = binding.type.element
                        if isinstance(element, StructType):
                            self.assertTrue(1 <= len(element.fields) <= 8)
                        else:
                            self.assertIn(element, ALL_TYPES - {Type.BOOL})
                        if binding.type.length is None:
                            self.assertEqual(binding.kind, "param")
                        else:
                            self.assertTrue(1 <= binding.type.length <= 65536)

    def test_canonical_c_types_match_every_checked_expression(self):
        for path in _example_paths():
            with self.subTest(example=path.name):
                source, natural, program = _example_source(path)
                parsed = parse(source, target=natural)
                checker = _Checker(parsed.functions, parsed.structs)
                checker.compare(parsed.statements, program.entry)
                functions = {function.name: function for function in program.functions}
                for name, definition in parsed.functions.items():
                    checker = _Checker(parsed.functions, parsed.structs)
                    checker.scopes = [({p: p for p in definition.params},
                                       dict(definition.param_types))]
                    checker.return_type = definition.return_type
                    checker.where = f"function {name}"
                    checker.compare(definition.body, functions[name].body)
                    returned = functions[name].return_type
                    if isinstance(returned, StructType):
                        self.assertEqual(struct_details(definition.return_type),
                                         returned.name)
                    else:
                        self.assertEqual(returned.value, definition.return_type)
                self.assertEqual(checker.problems, [], "\n".join(checker.problems))

    def test_references_resolve_to_nearest_enclosing_declaration(self):
        for path in _example_paths():
            with self.subTest(example=path.name):
                _, _, program = _example_source(path)
                declared = {binding.id: binding for binding in program.bindings()}
                declared_objects = {id(binding) for binding in declared.values()}
                for stmt in program.statements():
                    own = stmt.binding if isinstance(stmt, LetIR) else None
                    for binding in _statement_references(stmt):
                        self.assertIn(id(binding), declared_objects)
                        self.assertIn(binding.scope_id, stmt.scope)
                        same_name = [b for b in declared.values()
                                     if b.name == binding.name and b is not own
                                     and b.scope_id in stmt.scope]
                        # Every reference binds to a declaration; when several
                        # declarations share a name, no nearer one is visible
                        # (a <let> initializer cannot see its own new binding).
                        nearest = max(same_name,
                                      key=lambda b: stmt.scope.index(b.scope_id),
                                      default=None)
                        if binding.kind != "index":
                            self.assertIs(binding, nearest)
                    if isinstance(stmt, (LetIR, InputIR, ArrayDeclIR)):
                        self.assertEqual(stmt.binding.scope_id, stmt.scope[-1])
                        self.assertEqual(stmt.binding.pos, stmt.pos)

    def test_shadowing_creates_distinct_bindings(self):
        _, _, program = _example_source(EXAMPLES / "block-locals.html")
        declarations = [binding for binding in program.bindings()
                        if binding.name == "x"]
        self.assertGreaterEqual(len(declarations), 2)
        self.assertEqual(len({b.id for b in declarations}), len(declarations))
        self.assertEqual(len({b.scope_id for b in declarations}), len(declarations))
        # Both the outer and the shadowing declaration are actually referenced,
        # so lowering did not collapse one into the other.
        referenced = {expr.binding.id for expr in program.expressions()
                      if isinstance(expr, VarIR) and expr.binding.name == "x"}
        self.assertTrue({b.id for b in declarations} <= referenced)

    def test_function_and_entry_scopes_stay_isolated(self):
        for path in _example_paths():
            with self.subTest(example=path.name):
                source, natural, program = _example_source(path)
                parsed = parse(source, target=natural)
                if not parsed.functions:
                    continue
                function_bindings = {id(b) for function in program.functions
                                     for b in function.params}
                function_bindings |= {
                    id(node.binding) for function in program.functions
                    for node in _statements(function.body)
                    if isinstance(node, (LetIR, ArrayDeclIR))
                }
                entry_bindings = {
                    id(node.binding)
                    for node in _statements(program.entry)
                    if isinstance(node, (LetIR, ArrayDeclIR))
                }
                entry_bindings |= {id(node.index) for node in _statements(program.entry)
                                   if isinstance(node, RepeatIR) and node.index}
                self.assertFalse(function_bindings & entry_bindings,
                                 f"{path.name}: function locals leak into entry scope")

    def test_loops_carry_trip_counts_and_work_weights(self):
        _, _, program = _example_source(EXAMPLES / "math-kernel.html")
        repeat = next(stmt for stmt in program.statements()
                      if isinstance(stmt, RepeatIR))
        self.assertEqual(repeat.count, 3)
        self.assertEqual(repeat.weight, 1)
        body_print = next(stmt for stmt in repeat.body
                          if isinstance(stmt, PrintValueIR))
        self.assertEqual(body_print.weight, 3)
        _, _, array_program = _example_source(EXAMPLES / "array-kernel.html")
        while_stmt = next(stmt for stmt in array_program.statements()
                          if isinstance(stmt, WhileIR))
        self.assertEqual(while_stmt.max_iterations, 4)
        guarded = [stmt for stmt in array_program.statements()
                   if isinstance(stmt, StoreIR)]
        self.assertTrue(any(stmt.bounds is BoundsRule.RUNTIME_CHECKED
                            and stmt.fault is FaultRule.ARRAY_BOUNDS
                            for stmt in guarded))
        self.assertTrue(any(stmt.bounds is BoundsRule.STATIC_IN_RANGE
                            for stmt in guarded))
        stores = [stmt for stmt in array_program.statements()
                  if isinstance(stmt, StoreIR)]
        self.assertTrue(stores)
        for store in stores:
            self.assertIs(store.fault, FaultRule.ARRAY_BOUNDS)
            self.assertIn(store.bounds, (BoundsRule.STATIC_IN_RANGE,
                                         BoundsRule.RUNTIME_CHECKED))

    def test_wrap_fault_and_conversion_metadata(self):
        source = (
            '<kernel><onboot>'
            '<let name="a" type="u32" value="4294967295"/>'
            '<let name="b" type="i32" value="-2147483648"/>'
            '<print value="a + 1"/>'
            '<print value="b + 1"/>'
            '<print value="b / i32(-1)"/>'
            '<print value="b % i32(-1)"/>'
            '<print value="a &lt;&lt; 32"/>'
            '<print value="i32(a)"/>'
            '<print value="u64(a)"/>'
            '<print value="i64(b)"/>'
            '<print value="u64(i64(-1))"/>'
            '<halt/></onboot></kernel>'
        )
        program = lower(source)
        binary = [expr for expr in program.expressions() if isinstance(expr, BinaryIR)]
        add_u32 = next(expr for expr in binary if expr.op is BinaryOp.ADD
                       and expr.type is Type.U32)
        self.assertIs(add_u32.overflow, OverflowRule.UNSIGNED_WRAP)
        add_i32 = next(expr for expr in binary if expr.op is BinaryOp.ADD
                       and expr.type is Type.I32)
        self.assertIs(add_i32.overflow, OverflowRule.SIGNED_TWOS_COMPLEMENT)
        div_i32 = next(expr for expr in binary if expr.op is BinaryOp.DIV)
        self.assertIs(div_i32.fault, FaultRule.DIVIDE_BY_ZERO)
        self.assertIs(div_i32.overflow, OverflowRule.SIGNED_MIN_DIV)
        mod_i32 = next(expr for expr in binary if expr.op is BinaryOp.MOD)
        self.assertIs(mod_i32.overflow, OverflowRule.SIGNED_MIN_MOD)
        shift = next(expr for expr in binary if expr.op is BinaryOp.SHL)
        self.assertIs(shift.shift, ShiftRule.OVERSHIFT_ZERO)
        conversions = {expr.source_type: expr.rule for expr in program.expressions()
                       if isinstance(expr, ConvertIR) and expr.type is Type.I32}
        self.assertIs(conversions[Type.U32], ConversionRule.BIT_REINTERPRET)
        to_u64 = {expr.source_type: expr.rule for expr in program.expressions()
                  if isinstance(expr, ConvertIR) and expr.type is Type.U64}
        self.assertIs(to_u64[Type.U32], ConversionRule.ZERO_EXTEND)
        self.assertIs(to_u64[Type.I64], ConversionRule.UNSIGNED_WRAP)
        to_i64 = next(expr for expr in program.expressions()
                       if isinstance(expr, ConvertIR) and expr.type is Type.I64)
        self.assertIs(to_i64.rule, ConversionRule.SIGN_EXTEND)

    def test_immutable_and_reproducible(self):
        source = (EXAMPLES / "signed-bits-kernel.html").read_text(encoding="utf-8")
        first = lower(source, target="kernel")
        second = lower(source, target="kernel")
        self.assertEqual(first, second)
        with self.assertRaises(FrozenInstanceError):
            first.entry[0].weight = 99  # type: ignore[misc]
        expr = next(first.expressions())
        with self.assertRaises(FrozenInstanceError):
            expr.type = Type.U64  # type: ignore[misc]


class TargetContractTests(unittest.TestCase):
    def test_privileges_are_recorded_per_target(self):
        kernel = lower((EXAMPLES / "kernel.html").read_text(encoding="utf-8"))
        self.assertIs(kernel.target, Target.KERNEL)
        self.assertEqual(kernel.privilege.ring, "ring0")
        self.assertEqual(kernel.privilege.abi, "kernel_main(void)")
        self.assertIsNone(kernel.privilege.report_budget)
        linux = lower((EXAMPLES / "human-agent-program.html").read_text(encoding="utf-8"),
                      target="linux")
        self.assertEqual(linux.privilege.ring, "host-user")
        self.assertEqual(linux.privilege.abi, "int main(void)")
        user_source = (EXAMPLES / "user-programs/html-u64-report.html").read_text(encoding="utf-8")
        user = lower(user_source, target="user")
        self.assertEqual(user.privilege.ring, "ring3")
        # Reports stream under the mandatory x2APIC CPU-time limit (owner
        # decision 2026-12-31): no fixed report count on Ring3.
        self.assertIsNone(user.privilege.report_budget)
        self.assertEqual(user.privilege.text_byte_limit, 95)

    def test_target_rules_match_the_c_backend(self):
        program_root = (EXAMPLES / "human-agent-program.html").read_text(encoding="utf-8")
        with self.assertRaises(CompileError):
            compile_html(program_root, target="kernel")
        with self.assertRaises(CompileError):
            lower(program_root, target="kernel")
        halted = '<kernel><onboot><print>x</print><halt code="3"/></onboot></kernel>'
        with self.assertRaises(CompileError):
            compile_html(halted, target="kernel")
        with self.assertRaises(CompileError):
            lower(halted, target="kernel")
        unbounded = ('<program><main><print>x</print>'
                     '<let name="n" value="1"/><halt/></main></program>')
        with self.assertRaises(CompileError):
            lower(unbounded, target="user")
        wide_user_text = ('<program><main><let name="n" value="1"/>'
                          '<print value="n"/><halt/></main></program>')
        good = lower(wide_user_text, target="user")
        self.assertIsNone(good.privilege.report_budget)

    def test_user_program_examples_lower_under_user_target(self):
        for path in sorted((EXAMPLES / "user-programs").glob("*.html")):
            with self.subTest(example=path.name):
                source = path.read_text(encoding="utf-8")
                try:
                    compile_html(source, target="user")
                except CompileError:
                    continue  # documented rejection fixtures live beside these
                program = lower(source, target="user")
                self.assertIs(program.privilege.target, Target.RING3)
                for stmt in program.statements():
                    if isinstance(stmt, PrintTextIR):
                        payload = stmt.payload
                        self.assertLessEqual(len(payload), 96)
                        self.assertTrue(all(32 <= byte <= 126 or byte in (10,)
                                            for byte in payload))
                        self.assertEqual(payload, (stmt.text + "\n").encode("utf-8"))

    def test_library_bundle_lowers_to_typed_ir(self):
        app = (EXAMPLES / "libraries-app.html").read_text(encoding="utf-8")
        library = (EXAMPLES / "libraries/math.html").read_text(encoding="utf-8")
        bundled = bundle(app, [library], target="linux")
        program = lower(bundled, target="linux")
        self.assertEqual(sorted(function.name for function in program.functions),
                         ["square", "sum_squares"])
        self.assertEqual(_Interpreter(program).run(), "25\n")


class RejectionParityTests(unittest.TestCase):
    BODIES = (
        '<let name="a" type="u32" value="1"/><let name="b" type="u64" value="2"/>'
        '<print value="a + b"/>',
        '<function name="f" params="x:u32" returns="u32"><return value="x"/></function>'
        '<let name="b" value="1"/><print value="f(b)"/>',
        '<print value="missing"/>',
        '<array name="a" type="u64" length="2"/><print value="a"/>',
        '<let name="a" type="u32" value="4294967296"/><print value="a"/>',
        '<let name="a" type="u32" value="-1"/><print value="a"/>',
        '<array name="a" type="u64" length="2"/><store name="a" index="2" value="1"/>',
        '<print value="1 == 1"/>',
        '<let name="a" type="i32" value="1"/><print value="a &amp; 1"/>',
        '<print value="not 1"/>',
        '<print value="1 / 0"/>',
        '<function name="f" params="n:u64" returns="u64">'
        '<return value="f(n)"/></function><print value="f(1)"/>',
        '<function name="a" params="" returns="u64"><return value="b()"/></function>'
        '<function name="b" params="" returns="u64"><return value="a()"/></function>'
        '<print value="a()"/>',
    )

    def test_both_front_ends_reject_the_same_sources(self):
        for body in self.BODIES:
            source = f'<kernel arch="x86_64"><onboot>{body}<halt/></onboot></kernel>'
            with self.subTest(body=body):
                with self.assertRaises(CompileError):
                    compile_html(source)
                with self.assertRaises(CompileError):
                    lower(source)


class SemanticsParityTests(unittest.TestCase):
    def test_ir_evaluation_matches_native_verified_stdout(self):
        for name, expected in NATIVE_VERIFIED_OUTPUT.items():
            path = EXAMPLES / name
            with self.subTest(example=name):
                source, target, program = _example_source(path)
                self.assertEqual(_Interpreter(program).run(), expected)

    def test_fault_semantics_match_the_native_markers(self):
        divide = ('<kernel><onboot><let name="z" type="u32" value="0"/>'
                  '<print>before</print><print value="10 / z"/><halt/></onboot></kernel>')
        program = lower(divide)
        with self.assertRaises(_Fault) as caught:
            _Interpreter(program).run()
        self.assertEqual(caught.exception.marker, "HTMLK_DIVIDE_BY_ZERO")
        bounds = ('<kernel><onboot><array name="a" type="u64" length="2"/>'
                  '<let name="i" type="u64" value="3"/>'
                  '<print value="a[i]"/><halt/></onboot></kernel>')
        with self.assertRaises(_Fault) as caught:
            _Interpreter(lower(bounds)).run()
        self.assertEqual(caught.exception.marker, "HTMLK_ARRAY_BOUNDS")

    def test_signed_division_wrap_and_remainder_sign(self):
        source = ('<kernel><onboot><print value="i32(-2147483648) / i32(-1)"/>'
                  '<print value="i32(-2147483648) % i32(-1)"/>'
                  '<print value="i32(-17) % i32(5)"/>'
                  '<print value="i32(17) % i32(-5)"/>'
                  '<halt/></onboot></kernel>')
        self.assertEqual(_Interpreter(lower(source)).run(),
                         "-2147483648\n0\n-2\n2\n")

    @unittest.skipUnless(shutil.which("gcc"), "host gcc unavailable for native cross-check")
    def test_linux_native_crosscheck_when_gcc_is_available(self):
        """Same inputs through the unchanged C backend on a real host CPU."""
        with tempfile.TemporaryDirectory(prefix="htmlk-ir-crosscheck-") as directory:
            work = Path(directory)
            for name, expected in NATIVE_VERIFIED_OUTPUT.items():
                with self.subTest(example=name):
                    source = (EXAMPLES / name).read_text(encoding="utf-8")
                    c_path = work / (name.replace(".html", ".c"))
                    binary = work / (name.replace(".html", ""))
                    c_path.write_text(compile_html(source, target="linux"),
                                      encoding="utf-8")
                    build = subprocess.run(
                        ["gcc", "-std=c11", "-O0", str(c_path), "-o", str(binary)],
                        capture_output=True, text=True, timeout=60)
                    if build.returncode:
                        self.fail(f"gcc failed for {name}: {build.stderr}")
                    run = subprocess.run([str(binary)], capture_output=True,
                                         text=True, timeout=10)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(run.stdout, expected)
                    self.assertEqual(run.stdout, _Interpreter(
                        lower(source, target="linux")).run())


# --------------------------------------------------------------------------
# Reference evaluator: test oracle only, never a backend or native artifact.
# --------------------------------------------------------------------------

class _Fault(Exception):
    def __init__(self, marker: str) -> None:
        super().__init__(marker)
        self.marker = marker


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value: int) -> None:
        self.value = value


class _Halt(Exception):
    pass


def _wrap(type_: Type, value: int) -> int:
    bits = type_.width
    value %= 1 << bits
    if type_.signed and value >= 1 << (bits - 1):
        value -= 1 << bits
    return value


def _trunc_divmod(a: int, b: int) -> tuple[int, int]:
    quotient = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        quotient = -quotient
    return quotient, a - quotient * b


class _Interpreter:
    def __init__(self, program: ProgramIR) -> None:
        self.program = program
        self.output: list[str] = []
        self.values: dict[int, int | bool] = {}
        self.arrays: dict[int, list[int]] = {}
        self.structs: dict[int, list[int]] = {}

    def run(self) -> str:
        try:
            self._block(self.program.entry)
        except _Halt:
            pass
        return "".join(self.output)

    def _block(self, statements: tuple) -> None:
        for statement in statements:
            self._exec(statement)

    def _exec(self, statement) -> None:
        if isinstance(statement, PrintTextIR):
            self.output.append(statement.text + "\n")
        elif isinstance(statement, PrintValueIR):
            self.output.append(f"{self._eval(statement.value)}\n")
        elif isinstance(statement, LetIR):
            value = self._eval(statement.value)
            if isinstance(statement.binding.type, StructType):
                self.structs[statement.binding.id] = list(value)
            else:
                self.values[statement.binding.id] = value
        elif isinstance(statement, CallStmtIR):
            self._eval(statement.value)
        elif isinstance(statement, ArrayDeclIR):
            length = statement.binding.type.length
            element = statement.binding.type.element
            if isinstance(element, StructType):
                # One slot block per element, every field zero.
                self.arrays[statement.binding.id] = [
                    [0] * len(element.fields) for _ in range(length)]
            else:
                self.arrays[statement.binding.id] = [0] * length
        elif isinstance(statement, StructDeclIR):
            fields = len(statement.binding.type.fields)
            self.structs[statement.binding.id] = [0] * fields
        elif isinstance(statement, SetFieldIR):
            value = self._eval(statement.value)
            self.structs[statement.binding.id][statement.index] = value
        elif isinstance(statement, ArraySetFieldIR):
            index = self._eval(statement.index)
            target = self.arrays[statement.array.id]
            if index < 0 or index >= len(target):
                raise _Fault("HTMLK_ARRAY_BOUNDS")
            target[index][statement.field_index] = self._eval(statement.value)
        elif isinstance(statement, StoreIR):
            index = self._eval(statement.index)
            target = self.arrays[statement.array.id]
            if index < 0 or index >= len(target):
                raise _Fault("HTMLK_ARRAY_BOUNDS")
            target[index] = self._eval(statement.value)
        elif isinstance(statement, SetIR):
            self.values[statement.binding.id] = self._eval(statement.value)
        elif isinstance(statement, IfIR):
            branch = statement.body if self._eval(statement.test) else statement.alternative
            self._block(branch)
        elif isinstance(statement, RepeatIR):
            for offset in range(statement.count):
                if statement.index is not None:
                    self.values[statement.index.id] = (statement.first or 0) + offset
                try:
                    self._block(statement.body)
                except _Continue:
                    continue
                except _Break:
                    break
        elif isinstance(statement, WhileIR):
            for _ in range(statement.max_iterations):
                if not self._eval(statement.test):
                    break
                try:
                    self._block(statement.body)
                except _Continue:
                    continue
                except _Break:
                    break
        elif isinstance(statement, BreakIR):
            raise _Break
        elif isinstance(statement, ContinueIR):
            raise _Continue
        elif isinstance(statement, ReturnIR):
            raise _Return(self._eval(statement.value))  # type: ignore[arg-type]
        elif isinstance(statement, HaltIR):
            raise _Halt
        else:  # pragma: no cover - exhaustive statement union
            raise AssertionError(f"unhandled statement {statement}")

    def _eval(self, expr: ExprIR):
        if isinstance(expr, LiteralIR):
            return expr.value
        if isinstance(expr, VarIR):
            if isinstance(expr.binding.type, StructType):
                # A struct value is copied when it is passed, like C does.
                return list(self.structs[expr.binding.id])
            return self.values[expr.binding.id]
        if isinstance(expr, ArrayFieldIR):
            index = self._eval(expr.index)
            target = self.arrays[expr.array.id]
            if index < 0 or index >= len(target):
                raise _Fault("HTMLK_ARRAY_BOUNDS")
            return target[index][expr.field_index]
        if isinstance(expr, FieldIR):
            return self.structs[expr.binding.id][expr.index]
        if isinstance(expr, ArrayLoadIR):
            index = self._eval(expr.index)
            target = self.arrays[expr.array.id]
            if index < 0 or index >= len(target):
                raise _Fault("HTMLK_ARRAY_BOUNDS")
            return target[index]
        if isinstance(expr, CallIR):
            function = self.program.function(expr.name)
            for binding, argument in zip(function.params, expr.args):
                if isinstance(binding.type, ArrayType):
                    # An array reference parameter aliases the caller's array.
                    self.arrays[binding.id] = self.arrays[argument.binding.id]
                elif isinstance(binding.type, StructType):
                    self.structs[binding.id] = list(self._eval(argument))
                else:
                    self.values[binding.id] = self._eval(argument)
            try:
                self._block(function.body)
            except _Return as returned:
                return returned.value
            if function.return_type is Type.VOID:
                return 0
            raise AssertionError(f"function {expr.name} returned without <return>")
        if isinstance(expr, ConvertIR):
            return _wrap(expr.type, self._eval(expr.argument))  # type: ignore[arg-type]
        if isinstance(expr, UnaryIR):
            value = self._eval(expr.operand)
            if expr.op.value == "neg":
                return _wrap(expr.type, -value)
            if expr.op.value == "pos":
                return value
            return _wrap(expr.type, ~value)
        if isinstance(expr, BinaryIR):
            left = self._eval(expr.left)
            right = self._eval(expr.right)
            if expr.op in (BinaryOp.DIV, BinaryOp.MOD):
                if right == 0:
                    raise _Fault("HTMLK_DIVIDE_BY_ZERO")
                quotient, remainder = _trunc_divmod(left, right)
                return _wrap(expr.type, quotient if expr.op is BinaryOp.DIV
                             else remainder)
            if expr.op in (BinaryOp.SHL, BinaryOp.SHR):
                if right >= expr.type.width:
                    return 0
                return _wrap(expr.type, left << right if expr.op is BinaryOp.SHL
                             else left >> right)
            if expr.op is BinaryOp.ADD:
                return _wrap(expr.type, left + right)
            if expr.op is BinaryOp.SUB:
                return _wrap(expr.type, left - right)
            if expr.op is BinaryOp.MUL:
                return _wrap(expr.type, left * right)
            if expr.op is BinaryOp.AND:
                return _wrap(expr.type, left & right)
            if expr.op is BinaryOp.OR:
                return _wrap(expr.type, left | right)
            return _wrap(expr.type, left ^ right)
        if isinstance(expr, CompareIR):
            left = self._eval(expr.left)
            right = self._eval(expr.right)
            return {
                "==": left == right, "!=": left != right,
                "<": left < right, "<=": left <= right,
                ">": left > right, ">=": left >= right,
            }[expr.op.value]
        if isinstance(expr, BoolOpIR):
            if expr.op.value == "and":
                for operand in expr.operands:
                    if not self._eval(operand):
                        return False
                return True
            for operand in expr.operands:
                if self._eval(operand):
                    return True
            return False
        if isinstance(expr, NotIR):
            return not self._eval(expr.operand)
        raise AssertionError(f"unhandled expression {expr}")


def _statements(nodes: tuple):
    from compiler.ir import _walk_stmts  # narrow helper reuse inside tests
    return _walk_stmts(nodes)


if __name__ == "__main__":
    unittest.main()
