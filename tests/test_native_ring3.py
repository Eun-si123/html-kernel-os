"""N3 Ring3 HKEX backend (Issue #118): structure, ABI and fail-closed contracts.

What this proves here (host only, no QEMU, no C toolchain required)
------------------------------------------------------------------
* ``compiler/native_x86.py`` builds a complete, self-consistent ``HKEX`` image
  for the checked ``user`` target: the exact M5-C1 header (magic, version,
  header size, zero flags/entry/reserved, code length, FNV-1a) computed here
  independently and compared with ``scripts/build_user_image.pack``.
* The code is **position independent**: every text report reaches its literal
  through ``LEA rdi,[rip+disp32]``, and the displacement resolves inside the
  image onto exactly that literal's bytes. No absolute user address is baked
  in, because the loader maps the page at ``0x400000000000`` at run time.
* The ``int 0x80`` register ABI is the kernel's, not an invention: probe ``0``
  with ``RDI=0x1234`` first, one report syscall (``2`` unsigned, ``4`` signed,
  ``3`` text with pointer+length) per ``<print>``, and exit ``1`` with the
  ``<halt code>`` last. A fault path is syscall ``99`` plus ``UD2``.
* Determinism, source provenance, budget refusals (4 KiB page and stack page),
  the 8-report/95-byte text contract, and refusals for the Linux and kernel
  targets all fail closed with a diagnostic instead of an approximation.

What this does NOT prove here
-----------------------------
Actual CPL3 execution. ``scripts/test_native_ring3.py`` boots each image in a
real BIOS QEMU at Ring 3 and shows the kernel's CPL3 report/exit events are
identical to the C/HKEX backend's. The one QEMU test at the end of this file
opt-ins to that evidence path when the host has QEMU, ``gcc`` and ``xorriso``;
elsewhere it skips and says why.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from compiler.ir import Target, lower
from compiler.language import CompileError
from compiler.native_x86 import (
    HKE_HEADER_BYTES, HKE_MAX_CODE_BYTES, HKE_MAX_IMAGE_BYTES, RING3_BACKEND_ID,
    RING3_REPORT_LIMIT, RING3_TEXT_MAX_BYTES, HkexImage, NativeBackendError,
    build, build_hkex, compile_user_program, compile_user_source, hkex_header,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
USER_EXAMPLES = EXAMPLES / "user-programs"
SCRIPTS = ROOT / "scripts"

# The user ABI ids the kernel's dispatcher accepts in the guarded M5 shell.
SYS_PROBE, SYS_EXIT, SYS_REPORT_U64, SYS_REPORT_TEXT, SYS_REPORT_I64, SYS_ABORT = (
    0, 1, 2, 3, 4, 99)


def user_sources() -> list[Path]:
    return sorted(USER_EXAMPLES.glob("*.html"))


def reports_of(source: str) -> list[tuple[int, bytes | None]]:
    """The ABI report calls the checked source must make, in order.

    Derived from the same typed IR the backend consumes, so the expectation is
    not a copy of the emitter's internals.
    """
    program = lower(source, target="user")
    calls: list[tuple[int, bytes | None]] = []
    for node in program.statements():
        kind = type(node).__name__
        if kind == "PrintTextIR":
            calls.append((SYS_REPORT_TEXT, node.payload))
        elif kind == "PrintValueIR":
            calls.append((SYS_REPORT_I64 if node.signed_output
                          else SYS_REPORT_U64, None))
    return calls


def parse_header(image: bytes) -> dict:
    assert len(image) >= HKE_HEADER_BYTES
    magic, version, header_size, flags = struct.unpack("<4sBBH", image[:8])
    entry, length, checksum = struct.unpack("<III", image[8:20])
    return {"magic": magic, "version": version, "header_size": header_size,
            "flags": flags, "entry": entry, "length": length,
            "checksum": checksum, "reserved": image[20:32],
            "code": image[HKE_HEADER_BYTES:]}


def fnv1a(data: bytes) -> int:
    digest = 2166136261
    for byte in data:
        digest = ((digest ^ byte) * 16777619) & 0xffffffff
    return digest


def rip_relative_data_targets(code: bytes) -> list[tuple[int, int]]:
    """Resolve every ``48 8D 3D rel32`` (LEA rdi,[rip+disp32]) in emitted code."""
    found = []
    index = 0
    while True:
        index = code.find(b"\x48\x8d\x3d", index)
        if index < 0:
            return found
        displacement = struct.unpack("<i", code[index + 3:index + 7])[0]
        found.append((index, index + 7 + displacement))
        index += 7


class HkexContainerTests(unittest.TestCase):
    def test_header_matches_the_c1_packer_byte_for_byte(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        try:
            from build_user_image import fnv1a as c_fnv1a, pack
        finally:
            sys.path.pop(0)
        for path in user_sources():
            image = compile_user_source(path.read_text(encoding="utf-8"))
            self.assertEqual(image.image, pack(image.code), path.name)
            header = parse_header(image.image)
            self.assertEqual(header["magic"], b"HKEX")
            self.assertEqual(header["version"], 1)
            self.assertEqual(header["header_size"], HKE_HEADER_BYTES)
            self.assertEqual(header["flags"], 0)
            self.assertEqual(header["entry"], 0)
            self.assertEqual(header["reserved"], bytes(12))
            self.assertEqual(header["length"], len(header["code"]))
            self.assertEqual(header["checksum"], c_fnv1a(header["code"]))
            self.assertEqual(image.code_length, len(header["code"]))
            self.assertEqual(image.code_offset, HKE_HEADER_BYTES)
            self.assertEqual(image.backend, RING3_BACKEND_ID)
            self.assertEqual(image.target, "user")
            self.assertLessEqual(len(image.image), HKE_MAX_IMAGE_BYTES)
            self.assertLessEqual(image.code_length, HKE_MAX_CODE_BYTES)

    def test_header_helper_refuses_an_empty_or_oversized_code_page(self) -> None:
        for length in (0, HKE_MAX_CODE_BYTES + 1):
            with self.assertRaisesRegex(NativeBackendError, "outside|page"):
                hkex_header(b"\x90" * length)

    def test_write_produces_a_non_executable_image_file(self) -> None:
        image = compile_user_source(
            (USER_EXAMPLES / "html-hello.html").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temporary:
            out = image.write(Path(temporary) / "nested" / "app.hke")
            self.assertEqual(out.read_bytes(), image.image)
            self.assertFalse(os.access(out, os.X_OK), "an HKEX image is data")

    def test_attestation_of_source_digest_and_rebuild_determinism(self) -> None:
        path = USER_EXAMPLES / "html-multireport.html"
        source = path.read_text(encoding="utf-8")
        first = compile_user_source(source)
        second = compile_user_source(source)
        self.assertEqual(first.image, second.image)
        self.assertEqual(first.source_sha256,
                         hashlib.sha256(source.encode("utf-8")).hexdigest())
        changed = compile_user_source(source.replace("tick", "tock"))
        self.assertNotEqual(changed.image, first.image)
        self.assertNotEqual(changed.source_sha256, first.source_sha256)

    def test_every_user_example_fits_the_single_code_page(self) -> None:
        sizes = {}
        for path in user_sources():
            image = compile_user_source(path.read_text(encoding="utf-8"))
            sizes[path.name] = image.code_length
            self.assertGreater(image.code_length, 0)
            self.assertLessEqual(image.code_length, HKE_MAX_CODE_BYTES)
            self.assertLessEqual(len(image.image), HKE_MAX_IMAGE_BYTES)
        self.assertGreaterEqual(len(sizes), 6)


class PositionIndependenceTests(unittest.TestCase):
    def test_every_text_report_is_reached_through_rip_relative_lea(self) -> None:
        for path in user_sources():
            source = path.read_text(encoding="utf-8")
            image = compile_user_source(source)
            expected = [payload for kind, payload in reports_of(source)
                        if kind == SYS_REPORT_TEXT]
            code_before_data = image.code[:image.code_length - len(image.data)]
            targets = rip_relative_data_targets(code_before_data)
            self.assertEqual(len(targets), len(expected), path.name)
            for (site, target), payload in zip(targets, expected):
                self.assertTrue(0 <= target < image.code_length, path.name)
                self.assertEqual(image.code[target:target + len(payload)],
                                 payload, path.name)
                # The pointer must be inside the page the loader maps, never an
                # absolute low address produced by a relocatable object.
                self.assertLess(target, image.code_length)

    def test_no_absolute_user_address_is_baked_into_the_image(self) -> None:
        for path in user_sources():
            image = compile_user_source(path.read_text(encoding="utf-8"))
            self.assertNotIn((0x0000400000000000).to_bytes(8, "little"),
                             image.image, path.name)
            self.assertNotIn((0x400000000000).to_bytes(8, "little"),
                             image.image, path.name)


class SyscallAbiTests(unittest.TestCase):
    def test_probe_report_and_exit_frame_the_program(self) -> None:
        for path in user_sources():
            source = path.read_text(encoding="utf-8")
            image = compile_user_source(source)
            reports = reports_of(source)
            code = image.code[:image.code_length - len(image.data)]
            # probe + one report per <print> + exit, plus one abort body per
            # emitted fault helper (always at least the stack-probe abort).
            self.assertGreaterEqual(code.count(b"\xcd\x80"),
                                    1 + len(reports) + 1, path.name)
            probe = (b"\xb8" + (SYS_PROBE).to_bytes(4, "little") +
                     b"\xbf" + (0x1234).to_bytes(4, "little") + b"\xcd\x80")
            self.assertIn(probe, code, path.name)
            code_byte = 0
            for node_text in source.splitlines():
                if "<halt" in node_text and "code=" in node_text:
                    code_byte = int(node_text.split('code="')[1].split('"')[0])
            exit_call = (b"\xb8" + SYS_EXIT.to_bytes(4, "little") +
                         b"\xbf" + code_byte.to_bytes(4, "little") +
                         b"\xcd\x80\x0f\x0b")
            self.assertIn(exit_call, code, path.name)

    def test_no_linux_syscall_instruction_in_a_ring3_image(self) -> None:
        for path in user_sources():
            image = compile_user_source(path.read_text(encoding="utf-8"))
            self.assertNotIn(b"\x0f\x05", image.image, path.name)

    @unittest.skipUnless(
        __import__("shutil").which("objdump"), "objdump is not installed")
    def test_disassembly_shows_the_kernel_ids_in_order(self) -> None:
        objdump = __import__("shutil").which("objdump")
        for path in user_sources():
            source = path.read_text(encoding="utf-8")
            image = compile_user_source(source)
            code_length = image.code_length - len(image.data)
            with tempfile.TemporaryDirectory() as temporary:
                raw = Path(temporary) / "code.bin"
                raw.write_bytes(image.code[:code_length])
                output = subprocess.run(
                    [objdump, "-D", "-b", "binary", "-m", "i386:x86-64",
                     str(raw)], capture_output=True, text=True, check=True,
                    timeout=30).stdout
            self.assertNotIn("(bad)", output, path.name)
            instructions = []
            for line in output.splitlines():
                parts = line.split("\t")
                if len(parts) >= 3 and parts[0].strip().endswith(":"):
                    instructions.append(parts[2].strip())
            ids = []
            for index, instruction in enumerate(instructions):
                if instruction.startswith("int    $0x80"):
                    window = instructions[max(0, index - 6):index]
                    load = [text for text in window
                            if text.startswith("mov    $") and
                            text.endswith(",%eax")]
                    self.assertTrue(load, (path.name, window))
                    ids.append(int(load[-1].split("$")[1].split(",")[0], 16))
            expected = [SYS_PROBE] + [kind for kind, _ in reports_of(source)] + \
                       [SYS_EXIT]
            self.assertEqual(ids[:len(expected)], expected, path.name)
            self.assertTrue(all(ident == SYS_ABORT for ident in ids[len(expected):]),
                            (path.name, ids))


class FaultAbiTests(unittest.TestCase):
    def test_zero_divisor_and_bounds_share_the_abort_syscall(self) -> None:
        faulting = (
            '<program><main><let name="z" type="u64" value="0"/>'
            '<let name="a" type="u64" value="10"/>'
            '<print value="9"/><print value="a / z"/><halt/></main></program>',
            '<program><main><array name="v" type="u64" length="4"/>'
            '<let name="i" type="u64" value="9"/>'
            '<print value="9"/><print value="v[i]"/><halt/></main></program>',
        )
        for source in faulting:
            image = compile_user_source(source)
            abort = (b"\xb8" + SYS_ABORT.to_bytes(4, "little") +
                     b"\xbf" + (0).to_bytes(4, "little") + b"\xcd\x80\x0f\x0b")
            self.assertIn(abort, image.code)
            # The Linux fault exits (65/66 via exit_group) must not leak in.
            self.assertNotIn(b"\xb8" + (231).to_bytes(4, "little"), image.code)

    def test_literal_faults_are_refused_by_the_front_end(self) -> None:
        for body in ('<print value="9"/><print value="10 / 0"/><halt/>',
                     '<print value="9"/><print value="10 % 0"/><halt/>'):
            with self.assertRaises(CompileError):
                compile_user_source(f"<program><main>{body}</main></program>")


class BudgetAndFailClosedTests(unittest.TestCase):
    def test_code_page_overflow_is_refused_with_the_limit_named(self) -> None:
        body = ('<let name="x" type="u64" value="1"/>' +
                '<set name="x" value="x * 3 + 7"/>' * 90 +
                '<print value="x"/><halt/>')
        with self.assertRaisesRegex(NativeBackendError, "4064"):
            compile_user_source(f"<program><main>{body}</main></program>")

    def test_stack_page_overflow_is_refused_with_the_limit_named(self) -> None:
        arrays = ''.join(f'<array name="a{i}" type="u64" length="64"/>'
                         for i in range(16))
        with self.assertRaisesRegex(NativeBackendError, "stack"):
            compile_user_source(
                f'<program><main>{arrays}<print value="1"/><halt/></main></program>')

    def test_stack_budget_counts_every_struct_element_and_parameter_copy(self) -> None:
        fields = ''.join(f'<field name="x{i}" type="u64"/>' for i in range(8))
        source = (
            f'<program><struct name="Row">{fields}</struct>'
            '<function name="last" params="row:Row" returns="u64">'
            '<return value="row.x7"/></function>'
            '<main><array name="rows" type="Row" length="50"/>{extra}'
            '<let name="q" type="Row"/><set name="q.x7" value="rows[0].x7"/>'
            '<print value="last(q)"/><halt/></main></program>')
        # 50 rows + the local + the parameter copy at 64 bytes each fill
        # exactly 4096 - 768 bytes. Even one extra scalar exceeds the budget.
        self.assertLessEqual(len(compile_user_source(source.format(extra="")).image),
                             HKE_MAX_IMAGE_BYTES)
        with self.assertRaisesRegex(NativeBackendError, "stack"):
            compile_user_source(source.format(extra='<let name="s" value="0"/>'))

    def test_reports_stream_with_no_fixed_count(self) -> None:
        # Owner decision 2026-12-31: the kernel bounds a Ring3 run with the
        # mandatory x2APIC CPU-time limit, not a report count.
        self.assertIsNone(RING3_REPORT_LIMIT)
        prints = '<print value="1"/>' * 40
        image = compile_user_source(f'<program><main>{prints}<halt/></main></program>')
        self.assertLessEqual(len(image.image), HKE_MAX_IMAGE_BYTES)

    def test_over_long_or_unprintable_text_is_refused(self) -> None:
        too_long = "A" * RING3_TEXT_MAX_BYTES
        for text in (too_long, "bell\u0007"):
            with self.assertRaises(CompileError):
                compile_user_source(f"<program><main><print>{text}</print>"
                                    f"<halt/></main></program>")

    def test_halt_code_outside_a_byte_is_refused(self) -> None:
        for code in ("256", "-1"):
            with self.assertRaises(CompileError):
                compile_user_source(
                    '<program><main><print value="1"/>'
                    f'<halt code="{code}"/></main></program>')

    def test_user_program_contract_still_needs_a_final_print_then_halt(self) -> None:
        for body in ('<let name="x" type="u64" value="1"/><halt/>',
                     '<print value="1"/>'):
            with self.assertRaises(CompileError):
                compile_user_source(f"<program><main>{body}</main></program>")

    def test_a_kernel_only_root_without_halt_is_refused(self) -> None:
        # The shared grammar lets a beginner kernel source also be a user app
        # (that is a feature, exercised by the QEMU corpus). What must fail is
        # a source that never reaches the user target's final report + halt.
        with self.assertRaises(CompileError):
            compile_user_source('<kernel><onboot><print value="1"/>'
                                '</onboot></kernel>')

    def test_each_packager_refuses_the_other_targets(self) -> None:
        user_ir = lower((USER_EXAMPLES / "html-hello.html").read_text(
            encoding="utf-8"), target="user")
        linux_ir = lower((EXAMPLES / "kernel.html").read_text(
            encoding="utf-8"), target="linux")
        self.assertIs(user_ir.target, Target.RING3)
        self.assertIs(linux_ir.target, Target.LINUX)
        with self.assertRaisesRegex(NativeBackendError, "build_hkex|Linux ELF"):
            build(user_ir)
        with self.assertRaisesRegex(NativeBackendError, "user|Ring3"):
            build_hkex(linux_ir)

    def test_compile_user_program_is_pure_and_idempotent(self) -> None:
        user_ir = lower((USER_EXAMPLES / "html-message.html").read_text(
            encoding="utf-8"), target="user")
        first: HkexImage = compile_user_program(user_ir)
        second: HkexImage = compile_user_program(user_ir)
        self.assertEqual(first.image, second.image)
        self.assertEqual(first, second)


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "compiler/native_x86.py"),
                               *arguments], capture_output=True, text=True,
                              timeout=60)

    def test_cli_writes_a_ring3_hkex_image(self) -> None:
        source = USER_EXAMPLES / "html-hello.html"
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "hello.hke"
            result = self.run_cli(str(source), "--target", "user", "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Ring3 HKEX", result.stdout)
            image = compile_user_source(source.read_text(encoding="utf-8"))
            self.assertEqual(out.read_bytes(), image.image)

    def test_cli_kernel_target_emits_a_relocatable_object(self) -> None:
        # N4: the kernel target has its own packager, so the CLI produces an
        # ELF64 ET_REL object instead of refusing it.
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "kernel.o"
            result = self.run_cli(str(EXAMPLES / "kernel.html"),
                                  "--target", "kernel", "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("relocatable object", result.stdout)
            self.assertEqual(out.read_bytes()[:4], b"\x7fELF")
            self.assertIn(b"kernel_main", out.read_bytes())

    def test_cli_refuses_a_source_that_is_not_a_user_program(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "no-halt.html"
            source.write_text('<kernel><onboot><print value="1"/>'
                              '</onboot></kernel>', encoding="utf-8")
            out = Path(temporary) / "app.hke"
            result = self.run_cli(str(source), "--target", "user", "--out", str(out))
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertFalse(out.exists())


def _qemu_available() -> tuple[bool, str]:
    import shutil
    missing = [tool for tool in ("qemu-system-x86_64", "gcc", "xorriso")
               if shutil.which(tool) is None]
    return (not missing, "missing " + ", ".join(missing) if missing else "")


class Ring3CpuExecutionTests(unittest.TestCase):
    """Opt-in real CPL3 evidence; skips where the host has no QEMU toolchain."""

    def test_native_hkex_runs_at_cpl3_and_matches_the_c_backend(self) -> None:
        available, reason = _qemu_available()
        if not available:
            self.skipTest(f"real Ring3 execution needs QEMU, gcc and xorriso ({reason})")
        sys.path.insert(0, str(SCRIPTS))
        try:
            from test_m5_interactive_run import HTML, build, exercise
            from test_boot import ROOT as root
        finally:
            sys.path.pop(0)
        source = USER_EXAMPLES / "html-multireport.html"
        with tempfile.TemporaryDirectory(prefix="htmlk-n3-unit-") as temporary:
            workspace = Path(temporary)
            cache = Path(os.environ.get("HTMLK_CACHE_DIR",
                                        str(root / "build/.cache")))
            app = workspace / "app.hke"
            image = compile_user_source(source.read_text(encoding="utf-8"))
            app.write_bytes(image.image)
            iso = workspace / "native.iso"
            build(root / "examples/kernel.html", iso, workspace, cache,
                  extra=["--user-app-image", str(app),
                         "--user-app-html-proof", str(source),
                         "--user-app-native-proof", "--user-fault-recover",
                         "--user-timeout"])
            trace, _ = exercise(iso, [
                (b"run /apps/hello.hke\r", b"M5_RUN_DONE\n"),
                (b"exit\r", b"M5_CONSOLE_EXIT\n" + HTML),
            ], HTML, cpu="qemu64,+x2apic")
            self.assertEqual(trace.count(b"M5_F2_USER_TEXT=tick\n"), 2, trace)
            self.assertIn(b"M5_C_USER_VALUE=2026\n", trace)
            self.assertIn(b"M5_C_RING3_EXIT_OK\n", trace)
            self.assertIn(b"M5_C_USER_FRAMES_RECLAIMED\n", trace)
            self.assertIn(b"M5_C_RING3_STACK_OK\n", trace)
            self.assertNotIn(b"M5_E_", trace)


if __name__ == "__main__":
    unittest.main()
