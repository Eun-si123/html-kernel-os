"""Direct x86-64 machine-code backend over the N0 typed IR (Issue #118, N2/N3).

What this module does
---------------------
It takes the *already checked* ``compiler.ir.ProgramIR`` (one canonical parser,
no second front end) and emits real x86-64 machine code in one of two package
formats, both encoded here byte by byte:

* **Linux (N2)** — a static ELF64 executable: instruction encoding, stack-slot
  frames, the System V AMD64 integer argument registers for the language's ≤4
  parameters, ``write``/``exit_group`` system calls, and the language's own
  fault paths. ``build``/``compile_source`` produce this.
* **Ring3 HKEX (N3)** — a flat, relocation-free, position-independent
  ``HKEX`` image for the kernel's one-page CPL3 user program loader, speaking
  the kernel's ``int 0x80`` register ABI (probe 0, exit 1, unsigned report 2,
  printable text report 3, signed report 4, abort 99). ``build_hkex`` /
  ``compile_user_source`` produce this.

No C source is produced anywhere on this path, and no C compiler, assembler or
linker is invoked. Nothing here is an interpreter: the bytes returned are what
the CPU executes.

The ``kernel`` target (N4: Limine object/ISO and real BIOS boot) is **not**
implemented and is rejected with a diagnostic instead of being approximated.

What is lowered (both targets)
------------------------------
Every statement and expression node of the typed IR, with the semantics the IR
records: unsigned/signed two's-complement wrapping, truncating signed
division, ``INT_MIN / -1 -> INT_MIN``, ``INT_MIN % -1 -> 0``, zero-divisor
fault, ``shift >= width -> 0``, bounds-guarded arrays, bounded
``repeat``/``while``, short-circuit boolean operators, ≤32 non-recursive
functions. Unsupported IR shapes fail closed: an unknown node raises
``NativeBackendError`` instead of emitting a guessed instruction.

Ring3 limits this module refuses rather than cheats around
----------------------------------------------------------
The kernel loads exactly one 4 KiB read-only code page, one 4 KiB writable
stack page, at most 8 report syscalls and at most 96 text bytes per report. An
image whose code+text data would exceed 4064 bytes, whose text payload is not
printable ASCII plus one newline, or whose stack frames cannot fit the single
stack page is refused at build time with a diagnostic naming the limit.

Evidence honesty
----------------
The test suite executes the Linux ELF as a real process and executes the HKEX
image at CPL3 inside a real BIOS QEMU boot (x2APIC user timeout, guarded fault
recovery). ``docs/N2_NATIVE_BACKEND.md`` and ``docs/N3_NATIVE_BACKEND.md``
record which evidence class each claim rests on. This module itself does **not**
boot a kernel and proves nothing about UEFI or physical hardware.

Determinism
-----------
Layout, helper order, data-blob order and instruction selection depend only on
the program, so two builds of one source are byte-identical. Nothing in either
artifact depends on time, PID, path or randomness.
"""
from __future__ import annotations

import argparse
import struct
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .ir import (
        ArrayDeclIR, ArrayLoadIR, ArrayType, BinaryIR, BinaryOp, BoolOpIR,
        BoundsRule, BreakIR, CallIR, CompareIR, CompareOp, ContinueIR,
        ConvertIR, ExprIR, HaltIR, IfIR, LetIR, LiteralIR, NotIR, PrintTextIR,
        PrintValueIR, ProgramIR, RepeatIR, ReturnIR, SetIR, StoreIR, Target,
        Type, UnaryIR, UnaryOp, VarIR, WhileIR, lower,
    )
    from .language import CompileError
else:  # pragma: no cover - direct `python3 compiler/native_x86.py` import path
    from ir import (
        ArrayDeclIR, ArrayLoadIR, ArrayType, BinaryIR, BinaryOp, BoolOpIR,
        BoundsRule, BreakIR, CallIR, CompareIR, CompareOp, ContinueIR,
        ConvertIR, ExprIR, HaltIR, IfIR, LetIR, LiteralIR, NotIR, PrintTextIR,
        PrintValueIR, ProgramIR, RepeatIR, ReturnIR, SetIR, StoreIR, Target,
        Type, UnaryIR, UnaryOp, VarIR, WhileIR, lower,
    )
    from language import CompileError

BACKEND_ID = "htmlk-native-x86-64-n2.0"
RING3_BACKEND_ID = "htmlk-native-x86-64-n3.0"

# --- Ring3 HKEX contract (the kernel's M5-F1..F6 user program ABI) ---------
# The loader copies the code into one private read-only 4 KiB page mapped at
# HTMLK_M4_USER_BASE and enters it at code offset zero. Therefore every address
# inside the image must be position independent, and all literal data must live
# inside those same bytes.
RING3_CODE_BASE = 0x0000400000000000
HKE_MAGIC = b"HKEX"
HKE_VERSION = 1
HKE_HEADER_BYTES = 32
HKE_MAX_IMAGE_BYTES = 4096
HKE_MAX_CODE_BYTES = HKE_MAX_IMAGE_BYTES - HKE_HEADER_BYTES
RING3_STACK_BYTES = 4096
# Head-room for what the per-frame sum cannot see: one 8-byte return address and
# up to four argument pushes per call level (depth <= 8) plus the expression
# stack (<= 64 AST nodes => <= 32 balanced pushes).
RING3_STACK_RESERVE = 768
RING3_REPORT_LIMIT = 8
RING3_TEXT_MAX_BYTES = 96

SYS_PROBE = 0
SYS_EXIT = 1
SYS_REPORT_U64 = 2
SYS_REPORT_TEXT = 3
SYS_REPORT_I64 = 4
SYS_ABORT = 99
SYS_PROBE_MAGIC = 0x1234

# Fixed non-PIE load address: every address in the image is known at build time,
# so no relocation table is needed at all.
ELF_BASE = 0x00400000
ELF_HEADER_SIZE = 64
PROGRAM_HEADER_SIZE = 56
PROGRAM_HEADER_COUNT = 2
NOTE_ALIGN = 4
CODE_ALIGN = 16
DATA_ALIGN = 8

# x86-64 register numbers (their encoding, not their ABI names).
RAX, RCX, RDX, RBX, RSP, RBP, RSI, RDI = 0, 1, 2, 3, 4, 5, 6, 7
R8, R9, R10, R11 = 8, 9, 10, 11

# System V AMD64 integer argument registers, in order. The language allows at
# most four parameters, so the vector-register and stack-argument cases of the
# full ABI cannot occur on this path.
ARGUMENT_REGISTERS = (RDI, RSI, RDX, RCX)

DIVIDE_BY_ZERO_MESSAGE = b"HTMLK_DIVIDE_BY_ZERO\n"
ARRAY_BOUNDS_MESSAGE = b"HTMLK_ARRAY_BOUNDS\n"

# Fixed emission order for runtime helpers. Only used helpers are emitted, so a
# program without division carries no division-fault code at all.
HELPER_ORDER = ("write_fd", "print_u64", "print_i64",
                "fault_divide_by_zero", "fault_array_bounds", "abort_syscall")


class NativeBackendError(CompileError):
    """A program or construct this backend refuses to encode."""


# --------------------------------------------------------------------------
# Encoder
# --------------------------------------------------------------------------

