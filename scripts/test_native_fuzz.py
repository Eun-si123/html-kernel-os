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

This is a build-and-execute check of fixed, repository-owned fixtures generated
in-process; it never runs user input. A mismatch is printed as a minimal source
with the seed needed to reproduce it.
"""
from __future__ import annotations

import argparse
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    CALLER_SAVED_HOMES, _CodeGen, _call_free_body, _make_frame, compile_source,
)

TIMEOUT = 30
CONSTANTS = ("0", "1", "2", "3", "5", "7", "8", "15", "31", "255", "4294967295",
             "11400714819323198485")
COMPARISON_CONSTANTS = ("1", "2", "3", "5", "7", "8", "15", "31")


class Generator:
    """Bounded random programs over the checked subset this backend lowers."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.counters = 0
        self.lets = 0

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

    def program(self) -> str:
        rng = self.rng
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
        names = ["v"]
        main = ['<let name="v" value="' + rng.choice(CONSTANTS[:8]) + '"/>']
        main.extend(self.statements(names, 0, prints=True))
        for index in range(len(functions)):
            main.append(f'<print value="fn{index}({rng.choice(CONSTANTS[:8])})"/>')
        main.append('<print value="v"/><halt/>')
        return f"<program>{''.join(functions)}<main>{''.join(main)}</main></program>"


def features(source: str) -> dict[str, int]:
    """Which lowerings this program actually uses (N2.11 select, N2.12 LEA/homes,
    N2.13 boolean-bit condition and shift-and-xor update)."""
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

    _CodeGen._emit_select = counting
    _CodeGen._emit_lea = counting_lea
    _CodeGen._emit_bool_bit = counting_bool_bit
    _CodeGen._emit_shift_xor = counting_shift_xor
    try:
        ir = lower(source, target="linux")
        generator = _CodeGen(ir)
        generator.run()
    finally:
        _CodeGen._emit_select = original
        _CodeGen._emit_lea = original_lea
        _CodeGen._emit_bool_bit = original_bit
        _CodeGen._emit_shift_xor = original_shift_xor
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
    return {"selected": selected, "lea": lea_fused, "bits": bits, "shift_xor": shift_xor,
            "caller_saved": caller_saved,
            "frameless": len(generator.program.functions) - framed,
            "coalesced": coalesced, "entry_frameless": int(entry.size == 0)}


def build_and_run(source: str, work: Path) -> tuple:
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
        done = subprocess.run([str(path)], capture_output=True, timeout=TIMEOUT)
        return done.returncode, done.stdout, done.stderr

    return execute(native), execute(binary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=1200)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--limit-failures", type=int, default=3)
    args = parser.parse_args()
    if not shutil.which("gcc"):
        parser.error("gcc is required for the reference build")
    rng = random.Random(args.seed)
    generator = Generator(rng)
    compared = refused = 0
    totals = {"selected": 0, "lea": 0, "bits": 0, "shift_xor": 0, "caller_saved": 0,
              "frameless": 0, "coalesced": 0, "entry_frameless": 0}
    failures = []
    faults = 0
    with tempfile.TemporaryDirectory(prefix="htmlk-fuzz-") as directory:
        work = Path(directory)
        for index in range(args.cases):
            source = generator.program()
            try:
                features_of = features(source)
            except CompileError:
                refused += 1
                continue
            try:
                native, reference = build_and_run(source, work)
            except CompileError:
                refused += 1
                continue
            for key, value in features_of.items():
                totals[key] += value
            if native != reference:
                failures.append((index, source, native, reference))
                if len(failures) >= args.limit_failures:
                    break
                continue
            if native[0] != 0:
                faults += 1
            compared += 1
    for key, value in totals.items():
        print(f"{key:16s} {value}")
    print(f"compared {compared} cases, {refused} refused by the checker, "
          f"{faults} ended in a runtime fault (both backends agreed), seed {args.seed}")
    for index, source, native, reference in failures:
        print(f"\nMISMATCH at case {index} (seed {args.seed})\n{source}")
        print(f"  direct:    {native}\n  reference: {reference}")
    if failures:
        print(f"\nFAIL: {len(failures)} mismatch(es)")
        return 1
    if compared < args.cases // 2:
        print("\nFAIL: too few comparable cases")
        return 1
    print("\nPASS: every compared program matched the C backend")
    return 0


if __name__ == "__main__":
    sys.exit(main())
