"""N2.74: branchless conditional counter/accumulator increments on a bit test.

The sieve counting loop tests one bitset bit and runs
``<set name="count" value="count + 1"/><set name="sum" value="sum + k"/>`` when
the bit is clear. Branching on that near-random bit mispredicts on every prime,
which costs far more than the two additions it guards. N2.74 turns the low bit
of the tested value into a 0/-1 mask in RAX (``AND RAX, 1`` / ``DEC RAX`` for
"bit clear", ``NEG RAX`` for "bit set") and applies both updates as
unconditional ALU instructions: ``SUB count, RAX`` adds one when the mask is -1
and ``AND RAX, V`` / ``ADD sum, RAX`` adds V when it is -1 (sieve ``.text``
1,251 -> 1,257 B).

The lowering is gated to the Linux-only ``_optimize_operands`` path and only
fires for an ``else``-less two-assignment body (``A = A + 1`` then
``B = B + V`` with distinct 64-bit register-homed A and B, V a fault-free leaf)
whose test is a single-bit ``== 0`` / ``!= 0`` comparison of ``(x & 1)`` or
``(x % 2)``. These tests pin the emitted mask update and removed branch, the
neighbouring shapes that must keep their branch, the Ring3/kernel gate, and the
C <-> ``--native`` parity across every condition form, delta shape, edge value
and fault path.
"""
from __future__ import annotations

from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    _CodeGen, compile_kernel_source, compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
# and rax, 1 / dec rax / neg rax
AND_RAX_1 = bytes.fromhex("48 83 e0 01")
DEC_RAX = bytes.fromhex("48 ff c8")
NEG_RAX = bytes.fromhex("48 f7 d8")

# The single-bit comparison forms the lowering accepts, plus the predicate
# telling whether the comparison holds when the tested bit is clear/one.
BIT_FORMS = (
    ("((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0", lambda bit: bit == 0),
    ("((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) != 0", lambda bit: bit != 0),
    ("((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 1", lambda bit: bit == 1),
    ("((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) != 1", lambda bit: bit != 1),
    ("((bits[k / 64] &gt;&gt; (k % 64)) % 2) == 0", lambda bit: bit == 0),
    ("((bits[k / 64] &gt;&gt; (k % 64)) % 2) == 1", lambda bit: bit == 1),
    ("((bits[k / 64] &gt;&gt; (k % 64)) % 2) != 0", lambda bit: bit != 0),
    ("((bits[k / 64] &gt;&gt; (k % 64)) % 2) != 1", lambda bit: bit != 1),
)


def straight(condition: str, *, delta: str = "k", count_inc: str = "1",
             count_type: str = "u64", sum_type: str = "u64",
             functions: str = "", extra_inputs: str = "",
             init_sum: str = "0", pre: str = "", post: str = "",
             body: str | None = None) -> str:
    """One bit test over bits[0] with the counter/accumulator body."""
    if body is None:
        body = (f'<set name="count" value="count + {count_inc}"/>'
                f'<set name="sum" value="sum + {delta}"/>')
    return ('<program>' + functions + '<main>'
            '<input name="k" type="u64"/><input name="w" type="u64"/>' + extra_inputs +
            '<array name="bits" type="u64" length="16"/>'
            '<store name="bits" index="0" value="w"/>' + pre +
            f'<let name="count" type="{count_type}" value="0"/>'
            f'<let name="sum" type="{sum_type}" value="{init_sum}"/>'
            f'<if test="{condition}">{body}</if>' + post +
            '<print value="count"/><print value="sum"/></main></program>')


