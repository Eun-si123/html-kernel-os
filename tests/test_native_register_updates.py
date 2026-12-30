"""Destination-directed scalar updates, LEA, inline arguments and counter homes."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest

from compiler.ir import lower
from compiler.native_x86 import (
    RAX, R12, R13, R14, R15, R8, R9, _Assembler, _CodeGen, _make_frame,
    compile_source,
)

HOST = sys.platform == "linux" and platform.machine() == "x86_64"
MASK = (1 << 64) - 1


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def encoding(action):
    asm = _Assembler(compact_frame=True)
    action(asm)
    return bytes(asm.code)


class EncodingTests(unittest.TestCase):
    def test_scaled_lea_displacement_encodings(self):
        # R12 is a legal SIB index with REX.X=1; R13 needs a displacement.
        self.assertEqual(encoding(lambda a: a.lea_scaled_disp(R12, R12, R12, 2, 1)),
                         bytes.fromhex("4f8d646401"))
        self.assertEqual(encoding(lambda a: a.lea_scaled_disp(R13, R13, R13, 4, -128)),
                         bytes.fromhex("4f8d6cad80"))
        self.assertEqual(encoding(lambda a: a.lea_scaled_disp(RAX, RAX, RAX, 8, 128)),
                         bytes.fromhex("488d84c080000000"))

    def test_each_scalar_home_gets_direct_fused_lea(self):
        body = "".join(f'<let name="{v}" value="{i}"/>' for i,v in enumerate("abcd"))
        body += '<repeat times="3">' + "".join(
            f'<set name="{v}" value="{v} * 3 + 1"/>' for v in "abcd") + '</repeat>'
        body += "".join(f'<print value="{v}"/>' for v in "abcd")
        text = compile_source(program(body)).text
        for reg in (R12, R13, R14, R15):
            self.assertIn(encoding(lambda a: a.lea_scaled_disp(reg, reg, reg, 2, 1)), text)

    def test_inline_call_free_arguments_not_spilled(self):
        fn = '<function name="f" params="a:u64,b:u64" returns="u64"><return value="a ^ b"/></function>'
        source = program('<let name="x" value="17"/><print value="f(x, x &gt;&gt; 1)"/>', fn)
        gen = _CodeGen(lower(source, target="linux"))
        gen.run()
        entry = gen.asm.code[:gen.entry_size]
        self.assertNotIn(encoding(lambda a: a.pop(R8)), entry)
        self.assertNotIn(encoding(lambda a: a.pop(R9)), entry)

    def test_inlined_wide_literal_uses_caller_constant_pool(self):
        fn = ('<function name="step" params="x:u64" returns="u64">'
              '<return value="x ^ 11400714819323198485"/></function>')
        body = ('<let name="v" value="3"/><repeat times="4">'
                '<set name="v" value="step(v)"/></repeat><print value="v"/>')
        gen = _CodeGen(lower(program(body, fn), target="linux"))
        gen.run()
        frame = _make_frame(gen.program.entry, register_locals=True,
                            inline_functions=gen._inline_functions)
        self.assertIn(11400714819323198485, frame.constants)
        home = frame.constants[11400714819323198485]
        entry = gen.asm.code[:gen.entry_size]
        # N2.63: the entry's pooled wide literal is loaded once from its
        # .data word with a 7-byte RIP-relative load instead of a 10-byte MOVABS.
        self.assertEqual(entry.count(encoding(lambda a: a.mov_load_rip_data(
            home, gen._wide_const(11400714819323198485)))), 1)
        self.assertNotIn(encoding(lambda a: a.mov_ri(home, 11400714819323198485)),
                         entry)

    def test_only_cold_parameter_yields_home_under_pressure(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "benchmarks/compute/array.html").read_text()
        fn = lower(source, target="linux").functions[0]
        frame = _make_frame(fn.body, fn.params, register_locals=True)
        self.assertNotIn(fn.params[0].id, frame.registers)
        self.assertEqual(len(frame.counters), 1)
        self.assertEqual(sum(r is not None for rs in frame.elements.values() for r in rs), 4)
        live = source.replace('a[0] ^ a[1]"/>', '(a[0] ^ a[1]) + x"/>')
        fn = lower(live, target="linux").functions[0]
        frame = _make_frame(fn.body, fn.params, register_locals=True)
        self.assertIn(fn.params[0].id, frame.registers)
        self.assertFalse(frame.counters)


@unittest.skipUnless(HOST, "executes native Linux")
class ExecutionTests(unittest.TestCase):
    def execute(self, source):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "app"
            compile_source(source).write(p)
            r = subprocess.run([str(p)], capture_output=True, timeout=10)
            return r.returncode, r.stdout, r.stderr

    def test_random_fused_updates_and_widths(self):
        rng = random.Random(20261214)
        for kind in ("u64", "i64"):
            for factor in (3, 5, 9):
                for increment in (-128, -1, 0, 1, 127, 128, 2147483647):
                    bits = rng.randrange(1 << 64)
                    signed = lambda v: v - (1 << 64) if kind == "i64" and v >> 63 else v
                    # Unsigned literal negative addends are expressed as their bit pattern.
                    inc = increment if kind == "i64" else increment & MASK
                    body = (f'<let name="v" type="{kind}" value="{signed(bits)}"/>'
                            '<repeat times="3">'
                            f'<set name="v" value="v * {factor} + ({inc})"/></repeat>'
                            '<print value="v"/>')
                    want = bits
                    for _ in range(3):
                        want = (want * factor + increment) & MASK
                    with self.subTest(kind=kind, factor=factor, inc=increment):
                        self.assertEqual(self.execute(program(body)),
                                         (0, f"{signed(want)}\n".encode(), b""))

    def test_old_destination_value_and_faulting_rhs_fallback(self):
        body = ('<let name="v" value="5"/><let name="w" value="7"/>'
                '<set name="v" value="(v + w) ^ v"/>'
                '<print value="v"/><print value="w"/>'
                '<set name="v" value="v - v"/><print value="v"/>')
        self.assertEqual(self.execute(program(body)), (0, b"9\n7\n0\n", b""))
        body += '<set name="v" value="v + 1 / v"/>'
        self.assertEqual(self.execute(program(body)), (65, b"9\n7\n0\n", b"HTMLK_DIVIDE_BY_ZERO\n"))

    def test_inplace_shift_and_wide_literal(self):
        body = ('<let name="v" value="18446744073709551615"/>'
                '<set name="v" value="(v &gt;&gt; 63) ^ 11400714819323198485"/>'
                '<print value="v"/><set name="v" value="v &lt;&lt; 64"/>'
                '<print value="v"/>')
        self.assertEqual(self.execute(program(body)), (0, b"11400714819323198484\n0\n", b""))

    def test_memory_homed_shift_by_zero_and_overshift(self):
        # Five hotter top-level scalars fill the callee-saved pool, so ``w``
        # stays in a memory slot and takes the scalar-update slot path. A
        # literal shift by 0 must leave the slot unchanged, and a shift by 64
        # must clear it, instead of failing in mem_shift_imm.
        hot = "".join(f'<let name="a{i}" value="{i + 1}"/>' for i in range(5))
        prints = "".join(f'<print value="a{i}"/>' * 15 for i in range(5))
        body = (hot + '<let name="w" value="1"/>'
                '<set name="w" value="(w &lt;&lt; 0)"/><print value="w"/>'
                '<set name="w" value="(w &gt;&gt; 0)"/><print value="w"/>'
                '<set name="w" value="(w &lt;&lt; 5)"/><print value="w"/>'
                '<set name="w" value="(w &lt;&lt; 64)"/><print value="w"/>'
                '<set name="w" value="(w &gt;&gt; 64)"/><print value="w"/>'
                '<set name="w" value="(w | 8)"/>'
                '<set name="w" value="(w &gt;&gt; 63)"/><print value="w"/>'
                + prints)
        expected_numbers = [1, 1, 32, 0, 0, 0]
        for i in range(5):
            expected_numbers += [i + 1] * 15
        expected = "".join(f"{n}\n" for n in expected_numbers).encode()
        entry = lower(program(body), target="linux").entry
        w = next(node.binding.id for node in entry
                 if getattr(getattr(node, "binding", None), "name", None) == "w")
        self.assertNotIn(w, _make_frame(entry, register_locals=True).registers)
        self.assertEqual(self.execute(program(body)), (0, expected, b""))

    def test_four_homes_and_nested_inline_calls(self):
        fn = ('<function name="f" params="a:u64,b:u64,c:u64,d:u64" returns="u64">'
              '<return value="a + b * c + d"/></function>'
              '<function name="inc" params="x:u64" returns="u64"><return value="x+1"/></function>')
        body = ('<let name="v" value="3"/><let name="i" value="0"/>'
                '<array name="a" values="11,22"/>'
                '<print value="f(v, a[i], v &lt;&lt; 1, 100 / v)"/>'
                '<print value="f(v, inc(v), a[i], inc(inc(v)))"/>')
        self.assertEqual(self.execute(program(body,fn)), (0, b"102\n52\n", b""))


    def test_previous_strength_reductions_preserved(self):
        body = ('<let name="v" value="18446744073709551615"/>'
                '<set name="v" value="v * 8"/>'
                '<print value="v"/><set name="v" value="v * 1"/>'
                '<print value="v"/><set name="v" value="v * 0"/>'
                '<print value="v"/>')
        self.assertEqual(self.execute(program(body)),
                         (0, b"18446744073709551608\n18446744073709551608\n0\n", b""))

    def test_tail_branch_continue_break_and_count_boundaries(self):
        for count in (1, 2, 5, 63, 64):
            for flip in (0, 1):
                for stop in (3, 65):
                    with self.subTest(count=count, flip=flip, stop=stop):
                        # The last statement must be an if/else. Both arms
                        # contain explicit transfers to the loop's own labels.
                        body = ('<let name="i" value="0"/><let name="v" value="0"/>'
                                f'<repeat times="{count}">'
                                '<set name="i" value="i + 1"/>'
                                f'<if test="(i &amp; 1) == {flip}">'
                                f'<if test="i == {stop}"><break/></if>'
                                '<set name="v" value="v + 7"/>'
                                '<if test="i == 1"><continue/></if>'
                                '<set name="v" value="v + 3"/>'
                                '<else>'
                                f'<if test="i == {stop}"><break/></if>'
                                '<set name="v" value="v + 11"/>'
                                '<if test="i == 2"><continue/></if>'
                                '<set name="v" value="v + 5"/>'
                                '</else></if></repeat>'
                                '<print value="i"/><print value="v"/>')
                        i = v = 0
                        for _ in range(count):
                            i += 1
                            if i == stop:
                                break
                            if i & 1 == flip:
                                v += 7
                                if i == 1:
                                    continue
                                v += 3
                            else:
                                v += 11
                                if i == 2:
                                    continue
                                v += 5
                        self.assertEqual(self.execute(program(body)),
                                         (0, f"{i}\n{v}\n".encode(), b""))

    def test_tail_branch_early_return_and_fault_order(self):
        fn = ('<function name="f" params="x:u64" returns="u64">'
              '<let name="v" value="x"/>'
              '<repeat times="4">'
              '<if test="v == 2"><return value="77"/>'
              '<else><set name="v" value="v + 1"/></else></if>'
              '</repeat><return value="v"/></function>')
        self.assertEqual(self.execute(program(
            '<print value="f(0)"/><print value="f(3)"/>', fn)),
            (0, b"77\n7\n", b""))
        body = ('<let name="v" value="0"/><let name="z" value="0"/>'
                '<array name="a" type="u64" length="2"/>'
                '<repeat times="3"><if test="v == 0">'
                '<set name="v" value="v + 1"/>'
                '<else><print value="1 / z"/><print value="a[v + 2]"/>'
                '</else></if></repeat>')
        self.assertEqual(self.execute(program(body)),
                         (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))