@dataclass
class _Fixup:
    offset: int
    kind: str                 # "rel32" (label), "abs32" (ELF data address) or
                              # "ripdata" (RIP-relative Ring3 data address)
    label: int | None = None
    data: int | None = None


class _Assembler:
    """A small, explicit x86-64 encoder.

    Only the instructions this backend emits exist here, each written out with
    its opcode/ModRM/SIB/REX layout spelled out, so an encoder defect is a
    local, reviewable mistake rather than a property of a third-party library.
    """

    def __init__(self) -> None:
        self.code = bytearray()
        self._labels: dict[int, int] = {}
        self._fixups: list[_Fixup] = []
        self._next_label = 0

    # -- labels ---------------------------------------------------------
    def label(self) -> int:
        value = self._next_label
        self._next_label += 1
        return value

    def bind(self, label: int) -> None:
        if label in self._labels:
            raise AssertionError(f"label {label} bound twice")
        self._labels[label] = len(self.code)

    def size(self) -> int:
        return len(self.code)

    # -- encoding primitives --------------------------------------------
    @staticmethod
    def _rex(w: int = 0, r: int = 0, x: int = 0, b: int = 0) -> bytes:
        value = 0x40 | (w << 3) | ((r >> 3) << 2) | ((x >> 3) << 1) | (b >> 3)
        return b"" if value == 0x40 else bytes([value])

    @staticmethod
    def _modrm(mod: int, reg: int, rm: int) -> bytes:
        return bytes([(mod << 6) | ((reg & 7) << 3) | (rm & 7)])

    @staticmethod
    def _sib(scale: int, index: int, base: int) -> bytes:
        return bytes([(scale << 6) | ((index & 7) << 3) | (base & 7)])

    @staticmethod
    def _i32(value: int) -> bytes:
        if not -2 ** 31 <= value < 2 ** 31:
            raise NativeBackendError(f"native backend: displacement {value} out of 32-bit range")
        return struct.pack("<i", value)

    # -- data movement ---------------------------------------------------
    def mov_rr(self, dst: int, src: int, bits: int = 64) -> None:
        """MOV r/m64, r64 (or the 32-bit form, which zero-extends dst)."""
        self.code += (self._rex(1 if bits == 64 else 0, src, 0, dst)
                      + b"\x89" + self._modrm(3, src, dst))

    def mov_ri(self, reg: int, value: int, bits: int = 64) -> None:
        """MOV r64/r32, immediate (shortest deterministic form)."""
        if bits == 32:
            if not -2 ** 31 <= value < 2 ** 32:
                raise NativeBackendError(f"native backend: immediate {value} out of 32-bit range")
            self.code += (self._rex(0, 0, 0, reg)
                          + bytes([0xB8 | (reg & 7)]) + struct.pack("<I", value & 0xFFFFFFFF))
            return
        if -2 ** 31 <= value < 2 ** 31:
            self.code += (self._rex(1, 0, 0, reg) + b"\xC7"
                          + self._modrm(3, 0, reg) + struct.pack("<i", value))
            return
        if not -2 ** 63 <= value < 2 ** 64:
            raise NativeBackendError(f"native backend: immediate {value} out of 64-bit range")
        self.code += (self._rex(1, 0, 0, reg) + bytes([0xB8 | (reg & 7)])
                      + struct.pack("<Q", value & 0xFFFFFFFFFFFFFFFF))

    def mov_load(self, dst: int, disp: int) -> None:
        """MOV r64, [rbp + disp32]."""
        self.code += (self._rex(1, dst, 0, RBP) + b"\x8B"
                      + self._modrm(2, dst, RBP) + self._i32(disp))

    def mov_store(self, disp: int, src: int) -> None:
        """MOV [rbp + disp32], r64."""
        self.code += (self._rex(1, src, 0, RBP) + b"\x89"
                      + self._modrm(2, src, RBP) + self._i32(disp))

    def mov_store_imm32(self, disp: int, value: int) -> None:
        """MOV qword [rbp + disp32], sign-extended imm32."""
        self.code += (self._rex(1, 0, 0, RBP) + b"\xC7"
                      + self._modrm(2, 0, RBP) + self._i32(disp) + self._i32(value))

    def mov_load_indexed(self, dst: int, index: int, disp: int) -> None:
        """MOV dst, [rbp + index*8 + disp32] (array element load)."""
        self.code += (self._rex(1, dst, index, RBP) + b"\x8B"
                      + self._modrm(2, dst, 4) + self._sib(3, index, RBP) + self._i32(disp))

    def mov_store_indexed(self, index: int, disp: int, src: int) -> None:
        """MOV [rbp + index*8 + disp32], src (array element store)."""
        self.code += (self._rex(1, src, index, RBP) + b"\x89"
                      + self._modrm(2, src, 4) + self._sib(3, index, RBP) + self._i32(disp))

    def lea(self, dst: int, disp: int) -> None:
        """LEA r64, [rbp + disp32]."""
        self.code += (self._rex(1, dst, 0, RBP) + b"\x8D"
                      + self._modrm(2, dst, RBP) + self._i32(disp))

    def mov_byte_imm(self, disp: int, value: int) -> None:
        """MOV byte [rbp + disp32], imm8."""
        self.code += b"\xC6" + self._modrm(2, 0, RBP) + self._i32(disp) + bytes([value & 0xFF])

    def mov_byte_reg(self, base: int, src: int) -> None:
        """MOV byte [base], src8 (ModRM mod=00)."""
        if (base & 7) in (RSP & 7, RBP & 7):
            raise NativeBackendError("native backend: unsupported byte store base")
        self.code += (self._rex(0, src, 0, base) + b"\x88"
                      + self._modrm(0, src, base & 7))

    def mov_r32_data(self, reg: int, data: int) -> None:
        """MOV r32, <absolute address of data blob> with a build-time fixup."""
        self.code += self._rex(0, 0, 0, reg) + bytes([0xB8 | (reg & 7)])
        self._fixups.append(_Fixup(len(self.code), "abs32", None, data))
        self.code += b"\x00\x00\x00\x00"

    def lea_rip_data(self, reg: int, data: int) -> None:
        """LEA r64, [RIP + disp32] to a build-time data blob (position independent)."""
        self.code += (self._rex(1, reg, 0, 0) + b"\x8D"
                      + self._modrm(0, reg, 5))
        self._fixups.append(_Fixup(len(self.code), "ripdata", None, data))
        self.code += b"\x00\x00\x00\x00"

    # -- arithmetic and logic -------------------------------------------
    def alu_rr(self, opcode: int, dst: int, src: int) -> None:
        """ADD/OR/AND/SUB/XOR/CMP/TEST r/m64, r64 (opcode from _ALU)."""
        self.code += (self._rex(1, src, 0, dst) + bytes([opcode])
                      + self._modrm(3, src, dst))

    def imul_rr(self, dst: int, src: int) -> None:
        """IMUL r64, r/m64 (two-operand form; low 64 bits are identical signed/unsigned)."""
        self.code += (self._rex(1, dst, 0, src) + b"\x0F\xAF"
                      + self._modrm(3, dst, src))

    def unary_group3(self, digit: int, reg: int) -> None:
        """Group-3 F7 /digit r64: NOT(2), NEG(3), DIV(6), IDIV(7)."""
        self.code += self._rex(1, 0, 0, reg) + b"\xF7" + self._modrm(3, digit, reg)

    def cqo(self) -> None:
        self.code += b"\x48\x99"

    def shift_cl(self, reg: int, left: bool) -> None:
        """SHL(4)/SHR(5) r/m64, CL."""
        self.code += (self._rex(1, 0, 0, reg) + b"\xD3"
                      + self._modrm(3, 4 if left else 5, reg))

    def cmp_ri32(self, reg: int, value: int) -> None:
        """CMP r/m64, imm32."""
        self.code += (self._rex(1, 0, 0, reg) + b"\x81"
                      + self._modrm(3, 7, reg) + self._i32(value))

    def add_ri32(self, reg: int, value: int) -> None:
        """ADD r/m64, imm32."""
        if value == 0:
            return
        if -2 ** 31 <= value < 2 ** 31:
            self.code += (self._rex(1, 0, 0, reg) + b"\x81"
                          + self._modrm(3, 0, reg) + self._i32(value))
            return
        raise NativeBackendError(f"native backend: addend {value} out of 32-bit range")

    def xor_ri8(self, reg: int, value: int) -> None:
        """XOR r64, imm8 (bit 0 of a boolean)."""
        self.code += (self._rex(1, 0, 0, reg) + b"\x83"
                      + self._modrm(3, 6, reg) + bytes([value & 0xFF]))

    def mem_cmp_imm(self, disp: int, value: int) -> None:
        """CMP qword [rbp + disp32], imm32."""
        self.code += (self._rex(1, 0, 0, RBP) + b"\x81"
                      + self._modrm(2, 7, RBP) + self._i32(disp) + self._i32(value))

    def mem_add_imm8(self, disp: int, value: int) -> None:
        """ADD qword [rbp + disp32], imm8."""
        self.code += (self._rex(1, 0, 0, RBP) + b"\x83"
                      + self._modrm(2, 0, RBP) + self._i32(disp) + bytes([value]))

    def setcc(self, condition: int) -> None:
        """SETcc AL (condition is the low nibble of the opcode)."""
        self.code += b"\x0F" + bytes([0x90 | condition]) + self._modrm(3, 0, RAX)

    def movzx_eax_al(self) -> None:
        self.code += b"\x0F\xB6\xC0"

    def movsxd_rax_eax(self) -> None:
        self.code += b"\x48\x63\xC0"

    # -- stack, control flow, system calls -------------------------------
    def push(self, reg: int) -> None:
        self.code += self._rex(0, 0, 0, reg) + bytes([0x50 | (reg & 7)])

    def pop(self, reg: int) -> None:
        self.code += self._rex(0, 0, 0, reg) + bytes([0x58 | (reg & 7)])

    def leave(self) -> None:
        self.code += b"\xC9"

    def ret(self) -> None:
        self.code += b"\xC3"

    def syscall(self) -> None:
        self.code += b"\x0F\x05"

    def int80(self) -> None:
        """INT 0x80 — the kernel's CPL3 register syscall gate."""
        self.code += b"\xCD\x80"

    def ud2(self) -> None:
        self.code += b"\x0F\x0B"

    def rep_stosq(self) -> None:
        self.code += b"\xF3\x48\xAB"

    def _rel32(self, opcode: bytes, label: int) -> None:
        self.code += opcode
        self._fixups.append(_Fixup(len(self.code), "rel32", label))
        self.code += b"\x00\x00\x00\x00"

    def jmp(self, label: int) -> None:
        self._rel32(b"\xE9", label)

    def jcc(self, condition: int, label: int) -> None:
        self._rel32(b"\x0F" + bytes([0x80 | condition]), label)

    def call(self, label: int) -> None:
        self._rel32(b"\xE8", label)

    # -- patching --------------------------------------------------------
    def patch(self, base_address: int, data_addresses: list[int], *,
              relative_data_base: int | None = None) -> None:
        """Resolve labels and data addresses.

        ``relative_data_base`` is ``None`` for the Linux image (data blobs are
        absolute addresses at ``base_address + offset``) and the final code
        length for the Ring3 image (data follows the code in the same page, so
        a RIP-relative displacement is ``code_end + offset - next_ip``).
        """
        for fixup in self._fixups:
            if fixup.kind == "rel32":
                assert fixup.label is not None
                if fixup.label not in self._labels:
                    raise AssertionError(f"label {fixup.label} never bound")
                value = self._labels[fixup.label] - (fixup.offset + 4)
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<i", value)
            elif fixup.kind == "abs32":
                assert fixup.data is not None
                if relative_data_base is not None:  # pragma: no cover - invariant
                    raise AssertionError("absolute data address in a position-independent image")
                value = base_address + data_addresses[fixup.data]
                if not 0 <= value < 2 ** 32:
                    raise NativeBackendError("native backend: image address exceeds 32-bit")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<I", value)
            elif fixup.kind == "ripdata":
                assert fixup.data is not None
                if relative_data_base is None:  # pragma: no cover - invariant
                    raise AssertionError("RIP-relative data address outside the Ring3 image")
                value = relative_data_base + data_addresses[fixup.data] - (fixup.offset + 4)
                if not -2 ** 31 <= value < 2 ** 31:
                    raise NativeBackendError(
                        "native backend: Ring3 data displacement exceeds 32-bit range")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<i", value)
            else:  # pragma: no cover - internal invariant
                raise AssertionError(f"unknown fixup kind {fixup.kind}")
        self._fixups = []