def counting_loop() -> str:
    """The sieve-shaped loop over a 16-word stack bitset (n <= 128)."""
    return ('<program><main>'
            '<input name="n" type="u64"/>'
            '<input name="w0" type="u64"/><input name="w1" type="u64"/>'
            '<array name="bits" type="u64" length="16"/>'
            '<store name="bits" index="0" value="w0"/>'
            '<store name="bits" index="1" value="w1"/>'
            '<let name="k" type="u64" value="0"/>'
            '<let name="count" type="u64" value="0"/>'
            '<let name="sum" type="u64" value="0"/>'
            '<while test="k &lt; n">'
            '<if test="((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/>'
            '<set name="sum" value="sum + k"/></if>'
            '<set name="k" value="k + 1"/></while>'
            '<print value="count"/><print value="sum"/></main></program>')


def pair_calls(source: str) -> list[bool]:
    """What the N2.74 predicate returned for each <if> the source contains."""
    calls: list[bool] = []
    original = _CodeGen._emit_cond_increment_pair

    def spy(self, node, frame):
        taken = original(self, node, frame)
        calls.append(taken)
        return taken

    with mock.patch.object(_CodeGen, "_emit_cond_increment_pair", spy):
        compile_source(source)
    return calls


def generated(source: str):
    generator = _CodeGen(lower(source, target="linux"))
    generator.run()
    return generator


def branch_counts(source: str) -> tuple[int, int]:
    """(conditional branches, unconditional jumps) in the Linux program."""
    generator = generated(source)
    conditional = sum(1 for _, kind in generator.asm.branches if kind == "jcc")
    jumps = sum(1 for _, kind in generator.asm.branches if kind == "jmp")
    return conditional, jumps


def program_code(source: str) -> bytes:
    """The emitted entry/user code before the shared runtime helpers.

    The helpers themselves contain NEG RAX (signed input parsing), so mask
    encodings are checked against the program's own bytes only.
    """
    generator = generated(source)
    code = bytes(generator.asm.code)
    starts = [generator.asm._labels[label] for label in generator._helper_labels.values()]
    return code[:min(starts)] if starts else code


def run_binary(image, stdin: bytes):
    with tempfile.TemporaryDirectory(prefix="htmlk-n274-run-") as directory:
        binary = Path(directory) / "native"
        image.write(binary)
        got = subprocess.run([str(binary)], input=stdin,
                             capture_output=True, timeout=30)
    return got.returncode, got.stdout, got.stderr


def stack_pressure_program() -> str:
    """Five hotter top-level locals take the four homes; count/sum stay in slots."""
    hot = "".join(f'<let name="h{i}" type="u64" value="k + {i + 1}"/>' for i in range(5))
    reads = "".join(f'<print value="h{i} + h{i}"/>' for i in range(5) for _ in range(3))
    return ('<program><main><input name="k" type="u64"/>'
            '<array name="bits" type="u64" length="16"/>' + hot +
            '<let name="count" type="u64" value="0"/>'
            '<let name="sum" type="u64" value="0"/>'
            '<if test="((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/>'
            '<set name="sum" value="sum + k"/></if>'
            + reads + '<print value="count"/><print value="sum"/></main></program>')


