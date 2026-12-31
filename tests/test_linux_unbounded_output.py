"""Linux target: the static output-byte cap is lifted; Kernel and Ring3 keep it.

The Linux target already lifted the 64-iteration loop cap and the 20,000-step
budget. It now also lifts MAX_OUTPUT_BYTES (16384): a Linux program writes to
stdout and may print inside loops or an unbounded <while>. The generated C and
the direct x86-64 backend (N2) must agree byte for byte, and the kernel and
Ring3 targets must keep refusing output estimated above 16384 bytes.

`scripts/htmlk.py run` keeps its own 16 KiB result cap as harness protection;
when it triggers, the error tells the user to build the binary and run it
directly. GCC-dependent differential cases skip honestly when no host gcc
exists; direct N2 execution runs on any x86-64 Linux host.
"""
from __future__ import annotations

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

from compiler.htmlk import compile_html  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.language import (  # noqa: E402
    CompileError, MAX_OUTPUT_BYTES, parse,
)
from compiler.native_x86 import compile_source  # noqa: E402

EXAMPLES = ROOT / "examples"
GCC = shutil.which("gcc")
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
PRIMES_LIST = EXAMPLES / "primes-list.html"
CLI = ROOT / "scripts" / "htmlk.py"

# 64 prints of 300 ASCII bytes plus one newline each = 19264 bytes > 16384.
OVER_CAP_TEXT = "A" * 300
OVER_CAP_LOOP = (
    '<repeat times="64"><print>' + OVER_CAP_TEXT + "</print></repeat>"
)


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def kernel_program(body: str) -> str:
    return f'<kernel arch="x86_64"><onboot>{body}</onboot></kernel>'


def count_to_body() -> str:
    return ('<input name="n" type="u64"/>'
            '<let name="i" type="u64" value="0"/>'
            '<while test="i &lt; n">'
            '<print value="i"/>'
            '<set name="i" value="i + 1"/>'
            '</while><halt/>')


def reference_primes(n: int) -> bytes:
    sieve = bytearray(b"\x01") * max(n, 0)
    if n > 0:
        sieve[0] = 0
    if n > 1:
        sieve[1] = 0
    for p in range(2, int(max(n - 1, 0) ** 0.5) + 1):
        if sieve[p]:
            sieve[p * p:n:p] = bytes(len(sieve[p * p:n:p]))
    return b"".join(f"{i}\n".encode() for i in range(2, max(n, 0)) if sieve[i])


def run_native(source: str, work: Path, argv: tuple[str, ...] = (),
               stdin: bytes = b"") -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary), *argv], input=stdin, capture_output=True,
                          timeout=60, check=False)


def run_c(source: str, work: Path, argv: tuple[str, ...] = (),
          stdin: bytes = b"") -> subprocess.CompletedProcess:
    c_path = work / "program.c"
    c_path.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / "cprogram"
    built = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
         str(c_path), "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False)
    if built.returncode:
        raise AssertionError("gcc rejected the generated C:\n" + built.stderr)
    return subprocess.run([str(binary), *argv], input=stdin, capture_output=True,
                          timeout=60, check=False)


class PrimesListExampleTests(unittest.TestCase):
    """examples/primes-list.html: N from argv[1], every prime below N printed."""

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_direct_backend_lists_every_prime_below_n(self):
        source = PRIMES_LIST.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-primes-list-") as directory:
            work = Path(directory)
            for n, lines in ((1000, 168), (100000, 9592)):
                with self.subTest(n=n):
                    observed = run_native(source, work, (str(n),))
                    self.assertEqual((observed.returncode, observed.stderr), (0, b""))
                    self.assertEqual(observed.stdout.count(b"\n"), lines)
                    self.assertEqual(observed.stdout, reference_primes(n))

    @unittest.skipUnless(GCC and HOST,
                         "needs host gcc and x86-64 Linux execution")
    def test_generated_c_and_direct_backend_are_byte_identical(self):
        source = PRIMES_LIST.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="htmlk-primes-list-c-") as directory:
            work = Path(directory)
            for n in (10, 1000, 100000):
                with self.subTest(n=n):
                    native = run_native(source, work, (str(n),))
                    oracle = run_c(source, work, (str(n),))
                    self.assertEqual(
                        (native.returncode, native.stdout, native.stderr),
                        (oracle.returncode, oracle.stdout, oracle.stderr))
                    self.assertEqual((native.returncode, native.stderr), (0, b""))
                    self.assertEqual(native.stdout, reference_primes(n))
                    if n == 100000:
                        self.assertEqual(native.stdout.count(b"\n"), 9592)


