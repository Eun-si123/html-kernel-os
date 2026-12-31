"""N2.73: elide the redundant shift-count mask (``AND RCX, 0x3F``) on bounded U64 shifts.

``SHL/SHR r64, CL`` already reads only the low six bits of CL, so a 64-bit shift
whose count is ``x % 64`` or ``x & 63`` does not need the mask instruction that
builds that count: loading ``x`` straight into RCX shifts by the same amount.
Before N2.73 ``1 << (k % 64)`` emitted ``MOV RCX, k`` / ``AND RCX, 0x3F`` /
``SHL RAX, CL``; now the mask is gone (sieve ``.text`` 1,271 -> 1,251 B).

The elision is gated to the Linux-only ``_optimize_operands`` path and only
applies when the shift's count is already proven below 64 (``_bounded_shifts``,
so the overshift-to-zero rule cannot fire), the shift is 64 bits wide, the
count is unsigned 64-bit, and ``x`` is a leaf (a single non-faulting load, so
the evaluation order and any fault stay unchanged). These tests pin the emitted
encoding, the cases that must keep their mask (32-bit counts, other moduli,
signed counts, a missing boundedness proof, runtime-checked or calling
operands) and the C <-> ``--native`` parity across the edge values.
"""
from __future__ import annotations

from pathlib import Path
import platform
import re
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
from compiler.language import CompileError  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RCX, _CodeGen, compile_kernel_source, compile_source, compile_user_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
BOUNDS_STATUS = 66
BOUNDS_MARKER = b"HTMLK_ARRAY_BOUNDS\n"
# shl/shr rax, cl
SHL_RAX_CL = bytes.fromhex("48 d3 e0")
SHR_RAX_CL = bytes.fromhex("48 d3 e8")


def has_mask(text: bytes, immediate: int) -> bool:
    """True if ``text`` holds ``AND r64, imm8`` (REX.W 83 /4) with ``immediate``."""
    pattern = (b"(?:\x48|\x49)\x83[\xe0-\xe7]"
               + re.escape(bytes([immediate])))
    return re.search(pattern, text) is not None


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def direct_shift(symbol: str, count: str, left: str = "1") -> str:
    return program(
        '<input name="x" type="u64"/>'
        f'<print value="{left} {symbol} ({count})"/>')


def loop_program(mask_form: str = "%") -> str:
    """A sieve-shaped bitset loop shifting by a bounded count."""
    count, read_count = (("k % 64", "j % 64") if mask_form == "%"
                         else ("k &amp; 63", "j &amp; 63"))
    return program(
        '<input name="n" type="u64"/>'
        '<array name="c" type="u64" length="16"/>'
        '<let name="k" type="u64" value="0"/>'
        '<while test="k &lt; n">'
        f'<store name="c" index="k / 64" value="c[k / 64] | (1 &lt;&lt; ({count}))"/>'
        '<set name="k" value="k + 1"/></while>'
        '<let name="j" type="u64" value="0"/>'
        '<let name="count" type="u64" value="0"/>'
        '<while test="j &lt; n">'
        f'<if test="((c[j / 64] &gt;&gt; ({read_count})) &amp; 1) == 1">'
        '<set name="count" value="count + 1"/></if>'
        '<set name="j" value="j + 1"/></while>'
        '<print value="count"/>')