_ALU = {"add": 0x01, "or": 0x09, "and": 0x21, "sub": 0x29,
        "xor": 0x31, "cmp": 0x39, "test": 0x85}

# Jcc condition codes (low nibble of 0F 8x).
CONDITIONS = {"e": 0x4, "ne": 0x5, "b": 0x2, "ae": 0x3, "be": 0x6, "a": 0x7,
              "l": 0xC, "ge": 0xD, "le": 0xE, "g": 0xF, "s": 0x8, "ns": 0x9}

SETCC = {"e": 0x4, "ne": 0x5, "b": 0x2, "ae": 0x3, "be": 0x6, "a": 0x7,
         "l": 0xC, "ge": 0xD, "le": 0xE, "g": 0xF}

_SIGNED_COMPARE = {CompareOp.EQ: "e", CompareOp.NE: "ne", CompareOp.LT: "l",
                   CompareOp.LE: "le", CompareOp.GT: "g", CompareOp.GE: "ge"}
_UNSIGNED_COMPARE = {CompareOp.EQ: "e", CompareOp.NE: "ne", CompareOp.LT: "b",
                     CompareOp.LE: "be", CompareOp.GT: "a", CompareOp.GE: "ae"}

_BINARY_ALU = {BinaryOp.ADD: "add", BinaryOp.SUB: "sub", BinaryOp.AND: "and",
               BinaryOp.OR: "or", BinaryOp.XOR: "xor"}

_MOV_RAX_RDX = b"\x48\x89\xD0"   # MOV RAX, RDX