class LinuxUnboundedOutputTests(unittest.TestCase):
    """Linux compiles and runs output above 16384 bytes; Kernel/Ring3 refuse."""

    def test_linux_lifts_the_static_output_cap(self):
        sources = (
            program('<let name="n" value="0"/>' + OVER_CAP_LOOP + "<halt/>"),
            program('<let name="i" type="u64" value="0"/>'
                    '<while test="i &lt; 5000">'
                    '<print value="i"/><set name="i" value="i + 1"/>'
                    '</while><halt/>'),
            program(count_to_body().replace("<halt/>", "")),
        )
        for source in sources:
            with self.subTest(source=source[:60]):
                self.assertIn("int main(void)",
                              compile_html(source, target="linux"))
                self.assertIsNone(lower(source, target="linux").budget.max_output_bytes)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_unbounded_while_prints_zero_to_n_minus_1_on_linux(self):
        source = program(count_to_body())
        with tempfile.TemporaryDirectory(prefix="htmlk-count-native-") as directory:
            observed = run_native(source, Path(directory), (), b"5000\n")
        expected = b"".join(f"{i}\n".encode() for i in range(5000))
        self.assertEqual((observed.returncode, observed.stderr), (0, b""))
        self.assertGreater(len(observed.stdout), MAX_OUTPUT_BYTES)
        self.assertEqual(observed.stdout, expected)

    @unittest.skipUnless(GCC and HOST,
                         "needs host gcc and x86-64 Linux execution")
    def test_generated_c_and_direct_backend_agree_above_16kib(self):
        source = program(count_to_body())
        with tempfile.TemporaryDirectory(prefix="htmlk-count-c-") as directory:
            work = Path(directory)
            native = run_native(source, work, (), b"5000\n")
            oracle = run_c(source, work, (), b"5000\n")
        self.assertGreater(len(native.stdout), MAX_OUTPUT_BYTES)
        self.assertEqual(
            (native.returncode, native.stdout, native.stderr),
            (oracle.returncode, oracle.stdout, oracle.stderr))

    def test_kernel_and_browser_still_reject_output_over_16384_bytes(self):
        # Owner decision 2026-12-31: timed Ring3 output is bounded by the real
        # x2APIC CPU-time limit; ring0 Kernel and the untimed browser guest
        # keep the static 16384-byte estimate.
        from compiler.numeric_types import check_untimed_user
        over = ("<print>" + "A" * 4096 + "</print>") * 4 + "<halt/>"
        with self.assertRaisesRegex(CompileError, "estimated output exceeds 16384 bytes"):
            compile_html(kernel_program(over), target="kernel")
        with self.assertRaisesRegex(CompileError, "estimated output exceeds"):
            parse(kernel_program(over), target="kernel")
        user_over = ("<print>" + "A" * 95 + "</print>") * 200
        user_source = program('<repeat times="2">' + user_over + '</repeat><print>end</print><halt/>')
        compile_html(user_source, target="user")
        parse(user_source, target="user")
        # In the browser the 8-report budget is reached before 16384 bytes.
        with self.assertRaisesRegex(CompileError, "8 syscall reports"):
            check_untimed_user(program(user_over + '<print>end</print><halt/>'))

    def test_kernel_exact_boundary_is_still_accepted(self):
        exact = ("<print>" + "A" * 4095 + "</print>") * 4 + "<halt/>"
        source = kernel_program(exact)
        self.assertEqual(parse(source, target="kernel").root_form, "kernel")
        self.assertIn("kernel_main", compile_html(source, target="kernel"))
        with self.assertRaisesRegex(CompileError, "estimated output exceeds"):
            compile_html(kernel_program(("<print>" + "A" * 4095 + "</print>") * 4
                                        + "<print>B</print><halt/>"), target="kernel")
        self.assertIn("int main", compile_html(program(exact), target="linux"))

    def test_linux_per_print_text_limit_is_one_mib(self):
        # Kernel/Ring3 keep 4096 bytes; Linux allows 1 MiB (owner decision 2026-12-31).
        compile_html(program("<print>" + "A" * 4097 + "</print><halt/>"), target="linux")
        source = program("<print>" + "A" * 1048577 + "</print><halt/>")
        with self.assertRaisesRegex(CompileError, "1\\.\\.1048576 UTF-8 bytes"):
            compile_html(source, target="linux")
        with self.assertRaisesRegex(CompileError, "1\\.\\.4096 UTF-8 bytes"):
            compile_html(kernel_program("<print>" + "A" * 4097 + "</print><halt/>"),
                         target="kernel")


class CliRunOutputCapTests(unittest.TestCase):
    """`htmlk.py run` keeps its 16 KiB cap and points at build + direct run."""

    def write_source(self, work: Path) -> Path:
        source = work / "loud.html"
        source.write_text(program(OVER_CAP_LOOP + "<halt/>"), encoding="utf-8")
        return source

    def invoke(self, source: Path, *extra: str) -> subprocess.CompletedProcess:
        command = [sys.executable, str(CLI), "run", *extra, str(source)]
        return subprocess.run(command, capture_output=True, timeout=120, check=False)

    def check_guidance(self, observed: subprocess.CompletedProcess) -> None:
        self.assertEqual(observed.returncode, 1)
        self.assertEqual(observed.stdout, b"")
        text = observed.stderr.decode("utf-8", errors="replace")
        self.assertIn("16 KiB", text)
        self.assertIn("scripts/htmlk.py build", text)
        self.assertIn("directly", text)

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_native_run_over_cap_guides_build_and_direct_execution(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-run-cap-native-") as directory:
            source = self.write_source(Path(directory))
            self.check_guidance(self.invoke(source, "--native"))
            report = self.invoke(source, "--native", "--json")
            self.assertEqual(report.returncode, 1)
            text = report.stdout.decode("utf-8")
            self.assertIn("16 KiB", text)
            self.assertIn("htmlk.py build", text)

    @unittest.skipUnless(GCC and HOST,
                         "needs host gcc and x86-64 Linux execution")
    def test_generated_c_run_over_cap_guides_build_and_direct_execution(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-run-cap-c-") as directory:
            source = self.write_source(Path(directory))
            self.check_guidance(self.invoke(source))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_run_still_succeeds_under_the_cap(self):
        source = program('<print value="41"/><halt/>')
        with tempfile.TemporaryDirectory(prefix="htmlk-run-small-") as directory:
            path = Path(directory) / "small.html"
            path.write_text(source, encoding="utf-8")
            observed = self.invoke(path, "--native")
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, b"41\n", b""))


if __name__ == "__main__":
    unittest.main()
