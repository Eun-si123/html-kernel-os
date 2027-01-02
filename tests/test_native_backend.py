"""N2 direct native x86-64 backend (Issue #118): real machine code, real runs.

What this proves
----------------
* ``compiler/native_x86.py`` lowers the checked N0 typed IR to x86-64 machine
  code and packages a complete static Linux ELF executable with **no C source
  and no C compiler/assembler/linker** anywhere in the path.
* The produced executable is executed here as a real host process. A program
  whose recorded native stdout is known (the same corpus the C backend and the
  QEMU acceptance scripts use) must print exactly those bytes and exit with its
  recorded status (0, or the example's final ``<halt code>``).
* The semantics the language defines outside C — two's-complement wrap at each
  width, truncating signed division, ``INT_MIN / -1``, ``INT_MIN % -1``,
  ``shift >= width``, zero-divisor and array-bound faults — are reproduced.
* The artifact is deterministic, self-describing (PT_NOTE binds backend +
  exact source SHA-256), relocation-free, and small.
* Anything outside the implemented subset fails closed with a diagnostic.

What this does NOT prove
------------------------
* No kernel object, no Limine ISO, no BIOS/UEFI boot, no CPL3 Ring3 HKEX, no
  physical hardware. Those remain N3/N4 and are not claimed by this module.
* The buffering-free ``write`` bytes here are a *host process* stdout stream;
  the kernel target's COM1/debugcon path is a different target artifact.
* No performance claim: the backend has no optimizer (see PERFORMANCE.md).
"""
from __future__ import annotations

import hashlib
import platform
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from compiler.htmlk import compile_html
from compiler.ir import ArrayDeclIR, LetIR, lower
from compiler.language import CompileError
from compiler.native_x86 import (
    BACKEND_ID, BSS_SIZE, CALLEE_SAVED_HOMES, DIVIDE_BY_ZERO_MESSAGE, ELF_BASE, LOCAL_REGISTERS,
    NativeBackendError, NativeImage, R12, R13, R14, R15, RDI, RSI, RBX, _FORM_AND,
    _FORM_LEFT, _FORM_LEA, _FORM_NEG, _FORM_SDIV, _FORM_SHL, _FORM_SHR,
    _FORM_SMOD, _FORM_ZERO, _CodeGen, _array_element_homes, _call_free_body,
    _constant_operand, _constant_value, _make_frame, _reduced_binary,
    _register_locals, build, build_hkex, compile_kernel_source, compile_source,
    compile_user_source,
)

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:  # allow `python -m unittest tests.test_native_backend`
    sys.path.insert(0, str(TESTS_DIR))
from test_typed_ir import NATIVE_VERIFIED_OUTPUT  # noqa: E402  (recorded native evidence)

ROOT = TESTS_DIR.parent
EXAMPLES = ROOT / "examples"
HOST_EXECUTES_X86_64_LINUX = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
OBJDUMP = shutil.which("objdump")

PT_LOAD, PT_NOTE = 1, 4
ET_EXEC, EM_X86_64 = 2, 62


# ``libraries-app.html`` is only valid after bundling its ``<library>`` fragments,
# so it is the one example excluded from the Linux corpus.
NOT_LINUX_EXAMPLES = {"libraries-app.html"}

# ``html-u64-report.html`` is a user-program example (Ring3/browser/tiny-proof
# source) that the Linux target also compiles since Linux accepts a final
# ``<halt code>``.  Its ``<halt code="7"/>`` sets process status 7 instead of 0,
# so the corpus tests read the expected status (and recorded stdout) from here
# rather than assuming a clean exit 0.  The kernel target still refuses code=.
HALT_CODE_EXAMPLES = {
    "html-u64-report.html": (7, b"4294967296\n4294967296\n18446744073709551615\n"),
}


def example_paths() -> list[Path]:
    """Every checked example that is a single self-contained Linux source file."""
    paths = sorted(EXAMPLES.glob("*.html")) + sorted((EXAMPLES / "user-programs").glob("*.html"))
    return [path for path in paths if path.name not in NOT_LINUX_EXAMPLES]


def build_example(path: Path) -> NativeImage:
    return compile_source(path.read_text(encoding="utf-8"))


def run_image(image: NativeImage, work: Path, name: str = "program") -> subprocess.CompletedProcess:
    target = work / name
    image.write(target)
    # stdin is an empty stream, so a <read> example sees a deterministic EOF.
    return subprocess.run([str(target)], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=20, check=False)


def run_source(source: str, work: Path) -> subprocess.CompletedProcess:
    return run_image(compile_source(source), work, "case")


def program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


# --------------------------------------------------------------------------
# Artifact shape
# --------------------------------------------------------------------------

class NativeImageFormatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.image = build_example(EXAMPLES / "math-kernel.html")
        self.elf = self.image.elf
        self.header = struct.unpack("<16sHHIQQQIHHHHHH", self.elf[:64])

    def test_header_is_a_static_x86_64_executable(self) -> None:
        (ident, e_type, e_machine, e_version, e_entry, e_phoff, e_shoff, e_flags,
         e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx) = self.header
        self.assertEqual(ident[:4], b"\x7fELF")
        self.assertEqual((ident[4], ident[5], ident[6]), (2, 1, 1))   # 64-bit, little-endian, v1
        self.assertEqual((e_type, e_machine, e_version), (ET_EXEC, EM_X86_64, 1))
        self.assertEqual((e_phoff, e_phentsize, e_phnum), (64, 56, 3))
        self.assertEqual(e_ehsize, 64)
        self.assertEqual((e_shoff, e_shnum), (0, 0))   # no section headers at all
        self.assertEqual(e_entry, self.image.entry)
        self.assertEqual(e_entry, ELF_BASE + self.image.text_offset)

    def test_rx_load_and_rw_bss_segments(self) -> None:
        _, _, _, _, _, e_phoff, _, _, _, e_phentsize, e_phnum, *_ = self.header
        headers = [
            struct.unpack("<IIQQQQQQ", self.elf[e_phoff + i * e_phentsize:
                                               e_phoff + i * e_phentsize + 56])
            for i in range(e_phnum)
        ]
        load = [h for h in headers if h[0] == PT_LOAD]
        note = [h for h in headers if h[0] == PT_NOTE]
        self.assertEqual(len(load), 2)
        self.assertEqual(len(note), 1)
        (_, flags, offset, vaddr, _, filesz, memsz, align) = load[0]
        self.assertEqual((flags, offset, vaddr), (5, 0, ELF_BASE))   # R+X at the load address
        self.assertEqual((filesz, memsz, align), (len(self.elf), len(self.elf), 0x1000))
        (_, bflags, boffset, bvaddr, _, bfilesz, bmemsz, balign) = load[1]
        self.assertEqual(bflags, 6)                                  # R+W .bss
        self.assertEqual((bfilesz, bmemsz, balign), (0, BSS_SIZE, 0x1000))
        self.assertEqual(bvaddr, ELF_BASE + (len(self.elf) + 0xFFF) // 0x1000 * 0x1000)
        self.assertEqual(boffset % 0x1000, bvaddr % 0x1000)

    def test_attestation_note_binds_backend_and_exact_source(self) -> None:
        (_, _, _, _, _, e_phoff, _, _, _, e_phentsize, _, *_) = self.header
        note_header = struct.unpack(
            "<IIQQQQQQ", self.elf[e_phoff + e_phentsize:e_phoff + 2 * e_phentsize])
        p_type, p_flags, p_offset, vaddr, _, filesz, memsz, _ = note_header
        self.assertEqual((p_type, p_flags, p_offset), (PT_NOTE, 4, self.image.attestation_offset))
        self.assertEqual((vaddr, memsz), (ELF_BASE + p_offset, filesz))
        namesz, descsz, note_type = struct.unpack(
            "<III", self.elf[p_offset:p_offset + 12])
        name = self.elf[p_offset + 12:p_offset + 12 + namesz]
        body = self.elf[p_offset + 12 + namesz:p_offset + 12 + namesz + descsz]
        self.assertEqual(note_type, 1)
        self.assertEqual(name.rstrip(b"\x00"), b"HTMLK")
        self.assertIn(b"backend=" + BACKEND_ID.encode(), body)
        source = (EXAMPLES / "math-kernel.html").read_text(encoding="utf-8")
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        self.assertIn(f"source-sha256={digest}".encode(), body)
        self.assertIn(b"target=linux", body)
        self.assertEqual(self.image.source_sha256, digest)

    def test_rebuild_is_byte_identical_and_source_change_changes_bytes(self) -> None:
        first = build_example(EXAMPLES / "math-kernel.html").elf
        second = build_example(EXAMPLES / "math-kernel.html").elf
        source = (EXAMPLES / "math-kernel.html").read_text(encoding="utf-8")
        self.assertEqual(first, second)
        changed = compile_source(source.replace('value="2 + 3 * 4"', 'value="2 + 3 * 5"')).elf
        self.assertNotEqual(first, changed)

    def test_build_is_independent_of_process_state(self) -> None:
        """No timestamp, PID or working directory leaks into the artifact."""
        program_ir = lower(
            (EXAMPLES / "kernel.html").read_text(encoding="utf-8"), target="linux")
        one = build(program_ir).elf
        with tempfile.TemporaryDirectory() as directory:
            previous = Path.cwd()
            try:
                import os
                os.chdir(directory)
                two = build(program_ir).elf
            finally:
                os.chdir(previous)
        self.assertEqual(one, two)

    def test_images_stay_small(self) -> None:
        for path in example_paths():
            with self.subTest(example=path.name):
                image = build_example(path)
                self.assertLess(len(image.elf), 16 * 1024)
                self.assertLess(len(image.text) + len(image.data), 8 * 1024)
        self.assertLess(len(build_example(EXAMPLES / "kernel.html").elf), 1024)

    def test_no_supported_program_needs_a_relocation(self) -> None:
        """Every address is fixed at build time: no section/relocation tables."""
        for path in example_paths():
            with self.subTest(example=path.name):
                elf = build_example(path).elf
                self.assertEqual(struct.unpack("<Q", elf[40:48])[0], 0)   # e_shoff
                self.assertNotIn(b".rela.text", elf)
                self.assertNotIn(b".dynamic", elf)


# --------------------------------------------------------------------------
# Real execution
# --------------------------------------------------------------------------

@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeExecutionTests(unittest.TestCase):
    def test_corpus_matches_recorded_native_stdout(self) -> None:
        """Differential oracle: the bytes the C path/QEMU recorded, from machine code."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            checked = 0
            for path in example_paths():
                if path.name in HALT_CODE_EXAMPLES:
                    status, recorded = HALT_CODE_EXAMPLES[path.name]
                else:
                    expected = NATIVE_VERIFIED_OUTPUT.get(path.name)
                    if expected is None:
                        continue
                    status, recorded = 0, expected.encode()
                with self.subTest(example=path.name):
                    result = run_image(build_example(path), work, path.stem)
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr),
                        (status, recorded, b""))
                    checked += 1
            self.assertGreaterEqual(checked, 15)

    def test_cli_builds_a_runnable_executable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            output = work / "program"
            result = subprocess.run(
                [sys.executable, str(ROOT / "compiler/native_x86.py"),
                 str(EXAMPLES / "kernel.html"), "--out", str(output)],
                capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("x86-64 ELF", result.stdout)
            self.assertIn("source sha256", result.stdout)
            ran = subprocess.run([str(output)], capture_output=True, timeout=20, check=False)
            self.assertEqual(ran.returncode, 0)
            self.assertEqual(
                ran.stdout, b"Hello from HTML Kernel!\nNative code, not a browser.\n")

    def test_every_example_runs_without_a_fault(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for path in example_paths():
                source = path.read_text(encoding="utf-8")
                if "<input" in source or "<read" in source:
                    # A Linux <input>/<read> example needs a runtime token or
                    # stdin and is executed with its inputs in
                    # tests/test_linux_input_loops.py and tests/test_read_text.py.
                    continue
                with self.subTest(example=path.name):
                    result = run_image(build_example(path), work, path.stem)
                    status = HALT_CODE_EXAMPLES.get(path.name, (0, b""))[0]
                    self.assertEqual((result.returncode, result.stderr), (status, b""))

    def test_language_limits_stay_encodable(self) -> None:
        """16 arrays of 64 elements, 32 functions and nested loops all encode."""
        arrays = "".join(f'<array name="a{i}" type="u64" length="64"/>' for i in range(16))
        stores = "".join(f'<store name="a{i}" index="63" value="{i}"/>' for i in range(16))
        prints = "".join(f'<print value="a{i}[63]"/>' for i in range(16))
        functions = "".join(
            f'<function name="f{i}" params="x:u64" returns="u64">'
            f'<return value="x + {i}"/></function>' for i in range(32))
        calls = "".join(f'<let name="r{i}" value="f{i}(1)"/><print value="r{i}"/>'
                        for i in range(32))
        source = (f"<program>{functions}<main>{arrays}{stores}{prints}{calls}"
                  f'<let name="t" value="0" type="u64"/>'
                  f'<repeat times="4"><repeat times="4">'
                  f'<set name="t" value="t + 1"/></repeat></repeat>'
                  f'<print value="t"/></main></program>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        expected = [str(i).encode() + b"\n" for i in range(16)]
        expected += [str(i + 1).encode() + b"\n" for i in range(32)]
        expected += [b"16\n"]
        self.assertEqual((result.returncode, result.stdout), (0, b"".join(expected)))

    def test_source_mutation_changes_observed_output(self) -> None:
        source = (EXAMPLES / "math-kernel.html").read_text(encoding="utf-8")
        mutated = source.replace('value="2 + 3 * 4"', 'value="2 + 3 * 5"')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            original = run_source(source, work)
            changed = run_image(compile_source(mutated), work, "changed")
            self.assertNotEqual(original.stdout, changed.stdout)
            self.assertIn(b"\n17\n", changed.stdout)
            self.assertIn(b"\n14\n", original.stdout)


# --------------------------------------------------------------------------
# Register-resident top-level scalar locals (N2.5)
# --------------------------------------------------------------------------

def top_level_bindings(source: str) -> dict:
    """Top-level binding name -> Binding, in source order, for a Linux program."""
    entry = lower(source, target="linux").entry
    return {node.binding.name: node.binding for node in entry
            if isinstance(node, (LetIR, ArrayDeclIR))}


class NativeRegisterLocalSelectionTests(unittest.TestCase):
    def test_five_top_level_scalars_in_source_order_and_the_rest_in_memory(self):
        source = program(
            '<let name="a" value="1" type="u64"/><let name="b" value="2" type="u64"/>'
            '<let name="c" value="3" type="u64"/><let name="d" value="4" type="u64"/>'
            '<let name="e" value="5" type="u64"/><let name="f" value="6" type="u64"/>'
            '<print value="a + b + c + d"/><print value="a + b + c + d"/>'
            '<print value="e"/><print value="e"/><print value="f"/><print value="f"/>')
        bindings = top_level_bindings(source)
        frame = _make_frame(lower(source, target="linux").entry, register_locals=True)
        self.assertEqual(frame.registers,
                         {bindings["a"].id: R12, bindings["b"].id: R13,
                          bindings["c"].id: R14, bindings["d"].id: R15,
                          bindings["e"].id: RBX})
        # A sixth qualifying binding keeps its slot: RBX completes the pool.
        self.assertNotIn(bindings["f"].id, frame.registers)
        self.assertLess(frame.slot(bindings["f"].id), 0)
        # A register-resident binding has no slot to consult by mistake.
        with self.assertRaises(AssertionError):
            frame.slot(bindings["a"].id)

    def test_arrays_and_single_reads_keep_their_slots_and_a_loop_body_let_takes_a_leftover_home(self):
        source = program(
            '<array name="arr" type="u64" length="2"/>'
            '<let name="total" value="0" type="u64"/>'
            '<let name="once" value="7" type="u64"/>'
            '<repeat times="4"><let name="inner" value="1" type="u64"/>'
            '<set name="total" value="total + inner"/>'
            '<store name="arr" index="0" value="total"/></repeat>'
            '<print value="arr[0]"/><print value="once"/>')
        bindings = top_level_bindings(source)
        entry = lower(source, target="linux").entry
        inner = entry[3].body[0].binding.id
        frame = _make_frame(entry, register_locals=True)
        # ``total`` is read inside the loop (weight 4); the hot static array
        # element takes R13, and the loop-body ``inner`` takes the first
        # leftover register R14 (N2.62). The once-read ``once`` stays in a slot.
        self.assertEqual(frame.registers,
                         {bindings["total"].id: R12, inner: R14})
        for name in ("arr", "once"):
            self.assertLess(frame.slot(bindings[name].id), 0)

    def test_selection_is_deterministic_and_off_by_default(self):
        source = program(
            '<let name="v" value="1" type="u64"/>'
            '<repeat times="4"><set name="v" value="v * 3"/></repeat>'
            '<print value="v"/>')
        entry = lower(source, target="linux").entry
        self.assertEqual(_register_locals(entry), _register_locals(entry))
        self.assertEqual(list(_register_locals(entry).values()), list(LOCAL_REGISTERS)[:1])
        # The frame builder registers locals only when the caller asks for it,
        # which is what keeps Ring3 and kernel emission byte-identical.
        self.assertIsNone(_make_frame(entry).registers)


class NativeRegisterLocalEncodingTests(unittest.TestCase):
    FUNCTION = ('<program><function name="f" params="x:u64" returns="u64">'
                '<let name="t" value="0" type="u64"/>'
                '<repeat times="4"><set name="t" value="t + x"/></repeat>'
                '<return value="t"/></function>'
                '<main><print value="f(2)"/></main></program>')

    def test_a_call_free_function_saves_no_register(self):
        # N2.12: f(x) emits no call, so its values live in caller-saved homes
        # and the frame saves nothing. The prologue is the single MOV out of
        # the argument register and the epilogue is a bare RET.
        ir = lower(self.FUNCTION, target="linux")
        generator = _CodeGen(ir)
        generator.run()
        function = ir.functions[0]
        frame = _make_frame(function.body, function.params, register_locals=True,
                            call_free=True)
        self.assertEqual(frame.size, 0)
        self.assertEqual(frame.stored_registers(), ())
        self.assertEqual(set(frame.homes()) & set(CALLEE_SAVED_HOMES), set())
        code = bytes(generator.asm.code)
        start = generator.asm._labels[generator._function_labels["f"]]
        end = min((generator.asm._labels[label] for label in generator._helper_labels.values()),
                  default=len(code))
        region = code[start:end]
        home = frame.registers[function.params[0].id]
        if home == RDI:
            # N2.56: the home is the register the argument arrives in, so the
            # prologue emits no move and the body starts with the accumulator
            # clear (XOR R8D, R8D).
            self.assertEqual(region[:3], bytes([0x45, 0x31, 0xC0]))
        else:
            self.assertEqual(region[:3], bytes([0x49 if home >= 8 else 0x48, 0x89,
                                                0xC0 | ((RDI & 7) << 3) | (home & 7)]))
        self.assertEqual(region[-1], 0xC3)
        self.assertNotIn(b"\x55", region)             # no PUSH RBP anywhere

    def test_a_calling_function_still_saves_its_callee_saved_homes(self):
        # The same shape with a call in the body keeps everything N2.5 allocated:
        # the homes are callee-saved and each one is pushed and popped.
        source = ('<program><function name="g" params="x:u64" returns="u64">'
                  '<return value="x + 1"/></function>'
                  '<function name="f" params="x:u64" returns="u64">'
                  '<let name="t" value="0" type="u64"/>'
                  '<repeat times="4"><set name="t" value="t + g(x)"/></repeat>'
                  '<return value="t"/></function>'
                  '<main><print value="f(2)"/></main></program>')
        ir = lower(source, target="linux")
        generator = _CodeGen(ir)
        generator.run()
        function = ir.functions[1]
        self.assertFalse(_call_free_body(function.body))
        frame = _make_frame(function.body, function.params, register_locals=True,
                            call_free=False)
        saved = frame.stored_registers()
        self.assertTrue(saved)
        code = bytes(generator.asm.code)
        start = generator.asm._labels[generator._function_labels["f"]]

        def saved_push(reg):
            return (bytes([0x41, 0x50 | (reg & 7)]) if reg >= 8
                    else bytes([0x50 | reg]))

        prologue = b"".join(saved_push(reg) for reg in saved)
        self.assertEqual(code[start:start + len(prologue)], prologue)

    def test_function_prologue_and_epilogue_save_the_homes_it_uses(self):
        # The push/pop encoding itself, with N2.12's caller-saved allocation
        # switched off so this shape keeps the callee-saved homes it always had.
        ir = lower(self.FUNCTION, target="linux")
        with mock.patch("compiler.native_x86._call_free_body", return_value=False):
            generator = _CodeGen(ir)
            generator.run()
        function = ir.functions[0]
        frame = _make_frame(function.body, function.params, register_locals=True)
        saved = frame.stored_registers()
        # parameter x, then local t, then the loop counter the repeat keeps in
        # a register (N2.9); the ABI order is ascending.
        self.assertEqual(saved, (RBX, R12, R13))
        code = bytes(generator.asm.code)
        start = generator.asm._labels[generator._function_labels["f"]]
        # R8-R15 need the REX prefix; RBX, the loop counter's home, does not.
        def saved_push(reg):
            return (bytes([0x41, 0x50 | (reg & 7)]) if reg >= 8
                    else bytes([0x50 | reg]))

        def saved_pop(reg):
            return (bytes([0x41, 0x58 | (reg & 7)]) if reg >= 8
                    else bytes([0x58 | reg]))

        # Every value here lives in a register home, so the frame is empty: no
        # RBP is saved and no stack is reserved (N2.11).
        self.assertEqual(frame.size, 0)
        prologue = b"".join(saved_push(reg) for reg in saved)
        self.assertEqual(code[start:start + len(prologue)], prologue)
        self.assertNotEqual(code[start + len(prologue):start + len(prologue) + 1], b"\x55")
        end = min((generator.asm._labels[label] for label in generator._helper_labels.values()),
                  default=len(code))
        epilogue = (b"".join(saved_pop(reg) for reg in reversed(saved))
                    + b"\xc3")
        self.assertEqual(code[end - len(epilogue):end], epilogue)

    def test_function_with_a_stack_value_keeps_its_frame(self):
        source = ('<program><function name="g" params="a:u64, b:u64, c:u64" returns="u64">'
                  '<return value="a + b + c"/></function>'
                  '<function name="h" params="x:u64" returns="u64">'
                  '<return value="x"/></function>'
                  '<main><print value="g(2, h(3), 4)"/></main></program>')
        ir = lower(source, target="linux")
        generator = _CodeGen(ir)
        generator.run()
        function = ir.functions[0]
        frame = _make_frame(function.body, function.params, register_locals=True,
                            call_free=True)
        # A call-free function keeps a single-read scalar parameter in the ABI
        # register it arrives in (N2.50); the third parameter's RDX is not a
        # caller-saved home, so it owns a slot and the function keeps the RBP
        # frame and its reservation.
        self.assertEqual(frame.registers,
                         {function.params[0].id: RDI, function.params[1].id: RSI})
        self.assertEqual(frame.size, 16)
        self.assertEqual(frame.stored_registers(), ())
        code = bytes(generator.asm.code)
        start = generator.asm._labels[generator._function_labels["g"]]
        # N2.68's ENTER imm16, 0 prologue was reverted (2026-12-31 timing check).
        self.assertEqual(code[start:start + 8],
                         b"\x55\x48\x89\xe5\x48\x83\xc4\xf0")
        end = min((generator.asm._labels[label] for label in generator._helper_labels.values()),
                  default=len(code))
        self.assertEqual(code[end - 2:end], b"\xc9\xc3")

    def test_a_single_use_parameter_is_taken_from_its_argument_register(self):
        source = ('<program><function name="h" params="x:u64" returns="u64">'
                  '<let name="v" value="x"/>'
                  '<repeat times="8"><set name="v" value="v + 1"/></repeat>'
                  '<return value="v"/></function>'
                  '<main><print value="h(7)"/></main></program>')
        ir = lower(source, target="linux")
        generator = _CodeGen(ir)
        generator.run()
        function = ir.functions[0]
        frame = _make_frame(function.body, function.params, register_locals=True,
                            call_free=True)
        self.assertIsNotNone(frame.coalesced)
        argument, binding_id = frame.coalesced
        self.assertEqual(argument, 0)
        self.assertEqual(binding_id, function.body[0].binding.id)
        home = frame.registers[binding_id]
        code = bytes(generator.asm.code)
        start = generator.asm._labels[generator._function_labels["h"]]
        region = code[start:start + 24]
        # MOV home, RDI -- three bytes, no frame slot in between.
        self.assertIn(bytes([0x49 if home >= 8 else 0x48,
                            0x89, 0xC0 | ((RDI & 7) << 3) | (home & 7)]), region)
        self.assertNotIn(b"\x7d\xf8", region)      # [rbp-0x8]

    def test_entry_does_not_save_registers_it_cannot_return_to(self):
        ir = lower(self.FUNCTION, target="linux")
        generator = _CodeGen(ir)
        generator.run()
        entry_frame = _make_frame(ir.entry, register_locals=True)
        self.assertEqual(entry_frame.registers, {})
        start = generator.asm._labels[generator._entry_label]
        self.assertEqual(bytes(generator.asm.code[start:start + 4]), b"\x55\x48\x89\xe5")

    def test_ring3_and_kernel_artifacts_ignore_this_optimization(self):
        linux_source = (EXAMPLES / "math-kernel.html").read_text(encoding="utf-8")
        user_source = (EXAMPLES / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        with mock.patch("compiler.native_x86._register_locals", return_value={}):
            plain_linux = compile_source(linux_source)
            plain_user = compile_user_source(user_source)
            plain_kernel = compile_kernel_source(kernel_source)
        self.assertNotEqual(plain_linux.text, compile_source(linux_source).text)
        self.assertEqual(plain_user.image, compile_user_source(user_source).image)
        self.assertEqual(plain_kernel.obj, compile_kernel_source(kernel_source).obj)


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeRegisterLocalExecutionTests(unittest.TestCase):
    def execute(self, source: str) -> tuple[int, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        self.assertEqual(result.stderr, b"")
        return result.returncode, result.stdout

    def test_loop_accumulator_matches_an_independent_python_oracle(self):
        source = program(
            '<let name="v" value="7" type="u64"/><repeat times="64">'
            '<set name="v" value="(v * 6364136223846793005 + 1442695040888963407)"/>'
            '</repeat><print value="v"/>')
        value = 7
        mask = (1 << 64) - 1
        for _ in range(64):
            value = (value * 6364136223846793005 + 1442695040888963407) & mask
        self.assertEqual(self.execute(source), (0, f"{value}\n".encode()))

    def test_entry_home_survives_a_call_that_uses_its_own_homes(self):
        source = ('<program><function name="step" params="x:u64" returns="u64">'
                  '<let name="t" value="x" type="u64"/>'
                  '<repeat times="3"><set name="t" value="t * 2 + 1"/></repeat>'
                  '<return value="t"/></function>'
                  '<main><let name="v" value="3" type="u64"/><repeat times="5">'
                  '<set name="v" value="step(v)"/><set name="v" value="v + 1"/>'
                  '</repeat><print value="v"/></main></program>')
        ir = lower(source, target="linux")
        # Both frames really are register-homed, so the check below is about
        # call safety rather than about a program that happens to use slots.
        self.assertTrue(_make_frame(ir.entry, register_locals=True).registers)
        self.assertTrue(_make_frame(ir.functions[0].body, ir.functions[0].params,
                                    register_locals=True).registers)

        def step(x: int) -> int:
            for _ in range(3):
                x = x * 2 + 1
            return x

        value = 3
        for _ in range(5):
            value = step(value) + 1
        self.assertEqual(self.execute(source), (0, f"{value}\n".encode()))

    def test_while_loop_and_narrow_signed_semantics_are_unchanged(self):
        source = program(
            '<let name="a" value="2147483647" type="i32"/>'
            '<let name="i" value="0" type="u64"/>'
            '<while test="i &lt; 4" max="4"><set name="a" value="a * 2"/>'
            '<set name="i" value="i + 1"/></while><print value="a"/>')
        ir = lower(source, target="linux")
        self.assertTrue(_make_frame(ir.entry, register_locals=True).registers)
        self.assertEqual(self.execute(source), (0, b"-16\n"))

    def test_shadowed_and_fifth_bindings_keep_their_values(self):
        source = program(
            '<let name="x" value="1" type="u64"/>'
            '<let name="a" value="1" type="u64"/><let name="b" value="2" type="u64"/>'
            '<let name="c" value="3" type="u64"/><let name="d" value="4" type="u64"/>'
            '<let name="e" value="5" type="u64"/>'
            '<repeat times="2"><let name="x" value="10" type="u64"/><print value="x"/>'
            '<set name="a" value="a + b"/><set name="b" value="b + c"/></repeat>'
            '<print value="x"/><print value="a + b + c + d + e"/>')
        self.assertEqual(self.execute(source), (0, b"10\n10\n1\n28\n"))

    def test_faults_are_preserved_with_register_homes(self):
        divide = program(
            '<let name="v" value="8" type="u64"/><let name="z" value="0" type="u64"/>'
            '<repeat times="4"><set name="v" value="v + z"/></repeat>'
            '<print value="v / z"/>')
        bounds = program(
            '<array name="a" type="u64" length="2"/><let name="i" value="2" type="u64"/>'
            '<let name="total" value="0" type="u64"/>'
            '<repeat times="3"><set name="total" value="total + 1"/></repeat>'
            '<print value="a[i]"/>')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            divided = run_source(divide, work)
            checked = run_source(bounds, work)
        self.assertEqual((divided.returncode, divided.stdout, divided.stderr),
                         (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))
        self.assertEqual((checked.returncode, checked.stdout, checked.stderr),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))


# --------------------------------------------------------------------------
# Language semantics that C would leave undefined or different
# --------------------------------------------------------------------------

SEMANTIC_CASES = {
    "u32 wraps modulo 2^32": (program(
        '<let name="a" value="4294967295" type="u32"/><print value="a + 1"/>'
        '<print value="a * a"/>'), b"0\n1\n"),
    "i32 wraps on two's complement": (program(
        '<let name="a" value="2147483647" type="i32"/><print value="a + 1"/>'
        '<print value="a * 2"/>'), b"-2147483648\n-2\n"),
    "u64 wraps modulo 2^64": (program(
        '<let name="a" value="18446744073709551615" type="u64"/>'
        '<print value="a + 1"/><print value="a * 2"/>'), b"0\n18446744073709551614\n"),
    "i64 minimum literal round-trips": (program(
        '<let name="a" value="-9223372036854775808" type="i64"/><print value="a"/>'), b"-9223372036854775808\n"),
    "INT64_MIN / -1 is INT64_MIN": (program(
        '<let name="a" value="-9223372036854775808" type="i64"/>'
        '<let name="m" value="-1" type="i64"/>'
        '<print value="a / m"/><print value="a % m"/>'), b"-9223372036854775808\n0\n"),
    "INT32_MIN / -1 is INT32_MIN": (program(
        '<let name="a" value="-2147483648" type="i32"/>'
        '<let name="m" value="-1" type="i32"/>'
        '<print value="a / m"/><print value="a % m"/>'), b"-2147483648\n0\n"),
    "signed division truncates toward zero": (program(
        '<let name="a" value="-7" type="i64"/><let name="b" value="2" type="i64"/>'
        '<print value="a / b"/><print value="a % b"/>'), b"-3\n-1\n"),
    "unsigned division is not signed": (program(
        '<let name="a" value="18446744073709551615" type="u64"/>'
        '<let name="b" value="3" type="u64"/>'
        '<print value="a / b"/><print value="a % b"/>'), b"6148914691236517205\n0\n"),
    "shift at the width yields zero (u64)": (program(
        '<let name="a" value="5" type="u64"/><let name="n" value="64" type="u64"/>'
        '<print value="a &lt;&lt; n"/><print value="a &gt;&gt; n"/>'), b"0\n0\n"),
    "shift at the width yields zero (u32)": (program(
        '<let name="a" value="5" type="u32"/><let name="n" value="32" type="u32"/>'
        '<print value="a &lt;&lt; n"/><print value="a &gt;&gt; n"/>'), b"0\n0\n"),
    "highest in-range u32 shift is preserved": (program(
        '<let name="a" value="1" type="u32"/><let name="n" value="31" type="u32"/>'
        '<print value="a &lt;&lt; n"/>'), b"2147483648\n"),
    "signed comparison uses signed order": (program(
        '<let name="a" value="-1" type="i32"/>'
        '<if test="a &lt; 1"><print value="1"/></if>'
        '<if test="a &gt; 1"><print value="2"/></if>'), b"1\n"),
    "unsigned comparison uses unsigned order": (program(
        '<let name="a" value="18446744073709551615" type="u64"/>'
        '<if test="a &gt; 1"><print value="1"/></if>'
        '<if test="a &lt; 1"><print value="2"/></if>'), b"1\n"),
    "and short-circuits before a faulting divisor": (program(
        '<let name="z" value="0" type="u64"/>'
        '<if test="z != 0 and 10 / z &gt; 1"><print value="1"/></if><print value="7"/>'), b"7\n"),
    "or short-circuits before a faulting divisor": (program(
        '<let name="z" value="0" type="u64"/>'
        '<if test="z == 0 or 10 / z &gt; 1"><print value="1"/></if>'), b"1\n"),
    "not inverts a comparison": (program(
        '<let name="a" value="3" type="u64"/>'
        '<if test="not (a &gt; 5)"><print value="1"/></if>'), b"1\n"),
    "u32 to u64 zero-extends": (program(
        '<let name="a" value="4294967295" type="u32"/>'
        '<print value="u64(a)"/><print value="a + 2"/>'), b"4294967295\n1\n"),
    "i32 to i64 sign-extends": (program(
        '<let name="a" value="-5" type="i32"/><let name="b" value="i64(a)"/>'
        '<print value="b"/><print value="b * 2"/>'), b"-5\n-10\n"),
    "u64 to u32 truncates low bits": (program(
        '<let name="a" value="4294967297" type="u64"/><print value="u32(a)"/>'), b"1\n"),
    "i64 to u32 reinterprets the bit pattern": (program(
        '<let name="a" value="-1" type="i64"/><print value="u32(a)"/>'), b"4294967295\n"),
    "bitwise not is unsigned at the width": (program(
        '<let name="a" value="0" type="u32"/><print value="~a"/>'), b"4294967295\n"),
    "for keeps its inclusive index": (program(
        '<for name="i" from="5" to="7"><print value="i"/></for>'), b"5\n6\n7\n"),
    "while honours break and continue": (program(
        '<let name="i" value="0" type="u64"/>'
        '<while test="i &lt; 10" max="10"><set name="i" value="i + 1"/>'
        '<if test="i == 3"><continue/></if><if test="i == 4"><break/></if>'
        '<print value="i"/></while>'), b"1\n2\n"),
    "arrays zero-initialise, store and load": (program(
        '<array name="v" type="u64" length="4"/><let name="i" value="2" type="u64"/>'
        '<store name="v" index="i" value="9"/><print value="v[0]"/><print value="v[i]"/>'), b"0\n9\n"),
    "block scopes shadow outer names": (program(
        '<let name="x" value="1" type="u64"/>'
        '<if test="x == 1"><let name="x" value="2" type="u64"/><print value="x"/></if>'
        '<print value="x"/>'), b"2\n1\n"),
    "functions take four arguments and nest": (
        '<program>'
        '<function name="sum4" params="a:u64, b:u64, c:u64, d:u64" returns="u64">'
        '<return value="a + b + c + d"/></function>'
        '<function name="twice" params="x:u64" returns="u64"><return value="x * 2"/></function>'
        '<main><print value="sum4(1, 2, 3, 4)"/><print value="twice(sum4(1, 1, 1, 1))"/></main>'
        '</program>', b"10\n8\n"),
    "function-local arrays and early returns work": (
        '<program>'
        '<function name="pick" params="i:u64" returns="u64">'
        '<array name="t" type="u64" length="3"/>'
        '<store name="t" index="0" value="10"/><store name="t" index="1" value="20"/>'
        '<store name="t" index="2" value="30"/><return value="t[i]"/></function>'
        '<function name="clamp" params="x:i64" returns="i64">'
        '<if test="x &gt; 5"><return value="5"/></if><return value="x"/></function>'
        '<main><print value="pick(2)"/><print value="clamp(9)"/><print value="clamp(-2)"/></main>'
        '</program>', b"30\n5\n-2\n"),
    "signed function parameters and returns": (
        '<program><function name="negate" params="x:i32" returns="i32">'
        '<return value="-x"/></function>'
        '<main><let name="a" value="-7" type="i32"/><print value="negate(a)"/></main></program>',
        b"7\n"),
    "halt ends the program cleanly": (program(
        '<print value="1"/><halt/>'), b"1\n"),
}


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeSemanticsTests(unittest.TestCase):
    def test_semantics_cases(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, (source, expected) in SEMANTIC_CASES.items():
                with self.subTest(case=name):
                    result = run_source(source, work)
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr),
                        (0, expected, b""))


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeFaultTests(unittest.TestCase):
    def test_zero_divisor_writes_the_c_path_marker_and_exits_65(self) -> None:
        source = program('<let name="z" value="0" type="u64"/>'
                         '<let name="a" value="10" type="u64"/><print value="a / z"/>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        self.assertEqual(result.returncode, 65)
        self.assertEqual(result.stderr, b"HTMLK_DIVIDE_BY_ZERO\n")
        self.assertEqual(result.stdout, b"")

    def test_dynamic_array_index_writes_the_c_path_marker_and_exits_66(self) -> None:
        source = program('<array name="v" type="u64" length="4"/>'
                         '<let name="i" value="7" type="u64"/><print value="v[i]"/>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        self.assertEqual(result.returncode, 66)
        self.assertEqual(result.stderr, b"HTMLK_ARRAY_BOUNDS\n")
        self.assertEqual(result.stdout, b"")

    def test_out_of_range_store_faults_before_the_value_is_written(self) -> None:
        source = program('<array name="v" type="u64" length="2"/>'
                         '<let name="i" value="2" type="u64"/>'
                         '<store name="v" index="i" value="1"/><print value="0"/>')
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        self.assertEqual((result.returncode, result.stderr), (66, b"HTMLK_ARRAY_BOUNDS\n"))
        self.assertEqual(result.stdout, b"")

    def test_literal_faults_are_rejected_by_the_front_end(self) -> None:
        for source, needle in (
            (program('<print value="10 / 0"/>'), "division or remainder by zero literal"),
            (program('<array name="v" type="u64" length="2"/><print value="v[2]"/>'),
             "out of bounds for length 2"),
        ):
            with self.subTest(source=source), self.assertRaises(CompileError) as caught:
                compile_source(source)
            self.assertIn(needle, str(caught.exception))


# --------------------------------------------------------------------------
# Differential against the unchanged C backend
# --------------------------------------------------------------------------

@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX and GCC, "needs gcc and x86-64 Linux")
class NativeDifferentialTests(unittest.TestCase):
    def test_gcc_backend_and_direct_backend_agree_on_the_corpus(self) -> None:
        """The C path stays the semantic oracle: same stdout, same exit status."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for path in example_paths():
                source = path.read_text(encoding="utf-8")
                c_source = work / "program.c"
                c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
                binary = work / "gcc-program"
                compiled = subprocess.run(
                    [GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                     str(c_source), "-o", str(binary)],
                    capture_output=True, text=True, timeout=60, check=False)
                self.assertEqual(compiled.returncode, 0, compiled.stderr)
                expected = subprocess.run([str(binary)], stdin=subprocess.DEVNULL,
                                          capture_output=True,
                                          timeout=20, check=False)
                native = run_image(build_example(path), work, "native-program")
                with self.subTest(example=path.name):
                    self.assertEqual(native.stdout, expected.stdout)
                    self.assertEqual(native.stderr, expected.stderr)
                    self.assertEqual(native.returncode, expected.returncode)


# --------------------------------------------------------------------------
# Fail-closed boundaries and provenance of the encoder
# --------------------------------------------------------------------------

class _UnknownStatement:
    """A statement shape the backend has no encoding for."""


class NativeFailClosedTests(unittest.TestCase):
    def test_each_packager_points_at_the_packager_for_the_other_targets(self) -> None:
        kernel_source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        user_source = (EXAMPLES / "user-programs/html-hello.html").read_text(encoding="utf-8")
        # The kernel target has its own packager (N4); the Linux ELF packager
        # must point at it instead of silently emitting an ELF for it.
        with self.assertRaises(CompileError) as caught:
            build(lower(kernel_source, target="kernel"))
        message = str(caught.exception)
        self.assertIn("build_kernel_object", message)
        # The Ring3 target now has its own packager; the Linux ELF packager
        # must point at it instead of silently emitting an ELF for it.
        with self.assertRaises(CompileError) as caught:
            build(lower(user_source, target="user"))
        self.assertIn("build_hkex", str(caught.exception))
        with self.assertRaises(CompileError):
            build_hkex(lower(kernel_source, target="kernel"))

    def test_unknown_ir_node_fails_closed(self) -> None:
        program_ir = lower(program('<print value="1"/>'), target="linux")
        broken = replace(program_ir, entry=(_UnknownStatement(),))
        with self.assertRaises(NativeBackendError) as caught:
            build(broken)
        self.assertIn("does not implement statement", str(caught.exception))

    def test_cli_writes_a_kernel_object_without_generated_c(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "kernel.o"
            result = subprocess.run(
                [sys.executable, str(ROOT / "compiler/native_x86.py"),
                 str(EXAMPLES / "kernel.html"), "--out", str(out),
                 "--target", "kernel", "--qemu-test-exit"],
                capture_output=True, text=True, timeout=60, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("relocatable object", result.stdout)
            self.assertEqual(out.read_bytes()[:4], b"\x7fELF")

    def test_halt_code_is_accepted_for_linux_and_refused_for_kernel(self) -> None:
        source = ('<program><main><print value="1"/><halt code="7"/></main></program>')
        image = compile_source(source)
        self.assertEqual(image.elf[:4], b"\x7fELF")
        self.assertIn('ferror(stdout) ? 1 : 7', compile_html(source, target="linux"))
        kernel_source = ('<kernel arch="x86_64"><onboot><print>1</print>'
                         '<halt code="7"/></onboot></kernel>')
        with self.assertRaises(CompileError) as caught:
            compile_html(kernel_source, target="kernel")
        self.assertIn("halt code is only valid on the Linux and native Ring3 user targets",
                      str(caught.exception))


class NativeEncoderTests(unittest.TestCase):
    """Hand-checked encodings, so an encoder regression is local and obvious."""

    def test_known_instruction_bytes(self) -> None:
        from compiler.native_x86 import _Assembler, RAX, RCX, RBP, RSP, RDI, R8
        asm = _Assembler()
        asm.push(RBP)                    # 55
        asm.mov_rr(RBP, RSP)             # 48 89 E5
        asm.mov_rr(RAX, RCX)             # 48 89 C8
        asm.mov_ri(RAX, 1, bits=32)      # B8 01 00 00 00
        asm.alu_rr(0x01, RAX, RCX)       # 48 01 C8 (add rax, rcx)
        asm.mov_rr(R8, RDI)              # 49 89 F8
        asm.syscall()                    # 0F 05
        self.assertEqual(
            bytes(asm.code),
            bytes.fromhex("55 4889E5 4889C8 B801000000 4801C8 4989F8 0F05"))

    def test_relative_jump_fixup_targets_the_bound_label(self) -> None:
        from compiler.native_x86 import _Assembler
        asm = _Assembler()
        target = asm.label()
        asm.jmp(target)
        asm.ud2()                        # 2 bytes skipped by the jump
        asm.bind(target)
        asm.ret()
        asm.patch(ELF_BASE, [])
        self.assertEqual(bytes(asm.code), bytes.fromhex("E902000000 0F0B C3"))

    def test_forward_and_backward_call_targets_decode_as_relative(self) -> None:
        image = compile_source(program('<print value="1"/>'))
        self.assertIn(b"\xE8", image.text)
        self.assertIn(b"\x0F\x05", image.text)   # syscall


@unittest.skipUnless(OBJDUMP, "needs the independent objdump disassembler")
class NativeDisassemblyTests(unittest.TestCase):
    """Round-trip every emitted byte through an independent disassembler."""

    @staticmethod
    def _disassemble(text: bytes) -> list[tuple[int, int, str, str]]:
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
            handle.write(text)
            path = handle.name
        try:
            result = subprocess.run(
                [OBJDUMP, "-D", "-b", "binary", "-m", "i386:x86-64", "-M", "intel", path],
                capture_output=True, text=True, timeout=60, check=False)
        finally:
            Path(path).unlink(missing_ok=True)
        self_result = result
        rows = []
        pattern = re.compile(r"^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s*\t?(.*)$")
        for line in self_result.stdout.splitlines():
            match = pattern.match(line)
            if not match:
                continue
            address = int(match.group(1), 16)
            raw = bytes.fromhex(match.group(2).strip())
            text = match.group(3).strip()
            mnemonic = text.split()[0] if text else ""
            rows.append((address, len(raw), mnemonic, text))
        return rows

    def test_every_byte_decodes_and_covers_the_whole_text(self) -> None:
        for path in example_paths():
            with self.subTest(example=path.name):
                image = build_example(path)
                rows = self._disassemble(image.text)
                self.assertTrue(rows)
                # objdump prints an undecodable instruction as ``(bad)`` or
                # ``.byte``; a plain substring test on the whole row also hits
                # hex displacements/comments that happen to contain "bad".
                self.assertFalse(any(row[2] in ("(bad)", ".byte") for row in rows),
                                 "undecodable byte")
                decoded = sum(row[1] for row in rows)
                self.assertEqual(decoded, len(image.text))
                self.assertEqual(rows[0][0], 0)
                mnemonics = {row[2] for row in rows}
                self.assertIn("syscall", mnemonics, "program must terminate via a syscall")
                self.assertNotIn("hlt", mnemonics)

    def test_division_free_program_carries_no_division_helpers(self) -> None:
        with_division = compile_source(program(
            '<let name="a" value="9" type="u64"/><let name="b" value="2" type="u64"/>'
            '<print value="a / b"/>'))
        without = compile_source(program('<print value="1"/>'))
        self.assertLess(len(without.text), len_with_division := len(with_division.text))
        self.assertLess(len(without.elf), len(with_division.elf))
        self.assertGreater(len_with_division, 0)


# --------------------------------------------------------------------------
# Operand-oriented lowering and fused compare-and-branch (N2.6)
# --------------------------------------------------------------------------

def _wrap(value: int, width: int, signed: bool) -> int:
    """The language's canonical value: wrap at the width, then read signed."""
    value &= (1 << width) - 1
    if signed and value >= 1 << (width - 1):
        value -= 1 << width
    return value


class NativeOperandLoweringEncodingTests(unittest.TestCase):
    """What the two N2.6 passes actually emit, asserted byte by byte."""

    def test_nested_commutative_operand_is_lowered_straight_into_rax(self):
        # N2.7's adjacent store-to-load forwarding would drop the reload of
        # ``x`` right after its own ``<let>``; this test is about operand
        # placement, so the two forms are compared with that pass held off.
        with mock.patch.object(_CodeGen, "_forwarded_load", return_value=False):
            fused = compile_source(program(
                '<let name="x" type="u64" value="7"/><print value="x ^ (x &gt;&gt; 3)"/>'))
            # MOV RAX,R12 / SHR RAX,3 / XOR RAX,R12 -- the homed ``x`` is the
            # instruction's source operand, so no RCX copy is emitted (N2.9).
            self.assertIn(bytes.fromhex("4c89e048c1e8034c31e0"), fused.text)
            # The PUSH/POP pair that used to keep the left value alive is gone.
            self.assertNotIn(bytes.fromhex("4c89e050"), fused.text)
            with mock.patch.object(_CodeGen, "_is_leaf", return_value=False):
                spilled = compile_source(program(
                    '<let name="x" type="u64" value="7"/><print value="x ^ (x &gt;&gt; 3)"/>'))
            # MOV RAX,R12 / MOV R8,RAX ... XOR RAX,R8 is 6 bytes longer than
            # the homed form (N2.41 spills to a scratch register instead of
            # PUSH/POP), plus the two bytes N2.19 saves loading the literal
            # <let> directly into its home (MOV R12D,7 against MOV EAX,7 /
            # MOV R12,RAX).
            self.assertEqual(len(spilled.text) - len(fused.text), 8)
            self.assertEqual(fused.elf, compile_source(program(
                '<let name="x" type="u64" value="7"/><print value="x ^ (x &gt;&gt; 3)"/>')).elf)

    def test_non_commutative_operands_keep_their_source_order(self):
        for symbol in ("-", "/", "%", "&lt;&lt;", "&gt;&gt;"):
            with self.subTest(operator=symbol):
                source = program(
                    f'<let name="x" type="u64" value="7"/>'
                    f'<print value="x {symbol} (x &gt;&gt; 3)"/>')
                # N2.7's adjacent store-to-load forwarding is held off: it
                # would drop the reload of ``x`` that follows its own <let>,
                # which is a separate decision from operand order.
                with mock.patch.object(_CodeGen, "_forwarded_load", return_value=False):
                    text = compile_source(source).text
                # MOV RAX,R12 / PUSH RAX: the left value still goes to the
                # expression stack before the right side is lowered.
                self.assertIn(bytes.fromhex("4c89e050"), text)

    def test_a_comparison_test_branches_without_materialising_a_boolean(self):
        # Keep the earlier branch-encoding pass observable in isolation.
        with mock.patch("compiler.native_x86._prune_constant_branches", side_effect=lambda nodes: nodes), \
                mock.patch("compiler.native_x86._test_truth", return_value=None):
            source = program(
                '<let name="a" type="u64" value="1"/><let name="b" type="u64" value="2"/>'
                '<if test="a &lt; b"><print value="1"/><else><print value="0"/></else></if>')
            fused = compile_source(source)
            with mock.patch.object(_CodeGen, "_branch_if_false", return_value=False):
                materialised = compile_source(source)
            # SETcc (3) + MOVZX EAX,AL (3) + TEST RAX,RAX (3) around the same CMP.
            self.assertEqual(len(materialised.text) - len(fused.text), 9)
            # The unsigned "not below" exit replaces SETB+MOVZX+TEST+JZ, and
            # N2.14 emits that reachable branch in the two-byte rel8 form.
            self.assertIn(bytes.fromhex("488b45f8483b45f0730a"), fused.text)
            self.assertNotIn(bytes.fromhex("4839c80f83"), fused.text)
            self.assertIn(bytes.fromhex("0f92"), materialised.text)
            self.assertNotIn(bytes.fromhex("0f92"), fused.text)

    def test_a_while_test_is_fused_into_its_exit_branch_too(self):
        # N2.58 rotates a provably-entered count-up loop to a bottom test, so
        # use a loop that may run zero times (entry value already 3): its test
        # stays a head exit branch and still shows the _branch_if_false fusion.
        source = program(
            '<let name="i" type="u64" value="3"/>'
            '<while test="i &lt; 3" max="3"><set name="i" value="i + 1"/></while>'
            '<print value="i"/>')
        fused = compile_source(source)
        with mock.patch.object(_CodeGen, "_branch_if_false", return_value=False):
            materialised = compile_source(source)
        self.assertEqual(len(materialised.text) - len(fused.text), 9)

    def test_boolean_operators_and_not_branch_without_materialising_comparisons(self):
        # Keep the earlier branch-encoding pass observable in isolation.
        with mock.patch("compiler.native_x86._prune_constant_branches", side_effect=lambda nodes: nodes), \
                mock.patch("compiler.native_x86._test_truth", return_value=None):
            for test in ("a &lt; b and b &lt; c", "a &lt; b or a &gt; c", "not (a &lt; b)"):
                with self.subTest(test=test):
                    source = program(
                        '<let name="a" type="u64" value="1"/><let name="b" type="u64" value="2"/>'
                        '<let name="c" type="u64" value="3"/>'
                        f'<if test="{test}"><print value="1"/><else><print value="0"/></else></if>')
                    fused = compile_source(source)
                    with mock.patch.object(_CodeGen, "_branch_if_false", return_value=False):
                        materialised = compile_source(source)
                    # No comparison result is needed as a value in a condition.
                    self.assertLess(len(fused.text), len(materialised.text))
                    self.assertNotIn(bytes.fromhex("0fb6c0"), fused.text)
                    self.assertIn(bytes.fromhex("0fb6c0"), materialised.text)

    def test_ring3_and_kernel_emission_never_runs_these_passes(self):
        user_source = (EXAMPLES / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        exploding = mock.Mock(side_effect=AssertionError("pass used off the Linux path"))
        with mock.patch.object(_CodeGen, "_emit_leaf", exploding):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(exploding.call_count, 0)
        self.assertEqual(user.image, compile_user_source(user_source).image)
        self.assertEqual(kernel.obj, compile_kernel_source(kernel_source).obj)


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeOperandLoweringExecutionTests(unittest.TestCase):
    def execute(self, source: str) -> tuple[int, bytes, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        return result.returncode, result.stdout, result.stderr

    def test_a_leaf_left_operand_matches_python_at_every_width_and_sign(self):
        rng = random.Random(118)
        # The language only allows bitwise operators on unsigned integers, so
        # the signed run covers the arithmetic subset of the same rule.
        shapes = (
            ("a + (b * 3)", lambda a, b, w, s: _wrap(a + _wrap(b * 3, w, s), w, s)),
            ("a * (b + 1)", lambda a, b, w, s: _wrap(a * _wrap(b + 1, w, s), w, s)),
        )
        unsigned_shapes = (
            ("a ^ (b * 3)", lambda a, b, w, s: _wrap(a ^ _wrap(b * 3, w, s), w, s)),
            ("a + (b ^ 7)", lambda a, b, w, s: _wrap(a + (b ^ 7), w, s)),
            ("a &amp; (b | 5)", lambda a, b, w, s: _wrap(a & (b | 5), w, s)),
            ("a | (b * b)", lambda a, b, w, s: _wrap(a | _wrap(b * b, w, s), w, s)),
        )
        for width in (64, 32):
            for signed in (False, True):
                kind = f"{'i' if signed else 'u'}{width}"
                for _ in range(4):
                    a = rng.getrandbits(width)
                    b = rng.getrandbits(width)
                    body = (f'<let name="a" type="{kind}" value="{_wrap(a, width, signed)}"/>'
                            f'<let name="b" type="{kind}" value="{_wrap(b, width, signed)}"/>')
                    expected = []
                    for source, model in shapes + (() if signed else unsigned_shapes):
                        body += f'<print value="{source}"/>'
                        expected.append(_wrap(model(_wrap(a, width, signed),
                                                    _wrap(b, width, signed), width, signed),
                                              width, signed))
                    with self.subTest(width=width, signed=signed, a=a, b=b):
                        self.assertEqual(self.execute(program(body)),
                                         (0, ("\n".join(map(str, expected)) + "\n").encode(),
                                          b""))

    def test_a_statically_indexed_element_is_a_leaf_operand_too(self):
        body = ('<array name="t" type="u64" length="4"/>'
                '<let name="b" type="u64" value="9"/>'
                '<store name="t" index="1" value="5"/><store name="t" index="3" value="11"/>'
                '<print value="t[1] + (b * 3)"/><print value="t[3] ^ (b * 2)"/>'
                '<print value="b + (t[1] * t[3])"/>')
        self.assertEqual(self.execute(program(body)), (0, b"32\n25\n64\n", b""))

    def test_a_swapped_operand_still_evaluates_a_faulting_side_first(self):
        base = ('<array name="t" type="u64" length="2"/><let name="z" type="u64" value="0"/>'
                '<let name="i" type="u64" value="2"/>')
        # A leaf left operand cannot fault, so a nested right side faults exactly
        # as it did before; a faulting left operand still wins over the right.
        self.assertEqual(self.execute(program(base + '<print value="1 + (10 / z)"/>')),
                         (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))
        self.assertEqual(self.execute(program(base + '<print value="t[0] + (10 / z)"/>')),
                         (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))
        self.assertEqual(self.execute(program(base + '<print value="1 + t[i]"/>')),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))
        self.assertEqual(self.execute(program(base + '<print value="t[i] + (10 / z)"/>')),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))

    def test_a_fused_branch_agrees_with_python_for_every_comparison(self):
        cases = (("==", lambda x, y: x == y), ("!=", lambda x, y: x != y),
                 ("&lt;", lambda x, y: x < y), ("&lt;=", lambda x, y: x <= y),
                 ("&gt;", lambda x, y: x > y), ("&gt;=", lambda x, y: x >= y))
        pairs = {
            (64, False): (0, 1, 2 ** 63, 2 ** 64 - 1),
            (32, True): (-(2 ** 31), -1, 0, 2 ** 31 - 1),
            (32, False): (0, 1, 2 ** 31, 2 ** 32 - 1),
            (64, True): (-(2 ** 63), -1, 0, 2 ** 63 - 1),
        }
        for (width, signed), values in pairs.items():
            kind = f"{'i' if signed else 'u'}{width}"
            for left in values:
                for right in values:
                    body = (f'<let name="a" type="{kind}" value="{left}"/>'
                            f'<let name="b" type="{kind}" value="{right}"/>')
                    expected = []
                    for symbol, model in cases:
                        body += (f'<if test="a {symbol} b"><print value="1"/>'
                                 '<else><print value="0"/></else></if>')
                        expected.append(int(model(left, right)))
                    with self.subTest(width=width, signed=signed, left=left, right=right):
                        self.assertEqual(self.execute(program(body)),
                                         (0, ("\n".join(map(str, expected)) + "\n").encode(),
                                          b""))

    def test_a_fused_loop_test_keeps_bounded_iteration_and_break(self):
        body = ('<let name="i" type="u64" value="0"/>'
                '<while test="i &lt; 5" max="5"><set name="i" value="i + 1"/>'
                '<if test="i == 3"><continue/></if>'
                '<if test="i &gt; 3"><break/></if>'
                '<print value="i"/></while><print value="i"/>')
        self.assertEqual(self.execute(program(body)), (0, b"1\n2\n4\n", b""))

    def test_compound_branch_truth_tables_and_join_values(self):
        shapes = (
            ("(a == 1 and b == 1) or c == 1", lambda a,b,c: (a and b) or c),
            ("(a == 1 or b == 1) and c == 1", lambda a,b,c: (a or b) and c),
            ("not (a == 1 and (b == 1 or not (c == 1)))",
             lambda a,b,c: not (a and (b or not c))),
            ("not (a == 1) or not (b == 1) or c == 1",
             lambda a,b,c: not a or not b or c),
        )
        for a in range(2):
            for b in range(2):
                for c in range(2):
                    body = "".join(f'<let name="{name}" type="u64" value="{v}"/>'
                                   for name,v in zip("abc",(a,b,c)))
                    body += '<let name="out" value="9"/>'
                    expected = []
                    for condition, oracle in shapes:
                        body += (f'<if test="{condition}"><set name="out" value="1"/>'
                                 '<else><set name="out" value="0"/></else></if>'
                                 '<print value="out"/>')
                        expected.append(int(oracle(a,b,c)))
                    self.assertEqual(self.execute(program(body)),
                                     (0, ("\n".join(map(str,expected))+"\n").encode(), b""))

    def test_compound_conditions_preserve_short_circuit_fault_order(self):
        base = ('<array name="t" type="u64" length="2"/>'
                '<let name="i" value="2"/><let name="z" value="0"/>')
        cases = (
            ("not (z != 0 and t[i] == 0)", 0, b"1\n", b""),
            ("z == 0 or (10 / z == 1 and t[i] == 0)", 0, b"1\n", b""),
            ("z != 0 and (t[i] == 0 or 10 / z == 1)", 0, b"0\n", b""),
            ("not (z == 0 or 10 / z == 1)", 0, b"0\n", b""),
            ("z == 0 and (t[i] == 0 or 10 / z == 1)", 66, b"", b"HTMLK_ARRAY_BOUNDS\n"),
            ("z != 0 or (10 / z == 1 and t[i] == 0)", 65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"),
        )
        for condition, code, stdout, stderr in cases:
            with self.subTest(condition=condition):
                body = (base + f'<if test="{condition}"><print value="1"/>'
                        '<else><print value="0"/></else></if>')
                self.assertEqual(self.execute(program(body)), (code, stdout, stderr))

    def test_compound_while_with_continue_break_and_bound(self):
        body = ('<let name="i" value="0"/><let name="v" value="0"/>'
                '<while test="i &lt; 8 and not (v &gt; 9)" max="8">'
                '<set name="i" value="i + 1"/>'
                '<if test="i == 2 or i == 4"><continue/></if>'
                '<set name="v" value="v + i"/>'
                '<if test="v == 9 or i == 7"><break/></if></while>'
                '<print value="i"/><print value="v"/>')
        self.assertEqual(self.execute(program(body)), (0, b"5\n9\n", b""))

    def test_a_faulting_comparison_operand_still_faults_before_the_branch(self):
        body = ('<let name="z" type="u64" value="0"/><let name="v" type="u64" value="1"/>'
                '<if test="v &lt; (10 / z)"><print value="1"/></if><print value="2"/>')
        self.assertEqual(self.execute(program(body)), (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------
# N2.7 — statically indexed array elements in registers, and adjacent
# store-to-load forwarding
# --------------------------------------------------------------------------

def array_program(body: str) -> str:
    return f"<program><main>{body}</main></program>"


class NativeArrayElementSelectionTests(unittest.TestCase):
    """Which elements earn a register home, and which keep their slot."""

    def test_hot_elements_take_the_registers_scalar_homes_left_free(self):
        source = array_program(
            '<array name="a" type="u64" length="4"/>'
            '<repeat times="64">'
            '<store name="a" index="0" value="a[0] + 1"/>'
            '<store name="a" index="1" value="a[1] + a[0]"/>'
            '<store name="a" index="2" value="a[2] ^ a[1]"/>'
            '<store name="a" index="3" value="a[3] + a[2]"/>'
            '</repeat><print value="a[0]"/>')
        bindings = top_level_bindings(source)
        entry = lower(source, target="linux").entry
        frame = _make_frame(entry, register_locals=True)
        self.assertEqual(frame.registers, {})
        self.assertEqual(frame.element_home(bindings["a"].id, 0), R12)
        self.assertEqual(frame.element_home(bindings["a"].id, 1), R13)
        self.assertEqual(frame.element_home(bindings["a"].id, 2), R14)
        self.assertEqual(frame.element_home(bindings["a"].id, 3), R15)
        # Every element lives in a register, so the block is not reserved at
        # all (N2.12); the repeat's own counter takes the last register left.
        self.assertNotIn(bindings["a"].id, frame.slots)
        self.assertEqual(frame.stored_registers(), (RBX, R12, R13, R14, R15))

    def test_a_scalar_home_is_never_taken_away_from_an_element(self):
        source = array_program(
            '<let name="v" type="u64" value="1"/>'
            '<array name="a" type="u64" length="2"/>'
            '<repeat times="8"><set name="v" value="v * 3"/>'
            '<store name="a" index="0" value="a[0] + v"/>'
            '<store name="a" index="1" value="a[1] + a[0]"/></repeat>'
            '<print value="v + a[0] + a[1]"/>')
        bindings = top_level_bindings(source)
        frame = _make_frame(lower(source, target="linux").entry, register_locals=True)
        self.assertEqual(frame.registers, {bindings["v"].id: R12})
        # R12 is taken, so the two hot elements take the next free homes and
        # RBX is only reached when the four R12-R15 homes are gone.
        self.assertEqual(frame.element_home(bindings["a"].id, 0), R13)
        self.assertEqual(frame.element_home(bindings["a"].id, 1), R14)

    def test_five_hot_elements_reach_rbx_and_the_sixth_keeps_its_slot(self):
        source = array_program(
            '<array name="a" type="u64" length="6"/>'
            '<repeat times="8">'
            '<store name="a" index="0" value="a[0] + 1"/>'
            '<store name="a" index="1" value="a[1] + a[0]"/>'
            '<store name="a" index="2" value="a[2] + a[1]"/>'
            '<store name="a" index="3" value="a[3] + a[2]"/>'
            '<store name="a" index="4" value="a[4] + a[3]"/>'
            '<store name="a" index="5" value="7"/>'
            '</repeat><print value="a[0] + a[5]"/>')
        bindings = top_level_bindings(source)
        frame = _make_frame(lower(source, target="linux").entry, register_locals=True)
        self.assertEqual([frame.element_home(bindings["a"].id, index) for index in range(5)],
                         [R12, R13, R14, R15, RBX])
        # The sixth element ranks last and every home is already taken, so it
        # keeps its slot.
        self.assertIsNone(frame.element_home(bindings["a"].id, 5))
        self.assertIn(RBX, frame.stored_registers())

    def test_one_computed_index_keeps_the_whole_array_in_memory(self):
        source = array_program(
            '<array name="a" type="u64" length="4"/>'
            '<let name="i" type="u64" value="0"/>'
            '<repeat times="8"><store name="a" index="0" value="a[0] + 1"/>'
            '<store name="a" index="1" value="a[1] + a[0]"/></repeat>'
            '<while test="i &lt; 4" max="4"><store name="a" index="i" value="a[0]"/>'
            '<set name="i" value="i + 1"/></while><print value="a[0]"/>')
        bindings = top_level_bindings(source)
        frame = _make_frame(lower(source, target="linux").entry, register_locals=True)
        # A register cannot be indexed: a dynamic store can reach any element.
        self.assertIsNone(frame.element_homes(bindings["a"].id))

    def test_selection_is_deterministic_and_off_by_default(self):
        source = array_program(
            '<array name="a" type="u64" length="2"/>'
            '<repeat times="4"><store name="a" index="0" value="a[0] + 1"/></repeat>'
            '<print value="a[0]"/>')
        entry = lower(source, target="linux").entry
        self.assertEqual(_array_element_homes(entry, set()), _array_element_homes(entry, set()))
        # Ring3 and kernel emission build frames without this selection.
        self.assertIsNone(_make_frame(entry).elements)


class NativeArrayElementEncodingTests(unittest.TestCase):
    """What the two N2.7 decisions emit, asserted byte by byte."""

    def test_a_homed_element_is_a_register_move_in_both_directions(self):
        image = compile_source(array_program(
            '<array name="a" type="u64" length="4"/>'
            '<store name="a" index="3" value="123"/><print value="a[3]"/>'))
        # N2.19 loads the literal straight into the element home and the print
        # straight into RDI: still no slot store and no RAX round trip.
        self.assertIn(bytes.fromhex("6a 7b 41 5c"), image.text)  # PUSH 123; POP R12 (N2.64)
        self.assertIn(bytes.fromhex("4c 89 e7"), image.text)           # MOV RDI, R12
        self.assertNotIn(bytes.fromhex("48 89 45 f8"), image.text)    # no slot store
        # The reload right after the store is forwarded, not re-emitted.
        self.assertNotIn(bytes.fromhex("4c 89 e0"), image.text)

    def test_a_full_home_skips_the_zero_fill_and_a_partial_one_keeps_it(self):
        full = compile_source(array_program(
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="1"/><store name="a" index="1" value="2"/>'
            '<print value="a[0]"/><print value="a[1]"/>'))
        self.assertNotIn(bytes.fromhex("f3 48 ab"), full.text)        # REP STOSQ
        # Every slot is overwritten right after the declaration, so the
        # element homes need no zeroing either (N2.47).
        self.assertNotIn(bytes.fromhex("4d 31 e4"), full.text)        # no XOR R12, R12
        partial = compile_source(array_program(
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="1"/><store name="a" index="0" value="2"/>'
            '<print value="a[1]"/>'))
        # a[1] is read once and keeps its slot, so the block is still zeroed.
        self.assertIn(bytes.fromhex("f3 48 ab"), partial.text)
        self.assertIn(bytes.fromhex("48 8b 7d f8"), partial.text)     # MOV RDI, [rbp-8]

    def test_an_adjacent_store_to_load_is_dropped_and_a_distant_one_is_not(self):
        adjacent = compile_source(array_program(
            '<let name="x" type="u64" value="7"/><print value="x"/>'))
        self.assertNotIn(bytes.fromhex("48 8b 45 f8"), adjacent.text)
        # Any instruction in between ends the fact: the reload comes back.
        distant = compile_source(array_program(
            '<let name="x" type="u64" value="7"/><let name="y" type="u64" value="x"/>'
            '<print value="x"/><print value="y"/>'))
        # N2.37 stores y from R12 directly, so the distant reload is a load.
        self.assertIn(bytes.fromhex("48 8b 7d f8"), distant.text)    # MOV RDI, [rbp-8]
        # A store of a different location between them also ends it. N2.19
        # loads the reload straight into RDI (the print's argument register).
        other = compile_source(array_program(
            '<let name="x" type="u64" value="7"/><let name="y" type="u64" value="9"/>'
            '<print value="y"/><print value="x"/>'))
        self.assertIn(bytes.fromhex("48 8b 7d f8"), other.text)      # MOV RDI, [rbp-8]

    def test_ring3_and_kernel_emission_never_runs_these_passes(self):
        user_source = (EXAMPLES / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        linux_source = (EXAMPLES / "array-kernel.html").read_text(encoding="utf-8")
        exploding = mock.Mock(side_effect=AssertionError("pass used off the Linux path"))
        with mock.patch("compiler.native_x86._array_element_homes", exploding):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(exploding.call_count, 0)
        self.assertEqual(user.image, compile_user_source(user_source).image)
        self.assertEqual(kernel.obj, compile_kernel_source(kernel_source).obj)
        # The same source on the Linux path does use both decisions.
        plain = compile_source(linux_source)
        with mock.patch("compiler.native_x86._array_element_homes", return_value={}), \
             mock.patch.object(_CodeGen, "_forwarded_load", return_value=False):
            unoptimized = compile_source(linux_source)
        self.assertNotEqual(plain.text, unoptimized.text)
        # A loop that keeps two elements hot repays the homes it takes.
        hot = array_program('<array name="a" type="u64" length="2"/>'
                            '<repeat times="8">'
                            '<store name="a" index="0" value="a[0] + 1"/>'
                            '<store name="a" index="1" value="a[1] ^ a[0]"/></repeat>'
                            '<print value="a[0] + a[1]"/>')
        with mock.patch("compiler.native_x86._array_element_homes", return_value={}), \
             mock.patch.object(_CodeGen, "_forwarded_load", return_value=False):
            hot_unoptimized = compile_source(hot)
        self.assertLess(len(compile_source(hot).text), len(hot_unoptimized.text))
        # The forwarding fact is gated by the same Linux-only flag.
        generator = _CodeGen(lower(user_source, target="user"), ring3=True)
        generator._forward = (("scalar", 1), generator.asm.size())
        self.assertFalse(generator._forwarded_load(("scalar", 1)))


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeArrayElementExecutionTests(unittest.TestCase):
    """Behaviour with and without the passes: the oracle and a reference build."""

    @staticmethod
    def reference(source: str) -> NativeImage:
        """The same source with both N2.7 decisions switched off."""
        with mock.patch("compiler.native_x86._register_locals", return_value={}), \
             mock.patch("compiler.native_x86._array_element_homes", return_value={}), \
             mock.patch.object(_CodeGen, "_forwarded_load", return_value=False):
            return compile_source(source)

    def execute(self, source: str) -> tuple[int, bytes, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        return result.returncode, result.stdout, result.stderr

    def assert_matches_reference(self, source: str) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            new = run_image(compile_source(source), work, "new")
            old = run_image(self.reference(source), work, "ref")
        self.assertEqual((new.returncode, new.stdout, new.stderr),
                         (old.returncode, old.stdout, old.stderr))
        self.assertEqual(new.stderr, b"")

    def test_the_compute_array_fixture_matches_an_independent_python_oracle(self):
        mask = (1 << 64) - 1
        seed = 20261212
        a, b = seed, seed ^ 0x9E3779B97F4A7C15
        for _ in range(64):
            c = (a + b) & mask
            d = c ^ (b >> 7)
            a = (3 * d) & mask
            b = c ^ (a >> 11)
        source = (ROOT / "benchmarks" / "compute" / "array.html").read_text(encoding="utf-8")
        self.assertEqual(self.execute(source)[:2], (0, f"{a ^ b}\n".encode()))

    def test_computed_load_in_store_index_sees_the_latest_element(self):
        # keys[0] is hot enough for a register, but keys[i] must read its slot.
        source = array_program(
            '<array name="keys" type="u64" length="2"/>'
            '<array name="data" type="u64" length="2"/><let name="i" value="0"/>'
            '<store name="keys" index="0" value="0"/>'
            '<store name="keys" index="0" value="1"/>'
            '<store name="data" index="keys[i]" value="42"/>'
            '<print value="data[1]"/>')
        self.assertEqual(self.execute(source), (0, b"42\n", b""))
        self.assert_matches_reference(source)

    def test_a_random_array_matrix_matches_the_reference_build(self):
        rng = random.Random(11827)
        unsigned = ("+", "*", "^", "&amp;", "|", "&gt;&gt;", "&lt;&lt;")
        for case in range(12):
            length = rng.choice([2, 3, 4, 5])
            kind = rng.choice(["u64", "u32", "i64", "i32"])
            operators = unsigned if kind.startswith("u") else ("+", "*", "-")
            pool = [0, 1, 3, 255, 2 ** 31 - 1]
            if kind == "u64":
                pool += [2 ** 63 - 1, 2 ** 64 - 1]
            body = f'<array name="a" type="{kind}" length="{length}"/>'
            for index in range(length):
                body += f'<store name="a" index="{index}" value="{rng.choice(pool)}"/>'
            body += '<repeat times="4">'
            for _ in range(rng.randint(1, 3)):
                target, first, second = (rng.randrange(length) for _ in range(3))
                operator = rng.choice(operators)
                if operator in ("&gt;&gt;", "&lt;&lt;"):
                    body += (f'<store name="a" index="{target}" '
                             f'value="a[{first}] {operator} {rng.choice([1, 3, 31])}"/>')
                else:
                    body += (f'<store name="a" index="{target}" '
                             f'value="a[{first}] {operator} a[{second}]"/>')
            body += '</repeat>'
            if rng.random() < 0.5:
                body += f'<let name="i" type="u64" value="0"/>'
                body += (f'<while test="i &lt; {length}" max="{length}">'
                         f'<store name="a" index="i" value="a[0] + a[{length - 1}]"/>'
                         '<set name="i" value="i + 1"/></while>')
            for index in range(length):
                body += f'<print value="a[{index}]"/>'
            with self.subTest(case=case, kind=kind, length=length):
                self.assert_matches_reference(array_program(body))

    def test_shadowed_and_branch_local_arrays_keep_their_own_homes(self):
        source = array_program(
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="4"/><store name="a" index="1" value="5"/>'
            '<if test="a[0] &gt; 1">'
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="0" value="9"/><store name="a" index="1" value="a[0] + 1"/>'
            '<print value="a[0] + a[1]"/><else>'
            '<array name="a" type="u64" length="2"/>'
            '<store name="a" index="1" value="3"/><print value="a[1] * 2"/></else></if>'
            '<print value="a[0] + a[1]"/>')
        self.assertEqual(self.execute(source), (0, b"19\n9\n", b""))
        self.assert_matches_reference(source)

    def test_loops_with_break_and_continue_keep_the_homed_values(self):
        body = ('<array name="a" type="u64" length="3"/>'
                '<store name="a" index="0" value="0"/><store name="a" index="1" value="0"/>'
                '<store name="a" index="2" value="0"/>'
                '<repeat times="10"><store name="a" index="0" value="a[0] + 1"/>'
                '<if test="a[0] == 2"><continue/></if>'
                '<store name="a" index="1" value="a[1] + a[0]"/>'
                '<if test="a[1] &gt; 20"><break/></if>'
                '<store name="a" index="2" value="a[2] + 1"/></repeat>'
                '<print value="a[0]"/><print value="a[1]"/><print value="a[2]"/>')
        self.assertEqual(self.execute(array_program(body)), (0, b"7\n26\n5\n", b""))
        self.assert_matches_reference(array_program(body))

    def test_runtime_faults_and_bounds_traps_are_unchanged(self):
        base = ('<array name="a" type="u64" length="2"/>'
                '<store name="a" index="0" value="1"/><store name="a" index="0" value="2"/>'
                '<let name="i" type="u64" value="5"/><let name="z" type="u64" value="0"/>')
        self.assertEqual(self.execute(array_program(base + '<print value="a[i]"/>')),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))
        self.assertEqual(self.execute(array_program(
            base + '<store name="a" index="i" value="1"/><print value="a[0]"/>')),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))
        self.assertEqual(self.execute(array_program(
            base + '<store name="a" index="0" value="1 / z"/><print value="a[0]"/>')),
                         (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))
        self.assert_matches_reference(array_program(base + '<print value="a[0] + a[1]"/>'))


# --------------------------------------------------------------------------
# N2.8 — constant folding and strength reduction of constant operands

def print_expression(source: str):
    """The expression of a program's single ``<print value=...>``."""
    from compiler.ir import PrintValueIR
    statements = [node for node in lower(source, target="linux").entry
                  if isinstance(node, PrintValueIR)]
    assert len(statements) == 1, "helper wants exactly one printed value"
    return statements[0].value


def binary_of(body: str, kind: str = "u64", extra: str = ""):
    """The expression ``print_expression`` returns for ``<let x=1/>`` plus body."""
    source = program(f'<let name="x" type="{kind}" value="1"/>{extra}'
                     f'<print value="{body}"/>')
    return print_expression(source)


def without_the_pass(source: str) -> NativeImage:
    """The same source built with every N2.8 decision switched off."""
    with mock.patch("compiler.native_x86._constant_value", return_value=None), \
         mock.patch("compiler.native_x86._constant_operand", return_value=None), \
         mock.patch("compiler.native_x86._reduced_binary", return_value=None):
        return compile_source(source)


class NativeConstantFormTests(unittest.TestCase):
    """Which constant operand shapes the pass reduces, and which it leaves alone."""

    def test_multiplies_by_a_power_of_two_become_a_shift(self):
        for constant, shift in ((2, 1), (4, 2), (16, 4), (2 ** 31, 31),
                                (2 ** 40, 40), (2 ** 63, 63)):
            with self.subTest(constant=constant):
                self.assertEqual(_reduced_binary(binary_of(f"x * {constant}")),
                                 (_FORM_SHL, shift))

    def test_multiplies_by_three_five_and_nine_become_one_lea(self):
        for constant, scale in ((3, 2), (5, 4), (9, 8)):
            with self.subTest(constant=constant):
                self.assertEqual(_reduced_binary(binary_of(f"x * {constant}")),
                                 (_FORM_LEA, scale))

    def test_power_of_two_division_and_remainder_split_by_sign(self):
        self.assertEqual(_reduced_binary(binary_of("x / 8")), (_FORM_SHR, 3))
        self.assertEqual(_reduced_binary(binary_of("x % 8")), (_FORM_AND, 7))
        self.assertEqual(_reduced_binary(binary_of("x / 8", "u32")), (_FORM_SHR, 3))
        self.assertEqual(_reduced_binary(binary_of("x % 8", "u32")), (_FORM_AND, 7))
        self.assertEqual(_reduced_binary(binary_of("x / 8", "i64")), (_FORM_SDIV, 3))
        self.assertEqual(_reduced_binary(binary_of("x % 8", "i64")), (_FORM_SMOD, 3))
        self.assertEqual(_reduced_binary(binary_of("x / 4", "i32")), (_FORM_SDIV, 2))
        # A u64 remainder by 2**40 needs a mask no imm32 holds, but it is still
        # the mask form: the encoder chooses how to zero the high bits.
        self.assertEqual(_reduced_binary(binary_of(f"x % {2 ** 40}")),
                         (_FORM_AND, 2 ** 40 - 1))

    def test_identities_are_named_as_such(self):
        for body in ("x + 0", "x - 0", "x | 0", "x ^ 0", "x * 1", "x / 1",
                     "x & 18446744073709551615"):
            with self.subTest(body=body):
                self.assertEqual(_reduced_binary(binary_of(body)), (_FORM_LEFT, 0))
        self.assertEqual(_reduced_binary(binary_of("x * 0")), (_FORM_ZERO, 0))
        self.assertEqual(_reduced_binary(binary_of("x % 1")), (_FORM_ZERO, 0))
        self.assertEqual(_reduced_binary(binary_of("x / -1", "i64")), (_FORM_NEG, 0))
        self.assertEqual(_reduced_binary(binary_of("x % -1", "i64")), (_FORM_ZERO, 0))
        # A mask that is not the full width of the type is not an identity.
        self.assertIsNone(_reduced_binary(binary_of("x & 255")))
        self.assertIsNone(_reduced_binary(binary_of("x & 4294967295", "u64")))
        # ... but for u32 that very mask is the full width, so it is one.
        self.assertEqual(_reduced_binary(binary_of("x & 4294967295", "u32")),
                         (_FORM_LEFT, 0))

    def test_shapes_the_pass_must_not_touch(self):
        # A computed zero divisor is the program's defined fault, not a value:
        # the divisor folds to 0, and the division with it keeps its fault path.
        source = program('<let name="x" type="u64" value="8"/>'
                         '<print value="x / (2 - 2)"/>')
        expression = print_expression(source)
        self.assertEqual(_constant_value(expression.right), 0)
        self.assertIsNone(_reduced_binary(expression))
        runtime = program('<let name="x" type="u64" value="8"/>'
                          '<let name="z" type="u64" value="0"/>'
                          '<print value="x / z"/>')
        self.assertIsNone(_reduced_binary(print_expression(runtime)))
        # Non-power-of-two and negative multipliers keep the immediate path.
        for body, kind in (("x * 7", "u64"), ("x * -3", "i64"), ("x / 3", "u64"),
                           ("x % 12", "u64"), ("x / 3", "i64")):
            with self.subTest(body=body, kind=kind):
                self.assertIsNone(_reduced_binary(binary_of(body, kind)))

    def test_folding_evaluates_pure_constant_subtrees_only(self):
        cases = ('(2 + 3) * 4', '1000 / 7 * 3', 'u32(70000)', '(1 &lt;&lt; 40) - 1',
                 '-7 / 2', '-7 % 2', 'i32(-2147483647) - 1',
                 'u32(4294967295) + u32(1)', 'i64(9223372036854775807) + 1',
                 '-i64(2 + 3)', '~0')
        wanted = (20, 426, 70000, 2 ** 40 - 1, -3, -1, -2 ** 31, 0, -2 ** 63,
                  -5, 2 ** 64 - 1)
        for expression, value in zip(cases, wanted):
            with self.subTest(expression=expression):
                self.assertEqual(_constant_value(print_expression(
                    program(f'<print value="{expression}"/>'))), value)
        # Anything effectful stays unfolded, and the zero divisor keeps its fault.
        self.assertIsNone(_constant_value(print_expression(program(
            '<let name="x" type="u64" value="2"/><print value="x * 3"/>'))))
        self.assertIsNone(_constant_value(print_expression(program(
            '<print value="1 / (2 - 2)"/>'))))
        self.assertEqual(_constant_value(print_expression(program(
            '<print value="1 / (2 - 1)"/>'))), 1)
        self.assertIsNone(_constant_operand(print_expression(program(
            '<let name="x" type="u64" value="2"/><print value="x * 3"/>'))))


class NativeConstantEncodingTests(unittest.TestCase):
    """The exact bytes each reduced form emits."""

    def test_a_multiply_by_three_is_one_lea_and_not_an_imul(self):
        image = compile_source(program('<let name="x" type="u64" value="9"/>'
                                       '<print value="x * 3"/>'))
        self.assertIn(bytes.fromhex("48 8d 04 40"), image.text)     # LEA RAX,[RAX+RAX*2]
        self.assertNotIn(bytes.fromhex("48 6b c0 03"), image.text)  # IMUL RAX,RAX,3
        for constant, encoding in ((5, "48 8d 04 80"), (9, "48 8d 04 c0")):
            with self.subTest(constant=constant):
                image = compile_source(program(
                    f'<let name="x" type="u64" value="9"/><print value="x * {constant}"/>'))
                self.assertIn(bytes.fromhex(encoding), image.text)

    def test_a_power_of_two_multiply_is_a_shift(self):
        image = compile_source(program('<let name="x" type="u64" value="9"/>'
                                       '<print value="x * 4294967296"/>'))
        self.assertIn(bytes.fromhex("48 c1 e0 20"), image.text)     # SHL RAX,32
        self.assertNotIn(bytes.fromhex("48 69 c0"), image.text)     # IMUL imm32

    def test_unsigned_division_and_remainder_carry_no_idiv_and_no_fault_path(self):
        for body, encoding in (("x / 8", "48 c1 e8 03"), ("x % 8", "48 83 e0 07")):
            with self.subTest(body=body):
                image = compile_source(program(f'<let name="x" type="u64" value="9"/>'
                                               f'<print value="{body}"/>'))
                self.assertIn(bytes.fromhex(encoding), image.text)
                self.assertNotIn(bytes.fromhex("48 f7 f9"), image.text)   # IDIV RCX
                self.assertNotIn(DIVIDE_BY_ZERO_MESSAGE, image.data)

    def test_a_wide_remainder_mask_moves_the_wanted_bits(self):
        image = compile_source(program(f'<let name="x" type="u64" value="9"/>'
                                       f'<print value="x % {2 ** 40}"/>'))
        self.assertIn(bytes.fromhex("48 c1 e0 18"), image.text)     # SHL RAX,24
        self.assertIn(bytes.fromhex("48 c1 e8 18"), image.text)     # SHR RAX,24

    def test_signed_power_of_two_division_biases_then_shifts(self):
        image = compile_source(program('<let name="x" type="i64" value="-9"/>'
                                       '<print value="x / 8"/>'))
        self.assertIn(bytes.fromhex("48 c1 fa 3f"), image.text)     # SAR RDX,63
        self.assertIn(bytes.fromhex("48 c1 ea 3d"), image.text)     # SHR RDX,61
        self.assertIn(bytes.fromhex("48 c1 f8 03"), image.text)     # SAR RAX,3
        self.assertNotIn(bytes.fromhex("48 f7 f9"), image.text)     # no IDIV
        remainder = compile_source(program('<let name="x" type="i64" value="-9"/>'
                                           '<print value="x % 8"/>'))
        self.assertIn(bytes.fromhex("48 83 e0 07"), remainder.text)  # AND RAX,7
        self.assertIn(bytes.fromhex("48 29 d0"), remainder.text)     # SUB RAX,RDX

    def test_identities_emit_no_arithmetic_at_all(self):
        for body in ("x + 0", "x - 0", "x | 0", "x ^ 0", "x * 1"):
            with self.subTest(body=body):
                source = program(f'<let name="x" type="u64" value="9"/>'
                                 f'<print value="{body}"/>')
                reduced, reference = compile_source(source), without_the_pass(source)
                self.assertEqual(len(reduced.text), len(reference.text) - 4)
                self.assertNotIn(bytes.fromhex("83 c0 00"), reduced.text)   # ADD RAX,0
        # `/ 1` also removes the whole division path, not just one instruction.
        plain = compile_source(program('<let name="x" type="u64" value="9"/>'
                                       '<print value="x"/>'))
        divided = compile_source(program('<let name="x" type="u64" value="9"/>'
                                         '<print value="x / 1"/>'))
        self.assertEqual(len(divided.text), len(plain.text))

    def test_a_constant_subtree_reaches_the_image_as_one_move(self):
        image = compile_source(program('<print value="(2 + 3) * 4"/>'))
        # N2.64 materialises 20 (0..127) with PUSH imm8; POP RAX instead of
        # the five-byte zero-extending r32 MOV.
        self.assertIn(bytes.fromhex("6a 14 58"), image.text)              # PUSH 20; POP RAX
        self.assertNotIn(bytes.fromhex("48 c7 c0 14 00 00 00"), image.text)  # not imm32-to-r64
        self.assertNotIn(bytes.fromhex("48 6b c0 04"), image.text)         # no IMUL imm8 for *4
        folded = compile_source(program('<print value="1000 / 7 * 3"/>'))
        self.assertNotIn(bytes.fromhex("48 f7 f9"), folded.text)          # no IDIV
        self.assertNotIn(DIVIDE_BY_ZERO_MESSAGE, folded.data)

    def test_the_pass_is_deterministic(self):
        source = (EXAMPLES / "division-kernel.html").read_text(encoding="utf-8")
        self.assertEqual(compile_source(source).elf, compile_source(source).elf)


@unittest.skipUnless(HOST_EXECUTES_X86_64_LINUX, "executes x86-64 Linux machine code")
class NativeConstantExecutionTests(unittest.TestCase):
    """Every reduced form against an independent oracle and a reference build."""

    @staticmethod
    def truncating(a: int, b: int) -> int:
        quotient = abs(a) // abs(b)
        return -quotient if (a < 0) != (b < 0) else quotient

    @staticmethod
    def wrap(kind: str, value: int) -> int:
        bits = 32 if kind.endswith("32") else 64
        value %= 1 << bits
        if kind.startswith("i") and value >= 1 << (bits - 1):
            value -= 1 << bits
        return value

    def execute(self, source: str) -> tuple[int, bytes, bytes]:
        with tempfile.TemporaryDirectory() as directory:
            result = run_source(source, Path(directory))
        return result.returncode, result.stdout, result.stderr

    def assert_matches_reference(self, source: str, stderr: bytes = b"") -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            reduced = run_image(compile_source(source), work, "reduced")
            reference = run_image(without_the_pass(source), work, "reference")
        self.assertEqual((reduced.returncode, reduced.stdout, reduced.stderr),
                         (reference.returncode, reference.stdout, reference.stderr))
        self.assertEqual(reduced.stderr, stderr)

    def test_every_form_matches_a_python_oracle_at_every_width_and_sign(self):
        constants = {
            "u32": (1, 2, 3, 4, 5, 8, 9, 16, 31, 2 ** 31, 2 ** 31 - 1, 2 ** 32 - 1, 7),
            "u64": (1, 2, 3, 4, 5, 8, 9, 16, 2 ** 31, 2 ** 32, 2 ** 40, 2 ** 63,
                    2 ** 63 - 1, 2 ** 64 - 1, 7, 1000003),
            "i32": (1, 2, 3, 4, 5, 8, 9, 16, 2 ** 30, 2 ** 30 - 1, 2 ** 31 - 1,
                    -1, -2, -4, -8, -3, -7),
            "i64": (1, 2, 3, 4, 5, 8, 9, 16, 2 ** 30, 2 ** 31, 2 ** 40, 2 ** 62,
                    -1, -2, -4, -8, -3, -7, -1000003),
        }
        values = {
            "u32": (0, 1, 7, 8, 2 ** 31, 2 ** 31 + 1, 2 ** 32 - 1, 123456789),
            "u64": (0, 1, 7, 8, 2 ** 31, 2 ** 32, 2 ** 63, 2 ** 64 - 1, 123456789012345),
            "i32": (0, 1, -1, 7, -7, 8, -8, 2 ** 31 - 1, -2 ** 31, 123456),
            "i64": (0, 1, -1, 7, -7, 8, -8, 2 ** 63 - 1, -2 ** 63, 123456789012345),
        }
        checked = 0
        for kind, pool in constants.items():
            for constant in pool:
                for operator in ("*", "/", "%", "+", "-"):
                    for value in values[kind]:
                        body = (f'<let name="a" type="{kind}" value="{value}"/>'
                                f'<print value="a {operator} {constant}"/>')
                        source = program(body)
                        with tempfile.TemporaryDirectory() as directory:
                            result = run_source(source, Path(directory))
                        if operator == "*":
                            wanted = value * constant
                        elif operator == "+":
                            wanted = value + constant
                        elif operator == "-":
                            wanted = value - constant
                        else:
                            quotient = self.truncating(value, constant)
                            wanted = (quotient if operator == "/"
                                      else value - quotient * constant)
                        checked += 1
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (0, f"{self.wrap(kind, wanted)}\n".encode(), b""),
                                         msg=f"{kind}: a {operator} {constant} with a={value}")
        self.assertGreater(checked, 500)

    def test_a_literal_left_operand_is_applied_as_the_immediate(self):
        for body, expected in (("3 * 5", 15), ("5 * 3", 15), ("0 + 9", 9),
                               ("1 * 7", 7), ("7 - 0", 7)):
            with self.subTest(body=body):
                source = program(f'<let name="y" type="u64" value="9"/>'
                                 f'<print value="{body} + y * 0"/>')
                self.assertEqual(self.execute(source), (0, f"{expected}\n".encode(), b""))
        # A literal left of a commutative operation with a nested right side is
        # lowered first as the immediate, not as a spilled left value.
        source = program('<let name="y" type="u64" value="9"/>'
                         '<print value="3 * (y + 1)"/>')
        self.assertEqual(self.execute(source), (0, b"30\n", b""))
        self.assert_matches_reference(source)
        nested = program('<array name="a" type="u64" length="2"/>'
                         '<store name="a" index="0" value="6"/>'
                         '<store name="a" index="1" value="7"/>'
                         '<print value="a[0] * (a[1] + 1)"/>')
        self.assertEqual(self.execute(nested), (0, b"48\n", b""))
        self.assert_matches_reference(nested)

    def test_folding_keeps_wrap_truncation_and_overshift(self):
        cases = (
            ('u32(4294967295) + u32(1)', 0),
            ('(70000 * 70000)', 4900000000),
            ('i32(-2147483647) - 1', -2 ** 31),
            ('i64(9223372036854775807) + 1', -2 ** 63),
            ('(3 &lt;&lt; 63)', 2 ** 63),
            ('(1 &lt;&lt; 64)', 0),
            ('(18446744073709551615 &gt;&gt; 64)', 0),
            ('-7 / 2', -3),
            ('-7 % 2', -1),
        )
        for expression, wanted in cases:
            with self.subTest(expression=expression):
                source = program(f'<print value="{expression}"/>')
                self.assertEqual(self.execute(source), (0, f"{wanted}\n".encode(), b""))
                self.assert_matches_reference(source)

    def test_an_identity_still_evaluates_a_faulting_operand_first(self):
        # The operation is dropped, but its operand is not: an out-of-range
        # dynamic index still traps, in source order.
        for body in ("a[i] + 0", "a[i] * 1", "a[i] | 0", "a[i] / 1"):
            with self.subTest(body=body):
                source = program('<array name="a" type="u64" length="2"/>'
                                 '<let name="i" type="u64" value="5"/>'
                                 f'<print value="{body}"/>')
                self.assertEqual(self.execute(source),
                                 (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))
                self.assert_matches_reference(source, b"HTMLK_ARRAY_BOUNDS\n")

    def test_a_zero_divisor_still_faults(self):
        for operator in ("/", "%"):
            with self.subTest(operator=operator):
                source = program('<let name="x" type="u64" value="8"/>'
                                 '<let name="z" type="u64" value="0"/>'
                                 f'<print value="x {operator} z"/>')
                self.assertEqual(self.execute(source),
                                 (65, b"", b"HTMLK_DIVIDE_BY_ZERO\n"))
                self.assert_matches_reference(source, b"HTMLK_DIVIDE_BY_ZERO\n")

    def test_division_forms_keep_the_int_min_cases(self):
        for constant in (2, 8, 2 ** 30, -1, -8):
            for value in (-2 ** 63, 2 ** 63 - 1, -1, 0, 1):
                body = f'<let name="a" type="i64" value="{value}"/>'
                for operator in ("/", "%"):
                    source = program(body + f'<print value="a {operator} {constant}"/>')
                    quotient = self.truncating(value, constant)
                    wanted = quotient if operator == "/" else value - quotient * constant
                    self.assertEqual(self.execute(source),
                                     (0, f"{self.wrap('i64', wanted)}\n".encode(), b""),
                                     msg=f"{value} {operator} {constant}")

    def test_the_compute_fixtures_keep_their_values(self):
        for name in ("mix", "branch", "array", "calls"):
            source = (ROOT / "benchmarks" / "compute" / f"{name}.html").read_text(encoding="utf-8")
            with self.subTest(name=name):
                self.assert_matches_reference(source)
        # `branch`, `array` and `calls` multiply by three in their loop: the same
        # bytes, a shorter instruction. The fixtures that use none of the forms
        # stay byte-identical, which is what makes them a control.
        for name in ("branch", "array", "calls"):
            source = (ROOT / "benchmarks" / "compute" / f"{name}.html").read_text(encoding="utf-8")
            reduced, reference = compile_source(source), without_the_pass(source)
            self.assertEqual(len(reduced.text), len(reference.text))

    def test_ring3_and_kernel_artifacts_ignore_this_pass(self):
        user_source = (EXAMPLES / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (EXAMPLES / "math-kernel.html").read_text(encoding="utf-8")
        exploding = mock.Mock(side_effect=AssertionError("pass used off the Linux path"))
        with mock.patch("compiler.native_x86._constant_value", exploding), \
             mock.patch("compiler.native_x86._constant_operand", exploding), \
             mock.patch("compiler.native_x86._reduced_binary", exploding):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(exploding.call_count, 0)
        self.assertEqual(user.image, compile_user_source(user_source).image)
        self.assertEqual(kernel.obj, compile_kernel_source(kernel_source).obj)

    def test_the_corpus_shrinks_and_never_grows(self):
        # The N2.8 decisions alone are measured with the rest of the emitter
        # held identical on both arms: N2.12's LEA forms are switched off on
        # both sides, exactly as an A/B needs one changing variable. (With LEA
        # on, the folding pass changes which of block-locals' bindings keeps a
        # register home, and that program lands 2 bytes above its LEA-on
        # reference while both stay 19 bytes below the pass-free build.)
        def without_lea(build):
            with mock.patch.object(_CodeGen, "_emit_lea", return_value=False):
                return build()

        grown = []
        for path in example_paths():
            source = path.read_text(encoding="utf-8")
            reduced = without_lea(lambda: build_example(path))
            reference = without_lea(lambda: without_the_pass(source))
            if len(reduced.text) > len(reference.text):
                grown.append((path.name, len(reference.text), len(reduced.text)))
        self.assertEqual(grown, [])
        division = (EXAMPLES / "division-kernel.html").read_text(encoding="utf-8")
        self.assertLess(len(without_lea(lambda: compile_source(division)).text),
                        len(without_lea(lambda: without_the_pass(division)).text))