# --------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Frame:
    """One activation record: a stack slot per declared binding and per loop.

    ``slot`` is the rbp-relative displacement of the binding's element 0. A
    scalar occupies one 8-byte slot; an array of N elements occupies N 8-byte
    slots laid out upward from that displacement. Every value is kept in its
    canonical 64-bit form (unsigned 32-bit zero-extended, signed 32-bit
    sign-extended), so 32-bit semantics are enforced by truncation at every
    producing operation rather than by 32-bit storage.

    ``temps`` holds one hidden 8-byte counter slot per bounded loop, keyed by
    the identity of that loop node; the key is a lookup handle only, and slots
    are assigned by a deterministic source-order walk.
    """

    slots: dict[int, int]
    temps: dict[int, int]
    top: int

    @property
    def size(self) -> int:
        return (self.top + 15) // 16 * 16

    def slot(self, binding_id: int) -> int:
        try:
            return self.slots[binding_id]
        except KeyError:  # pragma: no cover - internal invariant
            raise AssertionError(f"binding {binding_id} has no stack slot") from None

    def temp(self, node) -> int:
        try:
            return self.temps[id(node)]
        except KeyError:  # pragma: no cover - internal invariant
            raise AssertionError("loop node has no counter slot") from None


def _make_frame(statements: tuple, params: tuple = ()) -> _Frame:
    """Reserve a slot per binding and per bounded loop, in source order."""
    slots: dict[int, int] = {}
    temps: dict[int, int] = {}
    top = 0
    for binding in params:
        top += 8
        slots[binding.id] = -top

    def walk(nodes) -> None:
        nonlocal top
        for node in nodes:
            if isinstance(node, (LetIR, ArrayDeclIR)):
                size = node.binding.type.length * 8 if isinstance(node.binding.type, ArrayType) else 8
                top += size
                slots[node.binding.id] = -top
            elif isinstance(node, RepeatIR) and node.index is not None:
                top += 8
                slots[node.index.id] = -top
            if isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                top += 8
                temps[id(node)] = -top
                walk(node.body)

    walk(statements)
    return _Frame(slots, temps, top)


# --------------------------------------------------------------------------
# Code generation
# --------------------------------------------------------------------------

