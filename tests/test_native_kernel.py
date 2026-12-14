"""N4 kernel object backend (Issue #118): container, relocations and fail-closed rules.

What this proves here (host only, no QEMU, no C toolchain required)
-------------------------------------------------------------------
* ``compiler/native_x86.py --target kernel`` writes a complete, self-consistent
  **relocatable** ELF64 object (``ET_REL``): no program headers, a ``.text``
  that is allocatable and executable, a read-only ``.rodata`` holding every
  literal line, a ``.rela.text`` whose entries are the ``R_X86_64_PC32``
  RIP-relative references the linker must resolve, a ``.symtab`` that defines
  the global ``kernel_main`` the boot runtime calls, and a ``.note.GNU-stack``
  so the link does not ask for an executable stack.
* Every literal is data, not code: the payloads live only in ``.rodata`` and are
  reached by ``LEA rsi,[rip+disp32]``; the four relocated bytes are the only
  place the object defers to the linker.
* The code is the ring-0 program the C path emits: the same seven UART
  ``serial_init`` register writes, text through the QEMU debugcon (``0xe9``)
  and COM1 (``0x3f8``) ports, decimal printing through those ports, the same
  zero-divisor and array-bound markers, and the same QEMU test-exit statuses.
  There is no ``syscall`` and no ``int 0x80`` anywhere in a kernel object.
* Determinism, source provenance, the attestation record and fail-closed
  refusals (wrong target, unknown IR node, over-long literal, and the C-only
  framebuffer channel) are checked with a diagnostic rather than a guess.

What this does NOT prove here
-----------------------------
That a kernel object boots. ``scripts/test_native_kernel.py`` links each object
with the real ``boot/`` runtime into a Limine ISO, boots it in BIOS QEMU and
requires the same debugcon trace and exit status as the generated-C kernel,
including both fault paths and a changed source.
"""
from __future__ import annotations