class EncodingTests(unittest.TestCase):
    def test_every_single_bit_form_emits_the_mask_update(self):
        for condition, holds in BIT_FORMS:
            with self.subTest(condition=condition):
                source = straight(condition)
                self.assertEqual(pair_calls(source), [True])
                code = program_code(source)
                self.assertIn(AND_RAX_1, code)
                # Bit-clear conditions use DEC (0 -> -1, 1 -> 0); bit-set
                # conditions use NEG (1 -> -1, 0 -> 0).
                self.assertEqual(DEC_RAX in code, holds(0), condition)
                self.assertEqual(NEG_RAX in code, holds(1), condition)

    def test_the_lowering_removes_the_data_dependent_branch(self):
        source = straight(BIT_FORMS[0][0])
        with_pair = branch_counts(source)
        with mock.patch.object(_CodeGen, "_emit_cond_increment_pair",
                               lambda self, node, frame: False):
            without_pair = branch_counts(source)
        self.assertEqual(with_pair[1], without_pair[1])
        self.assertEqual(with_pair[0], without_pair[0] - 1)

    def test_a_call_free_function_with_caller_saved_homes_takes_the_lowering(self):
        source = ('<program><function name="mix" params="n:u64" returns="u64">'
                  '<let name="k" type="u64" value="0"/>'
                  '<let name="count" type="u64" value="0"/>'
                  '<let name="sum" type="u64" value="0"/>'
                  '<while test="k &lt; n">'
                  '<if test="((k % 2) &amp; 1) == 0">'
                  '<set name="count" value="count + 1"/>'
                  '<set name="sum" value="sum + k"/></if>'
                  '<set name="k" value="k + 1"/></while>'
                  '<return value="count * 100 + sum"/></function>'
                  '<main><print value="mix(10)"/></main></program>')
        self.assertEqual(pair_calls(source), [True])
        self.assertIn(AND_RAX_1, compile_source(source).text)

    def test_ring3_and_kernel_targets_never_take_the_pair_lowering(self):
        user_source = (
            '<program><main><array name="bits" type="u64" length="16"/>'
            '<let name="k" type="u64" value="0"/>'
            '<let name="count" type="u64" value="0"/>'
            '<let name="sum" type="u64" value="0"/>'
            '<while test="k &lt; 8" max="8">'
            '<if test="((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/>'
            '<set name="sum" value="sum + k"/></if>'
            '<set name="k" value="k + 1"/></while>'
            '<print value="count"/><print value="sum"/><halt/></main></program>')
        kernel_source = (
            '<kernel arch="x86_64"><onboot>'
            '<array name="bits" type="u64" length="16"/>'
            '<let name="k" type="u64" value="0"/>'
            '<let name="count" type="u64" value="0"/>'
            '<let name="sum" type="u64" value="0"/>'
            '<while test="k &lt; 8" max="8">'
            '<if test="((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0">'
            '<set name="count" value="count + 1"/>'
            '<set name="sum" value="sum + k"/></if>'
            '<set name="k" value="k + 1"/></while>'
            '<print value="count"/><print value="sum"/><halt/></onboot></kernel>')
        original = _CodeGen._emit_cond_increment_pair
        for name, compile_target, source in (("user", compile_user_source, user_source),
                                             ("kernel", compile_kernel_source, kernel_source)):
            seen: list[bool] = []

            def spy(generator, node, frame, _original=original, _seen=seen):
                # Ring3 and kernel builds leave _optimize_operands off, so the
                # Linux lowering must refuse before emitting anything.
                self.assertFalse(generator._optimize_operands, name)
                taken = _original(generator, node, frame)
                _seen.append(taken)
                return taken

            with mock.patch.object(_CodeGen, "_emit_cond_increment_pair", spy):
                gated = compile_target(source)
            with mock.patch.object(_CodeGen, "_emit_cond_increment_pair",
                                   lambda self, node, frame: False):
                plain = compile_target(source)
            self.assertEqual(seen, [False], name)
            # The Ring3 image (``.image``) and the kernel relocatable
            # (``.obj``) must be byte-identical with and without the lowering.
            gated_blob = getattr(gated, "image", None) or gated.obj
            plain_blob = getattr(plain, "image", None) or plain.obj
            self.assertEqual(gated_blob, plain_blob, name)