class _CodeGen:
    """Lower one typed program into x86-64 machine code.

    ``ring3`` switches the program-level conventions only: the entry probe, the
    report/exit syscalls, the fault path and data addressing. Statement and
    expression lowering is one implementation, so the two targets cannot drift
    apart in their arithmetic semantics.
    """

    def __init__(self, program: ProgramIR, *, ring3: bool = False) -> None:
        self.program = program
        self.ring3 = ring3
        self.asm = _Assembler()
        self._function_labels = {function.name: self.asm.label()
                                 for function in program.functions}
        self._exit_label = self.asm.label()
        self._entry_label = self.asm.label()
        self._helper_labels: dict[str, int] = {}
        self._helper_bodies = {
            "write_fd": self._emit_write_fd,
            "print_u64": self._emit_print_u64,
            "print_i64": self._emit_print_i64,
            "fault_divide_by_zero": self._emit_fault_divide_by_zero,
            "fault_array_bounds": self._emit_fault_array_bounds,
            "abort_syscall": self._emit_abort_syscall,
        }
        self._data: list[bytes] = []
        self._data_index: dict[bytes, int] = {}
        self._loops: list[tuple[int, int]] = []
        self._return_label: int | None = None
        self.frame_bytes = 0

    # -- bookkeeping -----------------------------------------------------
    def _helper(self, name: str) -> int:
        if name not in self._helper_labels:
            self._helper_labels[name] = self.asm.label()
        return self._helper_labels[name]

    def _data_blob(self, blob: bytes) -> int:
        if blob not in self._data_index:
            self._data_index[blob] = len(self._data)
            self._data.append(blob)
        return self._data_index[blob]

    def run(self) -> None:
        self._emit_entry()
        for function in self.program.functions:
            self._emit_function(function)
        self._emit_helpers()

    # -- program and functions -------------------------------------------
    def _emit_entry(self) -> None:
        asm = self.asm
        frame = _make_frame(self.program.entry)
        self.frame_bytes += frame.size
        asm.bind(self._entry_label)
        asm.push(RBP)
        asm.mov_rr(RBP, RSP)
        if frame.size:
            asm.add_ri32(RSP, -frame.size)
        self._loops = []
        self._return_label = None
        if self.ring3:
            self._emit_ring3_prologue()
        for statement in self.program.entry:
            self._emit_stmt(statement, frame)
        # Falling off the checked program is a normal exit; a leading <halt/>
        # jumps here too. stage 1 sets the exit status the C path reports (0).
        asm.bind(self._exit_label)
        if self.ring3:
            asm.mov_ri(RAX, SYS_EXIT, bits=32)
            asm.mov_ri(RDI, self._ring3_exit_code(), bits=32)
            asm.int80()
            asm.ud2()
            return
        asm.mov_ri(RAX, 231, bits=32)      # exit_group
        asm.mov_ri(RDI, 0, bits=32)
        asm.syscall()
        asm.ud2()

    def _ring3_exit_code(self) -> int:
        """The checked program's final ``<halt code>`` (0 when absent)."""
        code = 0
        for statement in self.program.entry:
            if isinstance(statement, HaltIR):
                code = statement.code or 0
        if not 0 <= code <= 255:
            raise NativeBackendError(
                f"native backend: Ring3 exit code {code} is outside 0..255")
        return code

    def _emit_ring3_prologue(self) -> None:
        """Real stack store/read-back, then syscall 0 with RDI=0x1234.

        The kernel only accepts reports after that probe, so it is emitted
        before any statement. The store/read-back is the same private CPL3
        stack the C path checks, executed by the CPU rather than assumed.
        """
        asm = self.asm
        ok = asm.label()
        asm.mov_ri(RAX, SYS_PROBE_MAGIC, bits=32)
        asm.push(RAX)
        asm.pop(RCX)
        asm.cmp_ri32(RCX, SYS_PROBE_MAGIC)
        asm.jcc(CONDITIONS["e"], ok)
        asm.call(self._helper("abort_syscall"))
        asm.ud2()
        asm.bind(ok)
        asm.mov_ri(RAX, SYS_PROBE, bits=32)
        asm.mov_ri(RDI, SYS_PROBE_MAGIC, bits=32)
        asm.int80()

    def _emit_function(self, function) -> None:
        asm = self.asm
        frame = _make_frame(function.body, function.params)
        self.frame_bytes += frame.size
        if len(function.params) > len(ARGUMENT_REGISTERS):  # pragma: no cover
            raise NativeBackendError(
                f"function {function.name!r} has more parameters than this backend supports")
        asm.bind(self._function_labels[function.name])
        asm.push(RBP)
        asm.mov_rr(RBP, RSP)
        if frame.size:
            asm.add_ri32(RSP, -frame.size)
        for index, param in enumerate(function.params):
            asm.mov_store(frame.slot(param.id), ARGUMENT_REGISTERS[index])
        outer_loops, outer_return = self._loops, self._return_label
        self._loops = []
        self._return_label = asm.label()
        for statement in function.body:
            self._emit_stmt(statement, frame)
        # The canonical parser requires a final top-level <return>, so this
        # defensive zero is unreachable for checked sources.
        asm.mov_ri(RAX, 0, bits=32)
        asm.bind(self._return_label)
        asm.leave()
        asm.ret()
        self._loops, self._return_label = outer_loops, outer_return

    # -- statements ------------------------------------------------------
    def _emit_stmts(self, statements, frame: _Frame) -> None:
        for statement in statements:
            self._emit_stmt(statement, frame)

    def _emit_stmt(self, node, frame: _Frame) -> None:
        asm = self.asm
        if isinstance(node, PrintTextIR):
            if self.ring3:
                self._emit_ring3_text(node.payload)
            else:
                index = self._data_blob(node.payload)
                asm.mov_r32_data(RDI, index)
                asm.mov_ri(RSI, len(node.payload), bits=32)
                asm.mov_ri(RDX, 1, bits=32)          # stdout
                asm.call(self._helper("write_fd"))
        elif isinstance(node, PrintValueIR):
            self._emit_expr(node.value, frame)
            asm.mov_rr(RDI, RAX)
            if self.ring3:
                asm.mov_ri(RAX, SYS_REPORT_I64 if node.signed_output
                           else SYS_REPORT_U64, bits=32)
                asm.int80()
            else:
                asm.call(self._helper("print_i64" if node.signed_output else "print_u64"))
        elif isinstance(node, LetIR):
            self._emit_expr(node.value, frame)
            asm.mov_store(frame.slot(node.binding.id), RAX)
        elif isinstance(node, SetIR):
            self._emit_expr(node.value, frame)
            asm.mov_store(frame.slot(node.binding.id), RAX)
        elif isinstance(node, ArrayDeclIR):
            length = node.binding.type.length
            asm.lea(RDI, frame.slot(node.binding.id))
            asm.mov_ri(RCX, length, bits=32)
            asm.mov_ri(RAX, 0, bits=32)
            asm.rep_stosq()                       # zero-initialise, like the C path
        elif isinstance(node, StoreIR):
            self._emit_store(node, frame)
        elif isinstance(node, IfIR):
            alternate = asm.label()
            end = asm.label()
            self._emit_expr(node.test, frame)
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["e"], alternate)
            self._emit_stmts(node.body, frame)
            if node.alternative:
                asm.jmp(end)
                asm.bind(alternate)
                self._emit_stmts(node.alternative, frame)
                asm.bind(end)
            else:
                asm.bind(alternate)
        elif isinstance(node, RepeatIR):
            self._emit_repeat(node, frame)
        elif isinstance(node, WhileIR):
            self._emit_while(node, frame)
        elif isinstance(node, BreakIR):
            if not self._loops:
                raise NativeBackendError("native backend: <break> outside a loop")
            asm.jmp(self._loops[-1][1])
        elif isinstance(node, ContinueIR):
            if not self._loops:
                raise NativeBackendError("native backend: <continue> outside a loop")
            asm.jmp(self._loops[-1][0])
        elif isinstance(node, ReturnIR):
            if self._return_label is None:
                raise NativeBackendError("native backend: <return> outside a function")
            self._emit_expr(node.value, frame)
            asm.jmp(self._return_label)
        elif isinstance(node, HaltIR):
            if node.code is not None and not self.ring3:
                raise NativeBackendError(
                    "native backend: halt codes belong to the Ring3 target, not Linux")
            asm.jmp(self._exit_label)
        else:  # pragma: no cover - fail closed on an unknown node
            raise NativeBackendError(
                f"native backend does not implement statement {type(node).__name__}")

    def _emit_ring3_text(self, payload: bytes) -> None:
        """Emit syscall 3 with a RIP-relative pointer into the same code page.

        The kernel validates the range and every byte before printing, so an
        unprintable or over-long payload is refused here as well: the image
        must never depend on the kernel catching what this backend could have
        refused at build time.
        """
        if not 1 <= len(payload) <= RING3_TEXT_MAX_BYTES:
            raise NativeBackendError(
                f"native backend: Ring3 text report is {len(payload)} bytes; "
                f"the kernel accepts 1..{RING3_TEXT_MAX_BYTES}")
        if not payload.endswith(b"\n") or any(b < 32 or b > 126 for b in payload[:-1]):
            raise NativeBackendError(
                "native backend: Ring3 text report must be printable ASCII "
                "followed by a newline")
        asm = self.asm
        asm.lea_rip_data(RDI, self._data_blob(payload))
        asm.mov_ri(RSI, len(payload), bits=32)
        asm.mov_ri(RAX, SYS_REPORT_TEXT, bits=32)
        asm.int80()

    def _emit_store(self, node: StoreIR, frame: _Frame) -> None:
        asm = self.asm
        self._emit_expr(node.index, frame)
        if node.bounds is BoundsRule.RUNTIME_CHECKED:
            self._guard_index(node.array.type.length)
        elif node.bounds is not BoundsRule.STATIC_IN_RANGE:  # pragma: no cover
            raise NativeBackendError("native backend: unknown array bounds rule")
        asm.push(RAX)
        self._emit_expr(node.value, frame)
        asm.pop(RCX)
        asm.mov_store_indexed(RCX, frame.slot(node.array.id), RAX)

    def _emit_repeat(self, node: RepeatIR, frame: _Frame) -> None:
        asm = self.asm
        if not 0 <= node.count <= 64:  # pragma: no cover - parser bound
            raise NativeBackendError("native backend: repeat count outside 0..64")
        counter = frame.temp(node)
        head, advance, end = asm.label(), asm.label(), asm.label()
        asm.mov_store_imm32(counter, 0)
        first = node.first or 0
        asm.bind(head)
        asm.mem_cmp_imm(counter, node.count)
        asm.jcc(CONDITIONS["ae"], end)
        if node.index is not None:
            asm.mov_load(RAX, counter)
            asm.add_ri32(RAX, first)
            asm.mov_store(frame.slot(node.index.id), RAX)
        self._loops.append((advance, end))
        self._emit_stmts(node.body, frame)
        self._loops.pop()
        asm.bind(advance)
        asm.mem_add_imm8(counter, 1)
        asm.jmp(head)
        asm.bind(end)

    def _emit_while(self, node: WhileIR, frame: _Frame) -> None:
        asm = self.asm
        counter = frame.temp(node)
        head, advance, end = asm.label(), asm.label(), asm.label()
        asm.mov_store_imm32(counter, 0)
        asm.bind(head)
        asm.mem_cmp_imm(counter, node.max_iterations)
        asm.jcc(CONDITIONS["ae"], end)
        self._emit_expr(node.test, frame)
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], end)
        self._loops.append((advance, end))
        self._emit_stmts(node.body, frame)
        self._loops.pop()
        asm.bind(advance)
        asm.mem_add_imm8(counter, 1)
        asm.jmp(head)
        asm.bind(end)

    # -- expressions -----------------------------------------------------
    def _normalize(self, type_: Type) -> None:
        """Force the canonical 64-bit form of a 32-bit result into RAX."""
        if type_ is Type.BOOL:
            return
        if type_.width == 32:
            if type_.signed:
                self.asm.movsxd_rax_eax()
            else:
                self.asm.mov_rr(RAX, RAX, bits=32)   # MOV EAX, EAX zero-extends

    def _guard_index(self, length: int) -> None:
        """Trap when RAX (an unsigned index) is not below ``length``."""
        asm = self.asm
        ok = asm.label()
        asm.cmp_ri32(RAX, length)
        asm.jcc(CONDITIONS["b"], ok)
        asm.call(self._helper("fault_array_bounds"))
        asm.ud2()
        asm.bind(ok)

    def _emit_expr(self, expr: ExprIR, frame: _Frame) -> None:
        asm = self.asm
        if isinstance(expr, LiteralIR):
            asm.mov_ri(RAX, expr.value)
        elif isinstance(expr, VarIR):
            asm.mov_load(RAX, frame.slot(expr.binding.id))
        elif isinstance(expr, ArrayLoadIR):
            self._emit_expr(expr.index, frame)
            if expr.bounds is BoundsRule.RUNTIME_CHECKED:
                self._guard_index(expr.array.type.length)
            elif expr.bounds is not BoundsRule.STATIC_IN_RANGE:  # pragma: no cover
                raise NativeBackendError("native backend: unknown array bounds rule")
            asm.mov_load_indexed(RAX, RAX, frame.slot(expr.array.id))
        elif isinstance(expr, ConvertIR):
            self._emit_expr(expr.argument, frame)
            self._normalize(expr.type)
        elif isinstance(expr, UnaryIR):
            self._emit_expr(expr.operand, frame)
            if expr.op is UnaryOp.NEG:
                asm.unary_group3(3, RAX)
            elif expr.op is UnaryOp.INVERT:
                asm.unary_group3(2, RAX)
            elif expr.op is not UnaryOp.POS:  # pragma: no cover
                raise NativeBackendError(f"native backend: unknown unary op {expr.op}")
            self._normalize(expr.type)
        elif isinstance(expr, BinaryIR):
            self._emit_binary(expr, frame)
        elif isinstance(expr, CompareIR):
            self._emit_compare(expr, frame)
        elif isinstance(expr, BoolOpIR):
            self._emit_bool_op(expr, frame)
        elif isinstance(expr, NotIR):
            self._emit_expr(expr.operand, frame)
            asm.xor_ri8(RAX, 1)
        elif isinstance(expr, CallIR):
            self._emit_call(expr, frame)
        else:  # pragma: no cover - fail closed on an unknown node
            raise NativeBackendError(
                f"native backend does not implement expression {type(expr).__name__}")

    def _emit_binary(self, expr: BinaryIR, frame: _Frame) -> None:
        asm = self.asm
        self._emit_expr(expr.left, frame)
        asm.push(RAX)
        self._emit_expr(expr.right, frame)
        asm.mov_rr(RCX, RAX)
        asm.pop(RAX)                     # RAX = left, RCX = right
        if expr.op in _BINARY_ALU:
            asm.alu_rr(_ALU[_BINARY_ALU[expr.op]], RAX, RCX)
        elif expr.op is BinaryOp.MUL:
            asm.imul_rr(RAX, RCX)
        elif expr.op in (BinaryOp.DIV, BinaryOp.MOD):
            self._emit_divmod(expr, frame)
        elif expr.op in (BinaryOp.SHL, BinaryOp.SHR):
            self._emit_shift(expr)
        else:  # pragma: no cover
            raise NativeBackendError(f"native backend: unknown binary op {expr.op}")
        self._normalize(expr.type)

    def _emit_divmod(self, expr: BinaryIR, frame: _Frame) -> None:
        """Division that never raises the CPU #DE the C path does not have.

        The language defines ``INT_MIN / -1 == INT_MIN`` and
        ``INT_MIN % -1 == 0`` and *faults* on a zero divisor. Plain ``idiv``
        would raise #DE for the first two cases, so both are handled before the
        instruction; a zero divisor branches to the same fault path the C
        backend uses (stderr marker, exit 65).
        """
        asm = self.asm
        nonzero = asm.label()
        general = asm.label() if expr.type.signed else None
        done = asm.label()
        asm.alu_rr(_ALU["test"], RCX, RCX)
        asm.jcc(CONDITIONS["ne"], nonzero)
        asm.call(self._helper("fault_divide_by_zero"))
        asm.ud2()
        asm.bind(nonzero)
        if expr.type.signed:
            assert general is not None
            asm.cmp_ri32(RCX, -1)
            asm.jcc(CONDITIONS["ne"], general)
            if expr.op is BinaryOp.DIV:
                asm.unary_group3(3, RAX)          # -x, wraps to INT_MIN for INT_MIN
            else:
                asm.mov_ri(RAX, 0, bits=32)       # x % -1 == 0
            asm.jmp(done)
            asm.bind(general)
            asm.cqo()
            asm.unary_group3(7, RCX)             # idiv rcx
        else:
            asm.mov_ri(RDX, 0, bits=32)          # zero the high half of the dividend
            asm.unary_group3(6, RCX)             # div rcx
        if expr.op is BinaryOp.MOD:
            asm.code += _MOV_RAX_RDX             # MOV RAX, RDX
        asm.bind(done)

    def _emit_shift(self, expr: BinaryIR) -> None:
        """Shift by a count >= width yields 0, not x86's masked count."""
        asm = self.asm
        zero, done = asm.label(), asm.label()
        asm.cmp_ri32(RCX, expr.type.width)
        asm.jcc(CONDITIONS["ae"], zero)
        asm.shift_cl(RAX, left=expr.op is BinaryOp.SHL)
        asm.jmp(done)
        asm.bind(zero)
        asm.mov_ri(RAX, 0, bits=32)
        asm.bind(done)

    def _emit_compare(self, expr: CompareIR, frame: _Frame) -> None:
        asm = self.asm
        self._emit_expr(expr.left, frame)
        asm.push(RAX)
        self._emit_expr(expr.right, frame)
        asm.mov_rr(RCX, RAX)
        asm.pop(RAX)
        asm.alu_rr(_ALU["cmp"], RAX, RCX)
        table = _SIGNED_COMPARE if expr.operand_type.signed else _UNSIGNED_COMPARE
        asm.setcc(SETCC[table[expr.op]])
        asm.movzx_eax_al()

    def _emit_bool_op(self, expr: BoolOpIR, frame: _Frame) -> None:
        asm = self.asm
        end = asm.label()
        short = asm.label()
        for operand in expr.operands:
            self._emit_expr(operand, frame)
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["e" if expr.op.value == "and" else "ne"], short)
        asm.mov_ri(RAX, 1 if expr.op.value == "and" else 0, bits=32)
        asm.jmp(end)
        asm.bind(short)
        asm.mov_ri(RAX, 0 if expr.op.value == "and" else 1, bits=32)
        asm.bind(end)

    def _emit_call(self, expr: CallIR, frame: _Frame) -> None:
        asm = self.asm
        if expr.name not in self._function_labels:
            raise NativeBackendError(f"native backend: undefined function {expr.name!r}")
        if len(expr.args) > len(ARGUMENT_REGISTERS):  # pragma: no cover
            raise NativeBackendError(
                f"function {expr.name!r} has more parameters than this backend supports")
        for argument in expr.args:
            self._emit_expr(argument, frame)
            asm.push(RAX)
        for index in reversed(range(len(expr.args))):
            asm.pop(ARGUMENT_REGISTERS[index])
        asm.call(self._function_labels[expr.name])
        self._normalize(expr.type)

    # -- runtime helpers --------------------------------------------------
    def _emit_text_write(self, message: bytes, fd: int) -> None:
        """Inline ``write(fd, message, len)`` through the shared helper."""
        asm = self.asm
        index = self._data_blob(message)
        asm.mov_r32_data(RDI, index)
        asm.mov_ri(RSI, len(message), bits=32)
        asm.mov_ri(RDX, fd, bits=32)
        asm.call(self._helper("write_fd"))

    def _emit_helpers(self) -> None:
        done: set[str] = set()
        while True:
            pending = [name for name in HELPER_ORDER
                       if name in self._helper_labels and name not in done]
            if not pending:
                return
            name = pending[0]
            done.add(name)
            self.asm.bind(self._helper_labels[name])
            self._helper_bodies[name]()

    def _emit_write_fd(self) -> None:
        """write_fd(rdi=bytes, rsi=length, rdx=fd): retry short writes."""
        asm = self.asm
        loop, done = asm.label(), asm.label()
        asm.push(RBP)
        asm.mov_rr(RBP, RSP)
        asm.mov_rr(R8, RDI)          # remaining message pointer
        asm.mov_rr(R9, RSI)          # remaining byte count
        asm.mov_rr(R10, RDX)         # file descriptor
        asm.bind(loop)
        asm.alu_rr(_ALU["test"], R9, R9)
        asm.jcc(CONDITIONS["e"], done)
        asm.mov_rr(RDI, R10, bits=32)
        asm.mov_rr(RSI, R8)
        asm.mov_rr(RDX, R9)
        asm.mov_ri(RAX, 1, bits=32)  # write
        asm.syscall()
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["le"], done)   # error: stop, never spin
        asm.alu_rr(_ALU["add"], R8, RAX)
        asm.alu_rr(_ALU["sub"], R9, RAX)
        asm.jmp(loop)
        asm.bind(done)
        asm.leave()
        asm.ret()

    def _emit_print_u64(self) -> None:
        """print_u64(rdi=value): decimal digits, then a newline, on stdout."""
        asm = self.asm
        digits = asm.label()
        asm.push(RBP)
        asm.mov_rr(RBP, RSP)
        asm.add_ri32(RSP, -32)
        asm.lea(RSI, -1)
        asm.mov_byte_imm(-1, 10)     # newline at [rbp-1]
        asm.mov_rr(R8, RSI)          # last byte position (newline)
        asm.mov_rr(RAX, RDI)
        asm.mov_ri(RCX, 10)
        asm.bind(digits)
        asm.mov_ri(RDX, 0, bits=32)
        asm.unary_group3(6, RCX)     # div rcx -> rax quotient, rdx digit
        asm.code += b"\x80\xC2\x30"  # ADD DL, '0'
        asm.code += b"\x48\xFF\xCE"  # DEC RSI
        asm.mov_byte_reg(RSI, RDX)   # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        asm.mov_rr(RDX, R8)
        asm.alu_rr(_ALU["sub"], RDX, RSI)
        asm.code += b"\x48\xFF\xC2"  # INC RDX (include the newline byte)
        asm.mov_ri(RDI, 1, bits=32)
        asm.mov_ri(RAX, 1, bits=32)
        asm.syscall()
        asm.leave()
        asm.ret()

    def _emit_print_i64(self) -> None:
        """print_i64(rdi=sign-extended value): optional '-' then print_u64."""
        asm = self.asm
        negative = asm.label()
        asm.alu_rr(_ALU["test"], RDI, RDI)
        asm.jcc(CONDITIONS["s"], negative)
        asm.jmp(self._helper("print_u64"))
        asm.bind(negative)
        asm.push(RBP)
        asm.mov_rr(RBP, RSP)
        asm.add_ri32(RSP, -16)
        asm.mov_store(-16, RDI)      # saved value, clear of the '-' byte below
        asm.mov_byte_imm(-1, 0x2D)   # '-'
        asm.lea(RSI, -1)
        asm.mov_ri(RDI, 1, bits=32)
        asm.mov_ri(RDX, 1, bits=32)
        asm.mov_ri(RAX, 1, bits=32)
        asm.syscall()
        asm.mov_load(RDI, -16)
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        asm.call(self._helper("print_u64"))
        asm.leave()
        asm.ret()

    def _emit_fault_divide_by_zero(self) -> None:
        if self.ring3:
            self._emit_abort_syscall()
            return
        asm = self.asm
        self._emit_text_write(DIVIDE_BY_ZERO_MESSAGE, 2)
        asm.mov_ri(RAX, 231, bits=32)
        asm.mov_ri(RDI, 65, bits=32)
        asm.syscall()
        asm.ud2()

    def _emit_fault_array_bounds(self) -> None:
        if self.ring3:
            self._emit_abort_syscall()
            return
        asm = self.asm
        self._emit_text_write(ARRAY_BOUNDS_MESSAGE, 2)
        asm.mov_ri(RAX, 231, bits=32)
        asm.mov_ri(RDI, 66, bits=32)
        asm.syscall()
        asm.ud2()

    def _emit_abort_syscall(self) -> None:
        """Ring3 fault path: syscall 99, then UD2 if the kernel ever returns.

        The C path's ``htmlk_user_abort`` is exactly this pair; a fault is a
        process protocol error reported by the kernel, never a silent value.
        """
        asm = self.asm
        asm.mov_ri(RAX, SYS_ABORT, bits=32)
        asm.mov_ri(RDI, 0, bits=32)
        asm.int80()
        asm.ud2()


