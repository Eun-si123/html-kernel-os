#!/usr/bin/env python3
"""Random differential fuzz for the N2 direct backend against the C backend.

Each case is a bounded, fixed-seed random HTML Kernel program. It is compiled
twice -- once through the direct x86-64 backend and once through the unchanged C
backend plus ``gcc`` -- and both executables must produce the same stdout, the
same stderr and the same exit status. The generator is biased towards the two
N2.11 lowerings (a register-only function whose leading <let> takes the
parameter, and a one-assignment <if>/<else> in a loop), and the run reports how
many cases actually took them, so a run cannot pass by never exercising the new
code.

Round 2 adds bounded typed scenes beside that scalar core: value structs
(nested fields, copies, whole returns, struct arrays), numeric arrays and
``bytes`` buffers (indexing, reference parameters, aliasing), ``<switch>``
with calls, negative cases and a default, six-parameter functions, signed
``i32``/``i64`` boundary constants and division/modulo edges, and ``bool``
variables, comparisons, parameters and returns. Each scene keeps its own
scope-safe names and same-type expressions so the checker accepts essentially
every program, and ``coverage()`` counts the generated constructs so a run
cannot pass by never reaching them. Slice syntax (``a[0:1]``) is deliberately
not generated: the front end refuses it by design; array and bytes reference
parameters, indexes and raw prints cover the supported sub-range access.

Round 3 re-enables whole-struct ``==``/``!=`` for structs whose leaves include
``bool`` fields (the IR now compares bool slots as 64-bit unsigned after PR
#471), and adds a copy that differs only in its bool slot so the bool-field
comparison is reached directly.

Round 4 adds ``scene_narrowing``: 64<->32-bit conversions (u64 -> u32,
i64 -> i32, u32 -> u64, i32 -> i64) inside and right after if / if-else,
while, for, switch and guard-return tests over values above 2**32, at or
above 2**31 and negative values. It targets the range-fact merge that let a
narrowing conversion skip its truncation in #478; ``coverage()`` counts the
narrowing and widening conversions, the narrowing ones nested in branch or
loop bodies, and those that follow a merged block.

Round 5 adds ``scene_control``: flat sibling ``<elseif>`` chains (two to four
branches, usually closed by an ``<else>``) and ``<break>``/``<continue>``
inside nested bounded ``<repeat>``/``<while>`` loops, in ``<main>`` and in a
function. It also closes the control-flow coverage blind spots found by a
Round 5 audit by combining control flow with the rest of the language: early
``<return>`` inside loops and ``<elseif>`` arms of helper functions,
``<switch>`` inside loops whose ``<case>`` arms end in ``<break>``/``<continue>``,
side-effecting helper calls (an array ``bump``/``flag`` pair) under
short-circuit ``and``/``or`` in ``<elseif>`` and loop guards, struct
temporaries compared in guards, and ``u32``/``i32`` narrowing carried across
loop ``<continue>``/``<break>`` merges. Every ``<break>``/``<continue>`` sits
inside an enclosing loop and is the last statement of its branch or case body,
loop counts include the boundary values 0, 1 and 2, and an outer ``<continue>``
sometimes runs before the counter update so only ``max=`` ends the loop;
``coverage()`` counts the chains, links, breaks, continues, loop/elseif
returns, switch-in-loop and case-arm control, guard calls, guard struct temps
and narrowing control merges so a run cannot pass by never reaching them.

Round 6 adds ``scene_loop_versioning``: every generated program ends with a
bounded leaf loop whose upper bound ``n`` is a runtime ``<input>`` and whose
body stores into an array at ``i``, ``i / D`` or ``i >> s`` before it updates
``i``. It varies the element type (u64/u32), array length, index scale, an
inclusive or exclusive test, the start and stride, and an optional second
array/conditional store, and feeds an ``n`` next to the N2.79 guard threshold
(``D * length``, or ``D * length + 1`` for ``<``: one below, equal, one above,
nearby and the type maximum) on stdin so the fast copy, the slow guard
fallback and the out-of-bounds fault all run. The audit of PR #582 found the
old generator produced zero versioned loops in 900 programs; ``features()``
now hooks ``_version_bounded_loops`` to count the loops the pass actually
rewrote (``versioned_loops``) and the run fails if that count is zero.

This is a build-and-execute check of fixed, repository-owned fixtures generated
in-process; it never runs user input. A mismatch is printed with the seed
needed to reproduce it, and is first shrunk: elements are removed one at a time
(a top-level struct or function, or a statement in <main>, a function body or a
nested block) while the direct and C builds still disagree, for at most
``--shrink-budget`` predicate calls (default 200, 0 disables). The shrunk
program is deterministic, is printed with its size change, and is the one whose
two outputs are shown.
"""
from __future__ import annotations

import argparse
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    ArrayDeclIR, ArrayFieldIR, ArrayLoadIR, ArraySetFieldIR, ArrayType, BinaryIR,
    BinaryOp, BoolOpIR, BreakIR, BytesType, CallIR, CallStmtIR, CompareIR, ContinueIR,
    ConvertIR, FieldIR, IfIR, LetIR, LiteralIR, NotIR, PrintBytesIR, PrintValueIR,
    RepeatIR, ReturnIR, SetFieldIR, SetIR, StoreIR, StructDeclIR, StructType, Type,
    UnaryIR, UnaryOp, WhileIR, lower,
)
from compiler import native_x86  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    CALLER_SAVED_HOMES, _CodeGen, _call_free_body, _make_frame, compile_source,
)

TIMEOUT = 30
CONSTANTS = ("0", "1", "2", "3", "5", "7", "8", "15", "31", "255", "4294967295",
             "11400714819323198485")
COMPARISON_CONSTANTS = ("1", "2", "3", "5", "7", "8", "15", "31")

#: Lowerings the original scalar generator already counts through the codegen
#: hooks. ``coverage()`` adds the Round 2 feature counters beside them.
FEATURE_KEYS = ("selected", "lea", "bits", "shift_xor", "caller_saved", "frameless",
                "coalesced", "entry_frameless")
COVERAGE_KEYS = (
    "struct_defs", "struct_locals", "struct_copies", "struct_reads", "struct_writes",
    "struct_arrays", "struct_compares", "struct_param_functions", "struct_return_functions",
    "struct_param_calls", "struct_return_calls",
    "arrays", "array_loads", "array_stores", "array_ref_functions", "array_ref_calls",
    "bytes_buffers", "bytes_stores", "bytes_prints", "bytes_ref_functions", "bytes_ref_calls",
    "switches", "switch_cases", "switch_defaults", "switch_negative_cases",
    "switch_call_subjects",
    "six_param_functions", "six_arg_calls",
    "signed_boundary_literals", "signed_negations", "signed_division_ops",
    "bool_lets", "bool_sets", "bool_logic", "bool_not", "bool_compares",
    "bool_param_functions", "bool_return_functions", "bool_param_calls", "bool_return_calls",
    "narrowing_conversions", "widening_conversions", "narrowing_in_branches",
    "narrowing_after_branches",
    "elseif_chains", "elseif_links", "break_statements", "continue_statements",
    "loop_returns", "elseif_return_arms", "switch_in_loops",
    "case_break_arms", "case_continue_arms",
    "guard_call_tests", "guard_short_circuit_tests", "guard_struct_temps",
    "narrowing_control_merges",
    "versioned_loops",
)
INT_BOUNDARY_LITERALS = frozenset((-(2 ** 63), 2 ** 63 - 1, -(2 ** 31), 2 ** 31 - 1))


class StructSpec:
    """One declared value struct; fields may name a nested StructSpec."""

    def __init__(self, name: str, fields: list[tuple[str, object]]) -> None:
        self.name = name
        self.fields = fields

    def declaration(self) -> str:
        parts = [f'<struct name="{self.name}">']
        for field, kind in self.fields:
            type_name = kind if isinstance(kind, str) else kind.name
            parts.append(f'<field name="{field}" type="{type_name}"/>')
        parts.append("</struct>")
        return "".join(parts)

    def scalar_leaves(self, prefix: str = "") -> list[tuple[str, str]]:
        leaves: list[tuple[str, str]] = []
        for field, kind in self.fields:
            path = f"{prefix}{field}"
            if isinstance(kind, str):
                leaves.append((path, kind))
            else:
                leaves.extend(kind.scalar_leaves(path + "."))
        return leaves


