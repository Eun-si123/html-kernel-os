"""Linux target: UTF-8 string literals and the unified <print> newline default.

Covers two linked language additions:

  * ``<let name="s" type="bytes" length="N" text="..."/>`` (Linux only): a UTF-8
    literal initialiser for a bytes buffer. Only ``\\n``, ``\\t``, ``\\\\`` and
    ``\\"`` escapes are accepted; the capacity check counts encoded UTF-8 bytes,
    not characters, and the unfilled tail stays zero.
  * Every ``<print>`` form (numeric value, text body, raw bytes) now appends a
    trailing LF by default (``newline="true"``). ``newline="false"`` omits it on
    Linux and kernel; invalid values are compile errors and the Ring3 user
    target refuses ``newline="false"`` by name. ``<print text="..."/>`` is not
    an attribute and gets a hint pointing at ``<print>...</print>``.

Every executed case is compared byte-for-byte between generated C (GCC) and
the direct x86-64 backend (N2). GCC-dependent cases skip honestly when no
host gcc exists; N2 execution cases need an x86-64 Linux host.
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import (  # noqa: E402
    ArrayDeclIR, PrintBytesIR, PrintTextIR, PrintValueIR, lower,
)
from compiler.language import CompileError  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
KOREAN_LABEL = EXAMPLES / "korean-label.html"
READ_UPPER = EXAMPLES / "read-line-words-upper.html"


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def run_native(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    native_x86.compile_source(source).write(binary)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def run_c(source: str, work: Path, stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary)], input=stdin, capture_output=True,
                          timeout=20, check=False)


def same(test: unittest.TestCase, observed: subprocess.CompletedProcess,
         expected_code: int, expected_stdout: bytes, expected_stderr: bytes) -> None:
    test.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                     (expected_code, expected_stdout, expected_stderr))


def refusal(test: unittest.TestCase, source: str, target: str,
            fragment: str, code: str) -> None:
    """The C path, the typed IR and diagnostics all refuse with one message."""
    report = diagnostics.check(source, target=target, file="literals.html")
    test.assertFalse(report["ok"], report)
    diagnostic = report["diagnostics"][0]
    test.assertEqual(diagnostic["code"], code, diagnostic)
    test.assertIn(fragment, diagnostic["message"])
    test.assertTrue(diagnostic["hint"])
    with test.assertRaisesRegex(CompileError, re.escape(fragment)):
        compile_html(source, target=target)
    with test.assertRaisesRegex(CompileError, re.escape(fragment)):
        lower(source, target=target)


class BytesTextInitTests(unittest.TestCase):
    """<let type="bytes" text="..."/>: UTF-8 literal initialisation."""

    def run_both(self, source: str, expected: bytes, *, stdin: bytes = b"") -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-literal-") as directory:
            work = Path(directory)
            native = run_native(source, work, stdin)
            same(self, native, 0, expected, b"")
            if GCC:
                oracle = run_c(source, work, stdin)
                same(self, oracle, 0, expected, b"")
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_ascii_literal_tail_is_zero_padded(self):
        source = program('<let name="s" type="bytes" length="8" text="hello"/>'
                         '<print value="s" length="8" newline="false"/><halt/>')
        self.run_both(source, b"hello\x00\x00\x00")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_empty_text_is_zero_initialised(self):
        source = program('<let name="s" type="bytes" length="4" text=""/>'
                         '<print value="s" length="4" newline="false"/><halt/>')
        self.run_both(source, b"\x00\x00\x00\x00")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_supported_escapes_and_html_entities(self):
        # Single-quoted HTML attribute carries the \" escape unchanged.
        source = program('<let name="s" type="bytes" length="16" '
                         "text='a\\nb\\tc\\\\d\\\"e'/>"
                         '<print value="s" length="9" newline="false"/><halt/>')
        self.run_both(source, b"a\nb\tc\\d\"e")
        entities = program('<let name="s" type="bytes" length="8" text="a&amp;b"/>'
                           '<print value="s" length="3" newline="false"/><halt/>')
        self.run_both(entities, b"a&b")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_exact_length_fit(self):
        source = program('<let name="s" type="bytes" length="5" text="hello"/>'
                         '<print value="s" length="5"/><halt/>')
        self.run_both(source, b"hello\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_korean_counts_encoded_utf8_bytes(self):
        # "가" is 3 UTF-8 bytes and "합계: " is 8.
        source = program('<let name="s" type="bytes" length="3" text="가"/>'
                         '<print value="s" length="3" newline="false"/>'
                         '<let name="t" type="bytes" length="16" text="합계: "/>'
                         '<print value="t" length="16" newline="false"/><halt/>')
        self.run_both(source, "가".encode("utf-8") + "합계: ".encode("utf-8") + b"\x00" * 8)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_literal_in_function_and_onboot_form(self):
        source = ('<program><function name="first" params="" returns="u64">'
                  '<let name="s" type="bytes" length="4" text="z"/>'
                  '<return value="s[0]"/></function>'
                  '<main><let name="k" type="bytes" length="4" text="ok"/>'
                  '<print value="first()"/>'
                  '<print value="k" length="2" newline="false"/><halt/></main></program>')
        self.run_both(source, b"122\nok")
        onboot = ("<kernel><onboot><let name=\"s\" type=\"bytes\" length=\"4\" text=\"ab\"/>"
                  '<print value="s" length="2"/><halt/></onboot></kernel>')
        self.run_both(onboot, b"ab\n")


class BytesTextErrorTests(unittest.TestCase):
    """Compile-time refusals for bytes text literals."""

    def test_korean_over_length_is_refused_by_utf8_byte_count(self):
        failing = program('<let name="s" type="bytes" length="8" text="가나다"/>'
                          '<print value="s" length="8"/><halt/>')
        refusal(self, failing, "linux",
                "bytes text encodes to 9 UTF-8 bytes, which exceeds length 8",
                "HK301_BOUNDS")
        passing = program('<let name="s" type="bytes" length="9" text="가나다"/>'
                          '<print value="s" length="9"/><halt/>')
        self.assertTrue(diagnostics.check(passing, target="linux", file="ok.html")["ok"])
        compile_html(passing, target="linux")
        lower(passing, target="linux")

    def test_ascii_over_length_and_single_character_korean(self):
        # "가" is 3 bytes: length 2 fails even though it is one character.
        source = program('<let name="s" type="bytes" length="2" text="가"/>'
                         '<print value="s" length="2"/><halt/>')
        refusal(self, source, "linux",
                "bytes text encodes to 3 UTF-8 bytes, which exceeds length 2",
                "HK301_BOUNDS")
        ascii_source = program('<let name="s" type="bytes" length="4" text="hello"/>'
                               '<print value="s" length="4"/><halt/>')
        refusal(self, ascii_source, "linux",
                "bytes text encodes to 5 UTF-8 bytes, which exceeds length 4",
                "HK301_BOUNDS")

    def test_unknown_escapes_and_trailing_backslash(self):
        for escaped in ("\\x41", "\\r", "\\0", "\\a", "\\q"):
            source = program(f'<let name="s" type="bytes" length="8" text="a{escaped}b"/>'
                             '<print value="s" length="8"/><halt/>')
            with self.subTest(escape=escaped):
                refusal(self, source, "linux",
                        f"unsupported escape '\\{escaped[1]}'", "HK102_ATTRS")
        trailing = program('<let name="s" type="bytes" length="8" text="abc\\"/>'
                           '<print value="s" length="8"/><halt/>')
        refusal(self, trailing, "linux", "bytes text ends with a lone backslash",
                "HK102_ATTRS")

    def test_value_and_text_together_and_text_on_non_bytes(self):
        both = program('<let name="s" type="bytes" length="4" value="65" text="a"/>'
                       '<print value="s" length="4"/><halt/>')
        refusal(self, both, "linux",
                "a bytes buffer cannot take both value= and text=", "HK102_ATTRS")
        scalar = program('<let name="x" type="u64" value="1" text="hi"/>'
                         '<print value="x"/><halt/>')
        refusal(self, scalar, "linux",
                'text= is only valid with type="bytes"', "HK102_ATTRS")
        inferred = program('<let name="x" text="hi"/><print value="1"/><halt/>')
        refusal(self, inferred, "linux",
                'text= is only valid with type="bytes"', "HK102_ATTRS")


class UnifiedPrintNewlineTests(unittest.TestCase):
    """Every <print> form defaults to a trailing LF; newline="false" omits it."""

    def run_both(self, source: str, expected: bytes) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-newline-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            same(self, native, 0, expected, b"")
            if GCC:
                oracle = run_c(source, work)
                same(self, oracle, 0, expected, b"")
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_all_three_forms_default_to_newline(self):
        source = program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="s" type="bytes" length="4" text="ab"/>'
            '<print value="x"/>'
            '<print>hi</print>'
            '<print value="s" length="2"/>'
            '<halt/>')
        self.run_both(source, b"7\nhi\nab\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_newline_false_across_all_three_forms_and_signed_values(self):
        source = program(
            '<let name="x" type="u64" value="7"/>'
            '<let name="s" type="bytes" length="4" text="ab"/>'
            '<print value="x" newline="false"/>'
            '<print newline="false">:</print>'
            '<print value="s" length="2" newline="false"/>'
            '<print newline="false">:</print>'
            '<print value="i64(-9)" newline="false"/>'
            '<print value="i32(12)" newline="true"/>'
            '<print value="x" newline="true"/>'
            '<halt/>')
        self.run_both(source, b"7:ab:-912\n7\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_newline_inside_branches_and_loops(self):
        source = program(
            '<let name="n" type="u64" value="1"/>'
            '<if test="n == 1"><print newline="false">a</print>'
            '<else><print newline="false">b</print></else></if>'
            '<repeat times="2"><print newline="false">r</print></repeat>'
            '<for name="i" from="1" to="3"><print value="i" newline="false"/>'
            '</for>'
            '<while test="n &lt; 3" max="3"><print value="n" newline="false"/>'
            '<set name="n" value="n + 1"/></while>'
            '<print>end</print><halt/>')
        self.run_both(source, b"arr12312end\n")

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_newline_false_on_kernel_form_linux_target(self):
        source = ('<kernel><onboot><let name="s" type="bytes" length="4" text="ab"/>'
                  '<print newline="false">[</print><print value="s" length="2" newline="false"/>'
                  '<print newline="false">]</print><print>done</print>'
                  '<halt/></onboot></kernel>')
        self.run_both(source, b"[ab]done\n")

    def test_invalid_newline_values_are_compile_errors(self):
        for value in ("yes", "TRUE", "False", "1", "true ", ""):
            source = program(f'<print value="1" newline="{value}"/><halt/>')
            with self.subTest(value=value):
                refusal(self, source, "linux",
                        f'newline must be "true" or "false" (got \'{value}\')',
                        "HK102_ATTRS")

    def test_print_text_attribute_gives_body_hint(self):
        for source in ('<program><main><print text="hello"/><halt/></main></program>',
                       '<program><main><print text="hello"></print><halt/></main></program>'):
            with self.subTest(source=source):
                report = diagnostics.check(source, target="linux", file="p.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK102_ATTRS")
                self.assertIn("<print> has no text= attribute", diagnostic["message"])
                self.assertIn("<print>...</print>", diagnostic["hint"])
                self.assertIn('<print newline="false">...</print>', diagnostic["hint"])
                with self.assertRaisesRegex(CompileError, "has no text= attribute"):
                    compile_html(source, target="linux")
                with self.assertRaisesRegex(CompileError, "has no text= attribute"):
                    lower(source, target="linux")

    def test_ir_carries_newline_flags_and_literal_bytes(self):
        source = program(
            '<let name="s" type="bytes" length="8" text="가"/>'
            '<print newline="false">x</print><print value="3"/>'
            '<print value="s" length="3" newline="false"/><halt/>')
        ir = lower(source, target="linux")
        statements = list(ir.entry)
        declared = next(s for s in statements if isinstance(s, ArrayDeclIR))
        self.assertEqual(declared.initial, "가".encode("utf-8"))
        texts = [s for s in statements if isinstance(s, PrintTextIR)]
        values = [s for s in statements if isinstance(s, PrintValueIR)]
        raws = [s for s in statements if isinstance(s, PrintBytesIR)]
        self.assertEqual((texts[0].newline, texts[0].payload), (False, b"x"))
        self.assertEqual(values[0].newline, True)
        self.assertEqual(raws[0].newline, False)
        self.assertEqual(texts[0].text, "x")


class ExampleTests(unittest.TestCase):
    """The two required completion examples, byte-identical C vs N2."""

    def test_read_line_words_upper_example(self):
        source = READ_UPPER.read_text(encoding="utf-8")
        self.assertNotIn('name="newline"', source)
        self.assertIn('<print newline="false">words: </print>', source)
        self.assertIn('<print value="buf" length="n"/>', source)
        cases = ((b"Hello World\n", b"words: 2\nHELLO WORLD\n"),
                 (b"a bb ccc\n", b"words: 3\nA BB CCC\n"),
                 (b"", b"words: 0\n\n"))
        if not HOST:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")
        with tempfile.TemporaryDirectory(prefix="htmlk-read-example-") as directory:
            work = Path(directory)
            for stdin, expected in cases:
                with self.subTest(stdin=stdin):
                    native = run_native(source, work, stdin)
                    same(self, native, 0, expected, b"")
                    if GCC:
                        oracle = run_c(source, work, stdin)
                        same(self, oracle, 0, expected, b"")
                        self.assertEqual(
                            (native.returncode, native.stdout, native.stderr),
                            (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_korean_label_example(self):
        source = KOREAN_LABEL.read_text(encoding="utf-8")
        expected = "합계: 42\n합계: 42\n끝\n".encode("utf-8")
        self.assertIn('text="합계: "', source)
        if not HOST:
            self.skipTest("the direct x86-64 backend runs on x86-64 Linux only")
        with tempfile.TemporaryDirectory(prefix="htmlk-korean-example-") as directory:
            work = Path(directory)
            native = run_native(source, work)
            same(self, native, 0, expected, b"")
            if GCC:
                oracle = run_c(source, work)
                same(self, oracle, 0, expected, b"")
                self.assertEqual(
                    (native.returncode, native.stdout, native.stderr),
                    (oracle.returncode, oracle.stdout, oracle.stderr))


class TargetScopeTests(unittest.TestCase):
    """Non-Linux targets: bytes/text stay refused, ASCII limits stay as before."""

    def test_user_target_keeps_printable_ascii_and_refuses_newline_false(self):
        korean = "<program><main><print>가나다</print><halt/></main></program>"
        report = diagnostics.check(korean, target="user", file="u.html")
        self.assertFalse(report["ok"])
        self.assertIn("ASCII", report["diagnostics"][0]["message"])
        for target in ("linux", "kernel"):
            source = (korean if target == "linux"
                      else "<kernel><onboot><print>가나다</print><halt/></onboot></kernel>")
            with self.subTest(target=target):
                self.assertTrue(diagnostics.check(source, target=target,
                                                  file="u.html")["ok"])
        for body in ('<print newline="false">x</print><print value="1"/>',
                     '<print value="1" newline="false"/>'):
            source = f"<program><main>{body}<halt/></main></program>"
            with self.subTest(body=body):
                refusal(self, source, "user",
                        '<print newline="false"> is not supported on the Ring3 user target',
                        "HK211_TARGET")

    def test_kernel_and_user_refuse_bytes_text_literal_with_hk211_target(self):
        for target in ("kernel", "user"):
            body = ('<let name="s" type="bytes" length="8" text="hi"/>'
                    '<print value="s" length="2"/><halt/>')
            source = ("<kernel><onboot>" + body + "</onboot></kernel>" if target == "kernel"
                      else "<program><main>" + body + "</main></program>")
            with self.subTest(target=target):
                report = diagnostics.check(source, target=target, file="t.html")
                self.assertFalse(report["ok"])
                diagnostic = report["diagnostics"][0]
                self.assertEqual(diagnostic["code"], "HK211_TARGET")
                self.assertIn("bytes is only supported on the Linux target",
                              diagnostic["message"])
                with self.assertRaisesRegex(CompileError,
                                            "bytes is only supported on the Linux target"):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "bytes is only supported on the Linux target"):
                    lower(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            "bytes is only supported on the Linux target"):
                    if target == "kernel":
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_kernel_newline_false_compiles_in_c_and_native_object(self):
        source = ('<kernel><onboot><let name="x" type="i64" value="-7"/>'
                  '<print newline="false">n=</print><print value="x"/>'
                  '<print value="x" newline="false"/><print value="42" newline="false"/>'
                  '<halt/></onboot></kernel>')
        generated = compile_html(source, target="kernel")
        self.assertIn("htmlk_print_i64_raw", generated)
        self.assertIn("htmlk_print_i64((int64_t)(htmlk_v_x));", generated)
        image = native_x86.compile_kernel_source(source)
        self.assertGreater(len(image.text), 0)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_kernel_native_numeric_newline_false_matches_c_bytes(self):
        """Execute the N4 kernel object's numeric helpers under Unicorn.

        The numeric-only kernel program needs no .rodata relocation, so its
        emitted .text runs directly: OUT 0xE9 is QEMU debugcon (the same bytes
        the generated C kernel's outb writes) and OUT 0xF4 ends the boot with
        the QEMU exit status. This checks the newline=\"false\" helper bytes,
        not a BIOS/QEMU boot.
        """
        try:
            from unicorn import Uc, UC_ARCH_X86, UC_HOOK_INSN, UC_MODE_64
            from unicorn.x86_const import UC_X86_INS_OUT, UC_X86_REG_RSP
        except ImportError:  # pragma: no cover - environment dependent
            self.skipTest("unicorn is required to execute the kernel object")
        source = ('<kernel><onboot><let name="x" type="i64" value="-7"/>'
                  '<print value="x"/><print value="x" newline="false"/>'
                  '<print value="42" newline="false"/>'
                  '<print value="18446744073709551615" newline="false"/>'
                  '<print value="0"/><halt/></onboot></kernel>')
        image = native_x86.compile_kernel_source(source)
        self.assertEqual(image.relocations, ())
        entry = next(s.value for s in image.symbols if s.name == "kernel_main")
        base = 0x100000
        uc = Uc(UC_ARCH_X86, UC_MODE_64)
        uc.mem_map(base, (len(image.text) + 0xFFF) & ~0xFFF or 0x1000)
        uc.mem_write(base, image.text)
        stack = 0x300000
        uc.mem_map(stack, 0x20000)
        uc.reg_write(UC_X86_REG_RSP, stack + 0x18000)
        output = bytearray()
        exits: list[int] = []

        def on_out(uc, port, size, value, user):
            if port == 0xE9:
                output.append(value & 0xFF)
            elif port == 0xF4:
                exits.append(value & 0xFF)
                uc.emu_stop()

        uc.hook_add(UC_HOOK_INSN, on_out, None, 1, 0, UC_X86_INS_OUT)
        uc.emu_start(base + entry, 0, count=200000)
        self.assertEqual(bytes(output),
                         b"-7\n-742184467440737095516150\n")
        self.assertEqual(exits, [16])  # KERNEL_QEMU_SUCCESS


if __name__ == "__main__":
    unittest.main()