# --------------------------------------------------------------------------
# Image layout
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class NativeImage:
    """One complete, self-contained Linux x86-64 executable image."""

    elf: bytes
    entry: int
    text_offset: int
    text: bytes
    data: bytes
    attestation_offset: int
    source_sha256: str
    backend: str = BACKEND_ID
    target: str = "linux"

    def __len__(self) -> int:
        return len(self.elf)

    def write(self, path: Path, *, executable: bool = True) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.elf)
        if executable:
            path.chmod(0o755)
        return path


def _attestation(program: ProgramIR) -> bytes:
    """A PT_NOTE block binding the image to its backend and exact source."""
    payload = (f"backend={BACKEND_ID}\ntarget={program.target.value}\n"
               f"source-sha256={program.source_sha256}\n").encode("ascii")
    name = b"HTMLK\x00\x00\x00"
    return struct.pack("<III", len(name), len(payload), 1) + name + payload


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def build(program: ProgramIR) -> NativeImage:
    """Lower one typed program into a native Linux x86-64 executable image."""
    if program.target is not Target.LINUX:
        raise NativeBackendError(
            f"native backend: the Linux ELF packager emits only the 'linux' target; "
            f"{program.target.value!r} needs build_hkex() for Ring3 HKEX (N3) "
            f"or the kernel object/ISO (N4), which is not implemented")
    generator = _CodeGen(program)
    generator.run()
    asm = generator.asm

    attestation = _attestation(program)
    header_size = ELF_HEADER_SIZE + PROGRAM_HEADER_SIZE * PROGRAM_HEADER_COUNT
    attestation_offset = header_size
    text_offset = _align(attestation_offset + len(attestation), CODE_ALIGN)
    data_offset = _align(text_offset + asm.size(), DATA_ALIGN)
    data = b"".join(generator._data)
    addresses = []
    cursor = data_offset
    for blob in generator._data:
        addresses.append(cursor)
        cursor += len(blob)
    asm.patch(ELF_BASE, addresses)
    code = bytes(asm.code)
    total = data_offset + len(data)

    ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\x00" * 8
    header = struct.pack(
        "<16sHHIQQQIHHHHHH", ident, 2, 62, 1, ELF_BASE + text_offset,
        ELF_HEADER_SIZE, 0, 0, ELF_HEADER_SIZE, PROGRAM_HEADER_SIZE,
        PROGRAM_HEADER_COUNT, 0, 0, 0)
    load = struct.pack("<IIQQQQQQ", 1, 5, 0, ELF_BASE, ELF_BASE, total, total, 0x1000)
    note = struct.pack("<IIQQQQQQ", 4, 4, attestation_offset,
                       ELF_BASE + attestation_offset, ELF_BASE + attestation_offset,
                       len(attestation), len(attestation), NOTE_ALIGN)
    image = bytearray(total)
    image[0:len(header)] = header
    image[ELF_HEADER_SIZE:ELF_HEADER_SIZE + len(load)] = load
    image[ELF_HEADER_SIZE + len(load):header_size] = note
    image[attestation_offset:attestation_offset + len(attestation)] = attestation
    image[text_offset:text_offset + len(code)] = code
    image[data_offset:data_offset + len(data)] = data
    return NativeImage(elf=bytes(image), entry=ELF_BASE + text_offset,
                       text_offset=text_offset, text=code, data=data,
                       attestation_offset=attestation_offset,
                       source_sha256=program.source_sha256)