class Generator:
    """Bounded random programs over the checked subset this backend lowers."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.counters = 0
        self.lets = 0
        self.scene_uid = 0
        #: stdin bytes belonging to the most recently generated program.
        self.input_data = b""

    def zero_divisor(self, names: list[str]) -> str:
        """A divisor that is 0 at runtime without being a rejected literal.

        The checker only rejects an explicit literal ``0`` divisor. A variable
        difference evaluates to 0 at runtime on both backends, and unlike a
        dedicated zero <let> it adds no local to the program being fuzzed, so
        the frameless/register-only coverage the counters track is preserved.
        """
        base = self.rng.choice(names)
        return f"({base} - {base})"

    # -- expressions ------------------------------------------------------
    def atom(self, names: list[str]) -> str:
        rng = self.rng
        if names and rng.random() < 0.45:
            return rng.choice(names)
        return rng.choice(CONSTANTS)

    def arith(self, names: list[str], depth: int = 0) -> str:
        """A numeric expression: never a boolean."""
        rng = self.rng
        if depth >= 2:
            return self.atom(names)
        choice = rng.random()
        if choice < 0.35:
            return self.atom(names)
        if choice < 0.7:
            operator = rng.choice(["+", "-", "*", "^", "&", "|", ">>", "<<"])
            return f"({self.arith(names, depth + 1)} {operator} {self.atom(names)})"
        if choice < 0.8:
            return f"({self.atom(names)} / ({self.atom(names)} | 1))"
        if choice < 0.9:
            return f"({self.atom(names)} % ({self.atom(names)} | 1))"
        if names and rng.random() < 0.25:
            # Unguarded by design: a runtime zero divisor is a fault both
            # backends must report identically, so this arm checks fault parity
            # too. Keep the arm rare: a fault ends the run, so most programs
            # must still run to completion for the rest of their body to be
            # compared.
            operator = rng.choice(["/", "%"])
            return f"({self.atom(names)} {operator} {self.zero_divisor(names)})"
        return self.atom(names)

    def boolean(self, names: list[str], depth: int = 0) -> str:
        """A condition the language accepts in <if>/<while>."""
        rng = self.rng
        choice = rng.random()
        if choice < 0.55 or depth >= 1:
            operator = rng.choice(["==", "!=", "<", ">", "<=", ">="])
            return (f"({self.arith(names, 1)}) {operator} "
                    f"{rng.choice(COMPARISON_CONSTANTS)}")
        if choice < 0.8:
            joiner = "and" if rng.random() < 0.5 else "or"
            return f"({self.boolean(names, depth + 1)} {joiner} {self.boolean(names, depth + 1)})"
        return f"not ({self.boolean(names, depth + 1)})"

    # -- statements -------------------------------------------------------
    def arm_value(self, name: str, names: list[str]) -> str:
        rng = self.rng
        return rng.choice([
            f"{name} + 1", f"{name} - 1", f"{name} * 3", f"{name} ^ 5",
            f"({name} >> 1) + 2", f"{name} * 3 + 1", f"{name} * 5",
            f"({name} >> 2) ^ {rng.choice(COMPARISON_CONSTANTS)}", f"{name} + {name}",
            f"({name} + {self.atom(names)})",
        ])

    def fresh_let(self) -> str:
        name = f"t{self.lets}"
        self.lets += 1
        return name

    def statements(self, names: list[str], depth: int, *, prints: bool = False) -> list[str]:
        """Statements in one lexical scope; ``names`` is this scope's live list.

        Callers pass a private copy per nested block, so a <let> inside a loop
        or branch body never leaks into sibling statements after that block.
        """
        rng = self.rng
        out: list[str] = []
        for _ in range(rng.randint(1, 3)):
            choice = rng.random()
            if choice < 0.25 and names:
                name = rng.choice(names)
                out.append(f'<set name="{name}" value="{self.arith(names)}"/>')
            elif choice < 0.45 and depth < 2:
                out.append(self.loop(names, depth))
            elif choice < 0.6 and depth < 2:
                out.append(self.branch(names, depth, prints=prints))
            elif choice < 0.78 and names:
                # The select pattern: one assignment to the same scalar, both arms.
                name = rng.choice(names)
                out.append(f'<if test="{self.boolean(names)}">'
                           f'<set name="{name}" value="{self.arm_value(name, names)}"/>'
                           f'<else><set name="{name}" value="{self.arm_value(name, names)}"/>'
                           f"</else></if>")
            elif choice < 0.9:
                # Unique per program, so typed (u32/i32) locals that stay out of
                # ``names`` can never collide with a later u64 <let>.
                new = self.fresh_let()
                if rng.random() < 0.3:
                    type_ = rng.choice(("u32", "i32"))
                    out.append(f'<let name="{new}" type="{type_}" '
                               f'value="{type_}({self.arith(names)})"/>')
                else:
                    out.append(f'<let name="{new}" type="u64" '
                               f'value="{self.arith(names)}"/>')
                    names.append(new)
            elif prints:
                out.append(f'<print value="{self.arith(names)}"/>')
        return out

    def loop(self, names: list[str], depth: int) -> str:
        rng = self.rng
        # A loop body is its own scope: locals declared inside must not leak out.
        body = "".join(self.statements(list(names), depth + 1))
        count = rng.choice([2, 3, 4, 8, 16])
        kind = rng.random()
        if kind < 0.55:
            return f'<repeat times="{count}">{body}</repeat>'
        self.counters += 1
        if kind < 0.8:
            counter = f"i{self.counters}"
            return f'<for name="{counter}" from="0" to="{count}">{body}</for>'
        counter = f"c{self.counters}"
        return (f'<let name="{counter}" value="0"/>'
                f'<while test="{counter} &lt; {count}" max="{count}">'
                f'{body}<set name="{counter}" value="{counter} + 1"/></while>')

    def branch(self, names: list[str], depth: int, *, prints: bool = False) -> str:
        rng = self.rng
        # Each branch arm is its own scope; give both arms private name lists.
        taken = "".join(self.statements(list(names), depth + 1, prints=prints))
        if rng.random() < 0.35:
            return f'<if test="{self.boolean(names)}">{taken}</if>'
        other = "".join(self.statements(list(names), depth + 1, prints=prints))
        return (f'<if test="{self.boolean(names)}">{taken}'
                f"<else>{other}</else></if>")

    # -- Round 2: typed feature generation ---------------------------------
    def fresh(self, prefix: str) -> str:
        """A name unique within the current program (prefix + scene counter)."""
        name = f"{prefix}{self.scene_uid}"
        self.scene_uid += 1
        return name

    def numeric_literal(self, type_: str) -> str:
        rng = self.rng
        if type_ == "u64":
            return rng.choice(("0", "1", "2", "3", "5", "7", "8", "31", "255",
                               "4294967295", "11400714819323198485",
                               "18446744073709551615"))
        if type_ == "u32":
            return f"u32({rng.choice((0, 1, 2, 3, 5, 7, 31, 255, 65535, 4294967295))})"
        if type_ == "i64":
            value = rng.choice((0, 1, -1, 2, -2, 3, -3, 7, -7, 255, -255, 4294967295,
                                9223372036854775807, -9223372036854775808))
            return f"i64({value})"
        value = rng.choice((0, 1, -1, 2, -2, 3, -3, 7, -7, 255, -255, 2147483647, -2147483648))
        return f"i32({value})"

    def typed_atom(self, type_: str, pool: list[str]) -> str:
        if pool and self.rng.random() < 0.5:
            return self.rng.choice(pool)
        return self.numeric_literal(type_)

    def typed_arith(self, type_: str, pool: list[str], depth: int = 0) -> str:
        """A same-type numeric expression; signed types stay off bitwise ops."""
        rng = self.rng
        if depth >= 2 or rng.random() < 0.4:
            return self.typed_atom(type_, pool)
        choice = rng.random()
        if type_ in ("u64", "u32"):
            if choice < 0.58:
                op = rng.choice(("+", "-", "*", "^", "&", "|", ">>", "<<"))
                return (f"({self.typed_arith(type_, pool, depth + 1)} {op} "
                        f"{self.typed_atom(type_, pool)})")
            if choice < 0.72:
                return (f"({self.typed_atom(type_, pool)} / "
                        f"({self.typed_atom(type_, pool)} | 1))")
            if choice < 0.80:
                return (f"({self.typed_atom(type_, pool)} % "
                        f"({self.typed_atom(type_, pool)} | 1))")
            if choice < 0.802 and pool:
                base = rng.choice(pool)
                return (f"({self.typed_atom(type_, pool)} {rng.choice(('/', '%'))} "
                        f"({base} - {base}))")
            return self.typed_atom(type_, pool)
        if choice < 0.62:
            op = rng.choice(("+", "-", "*"))
            return (f"({self.typed_arith(type_, pool, depth + 1)} {op} "
                    f"{self.typed_atom(type_, pool)})")
        if choice < 0.86:
            divisor = rng.choice((1, -1, 2, -2, 3, -3, 7, -7))
            return (f"({self.typed_atom(type_, pool)} {rng.choice(('/', '%'))} "
                    f"{type_}({divisor}))")
        if choice < 0.862 and pool:
            base = rng.choice(pool)
            return (f"({self.typed_atom(type_, pool)} {rng.choice(('/', '%'))} "
                    f"({base} - {base}))")
        return self.typed_atom(type_, pool)

    def bool_expr(self, pools: dict[str, list[str]], flags: list[str], depth: int = 0) -> str:
        rng = self.rng
        if depth >= 1 or rng.random() < 0.55:
            types = [name for name, pool in pools.items() if pool]
            if types:
                type_ = rng.choice(types)
                op = rng.choice(("==", "!=", "<", ">", "<=", ">="))
                return (f"({self.typed_arith(type_, pools[type_], 1)} {op} "
                        f"{self.typed_atom(type_, pools[type_])})")
            return rng.choice(flags) if flags else "true"
        choice = rng.random()
        if choice < 0.25 and flags:
            return rng.choice(flags)
        if choice < 0.4:
            return rng.choice(("true", "false"))
        if choice < 0.8:
            joiner = "and" if rng.random() < 0.5 else "or"
            return (f"({self.bool_expr(pools, flags, depth + 1)} {joiner} "
                    f"{self.bool_expr(pools, flags, depth + 1)})")
        return f"(not {self.bool_expr(pools, flags, depth + 1)})"

    def scene_struct(self) -> tuple[list[str], list[str], list[str]]:
        """Struct locals, nested fields, copies, equality, returns and arrays."""
        rng = self.rng
        decls: list[str] = []
        functions: list[str] = []
        main: list[str] = []
        scalar_types = ("u64", "i64", "u32", "i32")
        leaf_fields: list[tuple[str, object]] = [
            ("f0", rng.choice(scalar_types)),
            ("f1", rng.choice(scalar_types)),
        ]
        if rng.random() < 0.5:
            leaf_fields.append(("on", "bool"))
        current = StructSpec(self.fresh("Rec"), leaf_fields)
        decls.append(current.declaration())
        slots = len(leaf_fields)
        # A value struct may hold at most 8 field slots once nested structs expand.
        for _ in range(rng.choice((0, 1, 1, 2))):
            available = 8 - slots
            if available < 1:
                break
            added = rng.randint(1, min(2, available))
            fields: list[tuple[str, object]] = [(rng.choice(("sub", "inner")), current)]
            for k in range(added):
                fields.append((f"s{k}", rng.choice(scalar_types)))
            if available - added >= 1 and rng.random() < 0.35:
                fields.append(("on", "bool"))
                added += 1
            current = StructSpec(self.fresh("Nest"), fields)
            decls.append(current.declaration())
            slots += added
        top = current
        leaves = top.scalar_leaves()
        numeric = [(path, kind) for path, kind in leaves if kind != "bool"]
        booleans = [path for path, kind in leaves if kind == "bool"]

        p = self.fresh("sp")
        q = self.fresh("sq")
        main.append(f'<let name="{p}" type="{top.name}"/>')
        pools: dict[str, list[str]] = {"u64": ["v"], "u32": [], "i64": [], "i32": []}
        for path, kind in numeric:
            pools[kind].append(f"{p}.{path}")
        for path, kind in leaves:
            if kind == "bool":
                main.append(f'<set name="{p}.{path}" value="{self.bool_expr(pools, [])}"/>')
            else:
                main.append(f'<set name="{p}.{path}" '
                            f'value="{self.typed_arith(kind, pools[kind], 0)}"/>')
        for path in booleans:
            main.append(f'<if test="{p}.{path}"><print value="{rng.randint(1, 30)}"/></if>')
            main.append(f'<if test="not {p}.{path}"><print value="{rng.randint(31, 60)}"/></if>')
        main.append(f'<let name="{q}" type="{top.name}" value="{p}"/>')
        for _ in range(rng.randint(1, 2)):
            path, kind = rng.choice(numeric)
            main.append(f'<set name="{q}.{path}" '
                        f'value="{self.typed_arith(kind, pools[kind] + [f"{q}.{path}"], 1)}"/>')
        main.append(f'<if test="{p} == {q}"><print value="61"/></if>')
        main.append(f'<if test="{p} != {q}"><print value="62"/></if>')
        if booleans:
            # A copy whose only difference is its bool slot: whole-struct ==/!=
            # must compare the bool field too (PR #471).
            flip_copy = self.fresh("sf")
            main.append(f'<let name="{flip_copy}" type="{top.name}" value="{p}"/>')
            main.append(f'<set name="{flip_copy}.{booleans[0]}" '
                        f'value="not {flip_copy}.{booleans[0]}"/>')
            main.append(f'<if test="{p} != {flip_copy}"><print value="65"/></if>')
            main.append(f'<if test="{p} == {flip_copy}"><print value="66"/></if>')
        main.append(f'<set name="{p}" value="{q}"/>')
        main.append(f'<if test="{p} == {q}"><print value="63"/></if>')
        for _ in range(rng.randint(1, 2)):
            path, _kind = rng.choice(numeric)
            main.append(f'<print value="u64({p}.{path})"/>')

        struct_field = next(((name, kind) for name, kind in top.fields
                             if isinstance(kind, StructSpec)), None)
        if struct_field is not None:
            link, inner = struct_field
            inner_numeric = [(path, kind) for path, kind in inner.scalar_leaves()
                             if kind != "bool"]
            if inner_numeric:
                r = self.fresh("sr")
                main.append(f'<let name="{r}" type="{inner.name}" value="{p}.{link}"/>')
                path, kind = rng.choice(inner_numeric)
                main.append(f'<set name="{r}.{path}" '
                            f'value="{self.typed_arith(kind, pools[kind] + [f"{r}.{path}"], 1)}"/>')
                main.append(f'<set name="{p}.{link}" value="{r}"/>')
                main.append(f'<print value="u64({p}.{link}.{path})"/>')

        consumer = self.fresh("scn")
        terms = " + ".join(f"u64(x.{path})" for path, _kind in numeric[:3])
        functions.append(f'<function name="{consumer}" params="x:{top.name}" returns="u64">'
                         f'<return value="{terms}"/></function>')
        delta_path, delta_kind = rng.choice(numeric)
        mutator = self.fresh("smn")
        local = self.fresh("sl")
        flip = ""
        if booleans and rng.random() < 0.5:
            flip = f'<set name="{local}.{booleans[0]}" value="not {local}.{booleans[0]}"/>'
        functions.append(
            f'<function name="{mutator}" params="x:{top.name},d:{delta_kind}" '
            f'returns="{top.name}">'
            f'<let name="{local}" type="{top.name}" value="x"/>'
            f'<set name="{local}.{delta_path}" value="{local}.{delta_path} + d"/>'
            f'{flip}<return value="{local}"/></function>')
        z = self.fresh("sz")
        main.append(f'<print value="{consumer}({p})"/>')
        main.append(f'<let name="{z}" type="{top.name}" '
                    f'value="{mutator}({p}, {self.numeric_literal(delta_kind)})"/>')
        main.append(f'<print value="{consumer}({z})"/>')
        main.append(f'<print value="{consumer}({p})"/>')

        arr = self.fresh("sa")
        main.append(f'<array name="{arr}" type="{top.name}" length="3"/>')
        path, kind = rng.choice(numeric)
        main.append(f'<set name="{arr}[1].{path}" '
                    f'value="{self.typed_arith(kind, pools[kind], 1)}"/>')
        elem = self.fresh("se")
        main.append(f'<let name="{elem}" type="{top.name}" value="{arr}[1]"/>')
        main.append(f'<print value="{consumer}({elem})"/>')
        main.append(f'<set name="{arr}[2]" value="{z}"/>')
        main.append(f'<print value="u64({arr}[2].{path})"/>')
        main.append(f'<if test="{arr}[1] == {elem}"><print value="64"/></if>')
        return decls, functions, main

    def scene_array(self) -> tuple[list[str], list[str], list[str]]:
        """Numeric arrays: loop stores, dynamic and signed indexes, ref params, alias."""
        rng = self.rng
        functions: list[str] = []
        main: list[str] = []
        elem = rng.choice(("u64", "u64", "i64", "u64", "u32", "i32"))
        length = rng.randint(3, 8)
        arr = self.fresh("arr")
        main.append(f'<array name="{arr}" type="{elem}" length="{length}"/>')

        def pool_for(*exprs: str) -> list[str]:
            return list(exprs) if elem == "u64" else [f"{elem}({expr})" for expr in exprs]

        k = self.fresh("ak")
        init = self.typed_arith(elem, pool_for("v", k), 1)
        main.append(f'<for name="{k}" from="0" to="{length - 1}">'
                    f'<store name="{arr}" index="{k}" value="{init}"/></for>')
        ix = self.fresh("ix")
        main.append(f'<let name="{ix}" value="(v + {rng.randint(0, 17)}) % {length}"/>')
        main.append(f'<store name="{arr}" index="{ix}" '
                    f'value="{self.typed_arith(elem, pool_for("v", ix), 1)}"/>')
        main.append(f'<print value="u64({arr}[{ix}])"/>')
        if elem in ("i64", "i32"):
            si = self.fresh("si")
            main.append(f'<let name="{si}" type="i64" value="i64({ix} % {length})"/>')
            main.append(f'<print value="u64({arr}[{si}])"/>')

        peek = self.fresh("apk")
        functions.append(f'<function name="{peek}" params="a:{elem}[],i:u64" returns="{elem}">'
                         f'<return value="a[i]"/></function>')
        bump = self.fresh("abp")
        functions.append(
            f'<function name="{bump}" params="a:{elem}[],i:u64,d:{elem}" returns="{elem}">'
            f'<store name="a" index="i" value="a[i] + d"/>'
            f'<return value="{peek}(a, i)"/></function>')
        jx = self.fresh("jx")
        main.append(f'<let name="{jx}" value="(v + {rng.randint(0, 13)}) % {length}"/>')
        main.append(f'<print value="u64({bump}({arr}, {ix}, {self.numeric_literal(elem)}))"/>')
        main.append(f'<print value="u64({peek}({arr}, {ix}))"/>')
        alias = self.fresh("aal")
        functions.append(
            f'<function name="{alias}" params="x:{elem}[],y:{elem}[],i:u64,j:u64" '
            f'returns="{elem}">'
            f'<store name="x" index="i" value="y[j] + {elem}(1)"/>'
            f'<return value="x[i] + y[i]"/></function>')
        main.append(f'<print value="u64({alias}({arr}, {arr}, {ix}, {jx}))"/>')
        main.append(f'<print value="u64({arr}[{jx}])"/>')
        if rng.random() < 0.03:
            bad = self.fresh("ab")
            main.append(f'<let name="{bad}" value="{length} + (v % 3)"/>')
            main.append(f'<print value="u64({arr}[{bad}])"/>')
        return [], functions, main

    def scene_bytes(self) -> tuple[list[str], list[str], list[str]]:
        """Bytes buffers: text literals, indexing, raw prints, ref params, aliasing."""
        rng = self.rng
        functions: list[str] = []
        main: list[str] = []
        length = rng.randint(4, 12)
        buf = self.fresh("buf")
        if rng.random() < 0.75:
            alphabet = "abcXYZ0123_-+ "
            words = [rng.choice(alphabet) for _ in range(rng.randint(2, length))]
            if rng.random() < 0.35 and len(words) < length:
                words.insert(rng.randrange(len(words) + 1), rng.choice(("\\n", "\\t")))
            text = "".join(words)
            main.append(f'<let name="{buf}" type="bytes" length="{length}" text="{text}"/>')
        else:
            main.append(f'<let name="{buf}" type="bytes" length="{length}"/>')
        bi = self.fresh("bi")
        main.append(f'<let name="{bi}" value="(v + {rng.randint(0, 19)}) % {length}"/>')
        store_value = rng.choice((f"(v + {rng.randint(0, 255)})",
                                  f"(v ^ {rng.randint(0, 255)})",
                                  f"(v * {rng.randint(2, 7)})"))
        main.append(f'<store name="{buf}" index="{bi}" value="{store_value}"/>')
        main.append(f'<print value="{buf}[{bi}]"/>')
        bn = self.fresh("bn")
        main.append(f'<let name="{bn}" value="({length} + v) % ({length} + 1)"/>')
        main.append(f'<print value="{buf}" length="{bn}"/>')
        main.append(f'<print value="{buf}" length="{rng.randint(0, length)}" newline="false"/>'
                    f'<print>.</print>')

        peek = self.fresh("bpk")
        functions.append(f'<function name="{peek}" params="b:bytes,i:u64" returns="u64">'
                         f'<return value="b[i]"/></function>')
        poke = self.fresh("bpo")
        functions.append(
            f'<function name="{poke}" params="b:bytes,i:u64,w:u64" returns="u64">'
            f'<store name="b" index="i" value="w"/><return value="b[i]"/></function>')
        copy = self.fresh("bcp")
        ctr = self.fresh("bk")
        functions.append(
            f'<function name="{copy}" params="dst:bytes,src:bytes,n:u64" returns="u64">'
            f'<let name="{ctr}" value="0"/>'
            f'<while test="{ctr} < n"><store name="dst" index="{ctr}" value="src[{ctr}] + 1"/>'
            f'<set name="{ctr}" value="{ctr} + 1"/></while>'
            f'<return value="{ctr}"/></function>')
        show = self.fresh("bsh")
        functions.append(
            f'<function name="{show}" params="b:bytes,n:u64" returns="u64">'
            f'<print value="b" length="n"/><return value="b[0] + n"/></function>')
        main.append(f'<print value="{peek}({buf}, {bi})"/>')
        main.append(f'<print value="{poke}({buf}, {bi}, {self.typed_arith("u64", ["v", bi], 1)})"/>')
        main.append(f'<print value="{show}({buf}, {bn})"/>')
        nvar = self.fresh("bc")
        main.append(f'<let name="{nvar}" value="(v % {length}) + 1"/>')
        main.append(f'<print value="{copy}({buf}, {buf}, {nvar})"/>')
        main.append(f'<print value="{buf}" length="{bn}"/>')
        if rng.random() < 0.4:
            buf2 = self.fresh("bu2")
            main.append(f'<let name="{buf2}" type="bytes" length="{length}"/>')
            main.append(f'<print value="{copy}({buf2}, {buf}, {nvar})"/>')
            main.append(f'<print value="{buf2}" length="{bn}"/>')
        if rng.random() < 0.03:
            bad = self.fresh("bb")
            main.append(f'<let name="{bad}" value="{length} + (v % 2)"/>')
            main.append(f'<print value="{peek}({buf}, {bad})"/>')
        return [], functions, main

    def scene_switch(self) -> tuple[list[str], list[str], list[str]]:
        """Switch on unsigned/signed subjects with calls, negative cases and default."""
        rng = self.rng
        functions: list[str] = []
        main: list[str] = []
        variant = rng.choice(("unsigned", "unsigned", "signed", "signed", "function"))
        if variant == "function":
            sfn = self.fresh("wsn")
            functions.append(f'<function name="{sfn}" params="x:i64,y:i64" returns="i64">'
                             f'<return value="x * 2 - y"/></function>')
            pick_fn = self.fresh("wpf")
            case1 = rng.choice((-4, -2, 2))
            functions.append(
                f'<function name="{pick_fn}" params="x:i64" returns="i64">'
                f'<switch expr="x * 2">'
                f'<case value="{case1}"><return value="{sfn}(x, i64(3))"/></case>'
                f'<case value="0"><return value="0"/></case>'
                f'<default><return value="{sfn}(x, i64(-2)) + i64(7)"/></default>'
                f'</switch><return value="i64(0)"/></function>')
            main.append(f'<print value="u64({pick_fn}(i64({case1 // 2})))"/>')
            main.append(f'<print value="u64({pick_fn}(i64(0)))"/>')
            main.append(f'<print value="u64({pick_fn}(i64({rng.randint(2, 9)})))"/>')
            return [], functions, main
        if variant == "unsigned":
            ufn = self.fresh("wfn")
            functions.append(
                f'<function name="{ufn}" params="x:u64,y:u64" returns="u64">'
                f'<return value="(x * 3 + y) ^ (x >> 1)"/></function>')

            def nested_unsigned() -> str:
                subject = rng.choice((f"{ufn}(v, 1) % 2", "v % 3", "(v + 2) % 2"))
                vals = rng.sample((0, 1, 2), rng.randint(1, 2))
                parts = [f'<switch expr="{subject}">']
                for val in vals:
                    parts.append(f'<case value="{val}"><print value="{200 + val}"/></case>')
                if rng.random() < 0.7:
                    parts.append('<default><print value="299"/></default>')
                parts.append('</switch>')
                return "".join(parts)

            def body_unsigned(depth: int = 0) -> str:
                step = rng.randint(1, 9)
                pick = rng.random()
                if pick < 0.3:
                    return f'<print value="u64({ufn}(v, {rng.choice((1, 2, 3, 5, 7))}))"/>'
                if pick < 0.5:
                    return f'<print value="{rng.randint(100, 199)}"/>'
                if pick < 0.65:
                    return f'<set name="v" value="v + {step}"/>'
                if pick < 0.8:
                    return f'<print value="(v ^ {rng.randint(1, 15)}) + {step}"/>'
                if depth < 1:
                    return nested_unsigned()
                return f'<print value="{rng.randint(200, 299)}"/>'

            if rng.random() < 0.6:
                subject = f"(v + {rng.randint(0, 3)}) % 4"
                candidates = [0, 1, 2, 3]
            elif rng.random() < 0.5:
                subject = f"{ufn}(v, {rng.randint(1, 9)})"
                candidates = [0, 1, 2, 3, 4, 5, 8, 13]
            else:
                subject = f"v ^ {rng.randint(1, 15)}"
                candidates = [0, 1, 2, 3, 7, 15]
            vals = rng.sample(candidates, rng.randint(1, min(3, len(candidates))))
            parts = [f'<switch expr="{subject}">']
            for val in vals:
                body = "".join(body_unsigned() for _ in range(rng.randint(1, 2)))
                parts.append(f'<case value="{val}">{body}</case>')
            if rng.random() < 0.7:
                parts.append(f'<default>{"".join(body_unsigned() for _ in range(rng.randint(1, 2)))}</default>')
            parts.append('</switch>')
            main.append("".join(parts))
            return [], functions, main

        sfn = self.fresh("wsn")
        functions.append(f'<function name="{sfn}" params="x:i64,y:i64" returns="i64">'
                         f'<return value="x * 2 - y"/></function>')
        sw = self.fresh("sv")
        start = rng.randint(-4, 4)
        main.append(f'<let name="{sw}" type="i64" value="i64({start})"/>')
        pick = rng.random()
        if pick < 0.45:
            subject = sw
            match_value = start
        elif pick < 0.75:
            subject = f"{sw} * 2"
            match_value = start * 2
        else:
            c = rng.choice((-3, -1, 1, 2, 3))
            subject = f"{sfn}({sw}, i64({c}))"
            match_value = start * 2 - c
        pool = [-8, -6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6, 8]
        vals = rng.sample(pool, rng.randint(1, 3))
        if rng.random() < 0.65 and match_value not in vals:
            vals.append(match_value)

        def body_signed(depth: int = 0) -> str:
            k = rng.randint(-3, 3)
            pick_body = rng.random()
            if pick_body < 0.3:
                return f'<print value="u64({sfn}({sw}, i64({k})))"/>'
            if pick_body < 0.42:
                return f'<print value="{sfn}({sw}, i64({k}))"/>'
            if pick_body < 0.55:
                return f'<print value="{rng.randint(100, 199)}"/>'
            if pick_body < 0.78:
                tmp = self.fresh("sl")
                return (f'<let name="{tmp}" type="i64" value="{sfn}({sw}, i64({k}))"/>'
                        f'<print value="u64({tmp})"/>')
            if pick_body < 0.9 and depth < 1:
                return (f'<switch expr="{sw} + i64({rng.randint(1, 3)})">'
                        f'<case value="{start + 1}"><print value="71"/></case>'
                        f'<default><print value="72"/></default></switch>')
            return f'<print value="{rng.randint(200, 299)}"/>'

        parts = [f'<switch expr="{subject}">']
        for val in vals:
            body = "".join(body_signed() for _ in range(rng.randint(1, 2)))
            parts.append(f'<case value="{val}">{body}</case>')
        if rng.random() < 0.7:
            parts.append(f'<default>{"".join(body_signed() for _ in range(rng.randint(1, 2)))}</default>')
        parts.append('</switch>')
        main.append("".join(parts))
        return [], functions, main

    def scene_six(self) -> tuple[list[str], list[str], list[str]]:
        """Six-parameter functions and calls (System V argument registers)."""
        rng = self.rng
        decls: list[str] = []
        functions: list[str] = []
        main: list[str] = []
        variant = rng.choice(("u64", "u64", "signed", "mixed", "struct", "array", "bytes"))
        fn = self.fresh("six")
        if variant == "u64":
            functions.append(
                f'<function name="{fn}" params="a:u64,b:u64,c:u64,d:u64,e:u64,g:u64" returns="u64">'
                f'<return value="(a + b * 2) ^ (c * 3 - d) + (e / (g | 1))"/></function>')
            args = ", ".join((f"v + {rng.randint(1, 9)}", f"v ^ {rng.randint(1, 15)}",
                              f"v * {rng.randint(2, 5)}", f"v >> {rng.randint(1, 3)}",
                              f"v + {rng.randint(11, 31)}", f"({rng.randint(2, 9)} + v)"))
            main.append(f'<print value="{fn}({args})"/>')
            simple = f"{fn}(v, 3, v, 5, v, 7)"
            main.append(f'<print value="{fn}({simple}, {rng.randint(2, 9)}, 7, 9, 11, 13)"/>')
        elif variant == "signed":
            functions.append(
                f'<function name="{fn}" params="a:i64,b:i32,c:i64,d:i32,e:i64,g:i64" returns="i64">'
                f'<return value="a + i64(b) * 2 + c * 3 + i64(d) * 4 + e * 5 + g * 6"/></function>')
            args = ", ".join((f"i64(v) - i64({rng.randint(1, 50)})",
                              f"i32({rng.choice((-3, -2, -1, 2, 3))})",
                              "i64(v)",
                              f"i32({rng.randint(-9, 9)})",
                              f"i64({rng.choice((-11, -7, 7, 11))})",
                              f"i64(v) + i64({rng.randint(2, 40)})"))
            main.append(f'<print value="{fn}({args})"/>')
            simple = f"{fn}(i64(v), i32(2), i64(3), i32(4), i64(5), i64(6))"
            main.append(f'<print value="{fn}({simple}, i32(2), i64(5), i32(6), '
                        f'i64(7), i64(8))"/>')
        elif variant == "mixed":
            functions.append(
                f'<function name="{fn}" params="a:u64,b:bool,c:u32,d:u64,e:i64,g:u64" returns="u64">'
                f'<if test="b"><return value="a + u64(c) + d + u64(e) + g"/></if>'
                f'<return value="a + d + g"/></function>')
            flag = rng.choice(("true", "false"))
            args = ", ".join((f"v + {rng.randint(1, 9)}", flag,
                              f"u32(v) + u32({rng.randint(1, 9)})", f"v * {rng.randint(2, 4)}",
                              f"i64(v) - i64({rng.randint(1, 40)})", f"v ^ {rng.randint(1, 7)}"))
            main.append(f'<print value="{fn}({args})"/>')
            other = "false" if flag == "true" else "true"
            simple = f"{fn}(v, true, u32(3), v, i64(-2), v)"
            main.append(f'<print value="{fn}({simple}, {other}, u32(3), 4, i64(-2), 6)"/>')
        elif variant == "struct":
            sname = self.fresh("SixS")
            decls.append(f'<struct name="{sname}"><field name="x" type="u64"/>'
                         f'<field name="y" type="u64"/></struct>')
            functions.append(
                f'<function name="{fn}" params="p:{sname},a:u64,b:u64,c:u64,d:u64,e:u64" returns="u64">'
                f'<return value="p.x + p.y + a + b + c + d + e"/></function>')
            # Not "sx": scene_signed names its i32 high value "sx3" + uid,
            # so a "sx" + uid name would collide at uid 33 (sx33, seed
            # 202612335 case 225).
            sp = self.fresh("sxs")
            main.append(f'<let name="{sp}" type="{sname}"/>')
            main.append(f'<set name="{sp}.x" value="v + {rng.randint(1, 9)}"/>')
            main.append(f'<set name="{sp}.y" value="v ^ {rng.randint(1, 15)}"/>')
            main.append(f'<print value="{fn}({sp}, v, 2, 3, 4, 5)"/>')
            main.append(f'<if test="v > 3"><print value="{fn}({sp}, {rng.randint(1, 9)}, 2, 3, 4, 5)"/></if>')
        elif variant == "array":
            arr = self.fresh("sxa")
            main.append(f'<array name="{arr}" type="u64" length="4"/>')
            main.append(f'<store name="{arr}" index="0" value="v + 3"/>')
            main.append(f'<store name="{arr}" index="1" value="v ^ 5"/>')
            functions.append(
                f'<function name="{fn}" params="p:u64[],a:u64,b:u64,c:u64,d:u64,e:u64" returns="u64">'
                f'<return value="p[0] + p[1] + a + b + c + d + e"/></function>')
            inner = f"{fn}({arr}, v, 2, 3, 4, 5)"
            main.append(f'<print value="{inner}"/>')
            main.append(f'<print value="{fn}({arr}, {inner}, 2, 3, 4, 5)"/>')
        else:
            buf = self.fresh("sxb")
            main.append(f'<let name="{buf}" type="bytes" length="4" text="abcd"/>')
            functions.append(
                f'<function name="{fn}" params="p:bytes,a:u64,b:u64,c:u64,d:u64,e:u64" returns="u64">'
                f'<return value="p[0] + p[1] + a + b + c + d + e"/></function>')
            inner = f"{fn}({buf}, v, 2, 3, 4, 5)"
            main.append(f'<print value="{inner}"/>')
            main.append(f'<print value="{fn}({buf}, {inner}, 2, 3, 4, 5)"/>')
        return decls, functions, main

    def scene_signed(self) -> tuple[list[str], list[str], list[str]]:
        """Signed boundary constants, wrapping arithmetic and division/mod edges."""
        rng = self.rng
        functions: list[str] = []
        main: list[str] = []
        mn = self.fresh("smn")
        mx = self.fresh("smx")
        main.append(f'<let name="{mn}" type="i64" value="-9223372036854775808"/>')
        main.append(f'<let name="{mx}" type="i64" value="9223372036854775807"/>')
        m32 = self.fresh("sn3")
        x32 = self.fresh("sx3")
        main.append(f'<let name="{m32}" type="i32" value="i32(-2147483648)"/>')
        main.append(f'<let name="{x32}" type="i32" value="i32(2147483647)"/>')
        d64 = self.fresh("sd6")
        m64 = self.fresh("sm6")
        d32 = self.fresh("sd3")
        m32f = self.fresh("sm3")
        functions.append(f'<function name="{d64}" params="a:i64,b:i64" returns="i64">'
                         f'<return value="a / b"/></function>')
        functions.append(f'<function name="{m64}" params="a:i64,b:i64" returns="i64">'
                         f'<return value="a % b"/></function>')
        functions.append(f'<function name="{d32}" params="a:i32,b:i32" returns="i32">'
                         f'<return value="a / b"/></function>')
        functions.append(f'<function name="{m32f}" params="a:i32,b:i32" returns="i32">'
                         f'<return value="a % b"/></function>')
        r1 = self.fresh("sr")
        r2 = self.fresh("sr")
        r3 = self.fresh("sr")
        r4 = self.fresh("sr")
        templates = [
            f'<print value="{d64}({mn}, -1)"/><print value="{m64}({mn}, -1)"/>',
            f'<print value="{d64}({mn}, 1)"/><print value="{m64}({mn}, 1)"/>',
            f'<print value="{d64}(-7, 2)"/><print value="{m64}(-7, 2)"/>'
            f'<print value="{d64}(7, -2)"/><print value="{m64}(7, -2)"/>',
            f'<print value="{d32}({m32}, i32(-1))"/><print value="{m32f}({m32}, i32(-1))"/>',
            f'<print value="{d32}({m32}, i32(1))"/><print value="{m32f}({x32}, i32(3))"/>',
            f'<let name="{r1}" type="i64" value="{mx} + 1"/><print value="{r1}"/>'
            f'<let name="{r2}" type="i64" value="{mn} - 1"/><print value="{r2}"/>',
            f'<print value="{mx} * 3"/><print value="-{mn}"/><print value="{mn} * -1"/>',
            f'<let name="{r3}" type="i32" value="{x32} + 1"/><print value="{r3}"/>'
            f'<let name="{r4}" type="i32" value="{m32} - 1"/><print value="{r4}"/>'
            f'<print value="-{m32}"/><print value="{m32} * 3"/>',
            f'<print value="i64({m32})"/><print value="i32({mn})"/><print value="u64({mn})"/>'
            f'<print value="i64(u64(4294967295))"/><print value="u64(i32(-1))"/>',
            f'<print value="18446744073709551615 + 1"/><print value="u32(4294967295) + u32(1)"/>'
            f'<print value="u32(0) - u32(1)"/><print value="u64(1) &lt;&lt; 63"/>'
            f'<print value="u64(1) &lt;&lt; 64"/><print value="u32(1) &gt;&gt; 32"/>',
            f'<if test="{mx} > {mn}"><print value="91"/></if>'
            f'<if test="{mn} < 0"><print value="92"/></if>'
            f'<if test="{mx} >= 0"><print value="93"/></if>',
            f'<print value="{d64}({mx} - 1, -2)"/><print value="{m64}({mn} + 1, -3)"/>',
        ]
        for template in rng.sample(templates, rng.randint(4, 6)):
            main.append(template)
        if rng.random() < 0.10:
            main.append(f'<print value="{d64}({mx}, {mn} - {mn})"/>')
        return [], functions, main

    def scene_bool(self) -> tuple[list[str], list[str], list[str]]:
        """Bool variables, comparisons, logic, loops, parameters and returns."""
        rng = self.rng
        functions: list[str] = []
        main: list[str] = []
        b1 = self.fresh("bl")
        b2 = self.fresh("bm")
        pools: dict[str, list[str]] = {"u64": ["v"], "u32": [], "i64": [], "i32": []}
        main.append(f'<let name="{b1}" type="bool" value="{self.bool_expr(pools, [])}"/>')
        second = rng.choice(("true", "false", f"not {b1}", b1))
        main.append(f'<let name="{b2}" type="bool" value="{second}"/>')
        main.append(f'<if test="{b1} and not {b2}"><print value="81"/></if>')
        main.append(f'<if test="{b1} == {b2}"><print value="82"/></if>')
        main.append(f'<if test="{b1} != true"><print value="83"/></if>')
        main.append(f'<set name="{b1}" value="{self.bool_expr(pools, [b1, b2], 0)}"/>')
        main.append(f'<if test="{b1} or {b2}"><print value="84"/></if>')
        cnt = self.fresh("bc")
        main.append(f'<let name="{cnt}" value="0"/>')
        main.append(f'<while test="{cnt} < 3 and {b1}">'
                    f'<set name="{cnt}" value="{cnt} + 1"/>'
                    f'<if test="{cnt} == 2"><set name="{b1}" value="false"/></if>'
                    f'</while>')
        main.append(f'<print value="{cnt}"/>')
        cmp_fn = self.fresh("bcf")
        logic_fn = self.fresh("blf")
        functions.append(f'<function name="{cmp_fn}" params="x:u64,y:u64" returns="bool">'
                         f'<return value="x > y"/></function>')
        functions.append(f'<function name="{logic_fn}" params="p:bool,q:bool" returns="bool">'
                         f'<return value="p and not q"/></function>')
        main.append(f'<if test="{logic_fn}({cmp_fn}(v, {rng.randint(1, 9)}), {b2})">'
                    f'<print value="85"/></if>')
        hold = self.fresh("bh")
        main.append(f'<let name="{hold}" type="bool" value="{logic_fn}({cmp_fn}(v, 5), false)"/>')
        main.append(f'<if test="{hold}"><print value="86"/></if>')
        return [], functions, main

    # -- Round 4: 64<->32-bit narrowing around branch range merges ----------
    def narrowing_conditions(self, var: str, type_name: str,
                             other: str | None = None) -> list[str]:
        """Comparison tests for one variable at the 2**31 and 2**32 edges."""
        if type_name == "u64":
            tests = [
                f"{var} &gt; 3", f"{var} &gt;= 3", f"3 &lt; {var}", f"3 &lt;= {var}",
                f"{var} &gt; 2147483647", f"{var} &gt;= 2147483648",
                f"{var} &gt; 4294967295", f"{var} &gt;= 4294967296",
                f"{var} &gt; 4294967296", f"{var} &gt; 6000000000",
                f"{var} &lt; 2147483648", f"{var} &lt;= 2147483647",
                f"{var} &lt; 4294967296", f"{var} &lt;= 4294967295",
                f"4294967296 &gt; {var}", f"4294967295 &lt; {var}",
                f"2147483648 &lt;= {var}", f"{var} == 4294967296",
                f"{var} != 4294967296", f"{var} == 6000000000",
            ]
        elif type_name == "u32":
            tests = [
                f"{var} &gt; u32(3)", f"{var} &gt;= u32(3)", f"u32(3) &lt; {var}",
                f"{var} &gt; u32(2147483647)", f"{var} &gt;= u32(2147483648)",
                f"{var} &lt; u32(2147483648)", f"{var} &lt;= u32(2147483647)",
                f"{var} &lt; u32(4294967295)", f"{var} &lt;= u32(4294967295)",
                f"u32(2147483648) &lt;= {var}", f"{var} == u32(2147483648)",
                f"{var} != u32(4294967295)", f"{var} &gt; u32(1)",
            ]
        elif type_name == "i64":
            tests = [
                f"{var} &lt; i64(0)", f"{var} &lt;= i64(-1)", f"{var} &gt; i64(0)",
                f"{var} &gt;= i64(0)", f"i64(0) &gt; {var}",
                f"{var} &gt; i64(-2147483648)", f"{var} &gt;= i64(-2147483648)",
                f"{var} &lt; i64(-2147483648)", f"{var} &lt;= i64(-4294967296)",
                f"{var} &lt; i64(-4294967297)", f"{var} == i64(-6000000000)",
                f"{var} != i64(-6000000000)", f"{var} &gt; i64(-6000000000)",
            ]
        else:
            tests = [
                f"{var} &lt; i32(0)", f"{var} &lt;= i32(-1)", f"{var} &gt; i32(0)",
                f"{var} &gt;= i32(-2147483648)", f"i32(0) &gt; {var}",
                f"{var} &lt; i32(-1)", f"{var} &gt; i32(-2147483648)",
                f"{var} &lt; i32(2147483647)", f"{var} &gt;= i32(0)",
                f"{var} != i32(0)", f"{var} == i32(-1)", f"{var} &lt; i32(-65536)",
            ]
        if other is not None:
            tests.extend((f"{var} &lt; {other}", f"{other} &gt; {var}",
                          f"{var} &lt;= {other}", f"{var} &gt; {other}"))
        return tests

    def scene_narrowing(self) -> tuple[list[str], list[str], list[str]]:
        """64<->32-bit casts inside and after if/else, while, for and switch.

        Targets the #478 bug class: a comparison's range fact (or the hull of
        two branch exits) must never let a narrowing u32/i32 conversion drop
        its truncation, and a widening u32->u64 feels free only while the u32
        is canonical. Values sit above 2**32, at or above 2**31 and below zero,
        and every cast pair (u64->u32, i64->i32, u32->u64, i32->i64) is emitted.
        """
        rng = self.rng
        functions: list[str] = []
        main: list[str] = []
        wide_u64 = self.fresh("nw")
        mid_u64 = self.fresh("nm")
        high_u32 = self.fresh("n3")
        deep_i64 = self.fresh("nq")
        neg_i32 = self.fresh("nb")
        base_u64 = rng.choice(("4294967296", "4294967297", "4294967299", "17179869184"))
        sub_i64 = rng.choice(("4294967296", "4294967297", "6000000000", "10000000000"))
        add_u32 = rng.choice(("2147483648", "2147483651", "3000000000", "4000000000"))
        sub_i32 = rng.choice(("65537", "1234567", "2147483647"))
        main.append(f'<let name="{wide_u64}" type="u64" value="v + {base_u64}"/>')
        main.append(f'<let name="{mid_u64}" type="u64" value="v * 1431655766 + 2147483648"/>')
        main.append(f'<let name="{high_u32}" type="u32" value="u32(v) + u32({add_u32})"/>')
        main.append(f'<let name="{deep_i64}" type="i64" value="i64(v) - i64({sub_i64})"/>')
        main.append(f'<let name="{neg_i32}" type="i32" value="i32(v) - i32({sub_i32})"/>')
        conds = {
            "u64": self.narrowing_conditions(wide_u64, "u64", other=mid_u64),
            "u32": self.narrowing_conditions(high_u32, "u32"),
            "i64": self.narrowing_conditions(deep_i64, "i64"),
            "i32": self.narrowing_conditions(neg_i32, "i32"),
        }
        base_by_type = {"u64": wide_u64, "u32": high_u32, "i64": deep_i64, "i32": neg_i32}
        cast_by_type = {"u64": "u32", "u32": "u64", "i64": "i32", "i32": "i64"}
        cast_pool = (
            f"u32({wide_u64})", f"u32({mid_u64})", f"i32({deep_i64})",
            f"u64({high_u32})", f"i64({neg_i32})",
            f"u64(u32({wide_u64}))", f"u64(i32({deep_i64}))",
            f"i64({high_u32})", f"u64({deep_i64})",
            f"u32({wide_u64} + {mid_u64})", f"i32({deep_i64} - i64(v))",
            f"u32({wide_u64} &gt;&gt; 32)", f"u32({mid_u64} &gt;&gt; 32)",
            f"u64({high_u32} + u32(v))", f"i64({neg_i32} - i32(v))",
            f"u32({wide_u64}) + u32(1)", f"u64({high_u32}) + u64(1)",
        )

        # 1. Single-arm guard ifs, then a cast of the compared variable after.
        for type_name in ("u64", "u32", "i64", "i32"):
            cond = rng.choice(conds[type_name])
            main.append(f'<if test="{cond}"><print value="{rng.choice(cast_pool)}"/>'
                        f'<print value="{rng.choice(cast_pool)}"/></if>')
            main.append(f'<print value="{cast_by_type[type_name]}({base_by_type[type_name]})"/>')
        for expression in (f"u32({wide_u64})", f"u32({mid_u64})", f"i32({deep_i64})",
                           f"u64({high_u32})", f"i64({neg_i32})"):
            main.append(f'<print value="{expression}"/>')

        # 2. if/else merges: both arms reassign the tested variable, the cast
        #    runs in each arm and again after the two exit facts are hulled.
        for type_name, up, down in (
                ("u64", "4294967296", "2147483648"),
                ("u32", "u32(2147483647)", "u32(1)"),
                ("i64", "i64(-4294967296)", "i64(2147483647)"),
                ("i32", "i32(-2147483648)", "i32(1)")):
            m = self.fresh("ng")
            cast_of = cast_by_type[type_name]
            other = mid_u64 if type_name == "u64" else None
            cond = rng.choice(self.narrowing_conditions(m, type_name, other=other))
            main.append(f'<let name="{m}" type="{type_name}" value="{base_by_type[type_name]}"/>')
            main.append(f'<if test="{cond}"><set name="{m}" value="{m} + {up}"/>'
                        f'<print value="{cast_of}({m})"/>'
                        f'<else><set name="{m}" value="{m} - {down}"/>'
                        f'<print value="{cast_of}({m})"/></else></if>')
            main.append(f'<print value="{cast_of}({m})"/>')
            if cast_of in ("u32", "i32"):
                main.append(f'<print value="u64({cast_of}({m}))"/>')

        # 3. while loops: the wide variable is part of the loop test and is
        #    updated each iteration, so the head/exit facts are exercised.
        for type_name, step in (
                ("u64", "4294967296"), ("u32", "u32(1)"),
                ("i64", "i64(-4294967296)"), ("i32", "i32(-1)")):
            m = self.fresh("ng")
            c = self.fresh("nc")
            cast_of = cast_by_type[type_name]
            other = mid_u64 if type_name == "u64" else None
            cond = rng.choice(self.narrowing_conditions(m, type_name, other=other))
            main.append(f'<let name="{m}" type="{type_name}" value="{base_by_type[type_name]}"/>')
            main.append(f'<let name="{c}" value="0"/>')
            main.append(f'<while test="{c} &lt; 3 and {cond}" max="3">'
                        f'<print value="{cast_of}({m})"/>'
                        f'<print value="{cast_of}({m} + {step})"/>'
                        f'<set name="{c}" value="{c} + 1"/>'
                        f'<set name="{m}" value="{m} + {step}"/></while>')
            main.append(f'<print value="{cast_of}({m})"/>')
        # A counter-less while whose test is the wide comparison itself; max=
        # bounds the iterations and the exit fact follows the loop.
        m = self.fresh("ng")
        main.append(f'<let name="{m}" type="u64" value="{wide_u64}"/>')
        main.append(f'<while test="{m} &gt; 4294967296" max="4">'
                    f'<print value="u32({m})"/>'
                    f'<set name="{m}" value="{m} - 1000000000"/></while>')
        main.append(f'<print value="u32({m})"/>')
        m = self.fresh("ng")
        main.append(f'<let name="{m}" type="i64" value="{deep_i64}"/>')
        main.append(f'<while test="{m} &lt; i64(0)" max="3">'
                    f'<print value="i32({m})"/>'
                    f'<set name="{m}" value="{m} + i64(1500000000)"/></while>')
        main.append(f'<print value="i32({m})"/>')

        # 4. for loop: the body narrows a wide value that it also updates.
        m = self.fresh("ng")
        index = self.fresh("nk")
        main.append(f'<let name="{m}" type="u64" value="{wide_u64}"/>')
        main.append(f'<for name="{index}" from="0" to="3">'
                    f'<print value="u32({m})"/>'
                    f'<set name="{m}" value="{m} + 4294967296"/></for>')
        main.append(f'<print value="u32({m})"/>')

        # 5. switch variants: big 64-bit case constants, unsigned and signed.
        variant = rng.choice(("u64", "u64", "i64", "u32", "i32"))
        if variant == "u64":
            first = int(base_u64)
            main.append(f'<switch expr="{wide_u64}">'
                        f'<case value="{first}"><print value="u32({wide_u64})"/></case>'
                        f'<case value="{first + 1}">'
                        f'<set name="{wide_u64}" value="{wide_u64} + 4294967296"/>'
                        f'<print value="u32({wide_u64})"/></case>'
                        f'<default><print value="u32({wide_u64} + 1)"/></default></switch>')
            main.append(f'<print value="u32({wide_u64})"/>')
        elif variant == "i64":
            negative = -int(sub_i64)
            main.append(f'<switch expr="{deep_i64}">'
                        f'<case value="{negative}"><print value="i32({deep_i64})"/></case>'
                        f'<case value="{negative + 1}">'
                        f'<set name="{deep_i64}" value="{deep_i64} + i64(4294967296)"/>'
                        f'<print value="i32({deep_i64})"/></case>'
                        f'<default><print value="i32({deep_i64} - i64(1))"/></default></switch>')
            main.append(f'<print value="i32({deep_i64})"/>')
        elif variant == "u32":
            main.append(f'<switch expr="{high_u32} % u32(4)">'
                        f'<case value="0"><print value="u64({high_u32})"/></case>'
                        f'<case value="1"><set name="{high_u32}" '
                        f'value="{high_u32} + u32(2147483647)"/>'
                        f'<print value="u64({high_u32})"/></case>'
                        f'<default><print value="u64({high_u32} + u32(1))"/></default></switch>')
            main.append(f'<print value="u64({high_u32})"/>')
        else:
            main.append(f'<switch expr="{neg_i32} % i32(3)">'
                        f'<case value="-1"><print value="i64({neg_i32})"/></case>'
                        f'<case value="0"><set name="{neg_i32}" '
                        f'value="{neg_i32} - i32(2147483647)"/>'
                        f'<print value="i64({neg_i32})"/></case>'
                        f'<default><print value="i64({neg_i32} - i32(1))"/></default></switch>')
            main.append(f'<print value="i64({neg_i32})"/>')

        # 6. Guard-return functions: a taken branch leaves through <return>, so
        #    the cast after the guard runs only on the negated test.
        unsigned_fn = self.fresh("nfn")
        u_wide = self.fresh("nua")
        u_deep = self.fresh("nub")
        u_sum = self.fresh("nuc")
        functions.append(
            f'<function name="{unsigned_fn}" params="x:u64,y:i64,w:u32,z:i32" returns="u64">'
            f'<if test="x &gt; 4294967296"><return value="u64(u32(x))"/></if>'
            f'<let name="{u_wide}" type="u32" value="u32(x)"/>'
            f'<if test="y &lt; i64(0)"><return value="u64({u_wide}) + u64(i32(y)) + u64(w)"/></if>'
            f'<let name="{u_deep}" type="i32" value="i32(y)"/>'
            f'<let name="{u_sum}" type="u32" value="u32(x) + u32(w)"/>'
            f'<return value="u64({u_deep}) + u64({u_wide}) + u64({u_sum}) + u64(w) + u64(z)"/></function>')
        signed_fn = self.fresh("nfs")
        s_narrow = self.fresh("nsa")
        s_sum = self.fresh("nsb")
        functions.append(
            f'<function name="{signed_fn}" params="y:i64,z:i32,w:u32" returns="i64">'
            f'<if test="y &gt;= i64(0)"><return value="i64(z) - i64(w)"/></if>'
            f'<let name="{s_narrow}" type="i32" value="i32(y)"/>'
            f'<if test="z &gt;= i32(0)"><return value="i64({s_narrow}) + i64(z)"/></if>'
            f'<let name="{s_sum}" type="i32" value="i32(y + i64(z))"/>'
            f'<return value="i64({s_narrow}) + i64({s_sum}) + i64(z) + i64(w)"/></function>')
        main.append(f'<print value="{unsigned_fn}({wide_u64}, {deep_i64}, {high_u32}, {neg_i32})"/>')
        main.append(f'<print value="{unsigned_fn}({mid_u64}, i64(0), {high_u32}, {neg_i32})"/>')
        main.append(f'<print value="{unsigned_fn}(v, {deep_i64}, {high_u32}, {neg_i32})"/>')
        main.append(f'<print value="{signed_fn}({deep_i64}, {neg_i32}, {high_u32})"/>')
        main.append(f'<print value="{signed_fn}(i64(5), {neg_i32}, {high_u32})"/>')
        return [], functions, main

    # -- Round 5: control-flow scenes (elseif chains, break, continue) ------
    def control_test(self, acc: str, sel: str, index: int) -> str:
        """A fault-free boolean test over two u64 scalars of ``scene_control``."""
        rng = self.rng
        modulus = rng.choice((2, 3, 4, 5, 7))
        pick = rng.random()
        if pick < 0.3:
            return f"{sel} % {modulus} == {index % modulus}"
        if pick < 0.55:
            operator = rng.choice(("==", "!=", "&gt;", "&lt;", "&gt;=", "&lt;="))
            return f"({sel} % {modulus}) {operator} {rng.choice(COMPARISON_CONSTANTS)}"
        if pick < 0.8:
            operator = rng.choice(("&gt;", "&lt;", "==", "!="))
            return f"({acc} % {modulus}) {operator} {rng.choice(COMPARISON_CONSTANTS)}"
        joiner = rng.choice(("and", "or"))
        return (f"({sel} % {modulus} == {index % modulus}) {joiner} "
                f"({acc} &lt; {rng.randint(2, 12)})")

    def control_chain(self, acc: str, sel: str, bodies: list[str],
                      final: str | None, test=None) -> str:
        """A flat sibling chain ``<if>…</if><elseif>…</elseif>[<else>…</else>]``.

        ``bodies`` holds the head branch plus one body per ``<elseif>`` link,
        so three bodies give a two-link chain; ``final`` is the closing
        ``<else>`` body or ``None``. Each arm is a complete statement list
        (a ``<return>``/``<break>``/``<continue>`` ends it). ``test`` builds the
        ``index``-th guard expression; it defaults to :meth:`control_test` over
        the two ``u64`` scalars ``acc`` and ``sel``.
        """
        make_test = test or (lambda index: self.control_test(acc, sel, index))
        tests = [make_test(0)]
        tests += [make_test(link) for link in range(1, len(bodies))]
        parts = [f'<if test="{tests[0]}">{bodies[0]}</if>']
        for test, body in zip(tests[1:], bodies[1:]):
            parts.append(f'<elseif test="{test}">{body}</elseif>')
        if final is not None:
            parts.append(f"<else>{final}</else>")
        return "".join(parts)

    def scene_control(self) -> tuple[list[str], list[str], list[str]]:
        """Flat <elseif> chains and nested <break>/<continue> in bounded loops.

        The scalar core writes only <if>/<else>, <repeat>, <for> and <while>;
        this scene reaches the two control-flow forms it never generates. Every
        <break>/<continue> sits inside an enclosing <repeat>/<while> and is the
        last statement of its branch or case body -- the placement the checker
        enforces inside functions -- so the same shapes are legal in <main> and
        in a function. Loop counts include the boundary values 0, 1 and 2, the
        loops nest so an inner break/continue must target the nearest loop, and
        the scalar chains keep plain u64 values. Blocks 6-9 then close the
        Round 5 coverage blind spots: side-effecting helper calls under
        short-circuit and/or in guards, <switch> inside loops with case-arm
        break/continue, early <return> inside loops and <elseif> arms of helper
        functions, a struct-returning constructor compared in guards, and u32/i32
        narrowing carried across loop continue/break merges at the 2**31/2**32
        edges.
        """
        rng = self.rng
        decls: list[str] = []
        functions: list[str] = []
        main: list[str] = []
        acc = self.fresh("cfa")
        sel = self.fresh("cfs")
        main.append(f'<let name="{acc}" value="{rng.choice(("0", "1", "2", "3", "5"))}"/>')
        main.append(f'<let name="{sel}" value="(v + {rng.randint(0, 11)}) * {rng.randint(1, 5)}"/>')

        def value_of(name: str, other: str) -> str:
            return rng.choice([
                f"{name} + {rng.randint(1, 9)}",
                f"{name} ^ {rng.randint(1, 15)}",
                f"{name} * {rng.choice((2, 3, 5))}",
                f"({name} &gt;&gt; 1) + {rng.randint(1, 7)}",
                f"({name} + {other}) ^ {rng.randint(1, 7)}",
                f"{name} - {rng.randint(1, 4)}",
            ])

        def arm(name: str, other: str, *, terminal: str | None = None,
                prints: bool = True) -> str:
            parts: list[str] = []
            for _ in range(rng.randint(1, 2)):
                if prints and rng.random() < 0.45:
                    parts.append(f'<print value="{name}"/>')
                else:
                    parts.append(f'<set name="{name}" value="{value_of(name, other)}"/>')
            if terminal == "return":
                parts.append(f'<return value="{value_of(name, other)}"/>')
            elif terminal is not None:
                parts.append(f"<{terminal}/>")
            return "".join(parts)

        # 1. A flat <elseif> chain in <main>: 2-4 branches, usually closed by
        #    a final <else>.
        links = rng.choice((1, 2, 2, 3))
        main.append(self.control_chain(
            acc, sel, [arm(acc, sel) for _ in range(links + 1)],
            arm(acc, sel) if rng.random() < 0.7 else None))
        main.append(f'<print value="{acc}"/>')

        # 2. <repeat> with <break> and <continue> in plain branches.
        count = rng.choice((1, 1, 2, 3, 4, 8))
        main.append(
            f'<repeat times="{count}">'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            f'<if test="{self.control_test(acc, sel, 1)}">'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/></if>'
            f'<if test="{self.control_test(acc, sel, 2)}"><break/></if>'
            f'<if test="{self.control_test(acc, sel, 3)}"><continue/></if>'
            f'<print value="{acc}"/></repeat>')

        # 3. A chain inside <repeat> whose arms end in <continue> and <break>;
        #    the count may be 0 (zero-trip boundary).
        count = rng.choice((0, 1, 2, 3, 4, 4))
        bodies = [arm(acc, sel), arm(acc, sel, terminal="continue"),
                  arm(acc, sel, terminal="break")]
        main.append(
            f'<repeat times="{count}">'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            + self.control_chain(acc, sel, bodies,
                                 arm(acc, sel) if rng.random() < 0.6 else None)
            + f'<print value="{acc}"/></repeat>')

        # 4. Nested loops: the inner <break>/<continue> targets the inner loop
        #    and the outer one the outer loop. One variant puts the outer
        #    <continue> before the counter update, so only max= ends the loop.
        outer = rng.choice((1, 1, 2, 3))
        inner = rng.choice((1, 2, 2, 3, 4))
        counter = self.fresh("cfw")
        inner_body = (
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            f'<if test="{self.control_test(acc, sel, 1)}"><break/></if>'
            f'<if test="{self.control_test(acc, sel, 2)}"><continue/></if>'
            f'<print value="{acc}"/>')
        if rng.random() < 0.5:
            main.append(
                f'<let name="{counter}" value="0"/>'
                f'<while test="{counter} &lt; {outer}" max="{outer}">'
                f'<set name="{counter}" value="{counter} + 1"/>'
                f'<repeat times="{inner}">{inner_body}</repeat>'
                f'<if test="{self.control_test(acc, sel, 3)}"><break/></if>'
                f'<if test="{self.control_test(acc, sel, 4)}"><continue/></if>'
                f'<set name="{acc}" value="{value_of(acc, sel)}"/></while>')
        else:
            main.append(
                f'<let name="{counter}" value="0"/>'
                f'<while test="{counter} &lt; {outer}" max="{outer}">'
                f'<repeat times="{inner}">{inner_body}</repeat>'
                f'<if test="{self.control_test(acc, sel, 3)}"><continue/></if>'
                f'<set name="{counter}" value="{counter} + 1"/>'
                f'<if test="{self.control_test(acc, sel, 4)}"><break/></if>'
                f'<set name="{acc}" value="{value_of(acc, sel)}"/></while>')

        # 5. The same loop control inside a function: the chain arms end in
        #    <continue>/<break> and <return> stays the function's last child.
        fn = self.fresh("cfn")
        param = self.fresh("cfx")
        local = self.fresh("cfl")
        fn_count = rng.choice((1, 1, 2, 3, 4))
        functions.append(
            f'<function name="{fn}" params="{param}:u64" returns="u64">'
            f'<let name="{local}" value="{param}"/>'
            f'<repeat times="{fn_count}">'
            f'<set name="{local}" value="{local} + {rng.randint(1, 9)}"/>'
            + self.control_chain(
                local, param,
                [arm(local, param, prints=False),
                 arm(local, param, prints=False, terminal="continue"),
                 arm(local, param, prints=False, terminal="break")],
                arm(local, param, prints=False))
            + f'</repeat><return value="{local}"/></function>')
        main.append(f'<print value="{fn}({rng.randint(0, 9)})"/>')
        main.append(f'<print value="{fn}(v)"/>')

        # 6. Side-effecting helper calls under short-circuit and/or in <elseif>
        #    chains and loop guards: each call mutates a bounded array, so a
        #    skipped right operand on the short-circuit path changes the array
        #    values the prints below observe.
        arr = self.fresh("cfr")
        bump = self.fresh("cfb")
        flag = self.fresh("cfq")
        main.append(f'<array name="{arr}" type="u64" length="4"/>')
        for slot in range(4):
            main.append(f'<store name="{arr}" index="{slot}" '
                        f'value="{rng.randint(0, 3)}"/>')
        functions.append(
            f'<function name="{bump}" params="a:u64[],i:u64,d:u64" returns="u64">'
            f'<store name="a" index="i" value="a[i] + d"/>'
            f'<return value="a[i]"/></function>')
        functions.append(
            f'<function name="{flag}" params="a:u64[],i:u64" returns="bool">'
            f'<store name="a" index="i" value="a[i] + 1"/>'
            f'<return value="a[i] % 2 == 0"/></function>')

        def effect_test(index: int) -> str:
            """A guard with side-effecting calls joined by short-circuit and/or."""
            def term() -> str:
                slot = rng.randrange(4)
                pick = rng.random()
                if pick < 0.45:
                    delta = rng.randint(1, 5)
                    operator = rng.choice(("==", "!=", "&gt;", "&lt;", "&gt;=", "&lt;="))
                    return (f"({bump}({arr}, {slot}, {delta}) % "
                            f"{rng.choice((3, 4, 5, 7))}) {operator} {rng.randint(0, 6)}")
                if pick < 0.8:
                    return f"{flag}({arr}, {slot})"
                return f"not {flag}({arr}, {slot})"
            expression = f"({term()} {rng.choice(('and', 'or'))} {term()})"
            if rng.random() < 0.4:
                expression = (f"({expression} {rng.choice(('and', 'or'))} "
                              f"({self.control_test(acc, sel, index)}))")
            return expression

        effect_links = rng.choice((1, 2, 2))
        main.append(self.control_chain(
            acc, sel, [arm(acc, sel) for _ in range(effect_links + 1)],
            arm(acc, sel) if rng.random() < 0.7 else None,
            test=effect_test))
        main.append(f'<print value="{acc}"/>')
        guard_count = rng.choice((3, 4, 6))
        guard_counter = self.fresh("cfg")
        main.append(
            f'<let name="{guard_counter}" value="0"/>'
            f'<while test="{guard_counter} &lt; {guard_count} and ({effect_test(0)})" '
            f'max="{guard_count}">'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            f'<if test="{effect_test(1)}"><continue/></if>'
            f'<set name="{guard_counter}" value="{guard_counter} + 1"/>'
            f'<if test="{effect_test(2)}"><break/></if>'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/></while>')
        effect_rounds = rng.choice((2, 3, 5))
        main.append(
            f'<repeat times="{effect_rounds}">'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            + self.control_chain(
                acc, sel,
                [arm(acc, sel, terminal="continue"), arm(acc, sel, terminal="break")],
                arm(acc, sel) if rng.random() < 0.5 else None,
                test=effect_test)
            + '</repeat>')
        main.append(f'<print value="{acc}"/>')
        for slot in range(4):
            main.append(f'<print value="{arr}[{slot}]"/>')

        # 7. <switch> inside loops whose <case> arms end in <continue>/<break>.
        #    The subject is a modulo or a call, so the switch also runs through
        #    its subject temporary inside the loop; the function variant has no
        #    prints and falls through to a final <return>.
        def switch_arms(name: str, other: str, subject: str, *, prints: bool,
                        pool: tuple[int, ...] = (0, 1, 2, 3)) -> str:
            values = rng.sample(pool, rng.randint(2, min(4, len(pool))))
            terminals: list[str | None] = ["continue", "break"]
            terminals += [None] * (len(values) - 2)
            rng.shuffle(terminals)
            parts = [f'<switch expr="{subject}">']
            for value, terminal in zip(values, terminals):
                body = [f'<set name="{name}" value="{value_of(name, other)}"/>']
                if prints and rng.random() < 0.5:
                    body.append(f'<print value="{name}"/>')
                if terminal == "continue":
                    body.append("<continue/>")
                elif terminal == "break":
                    body.append("<break/>")
                parts.append(f'<case value="{value}">{"".join(body)}</case>')
            if rng.random() < 0.7:
                default_body = [f'<set name="{name}" value="{value_of(name, other)}"/>']
                if prints and rng.random() < 0.5:
                    default_body.append(f'<print value="{name}"/>')
                parts.append(f'<default>{"".join(default_body)}</default>')
            parts.append('</switch>')
            return "".join(parts)

        switch_rounds = rng.choice((2, 3, 4, 6))
        main.append(
            f'<repeat times="{switch_rounds}">'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            + switch_arms(acc, sel, f"({acc} + {rng.randint(0, 5)}) % 4", prints=True)
            + f'<set name="{acc}" value="{value_of(acc, sel)}"/></repeat>')
        switch_counter = self.fresh("cfc")
        switch_max = rng.choice((3, 4, 5))
        main.append(
            f'<let name="{switch_counter}" value="0"/>'
            f'<while test="{switch_counter} &lt; {switch_max}" max="{switch_max}">'
            f'<set name="{switch_counter}" value="{switch_counter} + 1"/>'
            + switch_arms(acc, sel, f"{bump}({arr}, 2, 1) % 4", prints=True)
            + f'<set name="{acc}" value="{value_of(acc, sel)}"/></while>')
        switch_fn = self.fresh("cfw")
        switch_param = self.fresh("cfz")
        switch_local = self.fresh("cfm")
        switch_k = self.fresh("cfj")
        fn_rounds = rng.choice((2, 3, 4))
        functions.append(
            f'<function name="{switch_fn}" params="{switch_param}:u64" returns="u64">'
            f'<let name="{switch_local}" value="{switch_param}"/>'
            f'<let name="{switch_k}" value="0"/>'
            f'<while test="{switch_k} &lt; {fn_rounds}" max="{fn_rounds}">'
            f'<set name="{switch_k}" value="{switch_k} + 1"/>'
            + switch_arms(switch_local, switch_param,
                          f"({switch_local} + {switch_k}) % 3", prints=False,
                          pool=(0, 1, 2))
            + f'<set name="{switch_local}" value="{switch_local} + {switch_k}"/></while>'
            f'<return value="{switch_local} + {switch_k}"/></function>')
        main.append(f'<print value="{switch_fn}({rng.randint(0, 9)})"/>')
        main.append(f'<print value="{switch_fn}(v)"/>')

        # 8. Early <return> inside loops and <elseif> arms of helper functions:
        #    a taken return leaves from the middle of a loop body or a chain
        #    link, and a typed u32 local rides along the loop control merges.
        rfn = self.fresh("cfu")
        rparam = self.fresh("cfy")
        rlocal = self.fresh("cfv")
        rwide = self.fresh("cfd")
        rcount = self.fresh("cfk")
        rmax = rng.choice((3, 4, 6))
        functions.append(
            f'<function name="{rfn}" params="{rparam}:u64" returns="u64">'
            f'<let name="{rlocal}" value="{rparam}"/>'
            f'<let name="{rwide}" type="u32" value="u32({rparam} + 4294967296)"/>'
            f'<let name="{rcount}" value="0"/>'
            f'<while test="{rcount} &lt; {rmax}" max="{rmax}">'
            f'<set name="{rcount}" value="{rcount} + 1"/>'
            f'<set name="{rlocal}" value="{value_of(rlocal, rparam)}"/>'
            f'<if test="{self.control_test(rlocal, rparam, 1)}">'
            f'<return value="{rlocal} + u64({rwide})"/></if>'
            f'<if test="{self.control_test(rlocal, rparam, 2)}"><continue/></if>'
            f'<set name="{rwide}" value="{rwide} + u32({rcount})"/>'
            f'<if test="{self.control_test(rlocal, rparam, 3)}"><break/></if>'
            f'<set name="{rlocal}" value="{rlocal} + u64({rwide})"/></while>'
            f'<return value="{rlocal} + {rcount}"/></function>')
        main.append(f'<print value="{rfn}({rng.randint(0, 9)})"/>')
        main.append(f'<print value="{rfn}(v)"/>')
        efn = self.fresh("cfe")
        eparam = self.fresh("cft")
        elocal = self.fresh("cfl")
        erounds = rng.choice((1, 2, 3, 4, 5))
        functions.append(
            f'<function name="{efn}" params="{eparam}:u64" returns="u64">'
            f'<let name="{elocal}" value="{eparam}"/>'
            f'<repeat times="{erounds}">'
            f'<set name="{elocal}" value="{value_of(elocal, eparam)}"/>'
            + self.control_chain(
                elocal, eparam,
                [arm(elocal, eparam, prints=False),
                 arm(elocal, eparam, prints=False, terminal="return"),
                 arm(elocal, eparam, prints=False, terminal="return"),
                 arm(elocal, eparam, prints=False, terminal="break")],
                arm(elocal, eparam, prints=False))
            + f'</repeat><return value="{elocal}"/></function>')
        main.append(f'<print value="{efn}({rng.randint(0, 9)})"/>')
        main.append(f'<print value="{efn}(v)"/>')

        # 9. Typed payloads in control flow: a constructor call returning a
        #    struct sits inside <elseif> and loop guards (a hoisted struct temp)
        #    and a struct array index; u32/i32 locals and casts cross while,
        #    repeat and for loop <continue>/<break> merges at the 2**31/2**32
        #    edges.
        spec = self.fresh("Cfd")
        decls.append(f'<struct name="{spec}"><field name="x" type="u64"/>'
                     f'<field name="y" type="u64"/></struct>')
        mk = self.fresh("cfmk")
        mk_local = self.fresh("cfp")
        functions.append(
            f'<function name="{mk}" params="x:u64,y:u64" returns="{spec}">'
            f'<let name="{mk_local}" type="{spec}"/>'
            f'<set name="{mk_local}.x" value="x"/>'
            f'<set name="{mk_local}.y" value="y"/>'
            f'<return value="{mk_local}"/></function>')
        svar = self.fresh("cfsv")
        tvar = self.fresh("cftv")
        starr = self.fresh("cfst")
        main.append(f'<let name="{svar}" type="{spec}"/>')
        main.append(f'<set name="{svar}.x" value="{rng.randint(0, 3)}"/>'
                    f'<set name="{svar}.y" value="{rng.randint(0, 3)}"/>')
        main.append(f'<let name="{tvar}" type="{spec}" value="{svar}"/>')
        main.append(f'<set name="{tvar}.x" value="{tvar}.x + {rng.randint(1, 2)}"/>')
        main.append(f'<array name="{starr}" type="{spec}" length="3"/>')
        for slot in range(3):
            main.append(f'<set name="{starr}[{slot}].x" value="{slot + 1}"/>'
                        f'<set name="{starr}[{slot}].y" value="{(slot + 1) * 2}"/>')
        struct_counter = self.fresh("cfsc")
        struct_guards = [
            f"{mk}({acc}, {sel}) == {svar}",
            f"{mk}({acc}, {sel}) != {tvar}",
            f"{starr}[({struct_counter} + 1) % 3] == {svar}",
            f"{starr}[{bump}({arr}, 3, 1) % 3] != {tvar}",
        ]

        def struct_test(index: int) -> str:
            guard = rng.choice(struct_guards)
            return (f"({guard} {rng.choice(('and', 'or'))} "
                    f"({self.control_test(acc, sel, index)}))")

        struct_rounds = rng.choice((2, 3, 4))
        main.append(
            f'<let name="{struct_counter}" value="0"/>'
            f'<repeat times="{struct_rounds}">'
            f'<set name="{struct_counter}" value="{struct_counter} + 1"/>'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            + self.control_chain(
                acc, sel,
                [arm(acc, sel, terminal="continue"),
                 arm(acc, sel, terminal="break")],
                arm(acc, sel) if rng.random() < 0.6 else None,
                test=struct_test)
            + '</repeat>')
        struct_max = rng.choice((3, 4, 5))
        main.append(
            f'<while test="{struct_counter} &lt; {struct_rounds + struct_max} and '
            f'(({mk}({acc}, {sel}) == {svar}) or ({self.control_test(acc, sel, 1)}))" '
            f'max="{struct_max}">'
            f'<set name="{struct_counter}" value="{struct_counter} + 1"/>'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/>'
            f'<if test="{self.control_test(acc, sel, 2)}"><continue/></if>'
            f'<if test="{self.control_test(acc, sel, 3)}"><break/></if>'
            f'<set name="{acc}" value="{value_of(acc, sel)}"/></while>')
        wide = self.fresh("cfv64")
        sgn = self.fresh("cfi64")
        narrow_u = self.fresh("cfu32")
        narrow_s = self.fresh("cfi32")
        main.append(f'<let name="{wide}" type="u64" '
                    f'value="v + {rng.choice(("4294967296", "4294967297", "8589934593", "17179869184"))}"/>')
        main.append(f'<let name="{sgn}" type="i64" '
                    f'value="i64(v) - i64({rng.choice(("4294967296", "4294967297", "6000000000"))})"/>')
        main.append(f'<let name="{narrow_u}" type="u32" value="u32({wide})"/>')
        main.append(f'<let name="{narrow_s}" type="i32" value="i32({sgn})"/>')
        narrow_counter = self.fresh("cfnc")
        narrow_max = rng.choice((4, 5, 7))
        wrap_u = rng.choice(("4294967295", "2147483648", "4294967296"))
        wrap_s = rng.choice(("4294967296", "2147483649", "6000000000"))
        main.append(
            f'<let name="{narrow_counter}" value="0"/>'
            f'<while test="{narrow_counter} &lt; {narrow_max}" max="{narrow_max}">'
            f'<set name="{narrow_counter}" value="{narrow_counter} + 1"/>'
            f'<set name="{wide}" value="{wide} + {wrap_u}"/>'
            f'<set name="{sgn}" value="{sgn} - i64({wrap_s})"/>'
            f'<if test="u32({wide}) % u32(3) == u32(0)"><continue/></if>'
            f'<print value="u64(u32({wide}))"/>'
            f'<print value="i64(i32({sgn}))"/>'
            f'<set name="{narrow_u}" value="{narrow_u} + u32({wide})"/>'
            f'<set name="{narrow_s}" value="{narrow_s} + i32({sgn})"/>'
            f'<print value="u64({narrow_u})"/>'
            f'<print value="i64({narrow_s})"/>'
            f'<if test="{narrow_u} == u32(2147483648)"><break/></if>'
            f'<print value="u64(u32({wide})) + u64({narrow_u})"/></while>')
        main.append(f'<print value="u64(u32({wide}))"/>')
        main.append(f'<print value="u64({narrow_u})"/>')
        main.append(f'<print value="i64(i32({sgn}))"/>')
        main.append(f'<print value="i64({narrow_s})"/>')
        narrow_let_u = self.fresh("cfnu")
        narrow_let_s = self.fresh("cfns")
        narrow_rounds = rng.choice((2, 3, 5))
        main.append(
            f'<repeat times="{narrow_rounds}">'
            f'<set name="{wide}" value="{wide} + 4294967295"/>'
            f'<set name="{sgn}" value="{sgn} + i64(4294967296)"/>'
            f'<if test="u32({wide}) == u32(4294967295)"><continue/></if>'
            f'<let name="{narrow_let_u}" type="u32" value="u32({wide} + 4294967296)"/>'
            f'<let name="{narrow_let_s}" type="i32" value="i32({sgn} + i64(4294967296))"/>'
            f'<print value="u64({narrow_let_u})"/>'
            f'<print value="i64({narrow_let_s})"/>'
            f'<if test="u32({wide}) == u32(0)"><break/></if>'
            f'<print value="u64(u32({wide})) + u64({narrow_u})"/></repeat>')
        main.append(f'<print value="{acc}"/>')
        return decls, functions, main

    # -- Round 6: N2.79 loop-versioning scene ------------------------------
    def scene_loop_versioning(self) -> tuple[list[str], list[str], list[str]]:
        """A runtime <input>-bounded leaf loop that reaches N2.79 versioning.

        The audit of PR #582 found the default fuzzer generated zero versioned
        loops in 900 programs, so ``_version_bounded_loops`` was never
        exercised. This scene always emits one qualifying loop: an unsigned
        ``while i <= n`` (or ``i < n``) over a runtime ``<input>`` bound
        ``n``, an array access at ``i``, ``i / D`` or ``i >> s`` before the
        loop body writes ``i``, and start/stride variations with an optional
        second array of a different length and scale. ``self.input_data`` is
        set to an ``n`` just below, at or just above the guard threshold
        ``D * length`` (``D * length + 1`` for ``<``), plus the type maximum,
        so the fast copy, the slow fallback and the out-of-bounds fault are
        all reached deterministically under the seed.
        """
        rng = self.rng
        main: list[str] = []
        type_ = rng.choice(("u64", "u64", "u64", "u32"))
        width = 32 if type_ == "u32" else 64
        width_max = (1 << width) - 1
        length = rng.choice((2, 3, 4, 5, 6, 8))

        def lit(value: int) -> str:
            return str(value) if type_ == "u64" else f"u32({value})"

        def show(expr: str) -> str:
            return expr if type_ == "u64" else f"u64({expr})"

        arr = self.fresh("lva")
        main.append(f'<array name="{arr}" type="{type_}" length="{length}"/>')
        bound = self.fresh("lvn")
        main.append(f'<input name="{bound}" type="{type_}"/>')
        fill = self.fresh("lvf")
        init = f"{fill} + 10" if type_ == "u64" else f"u32({fill}) + u32(10)"
        main.append(f'<for name="{fill}" from="0" to="{length - 1}">'
                    f'<store name="{arr}" index="{fill}" value="{init}"/></for>')

        def index_of(var: str, seed_roll: float) -> tuple[str, int]:
            if seed_roll < 0.4:
                return var, 1
            if seed_roll < 0.75:
                divisor = rng.choice((2, 3, 4, 5, 8, 16, 64))
                return f"{var} / {divisor}", divisor
            shift = rng.choice((1, 2, 3, 4, 6))
            return f"{var} >> {shift}", 1 << shift

        var = self.fresh("lvi")
        acc = self.fresh("lvs")
        idx_a, scale = index_of(var, rng.random())
        inclusive = rng.random() < 0.5
        threshold = scale * length if inclusive else scale * length + 1
        start = rng.choice((0, 0, 0, 1, 2, 3))
        step = rng.choice((1, 1, 1, 2, 3, 5))
        main.append(f'<let name="{var}" type="{type_}" value="{lit(start)}"/>')
        main.append(f'<let name="{acc}" type="{type_}" value="{lit(rng.choice((0, 0, 1, 7)))}"/>')

        second = None
        if rng.random() < 0.5:
            other = self.fresh("lvb")
            other_len = rng.choice((1, 2, 3, 4, 5, 6))
            main.append(f'<array name="{other}" type="{type_}" length="{other_len}"/>')
            other_fill = self.fresh("lvg")
            other_init = (f"{other_fill} + 1" if type_ == "u64"
                          else f"u32({other_fill}) + u32(1)")
            main.append(f'<for name="{other_fill}" from="0" to="{other_len - 1}">'
                        f'<store name="{other}" index="{other_fill}" '
                        f'value="{other_init}"/></for>')
            idx_b, _scale_b = index_of(var, rng.random())
            second = (other, other_len, idx_b)

        # Qualifying access first, before the body writes ``var``.
        body = [f'<store name="{arr}" index="{idx_a}" '
                f'value="{acc} + {lit(1)}"/>']
        for _ in range(rng.randint(0, 2)):
            kind = rng.random()
            if kind < 0.35:
                body.append(f'<set name="{acc}" value="{acc} + {arr}[{idx_a}]"/>')
            elif kind < 0.6 and second is not None:
                other, _other_len, idx_b = second
                body.append(f'<store name="{other}" index="{idx_b}" '
                            f'value="{acc} + {lit(2)}"/>')
            elif kind < 0.8:
                body.append(f'<if test="{var} == {acc}">'
                            f'<set name="{acc}" value="{acc} + {lit(2)}"/></if>')
            elif second is not None:
                other, _other_len, idx_b = second
                body.append(f'<if test="{var} &lt;= {bound}">'
                            f'<store name="{other}" index="{idx_b}" '
                            f'value="{acc} + {lit(3)}"/></if>')
            else:
                body.append(f'<if test="{var} &lt;= {bound}">'
                            f'<store name="{arr}" index="{idx_a}" '
                            f'value="{acc} + {lit(3)}"/></if>')
        body.append(f'<set name="{var}" value="{var} + {lit(step)}"/>')
        compare = "&lt;=" if inclusive else "&lt;"
        main.append(f'<while test="{var} {compare} {bound}">'
                    + "".join(body) + "</while>")

        main.append(f'<print value="{show(acc)}"/>')
        main.append(f'<print value="{show(f"{arr}[0]")}"/>')
        main.append(f'<print value="{show(f"{arr}[{length - 1}]")}"/>')
        if second is not None:
            other, other_len, _idx_b = second
            main.append(f'<print value="{show(f"{other}[0]")}"/>')
            main.append(f'<print value="{show(f"{other}[{other_len - 1}]")}"/>')

        # Boundary n around the guard threshold: fast copy below it, slow
        # guard fallback at/above it (which faults at the first out-of-range
        # index), plus zero-iteration and type-maximum inputs.
        roll = rng.random()
        if roll < 0.18:
            n = threshold - 1
        elif roll < 0.32:
            n = threshold
        elif roll < 0.46:
            n = threshold + 1
        elif roll < 0.56:
            n = threshold - 2
        elif roll < 0.64:
            n = threshold + 2
        elif roll < 0.78:
            n = max(0, threshold - rng.randint(3, 7))
        elif roll < 0.95:
            n = rng.choice((0, 1, 2, start))
        else:
            n = width_max
        n = max(0, min(n, width_max))
        self.input_data = f"{n}\n".encode("ascii")
        return [], [], main

    def program(self) -> str:

        rng = self.rng
        self.scene_uid = 0
        self.input_data = b""
        functions = []
        for index in range(rng.randint(0, 2)):
            names = ["v"]
            body = ['<let name="v" value="x"/>']
            if rng.random() < 0.5:
                body.append('<let name="w" type="u64" value="3"/>')
                names.append("w")
            body.extend(self.statements(names, 1))
            body.append('<return value="v"/>')
            functions.append(f'<function name="fn{index}" params="x:u64" returns="u64">'
                             + "".join(body) + "</function>")
        scalar_functions = len(functions)
        names = ["v"]
        main = ['<let name="v" value="' + rng.choice(CONSTANTS[:8]) + '"/>']
        main.extend(self.statements(names, 0, prints=True))
        for index in range(scalar_functions):
            main.append(f'<print value="fn{index}({rng.choice(CONSTANTS[:8])})"/>')
        structs: list[str] = []
        scenes = ("struct", "array", "bytes", "switch", "six", "signed", "bool",
                  "narrowing", "control")
        for kind in rng.sample(scenes, rng.randint(2, 4)):
            decls, extra_functions, statements = getattr(self, f"scene_{kind}")()
            structs.extend(decls)
            functions.extend(extra_functions)
            main.extend(statements)
        # Round 6: always end with the N2.79 bounded-loop scene so every
        # default fuzz run (even one case) exercises loop versioning. It reads
        # stdin, so it comes after the other scenes that may print or fault.
        decls, extra_functions, statements = self.scene_loop_versioning()
        structs.extend(decls)
        functions.extend(extra_functions)
        main.extend(statements)
        main.append('<print value="v"/><halt/>')
        return (f"<program>{''.join(structs)}{''.join(functions)}"
                f"<main>{''.join(main)}</main></program>")


def coverage(ir, source: str) -> dict[str, int]:
    """Count the Round 2 feature constructs this program actually lowers."""
    counts = {key: 0 for key in COVERAGE_KEYS}
    counts["struct_defs"] = len(ir.structs)
    for function in ir.functions:
        if len(function.params) == 6:
            counts["six_param_functions"] += 1
        if isinstance(function.return_type, StructType):
            counts["struct_return_functions"] += 1
        elif function.return_type is Type.BOOL:
            counts["bool_return_functions"] += 1
        for param in function.params:
            kind = param.type
            if isinstance(kind, StructType):
                counts["struct_param_functions"] += 1
            elif isinstance(kind, ArrayType):
                counts["array_ref_functions"] += 1
            elif isinstance(kind, BytesType):
                counts["bytes_ref_functions"] += 1
            elif kind is Type.BOOL:
                counts["bool_param_functions"] += 1
    for stmt in ir.statements():
        if isinstance(stmt, StructDeclIR):
            counts["struct_locals"] += 1
        elif isinstance(stmt, LetIR):
            if isinstance(stmt.binding.type, StructType):
                counts["struct_copies"] += 1
            elif stmt.binding.type is Type.BOOL:
                counts["bool_lets"] += 1
        elif isinstance(stmt, SetIR):
            if stmt.binding.type is Type.BOOL:
                counts["bool_sets"] += 1
        elif isinstance(stmt, (SetFieldIR, ArraySetFieldIR)):
            counts["struct_writes"] += 1
        elif isinstance(stmt, StoreIR):
            if isinstance(stmt.array.type, BytesType):
                counts["bytes_stores"] += 1
            elif isinstance(stmt.array.type, ArrayType):
                counts["array_stores"] += 1
        elif isinstance(stmt, PrintBytesIR):
            counts["bytes_prints"] += 1
        elif isinstance(stmt, ArrayDeclIR):
            kind = stmt.binding.type
            if isinstance(kind, BytesType):
                counts["bytes_buffers"] += 1
            elif isinstance(kind, ArrayType):
                if isinstance(kind.element, StructType):
                    counts["struct_arrays"] += 1
                else:
                    counts["arrays"] += 1
    for expr in ir.expressions():
        if isinstance(expr, (FieldIR, ArrayFieldIR)):
            counts["struct_reads"] += 1
        elif isinstance(expr, ArrayLoadIR):
            counts["array_loads"] += 1
        elif isinstance(expr, CompareIR):
            if expr.left.type is Type.BOOL:
                counts["bool_compares"] += 1
        elif isinstance(expr, BoolOpIR):
            counts["bool_logic"] += 1
        elif isinstance(expr, NotIR):
            counts["bool_not"] += 1
        elif isinstance(expr, UnaryIR):
            if expr.op is UnaryOp.NEG:
                counts["signed_negations"] += 1
        elif isinstance(expr, BinaryIR):
            if (expr.op in (BinaryOp.DIV, BinaryOp.MOD)
                    and expr.type in (Type.I32, Type.I64)):
                counts["signed_division_ops"] += 1
        elif isinstance(expr, LiteralIR):
            if expr.value in INT_BOUNDARY_LITERALS:
                counts["signed_boundary_literals"] += 1
        elif isinstance(expr, CallIR):
            if len(expr.args) == 6:
                counts["six_arg_calls"] += 1
            if isinstance(expr.type, StructType):
                counts["struct_return_calls"] += 1
            elif expr.type is Type.BOOL:
                counts["bool_return_calls"] += 1
            for arg_type in expr.argument_types:
                if isinstance(arg_type, StructType):
                    counts["struct_param_calls"] += 1
                elif isinstance(arg_type, ArrayType):
                    counts["array_ref_calls"] += 1
                elif isinstance(arg_type, BytesType):
                    counts["bytes_ref_calls"] += 1
                elif arg_type is Type.BOOL:
                    counts["bool_param_calls"] += 1
    counts["switches"] = source.count("<switch ")
    counts["switch_cases"] = source.count("<case value=")
    counts["switch_defaults"] = source.count("<default>")
    counts["switch_negative_cases"] = len(re.findall(r'<case value="-', source))
    counts["switch_call_subjects"] = len(re.findall(r'<switch expr="[A-Za-z_]\w*\(', source))

    # Round 5: flat <elseif> chains and loop control, counted from the source
    # text the way the switch counters are. A chain starts at the <elseif> that
    # directly follows its head </if>; every later link is a plain <elseif>.
    counts["elseif_links"] = source.count("<elseif ")
    counts["elseif_chains"] = len(re.findall(r'</if><elseif ', source))
    counts["break_statements"] = source.count("<break/>")
    counts["continue_statements"] = source.count("<continue/>")

    # Round 5 expansion: the control-flow blind spots counted from the parsed
    # elements (returns inside loops/elseif arms, switches inside loops, case
    # arms ending in break/continue) and from test= guards (helper calls under
    # short-circuit and/or, struct-constructor temporaries named cfmkN).
    def walk_control(element, ancestors: list[str]) -> None:
        parent = ancestors[-1] if ancestors else None
        in_loop = any(tag in ("repeat", "while", "for") for tag in ancestors)
        if element.tag == "return":
            counts["loop_returns"] += int(in_loop)
            counts["elseif_return_arms"] += int(parent == "elseif")
        elif element.tag == "switch":
            counts["switch_in_loops"] += int(in_loop)
        elif element.tag == "break" and parent in ("case", "default"):
            counts["case_break_arms"] += 1
        elif element.tag == "continue" and parent in ("case", "default"):
            counts["case_continue_arms"] += 1
        for child in element.children:
            walk_control(child, ancestors + [element.tag])

    for root in parse_elements(source):
        walk_control(root, [])
    cast_call = re.compile(r"\b(?:u32|u64|i32|i64)\(")
    for test in re.findall(r'test="([^"]*)"', source):
        if re.findall(r"([A-Za-z_]\w*)\(", cast_call.sub("", test)):
            counts["guard_call_tests"] += 1
            if " and " in test or " or " in test:
                counts["guard_short_circuit_tests"] += 1
        if re.search(r"\bcfmk\d+\(", test):
            counts["guard_struct_temps"] += 1

    # Round 4: narrowing (64 -> 32) and widening (32 -> 64) conversions, split
    # by whether they sit inside a branch/loop body and whether they follow a
    # merged block (if/while/for) in the same statement list.
    def own_expressions(node):
        if isinstance(node, PrintValueIR):
            return (node.value,)
        if isinstance(node, PrintBytesIR):
            return ((node.offset, node.length) if node.offset is not None
                    else (node.length,))
        if isinstance(node, (LetIR, SetIR, ReturnIR, CallStmtIR)):
            return (node.value,) if node.value is not None else ()
        if isinstance(node, SetFieldIR):
            return (node.value,)
        if isinstance(node, ArraySetFieldIR):
            return (node.index, node.value)
        if isinstance(node, StoreIR):
            return (node.index, node.value)
        if isinstance(node, (IfIR, WhileIR)):
            return (node.test,)
        return ()

    def scan_expr(expr, in_branch: bool, after_branch: bool) -> None:
        if isinstance(expr, ConvertIR):
            source_type, target_type = expr.source_type, expr.type
            if isinstance(source_type, Type) and isinstance(target_type, Type):
                if source_type.width == 64 and target_type.width == 32:
                    counts["narrowing_conversions"] += 1
                    counts["narrowing_in_branches"] += int(in_branch)
                    counts["narrowing_after_branches"] += int(after_branch)
                elif source_type.width == 32 and target_type.width == 64:
                    counts["widening_conversions"] += 1
        for child in expr.children():
            scan_expr(child, in_branch, after_branch)

    def scan_nodes(nodes, in_branch: bool) -> None:
        follows_merge = False
        for node in nodes:
            for expression in own_expressions(node):
                scan_expr(expression, in_branch, follows_merge)
            if isinstance(node, IfIR):
                scan_nodes(node.body, True)
                scan_nodes(node.alternative, True)
            elif isinstance(node, (WhileIR, RepeatIR)):
                scan_nodes(node.body, True)
            follows_merge = isinstance(node, (IfIR, WhileIR, RepeatIR))

    scan_nodes(ir.entry, False)
    for function in ir.functions:
        scan_nodes(function.body, False)

    # Round 5 expansion: narrowing conversions (64 -> 32) that sit inside a
    # loop carrying its own <break>/<continue>, or in the statement right after
    # such a loop, where loop-carried range facts must not drop the truncation.
    def loop_flow(nodes) -> bool:
        for node in nodes:
            if isinstance(node, (BreakIR, ContinueIR)):
                return True
            if isinstance(node, IfIR) and (loop_flow(node.body)
                                          or loop_flow(node.alternative)):
                return True
        return False

    def narrowing_in(expr) -> int:
        found = 0
        if isinstance(expr, ConvertIR):
            if (isinstance(expr.source_type, Type) and isinstance(expr.type, Type)
                    and expr.source_type.width == 64 and expr.type.width == 32):
                found += 1
        for child in expr.children():
            found += narrowing_in(child)
        return found

    def scan_control_merges(nodes, active: bool) -> None:
        follows_loop = False
        for node in nodes:
            flow_loop = (isinstance(node, (WhileIR, RepeatIR))
                         and loop_flow(node.body))
            in_zone = active or follows_loop or (flow_loop and isinstance(node, WhileIR))
            if in_zone:
                for expression in own_expressions(node):
                    counts["narrowing_control_merges"] += narrowing_in(expression)
            if isinstance(node, IfIR):
                scan_control_merges(node.body, active)
                scan_control_merges(node.alternative, active)
            elif isinstance(node, (WhileIR, RepeatIR)):
                scan_control_merges(node.body, active or flow_loop)
            follows_loop = flow_loop

    scan_control_merges(ir.entry, False)
    for function in ir.functions:
        scan_control_merges(function.body, False)
    # Whole-struct equality lowers slot by slot (CompareIR of FieldIR/ArrayFieldIR
    # nodes), so count the generated comparison forms from source: struct locals
    # are sp/sq, struct elements se, struct arrays sa.
    counts["struct_compares"] = len(re.findall(
        r'<if test="(?:sp\w+|sq\w+|sa\w*\[\d+\]) (?:==|!=) '
        r'(?:sp\w+|sq\w+|se\w+|sa\w*\[\d+\])"', source))
    return counts


def features(source: str) -> dict[str, int]:
    """Which lowerings this program actually uses (N2.11 select, N2.12 LEA/homes,
    N2.13 boolean-bit condition and shift-and-xor update) plus Round 2 coverage."""
    selected = 0
    lea_fused = 0
    bits = 0
    shift_xor = 0
    original = _CodeGen._emit_select
    original_lea = _CodeGen._emit_lea
    original_bit = _CodeGen._emit_bool_bit
    original_shift_xor = _CodeGen._emit_shift_xor

    def counting(self, node, frame):
        nonlocal selected
        taken = original(self, node, frame)
        selected += bool(taken)
        return taken

    def counting_lea(self, dst, expr, frame):
        nonlocal lea_fused
        taken = original_lea(self, dst, expr, frame)
        lea_fused += bool(taken)
        return taken

    def counting_bool_bit(self, expr, dst, rest, frame):
        nonlocal bits
        bits += 1
        return original_bit(self, expr, dst, rest, frame)

    def counting_shift_xor(self, dst, expr, frame):
        nonlocal shift_xor
        taken = original_shift_xor(self, dst, expr, frame)
        shift_xor += bool(taken)
        return taken

    versioned_loops = 0
    original_version = native_x86._version_bounded_loops

    def counting_version(statements):
        nonlocal versioned_loops
        rewritten, fast_loops = original_version(statements)
        versioned_loops += len(fast_loops)
        return rewritten, fast_loops

    _CodeGen._emit_select = counting
    _CodeGen._emit_lea = counting_lea
    _CodeGen._emit_bool_bit = counting_bool_bit
    _CodeGen._emit_shift_xor = counting_shift_xor
    native_x86._version_bounded_loops = counting_version
    try:
        ir = lower(source, target="linux")
        generator = _CodeGen(ir)
        generator.run()
    finally:
        _CodeGen._emit_select = original
        _CodeGen._emit_lea = original_lea
        _CodeGen._emit_bool_bit = original_bit
        _CodeGen._emit_shift_xor = original_shift_xor
        native_x86._version_bounded_loops = original_version
    framed = 0
    coalesced = 0
    caller_saved = 0
    for function in generator.program.functions:
        call_free = _call_free_body(function.body)
        frame = _make_frame(function.body, function.params, register_locals=True,
                            call_free=call_free)
        framed += frame.size > 0
        coalesced += frame.coalesced is not None
        caller_saved += bool(set(frame.homes()) & set(CALLER_SAVED_HOMES))
    entry = _make_frame(generator.program.entry, register_locals=True)
    result = {"selected": selected, "lea": lea_fused, "bits": bits,
              "shift_xor": shift_xor, "caller_saved": caller_saved,
              "frameless": len(generator.program.functions) - framed,
              "coalesced": coalesced, "entry_frameless": int(entry.size == 0)}
    result.update(coverage(ir, source))
    # coverage() only sees the lowered IR; the true count of loops the N2.79
    # pass rewrote comes from the hook above.
    result["versioned_loops"] = versioned_loops
    return result


#: Deterministic stdin for callers that do not generate a scene reading <input>.
#: It is ignored by programs without <input> and lets the generated N2.79 loop
#: scene run its bounded body instead of stopping at EOF.
DEFAULT_STDIN = b"0\n"


def build_and_run(source: str, work: Path, stdin: bytes = DEFAULT_STDIN) -> tuple:
    native = work / "native"
    compile_source(source).write(native)
    c_source = work / "program.c"
    c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "reference"
    # The reference build only has to be semantically identical: the generated
    # C of a random program can trip -Wtautological-compare / -Wtype-limits on
    # conditions this generator deliberately makes redundant, and that warning
    # says nothing about the machine code under test.
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", str(c_source), "-o", str(binary)],
        capture_output=True, timeout=120)
    if built.returncode != 0:
        raise AssertionError("gcc rejected the C backend output:\n"
                             + built.stderr.decode("utf-8", "replace"))

    def execute(path):
        done = subprocess.run([str(path)], input=stdin, capture_output=True,
                              timeout=TIMEOUT)
        return done.returncode, done.stdout, done.stderr

    return execute(native), execute(binary)


# ---------------------------------------------------------------------------
# Shrinking a mismatch
# ---------------------------------------------------------------------------

#: Predicate calls one mismatch may spend by default (``--shrink-budget``).
SHRINK_BUDGET = 200

_TAG_NAME = re.compile(r"<([A-Za-z_][A-Za-z0-9_.:-]*)")


class _Element:
    """One element of the HTML-like program together with its source span."""

    __slots__ = ("tag", "start", "end", "children")

    def __init__(self, tag: str, start: int) -> None:
        self.tag = tag
        self.start = start
        self.end = start
        self.children: list[_Element] = []


def _tag_close(source: str, index: int) -> int:
    """Index of the ``>`` ending the tag at ``index`` (quote aware)."""
    quote = ""
    for position in range(index + 1, len(source)):
        char = source[position]
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == ">":
            return position
    raise ValueError(f"unterminated tag at offset {index}")


def _parse_element(source: str, index: int) -> tuple[_Element, int]:
    match = _TAG_NAME.match(source, index)
    if match is None:
        raise ValueError(f"no element starts at offset {index}")
    element = _Element(match.group(1), index)
    close = _tag_close(source, index)
    if source[close - 1] == "/":
        element.end = close + 1
        return element, close + 1
    cursor = close + 1
    while True:
        if cursor >= len(source):
            raise ValueError(f"<{element.tag}> is never closed")
        if source.startswith("</", cursor):
            end = source.find(">", cursor)
            if end < 0:
                raise ValueError(f"<{element.tag}> has an unterminated close tag")
            name = source[cursor + 2:end].strip()
            if name != element.tag:
                raise ValueError(f"</{name}> closes <{element.tag}>")
            element.end = end + 1
            return element, end + 1
        if source[cursor] == "<":
            child, cursor = _parse_element(source, cursor)
            element.children.append(child)
        else:
            # The generator writes markup only; skip text up to the next tag.
            following = source.find("<", cursor)
            cursor = len(source) if following < 0 else following


def parse_elements(source: str) -> list[_Element]:
    """Parse a generated program into its top-level elements (one <program>)."""
    elements: list[_Element] = []
    cursor = 0
    while True:
        while cursor < len(source) and source[cursor].isspace():
            cursor += 1
        if cursor >= len(source):
            return elements
        element, cursor = _parse_element(source, cursor)
        elements.append(element)


def _walk(element: _Element):
    yield element
    for child in element.children:
        yield from _walk(child)


def removal_candidates(source: str):
    """Yield ``source`` with one element removed, in document order."""
    for root in parse_elements(source):
        for element in _walk(root):
            for child in element.children:
                yield source[:child.start] + source[child.end:]


def shrink_source(source: str, is_mismatch, budget: int = SHRINK_BUDGET) -> tuple[str, int]:
    """Shrink ``source`` while ``is_mismatch`` still answers True.

    One element is removed at a time -- a top-level struct or function, or a
    statement inside <main>, a function body or a nested block -- and the
    removal is kept while the two backends still disagree. Deterministic: the
    same source, predicate and budget always give the same result. Returns
    ``(shrunk, attempts)`` where ``attempts`` counts predicate calls and never
    exceeds ``budget``. A candidate the checker refuses (``CompileError``) is
    not a mismatch.
    """
    attempts = 0
    cache: dict[str, bool] = {}

    def check(candidate: str) -> bool:
        nonlocal attempts
        if candidate in cache:
            return cache[candidate]
        attempts += 1
        try:
            keep = bool(is_mismatch(candidate))
        except CompileError:
            keep = False
        cache[candidate] = keep
        return keep

    current = source
    while attempts < budget:
        smaller = None
        for candidate in removal_candidates(current):
            if attempts >= budget:
                break
            if len(candidate) >= len(current):
                continue
            if check(candidate):
                smaller = candidate
                break
        if smaller is None:
            break
        current = smaller
    return current, attempts


def mismatch_checker(work: Path, stdin: bytes = DEFAULT_STDIN):
    """Predicate for ``shrink_source``: does this candidate still disagree?"""

    def check(candidate: str) -> bool:
        try:
            native, reference = build_and_run(candidate, work, stdin)
        except CompileError:
            return False
        except AssertionError:
            # gcc refused the generated C for this candidate: not a mismatch.
            return False
        except subprocess.TimeoutExpired:
            return False
        return native != reference

    return check


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=1200)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--limit-failures", type=int, default=3)
    parser.add_argument("--shrink-budget", type=int, default=SHRINK_BUDGET,
                        help="predicate calls allowed to shrink one mismatching "
                             "case (0 disables shrinking)")
    args = parser.parse_args()
    if not shutil.which("gcc"):
        parser.error("gcc is required for the reference build")
    rng = random.Random(args.seed)
    generator = Generator(rng)
    compared = refused = 0
    totals = {key: 0 for key in FEATURE_KEYS + COVERAGE_KEYS}
    failures = []
    faults = 0
    versioned_cases = 0
    with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-") as directory:
        work = Path(directory)
        for index in range(args.cases):
            source = generator.program()
            stdin = generator.input_data
            try:
                features_of = features(source)
            except CompileError:
                refused += 1
                continue
            try:
                native, reference = build_and_run(source, work, stdin)
            except CompileError:
                refused += 1
                continue
            for key, value in features_of.items():
                totals[key] += value
            versioned_cases += int(features_of.get("versioned_loops", 0) > 0)
            if native != reference:
                shrunk, used = source, 0
                if args.shrink_budget > 0:
                    shrunk, used = shrink_source(source, mismatch_checker(work, stdin),
                                                 budget=args.shrink_budget)
                    if shrunk != source:
                        native, reference = build_and_run(shrunk, work, stdin)
                failures.append((index, source, shrunk, used, native, reference))
                if len(failures) >= args.limit_failures:
                    break
                continue
            if native[0] != 0:
                faults += 1
            compared += 1
    for key, value in totals.items():
        print(f"{key:16s} {value}")
    print(f"compared {compared} cases, {refused} refused by the checker, "
          f"{faults} ended in a runtime fault (both backends agreed), "
          f"{versioned_cases} cases exercised {totals['versioned_loops']} N2.79 "
          f"versioned loops, seed {args.seed}")
    for index, source, shrunk, used, native, reference in failures:
        print(f"\nMISMATCH at case {index} (seed {args.seed})")
        if shrunk != source:
            print(f"  shrink: {len(source)} -> {len(shrunk)} chars in {used} "
                  f"attempts (budget {args.shrink_budget})")
        elif args.shrink_budget == 0:
            print("  shrink: disabled (--shrink-budget 0)")
        else:
            print(f"  shrink: no smaller mismatch in {used} attempts "
                  f"(budget {args.shrink_budget})")
        print(shrunk)
        print(f"  direct:    {native}\n  reference: {reference}")
    if failures:
        print(f"\nFAIL: {len(failures)} mismatch(es)")
        return 1
    if compared < args.cases // 2:
        print("\nFAIL: too few comparable cases")
        return 1
    if totals["versioned_loops"] == 0:
        print("\nFAIL: no N2.79 versioned loop was exercised")
        return 1
    print("\nPASS: every compared program matched the C backend")
    return 0


if __name__ == "__main__":
    sys.exit(main())