class EncodingTests(unittest.TestCase):
    def test_bounded_u64_mod64_and_and63_shift_counts_lose_the_mask(self):
        for symbol, cls in (("&lt;&lt;", SHL_RAX_CL), ("&gt;&gt;", SHR_RAX_CL)):
            for count in ("x % 64", "x &amp; 63"):
                source = direct_shift(symbol, count, left="1234605616436508552")
                text = compile_source(source).text
                self.assertFalse(has_mask(text, 0x3F), (symbol, count))
                self.assertIn(cls, text)

    def test_mask_is_kept_when_the_count_is_not_a_shift_operand(self):
        # Same `x % 64` / `x & 63` value, but bound to a variable first: the
        # shift reads a plain variable, so the mask stays in the variable.
        for expr in ("x % 64", "x &amp; 63"):
            source = program(
                '<input name="x" type="u64"/>'
                f'<let name="c" type="u64" value="{expr}"/>'
                '<print value="1 &lt;&lt; c"/>')
            self.assertTrue(has_mask(compile_source(source).text, 0x3F), expr)
            direct = program('<input name="x" type="u64"/>'
                             f'<print value="{expr}"/>')
            self.assertTrue(has_mask(compile_source(direct).text, 0x3F), expr)

    def test_sieve_shaped_loops_drop_the_mask_for_both_shift_directions(self):
        for upper in ("%", "&"):
            source = loop_program(upper)
            text = compile_source(source).text
            self.assertFalse(has_mask(text, 0x3F), upper)
            self.assertIn(SHL_RAX_CL, text)
            self.assertIn(SHR_RAX_CL, text)

    def test_other_moduli_and_u32_counts_keep_their_own_masks(self):
        mod32 = direct_shift("&lt;&lt;", "x % 32")
        text = compile_source(mod32).text
        self.assertTrue(has_mask(text, 0x1F))     # AND RCX, 0x1F stays
        self.assertFalse(has_mask(text, 0x3F))
        for count in ("x % 64", "x &amp; 63"):
            source = program(
                '<input name="x" type="u32"/>'
                f'<print value="1 &lt;&lt; ({count})"/>')
            text = compile_source(source).text
            # A 32-bit count needs its mask and overshift guard: 32..63 -> 0.
            self.assertTrue(has_mask(text, 0x3F), count)

    def test_signed_i64_shift_count_is_rejected_by_the_checker(self):
        source = program('<input name="x" type="i64"/>'
                         '<print value="1 &lt;&lt; (x % 64)"/>')
        with self.assertRaises(CompileError) as caught:
            compile_source(source)
        self.assertIn("unsigned", str(caught.exception))

    def test_a_shift_without_the_bounded_proof_keeps_its_mask(self):
        # Without the bounded-shift proof `_emit_shift` falls back to its
        # runtime ``count >= 64 -> 0`` check, which reads RCX unmasked; the
        # elision must not fire, or x >= 64 would shift to zero instead of
        # x % 64.
        source = program(
            '<input name="x" type="u64"/>'
            '<print value="1 &lt;&lt; (x % 64)"/>'
            '<print value="1 &lt;&lt; (x &amp; 63)"/>')

        def no_bounded(nodes, shifts=None, exact_u32=None,
                       proven_loop_counters=None):
            return nodes, frozenset()

        with mock.patch("compiler.native_x86._proven_array_bounds",
                        side_effect=no_bounded):
            image = compile_source(source)
        self.assertTrue(has_mask(image.text, 0x3F))
        if HOST:
            with tempfile.TemporaryDirectory(prefix="htmlk-n273-guard-") as directory:
                binary = Path(directory) / "unbounded"
                image.write(binary)
                for value in (b"0\n", b"5\n", b"63\n", b"64\n", b"65\n", b"100\n"):
                    got = subprocess.run([str(binary)], input=value,
                                         capture_output=True, timeout=30)
                    self.assertEqual(got.returncode, 0, value)
                    shift = int(value) % 64
                    expected = (1 << shift)
                    self.assertEqual(got.stdout,
                                     f"{expected}\n{expected}\n".encode(), value)

    def test_ring3_and_kernel_targets_never_take_the_linux_leaf_load(self):
        original = _CodeGen._emit_leaf

        def refuse(self, expr, frame, reg):
            if reg == RCX and not self._optimize_operands:
                raise AssertionError(
                    "Linux-only N2.73 shift mask elision ran on a non-Linux target")
            return original(self, expr, frame, reg)

        user_source = (
            '<program><main><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<print value="1 &lt;&lt; (i % 64)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<print value="1"/><halt/></main></program>')
        kernel_source = (
            '<kernel arch="x86_64"><onboot><let name="i" type="u64" value="0"/>'
            '<while test="i &lt; 8" max="8">'
            '<print value="1 &lt;&lt; (i % 64)"/>'
            '<set name="i" value="i + 1"/></while>'
            '<halt/></onboot></kernel>')
        with mock.patch.object(_CodeGen, "_emit_leaf", refuse):
            compile_user_source(user_source)
            compile_kernel_source(kernel_source)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ParityTests(unittest.TestCase):
    def check_inputs(self, source: str, inputs: list[bytes]):
        """Run native (and GCC's C when present) on every stdin; return stdout."""
        with tempfile.TemporaryDirectory(prefix="htmlk-n273-shift-mask-") as directory:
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

    def test_bounded_u64_masks_match_the_c_backend_at_every_boundary(self):
        values = [0, 1, 5, 31, 32, 63, 64, 65, 100, 127, 128, 1000, 2 ** 64 - 1]
        inputs = [f"{value}\n".encode() for value in values]
        for count in ("x % 64", "x &amp; 63"):
            source = program(
                '<input name="x" type="u64"/>'
                f'<print value="1 &lt;&lt; ({count})"/>'
                f'<print value="1234605616436508552 &gt;&gt; ({count})"/>')
            outputs = self.check_inputs(source, inputs)
            self.assertEqual(outputs[5], b"9223372036854775808\n0\n")      # x = 63
            self.assertEqual(outputs[6], b"1\n1234605616436508552\n")    # x = 64

    def test_sieve_shaped_loop_matches_the_c_backend(self):
        for upper in ("%", "&"):
            outputs = self.check_inputs(loop_program(upper), [b"200\n", b"1000\n"])
            self.assertEqual(outputs[0], b"200\n", upper)
            self.assertEqual(outputs[1], b"1000\n", upper)

    def test_u32_shift_counts_keep_the_overshift_to_zero_rule(self):
        source = program(
            '<input name="x" type="u32"/>'
            '<print value="1 &lt;&lt; (x % 64)"/>'
            '<print value="1 &lt;&lt; (x &amp; 63)"/>'
            '<print value="7 &gt;&gt; (x % 64)"/>'
            '<print value="7 &gt;&gt; (x &amp; 63)"/>')
        values = [0, 5, 20, 31, 32, 33, 40, 63, 64, 65, 100, 2 ** 32 - 1]
        outputs = self.check_inputs(source, [f"{value}\n".encode() for value in values])
        # 40 >= 32: every 32-bit shift yields zero, not 1 << (40 & 31).
        self.assertEqual(outputs[6], b"0\n0\n0\n0\n")
        self.assertEqual(outputs[2], b"1048576\n1048576\n0\n0\n")     # x = 20

    def test_other_moduli_and_masks_still_follow_the_overshift_rule(self):
        source = program(
            '<input name="x" type="u64"/>'
            '<print value="1 &lt;&lt; (x % 32)"/>'
            '<print value="1 &lt;&lt; (x % 65)"/>'
            '<print value="1 &lt;&lt; (x &amp; 64)"/>'
            '<print value="1234605616436508552 &gt;&gt; (x % 65)"/>')
        values = [0, 1, 31, 32, 63, 64, 65, 66, 127, 128, 129, 1000]
        outputs = self.check_inputs(source, [f"{value}\n".encode() for value in values])
        self.assertEqual(outputs[5], b"1\n0\n0\n0\n")                 # x = 64
        self.assertEqual(outputs[6], b"2\n1\n0\n1234605616436508552\n")  # x = 65

    def test_signed_i64_modulo_is_never_elided(self):
        source = program(
            '<input name="x" type="i64"/>'
            '<print value="1 &lt;&lt; u64(x % 64)"/>'
            '<print value="1 &lt;&lt; (u64(x) % 64)"/>')
        values = [-1, -65, -64, 0, 5, 63, 64, 65, 100]
        outputs = self.check_inputs(source, [f"{value}\n".encode() for value in values])
        # -1 % 64 is -1, so u64(-1) is huge and the shift yields zero; the
        # unsigned cast instead masks the low six bits (63 -> 1 << 63).
        self.assertEqual(outputs[0],
                         b"0\n9223372036854775808\n")

    def test_faulting_array_operands_keep_their_bounds_check(self):
        for expr in ("a[i] % 64", "a[i] &amp; 63"):
            source = program(
                '<input name="i" type="u64"/>'
                '<array name="a" type="u64" length="8"/>'
                f'<print value="1 &lt;&lt; ({expr})"/>')
            outputs = self.check_inputs(source, [b"3\n", b"7\n"])
            self.assertEqual(outputs[0], b"1\n", expr)
            got = self.check_inputs(source, [b"8\n"])
            self.assertEqual(got, [b""], expr)
        # fault marker and status of the out-of-range run
        source = program(
            '<input name="i" type="u64"/>'
            '<array name="a" type="u64" length="8"/>'
            '<print value="1 &lt;&lt; (a[i] % 64)"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-n273-fault-") as directory:
            work = Path(directory)
            native = work / "native"
            compile_source(source).write(native)
            got = subprocess.run([str(native)], input=b"8\n",
                                 capture_output=True, timeout=30)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (BOUNDS_STATUS, b"", BOUNDS_MARKER))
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
                want = subprocess.run([str(oracle)], input=b"8\n",
                                      capture_output=True, timeout=30)
                self.assertEqual((got.returncode, got.stdout, got.stderr),
                                 (want.returncode, want.stdout, want.stderr))

    def test_a_faulting_left_operand_still_fires_first(self):
        source = program(
            '<input name="i" type="u64"/>'
            '<array name="a" type="u64" length="8"/>'
            '<print value="a[i] &lt;&lt; (i % 64)"/>')
        self.assertEqual(self.check_inputs(source, [b"3\n"]), [b"0\n"])
        got = self.check_inputs(source, [b"8\n"])
        self.assertEqual(got, [b""])

    def test_a_calling_count_operand_still_calls_the_function(self):
        functions = ('<function name="bump" params="v:u64" returns="u64">'
                     '<return value="v + 7"/></function>')
        source = program(
            '<input name="x" type="u64"/>'
            '<print value="1 &lt;&lt; (bump(x) % 64)"/>'
            '<print value="123 &lt;&lt; (bump(x) &amp; 63)"/>',
            functions=functions)
        values = [0, 57, 63, 64, 100]
        outputs = self.check_inputs(source, [f"{value}\n".encode() for value in values])
        self.assertEqual(outputs[0], b"128\n15744\n")   # bump(0) = 7

    def test_sieve_benchmark_builds_without_the_mask_and_keeps_its_output(self):
        source = (ROOT / "benchmarks" / "linux" / "sieve.html").read_text(encoding="utf-8")
        image = compile_source(source)
        self.assertFalse(has_mask(image.text, 0x3F))
        self.assertIn(SHL_RAX_CL, image.text)
        self.assertIn(SHR_RAX_CL, image.text)
        with tempfile.TemporaryDirectory(prefix="htmlk-n273-sieve-") as directory:
            binary = Path(directory) / "sieve"
            image.write(binary)
            got = subprocess.run([str(binary)], input=b"1000\n",
                                 capture_output=True, timeout=60)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (0, b"168\n76127\n", b""))


if __name__ == "__main__":
    unittest.main()