def compile_program(program: ProgramIR) -> NativeImage:
    """Build a native image for an already typed program (idempotent, pure)."""
    return build(program)


def compile_source(source: str) -> NativeImage:
    """Type-check the source with the one canonical front end, then encode it."""
    return build(lower(source, target=Target.LINUX.value))


# --------------------------------------------------------------------------
# Ring3 HKEX image (N3)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class HkexImage:
    """One complete HKEX user program: 32-byte header plus the code page.

    ``code`` is exactly the bytes the loader copies into the single read-only
    CPL3 page: machine code first, then any literal text it addresses.
    """

    image: bytes
    code: bytes
    data: bytes
    code_checksum: int
    source_sha256: str
    backend: str = RING3_BACKEND_ID
    target: str = "user"

    def __len__(self) -> int:
        return len(self.image)

    @property
    def code_length(self) -> int:
        return len(self.code)

    @property
    def code_offset(self) -> int:
        return HKE_HEADER_BYTES

    def write(self, path: Path, *, executable: bool = False) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.image)
        if executable:  # pragma: no cover - HKEX is data, never an ELF process
            path.chmod(0o755)
        return path


def _fnv1a32(data: bytes) -> int:
    """The HKEX header checksum (identical to scripts/build_user_image.py)."""
    digest = 2166136261
    for byte in data:
        digest = ((digest ^ byte) * 16777619) & 0xffffffff
    return digest


