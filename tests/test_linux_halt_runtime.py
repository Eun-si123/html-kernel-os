"""P1: Linux runtime <halt code="expr"> and early <halt> in blocks/functions.

* On the Linux target a <halt/> may sit inside <if>/<else>, <while>, <repeat>,
  <for>, <switch> cases and <function> bodies: it flushes buffered stdout and
  ends the process immediately with its code (0 when omitted).
* A non-literal <halt code="expr"/> follows the canonical u64 expression rules
  (u32 needs an explicit u64(...) cast) and its low 8 bits (v mod 256) are the
  exit status; a constant literal expression outside 0..255 is refused at
  compile time just like a bytes <store> literal.
* Ring3 user and kernel keep the legacy top-level-only literal rule and the
  existing HK101/HK211 messages. Legacy Linux programs that only use a final
  top-level <halt/> or <halt code="N"/> keep byte-identical generated C and N2
  binaries (the htmlk_halt helper and dynamic epilogue are emitted only when
  needed).
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.diagnostics import check  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import HaltIR, lower  # noqa: E402
from compiler.language import CompileError  # noqa: E402

GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(functions: str, body: str) -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path) -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], capture_output=True, timeout=60, check=False)


def run_c(source: str, work: Path) -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], capture_output=True, timeout=60, check=False)


class PairMixin:
    def setUp(self) -> None:
        if not HOST:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")

    def check_both(self, source: str, *, code: int = 0, stdout: bytes = b"",
                   stderr: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-p1-") as directory:
            work = Path(directory)
            expected = (code, stdout, stderr)
            native = run_native(source, work)
            self.assertEqual((native.returncode, native.stdout, native.stderr), expected)
            if GCC:
                oracle = run_c(source, work)
                self.assertEqual(
                    (oracle.returncode, oracle.stdout, oracle.stderr), expected)


class NestedHaltExecutionTests(unittest.TestCase, PairMixin):
    def test_if_and_else_early_exit_flushes_stdout(self):
        source = program(
            "",
            '<let name="e" value="0"/><print>start</print>'
            '<if test="e &gt; 1"><print>branch</print><halt code="2"/>'
            '<else><print>else</print><halt code="3"/></else></if>'
            '<print>unreached</print><halt code="7"/>')
        self.check_both(source, code=3, stdout=b"start\nelse\n")
        source = program(
            "",
            '<let name="e" value="2"/><print>start</print>'
            '<if test="e &gt; 1"><print>branch</print><halt code="2"/>'
            '<else><print>else</print><halt code="3"/></else></if>'
            '<print>unreached</print><halt code="7"/>')
        self.check_both(source, code=2, stdout=b"start\nbranch\n")

    def test_while_halt_and_repeat_and_for(self):
        self.check_both(program(
            "",
            '<let name="i" value="0"/><while test="i &lt; 10">'
            '<print value="i"/><if test="i == 2"><halt code="4"/></if>'
            '<set name="i" value="i + 1"/></while><halt code="1"/>'),
            code=4, stdout=b"0\n1\n2\n")
        self.check_both(program(
            "",
            '<repeat times="5"><print>x</print><halt code="5"/>'
            '<print>y</print></repeat><print>z</print><halt/>'),
            code=5, stdout=b"x\n")
        self.check_both(program(
            "",
            '<for name="i" from="0" to="5"><if test="i == 2">'
            '<halt code="6"/></if><print value="i"/></for><halt/>'),
            code=6, stdout=b"0\n1\n")

    def test_switch_case_and_default_halt(self):
        body = ('<let name="x" value="2"/><switch expr="x">'
                '<case value="1"><print>one</print></case>'
                '<case value="2"><print>two</print><halt code="6"/></case>'
                '<default><print>other</print><halt code="9"/></default>'
                '</switch><print>after</print><halt/>')
        self.check_both(program("", body), code=6, stdout=b"two\n")

    def test_fallthrough_without_top_level_halt_exits_zero(self):
        source = program(
            "",
            '<let name="x" value="0"/><if test="x == 1"><halt code="5"/></if>'
            '<print>done</print>')
        self.check_both(source, code=0, stdout=b"done\n")

    def test_top_level_literal_halt_coexists_with_nested_halt(self):
        source = program(
            "",
            '<let name="x" value="0"/><if test="x == 1"><halt code="2"/></if>'
            '<print>fall</print><halt code="7"/>')
        self.check_both(source, code=7, stdout=b"fall\n")

    def test_large_buffered_stdout_is_flushed_before_nested_halt(self):
        source = program(
            "",
            '<let name="i" value="0"/><while test="i &lt; 20000">'
            '<print value="i"/><if test="i == 19999"><halt code="42"/></if>'
            '<set name="i" value="i + 1"/></while><halt/>')
        expected = "".join(f"{i}\n" for i in range(20000)).encode()
        self.assertGreater(len(expected), 65536)
        self.check_both(source, code=42, stdout=expected)


class FunctionHaltTests(unittest.TestCase, PairMixin):
    def test_function_halt_exits_without_returning_to_caller(self):
        functions = (
            '<function name="check" params="v:u64" returns="u64">'
            '<if test="v == 0"><halt code="9"/></if>'
            '<return value="v"/></function>')
        source = program(
            functions,
            '<print>before</print><print value="check(0)"/>'
            '<print>after</print><halt/>')
        self.check_both(source, code=9, stdout=b"before\n")

    def test_function_halt_code_expression_reads_parameter(self):
        functions = (
            '<function name="check" params="v:u64" returns="u64">'
            '<if test="v == 7"><halt code="v + 2"/></if>'
            '<return value="0"/></function>')
        source = program(functions, '<print>x</print><halt code="check(7)"/>')
        self.check_both(source, code=9, stdout=b"x\n")

    def test_parameter_read_only_before_and_in_halt_expression(self):
        # The leading <let> takes the parameter home only when the parameter
        # has no other read; the halt code expression is such a read.
        functions = (
            '<function name="f" params="p:u64" returns="u64">'
            '<let name="v" value="p"/>'
            '<if test="v == 7"><halt code="p"/></if>'
            '<return value="v"/></function>')
        source = program(functions, '<print>x</print><print value="f(0)"/>'
                                    '<print value="f(7)"/><halt/>')
        self.check_both(source, code=7, stdout=b"x\n0\n")

    def test_function_called_only_from_halt_code_expression_is_kept(self):
        functions = (
            '<function name="f" params="n:u64" returns="u64">'
            '<let name="i" value="0"/>'
            '<while test="i &lt; n"><set name="i" value="i + 1"/></while>'
            '<return value="i + 4"/></function>')
        source = program(functions, '<print>start</print><halt code="f(2)"/>')
        self.check_both(source, code=6, stdout=b"start\n")

    def test_halt_inside_repeat_in_function(self):
        functions = (
            '<function name="die" params="n:u64" returns="void">'
            '<repeat times="4"><if test="n &lt; 3"><halt code="n"/></if></repeat>'
            '<return/></function>')
        source = program(functions, '<call value="die(2)"/><print>late</print><halt/>')
        self.check_both(source, code=2, stdout=b"")


class RuntimeCodeExpressionTests(unittest.TestCase, PairMixin):
    def test_u64_expression_and_low_byte_truncation(self):
        for value, code in ((3, 3), (255, 255), (256, 0), (300, 44), (1000, 232)):
            with self.subTest(value=value):
                source = program(
                    "",
                    f'<print>x</print><let name="errors" value="{value}"/>'
                    '<halt code="errors"/>')
                self.check_both(source, code=code, stdout=b"x\n")

    def test_mask_and_explicit_u64_cast(self):
        self.check_both(program(
            "",
            '<print>x</print><let name="e" value="300"/>'
            '<halt code="e &amp; 0xFF"/>'), code=44, stdout=b"x\n")
        self.check_both(program(
            "",
            '<print>x</print><let name="e" type="u32" value="300"/>'
            '<halt code="u64(e)"/>'), code=44, stdout=b"x\n")

    def test_constant_expression_forms_compile_and_run(self):
        for value, code in (("0x10", 16), ("1+1", 2), ("+1", 1), ("7 ", 7)):
            with self.subTest(value=value):
                source = program("", f'<print>x</print><halt code="{value}"/>')
                self.check_both(source, code=code, stdout=b"x\n")

    def test_call_expression_in_halt_code(self):
        functions = (
            '<function name="f" params="x:u64" returns="u64">'
            '<return value="x * 2"/></function>')
        source = program(functions, '<print>hi</print><halt code="f(3)"/>')
        self.check_both(source, code=6, stdout=b"hi\n")

    def test_array_load_in_halt_code_expression(self):
        source = program(
            "",
            '<array name="a" values="5,6,7"/><let name="i" value="1"/>'
            '<print>x</print><halt code="a[i]"/>')
        self.check_both(source, code=6, stdout=b"x\n")
        source = program("", '<array name="a" values="5,6,7"/>'
                             '<print>x</print><halt code="a[2]"/>')
        self.check_both(source, code=7, stdout=b"x\n")

    def test_pruned_constant_test_does_not_delete_variable_used_by_halt(self):
        source = program(
            "",
            '<let name="x" value="5"/>'
            '<if test="x == 5"><halt code="x"/></if><print>late</print><halt/>')
        self.check_both(source, code=5, stdout=b"")

    @unittest.skipUnless(HOST and os.path.exists("/dev/full"),
                         "needs Linux /dev/full to force a stdout write error")
    def test_stdout_write_error_reports_status_one(self):
        source = program("", '<print>x</print><let name="e" value="300"/>'
                             '<halt code="e"/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-p1-") as directory:
            work = Path(directory)
            binary = work / "native"
            native_x86.compile_source(source).write(binary)
            with open("/dev/full", "wb") as full:
                native = subprocess.run([str(binary)], stdout=full,
                                        stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(native.returncode, 1)
            if GCC:
                c_path = work / "program.c"
                c_path.write_text(compile_html(source, target="linux"),
                                  encoding="utf-8")
                c_binary = work / "cprogram"
                subprocess.run(["gcc", "-std=c11", "-O2", str(c_path), "-o",
                                str(c_binary)], check=True, capture_output=True)
                with open("/dev/full", "wb") as full:
                    oracle = subprocess.run([str(c_binary)], stdout=full,
                                            stderr=subprocess.PIPE, timeout=60)
                self.assertEqual(oracle.returncode, 1)


class FrontendValidationTests(unittest.TestCase):
    def test_ir_records_code_expression_and_walks_it(self):
        source = program("", '<let name="e" value="3"/>'
                             '<print>x</print><if test="e &gt; 0">'
                             '<halt code="e + 1"/></if><halt/>')
        lowered = lower(source, target="linux")
        halts = [node for node in lowered.statements() if isinstance(node, HaltIR)]
        dynamic = [halt for halt in halts if halt.code_expr is not None]
        self.assertEqual(len(dynamic), 1)
        self.assertEqual(dynamic[0].code_expr.type.value, "u64")
        expressions = list(lowered.expressions())
        self.assertIn(dynamic[0].code_expr, expressions)

    def test_type_errors_follow_the_canonical_expression_rules(self):
        cases = [
            ('<let name="e" type="u32" value="3"/>', '<halt code="e"/>',
             "expected u64 expression but got u32"),
            ('<let name="b" type="bool" value="1 == 1"/>', '<halt code="b"/>',
             "expected number expression, got bool"),
            ('', '<halt code="1.0"/>', "expression"),
            ('', '<halt code=""/>', "expression must contain"),
            ('', '<halt code="1 +"/>', "invalid expression"),
            ('', '<halt code=" 7"/>', "invalid expression"),
            ('', '<halt code="７"/>', "invalid expression"),
        ]
        for decls, halt, fragment in cases:
            source = program("", f'<print>x</print>{decls}{halt}')
            with self.subTest(halt=halt):
                for front in (lambda: compile_html(source, target="linux"),
                              lambda: lower(source, target="linux")):
                    with self.assertRaisesRegex(CompileError, fragment):
                        front()

    def test_constant_code_outside_0_255_is_rejected_at_compile_time(self):
        for value in ("-1", "256", "999", "1000", "200+100"):
            source = program("", f'<print>x</print><halt code="{value}"/>')
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                        CompileError, "halt code must be a decimal integer between 0 and 255"):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(
                        CompileError, "halt code must be a decimal integer between 0 and 255"):
                    lower(source, target="linux")

    def test_ring3_and_kernel_keep_legacy_rejections(self):
        nested_user = ('<program><main><print>ok</print>'
                       '<if test="1 == 1"><halt/></if><halt/></main></program>')
        nested_kernel = ('<kernel><onboot><if test="1 == 1"><halt/></if>'
                         '</onboot></kernel>')
        for target, source in (("user", nested_user), ("kernel", nested_kernel)):
            with self.subTest(target=target):
                with self.assertRaisesRegex(CompileError,
                                            r"<halt> is not allowed under <if>"):
                    compile_html(source, target=target)
        with self.assertRaisesRegex(CompileError, "halt code must be a decimal integer"):
            compile_html('<program><main><print>ok</print>'
                         '<halt code="errors"/></main></program>', target="user")
        kernel_code = ('<kernel arch="x86_64"><onboot><print>x</print>'
                       '<halt code="1"/></onboot></kernel>')
        with self.assertRaisesRegex(CompileError,
                                    "halt code is only valid on the Linux and native Ring3"):
            compile_html(kernel_code, target="kernel")
        result = check(kernel_code, target="kernel", file="fixture.html")
        self.assertFalse(result["ok"])
        self.assertEqual(result["diagnostics"][0]["code"], "HK211_TARGET")
        result = check(nested_user, target="user", file="fixture.html")
        self.assertFalse(result["ok"])
        self.assertEqual(result["diagnostics"][0]["code"], "HK101_TAG")

    def test_top_level_unreachable_statement_after_halt_is_still_rejected(self):
        source = program("", '<halt/><print>late</print>')
        with self.assertRaisesRegex(CompileError, "no statements are allowed after <halt/>"):
            compile_html(source, target="linux")

    def test_dynamic_helper_only_appears_when_needed(self):
        legacy = program("", '<print>ok</print><halt code="7"/>')
        self.assertNotIn("htmlk_halt", compile_html(legacy, target="linux"))
        dynamic = program("", '<print>ok</print><if test="1 == 1">'
                              '<halt code="2"/></if><halt/>')
        self.assertIn("htmlk_halt", compile_html(dynamic, target="linux"))


class LegacyByteIdentityTests(unittest.TestCase):
    """Legacy top-level final <halt>/<halt code="N"/> output must not move."""

    LEGACY = {
        "basic": (
            '<program><main><print>ok</print><halt/></main></program>',
            "4ff49c39bf8e3aa259397435a2d05b3296bdacbf057fbc9bc0a1c87d549f3ed7",
            "4cbb3e50628cc2323ffcbec4d3d596db0c3454b7998de28dffe61aa36ba6aa5e",
        ),
        "code7": (
            '<program><main><print>ok</print><halt code="7"/></main></program>',
            "e1cd473c83ea74d8440c1a3fdf259878d36c297d1b30bd34131309b2ad9ceaa9",
            "f3be49381002f8ac4ea847e1936f4df0947b5ab05bf5b408de0290a41ac764a3",
        ),
        "func": (
            '<program><function name="add" params="a:u64,b:u64" returns="u64">'
            '<return value="a + b"/></function>'
            '<main><print value="add(2, 3)"/><halt/></main></program>',
            "09798a55aaa30cd63a043c35150d713c2978e296f4254c207da7a8bd0a6ea887",
            "29245ec3d787904a497b2b6edf54b924c5c78691f30536535b349f457df2e902",
        ),
    }

    def test_legacy_c_and_n2_are_byte_identical(self):
        for name, (source, c_digest, elf_digest) in self.LEGACY.items():
            with self.subTest(name=name):
                c_text = compile_html(source, target="linux")
                self.assertEqual(hashlib.sha256(c_text.encode()).hexdigest(), c_digest)
                self.assertNotIn("htmlk_halt", c_text)
                image = native_x86.compile_source(source)
                self.assertEqual(hashlib.sha256(bytes(image.elf)).hexdigest(), elf_digest)
                self.assertEqual(image.elf, native_x86.compile_source(source).elf)


if __name__ == "__main__":
    unittest.main()