import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from compiler.ir import Target, lower
from compiler.language import CompileError
from compiler.native_x86 import (
    KERNEL_BACKEND_ID, KERNEL_SYMBOL, KERNEL_TEXT_MAX_BYTES, KernelObjectImage,
    NativeBackendError, build, build_hkex, build_kernel_object,
    compile_kernel_program, compile_kernel_source,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
READELF = shutil.which("readelf")
OBJDUMP = shutil.which("objdump")
LD = shutil.which("ld")
ASSEMBLER = shutil.which("as")

# The examples whose root form is <kernel><onboot>; the same list the QEMU
# proof boots, so host and field evidence cover one corpus.
KERNEL_EXAMPLES = (
    "array-kernel.html", "division-kernel.html", "else-kernel.html",
    "elseif-kernel.html",
    "framebuffer-kernel.html", "functions-kernel.html",
    "human-agent-hello.html", "kernel.html", "m2-exercises-kernel.html",
    "math-kernel.html", "scoped-functions-kernel.html",
    "nested-structs-kernel.html", "signed-bits-kernel.html",
    "structs-kernel.html", "switch-structs-kernel.html", "u32-kernel.html",
    "while-kernel.html",
)

SERIAL_INIT_WRITES = ((0x3F9, 0x00), (0x3FB, 0x80), (0x3F8, 0x03),
                      (0x3F9, 0x00), (0x3FB, 0x03), (0x3FA, 0xC7),
                      (0x3FC, 0x0B))


def kernel_sources() -> list[Path]:
    return [EXAMPLES / name for name in KERNEL_EXAMPLES]


def build_object(path: Path, *, test_exit: bool = True) -> KernelObjectImage:
    return compile_kernel_source(path.read_text(encoding="utf-8"),
                                 test_exit=test_exit)


# --------------------------------------------------------------------------
# An independent reader for the artifact (no backend internals)
# --------------------------------------------------------------------------

def parse_object(obj: bytes) -> dict:
    """Parse the ELF64 object's header, sections, symbols and relocations."""
    assert obj[:4] == b"\x7fELF" and obj[4] == 2 and obj[5] == 1
    (kind, machine, version, entry, phoff, shoff, flags, ehsize, phentsize,
     phnum, shentsize, shnum, shstrndx) = struct.unpack_from("<HHIQQQIHHHHHH", obj, 16)
    headers = [struct.unpack_from("<IIQQQQIIQQ", obj, shoff + index * shentsize)
               for index in range(shnum)]
    shstr = obj[headers[shstrndx][4]:]
    sections = []
    for name, section_type, section_flags, address, offset, size, link, info, \
            alignment, entsize in headers:
        end = shstr.index(b"\x00", name)
        sections.append({
            "name": shstr[name:end].decode("ascii"), "type": section_type,
            "flags": section_flags, "address": address, "offset": offset,
            "size": size, "link": link, "info": info,
            "alignment": alignment, "entsize": entsize,
            "bytes": obj[offset:offset + size],
        })
    by_name = {section["name"]: section for section in sections if section["name"]}
    symtab = by_name[".symtab"]
    strtab = obj[sections[symtab["link"]]["offset"]:]
    symbols = []
    for index in range(symtab["size"] // 24):
        name, info, other, shndx, value, size = struct.unpack_from(
            "<IBBHQQ", symtab["bytes"], index * 24)
        end = strtab.index(b"\x00", name)
        symbols.append({"name": strtab[name:end].decode("ascii"),
                        "info": info, "binding": info >> 4, "type": info & 0xF,
                        "shndx": shndx, "value": value, "size": size})
    rela = by_name[".rela.text"]
    relocations = []
    for index in range(rela["size"] // 24):
        offset, info, addend = struct.unpack_from("<QQq", rela["bytes"], index * 24)
        relocations.append({"offset": offset, "symbol_index": info >> 32,
                            "type": info & 0xFFFFFFFF, "addend": addend})
    return {"header": {"type": kind, "machine": machine, "version": version,
                       "entry": entry, "phoff": phoff, "shoff": shoff,
                       "flags": flags, "ehsize": ehsize, "phentsize": phentsize,
                       "phnum": phnum, "shentsize": shentsize, "shnum": shnum,
                       "shstrndx": shstrndx},
            "sections": sections, "by_name": by_name, "symbols": symbols,
            "relocations": relocations}


def print_payloads(program) -> list[bytes]:
    """The literal lines the checked IR must place in .rodata, in order."""
    payloads = []
    for node in program.statements():
        if type(node).__name__ == "PrintTextIR":
            payloads.append(node.payload)
    return payloads


# --------------------------------------------------------------------------
# Container structure
# --------------------------------------------------------------------------

class KernelObjectContainerTests(unittest.TestCase):
    def test_header_is_a_relocatable_x86_64_object(self) -> None:
        for path in kernel_sources():
            image = build_object(path)
            parsed = parse_object(image.obj)
            header = parsed["header"]
            self.assertEqual(header["type"], 1, path.name)       # ET_REL
            self.assertEqual(header["machine"], 62, path.name)   # EM_X86_64
            self.assertEqual(header["version"], 1, path.name)
            self.assertEqual(header["entry"], 0, path.name)
            self.assertEqual(header["phoff"], 0, path.name)
            self.assertEqual(header["phnum"], 0, path.name)
            self.assertEqual(header["phentsize"], 0, path.name)
            self.assertEqual(header["ehsize"], 64, path.name)
            self.assertEqual(header["shentsize"], 64, path.name)
            self.assertLessEqual(header["shoff"] + header["shnum"] * 64,
                                 len(image.obj), path.name)

    def test_required_sections_carry_the_right_types_and_flags(self) -> None:
        image = build_object(EXAMPLES / "kernel.html")
        parsed = parse_object(image.obj)
        sections = parsed["by_name"]
        self.assertEqual([section["name"] for section in parsed["sections"]],
                         ["", ".text", ".rela.text", ".rodata", ".note.GNU-stack",
                          ".symtab", ".strtab", ".shstrtab"])
        text = sections[".text"]
        self.assertEqual(text["type"], 1)                        # PROGBITS
        self.assertEqual(text["flags"], 0x6)                     # ALLOC | EXEC
        self.assertEqual(text["alignment"], 16)
        self.assertEqual(text["bytes"], image.text)
        rodata = sections[".rodata"]
        self.assertEqual(rodata["type"], 1)
        self.assertEqual(rodata["flags"], 0x2)                   # ALLOC only
        self.assertEqual(rodata["bytes"], image.rodata)
        rela = sections[".rela.text"]
        self.assertEqual(rela["type"], 4)                        # SHT_RELA
        self.assertEqual(rela["entsize"], 24)
        self.assertEqual(rela["link"], parsed["sections"].index(sections[".symtab"]))
        self.assertEqual(rela["info"], parsed["sections"].index(text))
        note = sections[".note.GNU-stack"]
        self.assertEqual(note["size"], 0)
        self.assertEqual(note["flags"] & 0x4, 0)                 # never executable
        self.assertEqual(sections[".symtab"]["link"],
                         parsed["sections"].index(sections[".strtab"]))
        self.assertEqual(parsed["header"]["shstrndx"],
                         parsed["sections"].index(sections[".shstrtab"]))

    def test_symbol_table_defines_kernel_main_and_orders_locals_first(self) -> None:
        for path in kernel_sources():
            image = build_object(path)
            parsed = parse_object(image.obj)
            symbols = parsed["symbols"]
            self.assertEqual(symbols[0]["name"], "", path.name)
            self.assertEqual(symbols[0]["shndx"], 0, path.name)  # STN_UNDEF
            entry = symbols[-1]
            self.assertEqual(entry["name"], KERNEL_SYMBOL, path.name)
            self.assertEqual(entry["binding"], 1, path.name)     # STB_GLOBAL
            self.assertEqual(entry["type"], 2, path.name)        # STT_FUNC
            self.assertEqual(entry["shndx"],
                             parsed["sections"].index(parsed["by_name"][".text"]))
            self.assertEqual(entry["value"], 0, path.name)
            self.assertEqual(entry["size"], image.entry_size, path.name)
            self.assertLessEqual(entry["size"], len(image.text), path.name)
            self.assertGreater(entry["size"], 0, path.name)
            # The recorded symbol list describes exactly these bytes (the
            # file's table starts one earlier, with the STN_UNDEF entry).
            self.assertEqual([symbol["name"] for symbol in symbols[1:]],
                             [symbol.name for symbol in image.symbols], path.name)
            self.assertEqual([symbol["size"] for symbol in symbols[1:]],
                             [symbol.size for symbol in image.symbols], path.name)
            # sh_info is the first non-local index, and every earlier entry is
            # local, which is what the linker requires.
            first_global = parsed["by_name"][".symtab"]["info"]
            self.assertEqual(first_global, len(symbols) - 1, path.name)
            self.assertTrue(all(symbol["binding"] == 0
                                for symbol in symbols[:first_global]), path.name)
            objects = [symbol for symbol in symbols
                       if symbol["type"] == 1 and symbol["name"]]
            self.assertTrue(objects, path.name)
            for symbol in objects:
                self.assertEqual(symbol["binding"], 0, path.name)
                self.assertEqual(symbol["shndx"],
                                 parsed["sections"].index(parsed["by_name"][".rodata"]))
                self.assertLessEqual(symbol["value"] + symbol["size"], len(image.rodata))

    def test_every_literal_line_is_data_in_rodata_not_code(self) -> None:
        for path in kernel_sources():
            source = path.read_text(encoding="utf-8")
            image = build_object(path)
            parsed = parse_object(image.obj)
            rodata = parsed["by_name"][".rodata"]["bytes"]
            objects = [symbol for symbol in parsed["symbols"]
                       if symbol["type"] == 1 and symbol["name"]]
            spans = {(symbol["value"], symbol["size"]): symbol["name"]
                     for symbol in objects}
            for payload in print_payloads(lower(source, target="kernel")):
                self.assertTrue(
                    any(rodata[value:value + size] == payload
                        for value, size in spans), (path.name, payload))
                self.assertNotIn(payload, image.text, path.name)

    def test_attestation_records_the_backend_and_exact_source_digest(self) -> None:
        for path in kernel_sources():
            source = path.read_text(encoding="utf-8")
            image = build_object(path)
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
            self.assertEqual(image.source_sha256, digest, path.name)
            self.assertIn(KERNEL_BACKEND_ID.encode("ascii"), image.rodata, path.name)
            self.assertIn(f"source-sha256={digest}".encode("ascii"),
                          image.rodata, path.name)
            self.assertEqual(image.rodata[image.attestation_offset:],
                             image.attestation, path.name)
            self.assertNotIn(digest.encode("ascii"), image.text, path.name)


# --------------------------------------------------------------------------
# Relocations
# --------------------------------------------------------------------------

class KernelRelocationTests(unittest.TestCase):
    def test_every_relocation_is_a_rip_relative_lea_onto_its_literal(self) -> None:
        for path in kernel_sources():
            image = build_object(path)
            parsed = parse_object(image.obj)
            self.assertEqual(len(parsed["relocations"]), len(image.relocations),
                             path.name)
            blob_of = {symbol["name"]: symbol for symbol in parsed["symbols"]
                       if symbol["type"] == 1 and symbol["name"]}
            for relocation in parsed["relocations"]:
                self.assertEqual(relocation["type"], 2, path.name)  # R_X86_64_PC32
                self.assertEqual(relocation["addend"], -4, path.name)
                symbol = parsed["symbols"][relocation["symbol_index"]]
                self.assertEqual(symbol["binding"], 0, path.name)    # local
                self.assertEqual(symbol["type"], 1, path.name)       # OBJECT
                self.assertEqual(symbol["name"], image.relocations[
                    parsed["relocations"].index(relocation)].symbol, path.name)
                self.assertIn(symbol["name"], blob_of, path.name)
                # LEA rsi,[rip+disp32] with the disp32 at the relocation offset.
                field = relocation["offset"]
                self.assertEqual(image.text[field - 3:field], b"\x48\x8d\x35",
                                 (path.name, field))

    def test_relocations_are_sorted_and_distinct(self) -> None:
        for path in kernel_sources():
            image = build_object(path)
            offsets = [item.offset for item in image.relocations]
            self.assertEqual(offsets, sorted(offsets), path.name)
            self.assertEqual(len(offsets), len(set(offsets)), path.name)
            self.assertTrue(all(3 <= offset < len(image.text) for offset in offsets),
                            path.name)

    def test_a_text_only_program_carries_exactly_its_own_literal_count(self) -> None:
        source = ('<kernel arch="x86_64"><onboot>'
                  '<print>first line</print><print>second line</print>'
                  '<halt/></onboot></kernel>')
        image = compile_kernel_source(source)
        self.assertEqual(len(image.relocations), 2)
        self.assertEqual([item.addend for item in image.relocations], [-4, -4])
        names = [item.symbol for item in image.relocations]
        self.assertEqual(len(set(names)), 2)
        parsed = parse_object(image.obj)
        objects = {symbol["name"]: symbol for symbol in parsed["symbols"]
                   if symbol["type"] == 1 and symbol["name"]}
        payloads = [parsed["by_name"][".rodata"]["bytes"][
            objects[name]["value"]:objects[name]["value"] + objects[name]["size"]]
            for name in names]
        self.assertEqual(payloads, [b"first line\n", b"second line\n"])

    def test_an_object_without_literal_text_has_no_relocations(self) -> None:
        source = ('<kernel arch="x86_64"><onboot>'
                  '<let name="x" type="u64" value="2026"/>'
                  '<print value="x"/><halt/></onboot></kernel>')
        image = compile_kernel_source(source)
        self.assertEqual(image.relocations, ())
        parsed = parse_object(image.obj)
        self.assertEqual(parsed["relocations"], [])
        self.assertEqual(parsed["by_name"][".rela.text"]["size"], 0)


# --------------------------------------------------------------------------
# Code shape: ring-0 port I/O, no syscalls, deterministic tail
# --------------------------------------------------------------------------

class KernelCodeShapeTests(unittest.TestCase):
    def test_kernel_main_opens_with_the_c_path_serial_initialisation(self) -> None:
        image = build_object(EXAMPLES / "kernel.html")
        self.assertTrue(image.text.startswith(bytes.fromhex("554889e5")))
        cursor = 4
        for port, value in SERIAL_INIT_WRITES:
            expected = (b"\xba" + struct.pack("<I", port) + b"\xb0" + bytes([value])
                        + b"\xee")
            self.assertEqual(image.text[cursor:cursor + len(expected)], expected,
                             (port, value))
            cursor += len(expected)

    def test_output_is_port_io_only(self) -> None:
        for path in kernel_sources():
            image = build_object(path)
            self.assertIn(b"\xe6\xe9", image.text, path.name)          # out 0xe9, al
            self.assertIn(b"\xba\xf8\x03\x00\x00\xee", image.text, path.name)  # COM1
            self.assertNotIn(b"\x0f\x05", image.text, path.name)       # syscall
            self.assertNotIn(b"\xcd\x80", image.text, path.name)       # int 0x80

    def test_test_exit_tail_writes_the_success_port_then_parks(self) -> None:
        image = build_object(EXAMPLES / "kernel.html", test_exit=True)
        self.assertIn(
            bytes.fromhex("b010" "baf4000000" "ee" "fa" "f4" "e9faffffff"),
            image.text)
        quiet = build_object(EXAMPLES / "kernel.html", test_exit=False)
        self.assertNotIn(b"\xba\xf4\x00\x00\x00", quiet.text)
        self.assertIn(bytes.fromhex("fa" "f4" "e9faffffff"), quiet.text)

    def test_numeric_printers_divide_by_ten_and_end_with_a_newline(self) -> None:
        source = ('<kernel arch="x86_64"><onboot>'
                  '<print value="u64(4294967296)"/>'
                  '<print value="i64(-7)"/><halt/></onboot></kernel>')
        image = compile_kernel_source(source)
        self.assertIn(b"\xb9\x0a\x00\x00\x00", image.text)   # mov ecx, 10
        self.assertIn(b"\x48\xf7\xf1", image.text)           # div rcx
        self.assertIn(b"\x80\xc2\x30", image.text)           # add dl, '0'
        self.assertIn(b"\xb0\x2d", image.text)               # mov al, '-'
        self.assertIn(b"\xc6\x85\xff\xff\xff\xff\x0a", image.text)  # newline

    def test_fault_paths_keep_the_c_kernels_markers_and_statuses(self) -> None:
        divide = ('<kernel arch="x86_64"><onboot>'
                  '<let name="a" type="u64" value="10"/>'
                  '<let name="z" type="u64" value="0"/>'
                  '<print value="a / z"/><halt/></onboot></kernel>')
        image = compile_kernel_source(divide)
        self.assertIn(b"HTMLK_DIVIDE_BY_ZERO\n", image.rodata)
        self.assertIn(bytes.fromhex("b011" "baf4000000" "ee"), image.text)
        bounds = ('<kernel arch="x86_64"><onboot>'
                  '<array name="v" type="u64" length="4"/>'
                  '<let name="i" type="u64" value="9"/>'
                  '<print value="v[i]"/><halt/></onboot></kernel>')
        image = compile_kernel_source(bounds)
        self.assertIn(b"HTMLK_ARRAY_BOUNDS\n", image.rodata)
        self.assertIn(bytes.fromhex("b012" "baf4000000" "ee"), image.text)

    def test_a_fault_free_program_carries_no_fault_code(self) -> None:
        image = build_object(EXAMPLES / "kernel.html")
        self.assertNotIn(b"HTMLK_DIVIDE_BY_ZERO", image.rodata)
        self.assertNotIn(b"HTMLK_ARRAY_BOUNDS", image.rodata)


# --------------------------------------------------------------------------
# Determinism and provenance
# --------------------------------------------------------------------------

class KernelDeterminismTests(unittest.TestCase):
    def test_two_builds_of_one_source_are_byte_identical(self) -> None:
        for path in kernel_sources():
            first = build_object(path)
            second = build_object(path)
            self.assertEqual(first.obj, second.obj, path.name)

    def test_compile_kernel_program_is_pure_and_idempotent(self) -> None:
        program = lower((EXAMPLES / "math-kernel.html").read_text(encoding="utf-8"),
                        target="kernel")
        self.assertEqual(compile_kernel_program(program),
                         compile_kernel_program(program))

    def test_changed_source_changes_both_sections(self) -> None:
        source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        first = compile_kernel_source(source)
        changed = compile_kernel_source(
            source.replace("Native code, not a browser.", "Changed native kernel."))
        self.assertNotEqual(first.obj, changed.obj)
        self.assertNotEqual(first.text, changed.text)
        self.assertNotEqual(first.rodata, changed.rodata)
        self.assertNotEqual(first.source_sha256, changed.source_sha256)

    def test_the_test_exit_switch_changes_only_the_expected_bytes(self) -> None:
        quiet = build_object(EXAMPLES / "kernel.html", test_exit=False)
        loud = build_object(EXAMPLES / "kernel.html", test_exit=True)
        self.assertNotEqual(quiet.text, loud.text)
        self.assertEqual(quiet.rodata, loud.rodata)
        self.assertLess(len(quiet.text), len(loud.text))


# --------------------------------------------------------------------------
# Fail-closed boundaries
# --------------------------------------------------------------------------

class _UnknownStatement:
    """A statement shape the backend has no encoding for."""


class KernelFailClosedTests(unittest.TestCase):
    def test_each_packager_refuses_the_other_targets(self) -> None:
        kernel_ir = lower((EXAMPLES / "kernel.html").read_text(encoding="utf-8"),
                          target="kernel")
        linux_ir = lower((EXAMPLES / "kernel.html").read_text(encoding="utf-8"),
                         target="linux")
        self.assertIs(kernel_ir.target, Target.KERNEL)
        with self.assertRaisesRegex(NativeBackendError, "build_hkex|Linux ELF"):
            build(kernel_ir)
        with self.assertRaisesRegex(NativeBackendError, "build|Ring3"):
            build_hkex(linux_ir)
        with self.assertRaisesRegex(NativeBackendError, "build\\(\\)|build_hkex"):
            build_kernel_object(linux_ir)

    def test_a_halt_code_is_refused_for_the_kernel_target(self) -> None:
        with self.assertRaises(CompileError) as caught:
            compile_kernel_source('<kernel arch="x86_64"><onboot>'
                                  '<print value="1"/><halt code="7"/>'
                                  '</onboot></kernel>')
        self.assertIn("halt code is only valid", str(caught.exception))

    def test_a_program_root_is_refused_for_the_kernel_target(self) -> None:
        with self.assertRaises(CompileError) as caught:
            compile_kernel_source('<program><main><print value="1"/>'
                                  '<halt/></main></program>')
        self.assertIn("<kernel><onboot>", str(caught.exception))

    def test_unknown_ir_node_fails_closed(self) -> None:
        program = lower('<kernel arch="x86_64"><onboot><print value="1"/>'
                        '<halt/></onboot></kernel>', target="kernel")
        broken = replace(program, entry=(_UnknownStatement(),))
        with self.assertRaises(NativeBackendError) as caught:
            build_kernel_object(broken)
        self.assertIn("does not implement statement", str(caught.exception))

    def test_an_over_long_literal_is_refused_with_its_limit(self) -> None:
        source = ('<kernel arch="x86_64"><onboot><print>'
                  + "a" * 41 + '</print><halt/></onboot></kernel>')
        with mock.patch("compiler.native_x86.KERNEL_TEXT_MAX_BYTES", 40):
            with self.assertRaises(NativeBackendError) as caught:
                compile_kernel_source(source)
        self.assertIn("40", str(caught.exception))
        # The real limit is the language's own 4 KiB literal budget.
        self.assertEqual(KERNEL_TEXT_MAX_BYTES, 4096)
        self.assertEqual(len(compile_kernel_source(source).rodata) > 41, True)

    def test_the_language_budget_still_bounds_the_largest_literal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "big.html"
            source.write_text('<kernel arch="x86_64"><onboot><print>'
                              + "b" * 4097 + '</print><halt/></onboot></kernel>',
                              encoding="utf-8")
            with self.assertRaises(CompileError):
                build_object(source)


# --------------------------------------------------------------------------
# External read-back with the system tools
# --------------------------------------------------------------------------

@unittest.skipUnless(READELF, "needs readelf for an external read-back")
class KernelReadBackTests(unittest.TestCase):
    def test_readelf_sees_the_object_and_its_relocations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "kernel.o"
            image = build_object(EXAMPLES / "m2-exercises-kernel.html")
            image.write(path)
            header = subprocess.run([READELF, "-h", str(path)], capture_output=True,
                                    text=True, timeout=60, check=True).stdout
            self.assertIn("REL (Relocatable file)", header)
            self.assertIn("Advanced Micro Devices X86-64", header)
            sections = subprocess.run([READELF, "-SW", str(path)], capture_output=True,
                                      text=True, timeout=60, check=True).stdout
            for name in (".text", ".rela.text", ".rodata", ".symtab",
                         ".strtab", ".note.GNU-stack"):
                self.assertIn(name, sections)
            relocations = subprocess.run([READELF, "-rW", str(path)],
                                        capture_output=True, text=True,
                                        timeout=60, check=True).stdout
            self.assertIn("R_X86_64_PC32", relocations)
            self.assertEqual(relocations.count("R_X86_64_PC32"),
                             len(image.relocations))
            symbols = subprocess.run([READELF, "-sW", str(path)], capture_output=True,
                                     text=True, timeout=60, check=True).stdout
            self.assertIn("FUNC    GLOBAL", symbols)
            self.assertIn(KERNEL_SYMBOL, symbols)
            # readelf must not warn about the section/symbol ordering we wrote.
            self.assertNotIn("Warning", header + relocations + symbols)

    @unittest.skipUnless(OBJDUMP, "needs objdump to disassemble the object")
    def test_objdump_disassembles_kernel_main_as_port_io(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "kernel.o"
            build_object(EXAMPLES / "kernel.html").write(path)
            disassembly = subprocess.run(
                [OBJDUMP, "-d", "-M", "intel", str(path)], capture_output=True,
                text=True, timeout=60, check=True).stdout
            self.assertIn(f"<{KERNEL_SYMBOL}>:", disassembly)
            self.assertRegex(disassembly, r"out\s+dx,al")
            self.assertRegex(disassembly, r"out\s+0xe9,al")
            self.assertNotIn("syscall", disassembly)

    @unittest.skipUnless(LD and ASSEMBLER,
                         "needs as and ld to prove the object is linkable")
    def test_the_system_linker_accepts_and_resolves_the_object(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            module = work / "kernel.o"
            image = build_object(EXAMPLES / "math-kernel.html")
            image.write(module)
            stub = work / "stub.o"
            stub_source = work / "stub.s"
            stub_source.write_text(
                ".text\n.globl entry\nentry:\n  call kernel_main\n  ret\n",
                encoding="utf-8")
            assembled = subprocess.run(
                [ASSEMBLER, "-o", str(stub), str(stub_source)], capture_output=True,
                text=True, timeout=60, check=False)
            self.assertEqual(assembled.returncode, 0, assembled.stderr)
            combined = work / "combined.o"
            result = subprocess.run([LD, "-r", "-o", str(combined), str(module),
                                     str(stub)], capture_output=True, text=True,
                                    timeout=60, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            listing = subprocess.run([READELF, "-rW", str(combined)],
                                     capture_output=True, text=True, timeout=60,
                                     check=True).stdout
            # A partial link keeps the PC32 entries for the final link, but it
            # must accept them: they stay attached to our own .rodata symbols.
            self.assertEqual(listing.count("R_X86_64_PC32"),
                             len(image.relocations))
            self.assertIn("htmlk_ro_", listing)
            symbols = subprocess.run([READELF, "-sW", str(combined)],
                                     capture_output=True, text=True, timeout=60,
                                     check=True).stdout
            defined = [line for line in symbols.splitlines()
                       if line.rstrip().endswith(KERNEL_SYMBOL)]
            self.assertEqual(len(defined), 1, symbols)
            self.assertIn("FUNC", defined[0])
            self.assertIn("GLOBAL", defined[0])
            self.assertNotIn(" UND ", defined[0])


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

class KernelCommandLineTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "compiler/native_x86.py"),
                               *arguments], capture_output=True, text=True,
                              timeout=120)

    def test_cli_writes_a_kernel_object(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "kernel.o"
            result = self.run_cli(str(EXAMPLES / "kernel.html"), "--target", "kernel",
                                  "--qemu-test-exit", "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("relocatable object", result.stdout)
            self.assertIn(KERNEL_SYMBOL, result.stdout)
            image = compile_kernel_source(
                (EXAMPLES / "kernel.html").read_text(encoding="utf-8"),
                test_exit=True)
            self.assertEqual(out.read_bytes(), image.obj)

    def test_cli_refuses_the_test_exit_switch_on_other_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "x"
            result = self.run_cli(str(EXAMPLES / "kernel.html"), "--target", "linux",
                                  "--qemu-test-exit", "--out", str(out))
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn("--qemu-test-exit", result.stderr)
            self.assertFalse(out.exists())

    def test_cli_refuses_a_source_that_is_not_a_kernel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "program.html"
            source.write_text('<program><main><print value="1"/><halt/></main>'
                              '</program>', encoding="utf-8")
            out = Path(temporary) / "kernel.o"
            result = self.run_cli(str(source), "--target", "kernel", "--out", str(out))
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn("<kernel><onboot>", result.stderr)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