def hkex_header(code: bytes) -> bytes:
    """The exact 32-byte HKEX header the M5-C1 loader validates."""
    if not 1 <= len(code) <= HKE_MAX_CODE_BYTES:
        raise NativeBackendError(
            f"native backend: Ring3 code length {len(code)} is outside "
            f"1..{HKE_MAX_CODE_BYTES}")
    return (HKE_MAGIC + bytes([HKE_VERSION, HKE_HEADER_BYTES, 0, 0]) +
            (0).to_bytes(4, "little") + len(code).to_bytes(4, "little") +
            _fnv1a32(code).to_bytes(4, "little") + bytes(12))


def build_hkex(program: ProgramIR) -> HkexImage:
    """Lower one typed Ring3 program into a position-independent HKEX image.

    Everything the kernel later validates is enforced here first: one 4 KiB
    read-only code page (code plus literal data), one 4 KiB writable stack, the
    8-report budget and 96-byte printable text reports (both already bounded by
    the typed IR for the ``user`` target), and an exit status in 0..255.
    """
    if program.target is not Target.RING3:
        raise NativeBackendError(
            f"native backend: the Ring3 HKEX packager emits only the 'user' target; "
            f"{program.target.value!r} needs the Linux ELF (build) or the kernel "
            f"object/ISO (N4), which is not implemented")
    generator = _CodeGen(program, ring3=True)
    generator.run()
    asm = generator.asm
    code_length = asm.size()
    data = b"".join(generator._data)
    total = code_length + len(data)
    if total > HKE_MAX_CODE_BYTES:
        raise NativeBackendError(
            f"native backend: Ring3 program needs {total} bytes of code and text "
            f"data, but the loader maps one {HKE_MAX_IMAGE_BYTES}-byte page holding "
            f"at most {HKE_MAX_CODE_BYTES} code bytes")
    if generator.frame_bytes + RING3_STACK_RESERVE > RING3_STACK_BYTES:
        raise NativeBackendError(
            f"native backend: Ring3 stack frames need {generator.frame_bytes} bytes, "
            f"but the loader maps one {RING3_STACK_BYTES}-byte user stack page")
    addresses: list[int] = []
    cursor = 0
    for blob in generator._data:
        addresses.append(cursor)
        cursor += len(blob)
    asm.patch(0, addresses, relative_data_base=code_length)
    code = bytes(asm.code) + data
    header = hkex_header(code)
    return HkexImage(image=header + code, code=code, data=data,
                     code_checksum=_fnv1a32(code),
                     source_sha256=program.source_sha256)


def compile_user_program(program: ProgramIR) -> HkexImage:
    """Package an already typed Ring3 program (idempotent, pure)."""
    return build_hkex(program)


def compile_user_source(source: str) -> HkexImage:
    """Type-check a Ring3 ``user`` source with the canonical front end, then encode it."""
    return build_hkex(lower(source, target=Target.RING3.value))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile HTML Kernel source directly to native x86-64 machine "
                    "code: a Linux ELF executable or a Ring3 HKEX user program, "
                    "without generated C.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--target", choices=("linux", "kernel", "user"),
                        default="linux",
                        help="'linux' (ELF process) or 'user' (Ring3 HKEX); "
                             "'kernel' is N4 and not implemented")
    args = parser.parse_args(argv)
    if args.target == "kernel":
        parser.error("--target kernel: the native backend has no Limine object/ISO "
                     "packager yet (N4)")
    try:
        source = args.input.read_text(encoding="utf-8")
        if args.target == "user":
            hkex = compile_user_source(source)
            hkex.write(args.out)
            print(f"Generated {args.out} (user Ring3 HKEX, {len(hkex)} bytes, "
                  f"code {hkex.code_length} bytes, fnv1a "
                  f"{hkex.code_checksum:08x}, source sha256 {hkex.source_sha256})")
            return 0
        image = compile_source(source)
        image.write(args.out)
    except (CompileError, OSError, UnicodeError) as exc:
        parser.error(f"{args.input}: {exc}")
    print(f"Generated {args.out} ({args.target} x86-64 ELF, {len(image)} bytes, "
          f"entry 0x{image.entry:x}, source sha256 {image.source_sha256})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