class EligibilityTests(unittest.TestCase):
    def test_non_qualifying_shapes_keep_the_ordinary_branch(self):
        condition = BIT_FORMS[0][0]
        functions = ('<function name="bump" params="v:u64" returns="u64">'
                     '<return value="v + 7"/></function>')
        shapes = {
            "same binding twice": straight(
                condition, body='<set name="count" value="count + 1"/>'
                                '<set name="count" value="count + 1"/>'),
            "order swapped": straight(
                condition, body='<set name="sum" value="sum + k"/>'
                                '<set name="count" value="count + 1"/>'),
            "counter by two": straight(condition, count_inc="2"),
            "accumulator subtracts": straight(
                condition, body='<set name="count" value="count + 1"/>'
                                '<set name="sum" value="sum - k"/>'),
            "chained delta": straight(
                condition, body='<set name="count" value="count + 1"/>'
                                '<set name="sum" value="sum + k + 1"/>'),
            "three statements": straight(
                condition, body='<set name="count" value="count + 1"/>'
                                '<set name="sum" value="sum + k"/>'
                                '<set name="sum" value="sum + 1"/>'),
            "mask of two bits": straight(BIT_FORMS[0][0].replace("&amp; 1", "&amp; 3")),
            "plain equality": straight(
                "((bits[k / 64] &gt;&gt; (k % 64))) == 0"),
            "u32 counter": straight(condition, count_type="u32"),
            "u32 accumulator": straight(
                condition, sum_type="u32", delta="d",
                extra_inputs='<input name="d" type="u32"/>'),
            "calling delta": straight(
                condition, delta="bump(k)", functions=functions),
            "checked array delta": straight(
                condition, delta="bits[k]"),
            "with else arm": straight(
                condition, body='<set name="count" value="count + 1"/>'
                                '<set name="sum" value="sum + k"/>'
                                '<else><set name="count" value="count + 2"/></else>'),
        }
        for name, source in shapes.items():
            with self.subTest(shape=name):
                self.assertEqual(pair_calls(source), [False], name)

    def test_stack_slot_bindings_keep_the_ordinary_branch(self):
        source = stack_pressure_program()
        self.assertEqual(pair_calls(source), [False])
        self.assertNotIn(AND_RAX_1, program_code(source))

    def test_a_stream_condition_other_than_a_comparison_keeps_its_branch(self):
        # Two comparisons joined by <and> are not a single-bit compare.
        source = straight(
            "((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0 and k &lt; 100")
        self.assertEqual(pair_calls(source), [False])


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ParityTests(unittest.TestCase):
    def check_inputs(self, source: str, inputs: list[bytes]):
        """Run native (and GCC's C when present) on every stdin; return stdouts."""
        with tempfile.TemporaryDirectory(prefix="htmlk-n274-bit-count-") as directory:
            work = Path(directory)
            native = work / "native"
            compile_source(source).write(native)
            oracle = None
            if GCC:
                c_path = work / "oracle.c"
                c_path.write_text(compile_html(source, target="linux"),
                                  encoding="utf-8")
                oracle = work / "oracle"
                built = subprocess.run(
                    ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                     str(c_path), "-o", str(oracle)],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(built.returncode, 0, built.stderr)
            outputs = []
            for stdin in inputs:
                got = subprocess.run([str(native)], input=stdin,
                                     capture_output=True, timeout=30)
                if oracle is not None:
                    want = subprocess.run([str(oracle)], input=stdin,
                                          capture_output=True, timeout=30)
                    self.assertEqual((got.returncode, got.stdout, got.stderr),
                                     (want.returncode, want.stdout, want.stderr),
                                     (source, stdin))
                outputs.append(got.stdout)
            return outputs

    def test_every_bit_form_matches_c_and_the_hand_count(self):
        cases = [(0, 0), (0, 1), (1, 0), (1, 2), (2, 5), (5, 32),
                 (63, 9223372036854775808), (7, 255)]
        inputs = [f"{k} {w}\n".encode() for k, w in cases]
        for condition, holds in BIT_FORMS:
            with self.subTest(condition=condition):
                outputs = self.check_inputs(straight(condition), inputs)
                for (k, w), stdout in zip(cases, outputs):
                    bit = (w >> (k % 64)) & 1
                    taken = holds(bit)
                    expected = (f"{1 if taken else 0}\n"
                                f"{k if taken else 0}\n").encode()
                    self.assertEqual(stdout, expected, (condition, k, w))

    def test_counting_loop_matches_c_and_the_hand_count(self):
        patterns = [
            (128, 0, 0),
            (128, 0xFFFFFFFFFFFFFFFF, 0),
            (128, 0, 0xAAAAAAAAAAAAAAAA),
            (70, 0x5555555555555555, 0xFFFFFFFFFFFFFFFF),
            (64, 0x8000000000000001, 0xFFFFFFFFFFFFFFFF),
            (1, 1, 0),
            (0, 0, 0),
        ]
        inputs = [f"{n} {w0} {w1}\n".encode() for n, w0, w1 in patterns]
        outputs = self.check_inputs(counting_loop(), inputs)
        for (n, w0, w1), stdout in zip(patterns, outputs):
            words = [w0, w1] + [0] * 14
            count = total = 0
            for k in range(n):
                bit = (words[k // 64] >> (k % 64)) & 1
                if bit == 0:
                    count += 1
                    total += k
            self.assertEqual(stdout, f"{count}\n{total}\n".encode(), (n, w0, w1))

    def test_i64_bindings_and_a_negative_delta_match_c(self):
        source = straight(BIT_FORMS[0][0], delta="d", count_type="i64",
                          sum_type="i64", extra_inputs='<input name="d" type="i64"/>')
        cases = [(0, 0, -5), (1, 2, 7), (0, 0, 7), (5, 1, -9), (9, 0, -9223372036854775808)]
        inputs = [f"{k} {w} {d}\n".encode() for k, w, d in cases]
        outputs = self.check_inputs(source, inputs)
        for (k, w, d), stdout in zip(cases, outputs):
            taken = ((w >> (k % 64)) & 1) == 0
            expected = f"{1 if taken else 0}\n{d if taken else 0}\n".encode()
            self.assertEqual(stdout, expected, (k, w, d))

    def test_delta_kinds_match_c(self):
        cases = [
            ("literal delta", straight(BIT_FORMS[0][0], delta="5")),
            ("delta is the counter", straight(BIT_FORMS[0][0], delta="count")),
            ("delta is the accumulator", straight(BIT_FORMS[0][0], delta="sum",
                                                  init_sum="3")),
            ("u32 widened literal", straight(BIT_FORMS[0][0], delta="u64(d)",
                                             extra_inputs='<input name="d" type="u32"/>')),
        ]
        bit_inputs = [(0, 0), (0, 1), (1, 2), (5, 0), (63, 9223372036854775808)]
        for name, source in cases:
            with self.subTest(delta=name):
                d_value = 7 if "u32" in name else None
                inputs = [f"{k} {w}{'' if d_value is None else ' ' + str(d_value)}\n".encode()
                          for k, w in bit_inputs]
                outputs = self.check_inputs(source, inputs)
                self.assertEqual(len(outputs), len(bit_inputs), name)
        literal = self.check_inputs(cases[0][1], [b"0 0\n", b"0 1\n"])
        self.assertEqual(literal, [b"1\n5\n", b"0\n0\n"])
        counter = self.check_inputs(cases[1][1], [b"0 0\n", b"0 1\n"])
        self.assertEqual(counter, [b"1\n1\n", b"0\n0\n"])
        accumulator = self.check_inputs(cases[2][1], [b"0 0\n", b"0 1\n"])
        self.assertEqual(accumulator, [b"1\n6\n", b"0\n3\n"])
        widened = self.check_inputs(cases[3][1], [b"0 0 7\n", b"0 1 7\n"])
        self.assertEqual(widened, [b"1\n7\n", b"0\n0\n"])

    def test_sieve_benchmark_takes_the_lowering_and_keeps_its_output(self):
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        self.assertIn(True, pair_calls(source))
        image = compile_source(source)
        self.assertIn(AND_RAX_1, image.text)
        self.assertEqual(run_binary(image, b"1000\n"), (0, b"168\n76127\n", b""))
        self.assertEqual(run_binary(image, b"10000\n"), (0, b"1229\n5736396\n", b""))

    def test_faulting_condition_matches_c(self):
        source = ('<program><main><input name="k" type="u64"/>'
                  '<array name="bits" type="u64" length="2"/>'
                  '<let name="count" type="u64" value="0"/>'
                  '<let name="sum" type="u64" value="0"/>'
                  '<if test="((bits[k / 64] &gt;&gt; (k % 64)) &amp; 1) == 0">'
                  '<set name="count" value="count + 1"/>'
                  '<set name="sum" value="sum + k"/></if>'
                  '<print value="count"/><print value="sum"/></main></program>')
        self.assertEqual(pair_calls(source), [True])
        self.assertEqual(self.check_inputs(source, [b"0\n", b"64\n", b"127\n"]),
                         [b"1\n0\n", b"1\n64\n", b"1\n127\n"])
        image = compile_source(source)
        self.assertEqual(run_binary(image, b"128\n"),
                         (BOUNDS_STATUS, b"", BOUNDS_MARKER))
        self.assertEqual(self.check_inputs(source, [b"128\n"]), [b""])

    def test_call_in_the_tested_value_matches_c(self):
        functions = ('<function name="pick" params="v:u64" returns="u64">'
                     '<return value="v * 3 + 1"/></function>')
        source = ('<program>' + functions + '<main>'
                  '<input name="k" type="u64"/>'
                  '<let name="count" type="u64" value="0"/>'
                  '<let name="sum" type="u64" value="0"/>'
                  '<if test="((pick(k) &amp; 1) == 0)">'
                  '<set name="count" value="count + 1"/>'
                  '<set name="sum" value="sum + k"/></if>'
                  '<print value="count"/><print value="sum"/></main></program>')
        self.assertEqual(pair_calls(source), [True])
        outputs = self.check_inputs(source, [b"0\n", b"1\n", b"2\n", b"7\n"])
        # pick(k) = 3k + 1 is even for odd k only.
        self.assertEqual(outputs, [b"0\n0\n", b"1\n1\n", b"0\n0\n", b"1\n7\n"])

    def test_fallback_shapes_match_c(self):
        condition = BIT_FORMS[0][0]
        functions = ('<function name="bump" params="v:u64" returns="u64">'
                     '<return value="v + 7"/></function>')
        swapped = straight(condition,
                           body='<set name="sum" value="sum + k"/>'
                                '<set name="count" value="count + 1"/>')
        self.assertEqual(self.check_inputs(swapped, [b"0 0\n", b"0 1\n", b"5 2\n"]),
                         [b"1\n0\n", b"0\n0\n", b"1\n5\n"])
        doubled = straight(condition, count_inc="2")
        self.assertEqual(self.check_inputs(doubled, [b"0 0\n", b"0 1\n"]),
                         [b"2\n0\n", b"0\n0\n"])
        mask3 = straight(condition.replace("&amp; 1", "&amp; 3"))
        self.check_inputs(mask3, [b"0 0\n", b"0 3\n", b"1 3\n", b"5 0\n"])
        calling = straight(condition, delta="bump(k)", functions=functions)
        self.assertEqual(self.check_inputs(calling, [b"0 0\n", b"0 1\n"]),
                         [b"1\n7\n", b"0\n0\n"])
        checked = straight(condition, delta="bits[k]")
        self.check_inputs(checked, [b"0 0\n", b"0 1\n", b"3 0\n"])
        pressure = stack_pressure_program()
        self.check_inputs(pressure, [b"0\n", b"1\n"])

    def test_mutating_the_test_direction_changes_the_result(self):
        # Injection: flipping the predicate's "holds when bit is clear" flag
        # compiles different code whose output the oracle above rejects.
        source = straight(BIT_FORMS[0][0])
        original = _CodeGen._single_bit_test_source

        def flipped(self, expr, _original=original):
            found = _original(self, expr)
            return None if found is None else (found[0], not found[1])

        with mock.patch.object(_CodeGen, "_single_bit_test_source", flipped):
            mutated = compile_source(source)
        self.assertEqual(run_binary(mutated, b"0 0\n"), (0, b"0\n0\n", b""))
        self.assertEqual(run_binary(compile_source(source), b"0 0\n"),
                         (0, b"1\n0\n", b""))


if __name__ == "__main__":
    unittest.main()
