"""Generated C from valid comparisons must compile under the canonical -Werror.

GCC's -Wtype-limits, -Wtautological-compare and -Wsign-compare fire on C the
compiler emits for valid HTML Kernel source: an unsigned value compared against
zero, a value compared with itself, a bitwise mask that fixes an equality such
as ``(x | 2) == 5``, and a promoted bitwise complement compared with a constant.
The C backend must keep the comparison's meaning (both operands still
evaluated) and the canonical ``gcc -Wall -Wextra -Werror`` build must accept its
output.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.htmlk import compile_html

GCC = shutil.which("gcc")
HOST_CAN_BUILD = bool(GCC) and sys.platform.startswith("linux")
WERROR = ("-std=c11", "-O2", "-Wall", "-Wextra", "-Werror")


def program(body: str, pre: str = "") -> str:
    return f"<program>{pre}<main>{body}</main></program>"


def kernel(body: str) -> str:
    return f'<kernel arch="x86_64"><onboot><print>k</print>{body}</onboot></kernel>'


def build_c(source: str, work: Path, name: str, target: str = "linux",
            flags: tuple[str, ...] = WERROR) -> Path:
    c_source = work / f"{name}.c"
    c_source.write_text(compile_html(source, target=target), encoding="utf-8")
    binary = work / name
    result = subprocess.run(
        [GCC, *flags, str(c_source), "-o", str(binary)],
        capture_output=True, text=True, timeout=90, check=False)
    if result.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + result.stderr)
    return binary


def run_c(source: str, work: Path, name: str) -> subprocess.CompletedProcess:
    binary = build_c(source, work, name)
    return subprocess.run([str(binary)], capture_output=True, timeout=30,
                          check=False)


@unittest.skipUnless(HOST_CAN_BUILD, "needs a host gcc on Linux")
class UnsignedBoundaryComparisonTests(unittest.TestCase):
    """``x >= 0``, ``0 > x`` and friends must compile with -Werror."""

    def test_unsigned_zero_boundaries_compile_and_run(self):
        cases = {
            "u64_ge_zero": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="x &gt;= 0"><print value="1"/></if><print value="0"/>',
                b"1\n0\n"),
            "u64_lt_zero": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="x &lt; 0"><print value="1"/></if><print value="0"/>',
                b"0\n"),
            "u64_zero_gt": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="0 &gt; x"><print value="1"/></if><print value="0"/>',
                b"0\n"),
            "u64_zero_le": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="0 &lt;= x"><print value="1"/></if><print value="0"/>',
                b"1\n0\n"),
            "u64_max_boundaries": (
                '<let name="x" type="u64" value="18446744073709551615"/>'
                '<if test="x &gt;= 0"><print value="1"/></if>'
                '<if test="0 &lt; x"><print value="2"/></if>'
                '<if test="0 &gt; x"><print value="3"/></if>',
                b"1\n2\n"),
            "u32_zero_boundaries": (
                '<let name="x" type="u32" value="4294967295"/>'
                '<if test="x &gt;= 0"><print value="1"/></if>'
                '<if test="x &lt; 0"><print value="2"/></if>'
                '<if test="0 &lt;= x"><print value="3"/></if>',
                b"1\n3\n"),
            "zero_folded_expression": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="x &gt;= (u64(1) - u64(1))"><print value="1"/></if>'
                '<if test="(u64(1) - u64(1)) &gt; x"><print value="2"/></if>',
                b"1\n"),
            "while_guard_zero_boundary": (
                '<let name="n" type="u64" value="0"/>'
                '<let name="i" type="u64" value="0"/>'
                '<while test="i &lt; 3">'
                '<if test="i &gt;= 0"><set name="n" value="n + 1"/></if>'
                '<set name="i" value="i + 1"/></while><print value="n"/>',
                b"3\n"),
        }
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, (body, expected) in cases.items():
                with self.subTest(case=name):
                    result = run_c(program(body), work, name)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, expected, b""))

    def test_unsigned_boundary_is_not_emitted_as_a_raw_c_comparison(self):
        generated = compile_html(program(
            '<let name="x" type="u64" value="5"/>'
            '<if test="x &gt;= 0"><print value="1"/></if>'), target="linux")
        self.assertNotIn(">= UINT64_C(0)", generated)
        # A meaningful comparison keeps its direct spelling.
        safe = compile_html(program(
            '<let name="x" type="u64" value="5"/>'
            '<if test="x &gt; 0 and x &lt; 2"><print value="1"/></if>'), target="linux")
        self.assertIn("htmlk_v_x < UINT64_C(2)", safe)
        self.assertIn("htmlk_v_x > UINT64_C(0)", safe)

    def test_operand_is_still_evaluated_for_faults(self):
        # The constant result must not skip the operand's bounds check.
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, test in (
                    ("ge_zero_fault", "v[i] &gt;= 0"),
                    ("zero_gt_fault", "0 &gt; v[i]")):
                with self.subTest(case=name):
                    source = program(
                        '<array name="v" type="u64" length="2"/>'
                        '<let name="i" type="u64" value="9"/>'
                        f'<if test="{test}"><print value="1"/></if><print value="0"/>')
                    result = run_c(source, work, name)
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr),
                        (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))


@unittest.skipUnless(HOST_CAN_BUILD, "needs a host gcc on Linux")
class SelfComparisonTests(unittest.TestCase):
    """``x == x`` and the other self-comparisons must compile with -Werror."""

    def test_same_expression_comparisons_compile_and_run(self):
        cases = {
            "u64_self": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="x == x"><print value="1"/></if>'
                '<if test="x != x"><print value="2"/></if>'
                '<if test="x &lt;= x"><print value="3"/></if>'
                '<if test="x &lt; x"><print value="4"/></if>'
                '<if test="x &gt;= x"><print value="5"/></if>',
                b"1\n3\n5\n"),
            "u32_self": (
                '<let name="x" type="u32" value="4294967295"/>'
                '<if test="x &gt; x"><print value="1"/></if>'
                '<if test="x == x"><print value="2"/></if>',
                b"2\n"),
            "i64_self": (
                '<let name="x" type="i64" value="-9223372036854775808"/>'
                '<if test="x &gt;= x"><print value="1"/></if>'
                '<if test="x &lt; x"><print value="2"/></if>',
                b"1\n"),
            "i32_self": (
                '<let name="x" type="i32" value="-7"/>'
                '<if test="x != x"><print value="1"/></if>'
                '<if test="x == x"><print value="2"/></if>',
                b"2\n"),
            "bool_self": (
                '<let name="f" type="bool" value="true"/>'
                '<if test="f == f"><print value="1"/></if>'
                '<if test="f != f"><print value="2"/></if>',
                b"1\n"),
            "compound_self": (
                '<let name="x" type="u64" value="5"/>'
                '<if test="(x + 1) == (x + 1)"><print value="1"/></if>'
                '<if test="(x + 1) &lt; (x + 1)"><print value="2"/></if>',
                b"1\n"),
        }
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, (body, expected) in cases.items():
                with self.subTest(case=name):
                    result = run_c(program(body), work, name)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, expected, b""))

    def test_both_operand_evaluations_are_kept(self):
        # A function without a reference parameter may still write bytes; each
        # operand of `noisy() == noisy()` has to run once, left to right.
        source = program(
            '<if test="noisy() == noisy()"><print value="1"/></if>'
            '<if test="noisy() &lt; noisy()"><print value="2"/></if>'
            '<print value="3"/>',
            '<function name="noisy" params="" returns="u64">'
            '<let name="b" type="bytes" length="2" text="x"/>'
            '<print value="b" length="1" newline="false"/><return value="7"/></function>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "noisy_self")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (0, b"xx1\nxx3\n", b""))

    def test_self_comparison_still_checks_its_operand(self):
        source = program(
            '<array name="v" type="u64" length="2"/>'
            '<let name="i" type="u64" value="9"/>'
            '<if test="v[i] == v[i]"><print value="1"/></if><print value="0"/>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "self_fault")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))


@unittest.skipUnless(HOST_CAN_BUILD, "needs a host gcc on Linux")
class ZeroTripLoopCodegenTests(unittest.TestCase):
    """A zero-trip ``repeat``/``while max`` must not emit ``loop < 0``."""

    def test_zero_trip_loops_compile_and_skip_test_and_body(self):
        source = program(
            '<array name="v" type="u64" length="2"/>'
            '<let name="i" type="u64" value="9"/>'
            '<let name="s" type="u64" value="0"/>'
            '<repeat times="0"><set name="s" value="1"/></repeat>'
            '<while test="v[i] == 1" max="0"><set name="s" value="2"/></while>'
            '<print value="s"/>')
        generated = compile_html(source, target="linux")
        self.assertNotIn("< UINT64_C(0)", generated)
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "zero_loops")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (0, b"0\n", b""))

    def test_zero_trip_loops_inside_a_function(self):
        source = program(
            '<print value="f(4)"/>',
            '<function name="f" params="n:u64" returns="u64">'
            '<let name="s" type="u64" value="0"/>'
            '<repeat times="0"><set name="s" value="9"/></repeat>'
            '<while test="n &lt; 5" max="0"><set name="s" value="n"/></while>'
            '<return value="s + n"/></function>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "zero_fn_loops")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (0, b"4\n", b""))

    def test_kernel_and_user_generated_c_compile_as_objects(self):
        kernel_body = (
            '<let name="x" type="u64" value="5"/>'
            '<if test="x &gt;= 0"><print value="1"/></if>'
            '<repeat times="0"><print value="2"/></repeat>'
            '<while test="x == x" max="0"><print value="3"/></while>')
        user_source = (
            '<program><main><let name="x" type="u32" value="7"/>'
            '<if test="x &gt;= 0"><print value="1"/></if>'
            '<print>done</print><halt/></main></program>')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            kernel_c = work / "kernel.c"
            kernel_c.write_text(compile_html(kernel(kernel_body), target="kernel"),
                                encoding="utf-8")
            user_c = work / "user.c"
            user_c.write_text(compile_html(user_source, target="user"),
                              encoding="utf-8")
            for name, source, target in (("kernel", kernel_c, "kernel"),
                                         ("user", user_c, "user")):
                with self.subTest(target=target):
                    flags = ["-std=c11", "-Wall", "-Wextra", "-Werror", "-c"]
                    if target == "kernel":
                        flags += ["-ffreestanding", "-fno-stack-protector", "-fno-pie"]
                    result = subprocess.run(
                        [GCC, *flags, str(source), "-o", str(work / f"{name}.o")],
                        capture_output=True, text=True, timeout=90, check=False)
                    self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(HOST_CAN_BUILD, "needs a host gcc on Linux")
class BitwiseMaskComparisonTests(unittest.TestCase):
    """Bitwise masks that fix a comparison must compile with -Werror.

    GCC rejects ``(x | 2) == 5`` and its siblings under -Wtautological-compare
    because the mask already fixes the outcome. The C backend decides those from
    the operands' known bits and emits the constant while still evaluating both
    operands; adjacent comparisons whose outcome is not fixed keep their value.
    """

    def test_tautological_bitwise_comparisons_compile_and_run(self):
        cases = {
            # The eight -Wtautological-compare triggers.
            "or_eq_false": '<let name="x" type="u64" value="7"/><if test="(x | 2) == 5"><print value="1"/><else><print value="0"/></else></if>',
            "or_ne_true": '<let name="x" type="u64" value="7"/><if test="(x | 2) != 5"><print value="1"/><else><print value="0"/></else></if>',
            "or_one_zero_eq": '<let name="x" type="u64" value="7"/><if test="(x | 1) == 0"><print value="1"/><else><print value="0"/></else></if>',
            "or_one_zero_ne": '<let name="x" type="u64" value="7"/><if test="(x | 1) != 0"><print value="1"/><else><print value="0"/></else></if>',
            "and_zero_one_eq": '<let name="x" type="u64" value="7"/><if test="(x & 0) == 1"><print value="1"/><else><print value="0"/></else></if>',
            "and_zero_one_ne": '<let name="x" type="u64" value="7"/><if test="(x & 0) != 1"><print value="1"/><else><print value="0"/></else></if>',
            "and_one_two_eq": '<let name="x" type="u64" value="7"/><if test="(x & 1) == 2"><print value="1"/><else><print value="0"/></else></if>',
            "and_two_four_eq": '<let name="x" type="u64" value="7"/><if test="(x & 2) == 4"><print value="1"/><else><print value="0"/></else></if>',
        }
        expected = {
            "or_eq_false": b"0\n", "or_ne_true": b"1\n",
            "or_one_zero_eq": b"0\n", "or_one_zero_ne": b"1\n",
            "and_zero_one_eq": b"0\n", "and_zero_one_ne": b"1\n",
            "and_one_two_eq": b"0\n", "and_two_four_eq": b"0\n",
        }
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, body in cases.items():
                with self.subTest(case=name):
                    result = run_c(program(body), work, name)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, expected[name], b""))

    def test_more_bitwise_mask_triggers_compile_and_run(self):
        cases = {
            "literal_first_eq": ('<let name="x" type="u64" value="7"/><if test="5 == (x | 2)"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "or_full_mask_eq": ('<let name="x" type="u64" value="7"/><if test="(x | 18446744073709551615) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "nested_or_eq": ('<let name="x" type="u64" value="7"/><if test="((x | 3) | 12) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "complement_or_eq": ('<let name="x" type="u64" value="7"/><if test="(~x | 1) == 4"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "masked_three_eq_eight": ('<let name="x" type="u64" value="7"/><if test="(x & 3) == 8"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "or_three_eq_eight": ('<let name="x" type="u64" value="7"/><if test="(x | 3) == 8"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "u32_mask_eq": ('<let name="x" type="u32" value="7"/><if test="(x | 2) == 5"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "u32_mask_ne": ('<let name="x" type="u32" value="7"/><if test="(x | 2) != 5"><print value="1"/><else><print value="0"/></else></if>', b"1\n"),
            "u32_or_one_zero_eq": ('<let name="x" type="u32" value="7"/><if test="(x | 1) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "u32_and_two_four_eq": ('<let name="x" type="u32" value="7"/><if test="(x & 2) == 4"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            # Masks around an operand the walk cannot see through.
            "array_element_mask": ('<array name="v" type="u64" length="4"/><let name="i" type="u64" value="1"/><if test="(v[i] | 1) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "struct_field_mask": ('<let name="p" type="P"/><if test="(p.a | 1) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "call_mask": ('<let name="x" type="u64" value="7"/><if test="(f(x) | 1) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            # A narrowing/widening cast keeps known high zero bits.
            "cast_extension_mask": ('<let name="y" type="u32" value="3"/><if test="(u64(y) | 1) == 0"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            "cast_extension_high": ('<let name="y" type="u32" value="3"/><if test="~u64(y) == 6"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            # Bytes elements are one byte: bits 8..63 are known zero.
            "bytes_range_true": ('<let name="b" type="bytes" length="4"/><if test="(b[0] | 15) <= 65535"><print value="1"/><else><print value="0"/></else></if>', b"1\n"),
            "bytes_range_false": ('<let name="b" type="bytes" length="4"/><if test="b[0] == 18446744073709551615"><print value="1"/><else><print value="0"/></else></if>', b"0\n"),
            # Expanded complement of a promoted byte: GCC warns on this compare.
            "promoted_complement_compare": ('<let name="b" type="bytes" length="4"/><if test="~u32(u64(b[0])) == 4294967295"><print value="1"/><else><print value="0"/></else></if>', b"1\n"),
        }
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            pres = {
                "struct_field_mask": '<struct name="P"><field name="a" type="u64"/></struct>',
                "call_mask": '<function name="f" params="a:u64" returns="u64"><return value="a"/></function>',
            }
            for name, (body, expected) in cases.items():
                with self.subTest(case=name):
                    source = program(body, pres.get(name, ""))
                    result = run_c(source, work, name)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, expected, b""))

    def test_tautological_mask_is_folded_in_generated_c(self):
        generated = compile_html(program(
            '<let name="x" type="u64" value="7"/>'
            '<if test="(x | 2) == 5"><print value="1"/></if>'), target="linux")
        self.assertIn("(void)(UINT64_C(5)), 0)", generated)
        self.assertNotIn(" == UINT64_C(5)", generated)

    def test_adjacent_bitwise_comparisons_keep_their_meaning(self):
        cases = {
            "or_one_eq_one_even": (0, "(x | 1) == 1", b"1\n"),
            "or_one_eq_one_odd": (7, "(x | 1) == 1", b"0\n"),
            "and_zero_eq_zero": (7, "(x & 0) == 0", b"1\n"),
            "or_one_lt_one": (0, "(x | 1) < 1", b"0\n"),
            "and_one_gt_one": (7, "(x & 1) > 1", b"0\n"),
            "and_two_gt_three": (7, "(x & 2) > 3", b"0\n"),
            "xor_self_ne_zero": (7, "(x ^ x) != 0", b"0\n"),
            "mul_zero_eq_zero": (7, "(x * 0) == 0", b"1\n"),
            "mod_one_eq_one": (7, "(x % 1) == 1", b"0\n"),
            "or_zero_eq_x": (7, "(x | 0) == x", b"1\n"),
            "and_mask_two_eq_two": (3, "(x & 2) == 2", b"1\n"),
            "and_mask_two_eq_two_clear": (1, "(x & 2) == 2", b"0\n"),
            "or_mask_eq_six": (4, "(x | 2) == 6", b"1\n"),
            "or_mask_eq_six_no": (5, "(x | 2) == 6", b"0\n"),
            "xor_self_under_mask": (7, "((x ^ x) & 7) <= (x | 1)", b"1\n"),
        }
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, (value, test, expected) in cases.items():
                with self.subTest(case=name):
                    escaped = test.replace("<", "&lt;").replace(">", "&gt;")
                    body = (f'<let name="x" type="u64" value="{value}"/>'
                            f'<if test="{escaped}"><print value="1"/><else>'
                            f'<print value="0"/></else></if>')
                    result = run_c(program(body), work, name)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, expected, b""))

    def test_folded_comparison_still_checks_operand_faults(self):
        source = program(
            '<array name="v" type="u64" length="2"/>'
            '<let name="i" type="u64" value="9"/>'
            '<if test="(v[i] | 1) == 0"><print value="1"/></if><print value="0"/>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "mask_fault")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))

    def test_folded_comparison_keeps_operand_side_effects(self):
        source = program(
            '<if test="(noisy() | 1) == 0"><print value="1"/><else>'
            '<print value="0"/></else></if><print value="7"/>',
            '<function name="noisy" params="" returns="u64">'
            '<let name="b" type="bytes" length="2" text="x"/>'
            '<print value="b" length="1" newline="false"/><return value="7"/></function>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_c(source, Path(directory), "mask_side_effect")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (0, b"x0\n7\n", b""))


if __name__ == "__main__":
    unittest.main()
