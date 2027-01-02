"""Direct x86-64 machine-code backend over the N0 typed IR (Issue #118, N2/N3/N4).

What this module does
---------------------
It takes the *already checked* ``compiler.ir.ProgramIR`` (one canonical parser,
no second front end) and emits real x86-64 machine code in one of three package
formats, all encoded here byte by byte:

* **Linux (N2)** — a static ELF64 executable: instruction encoding, stack-slot
  frames, the System V AMD64 integer argument registers for the language's ≤4
  parameters, ``write``/``exit_group`` system calls, and the language's own
  fault paths. ``build``/``compile_source`` produce this.
* **Ring3 HKEX (N3)** — a flat, relocation-free, position-independent
  ``HKEX`` image for the kernel's one-page CPL3 user program loader, speaking
  the kernel's ``int 0x80`` register ABI (probe 0, exit 1, unsigned report 2,
  printable text report 3, signed report 4, abort 99). ``build_hkex`` /
  ``compile_user_source`` produce this.
* **Kernel object (N4)** — a relocatable ELF64 object (``ET_REL``) whose
  ``kernel_main`` symbol the existing Limine kernel links against the unmoved
  ``boot/`` runtime, speaking the same ring-0 I/O the C path uses (``out`` to
  COM1 ``0x3f8`` and QEMU debugcon ``0xe9``, the same fault markers and the
  same QEMU test-exit ports) with ``R_X86_64_PC32`` relocations onto its own
  ``.rodata``. ``build_kernel_object`` / ``compile_kernel_source`` produce this
  and ``scripts/build_boot.py --kernel-native`` links and boots it.

No C source is produced anywhere on this path, and no C compiler, assembler or
linker is invoked on the HTMLK code itself: the object below is written byte by
byte here, and only the unrelated ``boot/`` runtime is still compiled by GCC
before the system linker joins the two. Nothing here is an interpreter: the
bytes returned are what the CPU executes.

What is lowered (all targets)
-----------------------------
Every statement and expression node of the typed IR, with the semantics the IR
records: unsigned/signed two's-complement wrapping, truncating signed
division, ``INT_MIN / -1 -> INT_MIN``, ``INT_MIN % -1 -> 0``, zero-divisor
fault, ``shift >= width -> 0``, bounds-guarded arrays, ``repeat``/``while``
(64-iteration cap on the kernel target only), short-circuit boolean operators, ≤32 non-recursive
functions. Unsupported IR shapes fail closed: an unknown node raises
``NativeBackendError`` instead of emitting a guessed instruction.

Ring3 limits this module refuses rather than cheats around
----------------------------------------------------------
The kernel loads exactly one 4 KiB read-only code page and one 4 KiB writable
stack page, and accepts at most 96 text bytes per report (reports stream; the
mandatory x2APIC CPU-time limit, not a count, bounds a run). An
image whose code+text data would exceed 4064 bytes, whose text payload is not
printable ASCII plus one newline, or whose stack frames cannot fit the single
stack page is refused at build time with a diagnostic naming the limit.

Evidence honesty
----------------
The test suite executes the Linux ELF as a real process, executes the HKEX
image at CPL3 inside a real BIOS QEMU boot (x2APIC user timeout, guarded fault
recovery), and links the kernel object into a Limine ISO that a real BIOS QEMU
boot runs at ring 0. ``docs/N2_NATIVE_BACKEND.md``, ``docs/N3_NATIVE_BACKEND.md``
and ``docs/N4_NATIVE_BACKEND.md`` record which evidence class each claim rests
on. This module itself does **not** link, boot or prove anything about UEFI or
physical hardware.

Determinism
-----------
Layout, helper order, data-blob order and instruction selection depend only on
the program, so two builds of one source are byte-identical. Nothing in either
artifact depends on time, PID, path or randomness.
"""
from __future__ import annotations

import argparse
import struct
from contextlib import contextmanager
from dataclasses import dataclass, replace as _replace_ir
from fractions import Fraction
from pathlib import Path

if __package__:
    from .ir import (
        ArrayDeclIR, ArrayFieldIR, ArrayLoadIR, ArraySetFieldIR, ArrayType,
        BinaryIR, BinaryOp, BoolOpIR, BoolOpKind, BytesType,
        BoundsRule, BreakIR, CallIR, CallStmtIR, CompareIR, CompareOp, ContinueIR,
        ConvertIR, ConversionRule, ExprIR, FaultRule, FieldIR, HaltIR, IfIR,
        InputIR, LetIR,
        LiteralIR, NotIR,
        OverflowRule, PrintBytesIR, PrintTextIR, PrintValueIR, ProgramIR, ReadIR,
        RepeatIR, ReturnIR,
        SetFieldIR, SetIR, StmtIR, StoreIR, StructDeclIR, StructType, Target, Type,
        UnaryIR, UnaryOp, VarIR, WhileIR, _truncating_divmod,
        _walk_stmts, _wrap as _ir_wrap, lower,
    )
    from .language import CompileError, MAX_ARRAY_LENGTH, MAX_LINUX_LOOP_TIMES, deep_recursion
else:  # pragma: no cover - direct `python3 compiler/native_x86.py` import path
    from ir import (
        ArrayDeclIR, ArrayFieldIR, ArrayLoadIR, ArraySetFieldIR, ArrayType,
        BinaryIR, BinaryOp, BoolOpIR, BoolOpKind, BytesType,
        BoundsRule, BreakIR, CallIR, CallStmtIR, CompareIR, CompareOp, ContinueIR,
        ConvertIR, ConversionRule, ExprIR, FaultRule, FieldIR, HaltIR, IfIR,
        InputIR, LetIR,
        LiteralIR, NotIR,
        OverflowRule, PrintBytesIR, PrintTextIR, PrintValueIR, ProgramIR, ReadIR,
        RepeatIR, ReturnIR,
        SetFieldIR, SetIR, StmtIR, StoreIR, StructDeclIR, StructType, Target, Type,
        UnaryIR, UnaryOp, VarIR, WhileIR, _truncating_divmod,
        _walk_stmts, _wrap as _ir_wrap, lower,
    )
    from language import CompileError, MAX_ARRAY_LENGTH, MAX_LINUX_LOOP_TIMES, deep_recursion

BACKEND_ID = "htmlk-native-x86-64-n2.4"
RING3_BACKEND_ID = "htmlk-native-x86-64-n3.0"
KERNEL_BACKEND_ID = "htmlk-native-x86-64-n4.0"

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
#: Reports stream: the mandatory x2APIC CPU-time limit bounds a Ring3 run
#: (owner decision 2026-12-31), so there is no fixed report count.
RING3_REPORT_LIMIT = None
RING3_TEXT_MAX_BYTES = 96

SYS_PROBE = 0
SYS_EXIT = 1
SYS_REPORT_U64 = 2
SYS_REPORT_TEXT = 3
SYS_REPORT_I64 = 4
SYS_ABORT = 99
SYS_PROBE_MAGIC = 0x1234

# --- Kernel object contract (the ring-0 `kernel` target, N4) --------------
# These are the exact channels the generated C kernel uses (compiler/htmlk.py),
# so the native object and the C object are observationally interchangeable:
# `<print>` bytes go to QEMU debugcon 0xe9 and COM1 0x3f8, serial_init() writes
# the same seven UART registers, and a fault ends the boot through the test
# exit port with the same status the C path emits.
KERNEL_SYMBOL = "kernel_main"
KERNEL_DEBUG_PORT = 0xE9
KERNEL_COM1_PORT = 0x3F8
KERNEL_QEMU_EXIT_PORT = 0xF4
KERNEL_QEMU_SUCCESS = 0x10
KERNEL_QEMU_DIVIDE_FAULT = 0x11
KERNEL_QEMU_ARRAY_BOUNDS_FAULT = 0x12
# The C path lets a `<print>` carry at most the language's 4 KiB literal
# budget; the native object refuses anything longer instead of emitting it.
KERNEL_TEXT_MAX_BYTES = 4096
SERIAL_INIT_WRITES = ((0x3F9, 0x00), (0x3FB, 0x80), (0x3F8, 0x03),
                      (0x3F9, 0x00), (0x3FB, 0x03), (0x3FA, 0xC7),
                      (0x3FC, 0x0B))

# --- ELF64 class/type/section constants used by the kernel object ---------
SECTION_HEADER_SIZE = 64
SYMBOL_SIZE = 24
RELA_SIZE = 24
SHT_PROGBITS, SHT_SYMTAB, SHT_STRTAB, SHT_RELA = 1, 2, 3, 4
SHF_ALLOC, SHF_EXECINSTR = 0x2, 0x4
STB_LOCAL, STB_GLOBAL = 0, 1
STT_OBJECT, STT_FUNC, STT_SECTION = 1, 2, 3
R_X86_64_PC32 = 2
ET_REL = 1
EM_X86_64 = 62

# Fixed non-PIE load address: every address in the image is known at build time,
# so no relocation table is needed at all.
ELF_BASE = 0x00400000
ELF_HEADER_SIZE = 64
PROGRAM_HEADER_SIZE = 56
PROGRAM_HEADER_COUNT = 3   # R+X file load, PT_NOTE attestation, RW .bss load
NOTE_ALIGN = 4
CODE_ALIGN = 16
DATA_ALIGN = 8

# --- Linux I/O buffering (N2 PR1) -----------------------------------------
# stdout accumulates into a static 64 KiB buffer and is flushed at exit,
# before every stderr fault marker and before stdin is refilled. stdin is read
# in 64 KiB chunks into another static buffer. Both buffers and the cursor /
# end / count words live in a zero-file-size RW PT_LOAD (the ELF .bss), so the
# executable file itself does not grow by the buffer sizes.
IO_BUFFER_BYTES = 65536
BSS_STDIN_BUFFER = 0
BSS_STDOUT_BUFFER = IO_BUFFER_BYTES
BSS_STDIN_PTR = 2 * IO_BUFFER_BYTES
BSS_STDIN_END = BSS_STDIN_PTR + 8
BSS_STDOUT_COUNT = BSS_STDIN_END + 8
BSS_CALL_DEPTH = BSS_STDOUT_COUNT + 8
BSS_STDOUT_ERROR = BSS_CALL_DEPTH + 8
BSS_SIZE = BSS_STDOUT_ERROR + 8
LINUX_EINTR = 4          # x86-64 errno for an interrupted read

# x86-64 register numbers (their encoding, not their ABI names).
RAX, RCX, RDX, RBX, RSP, RBP, RSI, RDI = 0, 1, 2, 3, 4, 5, 6, 7
R8, R9, R10, R11 = 8, 9, 10, 11
R12, R13, R14, R15 = 12, 13, 14, 15
# SSE2 vector registers used by the N2.60 byte-sum reduction. XMM0-15 are
# caller-saved under System V AMD64, this backend emits no other XMM use, and
# generated helpers never touch them, so no save/restore is needed.
XMM0, XMM1, XMM2 = 0, 1, 2

# Homes for register-resident scalar locals, in allocation order. These are
# callee-saved under System V AMD64, and no helper or inlined body emitted by
# this backend writes them, so a value kept here survives any call and any
# call-free expression lowering (which uses RAX/RCX/RDX and R8-R11 only).
LOCAL_REGISTERS = (R12, R13, R14, R15)

# Homes for statically indexed array elements (N2.7), in allocation order. The
# four scalar homes come first so scalar selection is unchanged; the fifth is
# RBX, the last callee-saved integer register this backend leaves free. An
# element that stays in a register across a loop removes the store-to-load
# round trip on the loop-carried value, which is worth the ABI-visible
# save/restore that a merely homed loop counter was not (N2.6, §10.4).
ARRAY_REGISTERS = (R12, R13, R14, R15, RBX)

# Every register a frame may keep a language value in that the System V AMD64
# ABI already requires the callee to preserve. Helpers and inlined bodies this
# backend emits use RAX/RCX/RDX/RSI/RDI and R8-R11 only, so nothing here is
# clobbered by a call.
CALLEE_SAVED_HOMES = (RBX, R12, R13, R14, R15)

# Homes for a function that emits no call that returns to it (N2.12). Caller-
# saved registers need no push/pop, because System V lets the callee destroy
# them: a value kept here costs nothing at entry or exit. The order is fixed so
# the choice stays deterministic. RAX, RCX and RDX are absent because this
# backend uses them as its own scratch on every path; ``_call_free_avoid``
# removes, per body, the argument registers the parameters arrive in, R8 when a
# branchless select parks its failing arm there, and RDI when a declaration
# zeroes a slot block with REP STOSQ.
CALLER_SAVED_HOMES = (R8, R9, R10, R11, RSI, RDI)

# Private HTMLK calls use the System V integer argument registers (up to six,
# Linux only; kernel and Ring3 keep the front-end's four-parameter limit). A
# struct uses one register pointing to the caller's slots. The callee copies
# them before its first statement. This is not the C aggregate calling ABI.
ARGUMENT_REGISTERS = (RDI, RSI, RDX, RCX, R8, R9)

DIVIDE_BY_ZERO_MESSAGE = b"HTMLK_DIVIDE_BY_ZERO\n"
ARRAY_BOUNDS_MESSAGE = b"HTMLK_ARRAY_BOUNDS\n"
STACK_OVERFLOW_MESSAGE = b"HTMLK_STACK_OVERFLOW\n"
STACK_OVERFLOW_EXIT = 68
# <input> failure contract shared byte-for-byte with the generated C path.
INPUT_ERROR_EXIT = 67
INPUT_EOF_MESSAGE = b"HTMLK_INPUT_ERROR: EOF\n"
INPUT_MISSING_ARG_MESSAGE = b"HTMLK_INPUT_ERROR: MISSING_ARG\n"
INPUT_INVALID_TOKEN_MESSAGE = b"HTMLK_INPUT_ERROR: INVALID_TOKEN\n"
INPUT_OUT_OF_RANGE_MESSAGE = b"HTMLK_INPUT_ERROR: OUT_OF_RANGE\n"
INPUT_KIND_CODES = {"u32": 0, "u64": 1, "i32": 2, "i64": 3, "bool": 4}

# Fixed emission order for runtime helpers. Only used helpers are emitted, so a
# program without division carries no division-fault code at all.
HELPER_ORDER = ("out_byte", "write_fd", "flush_stdout", "out_bytes", "stdin_getc",
                "print_u64_raw", "print_u64",
                "print_i64_raw", "print_i64",
                "eprint_u64_raw", "eprint_u64",
                "eprint_i64_raw", "eprint_i64",
                "fault_divide_by_zero", "fault_array_bounds", "fault_stack_overflow",
                "abort_syscall", "fault_input_eof", "fault_input_missing_arg",
                "fault_input_invalid_token", "fault_input_out_of_range",
                "input_stdin", "input_arg", "read_line", "read_word", "read_arg",
                "read_line_trunc", "read_bytes")


class NativeBackendError(CompileError):
    """A program or construct this backend refuses to encode."""


# --------------------------------------------------------------------------
# Encoder
# --------------------------------------------------------------------------

@dataclass
class _Fixup:
    offset: int
    kind: str                 # "rel32" (label), "abs32" (ELF data address),
                              # "ripdata" (RIP-relative Ring3 data address),
                              # "ripdata_linux" (RIP-relative Linux .data blob),
                              # "absbss32" (absolute .bss address in a signed 32-bit
                              # addressing displacement) or
                              # "blobrel" (RIP-relative .rodata relocation)
    label: int | None = None
    data: int | None = None
    addend: int = 0


@dataclass(frozen=True)
class _BlobRelocation:
    """A relocation left for the system linker, recorded by ``patch``."""

    offset: int
    addend: int
    blob: int


@dataclass
class _Branch:
    """One ``JMP``/``Jcc`` emitted in its long form, shrinkable to rel8 (N2.14).

    ``offset`` is where the opcode sits in the emitted (all-long) layout, so a
    position is known before any shrink decision is made. ``fixup`` indexes the
    ``rel32`` fixup this branch contributed; a branch that shrinks drops it and
    writes its own one-byte displacement instead.
    """

    offset: int
    long_opcode: bytes
    short_opcode: bytes
    label: int
    fixup: int


class _Assembler:
    """A small, explicit x86-64 encoder.

    Only the instructions this backend emits exist here, each written out with
    its opcode/ModRM/SIB/REX layout spelled out, so an encoder defect is a
    local, reviewable mistake rather than a property of a third-party library.
    """

    def __init__(self, *, compact_frame: bool = False, compact_immediates: bool = False,
                 relax_branches: bool = False) -> None:
        self._compact_frame = compact_frame
        self._compact_immediates = compact_immediates
        self._relax_branches = relax_branches
        self._branches: list[_Branch] = []
        self._relaxed = False
        # Every JMP/Jcc emitted, in final offsets: (offset, "jcc" | "jmp").
        # Recorded for tests and the disassembly report, never read by emission.
        self.branches: list[tuple[int, str]] = []
        self.code = bytearray()
        self._labels: dict[int, int] = {}
        self._fixups: list[_Fixup] = []
        self._next_label = 0
        self.relocations: list[_BlobRelocation] = []
        # (position, reg) of the last AND/OR/XOR on a register: those clear
        # CF/OF exactly like TEST and leave ZF/SF from the result (N2.56).
        self._last_logic_flags: tuple | None = None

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

    def position(self) -> tuple[int, int]:
        """A bound label starts a new basic block even at the same byte offset."""
        return len(self.code), len(self._labels)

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

    def _frame_operand(self, reg: int, disp: int, *, index: int | None = None) -> bytes:
        """Encode [rbp + disp] or [rbp + index*8 + disp].

        RBP always needs an explicit displacement (even zero); mod=00
        would mean RIP-relative or no base. Select signed disp8 only when
        it represents exactly the original address.
        """
        short = self._compact_frame and -128 <= disp <= 127
        mod = 1 if short else 2
        result = self._modrm(mod, reg, RBP if index is None else 4)
        if index is not None:
            result += self._sib(3, index, RBP)
        return result + (struct.pack("<b", disp) if short else self._i32(disp))

    def _scaled_frame_operand(self, reg: int, disp: int, index: int,
                              scale: int) -> bytes:
        """Encode [rbp + index*scale + disp] for a byte element (N2.59)."""
        if scale not in (1, 2, 4, 8) or index == RSP:
            raise NativeBackendError("native backend: invalid scaled frame operand")
        short = self._compact_frame and -128 <= disp <= 127
        mod = 1 if short else 2
        result = (self._modrm(mod, reg, 4)
                  + self._sib({1: 0, 2: 1, 4: 2, 8: 3}[scale], index, RBP))
        return result + (struct.pack("<b", disp) if short else self._i32(disp))

    # -- data movement ---------------------------------------------------
    def mov_rr(self, dst: int, src: int, bits: int = 64) -> None:
        """MOV r/m64, r64 (or the 32-bit form, which zero-extends dst)."""
        self.code += (self._rex(1 if bits == 64 else 0, src, 0, dst)
                      + b"\x89" + self._modrm(3, src, dst))

    def xchg_rr(self, first: int, second: int) -> None:
        """XCHG r64, r64: swap two 64-bit registers, no flags.

        A pair naming RAX uses the one-byte accumulator opcode (REX.W 90+rd,
        2 B) instead of the 3-byte 87 /r form (N2.65); both swap the same 64
        bits and touch no flag.
        """
        if first == RAX or second == RAX:
            other = second if first == RAX else first
            self.code += self._rex(1, 0, 0, other) + bytes([0x90 | (other & 7)])
            return
        self.code += (self._rex(1, second, 0, first) + b"\x87"
                      + self._modrm(3, second, first))

    def mov_ri(self, reg: int, value: int, bits: int = 64) -> None:
        """MOV r64/r32, immediate (shortest deterministic form).

        A 64-bit move of a value in ``0 .. 2**32-1`` uses the 32-bit form,
        whose architecturally defined zero-extension produces exactly the same
        64-bit value in five bytes instead of the seven of ``REX.W C7 /0``
        (N2.14). A negative value still needs ``C7``'s sign extension, so it
        keeps that form. Under the Linux compact-immediate gate a small
        value in ``-128..127`` is materialised by ``PUSH imm8; POP r64``
        (3-4 B) instead (N2.64): the stack round trip leaves flags untouched
        and PUSH's sign extension loads the same 64-bit value. A 32-bit move
        keeps the compact form for non-negative values only, because its
        32-bit form zero-extends.
        """
        if bits == 32:
            if not -2 ** 31 <= value < 2 ** 32:
                raise NativeBackendError(f"native backend: immediate {value} out of 32-bit range")
            if self._compact_immediates and reg != RSP and 0 <= value <= 127:
                # PUSH imm8; POP r64 (3-4 B) instead of MOV r32, imm32
                # (5-6 B): the stack round trip preserves flags and loads the
                # same non-negative 64-bit value (N2.64).
                self.push_imm(value)
                self.pop(reg)
                return
            self.code += (self._rex(0, 0, 0, reg)
                          + bytes([0xB8 | (reg & 7)]) + struct.pack("<I", value & 0xFFFFFFFF))
            return
        if self._compact_immediates and reg != RSP and 0 <= value <= 127:
            self.push_imm(value)
            self.pop(reg)
            return
        if (self._compact_immediates and reg != RSP
                and -128 <= value < 0):
            # PUSH imm8 sign-extends to 64 bits, the same value the 7-byte
            # REX.W C7 /0 form would materialise.
            self.push_imm(value)
            self.pop(reg)
            return
        if 0 <= value < 2 ** 32 and self._compact_immediates:
            self.code += (self._rex(0, 0, 0, reg) + bytes([0xB8 | (reg & 7)])
                          + struct.pack("<I", value))
            return
        if -2 ** 31 <= value < 2 ** 31:
            self.code += (self._rex(1, 0, 0, reg) + b"\xC7"
                          + self._modrm(3, 0, reg) + struct.pack("<i", value))
            return
        if not -2 ** 63 <= value < 2 ** 64:
            raise NativeBackendError(f"native backend: immediate {value} out of 64-bit range")
        self.code += (self._rex(1, 0, 0, reg) + bytes([0xB8 | (reg & 7)])
                      + struct.pack("<Q", value & 0xFFFFFFFFFFFFFFFF))

    def mov_r32_imm(self, reg: int, value: int) -> None:
        """MOV r32, imm32 (B8+rd id): one uop that zero-extends to 64 bits (N2.75).

        The compact-immediate form for a small value is PUSH imm8; POP r64,
        which is two stack-engine uops. This five-byte form costs two more
        bytes but one uop, which matters for a shift base materialised every
        iteration of a hot loop.
        """
        if not 0 <= value < 2 ** 32:
            raise NativeBackendError("native backend: immediate out of 32-bit range")
        self.code += (self._rex(0, 0, 0, reg) + bytes([0xB8 | (reg & 7)])
                      + struct.pack("<I", value))

    def mov_load(self, dst: int, disp: int) -> None:
        """MOV r64, [rbp + disp32]."""
        self.code += (self._rex(1, dst, 0, RBP) + b"\x8B"
                      + self._frame_operand(dst, disp))

    def mov_load_base(self, dst: int, base: int, disp: int) -> None:
        """MOV r64, [base + disp] for one slot of a struct block.

        A whole struct value is one run of 8-byte slots reached through an
        address in a register, so one load per slot is enough. The first 16
        slots use the short disp8 form; a larger Linux struct uses disp32.
        """
        self.code += (self._rex(1, dst, 0, base) + b"\x8B"
                      + self._base_operand(dst, base, disp))

    def mov_store_base(self, base: int, disp: int, src: int) -> None:
        """MOV [base + disp], r64 for one slot of a struct block."""
        self.code += (self._rex(1, src, 0, base) + b"\x89"
                      + self._base_operand(src, base, disp))

    def _base_operand(self, reg: int, base: int, disp: int) -> bytes:
        """Encode [base + disp8/disp32], with the SIB byte RSP/R12 bases require."""
        if not 0 <= disp <= 0x7FFFFFFF:
            raise NativeBackendError(
                f"native backend: struct slot displacement {disp} out of range")
        mod, packed = ((1, struct.pack("<b", disp)) if disp <= 127
                       else (2, struct.pack("<i", disp)))
        if (base & 7) == RSP:
            return self._modrm(mod, reg, 4) + self._sib(0, RSP, base) + packed
        return self._modrm(mod, reg, base) + packed

    def load_argument_field(self, base: int, index: int) -> None:
        """MOV RAX, [argument register + field*8]."""
        if base not in ARGUMENT_REGISTERS or index < 0:
            raise NativeBackendError("native backend: invalid struct argument field")
        self.code += (self._rex(1, RAX, 0, base) + b"\x8B"
                      + self._base_operand(RAX, base, 8 * index))

    def mov_store(self, disp: int, src: int) -> None:
        """MOV [rbp + disp32], r64."""
        self.code += (self._rex(1, src, 0, RBP) + b"\x89"
                      + self._frame_operand(src, disp))

    def mov_store_imm32(self, disp: int, value: int) -> None:
        """MOV qword [rbp + disp], sign-extended imm32.

        Under the Linux compact-immediate gate a value in ``-128..127`` is
        written with ``PUSH imm8; POP qword [rbp+disp]`` (N2.65): PUSH
        sign-extends the byte to 64 bits, POP stores it into the slot and
        restores RSP, and neither instruction touches the flags. That is 5 B
        for a disp8 slot (2 + 3) instead of the 8-byte ``REX.W C7 /0`` form,
        and 8 B instead of 11 B for a disp32 slot. The pushed word lives at
        ``[rsp-8]``, below the allocated frame, so the POP cannot overlap the
        slot it writes.
        """
        if self._compact_immediates and -128 <= value <= 127:
            self.push_imm(value)
            self.pop_frame(disp)
            return
        self.code += (self._rex(1, 0, 0, RBP) + b"\xC7"
                      + self._frame_operand(0, disp) + self._i32(value))

    def pop_frame(self, disp: int) -> None:
        """POP qword [rbp + disp] (8F /0): load a slot from the stack top.

        POP r/m64 is 64-bit by default in long mode, so no REX prefix is
        needed; the frame operand keeps the disp8 form when the slot allows
        it (3 B) and disp32 otherwise (6 B). The POP advances RSP by eight,
        undoing the matching PUSH, and no flag is written.
        """
        self.code += b"\x8F" + self._frame_operand(0, disp)

    def mov_load_indexed(self, dst: int, index: int, disp: int) -> None:
        """MOV dst, [rbp + index*8 + disp32] (array element load)."""
        self.code += (self._rex(1, dst, index, RBP) + b"\x8B"
                      + self._frame_operand(dst, disp, index=index))

    def mov_load_indexed_abs(self, dst: int, index: int, data: int,
                             addend: int = 0) -> None:
        """MOV dst, [index*8 + abs32] reading a .data blob word (N2.52)."""
        if index == RSP:
            raise NativeBackendError("native backend: RSP cannot be a load index")
        self.code += (self._rex(1, dst, index, 0) + b"\x8B"
                      + self._modrm(0, dst, 4) + self._sib(3, index, 5))
        self._fixups.append(_Fixup(len(self.code), "abs32", None, data, addend))
        self.code += b"\x00\x00\x00\x00"

    def mov_load_rip_data(self, dst: int, data: int, addend: int = 0) -> None:
        """MOV dst, [RIP + disp32] reading one word of a Linux .data blob."""
        self.code += (self._rex(1, dst, 0, 0) + b"\x8B"
                      + self._modrm(0, dst, 5))
        self._fixups.append(_Fixup(len(self.code), "ripdata_linux", None, data, addend))
        self.code += b"\x00\x00\x00\x00"

    def lea_rip_data_linux(self, reg: int, data: int) -> None:
        """LEA reg, [RIP + disp32] of a Linux .data blob (N2.70)."""
        self.code += (self._rex(1, reg, 0, 0) + b"\x8D"
                      + self._modrm(0, reg, 5))
        self._fixups.append(_Fixup(len(self.code), "ripdata_linux", None, data))
        self.code += b"\x00\x00\x00\x00"

    def movzx_load_base_indexed(self, dst: int, base: int, index: int,
                                scale: int) -> None:
        """MOVZX r32, word [base + index*scale] (0F B7 /r) (N2.70).

        Reads a 16-bit table entry; ``base`` must not be RBP/R13 (mod=00 with
        base 101b is RIP-relative) and ``index`` must not be RSP.
        """
        if scale not in (1, 2, 4, 8) or index == RSP:
            raise NativeBackendError("native backend: invalid indexed word load")
        if (base & 7) == (RBP & 7):
            raise NativeBackendError("native backend: base register needs a displacement")
        self.code += (self._rex(0, dst, index, base) + b"\x0F\xB7"
                      + self._modrm(0, dst, 4)
                      + self._sib({1: 0, 2: 1, 4: 2, 8: 3}[scale], index, base))

    def mov_store16_base(self, base: int, src: int) -> None:
        """MOV word [base], src16 (66 89 /r, mod=00) (N2.70).

        Writes two ASCII digits at once.  ``base`` must not be RBP/R13/RSP/R12
        (mod=00 with base 101b is RIP-relative; RSP/R12 would need a SIB).
        """
        if (base & 7) in (RBP & 7, RSP & 7):
            raise NativeBackendError("native backend: invalid word store base")
        rex = 0x40 | ((src >> 3) << 2) | (base >> 3)
        prefix = b"\x66" + (bytes([rex]) if rex != 0x40 else b"")
        self.code += prefix + b"\x89" + self._modrm(0, src, base)

    def mov_store_indexed(self, index: int, disp: int, src: int) -> None:
        """MOV [rbp + index*8 + disp32], src (array element store)."""
        self.code += (self._rex(1, src, index, RBP) + b"\x89"
                      + self._frame_operand(src, disp, index=index))

    def mov_load_indexed_base(self, dst: int, base: int, index: int) -> None:
        """MOV dst, [base + index*8] for a static .bss or by-reference array."""
        if (base & 7) in (RBP & 7, RSP & 7) or (index & 7) == (RSP & 7):
            raise NativeBackendError("native backend: invalid indexed base operand")
        self.code += (self._rex(1, dst, index, base) + b"\x8B"
                      + self._modrm(0, dst, 4) + self._sib(3, index, base))

    def mov_store_indexed_base(self, base: int, index: int, src: int) -> None:
        """MOV [base + index*8], src for a static .bss or by-reference array."""
        if (base & 7) in (RBP & 7, RSP & 7) or (index & 7) == (RSP & 7):
            raise NativeBackendError("native backend: invalid indexed base operand")
        self.code += (self._rex(1, src, index, base) + b"\x89"
                      + self._modrm(0, src, 4) + self._sib(3, index, base))

    def lea(self, dst: int, disp: int) -> None:
        """LEA r64, [rbp + disp32]."""
        self.code += (self._rex(1, dst, 0, RBP) + b"\x8D"
                      + self._frame_operand(dst, disp))

    def mov_byte_imm(self, disp: int, value: int) -> None:
        """MOV byte [rbp + disp32], imm8."""
        self.code += b"\xC6" + self._frame_operand(0, disp) + bytes([value & 0xFF])

    def mov_byte_imm_base(self, base: int, value: int) -> None:
        """MOV byte [base], imm8 (ModRM mod=00)."""
        if (base & 7) in (RSP & 7, RBP & 7):
            raise NativeBackendError("native backend: unsupported byte store base")
        self.code += (self._rex(0, 0, 0, base) + b"\xC6"
                      + self._modrm(0, 0, base & 7) + bytes([value & 0xFF]))

    def mov_byte_reg(self, base: int, src: int) -> None:
        """MOV byte [base], src8 (ModRM mod=00)."""
        if (base & 7) in (RSP & 7, RBP & 7):
            raise NativeBackendError("native backend: unsupported byte store base")
        # SPL/BPL/SIL/DIL (4-7) exist only with a REX prefix; a 0x40 prefix
        # leaves the full-register base address unchanged.
        rex = 0x40 | ((src >> 3) << 2)
        prefix = b"" if rex == 0x40 and src < 4 else bytes([rex])
        self.code += (prefix + b"\x88"
                      + self._modrm(0, src, base & 7))

    def mov_byte_store_disp(self, disp: int, src: int) -> None:
        """MOV byte [rbp + disp32], src8 for a static bytes buffer element."""
        self.code += (self._byte_rex(r=src, b=0) + b"\x88"
                      + self._frame_operand(src, disp))

    def mov_byte_store_indexed_disp(self, index: int, scale: int, disp: int,
                                    src: int) -> None:
        """MOV byte [rbp + index*scale + disp], src8 (N2.59).

        The element address is part of the store's own memory operand, so a
        bytes store with a register index needs no LEA into RCX first.
        """
        self.code += (self._byte_rex(r=src, b=RBP, x=index) + b"\x88"
                      + self._scaled_frame_operand(src, disp, index, scale))

    def mov_byte_store_base_indexed(self, base: int, index: int, src: int) -> None:
        """MOV byte [base + index], src8 (scale 1, mod=00 SIB) (N2.70).

        A bytes store through a pointer already in ``base`` names the element as
        ``[base + index]`` instead of ``LEA tmp, [base + index]; MOV [tmp], src8``.
        ``base`` must not be RBP/R13 (mod=00 with base 101b is RIP-relative) and
        ``index`` must not be RSP (the no-index SIB field).
        """
        if index == RSP:
            raise NativeBackendError("native backend: RSP cannot be a byte index")
        if (base & 7) == (RBP & 7):
            raise NativeBackendError("native backend: base register needs a displacement")
        rex = 0x40 | ((src >> 3) << 2) | ((index >> 3) << 1) | (base >> 3)
        prefix = bytes([rex]) if rex != 0x40 or src >= 4 else b""
        self.code += (prefix + b"\x88" + self._modrm(0, src, 4)
                      + self._sib(0, index, base))

    def cmp_byte_base_index_imm8(self, base: int, index: int, imm8: int) -> None:
        """CMP byte [base + index], imm8 (80 /7 ib, scale 1, mod=00 SIB) (N2.71).

        A table lookup in the word scanner: ``base`` holds the table address,
        ``index`` the zero-extended byte. ``base`` must not be RBP/R13 and
        ``index`` must not be RSP (the no-index SIB field).
        """
        if index == RSP:
            raise NativeBackendError("native backend: RSP cannot be a byte index")
        if (base & 7) == (RBP & 7):
            raise NativeBackendError("native backend: base register needs a displacement")
        self.code += (self._rex(0, 0, index, base) + b"\x80"
                      + self._modrm(0, 7, 4) + self._sib(0, index, base)
                      + bytes([imm8 & 0xFF]))

    # -- N2.60: baseline SSE2 byte-sum reduction ---------------------------
    def pxor_xmm(self, dst: int, src: int) -> None:
        """PXOR xmm, xmm/m128 (66 0F EF /r): zero or XOR a 128-bit vector."""
        self.code += (b"\x66" + self._rex(0, dst, 0, src) + b"\x0F\xEF"
                      + self._modrm(3, dst, src))

    def movdqu_load_indexed(self, dst: int, index: int, disp: int) -> None:
        """MOVDQU xmm, [rbp + index + disp32] (F3 0F 6F /r), 16 unaligned bytes.

        The index is the same byte offset the scalar ``[rbp + index + disp]``
        access uses, so a 16-byte load needs no pointer arithmetic or LEA.
        """
        if index == RSP:
            raise NativeBackendError("native backend: invalid SSE2 frame index")
        self.code += (b"\xF3" + self._rex(0, dst, index, RBP) + b"\x0F\x6F"
                      + self._scaled_frame_operand(dst, disp, index, 1))

    def psadbw_xmm(self, dst: int, src: int) -> None:
        """PSADBW xmm, xmm (66 0F F6 /r): two 16-bit sums of |byte diff| per lane."""
        self.code += (b"\x66" + self._rex(0, dst, 0, src) + b"\x0F\xF6"
                      + self._modrm(3, dst, src))

    def paddq_xmm(self, dst: int, src: int) -> None:
        """PADDQ xmm, xmm (66 0F D4 /r): add the two 64-bit lanes."""
        self.code += (b"\x66" + self._rex(0, dst, 0, src) + b"\x0F\xD4"
                      + self._modrm(3, dst, src))

    def psrldq_xmm(self, reg: int, count: int) -> None:
        """PSRLDQ xmm, imm8 (66 0F 73 /3 ib): shift the 128-bit value right."""
        if not 0 <= count < 16:
            raise NativeBackendError("native backend: invalid PSRLDQ shift count")
        self.code += (b"\x66" + self._rex(0, 0, 0, reg) + b"\x0F\x73"
                      + self._modrm(3, 3, reg) + bytes([count]))

    def movq_gpr_xmm(self, dst: int, src: int) -> None:
        """MOVQ r64, xmm (66 REX.W 0F 7E /r): low 64 bits of an XMM register."""
        self.code += (b"\x66" + self._rex(1, src, 0, dst) + b"\x0F\x7E"
                      + self._modrm(3, src, dst))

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

    # -- .bss access for the Linux I/O buffers ---------------------------
    def mov_load_rip_bss(self, dst: int, offset: int) -> None:
        """MOV r64, [RIP + disp32] reading one qword of the Linux .bss."""
        self.code += (self._rex(1, dst, 0, 0) + b"\x8B"
                      + self._modrm(0, dst, 5))
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def mov_load_rip_bss32(self, dst: int, offset: int) -> None:
        """MOV r32, [RIP + disp32] zero-extending the low word of a .bss qword (N2.57)."""
        self.code += (self._rex(0, dst, 0, 0) + b"\x8B"
                      + self._modrm(0, dst, 5))
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def mov_store_rip_bss(self, src: int, offset: int) -> None:
        """MOV [RIP + disp32], r64 writing one qword of the Linux .bss."""
        self.code += (self._rex(1, src, 0, 0) + b"\x89"
                      + self._modrm(0, src, 5))
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def mov_store_rip_bss32(self, src: int, offset: int) -> None:
        """MOV [RIP + disp32], r32 writing the low dword of a .bss qword (N2.68).

        The upper word of the qword is already zero (the word only ever holds
        values below 2^32), so the 32-bit store leaves the same 64-bit value
        in one byte less than the 64-bit store.
        """
        self.code += (self._rex(0, src, 0, 0) + b"\x89"
                      + self._modrm(0, src, 5))
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def mov_store_rip_bss_imm8(self, value: int, offset: int) -> None:
        """MOV byte [RIP + disp32], imm8 (7 B, N2.68).

        Writes only the low byte of a .bss qword. Only for a word that starts
        zero and is read as a qword: the other seven bytes stay zero, so the
        64-bit read sees exactly the byte written.
        """
        self.code += b"\xC6" + self._modrm(0, 0, 5)
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset,
                                   addend=1))
        self.code += b"\x00\x00\x00\x00" + bytes([value & 0xFF])

    def cmp_r32_imm(self, reg: int, value: int) -> None:
        """CMP r/m32, imm32 (81 /7; imm8 when it fits) — the 32-bit compare (N2.68).

        Only for a value known to fit in 32 bits: the compare reads the low
        word of the register only.
        """
        if self._compact_immediates and -128 <= value <= 127:
            self.code += (self._rex(0, 0, 0, reg) + b"\x83"
                          + self._modrm(3, 7, reg) + struct.pack("<b", value))
            return
        self.code += (self._rex(0, 0, 0, reg) + b"\x81"
                      + self._modrm(3, 7, reg) + self._i32(value))

    def mov_store_rip_bss_imm32(self, value: int, offset: int) -> None:
        """MOV qword [RIP + disp32], sign-extended imm32 (11 B, N2.56).

        Under the Linux compact-immediate gate a value in ``-128..127`` uses
        ``PUSH imm8; POP qword [RIP+disp32]`` (8 B: 2 + 6) instead, same value
        and flags untouched (N2.65). The disp32 is the last field of the POP,
        so its RIP-relative fixup needs no trailing-byte addend.
        """
        if self._compact_immediates and -128 <= value <= 127:
            self.push_imm(value)
            self.pop_rip_bss(offset)
            return
        self.code += b"\x48\xC7" + self._modrm(0, 0, 5)
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset,
                                   addend=4))
        self.code += b"\x00\x00\x00\x00" + self._i32(value)

    def alu_store_rip_bss(self, opcode: int, src: int, offset: int) -> None:
        """ADD/SUB/AND/OR/XOR qword [RIP + disp32], r64 (N2.67 candidate)."""
        self.code += (self._rex(1, src, 0, 0) + bytes([opcode])
                      + self._modrm(0, src, 5))
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def pop_rip_bss(self, offset: int) -> None:
        """POP qword [RIP + disp32] (8F /0, mod=00 rm=101) onto a .bss word."""
        self.code += b"\x8F\x05"
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def cmp_r64_rip_bss(self, reg: int, offset: int) -> None:
        """CMP r64, [RIP + disp32] against one Linux .bss qword (N2.70).

        Opcode 3B is r64 - r/m64, so the flags are those of
        ``reg - [offset]``: the same subtraction ``MOV tmp, [offset]; CMP reg,
        tmp`` computes in one fewer instruction and three fewer bytes.
        """
        self.code += self._rex(1, reg, 0, 0) + b"\x3B" + self._modrm(0, reg, 5)
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def lea_rip_bss(self, dst: int, offset: int) -> None:
        """LEA r64, [RIP + disp32] of one Linux .bss address."""
        self.code += (self._rex(1, dst, 0, 0) + b"\x8D"
                      + self._modrm(0, dst, 5))
        self._fixups.append(_Fixup(len(self.code), "ripbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def mov_r32_bss(self, reg: int, offset: int) -> None:
        """MOV r32, <absolute address of one Linux .bss word> (5 B, not 7)."""
        self.code += self._rex(0, 0, 0, reg) + bytes([0xB8 | (reg & 7)])
        self._fixups.append(_Fixup(len(self.code), "absbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def lea_bss_base(self, dst: int, base: int, offset: int) -> None:
        """LEA dst, [base + <absolute address of one Linux .bss word>] (N2.58).

        One 7-byte LEA replaces ``MOV edi, addr`` (5 B) plus ``ADD rdi, base``
        (3 B): the base register is added to the absolute .bss address in the
        displacement. ``base`` must not need a SIB byte (not RSP/R12).
        """
        if (base & 7) == (RSP & 7):
            raise NativeBackendError("native backend: lea_bss_base needs a SIB-free base")
        self.code += (self._rex(1, dst, 0, base) + b"\x8D"
                      + self._modrm(2, dst, base & 7))
        self._fixups.append(_Fixup(len(self.code), "absbss", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def rep_movsb(self) -> None:
        """REP MOVSB: copy RCX bytes from [RSI] to [RDI], advancing both."""
        self.code += b"\xF3\xA4"

    # -- arithmetic and logic -------------------------------------------
    def alu_rr(self, opcode: int, dst: int, src: int) -> None:
        """ADD/OR/AND/SUB/XOR/CMP/TEST r/m64, r64 (opcode from _ALU)."""
        self.code += (self._rex(1, src, 0, dst) + bytes([opcode])
                      + self._modrm(3, src, dst))
        self._last_logic_flags = ((self.position(), dst)
                                  if opcode in (0x09, 0x21, 0x31) else None)

    def logic_flags_hold(self, reg: int) -> bool:
        """True when the flags already hold ``TEST reg, reg``'s answer (N2.56)."""
        return (self._last_logic_flags is not None
                and self._last_logic_flags == (self.position(), reg))

    def test_imm(self, reg: int, value: int) -> None:
        """TEST r/m64, imm32 (F7 /0) — AND's flags without writing a result.

        Under the Linux compact-immediate gate a mask in ``0..255`` is tested
        on the low byte only: ``TEST r/m8, imm8`` (``TEST AL, imm8`` for RAX)
        sets ZF from ``(operand & mask) == 0`` exactly as the 64-bit form
        does, because the mask has no bit above bit 7 (N2.65). SF and PF then
        describe the 8-bit result, and every caller consumes only ZF through
        JE/JNE. The byte form is 2 B for RAX and 4 B for a high register
        instead of 7 B. A mask outside ``0..255`` keeps the 64-bit form.
        """
        if self._compact_immediates and 0 <= value <= 255:
            if reg == RAX:
                self.code += b"\xA8" + bytes([value])
            else:
                self.code += (self._byte_rex(0, reg) + b"\xF6"
                              + self._modrm(3, 0, reg & 7) + bytes([value]))
            return
        self.code += (self._rex(1, 0, 0, reg) + b"\xF7"
                      + self._modrm(3, 0, reg) + self._i32(value))

    def zero_r32(self, reg: int) -> None:
        """XOR r32, r32 — the short zero idiom; zero-extends to the full 64-bit register."""
        self.code += self._rex(0, reg, 0, reg) + b"\x31" + self._modrm(3, reg, reg)

    def alu_imm(self, digit: int, dst: int, value: int) -> None:
        """Group-1 64-bit ALU with a sign-extended imm8 or imm32."""
        if digit not in (0, 1, 4, 5, 6, 7):
            raise NativeBackendError("native backend: unsupported immediate ALU operation")
        short = -128 <= value <= 127
        self.code += (self._rex(1, 0, 0, dst) + (b"\x83" if short else b"\x81")
                      + self._modrm(3, digit, dst)
                      + (struct.pack("<b", value) if short else self._i32(value)))
        self._last_logic_flags = ((self.position(), dst)
                                  if digit in (1, 4, 6) else None)

    def imul_rr(self, dst: int, src: int) -> None:
        """IMUL r64, r/m64 (two-operand form; low 64 bits are identical signed/unsigned)."""
        self.code += (self._rex(1, dst, 0, src) + b"\x0F\xAF"
                      + self._modrm(3, dst, src))

    def alu_r64_rmem(self, opcode: int, dst: int, disp: int) -> None:
        """ALU r64, [rbp + disp] (opcode is the r,r/m form: 03/0B/23/2B/33/3B/85)."""
        self.code += (self._rex(1, dst, 0, RBP) + bytes([opcode])
                      + self._frame_operand(dst, disp))

    def imul_r64_rmem(self, dst: int, disp: int) -> None:
        """IMUL r64, [rbp + disp] (REX.W 0F AF /r)."""
        self.code += (self._rex(1, dst, 0, RBP) + b"\x0F\xAF"
                      + self._frame_operand(dst, disp))

    def alu_r64_indexed_base(self, opcode: int, dst: int, base: int, index: int) -> None:
        """ALU r64, [base + index*8] for a static .bss or by-reference word array (N2.72).

        ``opcode`` is the r, r/m form (03/0B/23/2B/33) and ``dst`` receives the
        result, so a read-modify-write of one word array element is one
        memory-operand instruction. ``base`` must not be RBP/RSP and ``index``
        not RSP.
        """
        if (base & 7) in (RBP & 7, RSP & 7) or (index & 7) == (RSP & 7):
            raise NativeBackendError("native backend: invalid indexed base operand")
        self.code += (self._rex(1, dst, index, base) + bytes([opcode])
                      + self._modrm(0, dst, 4) + self._sib(3, index, base))

    def _absbss_operand(self, reg_field: int, index: int, offset: int) -> None:
        """ModRM/SIB/disp32 for ``[index*8 + <absolute .bss word address>]`` (N2.75).

        Linux ELF images load at a fixed low address, so a static .bss word
        array element can be named with a 32-bit absolute displacement and
        ``index*8`` with no base register: ``mod=00, rm=100`` with SIB base
        101b (no base, disp32). The displacement is sign-extended in 64-bit
        mode, so the ``absbss32`` fixup accepts only a fixed-address Linux
        ``.bss`` address below 2**31. ``index`` must not be RSP.
        """
        if (index & 7) == (RSP & 7):
            raise NativeBackendError("native backend: invalid indexed absolute operand")
        self.code += self._modrm(0, reg_field, 4) + self._sib(3, index, 5)
        self._fixups.append(_Fixup(len(self.code), "absbss32", None, offset))
        self.code += b"\x00\x00\x00\x00"

    def mov_load_indexed_abs_bss(self, dst: int, index: int, offset: int) -> None:
        """MOV dst, [index*8 + <absolute .bss word address>] (8B, no base load)."""
        self.code += self._rex(1, dst, index, 0) + b"\x8B"
        self._absbss_operand(dst, index, offset)

    def mov_store_indexed_abs_bss(self, index: int, offset: int, src: int) -> None:
        """MOV [index*8 + <absolute .bss word address>], src (8B, no base load)."""
        self.code += self._rex(1, src, index, 0) + b"\x89"
        self._absbss_operand(src, index, offset)

    def alu_r64_indexed_abs_bss_rm(self, opcode: int, src: int, index: int,
                                   offset: int) -> None:
        """ALU [index*8 + <absolute .bss word address>], src: one RMW (N2.75).

        ``opcode`` is the r/m64, r64 form (01/09/21/29/31): the element is
        updated in memory in one instruction with no base register load.
        """
        self.code += self._rex(1, src, index, 0) + bytes([opcode])
        self._absbss_operand(src, index, offset)

    def alu_r64_rip(self, opcode: int, dst: int, data: int, addend: int = 0) -> None:
        """ALU r64, [RIP + disp32] on a Linux .data word (N2.63).

        ``opcode`` is the r64, r/m64 direction (03/0B/23/2B/33/3B): the
        destination is the register field and the memory operand is the
        literal's pooled .data word. Naming the word directly replaces the
        ten-byte ``MOVABS RCX`` plus three-byte register ALU with one
        seven-byte instruction.
        """
        self.code += self._rex(1, dst, 0, 0) + bytes([opcode])
        self.code += self._rip_operand(dst, data, addend)

    def imul_r64_rip(self, dst: int, data: int, addend: int = 0) -> None:
        """IMUL r64, [RIP + disp32] (REX.W 0F AF /r) on a .data word (N2.63)."""
        self.code += self._rex(1, dst, 0, 0) + b"\x0F\xAF"
        self.code += self._rip_operand(dst, data, addend)

    def _rip_operand(self, reg_field: int, data: int, addend: int) -> bytes:
        """MOD=00, R/M=101: [RIP + disp32] with a Linux .data fixup (N2.55)."""
        self._fixups.append(_Fixup(len(self.code) + 1, "ripdata_linux", None, data, addend))
        return self._modrm(0, reg_field, 5) + b"\x00\x00\x00\x00"

    def unary_group3_rip(self, digit: int, data: int, addend: int = 0) -> None:
        """Group-3 F7 /digit on a Linux .data word: MUL [RIP+disp32] (N2.55)."""
        self.code += self._rex(1, 0, 0, 0) + b"\xF7"
        self.code += self._rip_operand(digit, data, addend)

    def imul_imm(self, dst: int, src: int, value: int) -> None:
        """IMUL r64, r/m64, sign-extended immediate; low 64 bits only."""
        short = -128 <= value <= 127
        self.code += (self._rex(1, dst, 0, src) + (b"\x6B" if short else b"\x69")
                      + self._modrm(3, dst, src)
                      + (struct.pack("<b", value) if short else self._i32(value)))

    def unary_group3(self, digit: int, reg: int) -> None:
        """Group-3 F7 /digit r64: NOT(2), NEG(3), DIV(6), IDIV(7)."""
        self.code += self._rex(1, 0, 0, reg) + b"\xF7" + self._modrm(3, digit, reg)

    def cqo(self) -> None:
        self.code += b"\x48\x99"

    def shift_cl(self, reg: int, left: bool) -> None:
        """SHL(4)/SHR(5) r/m64, CL."""
        self.code += (self._rex(1, 0, 0, reg) + b"\xD3"
                      + self._modrm(3, 4 if left else 5, reg))

    def shift_imm(self, reg: int, left: bool, count: int) -> None:
        """SHL/SHR r/m64, imm8; callers handle zero and overshifts."""
        if not 1 <= count < 64:
            raise NativeBackendError("native backend: invalid immediate shift count")
        if count == 1:
            self.code += (self._rex(1, 0, 0, reg) + b"\xD1"
                          + self._modrm(3, 4 if left else 5, reg))
            return
        self.code += (self._rex(1, 0, 0, reg) + b"\xC1"
                      + self._modrm(3, 4 if left else 5, reg) + bytes([count]))

    def sar_imm(self, reg: int, count: int) -> None:
        """SAR r/m64, imm8 — arithmetic (sign-propagating) right shift."""
        if not 1 <= count < 64:
            raise NativeBackendError("native backend: invalid immediate shift count")
        if count == 1:
            self.code += (self._rex(1, 0, 0, reg) + b"\xD1"
                          + self._modrm(3, 7, reg))
            return
        self.code += (self._rex(1, 0, 0, reg) + b"\xC1"
                      + self._modrm(3, 7, reg) + bytes([count]))

    def lea_scaled(self, dst: int, base: int, index: int, scale: int) -> None:
        """LEA r64, [base + index*scale] for a scale of 1, 2, 4 or 8.

        Used by the N2.8 strength reduction: ``LEA RAX, [RAX+RAX*2]`` computes
        ``3*RAX`` in one 1-cycle instruction instead of a 3-cycle ``IMUL``.
        Rejects the encodings whose mod=00 form means something else: an index
        field of 100b is "no index" (RSP) -- R12 is a normal index because its
        REX.X bit is set -- and a base field of 101b is disp32, which covers
        both RBP and R13 and is why ``lea_scaled_disp`` exists (N2.12).
        """
        if scale not in (1, 2, 4, 8):
            raise NativeBackendError(f"native backend: invalid LEA scale {scale}")
        if index == RSP:
            raise NativeBackendError("native backend: RSP cannot be a LEA index")
        if (base & 7) == (RBP & 7):
            raise NativeBackendError("native backend: RBP-based LEA needs a displacement")
        self.code += (self._rex(1, dst, index, base) + b"\x8D"
                      + self._modrm(0, dst, 4)
                      + self._sib({1: 0, 2: 1, 4: 2, 8: 3}[scale], index, base))

    def lea_scaled_disp(self, dst: int, base: int, index: int, scale: int,
                        displacement: int) -> None:
        """LEA with a signed displacement (including R13/R12 bases)."""
        if scale not in (1, 2, 4, 8) or index == RSP:
            raise NativeBackendError("native backend: invalid scaled LEA operand")
        short = -128 <= displacement <= 127
        self.code += (self._rex(1, dst, index, base) + b"\x8D"
                      + self._modrm(1 if short else 2, dst, 4)
                      + self._sib({1: 0, 2: 1, 4: 2, 8: 3}[scale], index, base)
                      + (struct.pack("<b", displacement) if short else self._i32(displacement)))

    def lea_disp(self, dst: int, base: int, disp: int) -> None:
        """LEA r64, [base + disp] (single base register, disp8 when it fits).

        Used by the N2.48 add/sub fold: ``MOV dst, base; ADD/SUB dst, imm``
        becomes one ``LEA dst, [base + imm]``. RSP/R12 bases need a SIB byte
        with no index; RBP/R13 bases need an explicit displacement (mod=00
        with base 101b is RIP-relative, not RBP).
        """
        if not -2 ** 31 <= disp < 2 ** 31:
            raise NativeBackendError(
                f"native backend: LEA displacement {disp} out of 32-bit range")
        short = -128 <= disp <= 127
        if (base & 7) == (RSP & 7):
            mod = 1 if short else 2
            self.code += (self._rex(1, dst, 0, base) + b"\x8D"
                          + self._modrm(mod, dst, 4)
                          + self._sib(0, RSP, base)
                          + (struct.pack("<b", disp) if short else self._i32(disp)))
            return
        if disp == 0 and (base & 7) != (RBP & 7):
            self.code += (self._rex(1, dst, 0, base) + b"\x8D"
                          + self._modrm(0, dst, base))
            return
        mod = 1 if short else 2
        self.code += (self._rex(1, dst, 0, base) + b"\x8D"
                      + self._modrm(mod, dst, base)
                      + (struct.pack("<b", disp) if short else self._i32(disp)))

    def cmp_ri32(self, reg: int, value: int) -> None:
        """CMP r/m64, sign-extended immediate; imm8 when the value encodes"""
        if self._compact_immediates and -128 <= value <= 127:
            self.code += (self._rex(1, 0, 0, reg) + b"\x83"
                          + self._modrm(3, 7, reg) + struct.pack("<b", value))
            return
        self.code += (self._rex(1, 0, 0, reg) + b"\x81"
                      + self._modrm(3, 7, reg) + self._i32(value))

    def cmp_rax_imm32(self, value: int) -> None:
        """CMP RAX, imm32 — the 6-byte accumulator form of CMP r64, imm32 (N2.57).

        The ModRM form cmp_ri32 is 7 bytes (and some tests assert its bytes),
        so this is a separate method for the one place that can use it.
        """
        if not -2 ** 31 <= value < 2 ** 31:
            raise NativeBackendError("native backend: CMP RAX immediate out of range")
        self.code += self._rex(1, 0, 0, RAX) + b"\x3D" + self._i32(value)

    def add_ri32(self, reg: int, value: int) -> None:
        """ADD r/m64, sign-extended immediate; imm8 when the value encodes."""
        if value == 0:
            return
        if self._compact_immediates and -128 <= value <= 127:
            self.code += (self._rex(1, 0, 0, reg) + b"\x83"
                          + self._modrm(3, 0, reg) + struct.pack("<b", value))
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
        """CMP qword [rbp + disp], sign-extended immediate (imm8 when it fits)."""
        if self._compact_immediates and -128 <= value <= 127:
            self.code += (self._rex(1, 0, 0, RBP) + b"\x83"
                          + self._frame_operand(7, disp) + struct.pack("<b", value))
            return
        self.code += (self._rex(1, 0, 0, RBP) + b"\x81"
                      + self._frame_operand(7, disp) + self._i32(value))

    def cmp_mem_imm_indexed(self, index: int | None, disp: int, value: int) -> None:
        """CMP qword [rbp + index*8 + disp], imm32 (imm8 when it fits, N2.56)."""
        if self._compact_immediates and -128 <= value <= 127:
            self.code += (self._rex(1, 0, index or 0, RBP) + b"\x83"
                          + self._frame_operand(7, disp, index=index)
                          + struct.pack("<b", value))
            return
        self.code += (self._rex(1, 0, index or 0, RBP) + b"\x81"
                      + self._frame_operand(7, disp, index=index) + self._i32(value))

    def mem_add_imm8(self, disp: int, value: int) -> None:
        """ADD qword [rbp + disp32], imm8."""
        self.code += (self._rex(1, 0, 0, RBP) + b"\x83"
                      + self._frame_operand(0, disp) + bytes([value]))

    def mem_alu_imm(self, digit: int, disp: int, value: int) -> None:
        """Group-1 64-bit ALU with a sign-extended immediate into [rbp + disp]."""
        short = -128 <= value <= 127
        self.code += (self._rex(1, 0, 0, RBP) + (b"\x83" if short else b"\x81")
                      + self._frame_operand(digit, disp)
                      + (struct.pack("<b", value) if short else self._i32(value)))

    def mem_alu_rr(self, opcode: int, disp: int, src: int) -> None:
        """ALU [rbp + disp], r64 (opcode from _ALU: the r/m, r form)."""
        self.code += (self._rex(1, src, 0, RBP) + bytes([opcode])
                      + self._frame_operand(src, disp))

    def mem_alu_rr_indexed(self, opcode: int, index: int, disp: int, src: int) -> None:
        """ALU [rbp + index*8 + disp], r64 (opcode from _ALU: the r/m, r form).

        One memory-operand read-modify-write of an indexed frame word with a
        register source (N2.78).
        """
        if index == RSP:
            raise NativeBackendError("native backend: invalid indexed frame operand")
        self.code += (self._rex(1, src, index, RBP) + bytes([opcode])
                      + self._frame_operand(src, disp, index=index))

    def mem_alu_imm_indexed(self, digit: int, index: int, disp: int, value: int) -> None:
        """Group-1 64-bit ALU with a sign-extended immediate into [rbp + index*8 + disp]."""
        short = -128 <= value <= 127
        self.code += (self._rex(1, 0, index, RBP) + (b"\x83" if short else b"\x81")
                      + self._frame_operand(digit, disp, index=index)
                      + (struct.pack("<b", value) if short else self._i32(value)))

    def mem_inc_dec_indexed(self, index: int, disp: int, inc: bool) -> None:
        """INC/DEC qword [rbp + index*8 + disp] (FF /0 or FF /1)."""
        self.code += (self._rex(1, 0, index, RBP) + b"\xFF"
                      + self._frame_operand(0 if inc else 1, disp, index=index))

    def mem_inc_dec(self, disp: int, inc: bool) -> None:
        """INC/DEC qword [rbp + disp] (FF /0 or FF /1)."""
        self.code += (self._rex(1, 0, 0, RBP) + b"\xFF"
                      + self._frame_operand(0 if inc else 1, disp))

    def mem_shift_imm(self, disp: int, left: bool, count: int) -> None:
        """SHL/SHR qword [rbp + disp], imm8; callers handle zero and overshifts."""
        if not 1 <= count < 64:
            raise NativeBackendError("native backend: invalid immediate shift count")
        digit = 4 if left else 5
        if count == 1:
            self.code += (self._rex(1, 0, 0, RBP) + b"\xD1"
                          + self._frame_operand(digit, disp))
            return
        self.code += (self._rex(1, 0, 0, RBP) + b"\xC1"
                      + self._frame_operand(digit, disp) + bytes([count]))

    def setcc(self, condition: int) -> None:
        """SETcc AL (condition is the low nibble of the opcode)."""
        self.code += b"\x0F" + bytes([0x90 | condition]) + self._modrm(3, 0, RAX)

    # -- N2.13: byte-granular boolean accumulation -----------------------
    @staticmethod
    def _byte_rex(r: int = 0, b: int = 0, x: int = 0) -> bytes:
        """REX for an 8-bit operand pair.

        Registers 0-3 have a legacy byte encoding that needs no prefix;
        SPL/BPL/SIL/DIL (4-7) and R8B-R15B (8-15) exist only with REX, so any
        operand above 3 forces the prefix even when it carries no bit.
        """
        value = 0x40 | ((r >> 3) << 2) | ((x >> 3) << 1) | (b >> 3)
        if value == 0x40 and r < 4 and b < 4:
            return b""
        return bytes([value])

    def setcc_byte(self, condition: int, reg: int) -> None:
        """SETcc r8 (any byte register): 1 when the condition holds, else 0.

        Only the low byte is written, so the rest of the register keeps whatever
        a previous accumulation left there; the value is only ever consumed as
        a byte by ``AND``/``OR``/``TEST``.
        """
        self.code += (self._byte_rex(0, reg) + b"\x0F"
                      + bytes([0x90 | condition]) + self._modrm(3, 0, reg))

    def alu8_mem_imm_indexed(self, digit: int, index: int, scale: int, disp: int,
                             imm8: int) -> None:
        """Group-1 8-bit ALU immediate on [rbp + index*scale + disp] (N2.70).

        The byte read-modify-write names the indexed frame byte itself instead
        of materialising its address into RCX with a LEA first. The prefix is
        emitted only when the index register needs REX.X (R8-R15).
        """
        if digit not in (0, 1, 4, 5, 6, 7):
            raise NativeBackendError("native backend: unsupported byte immediate ALU operation")
        if scale != 1 or index == RSP:
            raise NativeBackendError("native backend: invalid indexed byte operand")
        prefix = bytes([0x40 | ((index >> 3) << 1)]) if index >= 8 else b""
        self.code += (prefix + b"\x80"
                      + self._scaled_frame_operand(digit, disp, index, scale)
                      + bytes([imm8 & 0xFF]))

    def alu8_mem_imm(self, digit: int, base: int, imm8: int) -> None:
        """Group-1 8-bit ALU immediate on [base] (mod=00, no displacement).

        ``80 /digit ib`` needs a memory base that mod=00 can encode: RSP/RBP
        (and their R12/R13 extensions) mean SIB/disp32 instead, so those are
        refused rather than silently encoding another address form.
        """
        if digit not in (0, 1, 4, 5, 6, 7):
            raise NativeBackendError("native backend: unsupported byte immediate ALU operation")
        if (base & 7) in (RSP & 7, RBP & 7):
            raise NativeBackendError("native backend: invalid byte-immediate memory base")
        self.code += (self._rex(0, 0, 0, base) + b"\x80"
                      + self._modrm(0, digit, base & 7) + bytes([imm8 & 0xFF]))

    def alu8_rr(self, opcode: int, dst: int, src: int) -> None:
        """ADD/OR/AND/SUB/XOR r/m8, r8 (opcode from ``_ALU``)."""
        self.code += (self._byte_rex(src, dst) + bytes([opcode])
                      + self._modrm(3, src, dst))

    def test8_rr(self, reg: int) -> None:
        """TEST r8, r8 — zero byte sets ZF without touching the register."""
        self.code += self._byte_rex(reg, reg) + b"\x84" + self._modrm(3, reg, reg)

    def xor8_imm1(self, reg: int) -> None:
        """XOR r8, 1 — the boolean complement of a 0/1 byte."""
        self.code += (self._byte_rex(0, reg) + b"\x80"
                      + self._modrm(3, 6, reg) + b"\x01")

    def cmov_rr(self, condition: int, dst: int, src: int) -> None:
        """CMOVcc r64, r64 (0F 4x /r): src into dst when the condition holds."""
        self.code += (self._rex(1, dst, 0, src) + b"\x0F"
                      + bytes([0x40 | condition]) + self._modrm(3, dst, src))

    def movzx_eax_al(self) -> None:
        self.code += b"\x0F\xB6\xC0"

    def movsxd_rax_eax(self) -> None:
        self.code += b"\x48\x63\xC0"

    # -- stack, control flow, system calls -------------------------------
    def push_imm(self, value: int) -> None:
        """PUSH imm8/imm32 (sign-extended to 64 bits)."""
        if -128 <= value <= 127:
            self.code += b"\x6A" + struct.pack("<b", value)
        else:
            self.code += b"\x68" + self._i32(value)

    def push(self, reg: int) -> None:
        self.code += self._rex(0, 0, 0, reg) + bytes([0x50 | (reg & 7)])

    def pop(self, reg: int) -> None:
        self.code += self._rex(0, 0, 0, reg) + bytes([0x58 | (reg & 7)])

    def leave(self) -> None:
        self.code += b"\xC9"

    def enter_frame(self, frame_size: int) -> None:
        """PUSH RBP; MOV RBP, RSP; SUB RSP, imm32 — the frame prologue.

        N2.68 emitted ENTER imm16, 0 here (4 B). A 2026-12-31 execution-time
        check (June Agent's PR #500 feedback) measured ENTER costing about
        10 % CPU on output-heavy Linux programs that call helpers often
        (fizzbuzz 1.17-1.19x, wordcount 1.06-1.08x, a compute-heavy loop
        1.00x), so the prologue is the three instructions again.
        """
        self.push(RBP)
        self.mov_rr(RBP, RSP)
        if frame_size:
            self.add_ri32(RSP, -frame_size)

    def ret(self) -> None:
        self.code += b"\xC3"

    def syscall(self) -> None:
        self.code += b"\x0F\x05"

    def int80(self) -> None:
        """INT 0x80 — the kernel's CPL3 register syscall gate."""
        self.code += b"\xCD\x80"

    # -- ring-0 port I/O (the `kernel` target) ---------------------------
    def out_imm8_al(self, port: int) -> None:
        """OUT imm8, AL — only encodable for ports below 256."""
        if not 0 <= port < 256:
            raise NativeBackendError(
                f"native backend: port {port:#06x} needs OUT DX, AL")
        self.code += b"\xE6" + bytes([port])

    def out_dx_al(self) -> None:
        """OUT DX, AL."""
        self.code += b"\xEE"

    def mov_dx_imm32(self, port: int) -> None:
        """MOV EDX, imm32 — the low 16 bits become the OUT DX port."""
        if not 0 <= port < 0x10000:
            raise NativeBackendError(f"native backend: port {port:#x} out of range")
        self.code += b"\xBA" + struct.pack("<I", port)

    def mov_al_imm8(self, value: int) -> None:
        """MOV AL, imm8 (port data byte)."""
        self.code += b"\xB0" + bytes([value & 0xFF])

    def cli(self) -> None:
        self.code += b"\xFA"

    def hlt(self) -> None:
        self.code += b"\xF4"

    def inc_rr(self, reg: int) -> None:
        """INC r64 (FF /0)."""
        self.code += self._rex(1, 0, 0, reg) + b"\xFF" + self._modrm(3, 0, reg)

    def dec_rr(self, reg: int) -> None:
        """DEC r64 (FF /1)."""
        self.code += self._rex(1, 0, 0, reg) + b"\xFF" + self._modrm(3, 1, reg)

    def movzx_load(self, dst: int, disp: int) -> None:
        """MOVZX r32, byte [rbp + disp32] — zero-extends the byte to 64 bits."""
        self.code += (self._rex(0, dst, 0, RBP) + b"\x0F\xB6"
                      + self._frame_operand(dst, disp))

    def movzx_load_base(self, dst: int, base: int) -> None:
        """MOVZX r32, byte [base] (base must not be RSP/RBP/R12/R13)."""
        if (base & 7) in (RSP & 7, RBP & 7):
            raise NativeBackendError("native backend: unsupported byte load base")
        self.code += (self._rex(0, dst, 0, base) + b"\x0F\xB6"
                      + self._modrm(0, dst, base & 7))

    def movzx_load_indexed_disp(self, dst: int, index: int, scale: int,
                                disp: int) -> None:
        """MOVZX r32, byte [rbp + index*scale + disp] (N2.59).

        A bytes load with a register index reads the frame buffer through its
        own memory operand instead of forming the address in RAX with a LEA.
        The destination is written only after the effective address is formed,
        so ``dst`` and ``index`` may be the same register (RAX).
        """
        self.code += (self._rex(0, dst, index, RBP) + b"\x0F\xB6"
                      + self._scaled_frame_operand(dst, disp, index, scale))

    def mov_byte_load(self, dst: int, base: int) -> None:
        """MOV r8, [base] (ModRM mod=00; base must not be RSP/RBP/R12/R13)."""
        if (base & 7) in (RSP & 7, RBP & 7):
            raise NativeBackendError("native backend: unsupported byte load base")
        self.code += (self._rex(0, dst, 0, base) + b"\x8A"
                      + self._modrm(0, dst, base & 7))

    def lea_rip_blob(self, reg: int, blob: int) -> None:
        """LEA r64, [RIP + disp32] onto a ``.rodata`` blob, as a relocation."""
        self.code += (self._rex(1, reg, 0, 0) + b"\x8D"
                      + self._modrm(0, reg, 5))
        self._fixups.append(_Fixup(len(self.code), "blobrel", None, blob))
        self.code += b"\x00\x00\x00\x00"

    def ud2(self) -> None:
        self.code += b"\x0F\x0B"

    def rep_stosq(self) -> None:
        self.code += b"\xF3\x48\xAB"

    def _rel32(self, opcode: bytes, label: int) -> None:
        self.code += opcode
        self._fixups.append(_Fixup(len(self.code), "rel32", label))
        self.code += b"\x00\x00\x00\x00"

    def _branch(self, long_opcode: bytes, short_opcode: bytes, label: int,
                kind: str) -> None:
        """Emit a jump in its long form and remember it as a rel8 candidate.

        The long form (``JMP rel32`` / ``Jcc rel32``) is what every other image
        keeps, byte for byte. When ``relax_branches`` is on, the site is also
        recorded so ``relax_branches()`` can shrink it to rel8 after the whole
        body is emitted (N2.14).
        """
        if self._relaxed:  # pragma: no cover - internal invariant
            raise AssertionError("branch emitted after branch relaxation")
        self.code += long_opcode
        self._fixups.append(_Fixup(len(self.code), "rel32", label))
        self.code += b"\x00\x00\x00\x00"
        offset = len(self.code) - len(long_opcode) - 4
        self.branches.append((offset, kind))
        if self._relax_branches:
            self._branches.append(_Branch(offset, long_opcode, short_opcode, label,
                                          len(self._fixups) - 1))

    def jmp(self, label: int) -> None:
        self._branch(b"\xE9", b"\xEB", label, "jmp")

    def jcc(self, condition: int, label: int) -> None:
        self._branch(b"\x0F" + bytes([0x80 | condition]), bytes([0x70 | condition]),
                     label, "jcc")

    def call(self, label: int) -> None:
        self._rel32(b"\xE8", label)

    def _drop_fallthrough_jumps(self, sites: list[_Branch]) -> list[_Branch]:
        """Delete a ``JMP`` whose target is the byte right after it (N2.27).

        A ``<halt/>`` at the end of the entry body, and a loop whose back edge
        is the last thing in its body, emit ``JMP rel32`` with the label bound
        on the very next byte. The jump can only fall through, so dropping it
        changes nothing observable: it writes no register, flag or memory and
        control reaches the same byte. Only the four-byte-displacement ``JMP``
        is eligible; a conditional branch is left to the rel8 relaxation below.
        This runs only when branch relaxation is on -- the Linux gate -- so the
        Ring3 and kernel images keep every byte exactly.
        """
        drops = [index for index, site in enumerate(sites)
                 if site.long_opcode == b"\xE9"
                 and self._labels[site.label] == site.offset + 5]
        if not drops:
            return sites
        removed: list[tuple[int, int]] = []
        total = 0
        for index in sorted(drops, key=lambda position: sites[position].offset):
            total += 5
            removed.append((sites[index].offset + 5, total))

        def shifted(offset: int) -> int:
            gone = 0
            for end, delta in removed:
                if end <= offset:
                    gone = delta
                else:
                    break
            return offset - gone

        drop_fixups = {sites[index].fixup for index in drops}
        drop_offsets = {sites[index].offset for index in drops}
        compact = bytearray()
        cursor = 0
        for index in sorted(drops, key=lambda position: sites[position].offset):
            site = sites[index]
            compact += self.code[cursor:site.offset]
            cursor = site.offset + 5
        compact += self.code[cursor:]
        self.code = compact
        self._labels = {label: shifted(offset)
                        for label, offset in self._labels.items()}
        self.branches = [(shifted(offset), kind) for offset, kind in self.branches
                         if offset not in drop_offsets]
        kept = []
        renumbered: dict[int, int] = {}
        for index, fixup in enumerate(self._fixups):
            if index in drop_fixups:
                continue
            fixup.offset = shifted(fixup.offset)
            renumbered[index] = len(kept)
            kept.append(fixup)
        self._fixups = kept
        self.relocations = [_BlobRelocation(shifted(item.offset), item.addend, item.blob)
                            for item in self.relocations]
        return [_Branch(shifted(site.offset), site.long_opcode, site.short_opcode,
                        site.label, renumbered[site.fixup])
                for index, site in enumerate(sites) if index not in set(drops)]

    def relax_branches(self) -> None:
        """Rewrite every reachable jump as rel8, to a fixpoint (N2.14).

        A rel32 ``Jcc`` is six bytes and a rel32 ``JMP`` five where rel8 needs
        two each, and most branches this backend emits are loop edges and
        ``<if>`` skips that fit easily. The decision is made after the whole
        body exists, because a jump can only be shrunk once its target's final
        position is known, and shrinking one jump moves every later byte.

        The rule is a fixpoint over the emitted layout. A branch is tried by
        building the layout with its own shrink applied and asking whether the
        displacement it would then have still fits in ``-128 .. 127``; that
        trial layout is what makes the forward case (the target moves with the
        branch) and the backward case (only the branch's end moves) come out
        right instead of double-counting one of them. Shrinking any branch can
        only bring other branches closer, so the fixpoint is reached
        monotonically and no branch can fall out of range after being shrunk.
        A branch that does not fit keeps its long form, its ``rel32`` fixup and
        its exact current bytes.

        Labels, fixups and linker relocations are remapped to the new layout;
        a shrunk branch drops the ``rel32`` fixup it contributed and carries
        its one-byte displacement itself. Everything that follows -- data
        blob addresses, Ring3 RIP-relative data, and the ELF layout computed
        from ``size()`` -- is therefore computed on the shrunk code.
        """
        sites = self._branches
        self._branches = []
        self._relaxed = True
        if not sites:
            return
        for site in sites:
            if site.label not in self._labels:  # pragma: no cover - invariant
                raise AssertionError(f"label {site.label} never bound")
        sites = self._drop_fallthrough_jumps(sites)
        if not sites:
            return

        def layout(chosen) -> list[tuple[int, int]]:
            """(old end, cumulative shrink) for every shrunk branch, in order."""
            edges: list[tuple[int, int]] = []
            total = 0
            for index in sorted(chosen, key=lambda position: sites[position].offset):
                site = sites[index]
                total += (len(site.long_opcode) + 4) - (len(site.short_opcode) + 1)
                edges.append((site.offset + len(site.long_opcode) + 4, total))
            return edges

        @staticmethod
        def shifted(offset: int, edges: list[tuple[int, int]]) -> int:
            total = 0
            for end, delta in edges:
                if end <= offset:
                    total = delta
                else:
                    break
            return offset - total

        shrunk: set[int] = set()
        changed = True
        while changed:
            edges = layout(shrunk)
            changed = False
            for index, site in enumerate(sites):
                if index in shrunk:
                    continue
                # The distance this branch would have if it already were
                # short: the layout with its own shrink applied. ``shifted``
                # moves a label past this branch's long end with it and leaves
                # one before it alone, which is exactly the difference between
                # the forward and backward cases.
                trial = layout(shrunk | {index})
                start = shifted(site.offset, trial)
                target = shifted(self._labels[site.label], trial)
                if -128 <= target - (start + len(site.short_opcode) + 1) <= 127:
                    shrunk.add(index)
                    changed = True
        if not shrunk:
            return

        edges = layout(shrunk)
        drops: set[int] = set()
        compact = bytearray()
        cursor = 0
        for index in sorted(shrunk, key=lambda position: sites[position].offset):
            site = sites[index]
            compact += self.code[cursor:site.offset]
            start = len(compact)
            displacement = shifted(self._labels[site.label], edges) - (
                start + len(site.short_opcode) + 1)
            if not -128 <= displacement <= 127:  # pragma: no cover - decision rule
                raise AssertionError("relaxed branch lost its rel8 range")
            compact += site.short_opcode + struct.pack("<b", displacement)
            cursor = site.offset + len(site.long_opcode) + 4
            drops.add(site.fixup)
        compact += self.code[cursor:]

        self._labels = {label: shifted(offset, edges)
                        for label, offset in self._labels.items()}
        self.branches = [(shifted(offset, edges), kind) for offset, kind in self.branches]
        kept = []
        for index, fixup in enumerate(self._fixups):
            if index in drops:
                continue
            fixup.offset = shifted(fixup.offset, edges)
            kept.append(fixup)
        self._fixups = kept
        self.relocations = [_BlobRelocation(shifted(item.offset, edges), item.addend, item.blob)
                            for item in self.relocations]
        self.code = compact

    # -- patching --------------------------------------------------------
    def patch(self, base_address: int, data_addresses: list[int], *,
              relative_data_base: int | None = None,
              bss_offset: int | None = None, text_offset: int = 0) -> None:
        """Resolve labels and data addresses.

        ``relative_data_base`` is ``None`` for the Linux image (data blobs are
        absolute addresses at ``base_address + offset``) and the final code
        length for the Ring3 image (data follows the code in the same page, so
        a RIP-relative displacement is ``code_end + offset - next_ip``).
        ``bss_offset`` is the Linux .bss offset from ``base_address`` and
        ``text_offset`` the Linux code's file offset, used by the RIP-relative
        .bss fixups.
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
                value = base_address + data_addresses[fixup.data] + fixup.addend
                if not 0 <= value < 2 ** 32:
                    raise NativeBackendError("native backend: image address exceeds 32-bit")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<I", value)
            elif fixup.kind == "ripdata_linux":
                assert fixup.data is not None
                value = data_addresses[fixup.data] + fixup.addend - (
                    text_offset + fixup.offset + 4)
                if not -2 ** 31 <= value < 2 ** 31:
                    raise NativeBackendError(
                        "native backend: Linux data displacement exceeds 32-bit range")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<i", value)
            elif fixup.kind == "ripdata":
                assert fixup.data is not None
                if relative_data_base is None:  # pragma: no cover - invariant
                    raise AssertionError("RIP-relative data address outside the Ring3 image")
                value = relative_data_base + data_addresses[fixup.data] - (fixup.offset + 4)
                if not -2 ** 31 <= value < 2 ** 31:
                    raise NativeBackendError(
                        "native backend: Ring3 data displacement exceeds 32-bit range")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<i", value)
            elif fixup.kind == "absbss":
                assert fixup.data is not None
                if bss_offset is None:  # pragma: no cover - invariant
                    raise AssertionError("absolute .bss address outside the Linux image")
                value = base_address + bss_offset + fixup.data
                if not 0 <= value < 2 ** 32:
                    raise NativeBackendError("native backend: .bss address exceeds 32-bit")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<I", value)
            elif fixup.kind == "absbss32":
                # A 64-bit addressing displacement in [index*8 + disp32] is
                # sign-extended, so the absolute Linux .bss address must stay
                # below 2**31 for the encoded operand to name it (N2.75).
                assert fixup.data is not None
                if bss_offset is None:
                    raise NativeBackendError("absolute .bss addressing needs the fixed-address Linux image")
                value = base_address + bss_offset + fixup.data
                if not 0 <= value < 2 ** 31:
                    raise NativeBackendError("native backend: .bss address exceeds the signed 32-bit displacement")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<I", value)
            elif fixup.kind == "ripbss":
                assert fixup.data is not None
                if bss_offset is None:  # pragma: no cover - invariant
                    raise AssertionError("RIP-relative .bss address outside the Linux image")
                # addend is the bytes after the disp32 field (4 for the
                # immediate-store form, 0 otherwise).
                value = (bss_offset + fixup.data) - (
                    text_offset + fixup.offset + 4 + fixup.addend)
                if not -2 ** 31 <= value < 2 ** 31:
                    raise NativeBackendError(
                        "native backend: .bss displacement exceeds 32-bit range")
                self.code[fixup.offset:fixup.offset + 4] = struct.pack("<i", value)
            elif fixup.kind == "blobrel":
                assert fixup.data is not None
                # A relocatable object has no final address, so the linker
                # computes S + A - P later; the addend -4 makes the RIP-
                # relative target the blob itself (next IP = P + 4).
                self.relocations.append(
                    _BlobRelocation(fixup.offset, -4, fixup.data))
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

# The r64, r/m64 direction of the same operations (the memory-operand forms).
_ALU_RM = {"add": 0x03, "or": 0x0B, "and": 0x23, "sub": 0x2B,
           "xor": 0x33, "cmp": 0x3B, "test": 0x85}

# The r/m64, r64 direction: the destination is the memory operand, so one
# instruction reads, combines and writes back the element (N2.75).
_ALU_RMW = {"add": 0x01, "or": 0x09, "and": 0x21, "sub": 0x29,
            "xor": 0x31}

# Scalar binary operators whose result does not depend on operand order, so the
# emitter may lower the nested side first when the other side is a single load.
# Restricting the swap to these operators keeps every non-commutative case
# (``-``, ``/``, ``%``, shifts, comparisons) on its source order unconditionally.
_COMMUTATIVE_OPERATORS = frozenset({BinaryOp.ADD, BinaryOp.MUL, BinaryOp.AND,
                                    BinaryOp.OR, BinaryOp.XOR})

# Binary operators whose right operand must be in RCX whatever its home is:
# ``SHL``/``SHR`` shift by CL and ``DIV``/``MOD`` divide by RCX. Their operand
# therefore keeps the copy, so a register home buys them nothing (N2.9).
_RCX_OPERAND_OPERATORS = frozenset({BinaryOp.SHL, BinaryOp.SHR,
                                    BinaryOp.DIV, BinaryOp.MOD})

# Inverse of every condition code this backend can produce, used to lower a
# comparison straight into the branch that consumes its boolean result.
_INVERSE_CONDITION = {"e": "ne", "ne": "e", "b": "ae", "ae": "b",
                      "be": "a", "a": "be", "l": "ge", "ge": "l",
                      "le": "g", "g": "le"}

# The condition after the two CMP operands trade places (N2.56).
_SWAPPED_CONDITION = {"e": "e", "ne": "ne", "b": "a", "a": "b",
                      "be": "ae", "ae": "be", "l": "g", "g": "l",
                      "le": "ge", "ge": "le"}

_MOV_RAX_RDX = b"\x48\x89\xD0"   # MOV RAX, RDX

# Small multipliers whose product one LEA computes in a single 1-cycle
# instruction: LEA RAX, [RAX+RAX*scale] gives 3, 5 or 9 times RAX. It replaces
# an IMUL of the same four bytes whose latency is three cycles (N2.8).
# N2.12 LEA fusion. A multiplier becomes a base==index LEA (``[x + x*(k-1)]``)
# only for these, because ``k-1`` has to be an encodable scale; next to a
# second term the product becomes the SIB index (``[b + x*k]``) for the powers
# of two. ``_lea_shape`` is the single place that decides this from the IR.
_LEA_SELF_SCALES = {2: 1, 3: 2, 5: 4, 9: 8}
_LEA_INDEX_SCALES = {2: 2, 4: 4, 8: 8}
_LEA_MULTIPLIERS = {3: 2, 5: 4, 9: 8}

# The N2.8 constant forms a binary operation over a literal operand can take.
# Each is a description, not an encoding: ``_CodeGen._emit_constant_binary``
# owns the instruction choice, and every form below is valid only because the
# literal side cannot fault or call (see ``_reduced_binary``).
_FORM_LEFT = "left"        # the operation is the identity: keep the other operand
_FORM_ZERO = "zero"        # the result is 0 whatever the other operand is
_FORM_NEG = "neg"          # NEG (signed division by -1)
_FORM_SHL = "shl"          # shift left by the argument (multiply by 2**k)
_FORM_SHR = "shr"          # logical shift right by the argument (unsigned /2**k)
_FORM_AND = "and"          # mask with the argument (unsigned % 2**k)
_FORM_SDIV = "sdiv"        # signed /2**k: bias then SAR
_FORM_SMOD = "smod"        # signed %2**k: bias, mask, subtract the bias
_FORM_LEA = "lea"          # LEA with the argument as its scale
_FORM_UMAGIC_Q = "umagic_q"  # unsigned /d via multiply-high reciprocal (M, s, d)
_FORM_UMAGIC_R = "umagic_r"  # unsigned %d via multiply-high reciprocal (M, s, d)

# floor(x / 10) == (umulhi(x, 0xCCCCCCCCCCCCCCCD) >> 3) for every u64 x; the
# decimal printer uses this instead of DIV.
U64_DIV10_MAGIC = 0xCCCCCCCCCCCCCCCD
U64_DIV10_SHIFT = 3

# floor(x / 100) == (umulhi(x >> 2, 0x28F5C28F5C28F5C3) >> 2) for every u64 x
# (the same form GCC -O2 emits: 100 has no add-free 64-bit round-up reciprocal,
# but the four-bit pre-shift makes this one exact).  The N2.70 digit loop prints
# two decimal digits per multiply-high and reads the pair from this 200-byte
# table.
U64_DIV100_MAGIC = 0x28F5C28F5C28F5C3
U64_DIV100_SHIFT = 2
TWO_DIGIT_TABLE = b"".join(f"{value:02d}".encode("ascii") for value in range(100))

# N2.71: read_word's byte classifier. Entry b (0..255) is 1 for a content
# byte and 0 for ASCII whitespace (0x20 or 0x09..0x0D) -- the same predicate
# as htmlk_input_space / the <input> token reader -- so one indexed byte
# compare replaces two compares per byte of a word. 256 bytes in .data.
INPUT_WORD_TABLE = bytes(
    0 if byte == 0x20 or 0x09 <= byte <= 0x0D else 1 for byte in range(256))

# N2.82: read_line's byte classifier for the Linux line scanner. Entry b
# (0..255) is 0 for a content byte, 1 for CR (0x0D, which needs a one-byte
# lookahead) and 2 for LF (0x0A, the line terminator), so one indexed byte
# compare per byte both finds the line terminator and tells CR from LF.
# 256 bytes in .data.
INPUT_LINE_TABLE = bytes(
    2 if byte == 0x0A else 1 if byte == 0x0D else 0 for byte in range(256))


def _constant_value(expr: ExprIR) -> int | None:
    """The exact canonical value of a compile-time-constant subtree, else None.

    Uses the IR's own value rules -- the wrap of ``compiler.ir._wrap`` and the
    truncating division of ``compiler.ir._truncating_divmod`` -- so a folded
    value cannot differ from the one the general lowering would compute. Only
    pure arithmetic/logic/conversion nodes are folded: a call, an array read or
    any other effectful node returns None and keeps its own lowering. A
    division or remainder by a zero divisor also returns None, because the
    program's defined fault (stderr marker, exit 65) is observable and must
    still happen at run time.
    """
    if isinstance(expr, LiteralIR):
        return expr.value
    if isinstance(expr, ConvertIR):
        value = _constant_value(expr.argument)
        return None if value is None else _ir_wrap(expr.type, value)
    if isinstance(expr, UnaryIR):
        value = _constant_value(expr.operand)
        if value is None:
            return None
        if expr.op is UnaryOp.NEG:
            return _ir_wrap(expr.type, -value)
        if expr.op is UnaryOp.POS:
            return _ir_wrap(expr.type, value)
        if expr.op is UnaryOp.INVERT:
            return _ir_wrap(expr.type, ~value)
        return None
    if isinstance(expr, BinaryIR):
        left = _constant_value(expr.left)
        right = _constant_value(expr.right)
        if left is None or right is None:
            return None
        if expr.op in (BinaryOp.DIV, BinaryOp.MOD):
            if right == 0:
                return None
            quotient, remainder = _truncating_divmod(left, right)
            return _ir_wrap(expr.type, quotient if expr.op is BinaryOp.DIV else remainder)
        if expr.op in (BinaryOp.SHL, BinaryOp.SHR):
            if not 0 <= right < expr.type.width:
                return 0
            return _ir_wrap(expr.type, left << right if expr.op is BinaryOp.SHL
                            else left >> right)
        if expr.op in (BinaryOp.ADD, BinaryOp.SUB, BinaryOp.MUL,
                       BinaryOp.AND, BinaryOp.OR, BinaryOp.XOR):
            value = {BinaryOp.ADD: left + right, BinaryOp.SUB: left - right,
                     BinaryOp.MUL: left * right, BinaryOp.AND: left & right,
                     BinaryOp.OR: left | right, BinaryOp.XOR: left ^ right}[expr.op]
            return _ir_wrap(expr.type, value)
    return None


def _call_free_expr(expr: ExprIR) -> bool:
    """True when the expression tree contains no function call."""
    return not isinstance(expr, CallIR) and all(_call_free_expr(c) for c in expr.children())


_PURE_SCALAR_BINARY = frozenset({
    BinaryOp.ADD, BinaryOp.SUB, BinaryOp.MUL, BinaryOp.DIV, BinaryOp.MOD,
    BinaryOp.AND, BinaryOp.OR, BinaryOp.XOR, BinaryOp.SHL, BinaryOp.SHR,
})


def _pure_scalar_key(expr: ExprIR):
    """Position-free structural key for a call-free scalar expression, else None.

    Literals, local scalars and the side-effect-free scalar operators only: no
    calls, memory reads, comparisons or booleans. Two occurrences with the same
    key read the same bindings through the same operators, so evaluating one
    of them twice is unobservable and yields the same value (N2.72).
    """
    if not isinstance(expr.type, Type):
        return None
    if isinstance(expr, LiteralIR):
        return ("literal", expr.type, expr.value)
    if isinstance(expr, VarIR):
        return ("var", expr.type, expr.binding.id)
    if isinstance(expr, BinaryIR) and expr.op in _PURE_SCALAR_BINARY:
        left = _pure_scalar_key(expr.left)
        right = _pure_scalar_key(expr.right)
        if left is not None and right is not None:
            return ("binary", expr.type, expr.op, expr.overflow, expr.fault,
                    expr.shift, left, right)
        return None
    if isinstance(expr, UnaryIR) and expr.op in (UnaryOp.NEG, UnaryOp.POS, UnaryOp.INVERT):
        operand = _pure_scalar_key(expr.operand)
        if operand is not None:
            return ("unary", expr.type, expr.op, expr.overflow, operand)
        return None
    if isinstance(expr, ConvertIR):
        argument = _pure_scalar_key(expr.argument)
        if argument is not None:
            return ("convert", expr.type, expr.source_type, expr.rule, argument)
    return None


def _keeps_u32_canonical(expr: BinaryIR) -> bool:
    """True when a u32 binary op cannot set any bit above bit 31.

    Every operand that is itself an unsigned 32-bit value is already canonical
    in RAX, so XOR and OR of two of them stay in 32 bits, AND with either side
    u32 stays a subset of that side's bits, and shifting a u32 right leaves a
    value below 2**31. The 64-bit instruction is then exact and the trailing
    MOV EAX,EAX would change nothing.
    """
    type_ = expr.type
    if not isinstance(type_, Type) or type_.width != 32 or type_.signed:
        return False

    def canonical(operand: ExprIR) -> bool:
        other = operand.type
        return isinstance(other, Type) and other.width == 32 and not other.signed

    if expr.op in (BinaryOp.OR, BinaryOp.XOR):
        return canonical(expr.left) and canonical(expr.right)
    if expr.op is BinaryOp.AND:
        return canonical(expr.left) or canonical(expr.right)
    if expr.op is BinaryOp.SHR:
        return canonical(expr.left)
    return False


def _keeps_constant_form_u32(kind: str, type_: Type | StructType) -> bool:
    """True when a constant-strength form cannot set a bit above bit 31.

    An unsigned 32-bit division or remainder by a power of two is a logical
    right shift or a low-bit mask, and a zero form writes a zero: each stays
    below 2**32, so the trailing MOV EAX,EAX would change nothing. SHL, LEA
    and the signed forms can still leave the range.
    """
    if not isinstance(type_, Type) or not type_.integer or type_.width != 32 or type_.signed:
        return False
    return kind in (_FORM_ZERO, _FORM_SHR, _FORM_AND)


def _widening_u32_to_u64(expr: ExprIR) -> bool:
    """True for a free zero-extending conversion of a u32 value to u64.

    Every u32 value the backend holds is already canonical in a 64-bit
    register (its upper 32 bits are zero), so widening it to u64 emits no
    instruction at all.
    """
    if not isinstance(expr, ConvertIR):
        return False
    source, target = expr.argument.type, expr.type
    return (isinstance(source, Type) and isinstance(target, Type)
            and source.integer and target.integer
            and source.width == 32 and target.width == 64
            and not source.signed and not target.signed)


def _keeps_u32_after_convert(expr: ConvertIR) -> bool:
    """True when a conversion to u32 cannot leave a bit above bit 31 set.

    A logical right shift of a 64-bit value by a literal count of at least 32
    is below 2**32, so the u32 truncation yields the same value.
    """
    type_ = expr.type
    if not isinstance(type_, Type) or not type_.integer or type_.width != 32 or type_.signed:
        return False
    argument = expr.argument
    if not (isinstance(argument, BinaryIR) and argument.op is BinaryOp.SHR):
        return False
    source = argument.type
    if not (isinstance(source, Type) and source.integer and source.width == 64
            and not source.signed):
        return False
    right = argument.right
    return isinstance(right, LiteralIR) and 32 <= right.value < 64


def _constant_operand(expr: ExprIR) -> LiteralIR | None:
    """A literal node holding ``expr``'s compile-time value, else None.

    Replacing a constant subtree by this literal is unobservable: the subtree
    it stands for contains no call, no array read and no faulting division (see
    ``_constant_value``), so evaluating it had no effect beyond its value.
    """
    if isinstance(expr, LiteralIR):
        return expr
    value = _constant_value(expr)
    return None if value is None else LiteralIR(expr.type, expr.pos, value)


def _reduced_binary(expr: BinaryIR) -> tuple[str, int] | None:
    """The constant-strength form of one binary operation, or None.

    The decision is taken from the IR shape alone: the right operand must be a
    literal (``_constant_operand`` has already folded a constant one) and the
    left is whatever the caller lowers into ``RAX``. Every form returned here
    is arithmetically identical to the general lowering on the language's own
    value rules:

    * an identity keeps the left value, which is already canonical for the
      expression's type;
    * a multiply by ``2**k`` is a shift (wrapping multiplication is exactly a
      left shift on two's complement), and by 3, 5 or 9 is one LEA;
    * an unsigned divide/remainder by ``2**k`` is a shift/mask, and the signed
      forms add the ``(2**k - 1) * sign`` bias the truncating definition needs
      before shifting/masking, then subtract it again for the remainder;
    * signed division by ``-1`` is the wrapping NEG the runtime path already
      special-cases, and ``x % -1`` is 0.

    A literal zero divisor is deliberately *not* reduced: the zero-divisor
    fault is part of the program's meaning. Everything not listed here
    (negative or otherwise unhelpful multipliers, non-power-of-two divisors)
    keeps the existing immediate or general path.
    """
    if not isinstance(expr.right, LiteralIR):
        return None
    if expr.left.type is not expr.type:  # pragma: no cover - IR invariant
        return None
    type_ = expr.type
    width, signed = type_.width, type_.signed
    value = expr.right.value
    op = expr.op
    if op in (BinaryOp.ADD, BinaryOp.SUB, BinaryOp.OR, BinaryOp.XOR):
        return (_FORM_LEFT, 0) if value == 0 else None
    if op is BinaryOp.AND:
        mask = (1 << width) - 1
        # Only the full width mask is an identity: a value of this type is
        # always kept in exactly that canonical form.
        return (_FORM_LEFT, 0) if (value & mask) == mask else None
    if op is BinaryOp.MUL:
        if value == 0:
            return (_FORM_ZERO, 0)
        if value == 1:
            return (_FORM_LEFT, 0)
        if value > 1 and value & (value - 1) == 0:
            return (_FORM_SHL, value.bit_length() - 1)
        if value in _LEA_MULTIPLIERS:
            return (_FORM_LEA, _LEA_MULTIPLIERS[value])
        return None
    if op in (BinaryOp.DIV, BinaryOp.MOD):
        if value == 1:
            return (_FORM_LEFT, 0) if op is BinaryOp.DIV else (_FORM_ZERO, 0)
        if signed and value == -1:
            return (_FORM_NEG, 0) if op is BinaryOp.DIV else (_FORM_ZERO, 0)
        if value >= 2 and value & (value - 1) == 0:
            shift = value.bit_length() - 1
            if not signed:
                return ((_FORM_SHR, shift) if op is BinaryOp.DIV
                        else (_FORM_AND, value - 1))
            if shift < width:
                return ((_FORM_SDIV, shift) if op is BinaryOp.DIV
                        else (_FORM_SMOD, shift))
        return None
    return None


def _unsigned_magic_divisor(d: int) -> tuple[int, int] | None:
    """``(M, s)`` with floor(x * M / 2**(64+s)) == floor(x / d) for all u64 x.

    Round-up reciprocal without an add correction, for a non-power-of-two
    ``d >= 2``. Proof sketch: M = ceil(2**(64+s) / d), e = M*d - 2**(64+s).
    Writing x = q*d + r gives x*M/2**(64+s) = q + r/d + x*e/(d*2**(64+s)).
    With s = ceil(log2 d) - 1 (so 2**(s+1) >= d), M fits in 64 bits; and
    e < 2**s makes the last term smaller than (d - 1)/d for every x < 2**64,
    so the floor is exactly q.  Returns None when this form does not apply;
    callers then keep the existing DIV path.
    """
    if d < 2 or d & (d - 1) == 0:
        return None
    s = (d - 1).bit_length() - 1
    if not 0 <= s < 64:
        return None
    M = ((1 << (64 + s)) + d - 1) // d
    if M >= 1 << 64:
        return None
    e = M * d - (1 << (64 + s))
    if e >= (1 << s):
        return None
    return M, s


def _magic_constant_division(expr: BinaryIR) -> tuple[str, int, int, int] | None:
    """The multiply-high form of an unsigned constant ``/`` or ``%``, or None."""
    if not isinstance(expr.right, LiteralIR):
        return None
    if expr.left.type is not expr.type:  # pragma: no cover - IR invariant
        return None
    if expr.op not in (BinaryOp.DIV, BinaryOp.MOD):
        return None
    type_ = expr.type
    if not isinstance(type_, Type) or type_.signed or type_.width not in (32, 64):
        return None
    d = expr.right.value
    if not 2 <= d < 2 ** 31:
        return None
    magic = _unsigned_magic_divisor(d)
    if magic is None:
        return None
    M, s = magic
    kind = _FORM_UMAGIC_Q if expr.op is BinaryOp.DIV else _FORM_UMAGIC_R
    return kind, M, s, d


# --------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------

# Bytes below rbp that a one-byte displacement reaches (disp8 is -128..127), so
# the largest frame block whose every access can take that form.
_SHORT_DISPLACEMENT_BYTES = 128


def _slot_count(kind: Type | ArrayType | StructType | BytesType) -> int:
    """Number of 8-byte words allocated and zeroed for one binding."""
    if isinstance(kind, ArrayType):
        if kind.length is None:
            return 2
        return kind.length * _slot_count(kind.element)
    if isinstance(kind, BytesType):
        if kind.length is None:
            return 2
        return (kind.length + 7) // 8
    if isinstance(kind, StructType):
        return len(kind.fields)
    return 1


@dataclass(frozen=True)
class _Frame:
    """One activation record: a stack slot per declared binding and per loop.

    ``slot`` is the rbp-relative displacement of the binding's element 0. A
    scalar occupies one 8-byte slot. Arrays and structs lay out their elements
    and fields consecutively upward from that displacement. Every value is kept in its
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
    # Bindings whose value lives in a register instead of a stack slot: either
    # the parameters of a small call-free inline expression (R8-R11), or the
    # qualifying top-level scalar locals of a Linux entry block or function
    # (R12-R15, see ``_register_locals``).
    registers: dict[int, int] | None = None
    # Per declared array, one entry per element: the register that holds it, or
    # ``None`` for an element that keeps its stack slot (see
    # ``_array_element_homes``). The array's slot block stays allocated either
    # way, so a partially selected array mixes homes and slots without moving
    # any other binding's displacement.
    elements: dict[int, tuple[int | None, ...]] | None = None
    # Bounded loop counters kept in callee-saved registers, keyed by the
    # identity of the loop node (N2.9). A loop not listed here keeps the frame
    # slot ``temps`` reserved for it.
    counters: dict[int, int] | None = None
    # Wide literals that repeat in this body, each in a callee-saved register
    # the prologue loads once: literal value -> register (N2.9).
    constants: dict[int, int] | None = None
    # A leading ``<let>`` that takes a parameter's value straight from its ABI
    # argument register: (parameter index, let binding id) (N2.11). The
    # parameter then owns no slot at all.
    coalesced: tuple[int, int] | None = None
    # One scratch block per struct-returning call site, keyed by the identity of
    # that ``CallIR``. The caller passes its address in R11 and copies the
    # result out of it, so a struct return needs no register form.
    scratch: dict[int, int] | None = None
    # The caller's hidden block address for a struct-returning function, saved
    # from R11 at entry (M2-UX28).
    return_slot: int | None = None
    # Array reference parameters (ptr_reg, len_reg) cached in caller-saved
    # registers for a call-free function (Linux only), keyed by binding id.
    views: dict[int, tuple[int, int]] | None = None
    # Indexed <repeat> bindings whose value equals the hidden counter word, so
    # no per-iteration copy writes them (N2.69): their ``slots`` entry names the
    # counter's temp slot instead of a block of their own.
    repeat_index_aliases: frozenset[int] = frozenset()

    def scratch_slot(self, call_id: int) -> int:
        """Displacement of one struct-returning call's result block."""
        if not self.scratch or call_id not in self.scratch:  # pragma: no cover
            raise AssertionError("struct call site has no scratch block")
        return self.scratch[call_id]

    @property
    def size(self) -> int:
        return (self.top + 15) // 16 * 16

    def load(self, asm: _Assembler, dst: int, binding_id: int) -> None:
        reg = self.registers.get(binding_id) if self.registers is not None else None
        if reg is None:
            asm.mov_load(dst, self.slot(binding_id))
        elif dst != reg:
            asm.mov_rr(dst, reg)

    def store(self, asm: _Assembler, binding_id: int) -> None:
        """Write RAX back to a binding's home: its slot, or its register."""
        self.store_from(asm, binding_id, RAX)

    def store_from(self, asm: _Assembler, binding_id: int, src: int) -> None:
        """Write ``src`` back to a binding's home: its slot, or its register."""
        reg = self.registers.get(binding_id) if self.registers is not None else None
        if reg is None:
            asm.mov_store(self.slot(binding_id), src)
        elif reg != src:
            asm.mov_rr(reg, src)

    def homes(self) -> frozenset[int]:
        """Every register that holds a language value in this frame (N2.12).

        A caller-saved register can be a home only in a call-free function, and
        then nothing else in the frame's own body clobbers it, so membership
        here is the property every home-sensitive peephole needs -- not the ABI
        class of the register.
        """
        used = set(self.registers.values()) if self.registers else set()
        for homes in (self.elements or {}).values():
            used.update(reg for reg in homes if reg is not None)
        used.update((self.counters or {}).values())
        used.update((self.constants or {}).values())
        for pair in (self.views or {}).values():
            used.update(pair)
        return frozenset(used)

    def stored_registers(self) -> tuple[int, ...]:
        """Callee-saved registers this frame uses, in push order."""
        return tuple(sorted(reg for reg in self.homes() if reg in CALLEE_SAVED_HOMES))

    def element_homes(self, array_id: int) -> tuple[int | None, ...] | None:
        """Register homes of one array's elements, or None when it has none."""
        if not self.elements:
            return None
        return self.elements.get(array_id)

    def element_home(self, array_id: int, index: int) -> int | None:
        """The register holding element ``index`` of ``array_id``, if any."""
        homes = self.element_homes(array_id)
        if not homes:
            return None
        if not 0 <= index < len(homes):  # pragma: no cover - internal invariant
            raise AssertionError(f"array element {index} has no home record")
        return homes[index]

    def slot(self, binding_id: int) -> int:
        if self.registers is not None and binding_id in self.registers:
            raise AssertionError(f"binding {binding_id} is register-resident")
        try:
            return self.slots[binding_id]
        except KeyError:  # pragma: no cover - internal invariant
            raise AssertionError(f"binding {binding_id} has no stack slot") from None

    def field_slot(self, binding_id: int, index: int) -> int:
        """Displacement of field ``index`` of a struct binding's slot block."""
        return self.slot(binding_id) + 8 * index

    def temp(self, node) -> int:
        try:
            return self.temps[id(node)]
        except KeyError:  # pragma: no cover - internal invariant
            raise AssertionError("loop node has no counter slot") from None

    def counter(self, node) -> int | None:
        """The register holding this loop's iteration counter, if any (N2.9)."""
        if not self.counters:
            return None
        return self.counters.get(id(node))

    def constant(self, value: int) -> int | None:
        """The register holding this literal value, if the pool took it (N2.9)."""
        if not self.constants:
            return None
        return self.constants.get(value)


def _expr_reads_binding(expr: ExprIR, binding_id: int) -> bool:
    if isinstance(expr, VarIR):
        return expr.binding.id == binding_id
    return any(_expr_reads_binding(child, binding_id) for child in expr.children())


def _statement_reads(node, binding_id: int) -> bool:
    """True when ``node`` (and anything nested in it) reads ``binding_id``."""
    if isinstance(node, PrintValueIR):
        return _expr_reads_binding(node.value, binding_id)
    if isinstance(node, LetIR):
        return _expr_reads_binding(node.value, binding_id)
    if isinstance(node, SetIR):
        return _expr_reads_binding(node.value, binding_id)
    if isinstance(node, PrintBytesIR):
        return (_expr_reads_binding(node.length, binding_id)
                or (node.offset is not None
                    and _expr_reads_binding(node.offset, binding_id)))
    if isinstance(node, (StoreIR, ArraySetFieldIR)):
        return _expr_reads_binding(node.index, binding_id) or _expr_reads_binding(node.value, binding_id)
    if isinstance(node, SetFieldIR):
        return _expr_reads_binding(node.value, binding_id)
    if isinstance(node, IfIR):
        return (_expr_reads_binding(node.test, binding_id)
                or any(_statement_reads(n, binding_id) for n in node.body)
                or any(_statement_reads(n, binding_id) for n in node.alternative))
    if isinstance(node, (RepeatIR, WhileIR)):
        if isinstance(node, WhileIR) and _expr_reads_binding(node.test, binding_id):
            return True
        return any(_statement_reads(n, binding_id) for n in node.body)
    if isinstance(node, ReturnIR):
        return node.value is not None and _expr_reads_binding(node.value, binding_id)
    if isinstance(node, CallStmtIR):
        return _expr_reads_binding(node.value, binding_id)
    if isinstance(node, HaltIR):
        return node.code_expr is not None and _expr_reads_binding(node.code_expr, binding_id)
    if isinstance(node, (BreakIR, ContinueIR, PrintTextIR, ArrayDeclIR, StructDeclIR)):
        return False
    # Unknown shape: assume it reads (keep the old path).
    return True


def _variable_reads(statements: tuple) -> dict[int, int]:
    """Count every ``VarIR`` read of every binding in this body.

    A ``<set>`` writes its destination without reading it, so only expression
    positions count, together with the ``Binding`` that ``<read want="..."/>``
    reads directly (``want`` is not an ``ExprIR``). A shape this walk does not
    know is not an error: it simply contributes no reads, and any analysis that
    needs completeness asks about one binding whose single read is already
    known to be a plain ``VarIR``.
    """
    counts: dict[int, int] = {}

    def note_expr(expr: ExprIR) -> None:
        if isinstance(expr, VarIR):
            counts[expr.binding.id] = counts.get(expr.binding.id, 0) + 1
        for child in expr.children():
            note_expr(child)

    def note_statements(nodes) -> None:
        for node in nodes:
            if isinstance(node, (PrintValueIR, LetIR, SetIR, SetFieldIR, ReturnIR, CallStmtIR)):
                if node.value is not None:
                    note_expr(node.value)
            elif isinstance(node, PrintBytesIR):
                note_expr(node.length)
                if node.offset is not None:
                    note_expr(node.offset)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                note_expr(node.index)
                note_expr(node.value)
            elif isinstance(node, IfIR):
                note_expr(node.test)
                note_statements(node.body)
                note_statements(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR):
                    note_expr(node.test)
                note_statements(node.body)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    note_expr(node.code_expr)
            elif isinstance(node, ReadIR):
                # want= names a Binding directly (not an ExprIR), so a plain
                # expression walk misses this read; count/eof/truncated are
                # written by <read>, not read from it.
                if node.want is not None:
                    counts[node.want.id] = counts.get(node.want.id, 0) + 1

    note_statements(statements)
    return counts


def _coalesced_parameter(statements: tuple, params: tuple,
                         registers: dict[int, int] | None,
                         ) -> tuple[int, int] | None:
    """The leading ``<let>`` that can take a parameter from its ABI register.

    ``<function params="x:u64" returns="u64"><let name="v" value="x"/>`` used
    to store ``x`` into its frame slot in the prologue, load it back and copy it
    into ``v``'s home -- a store, a load and a copy on every call, plus the slot
    that keeps the whole function framed. When ``x`` is read exactly once, that
    read is the entire value of the first statement, and ``v`` itself is
    register-homed, the argument register still holds ``x`` when that statement
    runs: only constant-home loads (into callee-saved registers) and the saved
    register pushes precede it. So ``v``'s home can take the argument register
    directly and ``x`` never needs storage at all.

    Anything else keeps the parameter's slot: a second read, a nested or later
    ``<let>``, a value that is more than the bare variable, a non-scalar type, or
    a ``<let>`` whose own value does not qualify for a register home.
    """
    if not statements or registers is None:
        return None
    first = statements[0]
    if not isinstance(first, LetIR) or not isinstance(first.value, VarIR):
        return None
    if not isinstance(first.binding.type, Type) or first.binding.id not in registers:
        return None
    source = first.value.binding.id
    index = next((position for position, param in enumerate(params)
                  if param.id == source), None)
    if index is None or not isinstance(params[index].type, Type):
        return None
    if _variable_reads(statements).get(source, 0) != 1:
        return None
    return (index, first.binding.id)


def _register_locals(statements: tuple, params: tuple = (),
                     pool: tuple[int, ...] = LOCAL_REGISTERS) -> dict[int, int]:
    """Allocate conservative top-level live intervals to scalar homes.

    A parameter starts at the prologue; a local starts at its declaration.
    Reads AND writes extend the interval through their enclosing top-level
    statement, including every branch and loop body. Inclusive endpoints
    prevent an initializer from overwriting its input's home. No nested
    declaration, array, struct, or counter shares a scalar home. ``pool`` is
    the ABI class the homes come from: the callee-saved set for a function that
    calls (N2.5), the caller-saved set for a call-free one (N2.12).

    One copy is folded rather than blocked (N2.19): a top-level ``<let
    name="b" value="a"/>`` whose source is register-homed and has no further
    read or write after that statement takes the source's own home, so the
    copy emits nothing. The two intervals meet at the copy position only,
    where the source value is consumed to produce the very same value in the
    same register; every other binding already on that register must still be
    disjoint from the new interval.
    """
    starts = {binding.id: -1 for binding in params if isinstance(binding.type, Type)}
    copy_source: dict[int, int] = {}
    for position, node in enumerate(statements):
        if isinstance(node, (LetIR, InputIR)) and isinstance(node.binding.type, Type):
            starts[node.binding.id] = position
            if isinstance(node, LetIR) and isinstance(node.value, VarIR):
                copy_source[node.binding.id] = node.value.binding.id
    ends = starts.copy()
    reads: dict[int, int] = {}

    def note_expr(expr: ExprIR, weight: int, position: int) -> None:
        if isinstance(expr, VarIR) and expr.binding.id in starts:
            key = expr.binding.id
            reads[key] = reads.get(key, 0) + weight
            ends[key] = max(ends[key], position)
        for child in expr.children():
            note_expr(child, weight, position)

    def note_statements(nodes, position: int) -> None:
        for node in nodes:
            if not isinstance(node, StmtIR):
                for key in ends:
                    ends[key] = len(statements)
                continue
            weight = max(1, node.weight)
            if isinstance(node, (PrintValueIR, LetIR, SetIR, SetFieldIR, ReturnIR, CallStmtIR)):
                if node.value is not None:
                    note_expr(node.value, weight, position)
                if isinstance(node, SetIR) and node.binding.id in starts:
                    key = node.binding.id
                    ends[key] = max(ends[key], position)
            elif isinstance(node, PrintBytesIR):
                note_expr(node.length, weight, position)
                if node.offset is not None:
                    note_expr(node.offset, weight, position)
            elif isinstance(node, InputIR):
                # The optional ok flag receives the success bit, so its home
                # stays reserved through this statement.
                if node.ok is not None and node.ok.id in ends:
                    ends[node.ok.id] = max(ends[node.ok.id], position)
            elif isinstance(node, ArrayDeclIR):
                # A bytes let with count="n" writes its literal byte length
                # into the pre-declared u64 target, extending its home interval.
                if node.count is not None and node.count.id in ends:
                    ends[node.count.id] = max(ends[node.count.id], position)
            elif isinstance(node, ReadIR):
                # <read> reads the optional want variable and writes count, eof
                # and truncated, so their homes stay reserved through this
                # statement.
                if node.want is not None and node.want.id in starts:
                    reads[node.want.id] = reads.get(node.want.id, 0) + weight
                for binding_id in (node.count.id,
                                   node.eof.id if node.eof is not None else None,
                                   node.truncated.id if node.truncated is not None else None,
                                   node.want.id if node.want is not None else None):
                    if binding_id in ends:
                        ends[binding_id] = max(ends[binding_id], position)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                note_expr(node.index, weight, position)
                note_expr(node.value, weight, position)
            elif isinstance(node, IfIR):
                note_expr(node.test, weight, position)
                note_statements(node.body, position)
                note_statements(node.alternative, position)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR):
                    note_expr(node.test, weight, position)
                note_statements(node.body, position)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    note_expr(node.code_expr, weight, position)
            elif not isinstance(node, (ArrayDeclIR, StructDeclIR, PrintTextIR,
                                       BreakIR, ContinueIR)):
                # Future node kinds cannot silently shorten an interval.
                for key in ends:
                    ends[key] = len(statements)

    for position, node in enumerate(statements):
        note_statements((node,), position)
    homes: dict[int, int] = {}
    # Rank the qualifying locals by read count (ties keep declaration order)
    # and colour their inclusive intervals. A hotter local takes the first
    # register of the pool; a later one reuses a register only when its
    # interval is disjoint from every interval already placed there.
    order_index = {key: index for index, key in enumerate(starts)}
    intervals: dict[int, list[tuple[int, int, int]]] = {reg: [] for reg in pool}
    candidates = [key for key in starts if reads.get(key, 0) >= 2]
    candidates.sort(key=lambda key: (-reads[key], order_index[key]))
    for key in candidates:
        start, end = starts[key], ends[key]
        source = copy_source.get(key)
        if source is not None and source in homes and ends[source] == start:
            reg = homes[source]
            if all(end < s0 or start > e0
                   for s0, e0, other in intervals[reg] if other != source):
                homes[key] = reg
                intervals[reg].append((start, end, key))
                continue
        for reg in pool:
            if all(end < s0 or start > e0 for s0, e0, _ in intervals[reg]):
                homes[key] = reg
                intervals[reg].append((start, end, key))
                break
    return homes


def _nested_let_homes(statements: tuple, occupied: set[int],
                      pool: tuple[int, ...] = LOCAL_REGISTERS,
                      counter_homes: dict[int, int] | None = None) -> dict[int, int]:
    """Give loop- and branch-body ``<let>`` scalars a leftover register home (N2.62).

    ``_register_locals`` only sees top-level declarations, so a scalar declared
    inside an ``<if>``, ``<repeat>`` or ``<while>`` body always lived in a stack
    slot: every read was a load and every iteration wrote it back, even when a
    register of the frame's pool stayed unused for the whole body. This pass
    runs after every other home is placed and only uses pool registers that no
    scalar, array element, loop counter, pooled constant or array view took
    (``occupied``), so it never changes an existing allocation.

    Statements are numbered in pre-order. A nested binding starts at its own
    declaration and ends at the last statement that reads or writes it. A
    binding declared before a loop and reached inside it is live across the
    loop's back edge, so its end extends to the loop's last position; a binding
    declared inside the loop body is re-created each iteration and keeps its
    within-iteration interval. Intervals are coloured among the nested bindings
    themselves in weighted read order, so disjoint blocks may reuse one register.

    Loop-counter registers are shared by interval too (N2.76): ``counter_homes``
    maps each loop node id to the register its counter occupies, which is busy
    only over that loop's own subtree. A nested let whose interval is disjoint
    from every such loop may reuse the register, so a counter of a later loop no
    longer pins the register inside an earlier hot loop. A counter register
    whose loop cannot be located stays busy over the whole body.
    """
    positions: dict[int, int] = {}
    subtree_end: dict[int, int] = {}
    total = 0

    def number(nodes) -> None:
        nonlocal total
        for node in nodes:
            position = total
            total += 1
            positions[id(node)] = position
            if isinstance(node, IfIR):
                number(node.body)
                number(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                number(node.body)
            subtree_end[id(node)] = total - 1

    number(statements)
    starts: dict[int, int] = {}
    copy_source: dict[int, int] = {}
    declared: list[int] = []

    def walk_declarations(nodes, *, nested: bool) -> None:
        for node in nodes:
            if isinstance(node, LetIR) and nested and isinstance(node.binding.type, Type):
                starts[node.binding.id] = positions[id(node)]
                declared.append(node.binding.id)
                if isinstance(node.value, VarIR):
                    copy_source[node.binding.id] = node.value.binding.id
            if isinstance(node, IfIR):
                walk_declarations(node.body, nested=True)
                walk_declarations(node.alternative, nested=True)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk_declarations(node.body, nested=True)

    walk_declarations(statements, nested=False)
    if not starts:
        return {}
    free = [reg for reg in pool if reg not in occupied]
    if not free:
        return {}
    ends = starts.copy()
    reads: dict[int, int] = {}

    def note_expr(expr: ExprIR, weight: int, position: int) -> None:
        if isinstance(expr, VarIR) and expr.binding.id in starts:
            key = expr.binding.id
            reads[key] = reads.get(key, 0) + weight
            ends[key] = max(ends[key], position)
        for child in expr.children():
            note_expr(child, weight, position)

    def note_node(node) -> None:
        if not isinstance(node, StmtIR):
            for key in ends:
                ends[key] = total
            return
        position = positions[id(node)]
        weight = max(1, node.weight)
        if isinstance(node, (PrintValueIR, LetIR, SetIR, SetFieldIR, ReturnIR, CallStmtIR)):
            if node.value is not None:
                note_expr(node.value, weight, position)
            if isinstance(node, SetIR) and node.binding.id in starts:
                ends[node.binding.id] = max(ends[node.binding.id], position)
        elif isinstance(node, PrintBytesIR):
            note_expr(node.length, weight, position)
            if node.offset is not None:
                note_expr(node.offset, weight, position)
        elif isinstance(node, InputIR):
            if node.ok is not None and node.ok.id in ends:
                ends[node.ok.id] = max(ends[node.ok.id], position)
        elif isinstance(node, ArrayDeclIR):
            if node.count is not None and node.count.id in ends:
                ends[node.count.id] = max(ends[node.count.id], position)
        elif isinstance(node, ReadIR):
            if node.want is not None and node.want.id in starts:
                reads[node.want.id] = reads.get(node.want.id, 0) + weight
            for binding_id in (node.count.id,
                               node.eof.id if node.eof is not None else None,
                               node.truncated.id if node.truncated is not None else None,
                               node.want.id if node.want is not None else None):
                if binding_id in ends:
                    ends[binding_id] = max(ends[binding_id], position)
        elif isinstance(node, (StoreIR, ArraySetFieldIR)):
            note_expr(node.index, weight, position)
            note_expr(node.value, weight, position)
        elif isinstance(node, IfIR):
            note_expr(node.test, weight, position)
            for child in node.body:
                note_node(child)
            for child in node.alternative:
                note_node(child)
        elif isinstance(node, (RepeatIR, WhileIR)):
            if isinstance(node, WhileIR):
                note_expr(node.test, weight, position)
            for child in node.body:
                note_node(child)
        elif isinstance(node, HaltIR):
            if node.code_expr is not None:
                note_expr(node.code_expr, weight, position)
        elif not isinstance(node, (ArrayDeclIR, StructDeclIR, PrintTextIR,
                                   BreakIR, ContinueIR)):
            for key in ends:
                ends[key] = total

    for node in statements:
        note_node(node)

    loops: list[tuple[int, int]] = []

    def collect_loops(nodes) -> None:
        for node in nodes:
            if isinstance(node, IfIR):
                collect_loops(node.body)
                collect_loops(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                loops.append((positions[id(node)], subtree_end[id(node)]))
                collect_loops(node.body)

    collect_loops(statements)
    changed = True
    while changed:
        changed = False
        for key, start in starts.items():
            end = ends[key]
            for loop_start, loop_end in loops:
                if start <= loop_start <= end and end < loop_end:
                    end = loop_end
                    changed = True
            ends[key] = end

    order_index = {key: index for index, key in enumerate(declared)}
    intervals: dict[int, list[tuple[int, int, int]]] = {reg: [] for reg in free}
    candidates = [key for key in starts if reads.get(key, 0) >= 2]
    candidates.sort(key=lambda key: (-reads[key], order_index[key]))
    homes: dict[int, int] = {}
    # A loop counter allocated to a register of this pool is live over that
    # loop's subtree. A nested let whose own interval is disjoint from every
    # such loop can reuse the register (N2.76): for example, the loop counter
    # of a later output loop no longer pins the register inside an earlier
    # hot loop that declares its own nested scalar.
    busy: dict[int, list[tuple[int, int]]] = {reg: [] for reg in free}
    for loop_id, reg in (counter_homes or {}).items():
        if reg in busy:
            busy[reg].append((positions[loop_id], subtree_end[loop_id])
                             if loop_id in positions else (0, total))

    def available(reg: int, start: int, end: int, *, skip: int | None = None) -> bool:
        if any(not (end < s0 or start > e0) for s0, e0 in busy[reg]):
            return False
        return all(end < s0 or start > e0
                   for s0, e0, other in intervals[reg] if other != skip)

    for key in candidates:
        start, end = starts[key], ends[key]
        source = copy_source.get(key)
        if source is not None and source in homes and ends[source] == start:
            reg = homes[source]
            if available(reg, start, end, skip=source):
                homes[key] = reg
                intervals[reg].append((start, end, key))
                continue
        for reg in free:
            if available(reg, start, end):
                homes[key] = reg
                intervals[reg].append((start, end, key))
                break
    return homes


def _rcx_safe_operand(expr: ExprIR, binding_id: int,
                      registers: dict[int, int]) -> bool:
    """A leaf operand an RCX-homed counter may share an operation with (N2.83).

    A literal must fit the sign-extended imm32 every ALU/compare immediate
    uses, because a wider one can force a scratch load through RCX. A variable
    must have a register home (the RCX binding itself counts), because a slot
    leaf is what ``_apply_leaf_op`` and ``_emit_compare_operands`` fall back to
    loading through RCX when the other side is already in a register.
    """
    if isinstance(expr, LiteralIR):
        return _CodeGen._signed_imm32(expr) is not None
    if isinstance(expr, VarIR):
        return expr.binding.id == binding_id or expr.binding.id in registers
    return False


def _rcx_safe_expr(expr: ExprIR, binding_id: int, registers: dict[int, int],
                   bounded_shifts: frozenset[int],
                   bss_arrays: frozenset[int]) -> bool:
    """True when evaluating ``expr`` into RAX never writes RCX (N2.83).

    Only the shapes a bitset loop needs are accepted: a leaf, a static ``.bss``
    word load with a safe index, a power-of-two divide or remainder (strength
    reduced to a shift or mask), a mask ``AND``, and a bounded 64-bit shift
    whose count is ``binding_id % 64`` or ``& 63`` -- the shift that reads the
    RCX home as its count. Every other expression keeps its general lowering,
    which may use RCX as scratch, and is refused here.
    """
    if isinstance(expr, LiteralIR):
        return True
    if isinstance(expr, VarIR):
        return expr.binding.id == binding_id or expr.binding.id in registers
    if isinstance(expr, ArrayLoadIR):
        array_type = expr.array.type
        return (expr.array.id in bss_arrays
                and isinstance(array_type, ArrayType)
                and array_type.length is not None
                and isinstance(array_type.element, Type)
                and expr.bounds in (BoundsRule.RUNTIME_CHECKED,
                                    BoundsRule.STATIC_IN_RANGE)
                and _rcx_safe_expr(expr.index, binding_id, registers,
                                   bounded_shifts, bss_arrays))
    if not isinstance(expr, BinaryIR):
        return False
    left, right = expr.left, expr.right
    if expr.op in (BinaryOp.SHL, BinaryOp.SHR):
        if not (expr.type.width == 64 and id(expr) in bounded_shifts
                and _bounded_shift_counter(expr) == binding_id):
            return False
        return _rcx_safe_expr(left, binding_id, registers,
                              bounded_shifts, bss_arrays)
    if expr.op in (BinaryOp.DIV, BinaryOp.MOD):
        # Only a power-of-two literal divisor, which `_reduced_binary` turns
        # into a shift or mask; any other divisor takes the magic-reciprocal
        # path, which loads RCX with the reciprocal or the remainder scratch.
        if not isinstance(right, LiteralIR):
            return False
        divisor = right.value
        if divisor < 1 or divisor & (divisor - 1) != 0:
            return False
        return _rcx_safe_expr(left, binding_id, registers,
                              bounded_shifts, bss_arrays)
    if expr.op is BinaryOp.AND:
        if not isinstance(right, LiteralIR) or _CodeGen._signed_imm32(right) is None:
            return False
        return _rcx_safe_expr(left, binding_id, registers,
                              bounded_shifts, bss_arrays)
    return False


def _bounded_shift_counter(expr: ExprIR) -> int | None:
    """The binding id a bounded 64-bit shift takes as its count, else None (N2.83).

    The structural shape is the one N2.73/N2.75 prove below 64:
    ``x << (v % 64)`` or ``x >> (v & 63)`` on an unsigned 64-bit count. The
    caller separately requires the shift's own id to be in the proven
    ``bounded_shifts`` set; only x86's ``CL`` count can consume ``v`` directly.
    """
    if not isinstance(expr, BinaryIR):
        return None
    if expr.op not in (BinaryOp.SHL, BinaryOp.SHR) or expr.type.width != 64:
        return None
    right = expr.right
    if (isinstance(right, BinaryIR) and right.type is Type.U64
            and isinstance(right.left, VarIR)
            and isinstance(right.right, LiteralIR)):
        if right.op is BinaryOp.MOD and right.right.value == 64:
            return right.left.binding.id
        if right.op is BinaryOp.AND and right.right.value == 63:
            return right.left.binding.id
    return None


def _rcx_safe_test(expr: ExprIR, binding_id: int, registers: dict[int, int],
                   bounded_shifts: frozenset[int],
                   bss_arrays: frozenset[int]) -> bool:
    """True when emitting a compare test never writes RCX (N2.83)."""
    if not isinstance(expr, CompareIR):
        return False
    left, right = expr.left, expr.right
    if isinstance(right, LiteralIR) and _CodeGen._signed_imm32(right) is None:
        return False
    if isinstance(left, BinaryIR):
        # The masked test ``(x & mask) op lit``: ``_emit_masked_test`` loads
        # the masked side into RAX (or names its home) and runs TEST, and the
        # fallback is AND then compare. Neither writes RCX once the masked side
        # and the mask are safe; any other binary left side is refused.
        if left.op is not BinaryOp.AND:
            return False
        if not (isinstance(left.right, LiteralIR)
                and _CodeGen._signed_imm32(left.right) is not None):
            return False
        return (_rcx_safe_expr(left.left, binding_id, registers,
                               bounded_shifts, bss_arrays)
                and _rcx_safe_operand(right, binding_id, registers))
    if isinstance(left, LiteralIR):
        return _rcx_safe_operand(right, binding_id, registers)
    if isinstance(left, VarIR):
        return (_rcx_safe_operand(left, binding_id, registers)
                and _rcx_safe_operand(right, binding_id, registers))
    return False


def _rcx_safe_product(value: ExprIR, binding_id: int,
                      registers: dict[int, int]) -> bool:
    """A 64-bit product of register homes and imm32 literals (N2.83).

    Lowered into a destination home as ``LEA dst, [a + a*2]`` / ``SHL`` (3, 5,
    9 and powers of two) or ``MOV dst, a; IMUL dst, b`` / ``IMUL dst, dst, k``,
    and through ``IMUL RAX, b; MOV dst, RAX`` when RAX forwards the left. None
    of those names RCX as scratch.
    """
    if (not isinstance(value, BinaryIR) or value.op is not BinaryOp.MUL
            or value.type not in (Type.U64, Type.I64)):
        return False

    def factor(operand: ExprIR) -> bool:
        if isinstance(operand, VarIR):
            return operand.binding.id == binding_id or operand.binding.id in registers
        return (isinstance(operand, LiteralIR)
                and _CodeGen._signed_imm32(operand) is not None)

    return factor(value.left) and factor(value.right)


def _rcx_safe_let_value(value: ExprIR, binding_id: int,
                        registers: dict[int, int]) -> bool:
    """Value shapes a ``<let>`` may give its RCX home (N2.83).

    The value is written into RCX itself, so only forms whose destination-form
    lowering never borrows RCX as scratch are accepted: a literal or a
    register-homed variable (``_emit_leaf_let``) and an RCX-safe product.
    """
    if isinstance(value, (LiteralIR, VarIR)):
        return True
    return _rcx_safe_product(value, binding_id, registers)


def _rcx_safe_counter_update(value: ExprIR, binding_id: int,
                             registers: dict[int, int]) -> bool:
    """``v = v +/- lit/home`` as ``_emit_scalar_update`` lowers it in RCX (N2.83)."""
    if (not isinstance(value, BinaryIR) or value.type not in (Type.U64, Type.I64)
            or value.op not in (BinaryOp.ADD, BinaryOp.SUB)):
        return False
    if not (isinstance(value.left, VarIR)
            and value.left.binding.id == binding_id):
        return False
    rhs = value.right
    if isinstance(rhs, LiteralIR):
        immediate = _CodeGen._signed_imm32(rhs)
        return immediate is not None and immediate != 0
    if isinstance(rhs, VarIR):
        return rhs.binding.id == binding_id or rhs.binding.id in registers
    return False


def _rcx_safe_scalar_update(node: SetIR, value: ExprIR, binding_id: int,
                            registers: dict[int, int]) -> bool:
    """``x = x op lit/home`` on a binding other than the RCX one (N2.83).

    These are the immediate and register arms of ``_emit_scalar_update``: the
    update lands in ``x``'s own home (or slot) and the right operand is a
    literal imm32 or a register home, so RCX is at most read as that operand.
    """
    if not isinstance(node.binding.type, Type) or node.binding.type not in (Type.U64, Type.I64):
        return False
    if (not isinstance(value, BinaryIR) or value.type != node.binding.type
            or value.op not in (BinaryOp.ADD, BinaryOp.SUB, BinaryOp.AND,
                                BinaryOp.OR, BinaryOp.XOR)):
        return False
    if not (isinstance(value.left, VarIR)
            and value.left.binding.id == node.binding.id):
        return False
    rhs = value.right
    if isinstance(rhs, LiteralIR):
        immediate = _CodeGen._signed_imm32(rhs)
        return immediate is not None and immediate != 0
    if isinstance(rhs, VarIR):
        return rhs.binding.id == binding_id or rhs.binding.id in registers
    return False


def _rcx_safe_bss_rmw(node: StoreIR, binding_id: int, registers: dict[int, int],
                      taken: set[int], bounded_shifts: frozenset[int],
                      bss_arrays: frozenset[int]) -> bool:
    """``a[i] = a[i] op y`` on a static ``.bss`` word array, as N2.78 lowers it.

    The read-modify-write path of ``_emit_flat_read_modify_write`` is taken only
    when the store index equals the load's index, the value is a commutative
    binary ALU operation over that load, the whole value is call-free, and one
    of its own scratch candidates (R10, R9, R11, R8, RSI, RDI -- never RCX) is
    free. Its index and ``y`` evaluation are then the only code emitted, so
    both must be RCX-safe; a subtraction is refused because its right side
    goes through ``_emit_right_operand``, which loads RCX.
    """
    if not isinstance(node, StoreIR):
        return False
    array_type = node.array.type
    if node.array.id not in bss_arrays:
        return False
    if not isinstance(array_type, ArrayType) or array_type.length is None:
        return False
    if node.bounds not in (BoundsRule.RUNTIME_CHECKED, BoundsRule.STATIC_IN_RANGE):
        return False
    # `_emit_store` resolves a literal index in a statically in-range bounds
    # rule first (`_static_element` -> the "bss" element branch) and never
    # reaches the read-modify-write path; that branch loads the value with
    # the general expression lowering, which may put a non-homed static
    # element into RCX (caught by the fuzz case `a[0] = a[0] & (1 << k)`).
    if node.bounds is BoundsRule.STATIC_IN_RANGE and isinstance(node.index, LiteralIR):
        return False
    expr = node.value
    if (not isinstance(expr, BinaryIR) or expr.type not in (Type.U64, Type.I64)
            or expr.op not in _BINARY_ALU or expr.op not in _COMMUTATIVE_OPERATORS):
        return False
    load_left = (isinstance(expr.left, ArrayLoadIR)
                 and _CodeGen._flat_read_modify_load(node, expr.left))
    load_right = (isinstance(expr.right, ArrayLoadIR)
                  and _CodeGen._flat_read_modify_load(node, expr.right))
    if not load_left and not load_right:
        return False
    if not _call_free_expr(expr):
        return False
    if not any(reg not in taken for reg in (R10, R9, R11, R8, RSI, RDI)):
        return False
    other = expr.right if load_left else expr.left
    return (_rcx_safe_expr(other, binding_id, registers, bounded_shifts, bss_arrays)
            and _rcx_safe_expr(node.index, binding_id, registers,
                               bounded_shifts, bss_arrays))


def _rcx_safe_statement(node, binding_id: int, registers: dict[int, int],
                        taken: set[int], bounded_shifts: frozenset[int],
                        bss_arrays: frozenset[int]) -> bool:
    """True when emitting ``node``'s own code never clobbers an RCX home (N2.83)."""
    if isinstance(node, (BreakIR, ContinueIR)):
        return True
    if isinstance(node, IfIR):
        if not _rcx_safe_test(node.test, binding_id, registers,
                              bounded_shifts, bss_arrays):
            return False
        # A two-arm select parks values in R8/RDX and lets the test use RAX
        # and RCX freely, so that shape is refused outright.
        if (len(node.body) == 1 and len(node.alternative) == 1
                and isinstance(node.body[0], SetIR)
                and isinstance(node.alternative[0], SetIR)
                and node.body[0].binding.id == node.alternative[0].binding.id):
            return False
        # `_emit_cond_increment_pair` folds a bit-tested counter/sum pair into
        # `AND RAX, delta`; it loads delta through RCX unless delta is a
        # register home, and the fold is refused here when it would.
        if (not node.alternative and len(node.body) == 2
                and isinstance(node.body[0], SetIR) and isinstance(node.body[1], SetIR)):
            first, second = node.body
            v0, v1 = first.value, second.value
            if (isinstance(v0, BinaryIR) and v0.op is BinaryOp.ADD
                    and isinstance(v0.left, VarIR)
                    and v0.left.binding.id == first.binding.id
                    and isinstance(v0.right, LiteralIR) and v0.right.value == 1
                    and isinstance(v1, BinaryIR) and v1.op is BinaryOp.ADD
                    and isinstance(v1.left, VarIR)
                    and v1.left.binding.id == second.binding.id
                    and first.binding.id != second.binding.id
                    and isinstance(first.binding.type, Type)
                    and first.binding.type in (Type.U64, Type.I64)
                    and isinstance(second.binding.type, Type)
                    and second.binding.type in (Type.U64, Type.I64)):
                delta = v1.right
                if not (isinstance(delta, VarIR)
                        and (delta.binding.id == binding_id
                             or delta.binding.id in registers)):
                    return False
        return True
    if isinstance(node, WhileIR):
        return (node.max_iterations is None
                and _rcx_safe_test(node.test, binding_id, registers,
                                   bounded_shifts, bss_arrays))
    if isinstance(node, LetIR):
        if node.binding.id == binding_id:
            return _rcx_safe_let_value(node.value, binding_id, registers)
        # Another let in the region: a literal or variable store into its own
        # home or slot only moves the value between registers, and a product
        # takes the destination-home form above, so neither writes RCX.
        return (isinstance(node.value, (LiteralIR, VarIR))
                or _rcx_safe_product(node.value, binding_id, registers))
    if isinstance(node, SetIR):
        value = node.value
        if not isinstance(value, BinaryIR):
            return False
        if node.binding.id == binding_id:
            return _rcx_safe_counter_update(value, binding_id, registers)
        return _rcx_safe_scalar_update(node, value, binding_id, registers)
    if isinstance(node, StoreIR):
        return _rcx_safe_bss_rmw(node, binding_id, registers, taken,
                                 bounded_shifts, bss_arrays)
    # RepeatIR, prints, calls, reads, declarations and every other shape
    # keep the normal allocation.
    return False


def _rcx_region_safe(statements: tuple, positions: dict[int, int],
                     start: int, end: int, binding_id: int,
                     registers: dict[int, int], taken: set[int],
                     bounded_shifts: frozenset[int],
                     bss_arrays: frozenset[int]) -> bool:
    """Walk every statement whose pre-order position lies in ``[start, end]``."""
    ok = True

    def walk(nodes) -> None:
        nonlocal ok
        for node in nodes:
            if not ok:
                return
            position = positions.get(id(node))
            if position is not None and start <= position <= end:
                if not _rcx_safe_statement(node, binding_id, registers, taken,
                                           bounded_shifts, bss_arrays):
                    ok = False
                    return
            if isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk(node.body)

    walk(statements)
    return ok


def _shift_counter_homes(statements: tuple, registers: dict[int, int], taken: set[int],
                         bounded_shifts: frozenset[int],
                         bss_arrays: frozenset[int]) -> dict[int, int]:
    """Home one bounded-shift counter scalar in RCX (N2.83).

    A loop that shifts by ``v % 64`` must put the count in CL, so with ``v`` in
    a stack slot or a callee-saved home every shift copies it into RCX first
    (``MOV RCX, v``). A bitset loop such as the sieve marking and counting
    loops runs that copy once per iteration in the middle of a seven- or
    twelve-instruction body. When ``v`` itself lives in RCX the copy disappears:
    ``Frame.load(RCX, v)`` emits nothing and ``SHL/SHR RAX, CL`` reads the home
    directly, and ``CMP RCX, home`` / ``ADD RCX, home`` / ``INC RCX`` keep the
    counter there across the whole loop.

    RCX is this backend's most heavily used scratch register, so the home is
    granted only to a scalar ``<let>`` whose whole live interval (declaration
    through last read or write, extended over every loop it stays live across)
    is proven free of every emitter that writes RCX for its own use. Only the
    statement and expression shapes the bitset loops need are accepted (see
    ``_rcx_safe_statement`` and ``_rcx_safe_expr``); anything else refuses the
    binding and keeps the normal allocation. The interval must contain a loop
    and at least one bounded shift that uses the binding as its count, and the
    binding must be read at least twice. A binding that already has a register
    home is moved to RCX (its old register is left unused); a slot binding
    takes RCX in place of its slot. Bindings whose regions never overlap may
    share RCX (a marking counter dies before a counting counter starts);
    overlapping candidates are taken in read-weight then declaration order.
    """
    if RCX in taken:
        return {}
    positions: dict[int, int] = {}
    subtree_end: dict[int, int] = {}
    total = 0

    def number(nodes) -> None:
        nonlocal total
        for node in nodes:
            position = total
            total += 1
            positions[id(node)] = position
            if isinstance(node, IfIR):
                number(node.body)
                number(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                number(node.body)
            subtree_end[id(node)] = total - 1

    number(statements)
    starts: dict[int, int] = {}
    loop_positions: list[int] = []

    def collect(nodes) -> None:
        for node in nodes:
            if isinstance(node, (RepeatIR, WhileIR)):
                loop_positions.append(positions[id(node)])
            if isinstance(node, LetIR) and isinstance(node.binding.type, Type):
                position = positions[id(node)]
                if node.binding.id not in starts or position < starts[node.binding.id]:
                    starts[node.binding.id] = position
            if isinstance(node, IfIR):
                collect(node.body)
                collect(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                collect(node.body)

    collect(statements)
    if not starts:
        return {}
    ends = dict(starts)
    reads: dict[int, int] = {}
    shift_uses: dict[int, list[int]] = {}

    def note_expr(expr: ExprIR, weight: int, position: int) -> None:
        if id(expr) in bounded_shifts:
            count_id = _bounded_shift_counter(expr)
            if count_id is not None and count_id in starts:
                shift_uses.setdefault(count_id, []).append(position)
        if isinstance(expr, VarIR) and expr.binding.id in starts:
            key = expr.binding.id
            reads[key] = reads.get(key, 0) + weight
            ends[key] = max(ends[key], position)
        for child in expr.children():
            note_expr(child, weight, position)

    def note_node(node) -> None:
        if not isinstance(node, StmtIR):
            for key in ends:
                ends[key] = total
            return
        position = positions[id(node)]
        weight = max(1, node.weight)
        if isinstance(node, (PrintValueIR, LetIR, SetIR, SetFieldIR, ReturnIR, CallStmtIR)):
            if node.value is not None:
                note_expr(node.value, weight, position)
            if isinstance(node, SetIR) and node.binding.id in ends:
                ends[node.binding.id] = max(ends[node.binding.id], position)
        elif isinstance(node, PrintBytesIR):
            note_expr(node.length, weight, position)
            if node.offset is not None:
                note_expr(node.offset, weight, position)
        elif isinstance(node, InputIR):
            if node.ok is not None and node.ok.id in ends:
                ends[node.ok.id] = max(ends[node.ok.id], position)
        elif isinstance(node, ArrayDeclIR):
            if node.count is not None and node.count.id in ends:
                ends[node.count.id] = max(ends[node.count.id], position)
        elif isinstance(node, ReadIR):
            if node.want is not None and node.want.id in starts:
                reads[node.want.id] = reads.get(node.want.id, 0) + weight
            for binding_id in (node.count.id,
                               node.eof.id if node.eof is not None else None,
                               node.truncated.id if node.truncated is not None else None,
                               node.want.id if node.want is not None else None):
                if binding_id in ends:
                    ends[binding_id] = max(ends[binding_id], position)
        elif isinstance(node, (StoreIR, ArraySetFieldIR)):
            note_expr(node.index, weight, position)
            note_expr(node.value, weight, position)
        elif isinstance(node, IfIR):
            note_expr(node.test, weight, position)
            for child in node.body:
                note_node(child)
            for child in node.alternative:
                note_node(child)
        elif isinstance(node, (RepeatIR, WhileIR)):
            if isinstance(node, WhileIR):
                note_expr(node.test, weight, position)
            for child in node.body:
                note_node(child)
        elif isinstance(node, HaltIR):
            if node.code_expr is not None:
                note_expr(node.code_expr, weight, position)
        elif not isinstance(node, (ArrayDeclIR, StructDeclIR, PrintTextIR,
                                   BreakIR, ContinueIR)):
            for key in ends:
                ends[key] = total

    for node in statements:
        note_node(node)

    loops: list[tuple[int, int]] = []

    def collect_loops(nodes) -> None:
        for node in nodes:
            if isinstance(node, IfIR):
                collect_loops(node.body)
                collect_loops(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                loops.append((positions[id(node)], subtree_end[id(node)]))
                collect_loops(node.body)

    collect_loops(statements)
    changed = True
    while changed:
        changed = False
        for key, start in starts.items():
            end = ends[key]
            for loop_start, loop_end in loops:
                if start <= loop_start <= end and end < loop_end:
                    end = loop_end
                    changed = True
            ends[key] = end

    order = sorted(starts, key=lambda bid: (-reads.get(bid, 0), starts[bid]))
    accepted: dict[int, int] = {}
    regions: list[tuple[int, int]] = []
    for binding_id in order:
        if reads.get(binding_id, 0) < 2:
            continue
        start, end = starts[binding_id], ends[binding_id]
        if not any(start <= lp <= end for lp in loop_positions):
            continue
        if not any(start <= pos <= end for pos in shift_uses.get(binding_id, ())):
            continue
        # Two bodies may share RCX when their live regions never overlap: the
        # bitset sieve's marking counter dies before its counting counter is
        # declared. A binding referenced inside an accepted region extends
        # its own region there, so overlap also rejects cross-references.
        if any(not (end < s0 or start > e0) for s0, e0 in regions):
            continue
        if not _rcx_region_safe(statements, positions, start, end, binding_id,
                                registers, taken, bounded_shifts, bss_arrays):
            continue
        accepted[binding_id] = RCX
        regions.append((start, end))
    return accepted


def _array_element_homes(
        statements: tuple, taken: set[int],
        pool: tuple[int, ...] = ARRAY_REGISTERS,
        exclude: frozenset[int] = frozenset()) -> dict[int, tuple[int | None, ...]]:
    """Home the hottest statically indexed array elements in registers.

    An ``<array>`` element already lives one per 8-byte frame slot and a literal
    index reaches it with a fixed displacement, so each store and each read is
    a memory operation on a slot that typically holds a loop-carried value.
    Keeping such an element in a callee-saved register removes that round trip:
    it is the same data the C compiler's scalar replacement of aggregates keeps
    in a register, reached here with one fixed home per element.

    An array qualifies only when *every* access to it in this body is
    statically proven and literal. A computed index addresses an arbitrary
    element -- including one that would be homed -- and a register cannot be
    indexed, so an array with any such access keeps all of its slots.
    Element ``e`` is a candidate when its weighted access count (the statement's
    loop multiplier, the same weight ``_register_locals`` uses) is at least two:
    one access cannot repay the home. Candidates are ranked by that count, then
    by declaration order, then by element index, and take the first registers
    of ``pool`` that do not already hold a scalar local; the rest
    keep their slots. Nothing here shares a home between two elements: like
    ``_register_locals`` this is a fixed home per element with no live-range
    analysis, so it never needs to prove that two elements do not interfere.
    """
    declared: list = []
    counts: dict[int, list[int]] = {}
    computed: set[int] = set()          # arrays with at least one non-literal access

    def note_access(array, index: ExprIR, bounds: BoundsRule, weight: int) -> None:
        if not isinstance(array.type, ArrayType) or array.id in exclude:
            return  # bytes buffers and excluded arrays keep their storage layout
        length = array.type.length
        if length is None:
            computed.add(array.id)
            return
        counts.setdefault(array.id, [0] * length)
        if (bounds is not BoundsRule.STATIC_IN_RANGE
                or not isinstance(index, LiteralIR)
                or not 0 <= index.value < length):
            computed.add(array.id)
            return
        counts[array.id][index.value] += weight

    def note_expr(expr: ExprIR, weight: int) -> None:
        if isinstance(expr, ArrayLoadIR):
            note_access(expr.array, expr.index, expr.bounds, weight)
        elif isinstance(expr, VarIR) and isinstance(expr.binding.type, ArrayType):
            # A bare array name is only a by-reference call argument: the callee
            # reads and writes elements through the pointer, so the array must
            # keep its frame block instead of register homes.
            computed.add(expr.binding.id)
        for child in expr.children():
            note_expr(child, weight)

    def note_statements(nodes) -> None:
        for node in nodes:
            if not isinstance(node, StmtIR):
                # A shape this backend has no encoding for is refused by
                # ``_emit_stmt``; the analysis passes over it instead of
                # inventing a weight for it.
                continue
            weight = max(1, node.weight)
            if isinstance(node, ArrayDeclIR):
                if node.binding.id not in exclude:
                    declared.append(node.binding)
            elif isinstance(node, PrintValueIR):
                note_expr(node.value, weight)
            elif isinstance(node, PrintBytesIR):
                note_expr(node.length, weight)
                if node.offset is not None:
                    note_expr(node.offset, weight)
            elif isinstance(node, (LetIR, SetIR, SetFieldIR, CallStmtIR)):
                note_expr(node.value, weight)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                if isinstance(node, StoreIR):
                    note_access(node.array, node.index, node.bounds, weight)
                note_expr(node.index, weight)
                note_expr(node.value, weight)
            elif isinstance(node, IfIR):
                note_expr(node.test, weight)
                note_statements(node.body)
                note_statements(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR):
                    note_expr(node.test, weight)
                note_statements(node.body)
            elif isinstance(node, ReturnIR):
                if node.value is not None:
                    note_expr(node.value, weight)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    note_expr(node.code_expr, weight)

    note_statements(statements)
    by_id = {binding.id: binding for binding in declared}
    ranked: list[tuple[int, int, int, int]] = []
    for order, binding in enumerate(declared):
        if binding.id in computed:
            continue
        if not isinstance(binding.type, ArrayType):
            continue
        if isinstance(binding.type.element, StructType):
            # One struct element is a block of slots, not one home: it keeps its
            # frame slots exactly as a struct variable does.
            continue
        per_element = counts.get(binding.id)
        if not per_element:  # pragma: no cover - a declaration with no access
            continue
        for index, weight in enumerate(per_element):
            if weight >= 2:
                ranked.append((-weight, order, index, binding.id))
    ranked.sort()
    free = [reg for reg in pool if reg not in taken]
    homes: dict[int, list[int | None]] = {}
    for position, (_, _, index, binding_id) in enumerate(ranked):
        if position >= len(free):
            break
        length = by_id[binding_id].type.length
        homes.setdefault(binding_id, [None] * length)[index] = free[position]
    return {binding_id: tuple(values) for binding_id, values in homes.items()}


def _loop_counter_homes(statements: tuple, taken: set[int],
                        pool: tuple[int, ...] = CALLEE_SAVED_HOMES) -> dict[int, int]:
    """Reuse counter homes at the same lexical loop depth.

    Each loop initializes its counter before entry. Sequential loops and
    mutually exclusive branches cannot have simultaneously active counters;
    nested loops can. Keep all scalar/array/constant homes disjoint.
    """
    free = [reg for reg in pool if reg not in taken]
    homes: dict[int, int] = {}

    def walk(nodes, depth: int) -> None:
        for node in nodes:
            if isinstance(node, IfIR):
                walk(node.body, depth)
                walk(node.alternative, depth)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR) and node.max_iterations is None:
                    # An unbounded Linux <while> has no counter register.
                    walk(node.body, depth)
                    continue
                if depth < len(free):
                    homes[id(node)] = free[depth]
                walk(node.body, depth + 1)

    walk(statements, 0)
    return homes


def _loop_variable_homes(statements: tuple, taken: set[int],
                         pool: tuple[int, ...] = LOCAL_REGISTERS,
                         already: frozenset[int] = frozenset()) -> dict[int, int]:
    """Home a block-local count-up ``<while>`` counter in a register.

    Matches the shape ``<let name=v value=.../>`` immediately followed by a
    ``<while test="v < N">`` in the same statement list, where the loop body
    contains exactly one write to ``v`` and it is ``v = v + 1``. The binding
    must not be referenced anywhere after the loop in its block, so two
    sequential loops may reuse one register at the same depth while nested
    loops take different ones. ``taken`` registers are never reused, and a
    binding already homed by ``_register_locals`` (``already``) is left alone.
    """
    homes: dict[int, int] = {}
    pool = tuple(pool)

    def expr_reads(expr: ExprIR, binding_id: int) -> bool:
        if isinstance(expr, VarIR):
            return expr.binding.id == binding_id
        return any(expr_reads(child, binding_id) for child in expr.children())

    def references(nodes, binding_id: int) -> bool:
        """True when ``binding_id`` is read or written anywhere in ``nodes``.

        Any statement shape this walk does not know counts as a reference, so
        a future node kind cannot silently shorten a counter's live range.
        """
        for node in nodes:
            if isinstance(node, PrintTextIR):
                continue
            if isinstance(node, PrintValueIR):
                if expr_reads(node.value, binding_id):
                    return True
            elif isinstance(node, PrintBytesIR):
                if (node.buffer.id == binding_id or expr_reads(node.length, binding_id)
                        or (node.offset is not None
                            and expr_reads(node.offset, binding_id))):
                    return True
            elif isinstance(node, LetIR):
                if node.binding.id == binding_id or expr_reads(node.value, binding_id):
                    return True
            elif isinstance(node, InputIR):
                if (node.binding.id == binding_id
                        or (node.ok is not None and node.ok.id == binding_id)):
                    return True
            elif isinstance(node, ReadIR):
                if (node.buffer.id == binding_id or node.count.id == binding_id
                        or (node.eof is not None and node.eof.id == binding_id)
                        or (node.want is not None and node.want.id == binding_id)
                        or (node.truncated is not None
                            and node.truncated.id == binding_id)):
                    return True
            elif isinstance(node, SetIR):
                if node.binding.id == binding_id or expr_reads(node.value, binding_id):
                    return True
            elif isinstance(node, SetFieldIR):
                if node.binding.id == binding_id or expr_reads(node.value, binding_id):
                    return True
            elif isinstance(node, ArrayDeclIR):
                if (node.binding.id == binding_id
                        or (node.count is not None and node.count.id == binding_id)):
                    return True
            elif isinstance(node, StructDeclIR):
                if node.binding.id == binding_id:
                    return True
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                if (node.array.id == binding_id or expr_reads(node.index, binding_id)
                        or expr_reads(node.value, binding_id)):
                    return True
            elif isinstance(node, IfIR):
                if (expr_reads(node.test, binding_id) or references(node.body, binding_id)
                        or references(node.alternative, binding_id)):
                    return True
            elif isinstance(node, RepeatIR):
                if (node.index is not None and node.index.id == binding_id) \
                        or references(node.body, binding_id):
                    return True
            elif isinstance(node, WhileIR):
                if expr_reads(node.test, binding_id) or references(node.body, binding_id):
                    return True
            elif isinstance(node, ReturnIR):
                if node.value is not None and expr_reads(node.value, binding_id):
                    return True
            elif isinstance(node, CallStmtIR):
                if expr_reads(node.value, binding_id):
                    return True
            elif isinstance(node, HaltIR):
                if node.code_expr is not None and expr_reads(node.code_expr, binding_id):
                    return True
            elif isinstance(node, (BreakIR, ContinueIR)):
                continue
            else:
                return True
        return False

    def writes(nodes, binding_id: int) -> list:
        """Every statement in ``nodes`` that stores into ``binding_id``."""
        found: list = []
        for node in nodes:
            if isinstance(node, SetIR) and node.binding.id == binding_id:
                found.append(node)
            elif isinstance(node, InputIR) and (
                    node.binding.id == binding_id
                    or (node.ok is not None and node.ok.id == binding_id)):
                found.append(node)
            elif isinstance(node, ReadIR) and (
                    node.count.id == binding_id
                    or (node.eof is not None and node.eof.id == binding_id)
                    or (node.truncated is not None
                        and node.truncated.id == binding_id)):
                found.append(node)
            elif isinstance(node, ArrayDeclIR) and (
                    node.binding.id == binding_id
                    or (node.count is not None and node.count.id == binding_id)):
                found.append(node)
            elif isinstance(node, IfIR):
                found.extend(writes(node.body, binding_id))
                found.extend(writes(node.alternative, binding_id))
            elif isinstance(node, (RepeatIR, WhileIR)):
                found.extend(writes(node.body, binding_id))
            elif not isinstance(node, (PrintTextIR, PrintValueIR, PrintBytesIR,
                                       LetIR, SetIR, StructDeclIR, SetFieldIR,
                                       StoreIR, ArraySetFieldIR, ReturnIR,
                                       CallStmtIR, BreakIR, ContinueIR, HaltIR)):
                # Fail closed on an unknown statement shape.
                found.append(node)
        return found

    def matches_let(letter, loop) -> bool:
        if not isinstance(letter, LetIR) or not isinstance(loop, WhileIR):
            return False
        binding = letter.binding
        if not isinstance(binding.type, Type) or not binding.type.integer:
            return False
        test = loop.test
        if not isinstance(test, CompareIR) or test.op not in (CompareOp.LT, CompareOp.LE):
            return False
        left = test.left
        if not (isinstance(left, VarIR) and left.binding.id == binding.id):
            return False
        stores = writes(loop.body, binding.id)
        if len(stores) != 1 or not isinstance(stores[0], SetIR):
            return False
        value = stores[0].value
        if not isinstance(value, BinaryIR) or value.op is not BinaryOp.ADD:
            return False
        def is_var(expr) -> bool:
            return isinstance(expr, VarIR) and expr.binding.id == binding.id
        def is_one(expr) -> bool:
            return isinstance(expr, LiteralIR) and expr.value == 1
        return ((is_var(value.left) and is_one(value.right))
                or (is_var(value.right) and is_one(value.left)))

    def walk(nodes, active: frozenset[int]) -> None:
        i = 0
        while i < len(nodes):
            node = nodes[i]
            if (isinstance(node, LetIR) and i + 1 < len(nodes)
                    and matches_let(node, nodes[i + 1])):
                loop = nodes[i + 1]
                binding_id = node.binding.id
                if (binding_id not in already
                        and not references(nodes[i + 2:], binding_id)):
                    free = [reg for reg in pool if reg not in taken and reg not in active]
                    if free:
                        reg = free[0]
                        homes[binding_id] = reg
                        walk(loop.body, active | {reg})
                        i += 2
                        continue
                # Not homed: let the next iteration walk the WhileIR once.
                i += 1
                continue
            if isinstance(node, IfIR):
                walk(node.body, active)
                walk(node.alternative, active)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk(node.body, active)
            i += 1

    walk(statements, frozenset())
    return homes


def _wide_literal(value: int) -> bool:
    """True when no sign-extended imm8/imm32 holds this literal (N2.9).

    The same range test ``_signed_imm32`` applies to an instruction operand: a
    64-bit literal outside it needs ``MOVABS`` (ten bytes plus a register)
    instead of an immediate, which is what makes a home worth giving it.
    """
    if value >= 2 ** 63:
        value -= 2 ** 64
    return not -2 ** 31 <= value < 2 ** 31


def _rip_literal(value: int) -> bool:
    """True when only the ten-byte MOVABS can name this literal as a register.

    On the Linux optimize path a value in ``0 .. 2**32-1`` uses the five/six-
    byte ``MOV r32, imm32`` (zero-extending) and one in ``-2**31 .. 2**31-1``
    the seven-byte ``C7 /0`` form. A RIP-relative .data word is seven bytes for
    a load or an ALU/MUL memory operand, so it only wins where the immediate
    form is the ten-byte ``MOVABS``: below ``-2**31`` or at/above ``2**32``.
    """
    return value < -2 ** 31 or value >= 2 ** 32


def _constant_pool_homes(statements: tuple, taken: set[int],
                         inline_functions: dict | None = None,
                         pool: tuple[int, ...] = CALLEE_SAVED_HOMES) -> dict[int, int]:
    """Home the body's repeated wide literals in the registers still free.

    ``<repeat times="64"> v = (v ^ (v >> 30)) * 0xbf58476d1ce4e5b9`` needs a
    ten-byte ``MOVABS RCX, imm64`` before every ``IMUL`` that uses the
    constant, although the value never changes. Loading it once in the prologue
    and naming that register as the operand turns each use into a three-byte
    register form (``IMUL RAX, R13``) and removes the extra move.

    Only literals no immediate can encode (``_wide_literal``) and that the
    expanded program uses at least twice (weighted by the statement's loop
    multiplier, the same weight ``_register_locals`` uses) are candidates: a
    narrow literal already has a one-instruction form, and one use cannot repay
    the prologue load. Candidates take the free registers in rank order (use
    count, then first appearance), so the result is deterministic and a body
    that does not qualify gets no prologue load at all.
    """
    counts: dict[int, int] = {}
    first_seen: dict[int, int] = {}
    hot_in_loop: set[int] = set()

    def note_expr(expr: ExprIR, weight: int, in_loop: bool = False) -> None:
        if isinstance(expr, CallIR) and expr.name in (inline_functions or {}):
            # The approved inline body is call-free; count its literals at
            # the call site's loop weight, not at the callee's own weight.
            for argument in expr.args:
                note_expr(argument, weight, in_loop)
            note_expr(inline_functions[expr.name][1], weight, in_loop)
            return
        value = expr.value if isinstance(expr, LiteralIR) else _constant_value(expr)
        if value is not None:
            # N2.8 folds a constant subtree to one value, so that value is what
            # the image actually moves; a literal inside it never reaches the
            # encoding and must not earn a home of its own.
            if _wide_literal(value):
                if value not in counts:
                    first_seen[value] = len(first_seen)
                counts[value] = counts.get(value, 0) + weight
            return
        if isinstance(expr, BinaryIR) and expr.op in (BinaryOp.DIV, BinaryOp.MOD):
            # The multiply-high form materialises this synthetic reciprocal
            # with MOVABS; inside a loop that load repeats every iteration
            # even when the statement's static weight is 1 (an unbounded
            # <while>), so it earns a pool register on its own.
            magic = _magic_constant_division(expr)
            if magic is not None:
                mv = magic[1]
                if _wide_literal(mv):
                    if mv not in counts:
                        first_seen[mv] = len(first_seen)
                    counts[mv] = counts.get(mv, 0) + weight
                    if in_loop:
                        hot_in_loop.add(mv)
        if isinstance(expr, BinaryIR):
            note_expr(expr.left, weight, in_loop)
            # A shift count or a divisor has to be in CL/RCX whatever home it
            # has (``_emit_right_operand``), so a constant there cannot use the
            # register operand this pool exists for; a nested constant inside a
            # larger right-hand expression still can.
            if not (expr.op in _RCX_OPERAND_OPERATORS
                    and _constant_operand(expr.right) is not None):
                note_expr(expr.right, weight, in_loop)
            return
        for child in expr.children():
            note_expr(child, weight, in_loop)

    def note_statements(nodes, in_loop: bool = False) -> None:
        for node in nodes:
            if not isinstance(node, StmtIR):
                # A shape this backend has no encoding for is refused by
                # ``_emit_stmt``; the analysis passes over it instead of
                # inventing a weight for it.
                continue
            weight = max(1, node.weight)
            if isinstance(node, PrintValueIR):
                note_expr(node.value, weight, in_loop)
            elif isinstance(node, PrintBytesIR):
                note_expr(node.length, weight, in_loop)
                if node.offset is not None:
                    note_expr(node.offset, weight, in_loop)
            elif isinstance(node, (LetIR, SetIR, SetFieldIR, CallStmtIR)):
                note_expr(node.value, weight, in_loop)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                note_expr(node.index, weight, in_loop)
                note_expr(node.value, weight, in_loop)
            elif isinstance(node, IfIR):
                note_expr(node.test, weight, in_loop)
                note_statements(node.body, in_loop)
                note_statements(node.alternative, in_loop)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR):
                    note_expr(node.test, weight,
                              in_loop or node.max_iterations is None)
                note_statements(node.body, True)
            elif isinstance(node, ReturnIR):
                if node.value is not None:
                    note_expr(node.value, weight, in_loop)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    note_expr(node.code_expr, weight, in_loop)

    note_statements(statements)
    ranked = sorted(
        (value for value, count in counts.items()
         if count >= 2 or value in hot_in_loop),
        key=lambda value: (-counts[value], first_seen[value]))
    free = [reg for reg in pool if reg not in taken]
    return {value: free[index] for index, value in enumerate(ranked[:len(free)])}


def _call_free_body(statements: tuple) -> bool:
    """True when this body emits no call that returns to it (N2.12).

    A caller-saved register is usable as a home only while nothing clobbers it,
    so the whole body has to be free of every call this backend emits: a
    language call (which also owns R8-R11 as inline argument homes), a
    ``<print>`` (a helper call that returns), and a ``<halt>`` (a syscall, which
    destroys RCX and R11). The two fault helpers are deliberately not excluded:
    they are reached only from the fault path, which ends the process in a
    ``ud2``, so a value they clobber is already unobservable.

    A shape this walk does not know counts as a call, because guessing wrong
    here would silently corrupt a value rather than refuse the program.
    """
    def expr_calls(expr: ExprIR) -> bool:
        if isinstance(expr, CallIR):
            return True
        return any(expr_calls(child) for child in expr.children())

    def walk(nodes) -> bool:
        for node in nodes:
            if not isinstance(node, StmtIR):
                return True
            if isinstance(node, (PrintValueIR, PrintTextIR, PrintBytesIR, HaltIR, InputIR,
                                 ReadIR, CallStmtIR)):
                return True
            if isinstance(node, (LetIR, SetIR, SetFieldIR, ReturnIR)):
                if node.value is not None and expr_calls(node.value):
                    return True
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                if expr_calls(node.index) or expr_calls(node.value):
                    return True
            elif isinstance(node, IfIR):
                if expr_calls(node.test) or walk(node.body) or walk(node.alternative):
                    return True
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR) and expr_calls(node.test):
                    return True
                if walk(node.body):
                    return True
            elif not isinstance(node, (ArrayDeclIR, StructDeclIR, BreakIR, ContinueIR)):
                return True
        return False

    return not walk(statements)


def _declares_slots(statements: tuple) -> bool:
    """True when a declaration in this body zeroes a frame slot block.

    ``<array>`` and ``<struct>`` declarations zero their slots with REP STOSQ,
    which reads RDI and RCX, so RDI cannot hold a live home there.
    """
    for node in statements:
        if isinstance(node, (ArrayDeclIR, StructDeclIR)):
            return True
        if isinstance(node, IfIR) and (_declares_slots(node.body)
                                       or _declares_slots(node.alternative)):
            return True
        if isinstance(node, (RepeatIR, WhileIR)) and _declares_slots(node.body):
            return True
    return False


def _may_select_in(statements: tuple) -> bool:
    """True when a body holds an ``<if>`` shaped like the N2.11 select.

    ``_emit_select`` parks the failing arm in R8 before the taken arm is
    evaluated, so R8 may not hold a language value anywhere in such a body.
    The shape test is the structural half of ``_select_plan`` (one assignment
    per arm, same binding); the plan itself needs a frame that does not exist
    yet, and being conservative here costs at most one register.
    """
    for node in statements:
        if (isinstance(node, IfIR) and len(node.body) == 1
                and len(node.alternative) == 1
                and isinstance(node.body[0], SetIR)
                and isinstance(node.alternative[0], SetIR)
                and node.body[0].binding.id == node.alternative[0].binding.id):
            return True
        if isinstance(node, IfIR) and (_may_select_in(node.body)
                                       or _may_select_in(node.alternative)):
            return True
        if isinstance(node, (RepeatIR, WhileIR)) and _may_select_in(node.body):
            return True
    return False


def _call_free_avoid(statements: tuple, params: tuple) -> frozenset[int]:
    """Registers no caller-saved home may take in this body (N2.12)."""
    avoid = set(ARGUMENT_REGISTERS[:len(params)])
    if _may_select_in(statements):
        avoid.add(R8)
    if _declares_slots(statements):
        avoid.add(RDI)
    return frozenset(avoid)


def _call_free_homes(statements: tuple, params: tuple) -> tuple[int, ...]:
    """The caller-saved registers this body may keep values in."""
    avoid = _call_free_avoid(statements, params)
    return tuple(reg for reg in CALLER_SAVED_HOMES if reg not in avoid)


def _lea_shape(expr: BinaryIR) -> tuple[ExprIR, int, ExprIR | None, int] | None:
    """``(index, scale, base, displacement)`` for ``index*scale + base + disp``.

    Decided from the IR shape alone, so the same expression always takes the
    same form; the caller resolves the two operand nodes to registers and is
    responsible for the evaluation order. ``base`` is never a literal (a
    literal term has already become ``displacement``) and is never ``None``
    together with a non-zero scale, so one LEA always suffices.
    """
    def product(node) -> tuple[ExprIR, int] | None:
        if not isinstance(node, BinaryIR) or node.op is not BinaryOp.MUL:
            return None
        factor, multiplier = node.left, node.right
        if isinstance(factor, LiteralIR) and not isinstance(multiplier, LiteralIR):
            factor, multiplier = multiplier, factor
        if not isinstance(multiplier, LiteralIR):
            return None
        return factor, multiplier.value

    def offset(node) -> int | None:
        return _CodeGen._signed_imm32(node)

    if expr.op is BinaryOp.MUL:
        item = product(expr)
        if item is None or _LEA_SELF_SCALES.get(item[1]) is None:
            return None
        return (item[0], _LEA_SELF_SCALES[item[1]], item[0], 0)
    if expr.op is not BinaryOp.ADD:
        return None
    left, right = expr.left, expr.right
    if isinstance(left, LiteralIR):
        if isinstance(right, LiteralIR):
            return None
        left, right = right, left
    if isinstance(right, LiteralIR):
        item = product(left)
        value = offset(right)
        if item is None or value is None or _LEA_SELF_SCALES.get(item[1]) is None:
            return None
        return (item[0], _LEA_SELF_SCALES[item[1]], item[0], value)
    item = product(left)
    if item is not None and _LEA_INDEX_SCALES.get(item[1]) is not None:
        return (item[0], _LEA_INDEX_SCALES[item[1]], right, 0)
    item = product(right)
    if item is not None and _LEA_INDEX_SCALES.get(item[1]) is not None:
        return (item[0], _LEA_INDEX_SCALES[item[1]], left, 0)
    return (left, 1, right, 0)


def _struct_call_sites(statements: tuple) -> dict[int, int]:
    """Every struct-returning call in one body, keyed by node, with its slots.

    Each one needs a block of its own in the caller's frame: a struct value is
    never a register, and the callee writes the result through a pointer.
    """
    sites: dict[int, int] = {}

    def note(expr) -> None:
        if isinstance(expr, CallIR) and isinstance(expr.type, StructType):
            sites[id(expr)] = _slot_count(expr.type)
        for child in expr.children():
            note(child)

    for node in _walk_stmts(statements):
        if isinstance(node, (PrintValueIR, LetIR, SetIR, SetFieldIR, ReturnIR, CallStmtIR)):
            if node.value is not None:
                note(node.value)
        elif isinstance(node, PrintBytesIR):
            note(node.length)
            if node.offset is not None:
                note(node.offset)
        elif isinstance(node, (StoreIR, ArraySetFieldIR)):
            note(node.index)
            note(node.value)
        elif isinstance(node, (IfIR, WhileIR)):
            note(node.test)
    return sites


def _frame_access_weights(statements: tuple) -> dict[int, int]:
    """Memory operands per frame block, for the N2.16 placement order.

    The key is a binding id for a value's block and ``id(node)`` for a bounded
    loop's hidden counter, exactly as ``_make_frame`` records them. The count is
    *static*: a statement inside a loop is emitted once, so a loop does not
    multiply its block -- this decides code size, not run time.

    It counts the memory operands the emitter issues, not source references: a
    ``<let>`` and a ``<set>`` write their block without reading it, an array
    reference names its base once however its index is computed, a field access
    names its struct block, and a bounded loop's hidden counter is compared and
    updated once. It is an estimate of where the bytes are, so it can under-count
    where a pass removed a frame operand (a register-homed array element) and a
    shape it does not know contributes nothing; it never adds an operand the
    emitter does not issue for the block it names.
    """
    counts: dict[int, int] = {}

    def note(key: int, count: int = 1) -> None:
        counts[key] = counts.get(key, 0) + count

    def note_expr(expr: ExprIR) -> None:
        if isinstance(expr, VarIR):
            note(expr.binding.id)
        elif isinstance(expr, (ArrayLoadIR, ArrayFieldIR)):
            note(expr.array.id)
            note_expr(expr.index)
        elif isinstance(expr, FieldIR):
            note(expr.binding.id)
        else:
            for child in expr.children():
                note_expr(child)

    def note_statements(nodes) -> None:
        for node in nodes:
            if isinstance(node, (PrintValueIR, ReturnIR, CallStmtIR)):
                if node.value is not None:
                    note_expr(node.value)
            elif isinstance(node, PrintBytesIR):
                note(node.buffer.id)
                note_expr(node.length)
                if node.offset is not None:
                    note_expr(node.offset)
            elif isinstance(node, LetIR):
                note(node.binding.id)          # the initialising store
                note_expr(node.value)
            elif isinstance(node, InputIR):
                note(node.binding.id)          # the input value's store
                if node.ok is not None:
                    note(node.ok.id)           # the ok flag store
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    note(node.count.id)        # the count store
            elif isinstance(node, ReadIR):
                note(node.buffer.id)           # the buffer is filled bytewise
                note(node.count.id)            # the count store
                if node.eof is not None:
                    note(node.eof.id)          # the eof flag store
                if node.truncated is not None:
                    note(node.truncated.id)    # the truncated flag store
                if node.want is not None:
                    note(node.want.id)         # the want length read
            elif isinstance(node, (SetIR, SetFieldIR)):
                note(node.binding.id)          # the store
                note_expr(node.value)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                note(node.array.id)            # the store
                note_expr(node.index)
                note_expr(node.value)
            elif isinstance(node, IfIR):
                note_expr(node.test)
                note_statements(node.body)
                note_statements(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR):
                    note_expr(node.test)
                elif node.index is not None:
                    note(node.index.id)        # the loop's own start value
                if not (isinstance(node, WhileIR) and node.max_iterations is None):
                    note(id(node), 2)          # its compare and its update
                note_statements(node.body)

    note_statements(statements)
    return counts


def _weighted_block_order(blocks: list, weights: dict[int, int]) -> list:
    """Frame blocks ordered by the bytes the short displacement saves per byte.

    A block inside the 128 bytes a one-byte displacement reaches saves three
    bytes on every access it carries; a block below that window saves nothing.
    So the choice is a knapsack over that window and the blocks that pay most
    per byte of it are taken first, while each one still fits. Equal density
    keeps the N2.15 order -- the smaller block first, then source order -- so a
    body whose blocks all weigh the same lands exactly where N2.15 put it, and
    only a block that is reached more often than a smaller one trades places
    with it.

    A block larger than the window can never sit entirely inside it, so it goes
    after every block that can: ordering it by density would spend the window
    on a block that cannot use it and push the small blocks out.
    """
    def density(item):
        position, (size, _kind, key) = item
        return (-Fraction(3 * weights.get(key, 0), size), size, position)

    near: list = []
    far: list = []
    room = _SHORT_DISPLACEMENT_BYTES
    for _position, block in sorted(enumerate(blocks), key=density):
        if block[0] <= room:
            near.append(block)
            room -= block[0]
        else:
            far.append(block)
    return near + far


def _for_index_alias_bound(node: RepeatIR) -> int | None:
    """Exclusive counter bound when an indexed ``<for>`` aliases its counter.

    The index binding can name the loop counter register itself whenever the
    counter runs from the loop's ``first`` value (biased) rather than from 0;
    the bound is then ``first + count``. Only a non-negative literal start
    whose bound still fits the sign-extended imm32 compare is aliased (N2.81).
    Returns ``None`` when the loop keeps the 0-based counter and the
    per-iteration index copy.
    """
    first = node.first if node.first is not None else 0
    if first < 0 or first + node.count > 0x7FFFFFFF:
        return None
    return first + node.count


def _loop_index_alias_homes(statements: tuple, counters: dict[int, int] | None,
                            registers: dict[int, int] | None) -> dict[int, int]:
    """Loop index bindings that are exactly their loop counter register.

    A ``<for name="i" from="F" to="N">`` loop already keeps its counter in a
    register (``counters``), biased to start at ``F``; the index binding is a
    separate stack slot that the body copies the counter into at the top of
    every iteration. When the start is a non-negative literal whose bound fits
    an imm32 compare (N2.81 extended this from the zero-based case) and the
    body never writes the index binding, the binding's value is the counter
    register itself for the whole body, so the binding can name that register
    instead of owning a slot.
    """
    if not counters or registers is None:
        return {}
    aliases: dict[int, int] = {}

    def writes(nodes, binding_id: int) -> bool:
        return _binding_written(nodes, binding_id)

    def walk(nodes) -> None:
        for node in nodes:
            if isinstance(node, RepeatIR):
                if (node.index is not None
                        and _for_index_alias_bound(node) is not None
                        and id(node) in counters
                        and not writes(node.body, node.index.id)):
                    aliases[node.index.id] = counters[id(node)]
                walk(node.body)
            elif isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, WhileIR):
                walk(node.body)

    walk(statements)
    return aliases


def _binding_written(nodes, binding_id: int) -> bool:
    """True when any node in this subtree writes the binding (N2.69 fix).

    Every write effect counts, not only ``<set>``: ``<read count=.../>``,
    ``<read eof=.../>``, ``<input ok=.../>`` and a bytes ``<let count=.../>``
    all store into an existing binding, so an alias that shares the binding's
    slot with a loop counter would be corrupted by them. The same walk as
    ``_written_bindings`` decides; a unit test pins that they agree.
    """
    for node in nodes:
        if isinstance(node, SetIR) and node.binding.id == binding_id:
            return True
        if isinstance(node, ArrayDeclIR):
            if node.count is not None and node.count.id == binding_id:
                return True
        elif isinstance(node, InputIR):
            if node.ok is not None and node.ok.id == binding_id:
                return True
        elif isinstance(node, ReadIR):
            if node.count.id == binding_id:
                return True
            if node.eof is not None and node.eof.id == binding_id:
                return True
            if node.truncated is not None and node.truncated.id == binding_id:
                return True
        elif isinstance(node, IfIR):
            if (_binding_written(node.body, binding_id)
                    or _binding_written(node.alternative, binding_id)):
                return True
        elif isinstance(node, (RepeatIR, WhileIR)):
            if _binding_written(node.body, binding_id):
                return True
    return False


def _repeat_index_written(nodes, binding_id: int) -> bool:
    """True when a node in this subtree writes the binding (N2.69)."""
    return _binding_written(nodes, binding_id)


def _make_frame(statements: tuple, params: tuple = (),
                *, register_locals: bool = False,
                inline_functions: dict | None = None,
                call_free: bool = False,
                struct_return: bool = False,
                compact_layout: bool = False,
                avoid: frozenset[int] = frozenset(),
                static_arrays: frozenset[int] = frozenset(),
                readonly_arrays: frozenset[int] = frozenset(),
                bss_arrays: frozenset[int] = frozenset(),
                bounded_shifts: frozenset[int] = frozenset()) -> _Frame:
    """Reserve a slot per binding and per bounded loop.

    By default the slots follow source order. ``compact_layout`` assigns the
    displacements by weighted access density instead -- the blocks whose bytes
    the one-byte displacement saves most, per byte of the 128-byte window it
    reaches, nearest rbp -- so the one-byte form follows the accesses and only
    the blocks that are both large and rarely used keep a four-byte displacement
    (N2.16, which with equal weights is N2.15's smallest-first order). The
    blocks, their sizes and the frame size are the same either way; only their
    offsets differ.

    ``call_free`` lets the homes come from the caller-saved pool instead of the
    callee-saved one, which removes the frame's own push/pop for a function
    that emits no call (N2.12). Every pool is threaded through the same
    analyses, so a body that does not qualify is allocated exactly as before.

    ``bss_arrays`` and ``bounded_shifts`` are the code generator's static
    ``.bss`` array ids and proven-bounded shift expression ids; together they
    let ``_shift_counter_homes`` place one shift-count scalar in RCX when its
    whole live interval is proven RCX-safe (N2.83). Both default to empty, so
    a caller that does not pass them keeps the previous allocation.
    """
    if register_locals and call_free:
        # A call-free function may keep values in caller-saved registers; the
        # same pool feeds every analysis so no register is shared by mistake.
        scalar_pool = whole_pool = tuple(reg for reg in _call_free_homes(statements, params)
                                         if reg not in avoid)
        array_pool = scalar_pool
    else:
        # ``avoid`` keeps a register this program reserved for the process
        # entry (R15 holds the initial stack pointer when <input arg=...> is
        # used) out of every home pool.
        scalar_pool = tuple(reg for reg in (R12, R13, R14, R15, RBX) if reg not in avoid)
        array_pool = tuple(reg for reg in ARRAY_REGISTERS if reg not in avoid)
        whole_pool = tuple(reg for reg in CALLEE_SAVED_HOMES if reg not in avoid)
    # A call-free function may keep a numeric array reference parameter's
    # (ptr, len) pair in spare caller-saved registers for the whole body, so
    # an access no longer reloads both words from its frame slots. The caller
    # ABI's 16-byte view block is unchanged; the prologue loads the pair from
    # it. Scalar-element arrays only: struct-array element paths address a
    # frame block that is not cached here.
    views = None
    if register_locals and call_free:
        array_ref_params = [p for p in params
                            if isinstance(p.type, ArrayType)
                            and p.type.length is None
                            and isinstance(p.type.element, Type)]
        free = [reg for reg in whole_pool if reg not in avoid]
        if array_ref_params and len(free) >= 2 * len(array_ref_params):
            views = {}
            reserved_view: set[int] = set()
            for param in array_ref_params:
                pair = (free.pop(0), free.pop(0))
                views[param.id] = pair
                reserved_view.update(pair)
            scalar_pool = tuple(reg for reg in scalar_pool if reg not in reserved_view)
            array_pool = tuple(reg for reg in array_pool if reg not in reserved_view)
            whole_pool = tuple(reg for reg in whole_pool if reg not in reserved_view)
    registers = (_register_locals(statements, params, scalar_pool)
                 if register_locals else None)
    if register_locals and call_free and registers is not None:
        # A call-free function's scalar parameter may stay in the ABI
        # register it arrives in when that register is one the caller-saved
        # home pool would otherwise accept as a home (N2.50). The prologue
        # then moves nothing and the parameter needs no slot.
        reads = _variable_reads(statements)
        unsafe = set()
        if _may_select_in(statements):
            unsafe.add(R8)
        if _declares_slots(statements):
            unsafe.add(RDI)
        used = set(registers.values())
        first_let = _coalesced_parameter(statements, params, registers)
        for index, param in enumerate(params):
            if not isinstance(param.type, Type):
                continue
            if first_let is not None and first_let[0] == index:
                continue
            arg = ARGUMENT_REGISTERS[index]
            if arg not in CALLER_SAVED_HOMES or arg in unsafe or arg in used:
                continue
            if arg in scalar_pool:
                continue
            if param.id in registers:
                # A parameter that already earned a home in another
                # caller-saved register moves to the ABI register it arrives
                # in: the prologue copy disappears (N2.56 probe).
                if registers[param.id] == arg:
                    continue
                old_reg = registers[param.id]
                registers = dict(registers)
                registers[param.id] = arg
                used.discard(old_reg)
                used.add(arg)
                continue
            if reads.get(param.id, 0) < 1:
                continue
            registers = dict(registers)
            registers[param.id] = arg
            used.add(arg)
    if register_locals:
        extra = _loop_variable_homes(statements, set(registers.values()), scalar_pool,
                                     frozenset(registers))
        if extra:
            registers = dict(registers)
            registers.update(extra)
    coalesced = (_coalesced_parameter(statements, params, registers)
                 if register_locals else None)
    elements = (_array_element_homes(statements, set(registers.values()), array_pool,
                                     static_arrays | readonly_arrays)
                if register_locals else None)
    taken = set(registers.values()) if registers is not None else set()
    for homes in (elements or {}).values():
        taken.update(reg for reg in homes if reg is not None)
    counters = _loop_counter_homes(statements, taken, whole_pool) if register_locals else None
    if register_locals and len(taken) >= len(whole_pool):
        first_loop = next((i for i, n in enumerate(statements)
                           if isinstance(n, (RepeatIR, WhileIR))), None)
        if first_loop is not None:
            def mentions(nodes, binding_id):
                def reads(expr):
                    return (isinstance(expr, VarIR) and expr.binding.id == binding_id
                            or any(reads(c) for c in expr.children()))
                for n in nodes:
                    if isinstance(n, (LetIR, SetIR, SetFieldIR, PrintValueIR, ReturnIR)):
                        if ((n.value is not None and reads(n.value))
                                or (isinstance(n, SetIR) and n.binding.id == binding_id)):
                            return True
                    elif isinstance(n, PrintBytesIR):
                        if reads(n.length):
                            return True
                        if n.offset is not None and reads(n.offset):
                            return True
                    elif isinstance(n, ArrayDeclIR):
                        if n.count is not None and n.count.id == binding_id:
                            return True
                    elif isinstance(n, (StoreIR, ArraySetFieldIR)):
                        if reads(n.index) or reads(n.value):
                            return True
                    elif isinstance(n, (IfIR, RepeatIR, WhileIR)):
                        if isinstance(n, (IfIR, WhileIR)) and reads(n.test):
                            return True
                        if mentions(n.body, binding_id) or (isinstance(n, IfIR)
                                                           and mentions(n.alternative, binding_id)):
                            return True
                    elif isinstance(n, HaltIR):
                        if n.code_expr is not None and reads(n.code_expr):
                            return True
                    elif not isinstance(n, (ArrayDeclIR, StructDeclIR, PrintTextIR,
                                            BreakIR, ContinueIR)):
                        return True
                return False
            for param in params:
                if (param.id in registers
                        and list(registers.values()).count(registers[param.id]) == 1
                        and not mentions(statements[first_loop:], param.id)):
                    taken.remove(registers.pop(param.id))
                    counters = _loop_counter_homes(statements, taken, whole_pool)
                    break
    taken.update((counters or {}).values())
    if register_locals and registers is not None:
        aliases = _loop_index_alias_homes(statements, counters, registers)
        if aliases:
            registers = dict(registers)
            registers.update(aliases)
    constants = (_constant_pool_homes(statements, taken, inline_functions, whole_pool)
                 if register_locals else None)
    if register_locals and registers is not None:
        # Nested <let> scalars take only the pool registers no other home used.
        # Loop-counter registers are checked by interval instead (N2.76), so
        # the repeat-index aliases that mirror them are not permanently busy.
        counter_regs = set((counters or {}).values())
        occupied = {reg for reg in registers.values() if reg not in counter_regs}
        for homes in (elements or {}).values():
            occupied.update(reg for reg in homes if reg is not None)
        occupied.update((constants or {}).values())
        for pair in (views or {}).values():
            occupied.update(pair)
        nested = _nested_let_homes(statements, occupied, scalar_pool, counters)
        if nested:
            registers = dict(registers)
            registers.update(nested)
        # N2.83: one bounded-shift counter scalar may live in RCX when its
        # whole live interval is proven free of every other RCX writer.
        taken_regs = set(registers.values()) | set((counters or {}).values())
        for homes in (elements or {}).values():
            taken_regs.update(reg for reg in homes if reg is not None)
        taken_regs.update((constants or {}).values())
        for pair in (views or {}).values():
            taken_regs.update(pair)
        taken_regs.update(avoid)
        shift_homes = _shift_counter_homes(statements, registers, taken_regs,
                                           bounded_shifts, bss_arrays)
        if shift_homes:
            registers = dict(registers)
            registers.update(shift_homes)
    slots: dict[int, int] = {}
    temps: dict[int, int] = {}
    top = 0
    # Blocks in source order: (bytes, kind, key). ``compact_layout`` collects
    # them and assigns the displacements afterwards, by size class.
    blocks: list[tuple[int, str, object]] = []

    def place(size: int, kind: str, key: object) -> None:
        nonlocal top
        if compact_layout:
            blocks.append((size, kind, key))
            return
        top += size
        if kind == "slot":
            slots[key] = -top
        else:
            temps[key] = -top

    for binding in params:
        if registers is not None and binding.id in registers:
            continue
        if coalesced is not None and params[coalesced[0]].id == binding.id:
            continue
        place(8 * _slot_count(binding.type), "slot", binding.id)

    index_aliases: dict[int, int] = {}

    def walk(nodes) -> None:
        nonlocal top
        for node in nodes:
            if isinstance(node, (LetIR, InputIR, ArrayDeclIR, StructDeclIR)):
                if (isinstance(node, ArrayDeclIR)
                        and (node.binding.id in static_arrays
                             or node.binding.id in readonly_arrays)):
                    continue
                homed = registers is not None and node.binding.id in registers
                if (isinstance(node, ArrayDeclIR) and not homed
                        and isinstance(node.binding.type, ArrayType)
                        and elements is not None):
                    # Every element of this array keeps a register, and
                    # ``_array_element_homes`` accepts an array only when every
                    # access to it is static and literal -- so nothing ever
                    # addresses its block, and reserving it would only keep the
                    # frame alive (N2.12).
                    homes = elements.get(node.binding.id) or ()
                    homed = (len(homes) == node.binding.type.length
                             and all(home is not None for home in homes))
                if not homed:
                    place(8 * _slot_count(node.binding.type), "slot",
                          node.binding.id)
            elif (isinstance(node, RepeatIR) and node.index is not None
                  and not (registers is not None and node.index.id in registers)):
                if (compact_layout and node.first in (None, 0)
                        and (counters is None or id(node) not in counters)
                        and not _repeat_index_written(node.body, node.index.id)):
                    # N2.69: with first 0 the binding equals the visible
                    # counter word, so it takes that temp slot and the
                    # per-iteration copy disappears.
                    index_aliases[node.index.id] = id(node)
                else:
                    place(8, "slot", node.index.id)
            if isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if not (isinstance(node, WhileIR) and node.max_iterations is None):
                    if counters is None or id(node) not in counters:
                        place(8, "temp", id(node))
                walk(node.body)

    walk(statements)
    if blocks and sum(block[0] for block in blocks) > _SHORT_DISPLACEMENT_BYTES:
        # A frame that fits the window already has every block inside it, so the
        # order cannot change a byte: keep source order and skip the walk this
        # pass would need (N2.16).
        blocks = _weighted_block_order(blocks, _frame_access_weights(statements))
    for size, kind, key in blocks:
        # Nearest rbp first for the blocks that save the most: a one-byte
        # displacement reaches 128 bytes below rbp, so the blocks that are
        # reached most often per byte of frame take the disp8 form and the
        # blocks below them keep disp32.
        top += size
        if kind == "slot":
            slots[key] = -top
        else:
            temps[key] = -top
    for binding_id, node_id in index_aliases.items():
        slots[binding_id] = temps[node_id]
    scratch: dict[int, int] = {}
    for call_id, count in _struct_call_sites(statements).items():
        top += 8 * count
        scratch[call_id] = -top
    return_slot = None
    if struct_return:
        top += 8
        return_slot = -top
    return _Frame(slots, temps, top, registers, elements, counters, constants,
                  coalesced, scratch, return_slot, views,
                  frozenset(index_aliases))


# --------------------------------------------------------------------------
# Code generation
# --------------------------------------------------------------------------

def _fully_literal_initialized(statements: tuple) -> set[int]:
    """Array declarations immediately followed by literal stores covering every slot.

    ``<array values=...>`` lowers to a declaration plus one literal-index
    literal-value store per element. When every slot is overwritten right
    after the declaration, in order and with no other statement between, the
    declaration's zero fill is dead and the emitter may skip it.
    """
    found: set[int] = set()

    def walk(nodes) -> None:
        for position, node in enumerate(nodes):
            if isinstance(node, ArrayDeclIR):
                array_type = node.binding.type
                if (isinstance(array_type, ArrayType)
                        and array_type.length is not None):
                    length = array_type.length
                    seen: set[int] = set()
                    after = position + 1
                    while after < len(nodes):
                        store = nodes[after]
                        if not (isinstance(store, StoreIR)
                                and store.array.id == node.binding.id
                                and isinstance(store.index, LiteralIR)
                                and isinstance(store.value, LiteralIR)
                                and 0 <= store.index.value < length):
                            break
                        seen.add(store.index.value)
                        after += 1
                    if len(seen) == length:
                        found.add(node.binding.id)
            if isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk(node.body)

    walk(statements)
    return found


def _literal_array_initializers(
        statements: tuple) -> dict[int, tuple[tuple[int, ...], bytes]]:
    """Fully literal array declarations -> (store node ids, packed slot bytes).

    ``<array values=...>`` lowers to a declaration plus one literal-index
    literal-value store per element. When every slot is written once in order
    and every value is a sign-extended imm32 (or zero), the whole block is one
    data blob copied into the slots with ``MOV esi, blob; LEA rdi, [slot];
    MOV ecx, 8*n; REP MOVSB`` -- four instructions instead of two per element
    (N2.49). The element type must be a plain 32/64-bit integer and the packed
    bytes match the canonical 64-bit slot form the per-element stores write.
    """
    found: dict[int, tuple[tuple[int, ...], bytes]] = {}
    mask64 = (1 << 64) - 1

    def walk(nodes) -> None:
        for position, node in enumerate(nodes):
            if isinstance(node, ArrayDeclIR):
                array_type = node.binding.type
                if (isinstance(array_type, ArrayType)
                        and array_type.length is not None
                        and array_type.length >= 3
                        and isinstance(array_type.element, Type)
                        and array_type.element in (Type.U64, Type.I64,
                                                   Type.U32, Type.I32)):
                    length = array_type.length
                    values: list[int | None] = [None] * length
                    ids: list[int] = []
                    after = position + 1
                    while after < len(nodes):
                        store = nodes[after]
                        if not (isinstance(store, StoreIR)
                                and store.array.id == node.binding.id
                                and isinstance(store.index, LiteralIR)
                                and isinstance(store.value, LiteralIR)
                                and 0 <= store.index.value < length
                                and values[store.index.value] is None):
                            break
                        value = store.value.value
                        if value >= 2 ** 63:
                            value -= 2 ** 64
                        if not -2 ** 31 <= value < 2 ** 31:
                            break
                        if array_type.element in (Type.U32, Type.I32) and value < 0:
                            break
                        values[store.index.value] = value
                        ids.append(id(store))
                        after += 1
                    if all(value is not None for value in values) and len(ids) == length:
                        blob = b"".join(
                            (value & mask64).to_bytes(8, "little") for value in values)
                        found[node.binding.id] = (tuple(ids), blob)
            if isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk(node.body)

    walk(statements)
    return found


def _readonly_literal_arrays(
        statements: tuple,
        inits: dict[int, tuple[tuple[int, ...], bytes]]) -> set[int]:
    """Literal arrays a body only reads, so the .data blob is the array (N2.52).

    A fully literal array is normally copied from its .data blob into the
    frame (N2.49). When nothing in the body stores into it and no other
    statement names the binding -- no call argument, no whole-array copy -- the
    blob itself is the array: the copy disappears and every element load
    addresses the blob. An all-zero blob is not a candidate (it has no copy to
    remove), and any binding whose name appears outside an element load fails
    closed.
    """
    ok = {binding_id for binding_id, (_ids, blob) in inits.items() if any(blob)}
    if not ok:
        return set()
    init_stores = {store_id for ids, _blob in inits.values() for store_id in ids}

    def note_expr(expr: ExprIR | None) -> None:
        if expr is None:
            return
        if isinstance(expr, VarIR) and expr.binding.id in ok:
            ok.discard(expr.binding.id)
        for child in expr.children():
            note_expr(child)

    def walk(nodes) -> None:
        for node in nodes:
            if isinstance(node, ArrayLoadIR):
                note_expr(node.index)
                continue
            if isinstance(node, ArrayDeclIR):
                continue
            if isinstance(node, (StoreIR, ArraySetFieldIR)):
                if isinstance(node, StoreIR) and id(node) in init_stores:
                    continue
                if node.array.id in ok:
                    ok.discard(node.array.id)
                note_expr(node.index)
                note_expr(node.value)
                continue
            if isinstance(node, ArrayFieldIR):
                if node.array.id in ok:
                    ok.discard(node.array.id)
                note_expr(node.index)
                continue
            for name in ("value", "length", "offset", "test", "index", "count", "code_expr"):
                value = getattr(node, name, None)
                if isinstance(value, ExprIR):
                    note_expr(value)
            for name in ("body", "alternative"):
                inner = getattr(node, name, None)
                if inner:
                    walk(inner)

    walk(statements)
    return ok


def _static_array_layout(program: ProgramIR) -> tuple[dict[int, int], int]:
    """Map Linux top-level numeric arrays above MAX_ARRAY_LENGTH to .bss offsets."""
    if program.target is not Target.LINUX:
        return {}, BSS_SIZE
    offsets: dict[int, int] = {}
    cursor = _align(BSS_SIZE, 8)
    for statement in program.entry:
        if not isinstance(statement, ArrayDeclIR):
            continue
        kind = statement.binding.type
        if (isinstance(kind, ArrayType) and isinstance(kind.element, Type)
                and kind.length is not None and kind.length > MAX_ARRAY_LENGTH):
            offsets[statement.binding.id] = cursor
            cursor += 8 * kind.length
    return offsets, cursor


def _small_inline_expression(function) -> ExprIR | None:
    """A tiny, non-faulting expression over scalar parameters and pure locals.

    The body is zero or more scalar ``<let>`` bindings followed by the single
    ``<return>``. A local's value is a pure expression and the binding is read
    exactly once in a later value or the returned expression, so it inlines as
    a substitution with no duplicated work (N2.61). No calls, array reads,
    division or control flow in the callee. Every actual argument is still
    evaluated once in source order. Keep this whitelist narrow: scratch
    parameter registers must survive every permitted expression lowering. The
    function still has a standalone copy whenever a non-inlined call site
    remains (see ``_live_language_functions``).
    """
    if len(function.params) > 4:
        return None
    if any(not isinstance(p.type, Type) for p in function.params):
        return None
    if not function.body or not isinstance(function.body[-1], ReturnIR):
        return None
    returned = function.body[-1].value
    if returned is None:
        return None
    order: list[int] = []
    values: dict[int, ExprIR] = {}
    for node in function.body[:-1]:
        if not isinstance(node, LetIR) or node.value is None:
            return None
        if not isinstance(node.binding.type, Type) or node.binding.id in values:
            return None
        order.append(node.binding.id)
        values[node.binding.id] = node.value

    uses = {binding_id: 0 for binding_id in order}

    def count_uses(expr: ExprIR) -> None:
        if isinstance(expr, VarIR):
            if expr.binding.id in uses:
                uses[expr.binding.id] += 1
            return
        for child in expr.children():
            count_uses(child)

    for expr in values.values():
        count_uses(expr)
    count_uses(returned)
    if any(count != 1 for count in uses.values()):
        return None

    def expand(expr: ExprIR, subst: dict[int, ExprIR]) -> ExprIR:
        if isinstance(expr, VarIR) and expr.binding.id in subst:
            return subst[expr.binding.id]
        if isinstance(expr, BinaryIR):
            return _replace_ir(expr, left=expand(expr.left, subst),
                               right=expand(expr.right, subst))
        if isinstance(expr, ConvertIR):
            return _replace_ir(expr, argument=expand(expr.argument, subst))
        if isinstance(expr, UnaryIR):
            return _replace_ir(expr, operand=expand(expr.operand, subst))
        return expr

    subst: dict[int, ExprIR] = {}
    for binding_id in order:
        subst[binding_id] = expand(values[binding_id], subst)
    value = expand(returned, subst)
    params = {p.id for p in function.params}
    remaining = 12

    def visit(expr: ExprIR) -> bool:
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            return False
        if isinstance(expr, LiteralIR):
            return True
        if isinstance(expr, VarIR):
            return expr.binding.id in params
        if isinstance(expr, (ConvertIR, UnaryIR)):
            return all(visit(child) for child in expr.children())
        if isinstance(expr, BinaryIR) and (expr.op in _BINARY_ALU or expr.op in (
                BinaryOp.MUL, BinaryOp.SHL, BinaryOp.SHR)):
            return all(visit(child) for child in expr.children())
        return False

    return value if visit(value) else None


def _live_language_functions(program, inline_functions: dict) -> frozenset[str]:
    """Language functions a Linux image must still emit after inlining (N2.61).

    A call site is inlined exactly when ``_inline_call_frame`` accepts it: the
    callee is in ``inline_functions``, the arity matches, and every argument
    expression is call-free. Such a callee body holds no call either, so a
    function reachable only through inlined sites has no standalone caller
    left; its copy is unreachable code and is not emitted. Every other call
    target keeps its function, including one that is partly inlined at some
    sites and called normally at another.
    """
    definitions = {function.name: function for function in program.functions}
    pending: list[tuple] = [program.entry]
    needed: set[str] = set()

    def scan_expr(expr) -> None:
        if isinstance(expr, CallIR):
            function = definitions.get(expr.name)
            inlined = (expr.name in inline_functions and function is not None
                       and len(function.params) == len(expr.args)
                       and all(_call_free_expr(argument) for argument in expr.args))
            if not inlined and function is not None and expr.name not in needed:
                needed.add(expr.name)
                pending.append(function.body)
        for child in expr.children():
            scan_expr(child)

    def scan_nodes(nodes) -> None:
        for node in nodes:
            for attr in ("value", "index", "test", "length", "offset", "code_expr"):
                item = getattr(node, attr, None)
                if isinstance(item, ExprIR):
                    scan_expr(item)
            for attr in ("body", "alternative"):
                children = getattr(node, attr, None)
                if children:
                    scan_nodes(children)

    while pending:
        scan_nodes(pending.pop())
    return frozenset(needed)


def _substitute_scalar_constants(expr: ExprIR, facts: dict[int, int]) -> ExprIR:
    """Substitute scalar values in arithmetic; leave access/call IR intact."""
    if isinstance(expr, VarIR) and expr.binding.id in facts:
        return LiteralIR(expr.type, expr.pos, facts[expr.binding.id])
    if isinstance(expr, BinaryIR):
        return _replace_ir(expr, left=_substitute_scalar_constants(expr.left, facts),
                           right=_substitute_scalar_constants(expr.right, facts))
    if isinstance(expr, ConvertIR):
        return _replace_ir(expr, argument=_substitute_scalar_constants(expr.argument, facts))
    if isinstance(expr, UnaryIR):
        return _replace_ir(expr, operand=_substitute_scalar_constants(expr.operand, facts))
    return expr


def _substitute_arithmetic_constants(expr: ExprIR, facts: dict[int, int]) -> ExprIR:
    """Substitute facts only inside an arithmetic operand (N2.57).

    A bare variable compared against another value is already cheap in its
    register home, so only nested arithmetic (where a constant can fold to an
    immediate operand) is rewritten.
    """
    if isinstance(expr, (BinaryIR, UnaryIR, ConvertIR)):
        return _substitute_scalar_constants(expr, facts)
    return expr


def _substitute_test_operand(expr: ExprIR, facts: dict[int, int]) -> ExprIR:
    """Substitute facts in a test operand, including a bare constant (N2.58).

    A loop-invariant scalar constant compared directly (``v < limit``) is the
    bound of most bounded loops; folding it makes the compare an immediate
    and, when nothing else reads the binding, drops its store entirely. Only
    values that encode as a sign-extended imm32 qualify so the compare stays
    one CMP. Arithmetic operands keep the N2.57 arithmetic substitution.
    """
    if isinstance(expr, VarIR) and expr.binding.id in facts:
        value = facts[expr.binding.id]
        signed = value - 2 ** 64 if value >= 2 ** 63 else value
        if -2 ** 31 <= signed < 2 ** 31:
            return LiteralIR(expr.type, expr.pos, value)
    return _substitute_arithmetic_constants(expr, facts)


def _rewrite_test_constants(expr: ExprIR, facts: dict[int, int]) -> ExprIR:
    """Fold constants into loop-if and while test arithmetic, never masked tests.

    The masked-equality lowering wants its operand in a register home so the
    mask becomes a single ``TEST reg, imm``; rewriting ``(v & mask) == c`` there
    would lose that shape. Everything else keeps its existing condition
    lowering, with nested arithmetic and a bare constant operand substituted
    (N2.57, N2.58).
    """
    if isinstance(expr, CompareIR):
        if (expr.op in (CompareOp.EQ, CompareOp.NE)
                and isinstance(expr.right, LiteralIR)
                and isinstance(expr.left, BinaryIR)
                and expr.left.op is BinaryOp.AND):
            return expr
        return _replace_ir(expr,
                           left=_substitute_test_operand(expr.left, facts),
                           right=_substitute_test_operand(expr.right, facts))
    if isinstance(expr, NotIR):
        return _replace_ir(expr, operand=_rewrite_test_constants(expr.operand, facts))
    if isinstance(expr, BoolOpIR):
        return _replace_ir(expr, operands=tuple(_rewrite_test_constants(operand, facts)
                                                for operand in expr.operands))
    return expr


def _propagate_loop_constants(statements: tuple) -> tuple:
    """Propagate known scalar constants into arithmetic inside bounded loops.

    Track constants on straight-line entry paths, intersect facts at branch
    joins, and kill every binding written anywhere in a loop (including its
    index). Only those surviving facts are substituted within the loop.
    Never rewrite array indices, call arguments, or the checked IR budget.
    """
    def writes(nodes) -> set[int] | None:
        result = set()
        for n in nodes:
            if isinstance(n, (LetIR, SetIR)):
                result.add(n.binding.id)
            elif isinstance(n, ArrayDeclIR):
                if n.count is not None:
                    result.add(n.count.id)
            elif isinstance(n, (IfIR, RepeatIR, WhileIR)):
                if isinstance(n, RepeatIR) and n.index is not None:
                    result.add(n.index.id)
                children = writes(n.body)
                if children is None:
                    return None
                result.update(children)
                if isinstance(n, IfIR):
                    alternative = writes(n.alternative)
                    if alternative is None:
                        return None
                    result.update(alternative)
            elif not isinstance(n, (PrintValueIR, PrintTextIR,
                                     StructDeclIR, StoreIR, ArraySetFieldIR,
                                     SetFieldIR, ReturnIR, HaltIR, BreakIR, ContinueIR)):
                return None
        return result

    def arithmetic(expr, facts):
        if isinstance(expr, (BinaryIR, UnaryIR, ConvertIR)):
            return _substitute_scalar_constants(expr, facts)
        return expr

    def rewrite_loop(nodes, facts):
        out = []
        for n in nodes:
            if isinstance(n, (LetIR, SetIR, PrintValueIR, ReturnIR, SetFieldIR,
                              StoreIR, ArraySetFieldIR)):
                if n.value is not None:
                    n = _replace_ir(n, value=arithmetic(n.value, facts))
            elif isinstance(n, IfIR):
                n = _replace_ir(n, test=_rewrite_test_constants(n.test, facts),
                                body=rewrite_loop(n.body, facts),
                                alternative=rewrite_loop(n.alternative, facts))
            elif isinstance(n, WhileIR):
                # N2.58: the while guard itself folds its loop-invariant
                # constants too (its own writes are already filtered out of
                # ``facts`` by ``scan``).
                n = _replace_ir(n, test=_rewrite_test_constants(n.test, facts),
                                body=rewrite_loop(n.body, facts))
            elif isinstance(n, RepeatIR):
                n = _replace_ir(n, body=rewrite_loop(n.body, facts))
            out.append(n)
        return tuple(out)

    def scan(nodes, facts):
        facts = dict(facts)
        out = []
        for n in nodes:
            if isinstance(n, (LetIR, SetIR)):
                value = _constant_value(_substitute_scalar_constants(n.value, facts))
                key = n.binding.id
                if value is None or not isinstance(n.binding.type, Type):
                    facts.pop(key, None)
                else:
                    facts[key] = value
            elif isinstance(n, IfIR):
                body, left = scan(n.body, facts)
                alternative, right = scan(n.alternative, facts)
                facts = {k: v for k, v in left.items() if right.get(k) == v}
                n = _replace_ir(n, body=body, alternative=alternative)
            elif isinstance(n, (RepeatIR, WhileIR)):
                changed = writes((n,))
                facts = {} if changed is None else {k: v for k, v in facts.items() if k not in changed}
                if facts:
                    if isinstance(n, WhileIR):
                        # N2.58: the top-level while guard folds its
                        # loop-invariant constants as well.
                        n = _replace_ir(n, test=_rewrite_test_constants(n.test, facts),
                                        body=rewrite_loop(n.body, facts))
                    else:
                        n = _replace_ir(n, body=rewrite_loop(n.body, facts))
            elif isinstance(n, ArrayDeclIR):
                if n.count is not None:
                    facts.pop(n.count.id, None)
            elif not isinstance(n, (PrintValueIR, PrintTextIR,
                                     StructDeclIR, StoreIR, ArraySetFieldIR, SetFieldIR)):
                facts.clear()
            out.append(n)
        return tuple(out), facts

    return scan(statements, {})[0]


@dataclass(frozen=True)
class _Sse2BytesSum:
    """One counted bytes-sum loop the N2.60 pass can vectorize with SSE2.

    ``start`` is the compile-time value of the loop index at entry and
    ``count`` is the number of iterations (``>= 16``). ``buffer`` is a local
    fixed-length ``<bytes>`` declaration whose element access is already
    bounds-proven, so every 16-byte block the vector loop reads lies inside
    the buffer.
    """

    source: str            # "while" or "for"
    index_binding: object
    acc_binding: object
    buffer: object
    start: int
    count: int


def _redundant_loop_counters(statements: tuple, unguarded: frozenset[int] = frozenset()
                             ) -> tuple[frozenset[int], frozenset[int], dict[int, int],
                                        dict[int, _Sse2BytesSum]]:
    """Loop ids whose ``max=`` iteration counter can never stop the loop.

    A ``<while test="v < B" max=M>`` loop whose test compares one unsigned
    scalar ``v`` against a compile-time constant ``B``, whose entry value
    ``v = start`` is a compile-time constant on every path into the loop,
    and whose body assigns ``v`` exactly once -- as an unconditional
    ``v = v + 1`` directly in the body -- runs at most
    ``max(0, B - start)`` iterations. Every iteration that reaches the
    advance either continues (which jumps to the advance) or falls through
    it; ``break``, ``return`` and ``halt`` leave the loop. So when
    ``max(0, B - start) <= M`` the counter check can never fire before the
    loop test fails, and the loop is emitted without it (Linux only).

    Returns ``(proven, entered, unrolled, simd)``. ``entered`` is the subset
    whose entry value is strictly below the bound (N2.58), so the first
    evaluation of the test is known true and the loop can be rotated to test
    at the bottom. ``unrolled`` maps a loop to a repeat factor (N2.59) for
    the provably-entered loops with a tiny, branch-free body whose trip count
    is exactly divisible by that factor. ``simd`` maps a counted loop (a
    ``<while>`` or an indexed ``<for>``) that accumulates ``acc = acc +
    buf[k]`` over a bounds-proven local ``<bytes>`` buffer, with nothing else
    in the body, to its N2.60 SSE2 reduction plan.
    """
    proven: set[int] = set()
    entered: set[int] = set()
    unrolled: dict[int, int] = {}
    simd: dict[int, _Sse2BytesSum] = {}
    # Estimated IR nodes a loop body may have and still be duplicated. Bounds
    # the code-size cost of unrolling a hot loop.
    UNROLL_MAX_COST = 12

    def writes_scalar(nodes, binding_id: int) -> int:
        """Count writes to one scalar binding anywhere in ``nodes``.

        An unknown statement kind counts as a write (fail closed)."""
        total = 0
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                if node.binding.id == binding_id:
                    total += 1
            elif isinstance(node, InputIR):
                if node.binding.id == binding_id or (node.ok is not None and node.ok.id == binding_id):
                    total += 1
            elif isinstance(node, ReadIR):
                if (node.count.id == binding_id
                        or (node.eof is not None and node.eof.id == binding_id)
                        or (node.truncated is not None
                            and node.truncated.id == binding_id)):
                    total += 1
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None and node.count.id == binding_id:
                    total += 1
            elif isinstance(node, IfIR):
                total += writes_scalar(node.body, binding_id)
                total += writes_scalar(node.alternative, binding_id)
            elif isinstance(node, RepeatIR):
                if node.index is not None and node.index.id == binding_id:
                    total += 1
                total += writes_scalar(node.body, binding_id)
            elif isinstance(node, WhileIR):
                total += writes_scalar(node.body, binding_id)
            elif isinstance(node, (PrintTextIR, PrintValueIR, PrintBytesIR,
                                   StructDeclIR, SetFieldIR, ArraySetFieldIR,
                                   StoreIR, BreakIR, ContinueIR, ReturnIR,
                                   CallStmtIR, HaltIR)):
                pass
            else:  # pragma: no cover - a future statement kind fails closed
                return 1 << 30
        return total

    def written_bindings(nodes) -> set[int]:
        result: set[int] = set()
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                result.add(node.binding.id)
            elif isinstance(node, InputIR):
                result.add(node.binding.id)
                if node.ok is not None:
                    result.add(node.ok.id)
            elif isinstance(node, ReadIR):
                result.add(node.count.id)
                if node.eof is not None:
                    result.add(node.eof.id)
                if node.truncated is not None:
                    result.add(node.truncated.id)
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    result.add(node.count.id)
            elif isinstance(node, IfIR):
                result |= written_bindings(node.body) | written_bindings(node.alternative)
            elif isinstance(node, RepeatIR):
                if node.index is not None:
                    result.add(node.index.id)
                result |= written_bindings(node.body)
            elif isinstance(node, WhileIR):
                result |= written_bindings(node.body)
            elif isinstance(node, (PrintTextIR, PrintValueIR, PrintBytesIR,
                                   StructDeclIR, SetFieldIR, ArraySetFieldIR,
                                   StoreIR, BreakIR, ContinueIR, ReturnIR,
                                   CallStmtIR, HaltIR)):
                pass
            else:  # pragma: no cover - a future statement kind fails closed
                return None
        return result

    def _expr_var_bindings(expr: ExprIR):
        if isinstance(expr, VarIR):
            yield expr
        for child in expr.children():
            yield from _expr_var_bindings(child)

    def has_continue(nodes) -> bool:
        for node in nodes:
            if isinstance(node, ContinueIR):
                return True
            if isinstance(node, IfIR):
                if has_continue(node.body) or has_continue(node.alternative):
                    return True
            elif isinstance(node, (RepeatIR, WhileIR)):
                if has_continue(node.body):
                    return True
        return False

    def unroll_factor(node: WhileIR, trip: int) -> int:
        """Duplicate a tiny, branch-free counted loop body (N2.59).

        With the increment still inside every copy, one back edge and one
        compare serve each group of copies, so the hot loop issues fewer
        instructions per element and fewer taken branches. Only plain
        let/set/store statements qualify (no calls, branches, nested loops or
        control transfer), the body's estimated IR size is capped, and the
        trip count must be an exact multiple so no copy ever crosses the
        bound.
        """
        def expr_cost(expr) -> int:
            return 1 + sum(expr_cost(child) for child in expr.children())

        cost = 0
        for statement in node.body:
            if isinstance(statement, (LetIR, SetIR)):
                cost += 1 + expr_cost(statement.value)
            elif isinstance(statement, StoreIR):
                cost += 1 + expr_cost(statement.index) + expr_cost(statement.value)
            else:
                return 1
            if cost > UNROLL_MAX_COST:
                return 1
        for factor in (4, 2):
            if trip >= 4 * factor and trip % factor == 0:
                return factor
        return 1

    def bytes_sum_plan(statement: SetIR, index_binding, start: int, count: int,
                       source: str) -> _Sse2BytesSum | None:
        """Plan an N2.60 SSE2 reduction for one counted bytes-sum loop body.

        ``statement`` must be ``acc = acc + buf[index]`` (operands in either
        order), where ``acc`` is a distinct 64-bit integer binding, ``buf`` is
        a local fixed-length ``<bytes>`` buffer whose load was already proven
        in bounds (``unguarded``), and the loop body has no other statement
        that could store, alias or observe memory. The vector sum is exact
        integer arithmetic of at most ``255 * count``; adding it to the
        accumulator is bit-identical to the per-byte 64-bit wrapping adds.
        """
        if count < 16 or start < 0 or index_binding.type is not Type.U64:
            return None
        acc = statement.binding
        if acc.id == index_binding.id:
            return None
        acc_type = acc.type
        if (not isinstance(acc_type, Type) or not acc_type.integer
                or acc_type.width != 64):
            return None
        value = statement.value
        if (not isinstance(value, BinaryIR) or value.op is not BinaryOp.ADD
                or value.type != acc_type or value.fault is not FaultRule.NONE
                or value.overflow not in (OverflowRule.NONE,
                                          OverflowRule.UNSIGNED_WRAP,
                                          OverflowRule.SIGNED_TWOS_COMPLEMENT)):
            return None
        left, right = value.left, value.right
        if isinstance(left, VarIR) and left.binding.id == acc.id and left.type == acc_type:
            load = right
        elif (isinstance(right, VarIR) and right.binding.id == acc.id
              and right.type == acc_type):
            load = left
        else:
            return None
        if isinstance(load, ConvertIR):
            # ``s + i64(buf[k])`` (or an explicit identity u64 cast): a bytes
            # element is 0..255, so reinterpreting or extending it to the
            # 64-bit accumulator type gives the same positive byte value.
            inner = load.argument
            if (not isinstance(inner, ArrayLoadIR) or inner.type is not Type.U64
                    or load.type != acc_type
                    or load.rule not in (ConversionRule.IDENTITY,
                                          ConversionRule.BIT_REINTERPRET,
                                          ConversionRule.ZERO_EXTEND,
                                          ConversionRule.SIGN_EXTEND)):
                return None
            load = inner
        elif load.type != acc_type:
            return None
        if not isinstance(load, ArrayLoadIR) or load.type is not Type.U64:
            return None
        if load.bounds is not BoundsRule.RUNTIME_CHECKED or id(load) not in unguarded:
            return None
        if not (isinstance(load.index, VarIR)
                and load.index.binding.id == index_binding.id
                and load.index.type == index_binding.type):
            return None
        buffer = load.array
        if not isinstance(buffer.type, BytesType) or buffer.type.length is None:
            return None
        if start + count > buffer.type.length:
            return None
        return _Sse2BytesSum(source, index_binding, acc, buffer, start, count)

    def for_bytes_sum_plan(node: RepeatIR) -> _Sse2BytesSum | None:
        """SSE2 plan for an indexed ``<for>`` whose whole body is one byte sum."""
        if node.count < 16 or node.index is None or node.source_form != "for":
            return None
        if node.index.type is not Type.U64 or len(node.body) != 1:
            return None
        first = node.first if node.first is not None else 0
        if first < 0:
            return None
        statement = node.body[0]
        if not isinstance(statement, SetIR) or statement.binding.id == node.index.id:
            return None
        return bytes_sum_plan(statement, node.index, first, node.count, "for")

    def consider(node: WhileIR, facts: dict[int, int]) -> None:
        test = node.test
        if not isinstance(test, CompareIR) or test.op is not CompareOp.LT:
            return
        if not isinstance(test.left, VarIR):
            return
        binding = test.left.binding
        kind = binding.type
        if (not isinstance(kind, Type) or not kind.integer or kind.signed
                or test.left.type != kind or test.operand_type != kind):
            return
        bound = _constant_value(_substitute_scalar_constants(test.right, facts))
        start = facts.get(binding.id)
        if bound is None or start is None:
            return
        if not 0 <= start <= bound <= (1 << kind.width) - 1:
            return
        bounded = node.max_iterations is not None
        if bounded and bound - start > node.max_iterations:
            return
        # The bound must stay constant for the whole loop: no binding the
        # right-hand side reads may be written anywhere in the body.
        written = written_bindings(node.body)
        if written is None or any(read.binding.id in written
                                  for read in _expr_var_bindings(test.right)):
            return
        # A continue jumps to the advance before the body's own increment
        # runs, so that iteration would not increment v (fail closed).
        if has_continue(node.body):
            return
        if writes_scalar(node.body, binding.id) != 1:
            return
        assignments = [s for s in node.body
                       if isinstance(s, SetIR) and s.binding.id == binding.id]
        if len(assignments) != 1:
            return
        increment = assignments[0]
        value = increment.value
        if not isinstance(value, BinaryIR) or value.op is not BinaryOp.ADD:
            return
        if value.type != kind or value.overflow not in (OverflowRule.NONE,
                                                         OverflowRule.UNSIGNED_WRAP):
            return
        left, right = value.left, value.right
        if (isinstance(left, VarIR) and left.binding.id == binding.id
                and left.type == kind and isinstance(right, LiteralIR)
                and right.type == kind and right.value == 1):
            pass
        elif (isinstance(right, VarIR) and right.binding.id == binding.id
                and right.type == kind and isinstance(left, LiteralIR)
                and left.type == kind and left.value == 1):
            pass
        else:
            return
        if bounded:
            proven.add(id(node))
            if start < bound:
                entered.add(id(node))
        if start < bound:
            # N2.60: the canonical ``acc += buf[idx]; idx += 1`` body, in that
            # order, with a bounds-proven bytes load and nothing else, becomes
            # an SSE2 16-byte reduction plus a scalar tail. Unrolling and
            # rotation of the scalar loop are superseded for these loops.
            if (len(node.body) == 2 and node.body[1] is increment
                    and isinstance(node.body[0], SetIR)
                    and node.body[0].binding.id != binding.id):
                plan = bytes_sum_plan(node.body[0], binding, start,
                                      bound - start, "while")
                if plan is not None:
                    simd[id(node)] = plan
                    return
            if bounded:
                factor = unroll_factor(node, bound - start)
                if factor > 1:
                    unrolled[id(node)] = factor

    def scan(nodes, facts: dict[int, int]) -> dict[int, int]:
        facts = dict(facts)
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                value = _constant_value(_substitute_scalar_constants(node.value, facts))
                key = node.binding.id
                if (value is None or not isinstance(node.binding.type, Type)
                        or not node.binding.type.integer):
                    facts.pop(key, None)
                else:
                    facts[key] = value
            elif isinstance(node, IfIR):
                left = scan(node.body, facts)
                right = scan(node.alternative, facts)
                facts = {k: v for k, v in left.items() if right.get(k) == v}
            elif isinstance(node, WhileIR):
                consider(node, facts)
                changed = written_bindings((node,))
                facts = ({} if changed is None else
                         {k: v for k, v in facts.items() if k not in changed})
            elif isinstance(node, RepeatIR):
                # N2.59: scan the repeat body once so loops nested inside a
                # positive repeat are classified too. On the second and later
                # iterations a binding written by the body no longer holds the
                # value it had before the repeat, so its pre-repeat fact is
                # dropped for every multi-iteration repeat (a constant let at
                # the head of the body is still seen by the in-body scan).
                if node.count <= 0:
                    continue
                # N2.60: an indexed <for> whose whole body sums bytes into a
                # 64-bit accumulator is vectorized with SSE2.
                plan = for_bytes_sum_plan(node)
                if plan is not None:
                    simd[id(node)] = plan
                if node.index is not None:
                    facts.pop(node.index.id, None)
                changed = written_bindings(node.body)
                if node.count > 1:
                    facts = ({} if changed is None else
                             {k: v for k, v in facts.items() if k not in changed})
                facts = scan(node.body, facts)
                if node.count > 1:
                    facts = ({} if changed is None else
                             {k: v for k, v in facts.items() if k not in changed})
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    facts.pop(node.count.id, None)
            elif isinstance(node, (PrintTextIR, PrintValueIR, PrintBytesIR,
                                   StructDeclIR, SetFieldIR, ArraySetFieldIR,
                                   StoreIR, CallStmtIR)):
                pass
            else:
                facts.clear()
        return facts

    scan(statements, {})
    return frozenset(proven), frozenset(entered), unrolled, simd


def _discardable_scalar_value(expr: ExprIR) -> bool:
    """Whitelist pure, non-faulting expressions; never discard a call or load."""
    if isinstance(expr, LiteralIR):
        return True
    if isinstance(expr, VarIR):
        return isinstance(expr.binding.type, Type)
    if isinstance(expr, ConvertIR):
        return _discardable_scalar_value(expr.argument)
    if isinstance(expr, UnaryIR) and expr.op in (UnaryOp.NEG, UnaryOp.POS, UnaryOp.INVERT):
        return _discardable_scalar_value(expr.operand)
    if isinstance(expr, BinaryIR) and expr.op in (
            BinaryOp.ADD, BinaryOp.SUB, BinaryOp.MUL, BinaryOp.AND,
            BinaryOp.OR, BinaryOp.XOR, BinaryOp.SHL, BinaryOp.SHR):
        return all(_discardable_scalar_value(c) for c in expr.children())
    return False


def _hoist_invariant_prefix(statements: tuple) -> tuple:
    """Move pure invariant prefix declarations out of positive fixed repeats.

    The checked source has lexical binding IDs and no scalar aliases.
    Only an unconditional leading declaration with one definition in the
    loop may move. Every dependency must be unmodified throughout the loop
    or be an earlier hoisted declaration. No calls, loads, division, while
    guards, or zero/one-count repeats are moved. The public IR is unchanged.
    """
    def writes(nodes, counts):
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                key = node.binding.id
                counts[key] = counts.get(key, 0) + 1
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    key = node.count.id
                    counts[key] = counts.get(key, 0) + 1
            elif isinstance(node, (IfIR, RepeatIR, WhileIR)):
                if isinstance(node, RepeatIR) and node.index is not None:
                    key = node.index.id
                    counts[key] = counts.get(key, 0) + 1
                if not writes(node.body, counts):
                    return False
                if isinstance(node, IfIR) and not writes(node.alternative, counts):
                    return False
            elif not isinstance(node, (StructDeclIR, StoreIR,
                                      ArraySetFieldIR, SetFieldIR, PrintValueIR,
                                      PrintTextIR, ReturnIR, HaltIR, BreakIR, ContinueIR)):
                return False
        return True

    def reads(expr):
        if isinstance(expr, VarIR):
            return {expr.binding.id}
        result = set()
        for child in expr.children():
            result.update(reads(child))
        return result

    out = []
    for node in statements:
        if isinstance(node, RepeatIR):
            counts = {}
            prefix = 0
            moved = set()
            if 2 <= node.count <= 64 and writes((node,), counts):
                for candidate in node.body:
                    if not (isinstance(candidate, LetIR)
                            and isinstance(candidate.binding.type, Type)
                            and isinstance(candidate.value, (BinaryIR, UnaryIR, ConvertIR))
                            and _discardable_scalar_value(candidate.value)
                            and _constant_value(candidate.value) is None
                            and counts.get(candidate.binding.id) == 1
                            and not (reads(candidate.value) & (counts.keys() - moved))):
                        break
                    out.append(_replace_ir(candidate, weight=node.weight))
                    moved.add(candidate.binding.id)
                    prefix += 1
            node = _replace_ir(node, body=_hoist_invariant_prefix(node.body[prefix:]))
        elif isinstance(node, IfIR):
            node = _replace_ir(node, body=_hoist_invariant_prefix(node.body),
                               alternative=_hoist_invariant_prefix(node.alternative))
        elif isinstance(node, WhileIR):
            node = _replace_ir(node, body=_hoist_invariant_prefix(node.body))
        out.append(node)
    return tuple(out)


def _reuse_scalar_expressions(statements: tuple) -> tuple:
    """Local CSE using already-computed scalar bindings, never new temporaries.

    Match typed pure expressions without source positions. Invalidate on
    writes to a dependency or its result holder; start afresh in every
    branch and loop region. No alias, call, memory or fault reasoning.
    """
    available = {}

    def key(expr):
        if isinstance(expr, LiteralIR):
            return ("literal", expr.type, expr.value), frozenset()
        if isinstance(expr, VarIR) and isinstance(expr.binding.type, Type):
            return ("var", expr.type, expr.binding.id), frozenset({expr.binding.id})
        if isinstance(expr, BinaryIR) and expr.op in (
                BinaryOp.ADD, BinaryOp.SUB, BinaryOp.MUL, BinaryOp.AND,
                BinaryOp.OR, BinaryOp.XOR, BinaryOp.SHL, BinaryOp.SHR):
            left, right = key(expr.left), key(expr.right)
            if left is not None and right is not None:
                return (("binary", expr.type, expr.op, expr.overflow, expr.fault,
                         expr.shift, left[0], right[0]), left[1] | right[1])
        elif isinstance(expr, UnaryIR) and expr.op in (UnaryOp.NEG, UnaryOp.POS, UnaryOp.INVERT):
            operand = key(expr.operand)
            if operand is not None:
                return ("unary", expr.type, expr.op, expr.overflow, operand[0]), operand[1]
        elif isinstance(expr, ConvertIR):
            argument = key(expr.argument)
            if argument is not None:
                return ("convert", expr.type, expr.source_type, expr.rule, argument[0]), argument[1]
        return None

    def reusable(expr):
        if not isinstance(expr, (BinaryIR, UnaryIR, ConvertIR)):
            return None
        result = key(expr)
        if result is None or not result[1]:
            return None
        return result

    def rewrite(expr):
        item = reusable(expr)
        if item is None:
            return expr
        found = available.get(item[0])
        if found is not None:
            return VarIR(expr.type, expr.pos, found[0])
        if isinstance(expr, BinaryIR):
            return _replace_ir(expr, left=rewrite(expr.left), right=rewrite(expr.right))
        if isinstance(expr, UnaryIR):
            return _replace_ir(expr, operand=rewrite(expr.operand))
        return _replace_ir(expr, argument=rewrite(expr.argument))

    out = []
    for node in statements:
        if isinstance(node, (LetIR, SetIR)):
            item = reusable(node.value)
            node = _replace_ir(node, value=rewrite(node.value))
            target = node.binding.id
            available = {k: v for k, v in available.items()
                         if target != v[0].id and target not in v[1]}
            if (item is not None and target not in item[1]
                    and node.binding.type == node.value.type):
                available[item[0]] = (node.binding, item[1])
        elif isinstance(node, (PrintValueIR, ReturnIR, SetFieldIR, StoreIR, ArraySetFieldIR)):
            if node.value is not None:
                node = _replace_ir(node, value=rewrite(node.value))
            if isinstance(node, ReturnIR):
                available.clear()
        elif isinstance(node, IfIR):
            node = _replace_ir(node, body=_reuse_scalar_expressions(node.body),
                               alternative=_reuse_scalar_expressions(node.alternative))
            available.clear()
        elif isinstance(node, (RepeatIR, WhileIR)):
            node = _replace_ir(node, body=_reuse_scalar_expressions(node.body))
            available.clear()
        else:
            # Unknown/effectful statements and explicit transfers are barriers.
            available.clear()
        out.append(node)
    return tuple(out)


def _prune_constant_branches(statements: tuple) -> tuple:
    """Remove only if/else tests proved constant in source evaluation order.

    Track scalar constant assignments within a straight-line region. Do
    not carry facts across joins or into/out of loops. An unknown or
    faulting evaluated operand prevents folding even if a later boolean
    operand would decide the result. The original checked budget remains.
    """
    def condition(expr, facts):
        if isinstance(expr, CompareIR):
            left = _constant_value(_substitute_scalar_constants(expr.left, facts))
            right = _constant_value(_substitute_scalar_constants(expr.right, facts))
            if left is None or right is None:
                return None
            return {CompareOp.EQ: left == right, CompareOp.NE: left != right,
                    CompareOp.LT: left < right, CompareOp.LE: left <= right,
                    CompareOp.GT: left > right, CompareOp.GE: left >= right}[expr.op]
        if isinstance(expr, NotIR):
            value = condition(expr.operand, facts)
            return None if value is None else not value
        if isinstance(expr, BoolOpIR):
            is_and = expr.op.value == "and"
            for operand in expr.operands:
                value = condition(operand, facts)
                if value is None:
                    return None
                if value != is_and:
                    return value
            return is_and
        return None

    removed_test_reads = set()

    def reads(expr):
        if isinstance(expr, VarIR):
            return {expr.binding.id}
        if isinstance(expr, (LiteralIR, FieldIR)):
            return set()
        if isinstance(expr, (ConvertIR, UnaryIR, BinaryIR, CompareIR, BoolOpIR,
                             NotIR, CallIR, ArrayLoadIR, ArrayFieldIR)):
            return set().union(*(reads(child) for child in expr.children()))
        return set(removed_test_reads)

    def scan(nodes):
        facts = {}
        out = []
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                value = _constant_value(_substitute_scalar_constants(node.value, facts))
                if value is None or not isinstance(node.binding.type, Type):
                    facts.pop(node.binding.id, None)
                else:
                    facts[node.binding.id] = value
            elif isinstance(node, IfIR):
                value = condition(node.test, facts)
                if value is not None:
                    removed_test_reads.update(reads(node.test))
                    # Binding identities survive flattening the selected arm.
                    out.extend(scan(node.body if value else node.alternative))
                    facts.clear()
                    continue
                node = _replace_ir(node, body=scan(node.body),
                                   alternative=scan(node.alternative))
                facts.clear()
            elif isinstance(node, (RepeatIR, WhileIR)):
                node = _replace_ir(node, body=scan(node.body))
                facts.clear()
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    facts.pop(node.count.id, None)
            elif not isinstance(node, (PrintValueIR, PrintTextIR, StructDeclIR,
                                       StoreIR, SetFieldIR, ArraySetFieldIR)):
                facts.clear()
            out.append(node)
        return tuple(out)

    result = scan(statements)
    if not removed_test_reads:
        return result

    # Clean up a pure initializer used solely by an eliminated test.
    # Any remaining read OR assignment anywhere in this function protects
    # its declaration, including use in a sibling block or loop guard.
    used = set()

    def collect(nodes):
        for node in nodes:
            if isinstance(node, (LetIR, SetIR, ReturnIR, PrintValueIR, SetFieldIR)):
                if node.value is not None:
                    used.update(reads(node.value))
                if isinstance(node, SetIR):
                    used.add(node.binding.id)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                used.update(reads(node.index))
                used.update(reads(node.value))
            elif isinstance(node, (IfIR, RepeatIR, WhileIR)):
                if isinstance(node, (IfIR, WhileIR)):
                    used.update(reads(node.test))
                collect(node.body)
                if isinstance(node, IfIR):
                    collect(node.alternative)
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    used.add(node.count.id)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    used.update(reads(node.code_expr))
            elif not isinstance(node, (StructDeclIR, PrintTextIR,
                                       BreakIR, ContinueIR)):
                used.update(removed_test_reads)

    collect(result)
    unused = removed_test_reads - used

    def cleanup(nodes):
        out = []
        for node in nodes:
            if (isinstance(node, LetIR) and node.binding.id in unused
                    and _discardable_scalar_value(node.value)):
                continue
            if isinstance(node, IfIR):
                node = _replace_ir(node, body=cleanup(node.body),
                                   alternative=cleanup(node.alternative))
            elif isinstance(node, (RepeatIR, WhileIR)):
                node = _replace_ir(node, body=cleanup(node.body))
            out.append(node)
        return tuple(out)

    return cleanup(result)


def _select_overwritten_binding(node: IfIR):
    """The binding both arms unconditionally set, with the value reads.

    Only the shape the select lowering handles: each arm is exactly one
    ``<set>`` to the same scalar binding, and the two value expressions are
    pure (no call, no array store). Returns ``(binding_id, reads)`` where
    ``reads`` is the union of the bindings both arm values read, or None.
    """
    if len(node.body) != 1 or len(node.alternative) != 1:
        return None
    left, right = node.body[0], node.alternative[0]
    if not (isinstance(left, SetIR) and isinstance(right, SetIR)
            and left.binding.id == right.binding.id):
        return None
    found: set[int] = set()

    def walk(expr: ExprIR) -> bool:
        if isinstance(expr, VarIR):
            found.add(expr.binding.id)
            return True
        if isinstance(expr, LiteralIR):
            return True
        if isinstance(expr, (ConvertIR, UnaryIR, BinaryIR, CompareIR, BoolOpIR, NotIR)):
            return all(walk(child) for child in expr.children())
        return False

    if not (walk(left.value) and walk(right.value)):
        return None
    return left.binding.id, found


def _dead_scalar_stores(statements: tuple) -> set[int]:
    """Find dead pure scalar writes in straight-line regions.

    Every branch/loop boundary conservatively makes all scalar bindings
    live. Nested regions use the same rule; no loop-carried value or
    branch join is inferred dead. Only a function/process exit has an
    empty live-out set. Frame allocation and the checked IR are unchanged.
    """
    universe: set[int] = set()
    dead: set[int] = set()

    def collect(nodes) -> None:
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                universe.add(node.binding.id)
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    universe.add(node.count.id)
            elif isinstance(node, IfIR):
                collect(node.body)
                collect(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                collect(node.body)

    def reads(expr: ExprIR) -> set[int]:
        if isinstance(expr, VarIR):
            return {expr.binding.id}
        if isinstance(expr, (LiteralIR, FieldIR)):
            return set()
        if isinstance(expr, (ConvertIR, UnaryIR, BinaryIR, CompareIR, BoolOpIR,
                             NotIR, CallIR, ArrayLoadIR, ArrayFieldIR)):
            result: set[int] = set()
            for child in expr.children():
                result.update(reads(child))
            return result
        # Future expression kinds may read an otherwise dead binding.
        return set(universe)

    read_anywhere: set[int] = set()

    def note_reads(nodes) -> None:
        for node in nodes:
            for attr in ("value", "index", "test", "length", "offset", "count", "arg",
                         "buffer", "code_expr"):
                item = getattr(node, attr, None)
                if isinstance(item, ExprIR):
                    read_anywhere.update(reads(item))
            # <read want="limit"/> reads a bound variable through a Binding,
            # not an ExprIR, so its earlier store must not look dead.
            if isinstance(node, ReadIR) and node.want is not None:
                read_anywhere.add(node.want.id)
            if isinstance(node, RepeatIR) and node.index is not None:
                read_anywhere.add(node.index.id)
            for attr in ("body", "alternative"):
                children = getattr(node, attr, None)
                if children:
                    note_reads(children)

    note_reads(statements)

    def scan(nodes, live: set[int]) -> None:
        for node in reversed(nodes):
            if isinstance(node, (LetIR, SetIR)):
                key = node.binding.id
                if _discardable_scalar_value(node.value) and (
                        key not in live or key not in read_anywhere):
                    dead.add(id(node))
                else:
                    live.discard(key)
                    live.update(reads(node.value))
            elif isinstance(node, (PrintValueIR, SetFieldIR)):
                live.update(reads(node.value))
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                live.update(reads(node.index))
                live.update(reads(node.value))
            elif isinstance(node, ReturnIR):
                live = reads(node.value) if node.value is not None else set()
            elif isinstance(node, HaltIR):
                live = reads(node.code_expr) if node.code_expr is not None else set()
            elif isinstance(node, ArrayDeclIR):
                # The count write overwrites its target with the literal length.
                if node.count is not None:
                    live.discard(node.count.id)
            elif isinstance(node, (StructDeclIR, PrintTextIR)):
                pass
            elif isinstance(node, PrintBytesIR):
                live.update(reads(node.length))
                if node.offset is not None:
                    live.update(reads(node.offset))
            else:
                # Includes break/continue, both branches and loop back edges.
                # Analyze each nested block, but never infer liveness across
                # that control-flow edge.
                if isinstance(node, IfIR):
                    scan(node.body, set(universe))
                    scan(node.alternative, set(universe))
                    overwritten = _select_overwritten_binding(node)
                    if overwritten is not None:
                        # Both arms unconditionally overwrite the same scalar
                        # (a select), so its earlier value is dead unless the
                        # condition or an arm value reads it (N2.51 probe).
                        # The condition runs before either arm writes, so a
                        # test that reads ``key`` needs its prior value too:
                        # dropping that read made the preceding pure store to
                        # ``key`` look dead and silently changed the branch.
                        key, value_reads = overwritten
                        live = ((set(universe) - {key}) | value_reads
                                | reads(node.test))
                        continue
                elif isinstance(node, (RepeatIR, WhileIR)):
                    scan(node.body, set(universe))
                live = set(universe)

    collect(statements)
    scan(statements, set())
    return dead


# --------------------------------------------------------------------------
# Proven array indexes: bounds-check elimination (N2.10)
# --------------------------------------------------------------------------
# The canonical checker marks an access ``RUNTIME_CHECKED`` unless the written
# index is a literal, so ``arr[i]`` inside a loop that the IR itself bounds
# still pays ``CMP/JB/CALL`` on every iteration. This pass proves from the
# program's own structure that some of those unsigned indexes are always below
# the array length and tags exactly those accesses; the emitter then skips the
# guard it can prove can never fire, and an index the proof pins to one value
# becomes the literal index the static path already lowers without any guard.
#
# No fact is guessed. A range comes from one of four places: a literal, a
# ``<for>`` counter's closed range, the test the CPU has just taken (``i < n``
# holds inside that body, so ``i`` is in ``0 .. n-1``), or a ``<let>``/``<set>``
# whose value the interval rules below can bound (``i = i + 1`` keeps counting
# from the range ``i`` had). Every rule keeps the proved value inside
# ``0 <= v < 2**31``, so the interval arithmetic below is exact for all four
# integer widths and both signednesses: no two's-complement wrap can occur and
# the masked index the CPU computes is the one this analysis reasons about.
_PROVEN_LIMIT = 1 << 31


def _written_bindings(statements: tuple) -> set[int]:
    """Every binding a ``<set>`` in this statement tree assigns, at any depth."""
    written: set[int] = set()

    def walk(nodes) -> None:
        for node in nodes:
            if isinstance(node, SetIR):
                written.add(node.binding.id)
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    written.add(node.count.id)
            elif isinstance(node, InputIR):
                if node.ok is not None:
                    written.add(node.ok.id)
            elif isinstance(node, ReadIR):
                written.add(node.count.id)
                if node.eof is not None:
                    written.add(node.eof.id)
                if node.truncated is not None:
                    written.add(node.truncated.id)
            elif isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk(node.body)

    walk(statements)
    return written


def _stored_array_bindings(statements: tuple) -> set[int]:
    """Every array a ``<store>`` in this statement tree writes, at any depth."""
    found: set[int] = set()

    def walk(nodes) -> None:
        for node in nodes:
            if isinstance(node, StoreIR):
                found.add(node.array.id)
            elif isinstance(node, IfIR):
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                walk(node.body)

    walk(statements)
    return found


def _trackable_arrays(statements: tuple) -> set[int]:
    """Array bindings whose element values a flow-insensitive hull can hold.

    Only fixed-length arrays of unsigned scalar elements that are never passed
    to a call (a callee could write them behind this analysis' back) qualify.
    The declaration zero-fills the array, so its content starts at 0.
    """
    declared: dict[int, Type] = {}
    passed: set[int] = set()

    def note_expr(expr: ExprIR) -> None:
        if isinstance(expr, CallIR):
            for argument in expr.args:
                if isinstance(argument, VarIR):
                    passed.add(argument.binding.id)
        for child in expr.children():
            note_expr(child)

    def walk(nodes) -> None:
        for node in nodes:
            if isinstance(node, ArrayDeclIR):
                array_type = node.binding.type
                if (isinstance(array_type, ArrayType)
                        and array_type.length is not None
                        and isinstance(array_type.element, Type)
                        and array_type.element.integer
                        and not array_type.element.signed
                        and array_type.element.width <= 64):
                    declared[node.binding.id] = array_type.element
            if isinstance(node, (LetIR, SetIR, SetFieldIR)):
                note_expr(node.value)
            elif isinstance(node, PrintValueIR):
                note_expr(node.value)
            elif isinstance(node, PrintBytesIR):
                note_expr(node.length)
                if node.offset is not None:
                    note_expr(node.offset)
            elif isinstance(node, ReturnIR):
                if node.value is not None:
                    note_expr(node.value)
            elif isinstance(node, CallStmtIR):
                note_expr(node.value)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                note_expr(node.index)
                note_expr(node.value)
            elif isinstance(node, HaltIR):
                if node.code_expr is not None:
                    note_expr(node.code_expr)
            elif isinstance(node, IfIR):
                note_expr(node.test)
                walk(node.body)
                walk(node.alternative)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if isinstance(node, WhileIR):
                    note_expr(node.test)
                walk(node.body)

    walk(statements)
    return {key for key in declared if key not in passed}


def _drop_relation_facts(facts: dict, binding_ids: set[int]) -> None:
    """Remove relational facts that mention a written binding."""
    if not binding_ids:
        return
    for key in list(facts):
        if (isinstance(key, tuple) and len(key) == 3 and key[0] == "diff"
                and (key[1] in binding_ids or key[2] in binding_ids)):
            facts.pop(key, None)


def _test_relation_facts(test: ExprIR, facts: dict) -> dict:
    """Relational facts an unsigned ``a < b`` test proves for its body."""
    result: dict = {}
    if not isinstance(test, CompareIR):
        return result
    left, right = test.left, test.right
    if not (isinstance(left, VarIR) and isinstance(right, VarIR)
            and not left.type.signed and not right.type.signed):
        return result
    if test.op is CompareOp.LT:
        smaller, larger = left, right
    elif test.op is CompareOp.GT:
        smaller, larger = right, left
    else:
        return result
    low_span = facts.get(smaller.binding.id)
    high_span = facts.get(larger.binding.id)
    top = _PROVEN_LIMIT - 1
    if low_span is not None and high_span is not None:
        top = min(top, high_span[1] - low_span[0])
    if top >= 1:
        result[("diff", larger.binding.id, smaller.binding.id)] = (1, top)
    return result


def _midpoint_range(expr: ExprIR, facts: dict) -> tuple[int, int] | None:
    """Range of ``lo + (hi - lo) / k`` (k >= 2) when ``hi > lo`` is known.

    With d = hi - lo >= 1, floor(d / k) <= d - 1, so the result lies in
    ``lo .. hi - 1`` and never wraps while ``hi`` is inside the exact range.
    """
    if not (isinstance(expr, BinaryIR) and expr.op is BinaryOp.ADD
            and isinstance(expr.type, Type) and expr.type.integer
            and not expr.type.signed):
        return None
    left, right = expr.left, expr.right
    if not isinstance(left, VarIR) or not isinstance(right, BinaryIR):
        return None
    if (right.op is not BinaryOp.DIV or not isinstance(right.right, LiteralIR)
            or not isinstance(right.type, Type) or right.type.signed
            or right.right.value < 2):
        return None
    difference = right.left
    if not (isinstance(difference, BinaryIR) and difference.op is BinaryOp.SUB
            and isinstance(difference.type, Type) and not difference.type.signed
            and isinstance(difference.left, VarIR)
            and isinstance(difference.right, VarIR)):
        return None
    high, low = difference.left, difference.right
    if low.binding.id != left.binding.id:
        return None
    if not (isinstance(low.type, Type) and low.type.integer and not low.type.signed
            and isinstance(high.type, Type) and high.type.integer
            and not high.type.signed):
        return None
    relation = facts.get(("diff", high.binding.id, low.binding.id))
    if relation is None or relation[0] < 1:
        return None
    low_span = facts.get(low.binding.id)
    high_span = facts.get(high.binding.id)
    if low_span is None or high_span is None:
        return None
    bottom = low_span[0]
    top = high_span[1] - 1
    if bottom < 0 or top < bottom or top >= _PROVEN_LIMIT:
        return None
    return (bottom, top)


def _index_total(expr: ExprIR, facts: dict[int, tuple[int, int]]) -> bool:
    """True when evaluating ``expr`` here cannot raise a fault.

    A literal, variable read, struct field, conversion, unary operation or
    comparison over total operands never faults. A divide or remainder also
    needs a divisor the facts pin to one nonzero value, and an array load
    needs an index that ``_index_range`` places inside the array's own length.
    Calls are never assumed total; an unknown node is not either.
    """
    if isinstance(expr, (LiteralIR, VarIR, FieldIR)):
        return True
    if isinstance(expr, (ArrayLoadIR, ArrayFieldIR)):
        array_type = expr.array.type
        if not isinstance(array_type, ArrayType) or array_type.length is None:
            return False
        span = _index_range(expr.index, facts)
        return span is not None and 0 <= span[0] and span[1] < array_type.length
    if isinstance(expr, (ConvertIR, UnaryIR, NotIR, CompareIR, BoolOpIR)):
        return all(_index_total(child, facts) for child in expr.children())
    if isinstance(expr, BinaryIR):
        if expr.op in (BinaryOp.DIV, BinaryOp.MOD):
            divisor = _index_range(expr.right, facts)
            if divisor is None or divisor[0] != divisor[1] or divisor[0] <= 0:
                return False
        return _index_total(expr.left, facts) and _index_total(expr.right, facts)
    return False


def _index_range(expr: ExprIR, facts: dict[int, tuple[int, int]]) -> tuple[int, int] | None:
    """The closed interval an index expression always lands in, else None.

    Only shapes whose value is exactly representable in ``0 <= v < 2**31`` are
    answered, which is what keeps every rule below free of wrap-around: the
    remainder of an unsigned divide is below its divisor, an ``AND`` result is
    at most its mask, and a sum, difference, product or shift is answered only
    while the mathematical result stays in that same range.

    An answer also certifies that the expression itself evaluates without a
    fault here: a divide has a nonzero constant divisor and every array load it
    contains is proven inside its array. That is what lets a caller drop an
    expression pinned to one value without losing the fault it would raise.
    """
    if isinstance(expr, LiteralIR):
        return (expr.value, expr.value) if 0 <= expr.value < _PROVEN_LIMIT else None
    if isinstance(expr, VarIR):
        return facts.get(expr.binding.id)
    if isinstance(expr, ArrayLoadIR):
        # The stored-value hull in ``facts`` is the value of a loaded element
        # only when the load completes: an out-of-range index faults first.
        # Answer only once the index is proven inside the array, so an index
        # that may fault (``a[b[i]]`` with ``b[i]`` out of range) is never
        # folded away or stripped of its own check.
        if not (isinstance(expr.type, Type) and expr.type.integer
                and not expr.type.signed and expr.array.id in facts):
            return None
        array_type = expr.array.type
        if not isinstance(array_type, ArrayType) or array_type.length is None:
            return None
        index = _index_range(expr.index, facts)
        if index is None or index[0] < 0 or index[1] >= array_type.length:
            return None
        return facts[expr.array.id]
    if isinstance(expr, ConvertIR):
        value = _index_range(expr.argument, facts)
        if value is None:
            return None
        # A narrowing conversion keeps only the low bits; when the source
        # value is already inside the target's unsigned range the truncation
        # leaves it unchanged, so the interval carries over.
        if expr.argument.type.width > expr.type.width:
            target = expr.type
            if (isinstance(target, Type) and target.integer and not target.signed
                    and value[1] < (1 << target.width)):
                return value
            return None
        return value
    if isinstance(expr, UnaryIR):
        return _index_range(expr.operand, facts) if expr.op is UnaryOp.POS else None
    if not isinstance(expr, BinaryIR):
        return None
    right = expr.right
    if expr.op is BinaryOp.MOD:
        divisor = _index_range(right, facts)
        # An unsigned remainder is below its divisor; a signed one can be
        # negative, so it is not answered here. The dividend's range is not
        # needed (the result is below the divisor whatever it held), but it
        # must still be fault-free at this point.
        if (divisor is not None and divisor[0] == divisor[1] and divisor[0] > 0
                and not expr.type.signed and _index_total(expr.left, facts)):
            return (0, divisor[0] - 1)
        return None
    if expr.op is BinaryOp.AND:
        mask = _index_range(right, facts)
        # Bitwise AND only clears bits: any value masked with m is in 0..m.
        # The left side only has to be fault-free, not bounded.
        if (mask is not None and mask[0] == mask[1]
                and _index_total(expr.left, facts)):
            return (0, mask[0])
        return None
    if expr.op is BinaryOp.DIV:
        divisor = _index_range(right, facts)
        # Unsigned division by a constant keeps the quotient between the
        # quotient of the endpoints; a signed one can round toward zero.
        if (divisor is not None and divisor[0] == divisor[1] and divisor[0] > 0
                and not expr.type.signed):
            left = _index_range(expr.left, facts)
            if left is not None:
                return (left[0] // divisor[0], left[1] // divisor[0])
        return None
    if expr.op in (BinaryOp.SHL, BinaryOp.SHR):
        shift = _index_range(right, facts)
        if shift is None or shift[0] != shift[1]:
            return None
        if shift[0] >= expr.type.width:
            # the language defines this as 0; a left side that may fault is
            # still not answered, because the zero would fold its fault away
            return (0, 0) if _index_total(expr.left, facts) else None
        left = _index_range(expr.left, facts)
        if expr.op is BinaryOp.SHR and not expr.type.signed:
            # An unsigned logical shift drops the top bits, so the result is
            # below 2**(width - shift) whatever the operand held.
            high = ((1 << expr.type.width) - 1) >> shift[0]
            if left is not None:
                high = min(high, left[1] >> shift[0])
                low = left[0] >> shift[0]
            elif _index_total(expr.left, facts):
                low = 0
            else:
                return None
            return (low, high) if high < _PROVEN_LIMIT else None
        if left is None:
            return None
        if expr.op is BinaryOp.SHR:
            return (left[0] >> shift[0], left[1] >> shift[0])
        high = left[1] << shift[0]
        return (left[0] << shift[0], high) if high < _PROVEN_LIMIT else None
    if expr.op is BinaryOp.ADD:
        midpoint = _midpoint_range(expr, facts)
        if midpoint is not None:
            return midpoint
    left = _index_range(expr.left, facts)
    if left is None:
        return None
    other = _index_range(right, facts)
    if other is None:
        return None
    if expr.op is BinaryOp.ADD:
        low, high = left[0] + other[0], left[1] + other[1]
    elif expr.op is BinaryOp.SUB:
        low, high = left[0] - other[1], left[1] - other[0]
        if isinstance(expr.left, VarIR) and isinstance(expr.right, VarIR):
            relation = facts.get(("diff", expr.left.binding.id,
                                  expr.right.binding.id))
            if relation is not None:
                low, high = max(low, relation[0]), min(high, relation[1])
    elif expr.op is BinaryOp.MUL:
        low, high = left[0] * other[0], left[1] * other[1]
    else:
        return None
    if low < 0 or high >= _PROVEN_LIMIT:
        return None
    return (low, high)


def _lower_bound_fact(low: int, type_: Type,
                      known: tuple[int, int] | None = None) -> tuple[int, int] | None:
    """Interval for a value a test proves at least ``low`` and no more.

    Facts are kept in ``0 <= v < _PROVEN_LIMIT`` because the interval rules
    that consume them assume the arithmetic inside that range is exact. A test
    that proves only a lower bound (``v > b``, ``v >= b``, or the negation of
    ``v < b`` / ``v <= b``) has the type's own maximum as its upper end: for
    ``u32`` and ``u64`` that is ``2**32 - 1`` or more, far above
    ``_PROVEN_LIMIT``. It must not be clipped to ``_PROVEN_LIMIT - 1`` to fit:
    such a fact is false for every larger value the variable can hold, and
    ``note_exact_u32`` would then treat an un-truncated 64-bit value as an
    exact 32-bit one (dropping the ``u32`` truncation).

    When the variable already has a sound interval in ``known``, raising its
    lower end keeps that interval's upper end and no type maximum is needed.
    """
    if low < 0:
        return None
    if known is not None:
        bottom = max(known[0], low)
        return (bottom, known[1]) if bottom <= known[1] else None
    top = (1 << type_.width) - 1
    if top >= _PROVEN_LIMIT:
        return None
    return (low, top)


def _unsigned_operand_type(test: CompareIR) -> Type | None:
    """The comparison's operand type when it is an unsigned integer type."""
    operand = test.operand_type
    if (isinstance(operand, Type) and operand.integer and not operand.signed):
        return operand
    return None


def _test_range_facts(test: ExprIR,
                      facts: dict[int, tuple[int, int]]) -> dict[int, tuple[int, int]]:
    """Ranges a taken ``<while>``/``<if>`` unsigned test proves for its body.

    ``i < n`` means ``i`` is in ``0 .. n-1`` while that test holds; ``n > i``
    is the same fact written the other way round, and a bound that is only
    known as a range uses the side that tightens the fact (an upper bound for
    ``i < n``, a lower bound for ``i > n``). A signed test is not answered,
    because a negative left side also satisfies it and the access guard traps
    on negatives. A test that proves only a lower bound (``i > n``, ``i >= n``)
    answers for a type whose maximum fits the fact domain and is declined for
    ``u32``/``u64`` (see ``_lower_bound_fact``).
    """
    result: dict[int, tuple[int, int]] = {}
    if not isinstance(test, CompareIR):
        return result
    operand = _unsigned_operand_type(test)
    if operand is None:
        return result
    op, left, right = test.op, test.left, test.right
    if isinstance(left, VarIR) and left.type == operand:
        bound = _index_range(right, facts)
        if bound is not None:
            interval = None
            if op is CompareOp.LT:
                interval = (0, bound[1] - 1)
            elif op is CompareOp.LE:
                interval = (0, bound[1])
            elif op is CompareOp.GT:
                interval = _lower_bound_fact(bound[0] + 1, operand,
                                             facts.get(left.binding.id))
            elif op is CompareOp.GE:
                interval = _lower_bound_fact(bound[0], operand,
                                             facts.get(left.binding.id))
            elif op is CompareOp.EQ and bound[0] == bound[1]:
                interval = (bound[0], bound[0])
            if interval is not None and 0 <= interval[0] <= interval[1] < _PROVEN_LIMIT:
                result[left.binding.id] = interval
    elif isinstance(right, VarIR) and right.type == operand:
        bound = _index_range(left, facts)
        if bound is not None:
            interval = None
            if op is CompareOp.GT:          # n > i is i < n
                interval = (0, bound[1] - 1)
            elif op is CompareOp.GE:        # n >= i is i <= n
                interval = (0, bound[1])
            elif op is CompareOp.LT:        # n < i is i > n
                interval = _lower_bound_fact(bound[0] + 1, operand,
                                             facts.get(right.binding.id))
            elif op is CompareOp.LE:        # n <= i is i >= n
                interval = _lower_bound_fact(bound[0], operand,
                                             facts.get(right.binding.id))
            elif op is CompareOp.EQ and bound[0] == bound[1]:
                interval = (bound[0], bound[0])
            if interval is not None and 0 <= interval[0] <= interval[1] < _PROVEN_LIMIT:
                result[right.binding.id] = interval
    return result


def _merge_facts(base: dict[int, tuple[int, int]],
                 extra: dict[int, tuple[int, int]]) -> dict[int, tuple[int, int]]:
    """Facts that hold inside a refined region: both hold, so intersect them."""
    merged = dict(base)
    for binding_id, interval in extra.items():
        known = merged.get(binding_id)
        if known is None:
            merged[binding_id] = interval
            continue
        low, high = max(known[0], interval[0]), min(known[1], interval[1])
        if low <= high:
            merged[binding_id] = (low, high)
        else:
            # The two sound facts cannot both hold: this path is unreachable.
            # Keep the refined fact so dead code still gets a definite value.
            merged[binding_id] = interval
    return merged


def _loop_counter_advance(body: tuple, binding_id: int) -> ExprIR | None:
    """The value of the single unconditional top-level assignment to a counter.

    Only an unconditional top-level ``<set>`` counts: a conditional write could
    skip it, and a ``<continue>`` jumps past the remaining statements to the
    loop's advance, so either returns None. ``<break>``/``<return>``/``<halt>``
    only end the loop early (fewer iterations), and a nested loop that writes
    the binding disqualifies it.
    """
    values: list[ExprIR] = []
    ok = True

    def writes_binding(nodes) -> bool:
        for node in nodes:
            if isinstance(node, SetIR) and node.binding.id == binding_id:
                return True
            if isinstance(node, InputIR) and node.ok is not None and node.ok.id == binding_id:
                return True
            if isinstance(node, ReadIR) and (node.count.id == binding_id
                    or (node.eof is not None and node.eof.id == binding_id)
                    or (node.truncated is not None
                        and node.truncated.id == binding_id)):
                return True
            if isinstance(node, ArrayDeclIR) and node.count is not None and node.count.id == binding_id:
                return True
            if isinstance(node, IfIR) and (writes_binding(node.body) or writes_binding(node.alternative)):
                return True
            if isinstance(node, (RepeatIR, WhileIR)) and writes_binding(node.body):
                return True
        return False

    def walk(nodes, in_loop: bool, unconditional: bool) -> None:
        nonlocal ok
        for node in nodes:
            if isinstance(node, SetIR) and node.binding.id == binding_id:
                if unconditional:
                    values.append(node.value)
                else:
                    ok = False
            elif isinstance(node, ContinueIR):
                if in_loop:
                    ok = False
            elif isinstance(node, IfIR):
                walk(node.body, in_loop, False)
                walk(node.alternative, in_loop, False)
            elif isinstance(node, (RepeatIR, WhileIR)):
                if writes_binding(node.body):
                    ok = False
            elif isinstance(node, (InputIR, ReadIR, ArrayDeclIR)):
                if writes_binding((node,)):
                    ok = False

    walk(body, True, True)
    if not ok or len(values) != 1:
        return None
    return values[0]


def _loop_counter_step(body: tuple, binding_id: int) -> int | None:
    """The constant unit step of a loop counter the body advances exactly once.

    Only an unconditional top-level ``<set>`` of ``p + 1`` or ``p - 1`` counts:
    a conditional write could skip it, and a ``<continue>`` jumps past the
    remaining statements to the loop's advance, so either returns None.
    ``<break>``/``<return>``/``<halt>`` only end the loop early (fewer
    iterations), and a nested loop that writes the binding disqualifies it.
    """
    value = _loop_counter_advance(body, binding_id)
    if value is None:
        return None
    if (isinstance(value, BinaryIR) and value.op in (BinaryOp.ADD, BinaryOp.SUB)
            and isinstance(value.left, VarIR)
            and value.left.binding.id == binding_id
            and isinstance(value.right, LiteralIR)
            and value.right.value == 1
            and isinstance(value.type, Type) and not value.type.signed):
        return 1 if value.op is BinaryOp.ADD else -1
    return None


def _resolve_loop_let(body: tuple, value: ExprIR) -> ExprIR:
    """Follow a counter advance through unconditional top-level ``<let>``s.

    A body that writes ``let parent = (i - 1) / 2`` and then ``i = parent``
    advances ``i`` by the ``<let>``'s expression. Only a binding with exactly
    one top-level ``<let>`` and no other write in the body is followed.
    """
    for _round in range(4):
        if not isinstance(value, VarIR):
            return value
        binding_id = value.binding.id
        lets = [node.value for node in body
                if isinstance(node, LetIR) and node.binding.id == binding_id]
        if len(lets) != 1:
            return value
        writes = 0

        def count(nodes) -> None:
            nonlocal writes
            for node in nodes:
                if isinstance(node, (LetIR, SetIR)) and node.binding.id == binding_id:
                    writes += 1
                elif isinstance(node, InputIR) and node.ok is not None and node.ok.id == binding_id:
                    writes += 1
                elif isinstance(node, ReadIR) and (node.count.id == binding_id
                        or (node.eof is not None and node.eof.id == binding_id)
                        or (node.truncated is not None
                            and node.truncated.id == binding_id)):
                    writes += 1
                elif isinstance(node, ArrayDeclIR) and node.count is not None and node.count.id == binding_id:
                    writes += 1
                elif isinstance(node, IfIR):
                    count(node.body)
                    count(node.alternative)
                elif isinstance(node, (RepeatIR, WhileIR)):
                    count(node.body)

        count(body)
        if writes != 1:
            return value
        value = lets[0]
    return value


def _loop_counter_step_range(advance: ExprIR, binding_id: int,
                             facts: dict[int, tuple[int, int]]
                             ) -> tuple[int, int] | None:
    """Signed interval of ``new - old`` when the advance adds a bounded term.

    Only ``p + term``, ``term + p`` and ``p - term`` count, with ``term``'s
    range known from ``facts`` (which excludes every binding the loop body
    writes, so the term is invariant across iterations).
    """
    if not (isinstance(advance, BinaryIR)
            and advance.op in (BinaryOp.ADD, BinaryOp.SUB)
            and isinstance(advance.type, Type) and advance.type.integer
            and not advance.type.signed):
        return None
    if isinstance(advance.left, VarIR) and advance.left.binding.id == binding_id:
        term = _index_range(advance.right, facts)
    elif (advance.op is BinaryOp.ADD and isinstance(advance.right, VarIR)
          and advance.right.binding.id == binding_id):
        term = _index_range(advance.left, facts)
    else:
        return None
    if term is None:
        return None
    if advance.op is BinaryOp.ADD:
        return term
    return (-term[1], -term[0])


_DESCENT_STEP_LIMIT = 1024


def _test_is_pure(expr: ExprIR) -> bool:
    """True when evaluating an expression cannot fault, call or write.

    A loop test that is pure may be evaluated once more than the ``max=``
    counter would allow without changing the program's observable behaviour,
    so a loop whose own test bounds its iterations at exactly ``max=`` can
    still drop the hidden counter.
    """
    if isinstance(expr, LiteralIR):
        return True
    if isinstance(expr, VarIR):
        return isinstance(expr.binding.type, Type)
    if isinstance(expr, (ConvertIR, UnaryIR, NotIR)):
        return all(_test_is_pure(child) for child in expr.children())
    if isinstance(expr, CompareIR):
        return _test_is_pure(expr.left) and _test_is_pure(expr.right)
    if isinstance(expr, BoolOpIR):
        return all(_test_is_pure(child) for child in expr.operands)
    if isinstance(expr, BinaryIR):
        if expr.op in (BinaryOp.DIV, BinaryOp.MOD):
            divisor = expr.right
            if not (isinstance(divisor, LiteralIR) and divisor.value != 0):
                return False
        return _test_is_pure(expr.left) and _test_is_pure(expr.right)
    return False


def _halving_midpoint_divisor(expr: ExprIR, low_id: int, high_id: int) -> int | None:
    """Return k for ``lo + (hi - lo) / k`` (k >= 2) on unsigned vars lo, hi."""
    if not (isinstance(expr, BinaryIR) and expr.op is BinaryOp.ADD
            and isinstance(expr.type, Type) and expr.type.integer
            and not expr.type.signed):
        return None
    if not (isinstance(expr.left, VarIR) and expr.left.binding.id == low_id):
        return None
    right = expr.right
    if not (isinstance(right, BinaryIR) and right.op is BinaryOp.DIV
            and isinstance(right.right, LiteralIR) and right.right.value >= 2
            and isinstance(right.type, Type) and not right.type.signed):
        return None
    difference = right.left
    if not (isinstance(difference, BinaryIR) and difference.op is BinaryOp.SUB
            and isinstance(difference.left, VarIR)
            and difference.left.binding.id == high_id
            and isinstance(difference.right, VarIR)
            and difference.right.binding.id == low_id):
        return None
    return right.right.value


def _halving_search_cap(node, low_id: int, high_id: int,
                        entry: dict[int, tuple[int, int]]) -> int | None:
    """Iterations a binary search ``lo < hi`` can run, or None.

    Every write to ``lo`` in the body must be ``mid + 1`` and every write to
    ``hi`` must be ``mid``, where ``mid`` is a ``<let>`` holding
    ``lo + (hi - lo) / k`` with k >= 2, and the body has no ``continue`` and no
    nested loop writing either binding. With d = hi - lo, one iteration leaves
    d at most max(floor(d / k), d - floor(d / k) - 1) for its midpoint's k:
    floor(d / 2) when k == 2, while for k >= 3 the ``lo = mid + 1`` branch
    shrinks d only to about (1 - 1 / k) * d. The iterations are simulated with
    that worst-case decrease until d reaches 0.
    """
    body = node.body
    mids: dict[int, int] = {}
    for item in body:
        if isinstance(item, LetIR):
            divisor = _halving_midpoint_divisor(item.value, low_id, high_id)
            if divisor is not None:
                mids[item.binding.id] = divisor
    if not mids:
        return None
    low_writes = 0
    high_writes = 0
    divisors: set[int] = set()

    def writes_pair(nodes) -> bool:
        for item in nodes:
            if isinstance(item, (LetIR, SetIR)) and item.binding.id in (low_id, high_id):
                return True
            if isinstance(item, InputIR) and item.ok is not None and item.ok.id in (low_id, high_id):
                return True
            if isinstance(item, ReadIR) and (item.count.id in (low_id, high_id)
                    or (item.eof is not None and item.eof.id in (low_id, high_id))
                    or (item.truncated is not None
                        and item.truncated.id in (low_id, high_id))):
                return True
            if isinstance(item, ArrayDeclIR) and item.count is not None and item.count.id in (low_id, high_id):
                return True
            if isinstance(item, IfIR) and (writes_pair(item.body) or writes_pair(item.alternative)):
                return True
            if isinstance(item, (RepeatIR, WhileIR)) and writes_pair(item.body):
                return True
        return False

    def writes_mid(nodes) -> bool:
        for item in nodes:
            if isinstance(item, SetIR) and item.binding.id in mids:
                return True
            if isinstance(item, InputIR) and item.ok is not None and item.ok.id in mids:
                return True
            if isinstance(item, ReadIR) and (item.count.id in mids
                    or (item.eof is not None and item.eof.id in mids)
                    or (item.truncated is not None and item.truncated.id in mids)):
                return True
            if isinstance(item, ArrayDeclIR) and item.count is not None and item.count.id in mids:
                return True
            if isinstance(item, IfIR) and (writes_mid(item.body) or writes_mid(item.alternative)):
                return True
            if isinstance(item, (RepeatIR, WhileIR)) and writes_mid(item.body):
                return True
        return False

    if writes_mid(body):
        return None

    def walk(nodes) -> bool:
        nonlocal low_writes, high_writes
        for item in nodes:
            if isinstance(item, ContinueIR):
                return False
            if isinstance(item, (RepeatIR, WhileIR)):
                if writes_pair((item,)):
                    return False
                continue
            if isinstance(item, IfIR):
                if not walk(item.body) or not walk(item.alternative):
                    return False
            elif isinstance(item, (InputIR, ReadIR, ArrayDeclIR)):
                if (isinstance(item, InputIR) and item.ok is not None and item.ok.id in (low_id, high_id)):
                    return False
                if isinstance(item, ReadIR) and (item.count.id in (low_id, high_id)
                        or (item.eof is not None and item.eof.id in (low_id, high_id))
                        or (item.truncated is not None
                            and item.truncated.id in (low_id, high_id))):
                    return False
                if isinstance(item, ArrayDeclIR) and item.count is not None and item.count.id in (low_id, high_id):
                    return False
            elif isinstance(item, SetIR) and item.binding.id == low_id:
                value = item.value
                if not (isinstance(value, BinaryIR) and value.op is BinaryOp.ADD
                        and isinstance(value.left, VarIR) and value.left.binding.id in mids
                        and isinstance(value.right, LiteralIR) and value.right.value == 1):
                    return False
                divisors.add(mids[value.left.binding.id])
                low_writes += 1
            elif isinstance(item, SetIR) and item.binding.id == high_id:
                value = item.value
                if not (isinstance(value, VarIR) and value.binding.id in mids):
                    return False
                divisors.add(mids[value.binding.id])
                high_writes += 1
            elif isinstance(item, (LetIR, SetIR)) and item.binding.id in (low_id, high_id):
                return False
        return True

    if not walk(body) or not low_writes or not high_writes:
        return None
    low_span = entry.get(low_id)
    high_span = entry.get(high_id)
    if low_span is None or high_span is None:
        return None
    span = high_span[1] - low_span[0]
    if span < 1 or span >= _PROVEN_LIMIT:
        return None
    steps = 0
    while span >= 1:
        steps += 1
        span = max(max(span // k, span - span // k - 1) for k in divisors)
        if steps >= _DESCENT_STEP_LIMIT:
            return None
    return steps


def _loop_test_iteration_cap(node, facts: dict[int, tuple[int, int]],
                             entry: dict[int, tuple[int, int]] | None = None,
                             bound_facts: dict[int, tuple[int, int]] | None = None
                             ) -> int | None:
    """Iterations the loop test itself bounds, or None.
    A test ``p < n`` (or ``p <= n``) whose counter the body advances once by a
    positive step cannot run more than ``ceil((n - p) / step)`` times from
    ``p``'s entry range; ``n`` may be an interval (its upper end is used for a
    rising counter, its lower end for a falling one) and the step may be any
    expression whose range is known and stays positive. A count-down loop
    ``p > n``/``p >= n`` is the same argument. When the advance is not a plain
    step (a halving update, say), the counter's range is simulated iteration
    by iteration while its upper end shrinks strictly. A binary search whose
    midpoint halves the gap between its two bounds is capped by the halvings.
    ``bound_facts`` answers the bound only (a loop-head range of a written
    bound), while ``facts`` must exclude every binding the body writes so a
    step term stays invariant.
    """
    test = node.test
    if not (isinstance(test, CompareIR) and isinstance(test.left, VarIR)
            and isinstance(test.left.type, Type) and test.left.type.integer
            and not test.left.type.signed
            and test.operand_type == test.left.type):
        return None
    binding_id = test.left.binding.id
    bound = _index_range(test.right, bound_facts if bound_facts is not None else facts)
    known = (entry if entry is not None else facts).get(binding_id)
    if (test.op is CompareOp.LT and isinstance(test.right, VarIR)
            and isinstance(test.right.type, Type) and test.right.type.integer
            and not test.right.type.signed):
        halving = _halving_search_cap(node, binding_id, test.right.binding.id,
                                      entry if entry is not None else facts)
        if halving is not None:
            return halving
    advance = _loop_counter_advance(node.body, binding_id)
    if bound is None or known is None or advance is None:
        return None
    advance = _resolve_loop_let(node.body, advance)
    width_limit = min(_PROVEN_LIMIT, 1 << test.left.type.width)
    step = _loop_counter_step_range(advance, binding_id, facts)
    derived = None
    if step is not None and step[0] >= 1 and test.op in (CompareOp.LT, CompareOp.LE):
        if bound[1] + step[1] >= width_limit:
            return None
        last = bound[1] - 1 if test.op is CompareOp.LT else bound[1]
        if last < known[0]:
            derived = 0
        else:
            derived = (last - known[0]) // step[0] + 1
    elif step is not None and step[1] <= -1 and test.op in (CompareOp.GT, CompareOp.GE):
        lowest = bound[0] + 1 if test.op is CompareOp.GT else bound[0]
        # A decrementing counter must stop above zero: ``p >= 0`` on an
        # unsigned value never fails, and subtracting more than the lowest
        # true value would wrap past it.
        if lowest < 1 or -step[0] > lowest:
            return None
        dec = -step[1]
        if test.op is CompareOp.GT:
            span = known[1] - lowest + 1
            derived = 0 if span <= 0 else (span - 1) // dec + 1
        else:
            span = known[1] - lowest
            derived = 0 if span < 0 else span // dec + 1
    elif test.op in (CompareOp.GT, CompareOp.GE):
        lowest = bound[0] + 1 if test.op is CompareOp.GT else bound[0]
        if lowest < 1:
            return None
        high = known[1]
        steps = 0
        while high >= lowest:
            if steps >= _DESCENT_STEP_LIMIT:
                return None
            trial = dict(facts)
            trial[binding_id] = (lowest, high)
            nxt = _index_range(advance, trial)
            if nxt is None or nxt[1] >= high:
                return None
            steps += 1
            high = nxt[1]
        derived = steps
    if derived is None or derived >= _PROVEN_LIMIT:
        return None
    return derived


def _loop_iteration_cap(node, facts: dict[int, tuple[int, int]],
                        entry: dict[int, tuple[int, int]] | None = None) -> int | None:
    """An upper bound on how many times a loop body can run, else None.

    A ``<repeat times=n>`` runs exactly n times; a Linux ``<while max=n>`` stops
    its counter at n; and a test ``p < n`` whose counter the body advances once
    by one cannot run more than ``n - p`` times from ``p``'s entry range. Each
    is a property of the emitted loop, not a guess.
    """
    if isinstance(node, RepeatIR):
        return node.count if 0 < node.count < _PROVEN_LIMIT else None
    cap = node.max_iterations
    if cap is not None and not (0 < cap < _PROVEN_LIMIT):
        cap = None
    derived = _loop_test_iteration_cap(node, facts, entry)
    if derived is not None:
        cap = derived if cap is None else min(cap, derived)
    return cap


def _loop_increment_bound(binding_id: int, values: list[ExprIR],
                          entry: tuple[int, int], iterations: int
                          ) -> tuple[int, int, int] | None:
    """Range of a binding that only resets to a literal or adds a constant.

    Every assignment in the loop must be a literal or ``x + k`` for the same
    unsigned binding ``x`` (for an array binding, an element load of that same
    array); then one iteration raises ``x`` by at most the sum of the ``k``
    values, and the literal resets bound it from above. Returns
    ``(low, head_high, exit_high)``, or None when the shape does not qualify
    or the bound would leave the analysis' exact range.
    """
    def same_binding(expr: ExprIR) -> bool:
        if isinstance(expr, VarIR):
            return expr.binding.id == binding_id
        return isinstance(expr, ArrayLoadIR) and expr.array.id == binding_id

    low, high = entry
    step = 0
    literals: list[int] = []
    for value in values:
        if isinstance(value, LiteralIR):
            if (not isinstance(value.type, Type) or not value.type.integer
                    or value.type.signed or not 0 <= value.value < _PROVEN_LIMIT):
                return None
            literals.append(value.value)
            continue
        if (isinstance(value, BinaryIR) and value.op is BinaryOp.ADD
                and isinstance(value.type, Type) and value.type.integer
                and not value.type.signed):
            if (same_binding(value.left)
                    and isinstance(value.right, LiteralIR) and value.right.value >= 0):
                step += value.right.value
                continue
            if (same_binding(value.right)
                    and isinstance(value.left, LiteralIR) and value.left.value >= 0):
                step += value.left.value
                continue
        return None
    if literals:
        high = max(high, max(literals))
        low = min(low, min(literals))
    exit_high = high + iterations * step
    if exit_high >= _PROVEN_LIMIT:
        return None
    head_high = high + max(iterations - 1, 0) * step
    return low, head_high, exit_high


def _checked_index_fact(node) -> tuple[int, tuple[int, int]] | None:
    """Range a runtime-checked array store proves for its index afterwards.

    The emitter guards the store with ``index < length`` (a failure faults), so
    every statement after the store runs with the index inside ``0..length-1``.
    """
    if not isinstance(node, StoreIR):
        return None
    if node.bounds is not BoundsRule.RUNTIME_CHECKED:
        return None
    index = node.index
    if not (isinstance(index, VarIR) and isinstance(index.type, Type)
            and index.type.integer and not index.type.signed):
        return None
    array_type = node.array.type
    if not (isinstance(array_type, ArrayType) and array_type.length is not None
            and array_type.length > 0):
        return None
    return index.binding.id, (0, array_type.length - 1)


def _head_test_facts(test: ExprIR, facts: dict[int, tuple[int, int]],
                     wrote: set[int]) -> dict[int, tuple[int, int]]:
    """Test range facts at a loop head, for bounds the body does not write.

    A loop test like ``i > 0`` can tighten the counter's own head range once
    the counter has a sound upper end (``_lower_bound_fact`` needs it). The
    bound side of the test, though, must stay constant across iterations: a
    bound that reads a binding the loop writes is not used here.
    """
    if not isinstance(test, CompareIR):
        return {}
    raw = _test_range_facts(test, facts)
    if not raw:
        return {}
    result: dict[int, tuple[int, int]] = {}
    left, right = test.left, test.right
    if isinstance(left, VarIR) and not (_expr_read_bindings(right) & wrote):
        fact = raw.get(left.binding.id)
        if fact is not None:
            result[left.binding.id] = fact
    if isinstance(right, VarIR) and not (_expr_read_bindings(left) & wrote):
        fact = raw.get(right.binding.id)
        if fact is not None:
            result[right.binding.id] = fact
    return result


def _expr_read_bindings(expr: ExprIR) -> set[int]:
    """Every binding an expression reads, including the array a load names."""
    if isinstance(expr, VarIR):
        return {expr.binding.id}
    if isinstance(expr, (ArrayLoadIR, ArrayFieldIR)):
        found = {expr.array.id}
    elif isinstance(expr, FieldIR):
        found = {expr.binding.id}
    else:
        found = set()
    for child in expr.children():
        found |= _expr_read_bindings(child)
    return found


def _loop_invariant_ranges(body: tuple, entry: dict[int, tuple[int, int]],
                           wrote: set[int], test: ExprIR | None = None,
                           iterations: int | None = None,
                           array_writes: frozenset[int] = frozenset()
                           ) -> tuple[dict[int, tuple[int, int]], dict[int, tuple[int, int]]]:
    """Ranges that hold at the start of every loop iteration for written bindings.

    A binding keeps a range when its entry range and every value the loop body
    assigns to it all stay inside one interval; the interval is widened until
    it contains the ranges of every assignment computed under it (a fixpoint).
    When the loop test bounds the binding (``i < 10``), the growing side is
    widened straight to that test bound, so a counting loop settles in one
    step; the test bound holds only at the loop head, so the returned exit
    ranges drop it (the value can leave the test's range on the last write).
    Nothing is guessed: an assignment whose value has no range, or a write that
    is not a ``<set>`` of a plain expression, drops the binding from the result.
    """
    assigned: dict[int, list[ExprIR]] = {}
    unknown: set[int] = set()
    nested: set[int] = set()

    def collect(nodes, depth: int = 0) -> None:
        for node in nodes:
            if isinstance(node, SetIR):
                assigned.setdefault(node.binding.id, []).append(node.value)
                if depth > 0:
                    nested.add(node.binding.id)
            elif isinstance(node, StoreIR):
                if node.array.id in wrote:
                    assigned.setdefault(node.array.id, []).append(node.value)
                    if depth > 0:
                        nested.add(node.array.id)
            elif isinstance(node, InputIR):
                if node.ok is not None:
                    unknown.add(node.ok.id)
            elif isinstance(node, ReadIR):
                unknown.add(node.count.id)
                if node.eof is not None:
                    unknown.add(node.eof.id)
                if node.truncated is not None:
                    unknown.add(node.truncated.id)
            elif isinstance(node, ArrayDeclIR):
                if node.count is not None:
                    unknown.add(node.count.id)
            elif isinstance(node, IfIR):
                collect(node.body, depth)
                collect(node.alternative, depth)
            elif isinstance(node, (RepeatIR, WhileIR)):
                collect(node.body, depth + 1)

    collect(body)
    stable = {key: value for key, value in entry.items() if key not in wrote}
    test_bounds = _test_range_facts(test, stable) if test is not None else {}

    def clip(binding_id: int, interval: tuple[int, int]) -> tuple[int, int] | None:
        raw = test_bounds.get(binding_id)
        if raw is None:
            return interval
        low, high = max(interval[0], raw[0]), min(interval[1], raw[1])
        return (low, high) if low <= high else None

    compared: dict[int, list[int]] = {}

    def collect_expr(expr) -> None:
        if isinstance(expr, CompareIR):
            for side, other in ((expr.left, expr.right), (expr.right, expr.left)):
                if (isinstance(side, VarIR) and isinstance(other, LiteralIR)
                        and 0 <= other.value < _PROVEN_LIMIT):
                    compared.setdefault(side.binding.id, []).append(other.value)
        for child in expr.children():
            collect_expr(child)

    def collect_literals(nodes) -> None:
        for node in nodes:
            if isinstance(node, IfIR):
                collect_expr(node.test)
                collect_literals(node.body)
                collect_literals(node.alternative)
            elif isinstance(node, WhileIR):
                collect_expr(node.test)
                collect_literals(node.body)
            elif isinstance(node, RepeatIR):
                collect_literals(node.body)
            else:
                value = getattr(node, "value", None)
                if isinstance(value, ExprIR):
                    collect_expr(value)
                index = getattr(node, "index", None)
                if isinstance(index, ExprIR):
                    collect_expr(index)

    collect_literals(body)

    ranges: dict[int, tuple[int, int]] = {}
    for binding_id in wrote:
        if (binding_id in entry and binding_id in assigned
                and binding_id not in unknown):
            seed = entry[binding_id]
            for literal in compared.get(binding_id, ()):
                seed = (min(seed[0], literal), max(seed[1], literal))
            clipped = clip(binding_id, seed)
            if clipped is not None:
                ranges[binding_id] = clipped

    def settle() -> tuple[dict[int, tuple[int, int]], dict[int, tuple[int, int]]]:
        settle_ranges = dict(ranges)
        exit_ranges: dict[int, tuple[int, int]] = {
            key: entry[key] for key in settle_ranges}
        for _round in range(4):
            for _ in range(8):
                facts = {key: value for key, value in entry.items() if key not in wrote}
                facts.update(settle_ranges)
                if test is not None:
                    facts.update(_test_relation_facts(test, facts))
                    facts = _merge_facts(
                        facts, _head_test_facts(test, facts, wrote))
                spans: dict[int, list[tuple[int, int] | None]] = {}

                def scan(nodes, local):
                    for node in nodes:
                        if isinstance(node, (LetIR, SetIR)):
                            span = _index_range(node.value, local)
                            local.pop(node.binding.id, None)
                            _drop_relation_facts(local, {node.binding.id})
                            if span is not None:
                                local[node.binding.id] = span
                            if isinstance(node, SetIR) and node.binding.id in wrote:
                                spans.setdefault(node.binding.id, []).append(span)
                        elif isinstance(node, StoreIR):
                            if (node.array.id in array_writes
                                    and isinstance(node.array.type, ArrayType)):
                                span = (_index_range(node.value, local)
                                        if node.value.type == node.array.type.element
                                        else None)
                                spans.setdefault(node.array.id, []).append(span)
                            fact = _checked_index_fact(node)
                            if fact is not None:
                                known = local.get(fact[0])
                                low, high = fact[1]
                                if known is not None:
                                    low, high = max(low, known[0]), min(high, known[1])
                                if low <= high:
                                    local[fact[0]] = (low, high)
                        elif isinstance(node, IfIR):
                            body_local = scan(
                                node.body,
                                _merge_facts(local, _test_range_facts(node.test, local)))
                            alt_local = scan(
                                node.alternative,
                                _merge_facts(local, _negated_test_facts(node.test, local)))
                            body_ends = _always_terminates(node.body)
                            alt_ends = bool(node.alternative) and _always_terminates(node.alternative)
                            if body_ends and not alt_ends:
                                merged = alt_local
                            elif alt_ends and not body_ends:
                                merged = body_local
                            elif body_ends and alt_ends:
                                merged = {}
                            else:
                                merged = {}
                                for key in set(body_local) & set(alt_local):
                                    lo = min(body_local[key][0], alt_local[key][0])
                                    hi = max(body_local[key][1], alt_local[key][1])
                                    if hi < _PROVEN_LIMIT:
                                        merged[key] = (lo, hi)
                            local.clear()
                            local.update(merged)
                        elif isinstance(node, (RepeatIR, WhileIR)):
                            inner_written = _written_bindings((node,))
                            inner_local = {key: value for key, value in local.items()
                                           if key not in inner_written}
                            _drop_relation_facts(inner_local, inner_written)
                            if (isinstance(node, RepeatIR) and node.index is not None
                                    and node.count > 0 and (node.first or 0) >= 0):
                                first = node.first or 0
                                inner_local[node.index.id] = (first, first + node.count - 1)
                            scan(node.body, inner_local)
                            for key in list(local):
                                if key in inner_written:
                                    local.pop(key, None)
                            _drop_relation_facts(local, inner_written)
                        elif isinstance(node, InputIR):
                            if node.ok is not None:
                                local.pop(node.ok.id, None)
                                _drop_relation_facts(local, {node.ok.id})
                        elif isinstance(node, ReadIR):
                            written_ids = {node.count.id}
                            local.pop(node.count.id, None)
                            if node.eof is not None:
                                local.pop(node.eof.id, None)
                                written_ids.add(node.eof.id)
                            if node.truncated is not None:
                                local.pop(node.truncated.id, None)
                                written_ids.add(node.truncated.id)
                            _drop_relation_facts(local, written_ids)
                        elif isinstance(node, ArrayDeclIR):
                            if node.count is not None:
                                local.pop(node.count.id, None)
                                _drop_relation_facts(local, {node.count.id})
                    return local

                scan(body, facts)
                changed: set[int] = set()
                updated: dict[int, tuple[int, int]] = {}
                exits: dict[int, tuple[int, int]] = {}
                for binding_id, interval in settle_ranges.items():
                    spans_here = spans.get(binding_id, ())
                    if any(span is None for span in spans_here):
                        continue
                    # The exit value can be the entry value (zero iterations)
                    # or any value the body assigns, so it is not clipped by
                    # the loop test; only the head range is.
                    low, high = exit_ranges.get(binding_id, entry[binding_id])
                    for span in spans_here:
                        low = min(low, span[0])
                        high = max(high, span[1])
                    if low < 0 or high >= _PROVEN_LIMIT:
                        continue
                    exits[binding_id] = (low, high)
                    head_low, head_high = interval
                    for span in spans_here:
                        head_low = min(head_low, span[0])
                        head_high = max(head_high, span[1])
                    raw = test_bounds.get(binding_id)
                    if raw is not None:
                        head_low = max(head_low, raw[0])
                        head_high = min(head_high, raw[1])
                    if test is not None and head_low <= head_high:
                        refined = _head_test_facts(
                            test, {**stable, binding_id: (head_low, head_high)}, wrote)
                        span_fact = refined.get(binding_id)
                        if span_fact is not None:
                            head_low = max(head_low, span_fact[0])
                            head_high = min(head_high, span_fact[1])
                    if head_low > head_high:
                        continue
                    if (head_low, head_high) != interval:
                        changed.add(binding_id)
                    updated[binding_id] = (head_low, head_high)
                settle_ranges = updated
                exit_ranges = exits
                if not changed:
                    return settle_ranges, exit_ranges
            settle_ranges = {key: value for key, value in settle_ranges.items()
                             if key not in changed}
            exit_ranges = {key: value for key, value in exit_ranges.items()
                           if key in settle_ranges}
            if not settle_ranges:
                return {}, {}
        return settle_ranges, exit_ranges

    head_ranges, exit_ranges = settle()
    if iterations is not None:
        for binding_id in wrote:
            if (binding_id not in entry or binding_id not in assigned
                    or binding_id in unknown or binding_id in nested):
                continue
            bound = _loop_increment_bound(binding_id, assigned[binding_id],
                                          entry[binding_id], iterations)
            if bound is None:
                continue
            low, head_high, exit_high = bound
            current = head_ranges.get(binding_id)
            if current is None:
                head_ranges[binding_id] = (low, head_high)
            else:
                lo, hi = max(current[0], low), min(current[1], head_high)
                if lo <= hi:
                    head_ranges[binding_id] = (lo, hi)
                else:
                    head_ranges.pop(binding_id, None)
            current = exit_ranges.get(binding_id)
            if current is None:
                exit_ranges[binding_id] = (low, exit_high)
            else:
                lo, hi = max(current[0], low), min(current[1], exit_high)
                if lo <= hi:
                    exit_ranges[binding_id] = (lo, hi)
                else:
                    exit_ranges.pop(binding_id, None)
    return head_ranges, exit_ranges


def _has_dynamic_halt(program: ProgramIR) -> bool:
    """True when a Linux program exits through a nested or runtime ``<halt>``.

    A top-level final ``<halt/>`` or decimal ``<halt code="N"/>`` keeps the
    legacy constant exit epilogue byte for byte. Any halt inside a block or a
    function, or a runtime ``code_expr`` (exit status = v & 0xFF), selects the
    dynamic R8-status epilogue.
    """
    def nested(nodes) -> bool:
        for node in nodes:
            if isinstance(node, HaltIR):
                return True
            if isinstance(node, IfIR):
                if nested(node.body) or nested(node.alternative):
                    return True
            elif isinstance(node, (RepeatIR, WhileIR)):
                if nested(node.body):
                    return True
        return False

    last = len(program.entry) - 1
    for position, statement in enumerate(program.entry):
        if isinstance(statement, HaltIR):
            if position != last or statement.code_expr is not None:
                return True
        elif isinstance(statement, IfIR):
            if nested(statement.body) or nested(statement.alternative):
                return True
        elif isinstance(statement, (RepeatIR, WhileIR)):
            if nested(statement.body):
                return True
    return any(nested(function.body) for function in program.functions)


def _always_terminates(statements: tuple) -> bool:
    """True when control cannot fall out of ``statements`` (break/continue/return/halt)."""
    for node in statements:
        if isinstance(node, (BreakIR, ContinueIR, ReturnIR, HaltIR)):
            return True
        if (isinstance(node, IfIR) and node.alternative
                and _always_terminates(node.body)
                and _always_terminates(node.alternative)):
            return True
    return False


def _negated_test_facts(test: ExprIR,
                        facts: dict[int, tuple[int, int]]) -> dict[int, tuple[int, int]]:
    """Ranges a *false* unsigned test proves for the code that follows it.

    This is the fallthrough half of ``_test_range_facts``: when a guard clause
    like ``if (i >= n) { break; }`` does not fall through, the statements after
    it run only with the test false, so ``i`` is in ``0 .. n-1``. The negation
    of an ``or`` holds only when every operand is false, which is the one
    compound shape answered here.
    """
    result: dict[int, tuple[int, int]] = {}
    if isinstance(test, CompareIR):
        operand = _unsigned_operand_type(test)
        if operand is None:
            return result
        op, left, right = test.op, test.left, test.right
        if isinstance(left, VarIR) and left.type == operand:
            bound = _index_range(right, facts)
            if bound is not None:
                interval = None
                if op is CompareOp.GE:      # i >= n false -> i < n
                    interval = (0, bound[1] - 1)
                elif op is CompareOp.GT:    # i > n false -> i <= n
                    interval = (0, bound[1])
                elif op is CompareOp.LT:    # i < n false -> i >= n
                    interval = _lower_bound_fact(bound[0], operand,
                                                 facts.get(left.binding.id))
                elif op is CompareOp.LE:    # i <= n false -> i > n
                    interval = _lower_bound_fact(bound[0] + 1, operand,
                                                 facts.get(left.binding.id))
                elif op is CompareOp.EQ and bound[0] == bound[1]:
                    value = bound[0]
                    known = facts.get(left.binding.id)
                    if known is None:
                        return result
                    if value == known[0] and known[0] < known[1]:
                        interval = (known[0] + 1, known[1])
                    elif value == known[1] and known[0] < known[1]:
                        interval = (known[0], known[1] - 1)
                if interval is not None and 0 <= interval[0] <= interval[1] < _PROVEN_LIMIT:
                    result[left.binding.id] = interval
        elif isinstance(right, VarIR) and right.type == operand:
            bound = _index_range(left, facts)
            if bound is not None:
                interval = None
                if op is CompareOp.LE:      # n <= i false -> i < n
                    interval = (0, bound[1] - 1)
                elif op is CompareOp.LT:    # n < i false -> i <= n
                    interval = (0, bound[1])
                elif op is CompareOp.GE:    # n >= i false -> i > n
                    interval = _lower_bound_fact(bound[0] + 1, operand,
                                                 facts.get(right.binding.id))
                elif op is CompareOp.GT:    # n > i false -> i >= n
                    interval = _lower_bound_fact(bound[0], operand,
                                                 facts.get(right.binding.id))
                elif op is CompareOp.EQ and bound[0] == bound[1]:
                    value = bound[0]
                    known = facts.get(right.binding.id)
                    if known is None:
                        return result
                    if value == known[0] and known[0] < known[1]:
                        interval = (known[0] + 1, known[1])
                    elif value == known[1] and known[0] < known[1]:
                        interval = (known[0], known[1] - 1)
                if interval is not None and 0 <= interval[0] <= interval[1] < _PROVEN_LIMIT:
                    result[right.binding.id] = interval
    elif isinstance(test, BoolOpIR) and test.op is BoolOpKind.OR:
        for operand in test.operands:
            result = _merge_facts(result, _negated_test_facts(operand, facts))
    return result


def _test_holds(test: ExprIR, facts: dict[int, tuple[int, int]]) -> bool:
    """True when the interval facts prove an unsigned comparison test true."""
    if isinstance(test, CompareIR):
        left = _index_range(test.left, facts)
        right = _index_range(test.right, facts)
        if left is None or right is None:
            return False
        op = test.op
        if op is CompareOp.EQ:
            return left[0] == left[1] == right[0] == right[1]
        if op is CompareOp.NE:
            return left[1] < right[0] or right[1] < left[0]
        if op is CompareOp.LT:
            return left[1] < right[0]
        if op is CompareOp.LE:
            return left[1] <= right[0]
        if op is CompareOp.GT:
            return left[0] > right[1]
        if op is CompareOp.GE:
            return left[0] >= right[1]
        return False
    if isinstance(test, BoolOpIR):
        if test.op is BoolOpKind.OR:
            return any(_test_holds(operand, facts) for operand in test.operands)
        if test.op is BoolOpKind.AND:
            return all(_test_holds(operand, facts) for operand in test.operands)
    return False


def _test_truth(test: ExprIR, facts: dict[int, tuple[int, int]]) -> bool | None:
    """Constant truth of an unsigned comparison test under interval facts.

    Returns True/False only when the carried ranges decide every branch of the
    test. A CompareIR operand without a range (a call, an unprovable load, a
    signed value) leaves the answer open, and so does any other expression
    shape, so a caller never drops a test whose evaluation could fault or be
    observed. ``_index_range`` certifies each operand it answers is total.
    """
    if isinstance(test, CompareIR):
        if _unsigned_operand_type(test) is None:
            return None
        left = _index_range(test.left, facts)
        right = _index_range(test.right, facts)
        if left is None or right is None:
            return None
        op = test.op
        if op is CompareOp.EQ:
            if left[0] == left[1] == right[0] == right[1]:
                return True
            if left[1] < right[0] or right[1] < left[0]:
                return False
            return None
        if op is CompareOp.NE:
            if left[1] < right[0] or right[1] < left[0]:
                return True
            if left[0] == left[1] == right[0] == right[1]:
                return False
            return None
        if op is CompareOp.LT:
            if left[1] < right[0]:
                return True
            if left[0] >= right[1]:
                return False
            return None
        if op is CompareOp.LE:
            if left[1] <= right[0]:
                return True
            if left[0] > right[1]:
                return False
            return None
        if op is CompareOp.GT:
            if left[0] > right[1]:
                return True
            if left[1] <= right[0]:
                return False
            return None
        if op is CompareOp.GE:
            if left[0] >= right[1]:
                return True
            if left[1] < right[0]:
                return False
            return None
        return None
    if isinstance(test, NotIR):
        inner = _test_truth(test.operand, facts)
        return None if inner is None else not inner
    if isinstance(test, BoolOpIR):
        # Follow the language's short-circuit order: an operand is only skipped
        # once an earlier one has decided the result, so an unknown operand
        # before that point (which could fault) keeps the test open.
        for operand in test.operands:
            value = _test_truth(operand, facts)
            if value is None:
                return None
            if test.op is BoolOpKind.AND and value is False:
                return False
            if test.op is BoolOpKind.OR and value is True:
                return True
        return test.op is BoolOpKind.AND
    return None


def _expr_bindings(expr: ExprIR) -> set[int]:
    """Every binding an expression reads."""
    if isinstance(expr, VarIR):
        return {expr.binding.id}
    found: set[int] = set()
    for child in expr.children():
        found |= _expr_bindings(child)
    return found


def _apply_implications(facts: dict[int, tuple[int, int]],
                        implications: list) -> dict[int, tuple[int, int]]:
    """Intersect in the facts of every implication whose condition now holds."""
    if not implications:
        return facts
    result = dict(facts)
    for _ in range(4):
        changed = False
        for condition, implied, _writes in implications:
            if not _test_holds(condition, result):
                continue
            for key, interval in implied.items():
                known = result.get(key)
                if known is None:
                    result[key] = interval
                    changed = True
                else:
                    low, high = max(known[0], interval[0]), min(known[1], interval[1])
                    if low <= high and (low, high) != known:
                        result[key] = (low, high)
                        changed = True
        if not changed:
            break
    return result


def _filter_implications(implications: list, written: set[int]) -> list:
    """Drop implications a write invalidates.

    A write to a binding the condition reads invalidates the whole
    implication; a write to a binding it constrains only drops that one
    implied fact, because the other facts stay true for the values they name.
    """
    if not implications or not written:
        return implications
    kept: list = []
    for condition, implied, reads in implications:
        if reads & written:
            continue
        remaining = {}
        for key, interval in implied.items():
            if isinstance(key, tuple):
                if key[0] == "diff" and (key[1] in written or key[2] in written):
                    continue
            elif key in written:
                continue
            remaining[key] = interval
        if remaining:
            kept.append((condition, remaining, reads))
    return kept


def _clone_ir_tree(node):
    """Deep-copy one IR statement or expression with fresh object identities.

    Bindings are shared on purpose: a versioned loop copy declares no binding
    of its own, so every name resolves to the same declaration while each node
    gets its own identity for the provenance sets keyed by ``id(node)``.
    """
    if not isinstance(node, (ExprIR, StmtIR)):
        return node
    changes = {}
    for name in node.__dataclass_fields__:
        value = getattr(node, name)
        if isinstance(value, (ExprIR, StmtIR)):
            changes[name] = _clone_ir_tree(value)
        elif (isinstance(value, tuple) and value
              and all(isinstance(item, (ExprIR, StmtIR)) for item in value)):
            changes[name] = tuple(_clone_ir_tree(item) for item in value)
    return _replace_ir(node, **changes)


def _loop_bound_index_scale(index: ExprIR, binding_id: int) -> int | None:
    """The scale ``D`` when ``index`` is ``v``, ``v / D`` or ``v >> s`` (D=2**s)."""
    if isinstance(index, VarIR):
        return 1 if index.binding.id == binding_id else None
    if not (isinstance(index, BinaryIR)
            and index.op in (BinaryOp.DIV, BinaryOp.SHR)
            and isinstance(index.left, VarIR)
            and index.left.binding.id == binding_id
            and isinstance(index.right, LiteralIR)):
        return None
    type_ = index.type
    if not (isinstance(type_, Type) and type_.integer and not type_.signed):
        return None
    if index.op is BinaryOp.DIV:
        divisor = index.right.value
        return divisor if 0 < divisor < _PROVEN_LIMIT else None
    shift = index.right.value
    if not 0 <= shift < type_.width:
        return None
    scale = 1 << shift
    return scale if scale < _PROVEN_LIMIT else None


def _loop_test_upper_bound(test: ExprIR, wrote: set[int]):
    """``(v, bound, inclusive)`` when an unsigned test caps ``v`` at a stable variable.

    ``v <= bound`` is inclusive (max ``bound``) and ``v < bound`` exclusive
    (max ``bound - 1``), with both sides the test's unsigned operand type and
    ``bound`` free of loop writes. Only a variable on the left is answered,
    matching the interval rules' own ``test`` fact shape.
    """
    if not isinstance(test, CompareIR):
        return None
    operand = _unsigned_operand_type(test)
    if operand is None:
        return None
    v, bound = test.left, test.right
    if not (isinstance(v, VarIR) and isinstance(bound, VarIR)
            and v.type == operand and bound.type == operand
            and bound.binding.id not in wrote
            and bound.binding.id != v.binding.id):
        return None
    if test.op is CompareOp.LE:
        return (v, bound, True)
    if test.op is CompareOp.LT:
        return (v, bound, False)
    return None


def _leaf_loop_body(nodes) -> bool:
    """True for a loop body with no nested loop, declaration or call.

    Every expression slot of the leaf statements (``<set>`` value, ``<store>``
    index and value, ``<if>`` test) must be call-free too, so cloning the loop
    into a fast copy never duplicates a function call.
    """
    for node in nodes:
        if isinstance(node, SetIR):
            if not _call_free_expr(node.value):
                return False
            continue
        if isinstance(node, StoreIR):
            if not (_call_free_expr(node.index) and _call_free_expr(node.value)):
                return False
            continue
        if isinstance(node, (BreakIR, ContinueIR)):
            continue
        if isinstance(node, IfIR):
            if not _call_free_expr(node.test):
                return False
            if not _leaf_loop_body(node.body) or not _leaf_loop_body(node.alternative):
                return False
            continue
        return False
    return True


def _guarded_accesses_before_write(nodes, variable_id: int) -> list[ExprIR | StmtIR]:
    """Runtime-checked accesses reached before the loop body rewrites ``v``.

    The loop-head cap on ``v`` only holds until the body assigns it, so only
    accesses textually ahead of the first ``<set>`` to ``v`` can use it. The
    walk is conservative: an unknown statement or a write ends the scan, and a
    ``<break/>`` or ``<continue/>`` ends the current block because the rest of
    that block is unreachable.
    """
    found: list = []
    stopped = False

    def scan_expr(expr: ExprIR) -> None:
        nonlocal stopped
        if stopped or expr is None:
            return
        if (isinstance(expr, (ArrayLoadIR, ArrayFieldIR))
                and expr.bounds is BoundsRule.RUNTIME_CHECKED):
            found.append(expr)
        for child in expr.children():
            scan_expr(child)

    def scan(nodes) -> None:
        nonlocal stopped
        for node in nodes:
            if stopped:
                return
            if isinstance(node, SetIR):
                if node.binding.id == variable_id:
                    stopped = True
                    return
                scan_expr(node.value)
            elif isinstance(node, StoreIR):
                if node.bounds is BoundsRule.RUNTIME_CHECKED:
                    found.append(node)
                scan_expr(node.index)
                scan_expr(node.value)
            elif isinstance(node, IfIR):
                scan_expr(node.test)
                scan(node.body)
                scan(node.alternative)
            elif isinstance(node, (BreakIR, ContinueIR)):
                # Statements after an unconditional jump in this block are
                # unreachable; sibling branches and outer blocks still scan.
                return
            else:
                stopped = True
                return

    scan(nodes)
    return found


def _versioned_loop_candidate(node: WhileIR):
    """A guard-wrapped fast/slow loop pair for one bounded leaf loop, or None.

    When an unsigned loop test caps a written variable ``v`` at a stable
    variable ``B`` and a runtime-checked array access inside the loop indexes
    with ``v``, ``v / D`` or ``v >> s``, the access is provably in range for
    every iteration whose ``v`` stays below ``D * length``. Checking
    ``B < D * length`` once before the loop (``D * length + 1`` for an
    exclusive test) lets a second copy of the loop drop that bounds guard; the
    original copy stays as the fallback, so an input large enough to go out of
    range still faults at the same iteration with the same exit status.

    Returns ``(if_node, fast_loop)`` where the fast copy is a fresh clone, or
    None when no access is predicted to become unguarded. Only loops that
    declare no binding of their own qualify, so the clone shares bindings.
    """
    if not _leaf_loop_body(node.body):
        return None
    wrote = _written_bindings(node.body)
    stored = _stored_array_bindings(node.body)
    capped = _loop_test_upper_bound(node.test, wrote | stored)
    if capped is None:
        return None
    variable, bound, inclusive = capped
    if variable.binding.id not in wrote:
        return None
    accesses = _guarded_accesses_before_write(node.body, variable.binding.id)
    if not accesses:
        return None
    width_max = (1 << variable.type.width) - 1
    for access in accesses:
        array_type = access.array.type
        if not (isinstance(array_type, ArrayType)
                and array_type.length is not None and array_type.length > 0):
            continue
        scale = _loop_bound_index_scale(access.index, variable.binding.id)
        if scale is None:
            continue
        length = array_type.length
        product = scale * length
        threshold = product if inclusive else product + 1
        if not (1 <= threshold < _PROVEN_LIMIT) or threshold > width_max:
            continue
        # Predict what the guard and loop test will prove in the fast copy: the
        # guard narrows B to 0..threshold-1, the loop test caps v at B (or B-1),
        # and the scaled index must then lie below the array length.
        capped_fact = _test_range_facts(node.test, {bound.binding.id: (0, threshold - 1)})
        variable_span = capped_fact.get(variable.binding.id)
        if variable_span is None:
            continue
        index_span = _index_range(access.index, {variable.binding.id: variable_span})
        if index_span is None or index_span[0] < 0 or index_span[1] >= length:
            continue
        guard = CompareIR(type=Type.BOOL, pos=node.pos, op=CompareOp.LT,
                          left=bound,
                          right=LiteralIR(bound.type, node.pos, threshold),
                          operand_type=bound.type)
        fast = _clone_ir_tree(node)
        if_node = IfIR(pos=node.pos, scope=node.scope, weight=node.weight,
                       test=guard, body=(fast,), alternative=(node,))
        return if_node, fast
    return None


def _version_bounded_loops(statements: tuple) -> tuple[tuple, frozenset[int]]:
    """Rewrite qualifying loops into ``if (bound < threshold) fast else slow``.

    Returns the rewritten statements and the identities of the fast loop copies
    (the only loops whose head facts absorb the loop test's cap on a written
    variable). Everything else keeps its original nodes and identity.
    """
    fast_loops: set[int] = set()

    def walk(nodes):
        out: list = []
        changed = False
        for node in nodes:
            if isinstance(node, IfIR):
                body = walk(node.body)
                alternative = walk(node.alternative)
                if body is not node.body or alternative is not node.alternative:
                    node = _replace_ir(node, body=body, alternative=alternative)
                    changed = True
                out.append(node)
            elif isinstance(node, RepeatIR):
                body = walk(node.body)
                if body is not node.body:
                    node = _replace_ir(node, body=body)
                    changed = True
                out.append(node)
            elif isinstance(node, WhileIR):
                body = walk(node.body)
                if body is not node.body:
                    node = _replace_ir(node, body=body)
                    changed = True
                candidate = _versioned_loop_candidate(node)
                if candidate is None:
                    out.append(node)
                else:
                    if_node, fast = candidate
                    fast_loops.add(id(fast))
                    out.append(if_node)
                    changed = True
            else:
                out.append(node)
        return tuple(out) if changed else nodes

    rewritten = walk(statements)
    return rewritten, frozenset(fast_loops)


def _proven_array_bounds(statements: tuple,
                         shifts: set[int] | None = None,
                         exact_u32: set[int] | None = None,
                         proven_loop_counters: set[int] | None = None
                         ) -> tuple[tuple, frozenset[int]]:
    """Tag array accesses whose unsigned index is provably below the length.

    Returns the rewritten statements and the identities of the accesses that
    keep ``BoundsRule.RUNTIME_CHECKED`` (so the emitter still reasons about the
    index register) even though the check can never fire. An access the proof
    pins to a single value is rewritten to a literal index with
    ``BoundsRule.STATIC_IN_RANGE``, which also lets the existing static element
    home keep it in a register. Accesses the proof cannot reach are returned
    unchanged, check and all.

    N2.77 lets the same facts prune an unsigned conditional test: a test the
    intervals settle false keeps only its fallthrough and its negated facts, a
    test settled true is flattened so its body always runs and its alternative
    disappears, and an open, signed or possibly faulting operand leaves the
    branch unchanged. In ``tiny-cpu`` the literal ``code`` array's value hull
    tops out at 25,092, which decides ``word > 65535`` false; the narrowed
    ``op`` range then removes ``op > 7`` and the unreachable last switch case.

    N2.79 adds loop versioning: ``_version_bounded_loops`` first wraps a
    bounded leaf loop whose access becomes provable under a narrower stable
    bound in an entry guard, with a cloned fast loop (whose access proof drops
    the per-iteration guard) and the original slow loop (which keeps it).
    """
    statements, versioned_fast_loops = _version_bounded_loops(statements)
    unguarded: set[int] = set()
    trackable = _trackable_arrays(statements)
    poisoned: set[int] = set()

    def note_exact_u32(expr: ExprIR, facts: dict[int, tuple[int, int]]) -> None:
        """Record an unsigned 32-bit value the analysis proves fits in 31 bits.

        The 64-bit computation then leaves every bit above bit 31 clear, so the
        trailing ``MOV EAX, EAX`` normalization cannot change the value.
        """
        if exact_u32 is None:
            return
        type_ = expr.type
        if not (isinstance(type_, Type) and type_.integer
                and type_.width == 32 and not type_.signed):
            return
        if not isinstance(expr, (BinaryIR, ConvertIR)):
            return
        span = _index_range(expr, facts)
        if span is not None and span[1] < (1 << 32):
            exact_u32.add(id(expr))

    def prove(node, index, facts, *, literal_ok: bool):
        if node.bounds is not BoundsRule.RUNTIME_CHECKED:
            return node
        limit = node.array.type.length
        if limit is None:
            return node
        interval = _index_range(index, facts)
        if interval is None or interval[0] < 0 or interval[1] >= limit:
            return node
        if literal_ok and interval[0] == interval[1]:
            return _replace_ir(node, index=LiteralIR(index.type, index.pos, interval[0]),
                               bounds=BoundsRule.STATIC_IN_RANGE)
        unguarded.add(id(node))
        return node

    def rewrite_expr(expr: ExprIR, facts: dict[int, tuple[int, int]]) -> ExprIR:
        if isinstance(expr, ArrayLoadIR):
            index = rewrite_expr(expr.index, facts)
            node = expr if index is expr.index else _replace_ir(expr, index=index)
            return prove(node, index, facts, literal_ok=True)
        if isinstance(expr, ArrayFieldIR):
            index = rewrite_expr(expr.index, facts)
            node = expr if index is expr.index else _replace_ir(expr, index=index)
            return prove(node, index, facts, literal_ok=False)
        children = expr.children()
        if not children:
            return expr
        if isinstance(expr, BinaryIR):
            left, right = rewrite_expr(expr.left, facts), rewrite_expr(expr.right, facts)
            if left is not expr.left or right is not expr.right:
                expr = _replace_ir(expr, left=left, right=right)
            if shifts is not None and expr.op in (BinaryOp.SHL, BinaryOp.SHR):
                span = _index_range(right, facts)
                if span is not None and span[1] < expr.type.width:
                    shifts.add(id(expr))
            note_exact_u32(expr, facts)
            return expr
        if isinstance(expr, CompareIR):
            left, right = rewrite_expr(expr.left, facts), rewrite_expr(expr.right, facts)
            if left is expr.left and right is expr.right:
                return expr
            return _replace_ir(expr, left=left, right=right)
        if isinstance(expr, ConvertIR):
            argument = rewrite_expr(expr.argument, facts)
            if argument is not expr.argument:
                expr = _replace_ir(expr, argument=argument)
            note_exact_u32(expr, facts)
            return expr
        if isinstance(expr, UnaryIR):
            operand = rewrite_expr(expr.operand, facts)
            return expr if operand is expr.operand else _replace_ir(expr, operand=operand)
        if isinstance(expr, NotIR):
            operand = rewrite_expr(expr.operand, facts)
            return expr if operand is expr.operand else _replace_ir(expr, operand=operand)
        if isinstance(expr, BoolOpIR):
            operands = tuple(rewrite_expr(child, facts) for child in expr.operands)
            if all(new is old for new, old in zip(operands, expr.operands)):
                return expr
            return _replace_ir(expr, operands=operands)
        if isinstance(expr, CallIR):
            args = tuple(rewrite_expr(child, facts) for child in expr.args)
            if all(new is old for new, old in zip(args, expr.args)):
                return expr
            return _replace_ir(expr, args=args)
        return expr                             # pragma: no cover - unknown node

    def rewrite(nodes, facts: dict[int, tuple[int, int]],
                exit_facts: dict[int, tuple[int, int]] | None = None,
                implications: tuple = ()) -> tuple:
        current = dict(facts)
        impls = list(implications)
        out: list = []
        for node in nodes:
            if isinstance(node, (LetIR, SetIR)):
                value = rewrite_expr(node.value, current)
                if value is not node.value:
                    node = _replace_ir(node, value=value)
                # A ``<set>`` is read against the value it replaces (``i = i+1``
                # keeps counting from the range it had), a ``<let>`` starts a
                # fresh binding. Either way the binding only keeps a range this
                # analysis can still prove for it.
                interval = _index_range(value, current)
                current.pop(node.binding.id, None)
                _drop_relation_facts(current, {node.binding.id})
                if interval is not None:
                    current[node.binding.id] = interval
                impls = _filter_implications(impls, {node.binding.id})
                out.append(node)
            elif isinstance(node, (StoreIR, ArraySetFieldIR)):
                index = rewrite_expr(node.index, current)
                value = rewrite_expr(node.value, current)
                if index is not node.index or value is not node.value:
                    node = _replace_ir(node, index=index, value=value)
                out.append(prove(node, index, current,
                                 literal_ok=isinstance(node, StoreIR)))
                if isinstance(node, StoreIR) and node.array.id in trackable:
                    element = node.array.type.element
                    span = (_index_range(value, current)
                            if node.value.type == element else None)
                    if span is None:
                        current.pop(node.array.id, None)
                        poisoned.add(node.array.id)
                    elif node.array.id not in poisoned:
                        known = current.get(node.array.id)
                        if known is None:
                            current[node.array.id] = span
                        else:
                            current[node.array.id] = (
                                min(known[0], span[0]), max(known[1], span[1]))
            elif isinstance(node, IfIR):
                test = rewrite_expr(node.test, current)
                truth = _test_truth(test, current)
                if truth is False:
                    # The carried ranges decide the guard false: only the
                    # fallthrough can run, so keep it and its negated facts.
                    alt_start = _merge_facts(current, _negated_test_facts(test, current))
                    alt_start = _apply_implications(alt_start, impls)
                    alt_exit: dict[int, tuple[int, int]] = {}
                    alternative = rewrite(node.alternative, alt_start, alt_exit,
                                          tuple(impls))
                    written_here = _written_bindings(node.alternative)
                    current = ({} if node.alternative
                               and _always_terminates(node.alternative) else alt_exit)
                    impls = _filter_implications(impls, written_here)
                    out.extend(alternative)
                    continue
                if truth is True:
                    # The ranges decide the guard true: the body always runs
                    # and the alternative is unreachable.
                    body_start = _merge_facts(current, _test_range_facts(test, current))
                    body_start = _apply_implications(body_start, impls)
                    body_exit: dict[int, tuple[int, int]] = {}
                    body = rewrite(node.body, body_start, body_exit, tuple(impls))
                    body_ends = _always_terminates(node.body)
                    written_here = _written_bindings(node.body)
                    if not body_ends and node.body and body_exit:
                        impls.append((test,
                                      {key: value for key, value in body_exit.items()
                                       if not isinstance(key, tuple)},
                                      _expr_bindings(test)))
                    impls = _filter_implications(impls, written_here)
                    current = {} if body_ends else body_exit
                    out.extend(body)
                    continue
                body_exit: dict[int, tuple[int, int]] = {}
                body_start = _merge_facts(current, _test_range_facts(test, current))
                body = rewrite(node.body, _apply_implications(body_start, impls),
                               body_exit, tuple(impls))
                alt_exit: dict[int, tuple[int, int]] = {}
                alt_start = _merge_facts(current, _negated_test_facts(test, current))
                alternative = rewrite(
                    node.alternative, _apply_implications(alt_start, impls),
                    alt_exit, tuple(impls))
                body_ends = _always_terminates(node.body)
                alt_ends = bool(node.alternative) and _always_terminates(node.alternative)
                if body_ends and not node.alternative:
                    # A guard clause that breaks/returns: the code after it
                    # runs only with the test false.
                    current = _merge_facts(current, _negated_test_facts(test, current))
                    current = _apply_implications(current, impls)
                elif body_ends and alt_ends:
                    current = {}
                elif body_ends:
                    current = alt_exit
                elif alt_ends:
                    current = body_exit
                else:
                    # Either branch can continue: a binding keeps only a range
                    # that both exits agree on (the hull of the two intervals).
                    merged: dict[int, tuple[int, int]] = {}
                    for binding_id in set(body_exit) & set(alt_exit):
                        low = min(body_exit[binding_id][0], alt_exit[binding_id][0])
                        high = max(body_exit[binding_id][1], alt_exit[binding_id][1])
                        if high < _PROVEN_LIMIT:
                            merged[binding_id] = (low, high)
                    current = merged
                written_here = (_written_bindings(node.body)
                                | _written_bindings(node.alternative))
                impls = _filter_implications(impls, written_here)
                if not body_ends and node.body and body_exit:
                    # A conditional guard inside this branch: whenever the test
                    # holds and the branch completes normally, the exit facts
                    # hold. Later a test that proves the condition true (a
                    # switch case) re-applies them.
                    impls.append((test,
                                  {key: value for key, value in body_exit.items()
                                   if not isinstance(key, tuple)},
                                  _expr_bindings(test)))
                if test is not node.test or body != node.body or alternative != node.alternative:
                    node = _replace_ir(node, test=test, body=body, alternative=alternative)
                out.append(node)
            elif isinstance(node, RepeatIR):
                wrote = _written_bindings(node.body)
                stored = _stored_array_bindings(node.body)
                loop_wrote = wrote | stored
                first = node.first or 0
                entry = current
                if node.index is not None and node.count > 0 and first >= 0:
                    entry = dict(current)
                    entry[node.index.id] = (first, first + node.count - 1)
                head_ranges, exit_ranges = _loop_invariant_ranges(
                    node.body, entry, loop_wrote, None,
                    _loop_iteration_cap(node, current, current),
                    frozenset(stored))
                inner = {key: value for key, value in entry.items()
                         if key not in loop_wrote}
                _drop_relation_facts(inner, loop_wrote)
                inner.update(head_ranges)
                if node.index is not None and node.count > 0 and first >= 0:
                    inner[node.index.id] = (first, first + node.count - 1)
                inner = _apply_implications(inner, impls)
                body = rewrite(node.body, inner, None, tuple(impls))
                for binding_id in loop_wrote:
                    current.pop(binding_id, None)
                _drop_relation_facts(current, loop_wrote)
                current.update(exit_ranges)
                impls = _filter_implications(impls, wrote)
                if body != node.body:
                    node = _replace_ir(node, body=body)
                out.append(node)
            elif isinstance(node, WhileIR):
                wrote = _written_bindings(node.body)
                stored = _stored_array_bindings(node.body)
                loop_wrote = wrote | stored
                stable = {key: value for key, value in current.items()
                          if key not in loop_wrote}
                _drop_relation_facts(stable, loop_wrote)
                derived_cap = _loop_test_iteration_cap(node, stable, current)
                head_ranges, exit_ranges = _loop_invariant_ranges(
                    node.body, current, loop_wrote, node.test,
                    _loop_iteration_cap(node, stable, current), frozenset(stored))
                if derived_cap is None and head_ranges:
                    # The test's bound may be a binding the body writes (an
                    # append-only tail): its loop-head range answers the bound.
                    # That range must not rest on this loop's own max= counter
                    # (a circular argument), so it is re-derived without the
                    # counter's iteration cap.
                    free_head, _ = _loop_invariant_ranges(
                        node.body, current, loop_wrote, node.test, None,
                        frozenset(stored))
                    if free_head:
                        derived_cap = _loop_test_iteration_cap(
                            node, stable, current,
                            bound_facts={**stable, **free_head})
                counter_proven = False
                if (proven_loop_counters is not None
                        and derived_cap is not None
                        and node.max_iterations is not None
                        and 0 < node.max_iterations < _PROVEN_LIMIT
                        and (derived_cap < node.max_iterations
                             or (derived_cap == node.max_iterations
                                 and _test_is_pure(node.test)))
                        and isinstance(node.test, CompareIR)
                        and isinstance(node.test.left, VarIR)
                        and isinstance(node.test.left.type, Type)
                        and node.test.left.type.integer
                        and not node.test.left.type.signed
                        and node.test.operand_type == node.test.left.type):
                    # N2.51 probe: the loop test already stops the loop
                    # within ``derived_cap`` iterations, at or below the
                    # hidden ``max=`` counter, so the counter can never fire
                    # and the test is evaluated at the same points (a pure
                    # test may also be evaluated one extra time, which cannot
                    # fault or be observed).
                    counter_proven = True
                inner = {key: value for key, value in current.items()
                         if key not in loop_wrote}
                _drop_relation_facts(inner, loop_wrote)
                inner.update(head_ranges)
                if id(node) in versioned_fast_loops:
                    # N2.79: the entry guard narrowed the loop's stable bound;
                    # the loop test itself now caps the written variable at the
                    # loop head even when it had no entry interval to settle from.
                    inner = _merge_facts(inner, _head_test_facts(node.test, inner, wrote))
                inner = _apply_implications(inner, impls)
                # N2.83: the guard is evaluated at every loop head -- at entry
                # and after each body write -- so it may use only the facts
                # that hold there. Rewriting it with the pre-loop ``current``
                # facts pinned an array/bytes index written by the body to its
                # entry value (a literal index with a static bounds rule).
                test = rewrite_expr(node.test, inner)
                inner.update(_test_relation_facts(test, inner))
                body = rewrite(node.body, inner, None, tuple(impls))
                for binding_id in loop_wrote:
                    current.pop(binding_id, None)
                _drop_relation_facts(current, loop_wrote)
                current.update(exit_ranges)
                impls = _filter_implications(impls, wrote)
                if test is not node.test or body != node.body:
                    node = _replace_ir(node, test=test, body=body)
                if counter_proven:
                    proven_loop_counters.add(id(node))
                out.append(node)
            elif isinstance(node, (PrintValueIR, ReturnIR, SetFieldIR, CallStmtIR)):
                if node.value is None:
                    out.append(node)
                else:
                    value = rewrite_expr(node.value, current)
                    out.append(node if value is node.value else _replace_ir(node, value=value))
            elif isinstance(node, HaltIR):
                if node.code_expr is None:
                    out.append(node)
                else:
                    value = rewrite_expr(node.code_expr, current)
                    out.append(node if value is node.code_expr
                               else _replace_ir(node, code_expr=value))
            elif isinstance(node, InputIR):
                # <input ok="flag"> overwrites the flag with a runtime value, so
                # no earlier interval fact about it survives.
                if node.ok is not None:
                    current.pop(node.ok.id, None)
                    _drop_relation_facts(current, {node.ok.id})
                    impls = _filter_implications(impls, {node.ok.id})
                out.append(node)
            elif isinstance(node, ReadIR):
                # <read> overwrites count, eof and truncated with runtime
                # values, so no earlier interval fact about them survives it.
                current.pop(node.count.id, None)
                _drop_relation_facts(current, {node.count.id})
                impls = _filter_implications(impls, {node.count.id})
                if node.eof is not None:
                    current.pop(node.eof.id, None)
                    _drop_relation_facts(current, {node.eof.id})
                    impls = _filter_implications(impls, {node.eof.id})
                if node.truncated is not None:
                    current.pop(node.truncated.id, None)
                    _drop_relation_facts(current, {node.truncated.id})
                    impls = _filter_implications(impls, {node.truncated.id})
                out.append(node)
            elif isinstance(node, ArrayDeclIR):
                # A bytes let with count="n" overwrites its target with the
                # literal byte length, so no earlier interval fact survives.
                if node.count is not None:
                    current.pop(node.count.id, None)
                    _drop_relation_facts(current, {node.count.id})
                    impls = [item for item in impls if node.count.id not in item[2]]
                if node.binding.id in trackable:
                    current[node.binding.id] = (0, 0)
                out.append(node)
            else:
                out.append(node)
        if exit_facts is not None:
            exit_facts.update(current)
        return tuple(out)

    rewritten = rewrite(statements, {})
    return rewritten, frozenset(unguarded)


def _select_pure(expr: ExprIR) -> bool:
    """True for a scalar expression that cannot fault, call or branch.

    Used by the N2.11 branchless select, which evaluates *both* arms of an
    ``<if>``: that is only unobservable when neither arm can raise a fault, call
    a function, or read memory whose bounds are checked at run time. Everything
    admitted here lowers through RAX/RCX only, so the two parked values stay in
    RDX/R8 untouched.
    """
    if isinstance(expr, LiteralIR):
        return True
    if isinstance(expr, VarIR):
        return isinstance(expr.binding.type, Type)
    if isinstance(expr, (ConvertIR, UnaryIR)):
        return all(_select_pure(child) for child in expr.children())
    if isinstance(expr, BinaryIR):
        if expr.op in _BINARY_ALU or expr.op is BinaryOp.MUL:
            return all(_select_pure(child) for child in expr.children())
        if expr.op in (BinaryOp.SHL, BinaryOp.SHR):
            return _select_pure(expr.left) and isinstance(expr.right, LiteralIR)
    return False


def _select_branchless_test(expr: ExprIR) -> bool:
    """True for a condition this backend can leave in the flags, without a jump."""
    return _bool_bit_registers(expr) is not None


def _bool_bit_registers(expr: ExprIR) -> int | None:
    """Byte registers a branchless boolean tree needs at once, or None (N2.13).

    A leaf comparison needs one (its 0/1 result), a negation needs what its
    operand needs, and an ``and``/``or`` node needs one more than its widest
    operand after the first: the first operand is accumulated straight into the
    result byte, every later one is materialised in its own byte and folded in
    with a single ``AND``/``OR``. ``None`` means some leaf is not a pure
    comparison, so the tree is not a candidate at all.
    """
    if isinstance(expr, CompareIR):
        return 1 if (_select_pure(expr.left) and _select_pure(expr.right)) else None
    if isinstance(expr, NotIR):
        return _bool_bit_registers(expr.operand)
    if isinstance(expr, BoolOpIR) and expr.operands:
        need = 0
        for position, operand in enumerate(expr.operands):
            width = _bool_bit_registers(operand)
            if width is None:
                return None
            need = max(need, width + (0 if position == 0 else 1))
        return need
    return None


# Byte registers a branchless boolean tree may accumulate in. RDX and R8 park
# the two select arms and RAX/RCX are the emitter's own scratch, so a condition
# needs a register none of those can be. The order is fixed, and
# ``_select_scratch`` drops every register the frame already keeps a value in.
# Caller-saved only: the frame saves just the callee-saved registers it keeps a
# home in, and a home is never spare, so a callee-saved byte scratch would
# silently overwrite the caller's value.
SELECT_BYTE_SCRATCH = (R9, R10, R11, RSI, RDI)

# Caller-saved scratch registers for a branchless conditional increment. Only
# the caller-saved set is considered, so a function that does not already save
# a callee-saved register never clobbers its caller's home.
COND_INCREMENT_SCRATCH = (R9, R10, R11, RSI, RDI)

# Caller-saved scratch for the unsigned constant modulo form, which keeps the
# dividend alive across MUL without a PUSH/POP pair. Caller-saved only for the
# same ABI reason; ``_CodeGen._scratch_busy`` adds registers a surrounding
# lowering (a branchless select, an inline call's already-loaded arguments)
# is holding across this expression.
MAGIC_MOD_SCRATCH = (R8, R9, R10, R11, RSI, RDI)


def _uses_arg_input(program: ProgramIR) -> bool:
    """True when the program reads argv[k] (<input arg> or <read arg>), which
    needs the entry stack pointer saved in R15."""
    return any(
        (isinstance(statement, InputIR) and statement.arg is not None)
        or (isinstance(statement, ReadIR) and statement.arg is not None)
        for statement in program.statements())


def _has_loop_value_print(statements, in_loop: bool = False) -> bool:
    """True when a ``<print value=>`` sits inside a loop body (N2.70).

    Used only to choose the two-digit decimal printer for a program whose
    numeric output runs in a loop; the decision changes code size and speed
    of the print helper, never program semantics.
    """
    for node in statements:
        if in_loop and isinstance(node, PrintValueIR):
            return True
        if isinstance(node, IfIR):
            if (_has_loop_value_print(node.body, in_loop)
                    or _has_loop_value_print(node.alternative, in_loop)):
                return True
        elif isinstance(node, (RepeatIR, WhileIR)):
            if _has_loop_value_print(node.body, True):
                return True
    return False


class _CodeGen:
    """Lower one typed program into x86-64 machine code.

    ``ring3`` and ``kernel`` switch the program-level conventions only: the
    entry prologue, the report/exit channels, the fault path and data
    addressing. Statement and expression lowering is one implementation, so the
    three targets cannot drift apart in their arithmetic semantics.
    """

    def __init__(self, program: ProgramIR, *, ring3: bool = False,
                 kernel: bool = False, test_exit: bool = True) -> None:
        if ring3 and kernel:  # pragma: no cover - internal invariant
            raise AssertionError("ring3 and kernel emission profiles are exclusive")
        self.program = program
        self.ring3 = ring3
        self.kernel = kernel
        self.test_exit = test_exit
        # First optimize Linux only; retain byte-exact Ring3/kernel provenance.
        self._optimize_operands = program.target is Target.LINUX and not (ring3 or kernel)
        # N2.8 constant folding and strength reduction: the same Linux-only
        # gate, named separately so a test can reason about (and disable) this
        # pass on its own.
        self._optimize_constants = self._optimize_operands
        self._unguarded: frozenset[int] = frozenset()
        self._bounded_shifts: frozenset[int] = frozenset()
        self._exact_u32: frozenset[int] = frozenset()
        self._proven_loop_counters: frozenset[int] = frozenset()
        self._entered_loop_counters: frozenset[int] = frozenset()
        self._unrolled_loops: dict[int, int] = {}
        self._simd_byte_sums: dict[int, _Sse2BytesSum] = {}
        if self._optimize_operands:
            proven: set[int] = set()
            bounded_shifts: set[int] = set()
            exact_u32: set[int] = set()
            proven_loop_counters: set[int] = set()
            entered_loop_counters: set[int] = set()
            unrolled_loops: dict[int, int] = {}
            simd_byte_sums: dict[int, _Sse2BytesSum] = {}

            def optimize_body(body):
                body = _prune_constant_branches(body)
                body = _hoist_invariant_prefix(_propagate_loop_constants(body))
                body = _reuse_scalar_expressions(body)
                body, unguarded = _proven_array_bounds(body, bounded_shifts, exact_u32,
                                                       proven_loop_counters)
                proven.update(unguarded)
                redundant, entered, unrolled, simd = _redundant_loop_counters(body, unguarded)
                proven_loop_counters.update(redundant)
                entered_loop_counters.update(entered)
                unrolled_loops.update(unrolled)
                simd_byte_sums.update(simd)
                return body

            program = _replace_ir(program, entry=optimize_body(program.entry),
                                  functions=tuple(_replace_ir(fn, body=optimize_body(fn.body))
                                                  for fn in program.functions))
            self.program = program
            self._unguarded = frozenset(proven)
            self._bounded_shifts = frozenset(bounded_shifts)
            self._exact_u32 = frozenset(exact_u32)
            self._proven_loop_counters = frozenset(proven_loop_counters)
            self._entered_loop_counters = frozenset(entered_loop_counters)
            self._unrolled_loops = unrolled_loops
            self._simd_byte_sums = simd_byte_sums
        self._static_arrays, self.bss_size = _static_array_layout(self.program)
        self.asm = _Assembler(compact_frame=self._optimize_operands,
                              compact_immediates=self._optimize_operands,
                              relax_branches=self._optimize_operands)
        self._function_labels = {function.name: self.asm.label()
                                 for function in program.functions}
        self._parameters = {fn.name: fn.params for fn in program.functions}
        self._inline_functions = {}
        self._dead_stores: set[int] = set()
        if self._optimize_operands:
            self._dead_stores.update(_dead_scalar_stores(program.entry))
            for function in program.functions:
                self._dead_stores.update(_dead_scalar_stores(function.body))
            for function in program.functions:
                value = _small_inline_expression(function)
                if value is not None:
                    self._inline_functions[function.name] = (function.params, value)
        self._live_functions = (_live_language_functions(program, self._inline_functions)
                                if self._optimize_operands
                                else frozenset(fn.name for fn in program.functions))
        self._exit_label = self.asm.label()
        # A nested/function <halt> or runtime <halt code="expr"/> needs the
        # dynamic exit epilogue (status in R8); legacy programs keep the exact
        # constant-code epilogue bytes.
        self._dynamic_halt = (self._optimize_operands
                              and _has_dynamic_halt(self.program))
        self._entry_label = self.asm.label()
        self._helper_labels: dict[str, int] = {}
        # <input arg="k"> and <read arg="k"> read argv from the initial process
        # stack. R15 keeps that stack pointer for the whole process (callee-saved,
        # and no home pool, helper or scratch allocator uses it while it is
        # reserved).
        self._arg_input = _uses_arg_input(program)
        # Recursion depth (Linux only, when a recursive function exists) lives
        # in R14 for the whole process instead of the .bss word: every recursive
        # entry/exit would otherwise round-trip through memory. R14 is reserved
        # out of every home/scratch pool while it is in use.
        self._depth_register = None
        reserved = {R15} if self._arg_input else set()
        if self._optimize_operands and any(
                fn.recursive and fn.max_depth > 0 for fn in self.program.functions):
            self._depth_register = R14
            reserved.add(R14)
        self._reserved = frozenset(reserved)
        if kernel:
            # Ring 0 speaks port I/O, not syscalls: the same seven UART writes
            # and the same two output ports the generated C kernel uses.
            self._helper_bodies = {
                "out_byte": self._emit_out_byte,
                "print_u64_raw": self._emit_kernel_print_u64_raw,
                "print_u64": self._emit_kernel_print_u64,
                "print_i64_raw": self._emit_kernel_print_i64_raw,
                "print_i64": self._emit_kernel_print_i64,
                "fault_divide_by_zero": self._emit_kernel_fault_divide_by_zero,
                "fault_array_bounds": self._emit_kernel_fault_array_bounds,
            }
        else:
            self._helper_bodies = {
                "write_fd": self._emit_write_fd,
                "print_u64_raw": self._emit_print_u64_raw,
                "print_u64": self._emit_print_u64,
                "print_i64_raw": self._emit_print_i64_raw,
                "print_i64": self._emit_print_i64,
                "eprint_u64_raw": self._emit_eprint_u64_raw,
                "eprint_u64": self._emit_eprint_u64,
                "eprint_i64_raw": self._emit_eprint_i64_raw,
                "eprint_i64": self._emit_eprint_i64,
                "fault_divide_by_zero": self._emit_fault_divide_by_zero,
                "fault_array_bounds": self._emit_fault_array_bounds,
                "abort_syscall": self._emit_abort_syscall,
            }
            if program.target is Target.LINUX:
                self._helper_bodies.update({
                    "flush_stdout": self._emit_flush_stdout,
                    "out_bytes": self._emit_out_bytes,
                    "fault_stack_overflow": self._emit_fault_stack_overflow,
                    "stdin_getc": self._emit_stdin_getc,
                    "fault_input_eof": lambda: self._emit_fault_input(INPUT_EOF_MESSAGE),
                    "fault_input_missing_arg": lambda: self._emit_fault_input(INPUT_MISSING_ARG_MESSAGE),
                    "fault_input_invalid_token": lambda: self._emit_fault_input(INPUT_INVALID_TOKEN_MESSAGE),
                    "fault_input_out_of_range": lambda: self._emit_fault_input(INPUT_OUT_OF_RANGE_MESSAGE),
                    "input_stdin": self._emit_input_stdin,
                    "input_arg": self._emit_input_arg,
                    "read_line": self._emit_read_line,
                    "read_word": self._emit_read_word,
                    "read_arg": self._emit_read_arg,
                    "read_line_trunc": self._emit_read_line_trunc,
                    "read_bytes": self._emit_read_bytes,
                })
        self._data: list[bytes] = []
        self._data_index: dict[bytes, int] = {}
        self._wide_const_blobs: dict[int, int] = {}
        self._loops: list[tuple[int, int]] = []
        self._return_label: int | None = None
        # Last location whose value RAX was just shown to hold, together with
        # the assembler position at that moment (see ``_forwarded_load``).
        self._forward: tuple[tuple, tuple[int, int]] | None = None
        # Binding whose slot value a just-emitted comparison left in RAX.
        self._compare_left_slot: int | None = None
        # Position right after RAX was zeroed, or None (see ``_emit_zero_accumulator``).
        self._rax_zero_at: tuple[int, int] | None = None
        # True while a language <function> body is being emitted. A function
        # region must not reference .data (benchmark_compute.function_bytes
        # extracts it alone), so MOVABS-only literals keep MOVABS there (N2.63).
        self._function_region = False
        self._literal_forward_lets: set[int] = set()
        # N2.70: a program that prints a value inside a loop gets the
        # two-digit printer (its .data pair table is paid only where numeric
        # output is hot); a program that prints only outside loops keeps the
        # smaller one-digit helper and adds no table.
        self._loop_value_print = False
        # Caller-saved registers a surrounding lowering is holding a value in
        # while a nested expression is emitted (see ``_reserve_scratch``).
        self._scratch_busy: set[int] = set()
        self.frame_bytes = 0
        self.entry_size = 0

    @contextmanager
    def _reserve_scratch(self, *registers: int):
        """Mark scratch registers busy for the duration of a nested lowering."""
        busy = set(registers)
        self._scratch_busy |= busy
        try:
            yield
        finally:
            self._scratch_busy -= busy

    # -- adjacent store-to-load forwarding (N2.7) -------------------------
    def _note_forward(self, key: tuple) -> None:
        """Record that RAX now holds the value of ``key`` and nothing else ran."""
        self._forward = (key, self.asm.position())

    def _forwarded_load(self, key: tuple) -> bool:
        """True when loading ``key`` into RAX would reload the value already there.

        Any instruction or newly bound label invalidates the fact. A branch
        can reach a label without executing the preceding store.
        """
        return self._optimize_operands and self._forward == (key, self.asm.position())

    def _note_rax_zero_kept(self, before: tuple[int, int]) -> None:
        """Carry the zero-RAX fact across an instruction that leaves RAX alone (N2.39)."""
        if self._rax_zero_at == before:
            self._rax_zero_at = self.asm.position()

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

    def _wide_const(self, value: int) -> int:
        """The .data word holding a 64-bit literal no immediate can encode (N2.55).

        A wide literal is read with a RIP-relative memory operand instead of a
        ten-byte ``MOVABS``, so each use names the pooled word directly.
        """
        index = self._wide_const_blobs.get(value)
        if index is None:
            index = self._data_blob(struct.pack("<Q", value & 0xFFFFFFFFFFFFFFFF))
            self._wide_const_blobs[value] = index
        return index

    def _readonly_blob(self, binding_id: int) -> int:
        """The .data blob that is a read-only literal array (N2.52)."""
        blob = self._readonly_blobs.get(binding_id)
        if blob is None:
            blob = self._data_blob(self._literal_array_inits[binding_id][1])
            self._readonly_blobs[binding_id] = blob
        return blob

    def run(self) -> None:
        self._fully_initialized = _fully_literal_initialized(self.program.entry)
        for function in self.program.functions:
            self._fully_initialized |= _fully_literal_initialized(function.body)
        self._literal_array_inits = _literal_array_initializers(self.program.entry)
        for function in self.program.functions:
            self._literal_array_inits.update(_literal_array_initializers(function.body))
        self._literal_array_stores = {
            store_id: binding_id
            for binding_id, (ids, _) in self._literal_array_inits.items()
            for store_id in ids}
        self._readonly_arrays: frozenset[int] = frozenset()
        if self._optimize_operands:
            # Each body is judged on the arrays it declares itself: a literal
            # array in one body says nothing about a same-numbered binding in
            # another, and a binding is only read-only within its own body.
            readonly: set[int] = set()
            for body in (self.program.entry,
                         *(function.body for function in self.program.functions)):
                readonly |= _readonly_literal_arrays(
                    body, _literal_array_initializers(body))
            self._readonly_arrays = frozenset(readonly - set(self._static_arrays))
        self._readonly_blobs: dict[int, int] = {}
        self._literal_arrays_copied: set[int] = set()
        if self._optimize_constants:
            self._loop_value_print = any(
                _has_loop_value_print(body)
                for body in (self.program.entry,
                             *(function.body for function in self.program.functions)))
        self._emit_entry()
        # The entry symbol's own extent, before functions and helpers follow it
        # in the same section: this is kernel_main's st_size.
        self.entry_size = self.asm.size()
        for function in self.program.functions:
            if self._optimize_operands and function.name not in self._live_functions:
                continue
            self._function_region = True
            try:
                self._emit_function(function)
            finally:
                self._function_region = False
        self._emit_helpers()
        self.asm.relax_branches()

    def _allow_rip_literal(self) -> bool:
        """True when a MOVABS-only literal may be a .data memory operand (N2.63).

        Entry and helper code may name the pooled .data word directly; a
        language function body keeps MOVABS because the compute-kernel
        extraction (``benchmark_compute.function_bytes``) accepts no data
        fixup inside its function region.
        """
        return self._optimize_operands and not self._function_region

    # -- program and functions -------------------------------------------
    def _emit_entry(self) -> None:
        asm = self.asm
        frame = _make_frame(self.program.entry,
                            register_locals=self._optimize_operands,
                            inline_functions=self._inline_functions,
                            compact_layout=self._optimize_operands,
                            avoid=self._reserved,
                            static_arrays=frozenset(self._static_arrays),
                            readonly_arrays=self._readonly_arrays,
                            bss_arrays=frozenset(self._static_arrays),
                            bounded_shifts=self._bounded_shifts)
        self.frame_bytes += frame.size
        asm.bind(self._entry_label)
        if self._arg_input:
            # RSP at process entry points at argc; save it before the frame
            # prologue in the callee-saved register reserved for argv access.
            asm.mov_rr(R15, RSP)
        # The process entry never returns to a caller, so its own use of the
        # callee-saved local homes needs no save/restore; the functions it
        # calls save and restore the ones they use.
        if self._optimize_operands and 0 < frame.size <= 0xFFFF:
            asm.enter_frame(frame.size)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            if frame.size:
                asm.add_ri32(RSP, -frame.size)
        if self._depth_register is not None:
            asm.alu_rr(_ALU["xor"], self._depth_register, self._depth_register)
        self._emit_constant_homes(frame)
        self._loops = []
        self._return_label = None
        if self.ring3:
            self._emit_ring3_prologue()
        elif self.kernel:
            # The C kernel's kernel_main() opens with serial_init() before any
            # source statement, so the UART is ready exactly as it is there.
            self._emit_serial_init()
        self._literal_forward_lets = self._literal_forward_skips(self.program.entry)
        self._literal_arrays_copied = set()
        index = 0
        while index < len(self.program.entry):
            following = self._emit_print_text_run(self.program.entry, index, frame)
            if following is not None:
                index = following
                continue
            self._emit_stmt(self.program.entry[index], frame)
            index += 1
        # Falling off the checked program is a normal exit; a leading <halt/>
        # jumps here too. stage 1 sets the exit status the C path reports (0).
        if self._dynamic_halt:
            # Fallthrough exits with status 0; a <halt> jumps straight to the
            # bound label with its masked status in R8 (flush_stdout preserves
            # R8-R10).
            asm.alu_rr(_ALU["xor"], R8, R8)
        asm.bind(self._exit_label)
        if self.ring3:
            asm.mov_ri(RAX, SYS_EXIT, bits=32)
            asm.mov_ri(RDI, self._ring3_exit_code(), bits=32)
            asm.int80()
            asm.ud2()
            return
        if self.kernel:
            self._emit_kernel_halt(KERNEL_QEMU_SUCCESS)
            return
        # Normal exit / <halt>: every buffered stdout byte must reach fd 1
        # before exit_group, exactly as the C path's fflush(stdout) at the end
        # of main does. <halt code="N"/> exits with N instead of 0, while a
        # failed stdout write stays exit status 1 exactly like the C return.
        asm.call(self._helper("flush_stdout"))
        asm.mov_ri(RAX, 231, bits=32)      # exit_group
        if self._dynamic_halt:
            # R8 holds the already-masked 0..255 status from <halt> (0 on
            # fallthrough); a failed stdout write still forces exit status 1.
            if self._optimize_operands:
                asm.mov_load_rip_bss32(RDI, BSS_STDOUT_ERROR)
            else:
                asm.mov_load_rip_bss(RDI, BSS_STDOUT_ERROR)
            have_status = asm.label()
            asm.alu_rr(_ALU["test"], RDI, RDI)
            asm.jcc(CONDITIONS["ne"], have_status)
            asm.mov_rr(RDI, R8)
            asm.bind(have_status)
            asm.syscall()
            asm.ud2()
            return
        halt_code = self._entry_halt_code()
        if halt_code == 1:
            asm.mov_ri(RDI, 1, bits=32)
        elif self._optimize_operands:
            # BSS_STDOUT_ERROR is only ever the qword 0 or 1 (zero .bss, or
            # the failed-write store), so its low 32-bit load is the same
            # value in one byte less (N2.65).
            asm.mov_load_rip_bss32(RDI, BSS_STDOUT_ERROR)
        else:
            asm.mov_load_rip_bss(RDI, BSS_STDOUT_ERROR)
        if halt_code > 1:
            use_code, done = asm.label(), asm.label()
            asm.alu_rr(_ALU["test"], RDI, RDI)
            asm.jcc(CONDITIONS["e"], use_code)
            asm.mov_ri(RDI, 1, bits=32)
            asm.jmp(done)
            asm.bind(use_code)
            asm.mov_ri(RDI, halt_code, bits=32)
            asm.bind(done)
        asm.syscall()
        asm.ud2()

    def _entry_halt_code(self) -> int:
        """The checked program's final ``<halt code>`` (0 when absent)."""
        code = 0
        for statement in self.program.entry:
            if isinstance(statement, HaltIR):
                code = statement.code or 0
        if not 0 <= code <= 255:
            raise NativeBackendError(
                f"native backend: halt exit code {code} is outside 0..255")
        return code

    def _ring3_exit_code(self) -> int:
        """The Ring3 program's checked ``<halt code>`` (0 when absent)."""
        return self._entry_halt_code()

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

    # -- kernel (ring 0) program conventions -----------------------------
    def _emit_serial_init(self) -> None:
        """The seven UART register writes of the C kernel's serial_init()."""
        asm = self.asm
        for port, value in SERIAL_INIT_WRITES:
            asm.mov_dx_imm32(port)
            asm.mov_al_imm8(value)
            asm.out_dx_al()

    def _emit_kernel_halt(self, status: int) -> None:
        """End the boot exactly as the C kernel's kernel_main() tail does.

        With the QEMU test-exit device the status is written to port 0xf4 and
        QEMU leaves with ``(status << 1) | 1``; either way the CPU then masks
        interrupts forever, so a boot that never exits simply hangs instead of
        running off the end of kernel_main.
        """
        asm = self.asm
        if self.test_exit:
            asm.mov_al_imm8(status)
            asm.mov_dx_imm32(KERNEL_QEMU_EXIT_PORT)
            asm.out_dx_al()
        asm.cli()
        park = asm.label()
        asm.bind(park)
        asm.hlt()
        asm.jmp(park)

    def _emit_kernel_text(self, payload: bytes) -> None:
        """Emit one literal line through out_byte, byte by byte.

        The bytes live in ``.rodata`` and are reached with a RIP-relative LEA
        whose displacement is a real ``R_X86_64_PC32`` relocation, so the
        object stays relocatable and the literal is never confused with code.
        """
        if not 1 <= len(payload) <= KERNEL_TEXT_MAX_BYTES:
            raise NativeBackendError(
                f"native backend: kernel text {len(payload)} bytes is outside "
                f"1..{KERNEL_TEXT_MAX_BYTES}")
        asm = self.asm
        asm.lea_rip_blob(RSI, self._data_blob(payload))
        asm.mov_ri(RCX, len(payload), bits=32)
        emit = asm.label()
        asm.bind(emit)
        asm.mov_byte_load(RAX, RSI)
        asm.inc_rr(RSI)
        asm.call(self._helper("out_byte"))
        asm.dec_rr(RCX)
        asm.jcc(CONDITIONS["ne"], emit)

    def _emit_function(self, function) -> None:
        asm = self.asm
        # A function that emits no call of its own can keep its values in
        # caller-saved registers: nothing in its body can clobber them, and the
        # ABI asks no caller to preserve them, so the frame saves nothing at
        # entry or exit (N2.12).
        call_free = self._optimize_operands and _call_free_body(function.body)
        struct_return = isinstance(function.return_type, StructType)
        frame = _make_frame(function.body, function.params,
                            register_locals=self._optimize_operands,
                            inline_functions=self._inline_functions,
                            call_free=call_free,
                            struct_return=struct_return,
                            compact_layout=self._optimize_operands,
                            avoid=self._reserved,
                            readonly_arrays=self._readonly_arrays,
                            bss_arrays=frozenset(self._static_arrays),
                            bounded_shifts=self._bounded_shifts)
        self.frame_bytes += frame.size
        if len(function.params) > len(ARGUMENT_REGISTERS):  # pragma: no cover
            raise NativeBackendError(
                f"function {function.name!r} has more parameters than this backend supports")
        asm.bind(self._function_labels[function.name])
        saved = frame.stored_registers()
        # A function whose every value lives in a register addresses no frame
        # slot, so it needs neither RBP nor an RSP reservation: it saves the
        # callee-saved homes it uses, runs, restores them and returns (N2.11).
        # Ring3 and kernel keep the original frame byte for byte.
        framed = frame.size > 0 or not self._optimize_operands
        # Saved in the caller's frame (above this frame's RBP) so the frame's
        # slots stay exactly where ``_make_frame`` put them; the epilogue pops
        # them in reverse after LEAVE restores RSP.
        for reg in saved:
            asm.push(reg)
        if framed:
            if self._optimize_operands and 0 < frame.size <= 0xFFFF:
                asm.enter_frame(frame.size)
            else:
                asm.push(RBP)
                asm.mov_rr(RBP, RSP)
                if frame.size:
                    asm.add_ri32(RSP, -frame.size)
        if function.recursive and function.max_depth > 0:
            if self._depth_register is not None:
                # Shared depth lives in the reserved callee-saved register,
                # initialised to 0 in _start; no .bss load/store per call.
                asm.inc_rr(self._depth_register)
                asm.cmp_ri32(self._depth_register, function.max_depth)
                within = asm.label()
                asm.jcc(CONDITIONS["be"], within)
                asm.call(self._helper("fault_stack_overflow"))
                asm.bind(within)
            else:
                asm.mov_load_rip_bss(RAX, BSS_CALL_DEPTH)
                asm.add_ri32(RAX, 1)
                asm.mov_store_rip_bss(RAX, BSS_CALL_DEPTH)
                asm.mov_ri(R10, function.max_depth)
                asm.alu_rr(_ALU["cmp"], RAX, R10)
                within = asm.label()
                asm.jcc(CONDITIONS["be"], within)
                asm.call(self._helper("fault_stack_overflow"))
                asm.bind(within)
        self._emit_constant_homes(frame)
        if frame.return_slot is not None:
            # The caller's block address for this struct return arrives in R11;
            # keep it in the frame so a nested struct-returning call in the body
            # cannot lose it.
            asm.mov_store(frame.return_slot, R11)
        # A coalesced leading <let> takes its parameter's value from the ABI
        # argument register, before any other statement can consume it.
        start = 0
        if frame.coalesced is not None:
            argument, binding_id = frame.coalesced
            if frame.registers[binding_id] != ARGUMENT_REGISTERS[argument]:
                asm.mov_rr(frame.registers[binding_id], ARGUMENT_REGISTERS[argument])
            start = 1
        for index, param in enumerate(function.params):
            if frame.coalesced is not None and frame.coalesced[0] == index:
                continue
            reg = frame.registers.get(param.id) if frame.registers is not None else None
            if isinstance(param.type, StructType):
                # Use only RAX as scratch so later arguments are still intact,
                # even when the same variable was passed more than once.
                for field in range(len(param.type.fields)):
                    asm.load_argument_field(ARGUMENT_REGISTERS[index], field)
                    asm.mov_store(frame.field_slot(param.id, field), RAX)
            elif isinstance(param.type, BytesType) or (
                    isinstance(param.type, ArrayType) and param.type.length is None):
                # The argument register addresses a {data pointer, capacity}
                # view block built by the caller; copy both words into the
                # parameter's frame pair, or straight into its cached registers
                # when this call-free function keeps the view there. Only RAX
                # is scratch on the frame-slot path.
                if frame.views is not None and param.id in frame.views:
                    ptr_reg, len_reg = frame.views[param.id]
                    asm.mov_load_base(ptr_reg, ARGUMENT_REGISTERS[index], 0)
                    asm.mov_load_base(len_reg, ARGUMENT_REGISTERS[index], 8)
                else:
                    asm.mov_load_base(RAX, ARGUMENT_REGISTERS[index], 0)
                    asm.mov_store(frame.slot(param.id), RAX)
                    asm.mov_load_base(RAX, ARGUMENT_REGISTERS[index], 8)
                    asm.mov_store(frame.slot(param.id) + 8, RAX)
            elif reg is None:
                asm.mov_store(frame.slot(param.id), ARGUMENT_REGISTERS[index])
            elif reg != ARGUMENT_REGISTERS[index]:
                asm.mov_rr(reg, ARGUMENT_REGISTERS[index])
        outer_loops, outer_return = self._loops, self._return_label
        self._loops = []
        self._return_label = asm.label()
        body = function.body[start:]
        # The canonical parser requires the body to end in a top-level
        # <return>, so its own jump would land on the very next instruction:
        # emit the value and let the epilogue fall through instead, which also
        # retires the unreachable defensive zero after it (N2.11).
        tail = (bool(body) and isinstance(body[-1], ReturnIR)
                and self._optimize_operands
                and (body[-1].value is None
                     or not isinstance(body[-1].value.type, StructType)))
        body_statements = body[:-1] if tail else body
        previous = self._literal_forward_lets
        self._literal_forward_lets = self._literal_forward_skips(body_statements)
        self._literal_arrays_copied = set()
        try:
            for statement in body_statements:
                self._emit_stmt(statement, frame)
        finally:
            self._literal_forward_lets = previous
        if tail:
            if body[-1].value is not None:
                self._emit_expr(body[-1].value, frame)
        else:
            # The canonical parser requires a final top-level <return>, so this
            # defensive zero is unreachable for checked sources.
            asm.mov_ri(RAX, 0, bits=32)
        asm.bind(self._return_label)
        if function.recursive and function.max_depth > 0:
            if self._depth_register is not None:
                asm.dec_rr(self._depth_register)
            else:
                asm.mov_load_rip_bss(R10, BSS_CALL_DEPTH)
                asm.dec_rr(R10)
                asm.mov_store_rip_bss(R10, BSS_CALL_DEPTH)
        if framed:
            asm.leave()
        for reg in reversed(saved):
            asm.pop(reg)
        asm.ret()
        self._loops, self._return_label = outer_loops, outer_return

    # -- statements ------------------------------------------------------
    def _emit_constant_homes(self, frame: _Frame) -> None:
        """Load this frame's pooled wide literals, once, before any statement.

        The registers are callee-saved homes (see ``frame.stored_registers``),
        so a function pushes and pops them, and a callee preserves them; the
        process entry never returns, so it needs no restore of its own.
        """
        if not frame.constants:
            return
        for value, reg in sorted(frame.constants.items(), key=lambda item: item[1]):
            if self._allow_rip_literal() and _rip_literal(value):
                self.asm.mov_load_rip_data(reg, self._wide_const(value))
            else:
                self.asm.mov_ri(reg, value)

    def _emit_stmts(self, statements, frame: _Frame) -> None:
        # A slot literal store (N2.24) leaves RAX without the value, so the
        # forwarding copy that the next statement would have used disappears.
        # When the very next statement reads that binding, keep the old path.
        previous = self._literal_forward_lets
        self._literal_forward_lets = self._literal_forward_skips(statements)
        try:
            index = 0
            while index < len(statements):
                following = self._emit_print_text_run(statements, index, frame)
                if following is not None:
                    index = following
                    continue
                self._emit_stmt(statements[index], frame)
                index += 1
        finally:
            self._literal_forward_lets = previous

    def _emit_print_text_run(self, statements, start, frame):
        """Emit consecutive literal stdout <print> statements as one call (N2.68).

        Two or more adjacent PrintTextIR statements (stdout, no intervening
        effect, no fault possible) append their payloads to the same buffer in
        the same order, so one merged blob and one out_bytes call produce the
        exact same byte stream and save a whole MOV/PUSH/POP/CALL setup per
        merged statement. Returns the index after the run, or None.
        """
        if not (self._optimize_operands and not self.ring3 and not self.kernel):
            return None
        first = statements[start]
        if not (isinstance(first, PrintTextIR) and not first.stderr):
            return None
        end = start + 1
        while (end < len(statements)
               and isinstance(statements[end], PrintTextIR)
               and not statements[end].stderr):
            end += 1
        if end - start < 2:
            return None
        payload = b"".join(statements[k].payload for k in range(start, end))
        index = self._data_blob(payload)
        asm = self.asm
        asm.mov_r32_data(RDI, index)
        asm.mov_ri(RSI, len(payload), bits=32)
        asm.call(self._helper("out_bytes"))
        return end

    def _literal_forward_skips(self, statements) -> set[int]:
        """Slot-literal lets whose value the very next statement reads (N2.24)."""
        skipped: set[int] = set()
        if not self._optimize_operands:
            return skipped
        for index, statement in enumerate(statements[:-1]):
            if (isinstance(statement, LetIR)
                    and isinstance(statement.value, LiteralIR)
                    and _statement_reads(statements[index + 1], statement.binding.id)):
                skipped.add(id(statement))
        return skipped

    def _emit_stmt(self, node, frame: _Frame) -> None:
        if self._optimize_operands and id(node) in self._dead_stores:
            return
        if (self._optimize_operands
                and self._literal_array_stores.get(id(node)) in self._literal_arrays_copied):
            return
        asm = self.asm
        if isinstance(node, PrintTextIR):
            if self.ring3:
                if node.stderr:  # pragma: no cover - parser refuses stderr here
                    raise NativeBackendError(
                        "native backend: stderr output is Linux only")
                self._emit_ring3_text(node.payload)
            elif self.kernel:
                if node.stderr:  # pragma: no cover - parser refuses stderr here
                    raise NativeBackendError(
                        "native backend: stderr output is Linux only")
                self._emit_kernel_text(node.payload)
            elif node.stderr:
                # Flush buffered stdout first so interleaved stdout/stderr
                # bytes match the C backend (fflush(stdout) then fd 2).
                asm.call(self._helper("flush_stdout"))
                self._emit_text_write(node.payload, 2)
            else:
                index = self._data_blob(node.payload)
                asm.mov_r32_data(RDI, index)
                asm.mov_ri(RSI, len(node.payload), bits=32)
                asm.call(self._helper("out_bytes"))
        elif isinstance(node, PrintValueIR):
            if (self._optimize_operands and not self._is_forwarded_leaf(node.value, frame)
                    and self._emit_leaf(node.value, frame, RDI)):
                # A leaf value is loaded once, straight into the helper's
                # argument register: the MOV RDI, RAX copy disappears (N2.19).
                self._forward = None
            else:
                self._emit_expr(node.value, frame)
                asm.mov_rr(RDI, RAX)
            if self.ring3:
                if node.stderr:  # pragma: no cover - parser refuses stderr here
                    raise NativeBackendError(
                        "native backend: stderr output is Linux only")
                if not node.newline:  # pragma: no cover - parser refuses this
                    raise NativeBackendError(
                        "native backend: Ring3 reports must end with a newline")
                asm.mov_ri(RAX, SYS_REPORT_I64 if node.signed_output
                           else SYS_REPORT_U64, bits=32)
                asm.int80()
            elif node.stderr:
                if self.kernel:  # pragma: no cover - parser refuses stderr here
                    raise NativeBackendError(
                        "native backend: stderr output is Linux only")
                # flush_stdout clobbers RDI, so keep the printed value on the
                # stack across the flush, exactly as C flushes before fputc.
                asm.push(RDI)
                asm.call(self._helper("flush_stdout"))
                asm.pop(RDI)
                name = "eprint_i64" if node.signed_output else "eprint_u64"
                asm.call(self._helper(name if node.newline else name + "_raw"))
            else:
                name = "print_i64" if node.signed_output else "print_u64"
                asm.call(self._helper(name if node.newline else name + "_raw"))
        elif isinstance(node, PrintBytesIR):
            self._emit_print_bytes(node, frame)
        elif isinstance(node, CallStmtIR):
            self._emit_expr(node.value, frame)
        elif isinstance(node, LetIR):
            if isinstance(node.binding.type, StructType):
                self._emit_struct_copy(node.value, frame.slot(node.binding.id),
                                       _slot_count(node.binding.type), frame)
                return
            home = (frame.registers or {}).get(node.binding.id)
            if home is not None and self._emit_destination_form(home, node.value, frame):
                return
            if home is not None and self._emit_leaf_let(home, node.value, frame):
                return
            if (home is None and id(node) not in self._literal_forward_lets
                    and self._emit_slot_literal(frame.slot(node.binding.id), node.value, frame)):
                return
            if home is None and self._emit_slot_leaf(frame.slot(node.binding.id), node.value, frame):
                return
            self._emit_expr(node.value, frame)
            before_store = asm.position()
            frame.store(asm, node.binding.id)
            if self._rax_zero_at == before_store:
                self._rax_zero_at = asm.position()
            self._note_forward(("scalar", node.binding.id))
        elif isinstance(node, (SetIR,)):
            if isinstance(node.binding.type, StructType):
                self._emit_struct_copy(node.value, frame.slot(node.binding.id),
                                       _slot_count(node.binding.type), frame)
                return
            if not self._emit_scalar_update(node, frame):
                home = (frame.registers or {}).get(node.binding.id)
                if home is not None and self._emit_leaf_let(home, node.value, frame):
                    return
                if home is None and self._emit_slot_literal(frame.slot(node.binding.id), node.value, frame):
                    return
                if home is None and self._emit_slot_leaf(frame.slot(node.binding.id), node.value, frame):
                    return
                self._emit_expr(node.value, frame)
                before_store = asm.position()
                frame.store(asm, node.binding.id)
                if self._rax_zero_at == before_store:
                    self._rax_zero_at = asm.position()
                self._note_forward(("scalar", node.binding.id))
        elif isinstance(node, InputIR):
            if self.ring3 or self.kernel:
                raise NativeBackendError(
                    "native backend: <input> is only supported on the Linux target")
            kind = INPUT_KIND_CODES[node.binding.type.value]
            # input_stdin(rdi=kind, rsi=nonfatal) and input_arg(rdi=index,
            # rsi=kind, rdx=nonfatal) return the value in RAX and the success
            # bit in RDX. A nonfatal (ok=) failure returns 0/false instead of
            # exiting 67, so the flag is stored from RDX just like <read eof>.
            nonfatal = 1 if node.ok is not None else 0
            if node.arg is None:
                asm.mov_ri(RDI, kind, bits=32)
                asm.mov_ri(RSI, nonfatal, bits=32)
                asm.call(self._helper("input_stdin"))
            else:
                asm.mov_ri(RDI, node.arg, bits=32)
                asm.mov_ri(RSI, kind, bits=32)
                asm.mov_ri(RDX, nonfatal, bits=32)
                asm.call(self._helper("input_arg"))
            frame.store(asm, node.binding.id)
            if node.ok is not None:
                frame.store_from(asm, node.ok.id, RDX)
            self._note_forward(("scalar", node.binding.id))
        elif isinstance(node, ReadIR):
            self._emit_read(node, frame)
        elif isinstance(node, ArrayDeclIR):
            if node.binding.id in self._static_arrays:
                pass  # .bss is zero-initialised by the ELF loader
            elif node.binding.id in self._readonly_arrays:
                # The .data blob is the array (N2.52): no copy and no frame
                # block, and the literal element stores are skipped below.
                self._readonly_blob(node.binding.id)
                self._literal_arrays_copied.add(node.binding.id)
            elif (self._optimize_operands
                  and node.binding.id in self._literal_array_inits
                  and not any(home is not None
                              for home in (frame.element_homes(node.binding.id) or ()))
                  and RSI not in frame.homes() and RDI not in frame.homes()):
                # One blob copy initialises the whole literal array (N2.49);
                # the per-element literal stores are skipped in _emit_stmt.
                _, blob = self._literal_array_inits[node.binding.id]
                if any(blob):
                    asm.mov_r32_data(RSI, self._data_blob(blob))
                    asm.lea(RDI, frame.slot(node.binding.id))
                    asm.mov_ri(RCX, len(blob), bits=32)
                    asm.rep_movsb()
                    self._forward = None
                    self._rax_zero_at = None
                else:
                    # An all-zero literal array needs no data blob: the
                    # declaration's own zero fill already writes every slot.
                    asm.lea(RDI, frame.slot(node.binding.id))
                    asm.mov_ri(RCX, _slot_count(node.binding.type), bits=32)
                    self._emit_zero_accumulator(bits=32)
                    before_stos = asm.position()
                    asm.rep_stosq()
                    self._note_rax_zero_kept(before_stos)
                self._literal_arrays_copied.add(node.binding.id)
            else:
                length = _slot_count(node.binding.type)
                homes = tuple(home for home in (frame.element_homes(node.binding.id) or ())
                              if home is not None)
                skip_fill = (self._optimize_operands
                             and node.binding.id in self._fully_initialized)
                if not skip_fill:
                    if len(homes) < length:
                        asm.lea(RDI, frame.slot(node.binding.id))
                        asm.mov_ri(RCX, length, bits=32)
                        self._emit_zero_accumulator(bits=32)
                        before_stos = asm.position()
                        asm.rep_stosq()
                        self._note_rax_zero_kept(before_stos)
                    for home in homes:
                        self._emit_zero_register(home)
                if node.initial:
                    base = frame.slot(node.binding.id)
                    for index, byte in enumerate(node.initial):
                        asm.mov_byte_imm(base + index, byte)
                if node.count is not None:
                    asm.mov_ri(RAX, len(node.initial))
                    frame.store(asm, node.count.id)
                    self._note_forward(("scalar", node.count.id))
        elif isinstance(node, StructDeclIR):
            if not isinstance(node.binding.type, StructType):  # pragma: no cover
                raise NativeBackendError("native backend: struct declaration without a struct type")
            fields = len(node.binding.type.fields)
            # One 8-byte slot per field, all zero: the same zero-valued
            # initialisation the generated C struct receives.
            asm.lea(RDI, frame.slot(node.binding.id))
            asm.mov_ri(RCX, fields, bits=32)
            self._emit_zero_accumulator(bits=32)
            before_stos = asm.position()
            asm.rep_stosq()
            self._note_rax_zero_kept(before_stos)
        elif isinstance(node, SetFieldIR):
            if isinstance(node.value.type, StructType):
                self._emit_struct_copy(node.value,
                                       frame.field_slot(node.binding.id, node.index),
                                       _slot_count(node.value.type), frame)
                return
            self._emit_expr(node.value, frame)
            asm.mov_store(frame.field_slot(node.binding.id, node.index), RAX)
            self._note_forward(("field", node.binding.id, node.index))
        elif isinstance(node, (StoreIR, ArraySetFieldIR)):
            if isinstance(node.value.type, StructType):
                self._emit_struct_element_store(node, frame)
                return
            if isinstance(node, StoreIR) and isinstance(node.array.type, BytesType):
                self._emit_bytes_store(node, frame)
                return
            self._emit_store(node, frame)
        elif isinstance(node, IfIR):
            if self._emit_cond_increment(node, frame):
                return
            if self._emit_cond_increment_pair(node, frame):
                return
            if self._emit_select(node, frame):
                return
            if self._emit_guard_jump(node, frame):
                return
            alternate = asm.label()
            end = asm.label()
            if not self._branch_if_false(node.test, frame, alternate):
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
            if node.value is None:
                # Bare <return/> in a returns="void" function: jump to the
                # epilogue without touching RAX.
                asm.jmp(self._return_label)
                return
            if isinstance(node.value.type, StructType):
                if frame.return_slot is None:  # pragma: no cover - IR invariant
                    raise NativeBackendError(
                        "native backend: struct return without a destination")
                # The caller's block address arrives in R11 and was saved at
                # entry, so a nested struct-returning call cannot lose it.
                asm.mov_load(RAX, frame.return_slot)
                self._emit_struct_copy(node.value, None,
                                       _slot_count(node.value.type), frame)
                asm.jmp(self._return_label)
                return
            self._emit_expr(node.value, frame)
            asm.jmp(self._return_label)
        elif isinstance(node, HaltIR):
            if node.code is not None and self.kernel:
                raise NativeBackendError(
                    "native backend: halt codes are not supported on the kernel target")
            if node.code is not None and not 0 <= node.code <= 255:
                raise NativeBackendError(
                    f"native backend: halt code {node.code} is outside 0..255")
            if not self._dynamic_halt:
                asm.jmp(self._exit_label)
                return
            if node.code_expr is not None:
                self._emit_expr(node.code_expr, frame)
                asm.mov_rr(R8, RAX)
                asm.alu_imm(4, R8, 0xFF)     # AND R8, 255 = v mod 256
            elif node.code is not None:
                asm.mov_ri(R8, node.code, bits=32)
            else:
                asm.alu_rr(_ALU["xor"], R8, R8)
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

    def _static_element(self, array, index: ExprIR, bounds: BoundsRule,
                        frame: _Frame) -> tuple[str, int] | None:
        """Resolve a statically proven literal element to its home or its slot.

        Returns ``("home", register)`` for an element kept in a register by
        ``_array_element_homes``, ``("slot", displacement)`` for one that kept
        its stack slot, and ``None`` for an access that needs the general
        indexed lowering (any computed index, which still carries its runtime
        bounds check).
        """
        if not (self._optimize_operands and bounds is BoundsRule.STATIC_IN_RANGE
                and isinstance(index, LiteralIR)):
            return None
        if not isinstance(array.type, ArrayType) or array.type.length is None:
            return None
        if not 0 <= index.value < array.type.length:
            raise NativeBackendError("native backend: inconsistent literal array bounds")
        if array.id in self._static_arrays:
            return ("bss", self._static_arrays[array.id] + 8 * index.value)
        if array.id in self._readonly_arrays:
            return ("data", (self._readonly_blob(array.id), 8 * index.value))
        home = frame.element_home(array.id, index.value)
        if home is not None:
            return ("home", home)
        return ("slot", frame.slot(array.id) + 8 * index.value)

    def _load_element(self, dst: int, location: tuple[str, int]) -> None:
        """Load an already resolved static element into ``dst``."""
        kind, value = location
        if kind == "home":
            if dst != value:
                self.asm.mov_rr(dst, value)
        elif kind == "bss":
            self.asm.mov_load_rip_bss(dst, value)
        elif kind == "data":
            blob, offset = value
            self.asm.mov_load_rip_data(dst, blob, offset)
        else:
            self.asm.mov_load(dst, value)

    def _emit_element_load(self, key: tuple, dst: int,
                           location: tuple[str, int]) -> None:
        """Load a static element, forwarding a load into RAX when it is redundant."""
        if dst != RAX:
            self._load_element(dst, location)
            return
        if self._forwarded_load(key):
            return
        self._load_element(dst, location)
        self._note_forward(key)

    def _emit_readonly_load(self, expr: ArrayLoadIR, frame: _Frame) -> None:
        """Load an element of a read-only literal array from its .data blob (N2.52)."""
        asm = self.asm
        blob = self._readonly_blob(expr.array.id)
        index = self._homed_operand(expr.index, frame)
        if index is not None and index not in (RSP, RBP):
            if (expr.bounds is BoundsRule.RUNTIME_CHECKED
                    and id(expr) not in self._unguarded):
                self._guard_index(expr.array.type.length, reg=index)
            asm.mov_load_indexed_abs(RAX, index, blob)
            return
        self._emit_expr(expr.index, frame)
        if expr.bounds is BoundsRule.RUNTIME_CHECKED:
            if id(expr) not in self._unguarded:
                self._guard_index(expr.array.type.length)
        elif expr.bounds is not BoundsRule.STATIC_IN_RANGE:
            raise NativeBackendError("native backend: unknown array bounds rule")
        asm.mov_load_indexed_abs(RAX, RAX, blob)

    def _homed_array_index(self, access: ArrayLoadIR | StoreIR,
                           frame: _Frame) -> int | None:
        """Use a stable scalar register directly, retaining the unsigned guard."""
        if not (self._optimize_operands and isinstance(access.index, VarIR)
                and access.bounds is BoundsRule.RUNTIME_CHECKED):
            return None
        if (not isinstance(access.array.type, ArrayType)
                or access.array.type.length is None
                or access.array.id in self._static_arrays):
            return None
        reg = self._homed_operand(access.index, frame)
        if reg is None or reg not in frame.homes():
            return None
        # A home is private to this frame, and a frame that holds one in a
        # caller-saved register has no call that could clobber it (N2.12).
        if id(access) not in self._unguarded:
            self._guard_index(access.array.type.length, reg=reg)
        return reg

    def _homed_index_fold(self, access: ArrayLoadIR,
                          frame: _Frame) -> tuple[int, int] | None:
        """Address an in-range load at a homed index plus a small literal.

        An unguarded load whose index is ``home + k`` or ``home - k`` can name
        the home register as the scaled index directly and fold ``k * 8`` into
        the frame displacement, dropping the LEA that computed the index
        (N2.51 probe).
        """
        if not (self._optimize_operands
                and (access.bounds is BoundsRule.STATIC_IN_RANGE
                     or (access.bounds is BoundsRule.RUNTIME_CHECKED
                         and id(access) in self._unguarded))
                and isinstance(access.index, BinaryIR)
                and access.index.op in (BinaryOp.ADD, BinaryOp.SUB)
                and isinstance(access.index.left, VarIR)
                and isinstance(access.index.right, LiteralIR)
                and isinstance(access.array.type, ArrayType)
                and access.array.type.length is not None
                and access.array.id not in self._static_arrays):
            return None
        step = access.index.right.value
        if not 0 < step <= 1024:
            return None
        reg = self._homed_operand(access.index.left, frame)
        if reg is None or reg not in frame.homes() or reg in (RSP, RBP):
            return None
        delta = 8 * step
        if access.index.op is BinaryOp.SUB:
            delta = -delta
        return reg, delta

    def _slot_index_fold(self, access: ArrayLoadIR,
                         frame: _Frame) -> tuple[int, int, int] | None:
        """Address an in-range load at a slot-homed index plus a small literal (N2.55).

        ``MOV RAX, [slot]; DEC/INC RAX; MOV RAX, [array + RAX*8]`` becomes
        ``MOV RAX, [slot]; MOV RAX, [array + RAX*8 + disp]``: the slot index is
        loaded straight into RAX and the literal step folds into the frame
        displacement. Only an unguarded load whose index is a slot-homed scalar
        (alone or plus/minus a literal 1..1024) qualifies; a register-homed
        index is handled by ``_homed_index_fold``.
        """
        if not (self._optimize_operands
                and (access.bounds is BoundsRule.STATIC_IN_RANGE
                     or (access.bounds is BoundsRule.RUNTIME_CHECKED
                         and id(access) in self._unguarded))
                and isinstance(access.array.type, ArrayType)
                and access.array.type.length is not None
                and access.array.id not in self._static_arrays
                and not isinstance(access.array.type, BytesType)):
            return None
        index = access.index
        if not (isinstance(index, BinaryIR)
                and index.op in (BinaryOp.ADD, BinaryOp.SUB)
                and isinstance(index.right, LiteralIR)
                and isinstance(index.left, VarIR)):
            return None
        step = index.right.value
        if not 0 < step <= 1024:
            return None
        delta = 8 * step
        if index.op is BinaryOp.SUB:
            delta = -delta
        index = index.left
        if not isinstance(index.binding.type, Type):
            return None
        if frame.registers is not None and index.binding.id in frame.registers:
            return None
        slot = frame.slots.get(index.binding.id)
        if slot is None:
            return None
        return index.binding.id, slot, delta

    def _indexed_address(self, access: ArrayLoadIR | StoreIR | ArrayFieldIR | ArraySetFieldIR,
                         frame: _Frame) -> int:
        """Leave the word index in RAX and return the frame displacement."""
        self._emit_expr(access.index, frame)
        if access.bounds is BoundsRule.RUNTIME_CHECKED:
            if id(access) not in self._unguarded:
                self._guard_index(access.array.type.length)
        elif access.bounds is not BoundsRule.STATIC_IN_RANGE:
            raise NativeBackendError("native backend: unknown array bounds rule")
        disp = frame.slot(access.array.id)
        if isinstance(access, (ArrayFieldIR, ArraySetFieldIR)):
            element = access.array.type.element
            if (not isinstance(element, StructType)
                    or not 0 <= access.field_index < len(element.fields)):
                raise NativeBackendError("native backend: invalid struct array field")
            # Check the unsigned row before scaling it. A checked row is
            # below 64 and there are at most 8 fields, so this cannot wrap.
            if len(element.fields) > 1:
                self.asm.imul_imm(RAX, RAX, len(element.fields))
            disp += 8 * access.field_index
        return disp

    def _emit_bytes_load(self, expr: ArrayLoadIR, frame: _Frame) -> None:
        """Load one unsigned byte from a bytes buffer, zero-extended to u64."""
        asm = self.asm
        binding = expr.array
        capacity = binding.type.length
        if capacity is None:
            disp = frame.slot(binding.id)
            self._emit_expr(expr.index, frame)
            if expr.bounds is not BoundsRule.RUNTIME_CHECKED:  # pragma: no cover
                raise NativeBackendError("native backend: unknown bytes bounds rule")
            if id(expr) not in self._unguarded:
                asm.mov_load(RCX, disp + 8)
                self._guard_register(RAX, RCX)
            asm.mov_load(RDX, disp)
            asm.alu_rr(_ALU["add"], RAX, RDX)
            asm.movzx_load_base(RAX, RAX)
            return
        if (expr.bounds is BoundsRule.STATIC_IN_RANGE
                and isinstance(expr.index, LiteralIR)):
            if not 0 <= expr.index.value < capacity:  # pragma: no cover - IR checked
                raise NativeBackendError("native backend: inconsistent bytes literal index")
            asm.movzx_load(RAX, frame.slot(binding.id) + expr.index.value)
            return
        index_reg = self._homed_operand(expr.index, frame)
        if (self._optimize_operands and index_reg is not None
                and (expr.bounds is BoundsRule.STATIC_IN_RANGE
                     or (expr.bounds is BoundsRule.RUNTIME_CHECKED
                         and id(expr) in self._unguarded))):
            # The index already lives in a register and needs no guard, so
            # read the stack buffer through [rbp + index + disp] directly:
            # no address copy through RAX and no guard (N2.59).
            asm.movzx_load_indexed_disp(RAX, index_reg, 1, frame.slot(binding.id))
            return
        self._emit_expr(expr.index, frame)
        if expr.bounds is BoundsRule.RUNTIME_CHECKED:
            if id(expr) not in self._unguarded:
                self._guard_index(capacity)
        elif expr.bounds is not BoundsRule.STATIC_IN_RANGE:  # pragma: no cover
            raise NativeBackendError("native backend: unknown bytes bounds rule")
        if self._optimize_operands:
            # N2.59: the byte load names [rbp + index + disp] itself.
            asm.movzx_load_indexed_disp(RAX, RAX, 1, frame.slot(binding.id))
        else:
            asm.lea_scaled_disp(RAX, RBP, RAX, 1, frame.slot(binding.id))
            asm.movzx_load_base(RAX, RAX)

    def _emit_bytes_store(self, node: StoreIR, frame: _Frame) -> None:
        """Store the low 8 bits of one u64 value into a bytes buffer byte."""
        asm = self.asm
        binding = node.array
        capacity = binding.type.length
        base = frame.slot(binding.id)
        if capacity is None:
            self._emit_expr(node.index, frame)
            if node.bounds is not BoundsRule.RUNTIME_CHECKED:  # pragma: no cover
                raise NativeBackendError("native backend: unknown bytes bounds rule")
            if id(node) not in self._unguarded:
                asm.mov_load(RCX, base + 8)
                self._guard_register(RAX, RCX)
            asm.mov_load(RDX, base)
            asm.alu_rr(_ALU["add"], RAX, RDX)
            asm.push(RAX)
            self._emit_expr(node.value, frame)
            asm.pop(RCX)
            asm.mov_byte_reg(RCX, RAX)
            return
        if (node.bounds is BoundsRule.STATIC_IN_RANGE
                and isinstance(node.index, LiteralIR)):
            if not 0 <= node.index.value < capacity:  # pragma: no cover - IR checked
                raise NativeBackendError("native backend: inconsistent bytes literal index")
            self._emit_expr(node.value, frame)
            asm.mov_byte_store_disp(base + node.index.value, RAX)
            return
        index_reg = self._homed_operand(node.index, frame)
        if (self._optimize_operands and index_reg is not None
                and (node.bounds is BoundsRule.STATIC_IN_RANGE
                     or (node.bounds is BoundsRule.RUNTIME_CHECKED
                         and id(node) in self._unguarded))):
            value = node.value
            if (isinstance(value, BinaryIR) and value.op is BinaryOp.SUB
                    and isinstance(value.right, LiteralIR)
                    and isinstance(value.left, ArrayLoadIR)
                    and value.left.array.id == binding.id
                    and isinstance(node.index, VarIR)
                    and isinstance(value.left.index, VarIR)
                    and node.index.binding.id == value.left.index.binding.id
                    and (value.left.bounds is BoundsRule.STATIC_IN_RANGE
                         or (value.left.bounds is BoundsRule.RUNTIME_CHECKED
                             and id(value.left) in self._unguarded))):
                # text[i] = text[i] - imm: the byte already in memory is the
                # source, so a byte RMW on the same proved-safe address is
                # exact modulo 256, like the load/sub/store it replaces. N2.70:
                # the indexed frame byte is the instruction's own operand, so
                # no LEA into RCX is emitted first.
                asm.alu8_mem_imm_indexed(5, index_reg, 1, base, value.right.value & 0xFF)
                return
            self._emit_expr(node.value, frame)
            if self._optimize_operands:
                # N2.59: the byte store names [rbp + index + disp] itself.
                asm.mov_byte_store_indexed_disp(index_reg, 1, base, RAX)
            else:
                asm.lea_scaled_disp(RCX, RBP, index_reg, 1, base)
                asm.mov_byte_reg(RCX, RAX)
            return
        self._emit_expr(node.index, frame)
        if node.bounds is BoundsRule.RUNTIME_CHECKED:
            if id(node) not in self._unguarded:
                self._guard_index(capacity)
        elif node.bounds is not BoundsRule.STATIC_IN_RANGE:  # pragma: no cover
            raise NativeBackendError("native backend: unknown bytes bounds rule")
        asm.push(RAX)
        self._emit_expr(node.value, frame)
        asm.pop(RCX)
        if self._optimize_operands:
            asm.mov_byte_store_indexed_disp(RCX, 1, base, RAX)
        else:
            asm.lea_scaled_disp(RCX, RBP, RCX, 1, base)
            asm.mov_byte_reg(RCX, RAX)

    def _emit_read(self, node: ReadIR, frame: _Frame) -> None:
        """``<read into=... count=... mode=... eof=.../>`` or ``... arg="k"/>``.

        ``arg=`` calls read_arg(rdi=argv index, rsi=buf, rdx=cap), which copies
        argv[k]'s raw bytes and returns their count in RAX. The mode forms call
        the line/word helpers, which fill the bytes and return the count in RAX
        and the eof flag (0/1) in RDX. The count and optional eof variable are
        then written to their homes (frame slot or register), exactly like any
        other assignment.
        """
        if self.ring3 or self.kernel:  # pragma: no cover - parser refuses <read>
            raise NativeBackendError(
                "native backend: <read> is only supported on the Linux target")
        asm = self.asm
        disp = frame.slot(node.buffer.id)
        if node.arg is not None:
            # read_arg(rdi=argv index, rsi=buf, rdx=cap) -> RAX=length.
            asm.mov_ri(RDI, node.arg, bits=32)
            if node.buffer.type.length is None:
                asm.mov_load(RSI, disp)
                asm.mov_load(RDX, disp + 8)
            else:
                asm.lea(RSI, disp)
                asm.mov_ri(RDX, node.buffer.type.length, bits=32)
            asm.call(self._helper("read_arg"))
            frame.store(asm, node.count.id)
            return
        if node.buffer.type.length is None:
            asm.mov_load(RDI, disp)
            asm.mov_load(RSI, disp + 8)
        else:
            asm.lea(RDI, disp)
            asm.mov_ri(RSI, node.buffer.type.length, bits=32)
        if node.mode == "bytes":
            # read_bytes(rdi=buf, rsi=cap, rdx=want, rcx=allow_eof)
            #   -> RAX=count, RDX=done.
            if node.want is not None:
                frame.load(asm, RDX, node.want.id)
            elif node.buffer.type.length is None:
                asm.mov_load(RDX, disp + 8)
            else:
                asm.mov_ri(RDX, node.buffer.type.length, bits=32)
            if node.eof is not None:
                asm.mov_ri(RCX, 1, bits=32)
            else:
                asm.alu_rr(_ALU["xor"], RCX, RCX)
            asm.call(self._helper("read_bytes"))
            if node.eof is not None:
                frame.store_from(asm, node.eof.id, RDX)
            frame.store(asm, node.count.id)
            return
        if node.eof is not None:
            asm.mov_ri(RDX, 1, bits=32)
        else:
            asm.alu_rr(_ALU["xor"], RDX, RDX)
        if node.mode == "line" and node.truncated is not None:
            # read_line_trunc(rdi=buf, rsi=cap, rdx=allow_eof)
            #   -> RAX=count, RDX=done, RCX=truncated.
            asm.call(self._helper("read_line_trunc"))
            if node.eof is not None:
                frame.store_from(asm, node.eof.id, RDX)
            frame.store_from(asm, node.truncated.id, RCX)
            frame.store(asm, node.count.id)
            return
        asm.call(self._helper("read_line" if node.mode == "line" else "read_word"))
        if node.eof is not None:
            frame.store_from(asm, node.eof.id, RDX)
        frame.store(asm, node.count.id)

    def _emit_print_bytes(self, node: PrintBytesIR, frame: _Frame) -> None:
        """Write ``length`` raw bytes from a bytes buffer to stdout/stderr (Linux)."""
        if self.ring3 or self.kernel:  # pragma: no cover - parser refuses bytes there
            raise NativeBackendError(
                "native backend: bytes output is only supported on the Linux target")
        asm = self.asm
        capacity = node.buffer.type.length
        disp = frame.slot(node.buffer.id)
        sliced = node.offset is not None
        if sliced:
            # offset="k": the slice starts at byte k, so the start is
            # evaluated first and kept on the stack while the count is
            # evaluated (RCX holds it afterwards, RAX the count).
            self._emit_expr(node.offset, frame)
            asm.push(RAX)
        self._emit_expr(node.length, frame)
        if sliced:
            asm.pop(RCX)
        if node.bounds is BoundsRule.RUNTIME_CHECKED:
            if capacity is None:
                if sliced:
                    # offset <= capacity, then count <= capacity - offset.
                    asm.mov_load(RDX, disp + 8)
                    self._guard_register(RCX, RDX, inclusive=True)
                    asm.alu_rr(_ALU["sub"], RDX, RCX)
                    self._guard_register(RAX, RDX, inclusive=True)
                else:
                    asm.mov_load(RCX, disp + 8)
                    self._guard_register(RAX, RCX, inclusive=True)
            elif sliced:
                # The same two guards against the constant capacity: the room
                # left after the offset is one subtraction.
                asm.mov_ri(RDX, capacity)
                self._guard_register(RCX, RDX, inclusive=True)
                asm.alu_rr(_ALU["sub"], RDX, RCX)
                self._guard_register(RAX, RDX, inclusive=True)
            else:
                # count <= capacity is the same unsigned test as count < capacity + 1.
                self._guard_index(capacity + 1)
        elif node.bounds is not BoundsRule.STATIC_IN_RANGE:  # pragma: no cover
            raise NativeBackendError("native backend: unknown bytes length rule")
        elif capacity is None:  # pragma: no cover
            raise NativeBackendError("native backend: unknown bytes length rule")
        if node.stderr:
            # stream="stderr": flush buffered stdout, then write the bytes
            # straight to fd 2 through write_fd (length and the slice offset
            # kept on the stack across flush_stdout, which clobbers RAX/RSI/RDI).
            if sliced:
                asm.push(RCX)
            asm.push(RAX)
            asm.call(self._helper("flush_stdout"))
            asm.pop(RSI)
            if sliced:
                asm.pop(RCX)
            if capacity is None:
                asm.mov_load(RDI, disp)
            else:
                asm.lea(RDI, disp)
            if sliced:
                asm.alu_rr(_ALU["add"], RDI, RCX)
            asm.mov_ri(RDX, 2, bits=32)
            # N2.56: write_fd tests its count at the bottom and expects it
            # positive, so a zero-length write is skipped here.
            empty = asm.label()
            asm.alu_rr(_ALU["test"], RSI, RSI)
            asm.jcc(CONDITIONS["e"], empty)
            asm.call(self._helper("write_fd"))
            asm.bind(empty)
            if node.newline:
                self._emit_text_write(b"\n", 2)
            return
        asm.mov_rr(RSI, RAX)
        if capacity is None:
            asm.mov_load(RDI, disp)
        else:
            asm.lea(RDI, disp)
        if sliced:
            asm.alu_rr(_ALU["add"], RDI, RCX)
        asm.call(self._helper("out_bytes"))
        if node.newline:
            # Every <print> appends a trailing LF unless newline="false".
            self._emit_stdout_bytes(b"\n")

    def _rcx_free_literal(self, value: int, frame: _Frame) -> bool:
        """True when lowering this literal leaves RCX untouched (N2.48/N2.66).

        A literal the instruction can name as a sign-extended imm32 becomes
        the immediate operand, a MOVABS-only value (``_rip_literal``) can be
        read from its pooled .data word where the RIP operand is allowed
        (N2.63), and a value the frame pooled into a register home is read
        from that home. Every other value -- notably ``2**31 .. 2**32-1``,
        which has neither an imm32 nor a RIP word, and a MOVABS-only value
        inside a language function body where the RIP operand is refused --
        is materialised into RCX by ``_emit_right_operand`` (``MOV ECX, imm32``
        or a MOVABS), which would overwrite an array index the caller holds in
        RCX.
        """
        signed = value - 2 ** 64 if value >= 2 ** 63 else value
        if -2 ** 31 <= signed < 2 ** 31:
            return True
        if self._allow_rip_literal() and _rip_literal(value):
            return True
        home = frame.constant(value)
        return home is not None and home != RAX

    def _rcx_free_value(self, expr: ExprIR, frame: _Frame) -> bool:
        """Conservative: lowering ``expr`` into RAX never writes RCX (N2.48).

        Only shapes whose emission is known to use RAX alone (and, for a local
        array element or a literal-folded add/sub, a literal that
        ``_rcx_free_literal`` proves needs no RCX scratch) are accepted.
        Calls, division, variable shifts, comparisons, bytes and static arrays
        are rejected because their lowering may use RCX as a scratch register.
        """
        if isinstance(expr, (LiteralIR, VarIR, FieldIR)):
            return True
        if isinstance(expr, ArrayLoadIR):
            if (isinstance(expr.array.type, BytesType)
                    or expr.array.id in self._static_arrays
                    or not isinstance(expr.array.type, ArrayType)
                    or expr.array.type.length is None):
                return False
            index = expr.index
            if isinstance(index, (LiteralIR, VarIR, FieldIR)):
                return True
            return (isinstance(index, BinaryIR)
                    and index.op in (BinaryOp.ADD, BinaryOp.SUB)
                    and isinstance(index.left, (VarIR, FieldIR))
                    and isinstance(index.right, LiteralIR)
                    and self._rcx_free_literal(index.right.value, frame))
        if isinstance(expr, BinaryIR):
            return (expr.op in (BinaryOp.ADD, BinaryOp.SUB)
                    and isinstance(expr.left, (VarIR, FieldIR))
                    and isinstance(expr.right, LiteralIR)
                    and self._rcx_free_literal(expr.right.value, frame))
        return False

    def _emit_store(self, node: StoreIR | ArraySetFieldIR, frame: _Frame) -> None:
        asm = self.asm
        location = (self._static_element(node.array, node.index, node.bounds, frame)
                    if isinstance(node, StoreIR) else None)
        if location is not None:
            # The discarded literal index cannot fault. The value still must
            # be evaluated (and may fault) before any store takes place.
            kind, value = location
            if kind == "home" and self._emit_destination_form(value, node.value, frame):
                return
            if (kind == "home" and self._optimize_operands
                    and not self._is_forwarded_leaf(node.value, frame)
                    and self._emit_leaf(node.value, frame, value)):
                # A leaf value loads straight into the element's home: no
                # accumulator round trip and no MOV home, RAX copy (N2.19).
                self._forward = None
                return
            if (kind == "slot" and self._emit_slot_literal(value, node.value, frame)):
                return
            if (kind == "slot" and self._emit_slot_element_update(value, node, frame)):
                return
            self._emit_expr(node.value, frame)
            before_store = asm.position()
            if kind == "home":
                if value != RAX:
                    asm.mov_rr(value, RAX)
            elif kind == "bss":
                asm.mov_store_rip_bss(RAX, value)
            else:
                asm.mov_store(value, RAX)
            self._note_rax_zero_kept(before_store)
            self._note_forward(("element", node.array.id, node.index.value))
            return
        if isinstance(node, StoreIR) and self._emit_indexed_element_update(node, frame):
            return
        if isinstance(node, StoreIR) and (
                node.array.id in self._static_arrays
                or (isinstance(node.array.type, ArrayType) and node.array.type.length is None)):
            self._emit_flat_store(node, frame)
            return
        index = self._homed_array_index(node, frame) if isinstance(node, StoreIR) else None
        if index is not None:
            self._emit_expr(node.value, frame)
            before_store = asm.position()
            asm.mov_store_indexed(index, frame.slot(node.array.id), RAX)
            self._note_rax_zero_kept(before_store)
            return
        if (self._optimize_operands and isinstance(node, StoreIR)
                and isinstance(node.index, VarIR)
                and (frame.registers is None
                     or node.index.binding.id not in frame.registers)
                and (node.bounds is BoundsRule.STATIC_IN_RANGE
                     or id(node) in self._unguarded)
                and node.array.id not in self._static_arrays
                and isinstance(node.array.type, ArrayType)
                and node.array.type.length is not None
                and not isinstance(node.array.type, BytesType)
                and self._rcx_free_value(node.value, frame)):
            # The index is a plain slot and the value's emission never touches
            # RCX, so the index can be loaded straight into RCX: no PUSH/POP
            # round trip around the value (N2.48).
            asm.mov_load(RCX, frame.slot(node.index.binding.id))
            self._emit_expr(node.value, frame)
            asm.mov_store_indexed(RCX, frame.slot(node.array.id), RAX)
            self._forward = None
            return
        disp = self._indexed_address(node, frame)
        if self._optimize_operands:
            value = self._homed_operand(node.value, frame)
            if value is not None:
                asm.mov_store_indexed(RAX, disp, value)
                return
            if self._emit_leaf(node.value, frame, RCX):
                asm.mov_store_indexed(RAX, disp, RCX)
                return
        asm.push(RAX)
        self._emit_expr(node.value, frame)
        asm.pop(RCX)
        asm.mov_store_indexed(RCX, disp, RAX)

    def _emit_flat_load(self, expr: ArrayLoadIR, frame: _Frame) -> None:
        """Load one element of a static .bss or by-reference numeric array."""
        asm = self.asm
        array_type = expr.array.type
        ref = isinstance(array_type, ArrayType) and array_type.length is None
        view = frame.views.get(expr.array.id) if frame.views else None
        self._emit_expr(expr.index, frame)
        if expr.bounds is BoundsRule.RUNTIME_CHECKED:
            if id(expr) not in self._unguarded:
                if ref:
                    if view is not None:
                        self._guard_register(RAX, view[1])
                    else:
                        asm.mov_load(RCX, frame.slot(expr.array.id) + 8)
                        self._guard_register(RAX, RCX)
                else:
                    self._guard_index(array_type.length)
        elif expr.bounds is not BoundsRule.STATIC_IN_RANGE:
            raise NativeBackendError("native backend: unknown array bounds rule")
        if ref:
            if view is not None:
                asm.mov_load_indexed_base(RAX, view[0], RAX)
            else:
                asm.mov_load(RDX, frame.slot(expr.array.id))
                asm.mov_load_indexed_base(RAX, RDX, RAX)
        elif self._optimize_operands:
            asm.mov_load_indexed_abs_bss(RAX, RAX, self._static_arrays[expr.array.id])
        else:
            asm.lea_rip_bss(RCX, self._static_arrays[expr.array.id])
            asm.mov_load_indexed_base(RAX, RCX, RAX)

    @staticmethod
    def _flat_read_modify_load(node: StoreIR, load: ExprIR) -> bool:
        """True when ``load`` reads the very element ``node`` stores (N2.72)."""
        if not isinstance(load, ArrayLoadIR) or load.bounds not in (
                BoundsRule.RUNTIME_CHECKED, BoundsRule.STATIC_IN_RANGE):
            return False
        if load.array.id != node.array.id or load.type != node.array.type.element:
            return False
        first = _pure_scalar_key(load.index)
        return first is not None and first == _pure_scalar_key(node.index)

    def _emit_flat_read_modify_write(self, node: StoreIR, frame: _Frame) -> bool:
        """Emit ``a[i] = a[i] op x`` for a static .bss word array and computed i (N2.72).

        N2.38 did this for a plain variable index and a literal operand. The
        same read-modify-write shape appears with a computed index expression,
        such as a bitset word ``m / 64``: the store index and the matching load
        inside the value were evaluated (and, when runtime-checked, guarded)
        twice. Here the index is evaluated once, guarded once when the store
        needs its runtime guard, copied to a reserved scratch register, and the
        matching load reads the element through that register with one
        memory-operand ALU instruction. The single guard covers both accesses
        because they name the same array, the same length and a structurally
        identical pure index expression; the index is call-free, so evaluating
        it once instead of twice is unobservable, and the whole value is
        call-free, so nothing can clobber the reserved register. The store
        index is still evaluated before the value, so fault order and
        evaluation order are unchanged. Any other shape keeps the general path.
        """
        if not self._optimize_operands or not isinstance(node, StoreIR):
            return False
        array_type = node.array.type
        if (node.array.id not in self._static_arrays
                or not isinstance(array_type, ArrayType)
                or array_type.length is None):
            return False
        if node.bounds not in (BoundsRule.RUNTIME_CHECKED, BoundsRule.STATIC_IN_RANGE):
            return False
        guarded = (node.bounds is BoundsRule.RUNTIME_CHECKED
                   and id(node) not in self._unguarded)
        expr = node.value
        if (not isinstance(expr, BinaryIR)
                or expr.type not in (Type.U64, Type.I64)
                or expr.op not in _BINARY_ALU):
            return False
        load_left = (isinstance(expr.left, ArrayLoadIR)
                     and self._flat_read_modify_load(node, expr.left))
        load_right = (isinstance(expr.right, ArrayLoadIR)
                      and self._flat_read_modify_load(node, expr.right))
        if not load_left and not load_right:
            return False
        if load_right and not load_left and expr.op not in _COMMUTATIVE_OPERATORS:
            return False
        if not _call_free_expr(expr):
            return False
        other = expr.right if load_left else expr.left
        used = frame.homes() | self._reserved | self._scratch_busy
        index_reg = next((reg for reg in (R10, R9, R11, R8, RSI, RDI)
                          if reg not in used), None)
        if index_reg is None:
            return False
        asm = self.asm
        base = self._static_arrays[node.array.id]
        if self._emit_leaf_binary(index_reg, node.index, frame):
            # The index is computed straight into the scratch register, so
            # the RAX copy disappears (N2.75).
            if guarded:
                self._guard_index(array_type.length, reg=index_reg)
        else:
            self._emit_expr(node.index, frame)
            if guarded:
                self._guard_index(array_type.length)
            asm.mov_rr(index_reg, RAX)
        with self._reserve_scratch(index_reg):
            if expr.op is BinaryOp.SUB:
                # load_left is the only accepted SUB shape: evaluate the load,
                # then the right operand, then subtract.
                asm.mov_load_indexed_abs_bss(RAX, index_reg, base)
                source = self._emit_right_operand(other, frame, allow_scratch=False)
                asm.alu_rr(_ALU[_BINARY_ALU[expr.op]], RAX, source)
                asm.mov_store_indexed_abs_bss(index_reg, base, RAX)
            else:
                # A commutative op: the value side is call-free, so it cannot
                # write the array, and the guarded load cannot fault. Lower the
                # other operand into RAX first, then read-modify-write the
                # element in place with one absolute-addressed ALU instruction.
                self._emit_expr(other, frame)
                asm.alu_r64_indexed_abs_bss_rm(_ALU_RMW[_BINARY_ALU[expr.op]],
                                               RAX, index_reg, base)
        self._forward = None
        return True

    def _emit_flat_store(self, node: StoreIR, frame: _Frame) -> None:
        """Store one element of a static .bss or by-reference numeric array."""
        if self._emit_flat_read_modify_write(node, frame):
            return
        asm = self.asm
        array_type = node.array.type
        ref = isinstance(array_type, ArrayType) and array_type.length is None
        view = frame.views.get(node.array.id) if frame.views else None
        self._emit_expr(node.index, frame)
        if node.bounds is BoundsRule.RUNTIME_CHECKED:
            if id(node) not in self._unguarded:
                if ref:
                    if view is not None:
                        self._guard_register(RAX, view[1])
                    else:
                        asm.mov_load(RCX, frame.slot(node.array.id) + 8)
                        self._guard_register(RAX, RCX)
                else:
                    self._guard_index(array_type.length)
        elif node.bounds is not BoundsRule.STATIC_IN_RANGE:
            raise NativeBackendError("native backend: unknown array bounds rule")

        def load_base(reg: int) -> None:
            if ref:
                if view is not None:
                    if reg != view[0]:
                        asm.mov_rr(reg, view[0])
                else:
                    asm.mov_load(reg, frame.slot(node.array.id))
            else:
                asm.lea_rip_bss(reg, self._static_arrays[node.array.id])

        if not ref and self._optimize_operands:
            # The static array element is named by its absolute .bss address
            # with no base register load (N2.75).
            offset = self._static_arrays[node.array.id]
            value = self._homed_operand(node.value, frame)
            if value is not None:
                asm.mov_store_indexed_abs_bss(RAX, offset, value)
                return
            if self._emit_leaf(node.value, frame, RCX):
                asm.mov_store_indexed_abs_bss(RAX, offset, RCX)
                return
            asm.push(RAX)
            self._emit_expr(node.value, frame)
            asm.pop(RCX)
            asm.mov_store_indexed_abs_bss(RCX, offset, RAX)
            return
        value = self._homed_operand(node.value, frame)
        if value is not None:
            load_base(RDX)
            asm.mov_store_indexed_base(RDX, RAX, value)
            return
        if self._emit_leaf(node.value, frame, RCX):
            load_base(RDX)
            asm.mov_store_indexed_base(RDX, RAX, RCX)
            return
        asm.push(RAX)
        self._emit_expr(node.value, frame)
        asm.pop(RCX)
        load_base(RDX)
        asm.mov_store_indexed_base(RDX, RCX, RAX)

    def _cond_increment_scratch(self, frame: _Frame) -> int | None:
        """A caller-saved register not holding a frame value, or None."""
        used = frame.homes() | self._reserved
        for reg in COND_INCREMENT_SCRATCH:
            if reg not in used:
                return reg
        return None

    def _emit_cond_increment(self, node: IfIR, frame: _Frame) -> bool:
        """Lower ``<if test="CMP"><set name="x" value="x + k"/></if>`` branchless.

        A data-dependent ``<if>`` whose whole body is one increment of a
        64-bit scalar is a jump the branch predictor cannot learn.  The
        comparison operands are still lowered exactly once in source order
        (so faults and evaluation order are unchanged); its flags become a
        0/1 byte with SETcc, and a flag-free LEA adds ``k`` when it is set.

        Only ``else``-less bodies, literal ``k`` in 1, 2, 4, 8, and 64-bit
        integer bindings qualify.  Any other shape, or a frame with no free
        caller-saved scratch register, falls back to the ordinary branch.
        """
        if not self._optimize_operands:
            return False
        if node.alternative or len(node.body) != 1:
            return False
        stmt = node.body[0]
        if not isinstance(stmt, SetIR) or id(stmt) in self._dead_stores:
            return False
        binding = stmt.binding
        if binding.type not in (Type.U64, Type.I64):
            return False
        value = stmt.value
        if not (isinstance(value, BinaryIR) and value.op is BinaryOp.ADD
                and isinstance(value.left, VarIR)
                and value.left.binding.id == binding.id
                and isinstance(value.right, LiteralIR)):
            return False
        delta = value.right.value
        if delta not in (1, 2, 4, 8):
            return False
        if not isinstance(node.test, CompareIR):
            return False
        spare = self._cond_increment_scratch(frame)
        if spare is None:
            return False
        asm = self.asm
        condition = self._emit_compare_operands(node.test, frame)
        asm.setcc_byte(SETCC[condition], spare)
        asm.alu_imm(4, spare, 1)                    # AND spare, 1 -> 0/1 in 64 bits
        homed = (frame.registers is not None and binding.id in frame.registers
                 and frame.registers[binding.id] in frame.homes())
        if homed:
            dst = frame.registers[binding.id]
            if delta == 1:
                asm.alu_rr(_ALU["add"], dst, spare)
            else:
                asm.lea_scaled_disp(dst, dst, spare, delta, 0)
        else:
            asm.mov_load(RAX, frame.slot(binding.id))
            if delta == 1:
                asm.alu_rr(_ALU["add"], RAX, spare)
            else:
                asm.lea_scaled_disp(RAX, RAX, spare, delta, 0)
            asm.mov_store(frame.slot(binding.id), RAX)
        self._forward = None
        return True

    def _single_bit_test_source(self, expr: ExprIR) -> tuple[ExprIR, bool] | None:
        """The tested value of a single-bit ``== 0`` / ``!= 0`` comparison (N2.74).

        Matches the mask-1 forms ``_emit_masked_test`` turns into one TEST:
        ``(x & 1)`` and the unsigned remainder ``x % 2``, compared ``== 0``,
        ``!= 0``, ``== 1`` or ``!= 1``. Returns the value expression whose low
        bit decides the comparison and whether the comparison holds when that
        bit is clear, or None for any other test.
        """
        if not (isinstance(expr, CompareIR) and expr.op in (CompareOp.EQ, CompareOp.NE)
                and isinstance(expr.right, LiteralIR) and isinstance(expr.left, BinaryIR)):
            return None
        left = expr.left
        if left.op is BinaryOp.AND:
            if self._signed_imm32(left.right) != 1:
                return None
            source = left.left
        elif (left.op is BinaryOp.MOD
              and isinstance(left.type, Type) and left.type.integer
              and not left.type.signed
              and isinstance(left.right, LiteralIR) and left.right.value == 2):
            source = left.left
        else:
            return None
        if expr.right.value not in (0, 1):
            return None
        if expr.op is CompareOp.EQ:
            return source, expr.right.value == 0
        return source, expr.right.value != 0

    def _emit_cond_increment_pair(self, node: IfIR, frame: _Frame) -> bool:
        """Lower a bit-tested counter/accumulator <if> branchless (N2.74).

        The sieve counting loop tests one bitset bit and conditionally
        increments a counter by 1 and an accumulator by another value. A
        branch on a near-random bit mispredicts on every prime and costs far
        more than the arithmetic it guards. The low bit of the tested value is
        turned into a 0/-1 mask in RAX with AND/DEC (or NEG when the condition
        holds for bit one), then both updates are unconditional ALU work:
        ``SUB A, mask`` adds one when the mask is -1, and ``AND mask, V`` plus
        ``ADD B, mask`` adds V when it is -1.

        Only an ``else``-less body of exactly two assignments qualifies: first
        ``A = A + 1`` and second ``B = B + V`` for distinct 64-bit bindings A
        and B that both live in register homes, V a fault-free leaf, and a
        condition that is the single-bit test above. The tested expression is
        evaluated exactly once, first, so faults and evaluation order are
        unchanged, and both updates are pure register arithmetic. Anything
        else keeps the ordinary branch.
        """
        if not self._optimize_operands or node.alternative or len(node.body) != 2:
            return False
        first, second = node.body
        if not (isinstance(first, SetIR) and isinstance(second, SetIR)):
            return False
        if id(first) in self._dead_stores or id(second) in self._dead_stores:
            return False
        count_binding, sum_binding = first.binding, second.binding
        if (count_binding.id == sum_binding.id
                or count_binding.type not in (Type.U64, Type.I64)
                or sum_binding.type not in (Type.U64, Type.I64)):
            return False
        count_value = first.value
        if not (isinstance(count_value, BinaryIR) and count_value.op is BinaryOp.ADD
                and isinstance(count_value.left, VarIR)
                and count_value.left.binding.id == count_binding.id
                and isinstance(count_value.right, LiteralIR)
                and count_value.right.value == 1):
            return False
        sum_value = second.value
        if not (isinstance(sum_value, BinaryIR) and sum_value.op is BinaryOp.ADD
                and isinstance(sum_value.left, VarIR)
                and sum_value.left.binding.id == sum_binding.id):
            return False
        delta = sum_value.right
        test = self._single_bit_test_source(node.test)
        if test is None:
            return False
        registers = frame.registers or {}
        count_home = registers.get(count_binding.id)
        sum_home = registers.get(sum_binding.id)
        if (count_home is None or sum_home is None
                or count_home not in frame.homes() or sum_home not in frame.homes()):
            return False
        delta_home = self._homed_operand(delta, frame)
        if delta_home is None and not self._is_leaf(delta, frame):
            return False
        source, true_when_zero = test
        asm = self.asm
        self._emit_expr(source, frame)
        asm.alu_imm(4, RAX, 1)                     # AND RAX, 1: the tested bit
        if true_when_zero:
            asm.dec_rr(RAX)                        # bit 0 -> -1, bit 1 -> 0
        else:
            asm.unary_group3(3, RAX)               # NEG RAX: bit 1 -> -1, bit 0 -> 0
        asm.alu_rr(_ALU["sub"], count_home, RAX)   # +1 exactly when the mask is -1
        if delta_home is not None:
            asm.alu_rr(_ALU["and"], RAX, delta_home)
        else:
            if not self._emit_leaf(delta, frame, RCX):  # pragma: no cover - plan-checked
                raise AssertionError("a delta checked as a leaf was not one")
            asm.alu_rr(_ALU["and"], RAX, RCX)
        asm.alu_rr(_ALU["add"], sum_home, RAX)
        self._forward = None
        self._compare_left_slot = None
        return True

    def _select_plan(self, node: IfIR, frame: _Frame) -> tuple[SetIR, SetIR] | None:
        """The two assignments a branchless select can lower, or None (N2.11).

        Both arms must be exactly one assignment to the same scalar binding,
        the condition must materialise without a jump, and neither value may
        fault, call or read a checked array element. That is the whole pattern
        ``<if test="..."><set name="v" value="A"/><else><set name="v" value="B"/>``,
        which is what a data-dependent update looks like in a loop.
        """
        if not self._optimize_operands:
            return None
        if (len(node.body) != 1 or len(node.alternative) != 1
                or not isinstance(node.body[0], SetIR)
                or not isinstance(node.alternative[0], SetIR)):
            return None
        taken, other = node.body[0], node.alternative[0]
        if taken.binding.id != other.binding.id or not isinstance(taken.binding.type, Type):
            return None
        if id(taken) in self._dead_stores or id(other) in self._dead_stores:
            return None
        if not _select_branchless_test(node.test):
            return None
        if self._test_plan(node.test, frame) is None:
            return None
        if not _select_pure(taken.value) or not _select_pure(other.value):
            return None
        return taken, other

    def _emit_guard_jump(self, node: IfIR, frame: _Frame) -> bool:
        """``if (test) break|continue`` branches true straight to the loop edge (N2.55).

        The body is one unconditional jump, so the generic lowering emits a
        conditional branch over it (``Jcc next; JMP target``). Branching on the
        condition directly to the jump's target drops the JMP and its branch.
        """
        if not (self._optimize_operands and not node.alternative
                and len(node.body) == 1):
            return False
        body = node.body[0]
        if isinstance(body, BreakIR):
            if not self._loops:
                return False
            target = self._loops[-1][1]
        elif isinstance(body, ContinueIR):
            if not self._loops:
                return False
            target = self._loops[-1][0]
        else:
            return False
        if not isinstance(node.test, (CompareIR, BoolOpIR, NotIR)):
            return False
        self._emit_condition_branch(node.test, frame, target, when_true=True)
        return True

    def _emit_select(self, node: IfIR, frame: _Frame) -> bool:
        """Lower a one-assignment <if>/<else> into CMOV instead of a branch.

        A data-dependent condition that feeds only a value is a jump the CPU
        cannot predict: on the `branch` kernel the emitted `test`/`jne` pair
        retires at one misprediction every two iterations, and GCC's equivalent
        function measures the same wall clock for the same reason. Both arms
        here are cheap, pure, fault-free scalars, so computing both and
        selecting with `CMOVcc` turns the jump into a couple of extra ALU
        instructions on a path that already had the latency to spare.

        Semantics are unchanged: each arm still reads the value the binding had
        before the statement, the single store writes exactly the arm the
        condition selects, and each arm applies the binding's own width
        normalisation. Both arm values are parked (RDX, R8) before the condition
        runs and the condition itself is left in the flags, so its operand
        lowering may use RAX and RCX freely.
        """
        plan = self._select_plan(node, frame)
        if plan is None:
            return False
        taken, other = plan
        asm = self.asm
        # Each arm goes straight into the register that parks it when it is an
        # address form (N2.12); otherwise the general lowering leaves it in RAX
        # and it is copied. RDX and R8 are never language homes here, and a
        # select body excludes R8 from the caller-saved pool, so both parked
        # values survive the second arm's lowering.
        if not self._emit_destination_form(R8, other.value, frame):
            self._emit_expr(other.value, frame)    # value when the test fails
            asm.mov_rr(R8, RAX)
        with self._reserve_scratch(R8):
            if not self._emit_destination_form(RDX, taken.value, frame):
                self._emit_expr(taken.value, frame)    # value when the test holds
                asm.mov_rr(RDX, RAX)
        with self._reserve_scratch(R8, RDX):
            condition = self._emit_test_flags(node.test, frame)
        if condition is None:                  # pragma: no cover - plan-checked
            raise AssertionError("a planned select lost its branchless test")
        # Both arms are parked, so the condition's own operand lowering may
        # freely use RAX and RCX. RDX keeps the taken arm unless the test fails.
        asm.cmov_rr(CONDITIONS[_INVERSE_CONDITION[condition]], RDX, R8)
        frame.store_from(asm, taken.binding.id, RDX)
        # The selected value is in RDX, not RAX: no forwarding fact survives.
        self._forward = None
        return True

    def _emit_test_flags(self, expr: ExprIR, frame: _Frame) -> str | None:
        """Leave a pure condition's truth in the flags; return its cc name."""
        plan = self._test_plan(expr, frame)
        if plan is None:
            return None
        kind, spare = plan
        if kind == "bits":
            self._emit_bool_bit(expr, spare[0], spare[1:], frame)
            self.asm.test8_rr(spare[0])
            return "ne"
        if isinstance(expr, CompareIR):
            return self._emit_compare_operands(expr, frame)
        inner = self._emit_test_flags(expr.operand, frame)
        if inner is None:                  # pragma: no cover - plan-checked
            raise AssertionError("a planned select lost its branchless test")
        return _INVERSE_CONDITION[inner]

    def _test_plan(self, expr: ExprIR,
                   frame: _Frame) -> tuple[str, tuple[int, ...]] | None:
        """How this condition can be lowered without a jump, or None (N2.13).

        ``("flags", ())`` is the N2.11 single comparison, which is already one
        ``CMP``/``TEST`` with its result in the flags. ``("bits", registers)``
        is an ``and``/``or``/``not`` tree over pure comparisons: every leaf
        becomes a 0/1 byte with ``SETcc``, the tree is folded with byte
        ``AND``/``OR``, and one ``TEST`` at the end puts the result back in the
        flags. Deciding it here, before either arm is emitted, is what keeps the
        select plan honest: a tree with no spare register is refused whole.
        """
        if isinstance(expr, CompareIR):
            if _select_pure(expr.left) and _select_pure(expr.right):
                return ("flags", ())
            return None
        if isinstance(expr, NotIR):
            return self._test_plan(expr.operand, frame)
        if isinstance(expr, BoolOpIR):
            needed = _bool_bit_registers(expr)
            if needed is None:
                return None
            spare = self._select_scratch(frame, needed)
            return None if spare is None else ("bits", spare)
        return None

    def _select_scratch(self, frame: _Frame, count: int) -> tuple[int, ...] | None:
        """Byte registers a boolean tree may accumulate in, or None (N2.13).

        A register is spare when the frame keeps no language value there and it
        is none of the four the select path itself reserves: RAX and RCX (which
        a pure operand's lowering writes freely), and RDX and R8 (which park the
        two arm values). Picking from the fixed order in
        ``SELECT_BYTE_SCRATCH`` keeps the emitted bytes a function of the frame
        alone, so the same source compiles to the same code every time.
        """
        used = frame.homes() | self._reserved
        spare = tuple(reg for reg in SELECT_BYTE_SCRATCH
                      if reg not in used and reg not in (RAX, RCX, RDX, R8))
        return spare if len(spare) >= count else None

    def _emit_bool_bit(self, expr: ExprIR, dst: int, rest: tuple[int, ...],
                       frame: _Frame) -> None:
        """Leave the truth of a pure boolean tree as a 0/1 byte in ``dst``.

        Every leaf is a pure comparison, so evaluating the whole tree is
        unobservable: nothing here can fault, call, or read a checked element,
        and the language's ``and``/``or`` short circuit is a value-level
        property that a 0/1 ``AND``/``OR`` reproduces. The chain is built leaf
        by leaf in source order, exactly as written.
        """
        asm = self.asm
        if isinstance(expr, CompareIR):
            asm.setcc_byte(SETCC[self._emit_compare_operands(expr, frame)], dst)
        elif isinstance(expr, NotIR):
            self._emit_bool_bit(expr.operand, dst, rest, frame)
            asm.xor8_imm1(dst)
        else:
            if not isinstance(expr, BoolOpIR):        # pragma: no cover - plan-checked
                raise AssertionError("a planned boolean tree contains an unknown node")
            opcode = _ALU["and" if expr.op.value == "and" else "or"]
            self._emit_bool_bit(expr.operands[0], dst, rest, frame)
            for operand in expr.operands[1:]:
                with self._reserve_scratch(dst):
                    self._emit_bool_bit(operand, rest[0], rest[1:], frame)
                asm.alu8_rr(opcode, dst, rest[0])

    # -- N2.60: baseline SSE2 byte-sum reduction --------------------------
    def _emit_sse2_byte_sum_vector(self, plan: _Sse2BytesSum, frame: _Frame,
                                   index_register: int) -> None:
        """Sum the leading 16-byte blocks of ``plan`` with baseline SSE2.

        ``index_register`` holds ``plan.start`` on entry and
        ``plan.start + (plan.count // 16) * 16`` on exit, and the total of
        those elements is added into the accumulator (mod 2^64). Every
        instruction is x86-64 baseline SSE2 (no AVX or SSE4), the load is
        unaligned, and the bounds proof guarantees every 16-byte read stays
        inside the buffer. PSADBW against zero sums 8 bytes into each 16-bit
        result of its two 64-bit lanes; PADDQ accumulates those lanes and the
        horizontal add combines them. The vector total is at most
        ``255 * count`` with ``count <= 65536``, so no lane can wrap and the
        final 64-bit accumulator add is bit-identical to the scalar adds.
        """
        asm = self.asm
        disp = frame.slot(plan.buffer.id)
        full = plan.count // 16 * 16
        vector_end = plan.start + full
        self._forward = None
        asm.pxor_xmm(XMM0, XMM0)          # zero bytes for PSADBW
        asm.pxor_xmm(XMM1, XMM1)          # two 64-bit partial sums
        head = asm.label()
        asm.bind(head)
        asm.movdqu_load_indexed(XMM2, index_register, disp)
        asm.psadbw_xmm(XMM2, XMM0)
        asm.paddq_xmm(XMM1, XMM2)
        asm.alu_imm(0, index_register, 16)
        asm.cmp_ri32(index_register, vector_end)
        asm.jcc(CONDITIONS["b"], head)
        asm.movq_gpr_xmm(RAX, XMM1)
        asm.psrldq_xmm(XMM1, 8)
        asm.movq_gpr_xmm(RCX, XMM1)
        asm.alu_rr(_ALU["add"], RAX, RCX)
        acc_home = (frame.registers.get(plan.acc_binding.id)
                    if frame.registers else None)
        if acc_home is not None:
            asm.alu_rr(_ALU["add"], acc_home, RAX)
        else:
            asm.mem_alu_rr(_ALU["add"], frame.slot(plan.acc_binding.id), RAX)
        self._forward = None

    def _emit_sse2_bytes_sum_while(self, node: WhileIR, plan: _Sse2BytesSum,
                                   frame: _Frame) -> None:
        """Emit a counted ``<while>`` byte sum as SSE2 blocks plus scalar tail."""
        asm = self.asm
        index_id = plan.index_binding.id
        index_home = frame.registers.get(index_id) if frame.registers else None
        if index_home is not None:
            index_register = index_home
        else:
            # RAX/RCX/RDX are never language homes in this backend, so RDX
            # carries a slot-resident index across the vector loop.
            index_register = RDX
            asm.mov_load(index_register, frame.slot(index_id))
        full = plan.count // 16 * 16
        self._emit_sse2_byte_sum_vector(plan, frame, index_register)
        if plan.count == full:
            if index_home is None:
                asm.mov_store(frame.slot(index_id), index_register)
            return
        # 1..15 remaining elements: run the original body (load + index bump)
        # in a bottom-tested scalar loop. It is entered because the vector
        # loop stopped strictly below the bound, and it leaves the index at
        # the bound exactly like the scalar loop did.
        if index_home is None:
            asm.mov_store(frame.slot(index_id), index_register)
        tail = asm.label()
        asm.bind(tail)
        self._emit_stmts(node.body, frame)
        self._emit_condition_branch(node.test, frame, tail, when_true=True)

    def _emit_sse2_bytes_sum_repeat(self, node: RepeatIR, plan: _Sse2BytesSum,
                                    frame: _Frame) -> None:
        """Emit a counted indexed ``<for>`` byte sum as SSE2 blocks plus tail."""
        asm = self.asm
        index_id = plan.index_binding.id
        index_home = frame.registers.get(index_id) if frame.registers else None
        full = plan.count // 16 * 16
        if index_home is not None:
            index_register = index_home
        else:
            index_register = RDX
        if plan.start == 0:
            asm.zero_r32(index_register)
        else:
            asm.mov_ri(index_register, plan.start, bits=32)
        self._emit_sse2_byte_sum_vector(plan, frame, index_register)
        # The scalar indexed repeat rebuilds the visible index every turn;
        # emit the remaining <16 elements one by one with the same visible
        # values, then leave the visible index at its scalar exit value
        # (first + count - 1 in a slot, or the counter's count in an alias
        # register).
        for offset in range(full, plan.count):
            value = plan.start + offset
            if index_home is None:
                asm.mov_store_imm32(frame.slot(index_id), value)
            else:
                asm.mov_ri(index_register, value, bits=32)
            self._emit_stmts(node.body, frame)
        if index_home is None:
            asm.mov_store_imm32(frame.slot(index_id), plan.start + plan.count - 1)
        else:
            asm.mov_ri(index_register, plan.start + plan.count, bits=32)

    def _emit_repeat(self, node: RepeatIR, frame: _Frame) -> None:
        asm = self.asm
        if id(node) in self._simd_byte_sums:
            self._emit_sse2_bytes_sum_repeat(node, self._simd_byte_sums[id(node)], frame)
            return
        # Only ring0 Kernel keeps the 64-iteration cap; Linux and timed Ring3
        # share the signed 32-bit counter range.
        limit = 64 if self.kernel else MAX_LINUX_LOOP_TIMES
        if not 0 <= node.count <= limit:  # pragma: no cover - parser bound
            raise NativeBackendError(
                f"native backend: repeat count outside 0..{limit}")
        home = frame.counter(node)
        counter = None if home is not None else frame.temp(node)
        head, advance, end = asm.label(), asm.label(), asm.label()
        # A positive, unindexed repeat has no observable iteration number.
        # Count down to zero at the tail, avoiding the head CMP and the
        # unconditional back edge. Continue still consumes exactly one turn.
        # Keep indexed and zero-count loops on the existing path.
        if self._optimize_operands and node.index is None and node.count > 0:
            if home is None:
                asm.mov_store_imm32(counter, node.count)
            else:
                asm.mov_ri(home, node.count, bits=32)
            asm.bind(head)
            self._loops.append((advance, end))
            # Duplicate the cheap counter tail for a final if/else, avoiding
            # a taken jump to the shared tail on the first arm. Explicit
            # continue still reaches the shared advance label exactly once.
            last = node.body[-1] if node.body else None
            if (home is not None and isinstance(last, IfIR) and last.alternative
                    and self._select_plan(last, frame) is None):
                self._emit_stmts(node.body[:-1], frame)
                alternate = asm.label()
                if not self._branch_if_false(last.test, frame, alternate):
                    self._emit_expr(last.test, frame)
                    asm.alu_rr(_ALU["test"], RAX, RAX)
                    asm.jcc(CONDITIONS["e"], alternate)
                self._emit_stmts(last.body, frame)
                asm.dec_rr(home)
                asm.jcc(CONDITIONS["ne"], head)
                asm.jmp(end)
                asm.bind(alternate)
                self._emit_stmts(last.alternative, frame)
            else:
                self._emit_stmts(node.body, frame)
            self._loops.pop()
            asm.bind(advance)
            if home is None:
                if self._optimize_operands:
                    asm.mem_inc_dec(counter, False)
                else:
                    asm.mem_add_imm8(counter, 255)  # sign-extended imm8 = -1
            else:
                asm.dec_rr(home)
            asm.jcc(CONDITIONS["ne"], head)
            asm.bind(end)
            return
        first = node.first or 0
        # N2.81: an aliased index naming this counter register needs the counter
        # biased to ``first`` so its value IS the visible index; the bound moves
        # from ``count`` to ``first + count`` (still an imm32 compare). Loops
        # without the alias keep the 0-based counter and the LEA index copy.
        alias_bound = (_for_index_alias_bound(node)
                       if (home is not None and node.index is not None
                           and frame.registers is not None
                           and frame.registers.get(node.index.id) == home)
                       else None)
        bound = node.count if alias_bound is None else alias_bound
        if alias_bound is not None and first != 0:
            asm.mov_ri(home, first, bits=32)
        elif home is None:
            asm.mov_store_imm32(counter, 0)
        else:
            self._emit_zero_register(home)
        # N2.56: an indexed repeat has a literal positive count, so the body
        # always runs at least once and the head CMP/JAE is not needed. Test
        # the counter at the bottom where INC and CMP share one back edge.
        rotate = self._optimize_operands and node.count > 0
        asm.bind(head)
        if not rotate:
            if home is None:
                asm.mem_cmp_imm(counter, bound)
            else:
                asm.cmp_ri32(home, bound)
            asm.jcc(CONDITIONS["ae"], end)
        if (node.index is not None
                and not (frame.registers is not None
                         and node.index.id in frame.registers)
                and node.index.id not in frame.repeat_index_aliases):
            if home is None:
                asm.mov_load(RAX, counter)
                if 0 <= first < 2 ** 31:
                    asm.add_ri32(RAX, first)
                else:
                    asm.mov_ri(RCX, first)
                    asm.alu_rr(_ALU["add"], RAX, RCX)
            elif self._optimize_operands and 0 < first < 2 ** 31:
                # ``MOV RAX, home; ADD RAX, first`` is one ``LEA`` (N2.48).
                asm.lea_disp(RAX, home, first)
            else:
                asm.mov_rr(RAX, home)
                if 0 <= first < 2 ** 31:
                    asm.add_ri32(RAX, first)
                else:
                    asm.mov_ri(RCX, first)
                    asm.alu_rr(_ALU["add"], RAX, RCX)
            asm.mov_store(frame.slot(node.index.id), RAX)
            self._note_forward(("scalar", node.index.id))
        self._loops.append((advance, end))
        self._emit_stmts(node.body, frame)
        self._loops.pop()
        asm.bind(advance)
        if home is None:
            if self._optimize_operands:
                asm.mem_inc_dec(counter, True)
            else:
                asm.mem_add_imm8(counter, 1)
        else:
            asm.inc_rr(home)
        if rotate:
            if home is None:
                asm.mem_cmp_imm(counter, bound)
            else:
                asm.cmp_ri32(home, bound)
            asm.jcc(CONDITIONS["b"], head)
        else:
            asm.jmp(head)
        asm.bind(end)

    def _emit_while(self, node: WhileIR, frame: _Frame) -> None:
        asm = self.asm
        if id(node) in self._simd_byte_sums:
            self._emit_sse2_bytes_sum_while(node, self._simd_byte_sums[id(node)], frame)
            return
        if node.max_iterations is not None and id(node) in self._proven_loop_counters:
            # N2.50: the max= counter can never fire (see
            # _redundant_loop_counters), so emit the loop without it and keep
            # the unrotated shape: one test per iteration, no entry duplicate.
            head, advance, end = asm.label(), asm.label(), asm.label()
            if id(node) in self._entered_loop_counters:
                # N2.58: the entry value is a constant strictly below the
                # bound and the only write is v = v + 1 with no continue, so
                # the entry test is known true. Test at the bottom where the
                # comparison already branches back: the head CMP/Jcc and the
                # unconditional JMP collapse into one CMP and one Jcc.
                # N2.59: a tiny body whose trip count divides by the repeat
                # factor is emitted that many times per bottom test.
                factor = self._unrolled_loops.get(id(node), 1)
                asm.bind(head)
                self._loops.append((advance, end))
                for _ in range(factor):
                    self._emit_stmts(node.body, frame)
                self._loops.pop()
                asm.bind(advance)
                self._emit_condition_branch(node.test, frame, head, when_true=True)
                asm.bind(end)
                return
            asm.bind(head)
            if not self._branch_if_false(node.test, frame, end):
                self._emit_expr(node.test, frame)
                asm.alu_rr(_ALU["test"], RAX, RAX)
                asm.jcc(CONDITIONS["e"], end)
            self._loops.append((advance, end))
            self._emit_stmts(node.body, frame)
            self._loops.pop()
            asm.bind(advance)
            asm.jmp(head)
            asm.bind(end)
            return
        if node.max_iterations is None:
            # Linux <while test="..."> with no max=: loop while the guard holds.
            head, advance, end = asm.label(), asm.label(), asm.label()
            if self._optimize_operands:
                # Rotated loop: one entry guard, then each iteration ends with
                # the condition branching straight back to the body. The test
                # runs once before entry and once after every body (continue
                # reaches the same bottom test; break skips both it and the
                # back edge), so evaluation count, order and faults match.
                if not self._branch_if_false(node.test, frame, end):
                    self._emit_expr(node.test, frame)
                    asm.alu_rr(_ALU["test"], RAX, RAX)
                    asm.jcc(CONDITIONS["e"], end)
                asm.bind(head)
                self._loops.append((advance, end))
                self._emit_stmts(node.body, frame)
                self._loops.pop()
                asm.bind(advance)
                if isinstance(node.test, (CompareIR, BoolOpIR, NotIR)):
                    self._emit_condition_branch(node.test, frame, head, when_true=True)
                else:
                    self._emit_expr(node.test, frame)
                    asm.alu_rr(_ALU["test"], RAX, RAX)
                    asm.jcc(CONDITIONS["ne"], head)
                asm.bind(end)
                return
            asm.bind(head)
            if not self._branch_if_false(node.test, frame, end):
                self._emit_expr(node.test, frame)
                asm.alu_rr(_ALU["test"], RAX, RAX)
                asm.jcc(CONDITIONS["e"], end)
            self._loops.append((advance, end))
            self._emit_stmts(node.body, frame)
            self._loops.pop()
            asm.bind(advance)
            asm.jmp(head)
            asm.bind(end)
            return
        home = frame.counter(node)
        counter = None if home is not None else frame.temp(node)
        head, advance, end = asm.label(), asm.label(), asm.label()
        if home is None:
            asm.mov_store_imm32(counter, 0)
        else:
            self._emit_zero_register(home)
        asm.bind(head)
        if home is None:
            asm.mem_cmp_imm(counter, node.max_iterations)
        else:
            asm.cmp_ri32(home, node.max_iterations)
        asm.jcc(CONDITIONS["ae"], end)
        if not self._branch_if_false(node.test, frame, end):
            self._emit_expr(node.test, frame)
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["e"], end)
        self._loops.append((advance, end))
        self._emit_stmts(node.body, frame)
        self._loops.pop()
        asm.bind(advance)
        if home is None:
            if self._optimize_operands:
                asm.mem_inc_dec(counter, True)
            else:
                asm.mem_add_imm8(counter, 1)
        else:
            asm.inc_rr(home)
        asm.jmp(head)
        asm.bind(end)

    # -- expressions -----------------------------------------------------
    def _emit_alu_imm(self, digit: int, dst: int, value: int) -> None:
        """Group-1 ALU immediate, with INC/DEC for ADD/SUB by one (N2.29).

        ``INC r64`` and ``DEC r64`` are one byte shorter than ``ADD/SUB r64,
        imm8``. They set ZF/SF/OF/PF like the arithmetic and leave CF alone;
        nothing in this backend reads CF without a preceding CMP, and the
        statement's own comparison always sets it, so the value and every
        branch condition are unchanged.
        """
        if self._optimize_operands and value == 1:
            if digit == 0:
                self.asm.inc_rr(dst)
                return
            if digit == 5:
                self.asm.dec_rr(dst)
                return
        self.asm.alu_imm(digit, dst, value)

    def _normalize_call_result(self, expr: CallIR) -> None:
        """Normalize a call result, skipping a redundant MOV EAX,EAX.

        A function declared to return an unsigned 32-bit type returns the value
        of its own u32 <return> expression, which is already canonical in RAX,
        so the clear at the call site would rewrite the same bits.
        """
        type_ = expr.type
        if (self._optimize_operands and isinstance(type_, Type) and type_.integer
                and type_.width == 32 and not type_.signed):
            return
        self._normalize(type_)

    def _normalize_binary(self, expr: BinaryIR) -> None:
        """Normalize a binary result, skipping a provably redundant MOV EAX,EAX.

        A 32-bit unsigned result is stored in canonical form with the upper
        half cleared (``MOV EAX, EAX``). XOR, OR, AND and a right shift of
        canonical u32 operands cannot set a bit above bit 31, so the 64-bit
        instruction already leaves RAX canonical and the clear is skipped.
        """
        if self._optimize_operands and (id(expr) in self._exact_u32
                                        or _keeps_u32_canonical(expr)):
            return
        self._normalize(expr.type)

    def _normalize(self, type_: Type | StructType) -> None:
        """Force the canonical 64-bit form of a 32-bit result into RAX."""
        if isinstance(type_, StructType) or type_ in (Type.BOOL, Type.VOID):
            return
        if type_.width == 32:
            if type_.signed:
                self.asm.movsxd_rax_eax()
            else:
                self.asm.mov_rr(RAX, RAX, bits=32)   # MOV EAX, EAX zero-extends

    def _guard_index(self, length: int, *, reg: int = RAX) -> None:
        """Trap when the unsigned index register is not below ``length``."""
        asm = self.asm
        if self._optimize_operands:
            asm.cmp_ri32(reg, length)
            asm.jcc(CONDITIONS["ae"], self._helper("fault_array_bounds"))
            return
        ok = asm.label()
        asm.cmp_ri32(reg, length)
        asm.jcc(CONDITIONS["b"], ok)
        asm.call(self._helper("fault_array_bounds"))
        asm.ud2()
        asm.bind(ok)

    def _guard_register(self, reg: int, bound_reg: int, *, inclusive: bool = False) -> None:
        """Trap unless unsigned ``reg`` is below (or <=) ``bound_reg``."""
        asm = self.asm
        if self._optimize_operands:
            asm.alu_rr(_ALU["cmp"], reg, bound_reg)
            asm.jcc(CONDITIONS["a" if inclusive else "ae"],
                     self._helper("fault_array_bounds"))
            return
        ok = asm.label()
        asm.alu_rr(_ALU["cmp"], reg, bound_reg)
        asm.jcc(CONDITIONS["be" if inclusive else "b"], ok)
        asm.call(self._helper("fault_array_bounds"))
        asm.ud2()
        asm.bind(ok)

    # -- whole struct values (M2-UX28) ------------------------------------
    def _struct_static_disp(self, expr: ExprIR, frame: _Frame) -> int | None:
        """A static frame displacement for one whole struct block, or None.

        A variable, a whole nested member and one literal-indexed struct array
        element all sit at an offset known at build time, so copying them needs
        no address register at all.
        """
        if isinstance(expr, VarIR):
            return frame.slot(expr.binding.id)
        if isinstance(expr, FieldIR):
            return frame.field_slot(expr.binding.id, expr.index)
        if isinstance(expr, ArrayLoadIR) and isinstance(expr.index, LiteralIR):
            array = expr.array.type
            if (isinstance(array, ArrayType) and isinstance(array.element, StructType)
                    and 0 <= expr.index.value < array.length):
                return (frame.slot(expr.array.id)
                        + 8 * expr.index.value * _slot_count(array.element))
        if isinstance(expr, ArrayFieldIR) and isinstance(expr.index, LiteralIR):
            array = expr.array.type
            if (isinstance(array, ArrayType) and isinstance(array.element, StructType)
                    and 0 <= expr.index.value < array.length):
                return (frame.slot(expr.array.id)
                        + 8 * expr.index.value * _slot_count(array.element)
                        + 8 * expr.field_index)
        return None

    def _emit_struct_address(self, expr: ExprIR, frame: _Frame) -> None:
        """Leave the address of one whole struct value in RAX.

        A struct-returning call is run into its own scratch block first, so the
        address always names memory the caller owns and the callee's result is
        copied exactly once.
        """
        asm = self.asm
        if isinstance(expr, CallIR):
            disp = frame.scratch_slot(id(expr))
            self._emit_call(expr, frame, struct_return=disp)
            asm.lea(RAX, disp)
            return
        disp = self._struct_static_disp(expr, frame)
        if disp is not None:
            asm.lea(RAX, disp)
            return
        if isinstance(expr, (ArrayLoadIR, ArrayFieldIR)):
            array = expr.array.type
            if not (isinstance(array, ArrayType)
                    and isinstance(array.element, StructType)):  # pragma: no cover
                raise NativeBackendError(
                    "native backend: struct element access on a non-struct array")
            self._emit_expr(expr.index, frame)
            if (expr.bounds is BoundsRule.RUNTIME_CHECKED
                    and id(expr) not in self._unguarded):
                self._guard_index(array.length)
            elif expr.bounds is not BoundsRule.STATIC_IN_RANGE \
                    and id(expr) not in self._unguarded:
                raise NativeBackendError("native backend: unknown array bounds rule")
            stride = _slot_count(array.element)
            if stride > 1:
                asm.imul_imm(RAX, RAX, stride)
            offset = 8 * expr.field_index if isinstance(expr, ArrayFieldIR) else 0
            asm.lea_scaled_disp(RAX, RBP, RAX, 8,
                                frame.slot(expr.array.id) + offset)
            return
        raise NativeBackendError(
            f"native backend: {type(expr).__name__} does not denote a whole "
            "struct value")

    def _emit_struct_copy(self, source: ExprIR, target: int | None, slots: int,
                          frame: _Frame) -> None:
        """Copy one whole struct value slot by slot.

        ``target`` is the frame displacement of the destination block, or None
        when RAX already holds its address (one checked struct array element).
        Two registers are scratch: RDX holds the slot, and the destination
        address is parked on the stack while the source address is computed,
        because that computation may itself call a struct-returning function.
        """
        asm = self.asm
        if target is None:
            asm.push(RAX)
            self._emit_struct_address(source, frame)
            asm.pop(RCX)
            for slot in range(slots):
                asm.mov_load_base(RDX, RAX, 8 * slot)
                asm.mov_store_base(RCX, 8 * slot, RDX)
            return
        self._emit_struct_address(source, frame)
        for slot in range(slots):
            asm.mov_load_base(RDX, RAX, 8 * slot)
            asm.mov_store(target + 8 * slot, RDX)

    def _emit_struct_element_store(self, node, frame: _Frame) -> None:
        """Store one whole struct value into one checked struct array element."""
        asm = self.asm
        array = node.array.type
        if not (isinstance(array, ArrayType)
                and isinstance(array.element, StructType)):  # pragma: no cover
            raise NativeBackendError(
                "native backend: struct element store on a non-struct array")
        self._emit_expr(node.index, frame)
        if (node.bounds is BoundsRule.RUNTIME_CHECKED
                and id(node) not in self._unguarded):
            self._guard_index(array.length)
        stride = _slot_count(array.element)
        if stride > 1:
            asm.imul_imm(RAX, RAX, stride)
        offset = 8 * node.field_index if isinstance(node, ArraySetFieldIR) else 0
        asm.lea_scaled_disp(RAX, RBP, RAX, 8, frame.slot(node.array.id) + offset)
        self._emit_struct_copy(node.value, None, _slot_count(node.value.type), frame)

    def _emit_zero_accumulator(self, bits: int = 64) -> None:
        """Load zero into RAX: the two-byte XOR idiom inside the gate (N2.21/N2.26).

        ``XOR EAX, EAX`` (``31 C0``, two bytes) is one byte shorter than
        ``XOR RAX, RAX`` (``48 31 C0``) and writes the same 64-bit zero because
        a 32-bit write zero-extends. Every caller loads a value into RAX, not
        flags: no branch, SETcc or CMOV reads flags set before a literal load.
        Outside the gate (Ring3, kernel) the original MOV stays with the
        caller's width, so those artifacts are byte-identical.
        """
        if self._optimize_operands:
            if self._rax_zero_at == self.asm.position():
                return
            self.asm.zero_r32(RAX)
            self._rax_zero_at = self.asm.position()
        else:
            self.asm.mov_ri(RAX, 0, bits=bits)

    def _zero_reg_gated(self, reg: int) -> None:
        """Zero ``reg`` with the shortest idiom this target allows (N2.26).

        Inside the Linux gate a register below R8 zeroes with the two-byte
        32-bit XOR (``31 C0``); a REX register and every Ring3/kernel artifact
        keep the 64-bit XOR byte for byte.
        """
        before = self.asm.position()
        if self._optimize_operands and reg < 8:
            self.asm.zero_r32(reg)
        else:
            self.asm.alu_rr(_ALU["xor"], reg, reg)
        if reg != RAX:
            self._note_rax_zero_kept(before)

    def _emit_zero_register(self, reg: int) -> None:
        """Zero any register: the 32-bit XOR idiom inside the gate (N2.25).

        ``XOR r32, r32`` is two bytes (three with REX) against the five or six
        of ``MOV r32, 0`` and writes the same 64-bit zero because a 32-bit
        write zero-extends. Every caller here wants a zero value, not flags:
        each is followed by an instruction that defines the flags before any
        read (a loop-head CMP, DIV, or the normalisation and the next test).
        Outside the gate (Ring3, kernel) the original ``MOV r32, 0`` stays, so
        those artifacts are byte-identical.
        """
        before = self.asm.position()
        if self._optimize_operands:
            if reg < 8:
                self.asm.zero_r32(reg)
            else:
                self.asm.alu_rr(_ALU["xor"], reg, reg)
        else:
            self.asm.mov_ri(reg, 0, bits=32)
        if reg != RAX:
            self._note_rax_zero_kept(before)

    def _emit_expr(self, expr: ExprIR, frame: _Frame) -> None:
        asm = self.asm
        if isinstance(expr.type, StructType):  # pragma: no cover - guarded by IR
            raise NativeBackendError(
                "native backend: a whole struct value has no scalar form")
        if self._optimize_constants and isinstance(expr, (BinaryIR, UnaryIR, ConvertIR)):
            value = _constant_value(expr)
            if value is not None:
                # The whole subtree is constant: emit its value, not its work.
                home = frame.constant(value)
                if home is None:
                    if value == 0:
                        self._emit_zero_accumulator()
                    elif self._allow_rip_literal() and _rip_literal(value):
                        asm.mov_load_rip_data(RAX, self._wide_const(value))
                    else:
                        asm.mov_ri(RAX, value)
                else:
                    asm.mov_rr(RAX, home)
                return
        if isinstance(expr, LiteralIR):
            home = frame.constant(expr.value)
            if home is None:
                if expr.value == 0:
                    self._emit_zero_accumulator()
                elif self._allow_rip_literal() and _rip_literal(expr.value):
                    asm.mov_load_rip_data(RAX, self._wide_const(expr.value))
                else:
                    asm.mov_ri(RAX, expr.value)
            else:
                asm.mov_rr(RAX, home)
        elif isinstance(expr, VarIR):
            binding_id = expr.binding.id
            key = ("scalar", binding_id)
            if not self._forwarded_load(key):
                frame.load(asm, RAX, binding_id)
                self._note_forward(key)
        elif isinstance(expr, FieldIR):
            key = ("field", expr.binding.id, expr.index)
            if not self._forwarded_load(key):
                asm.mov_load(RAX, frame.field_slot(expr.binding.id, expr.index))
                self._note_forward(key)
        elif isinstance(expr, (ArrayLoadIR, ArrayFieldIR)):
            if isinstance(expr, ArrayLoadIR) and isinstance(expr.array.type, BytesType):
                self._emit_bytes_load(expr, frame)
                return
            location = (self._static_element(expr.array, expr.index, expr.bounds, frame)
                        if isinstance(expr, ArrayLoadIR) else None)
            if location is not None:
                self._emit_element_load(
                    ("element", expr.array.id, expr.index.value), RAX, location)
                return
            if isinstance(expr, ArrayLoadIR) and (
                    expr.array.id in self._static_arrays
                    or (isinstance(expr.array.type, ArrayType)
                        and expr.array.type.length is None)):
                self._emit_flat_load(expr, frame)
                return
            if (isinstance(expr, ArrayLoadIR)
                    and expr.array.id in self._readonly_arrays):
                self._emit_readonly_load(expr, frame)
                return
            index = self._homed_array_index(expr, frame) if isinstance(expr, ArrayLoadIR) else None
            folded = (self._homed_index_fold(expr, frame)
                      if index is None and isinstance(expr, ArrayLoadIR) else None)
            slot_folded = (self._slot_index_fold(expr, frame)
                           if index is None and folded is None
                           and isinstance(expr, ArrayLoadIR) else None)
            if index is not None:
                asm.mov_load_indexed(RAX, index, frame.slot(expr.array.id))
            elif folded is not None:
                reg, delta = folded
                asm.mov_load_indexed(RAX, reg, frame.slot(expr.array.id) + delta)
            elif slot_folded is not None:
                binding_id, slot, delta = slot_folded
                if not self._forwarded_load(("scalar", binding_id)):
                    asm.mov_load(RAX, slot)
                asm.mov_load_indexed(RAX, RAX, frame.slot(expr.array.id) + delta)
            else:
                disp = self._indexed_address(expr, frame)
                asm.mov_load_indexed(RAX, RAX, disp)
        elif isinstance(expr, ConvertIR):
            self._emit_expr(expr.argument, frame)
            if not (self._optimize_operands
                    and (id(expr) in self._exact_u32 or _keeps_u32_after_convert(expr))):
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

    def _narrowing_u32_noop(self, expr: ExprIR) -> bool:
        """A u64 -> u32 narrowing the range proof keeps inside 32 bits.

        When the source value is already proven below 2**32 the truncation
        leaves it unchanged, so the conversion is a free leaf (N2.51 probe).
        """
        if not isinstance(expr, ConvertIR):
            return False
        target, source = expr.type, expr.argument.type
        return (isinstance(target, Type) and isinstance(source, Type)
                and target.integer and source.integer
                and not target.signed and not source.signed
                and target.width == 32 and source.width == 64
                and id(expr) in self._exact_u32)

    def _is_leaf(self, expr: ExprIR, frame: _Frame) -> bool:
        """True for an operand that is a single non-faulting register load.

        A literal, a resolved scalar local (slot or register home) and an array
        element with a statically proven literal index each cost exactly one
        load -- from a slot or from a register -- with no call, no fault and no
        other register touched. That is what makes such an operand fit either
        side of a commutative instruction.
        """
        if _widening_u32_to_u64(expr):
            return self._is_leaf(expr.argument, frame)
        if self._narrowing_u32_noop(expr):
            return self._is_leaf(expr.argument, frame)
        if isinstance(expr, (LiteralIR, VarIR, FieldIR)):
            return True
        if isinstance(expr, ArrayLoadIR):
            if self._static_element(expr.array, expr.index,
                                    expr.bounds, frame) is not None:
                return True
            if (self._optimize_operands
                    and isinstance(expr.array.type, ArrayType)
                    and expr.array.type.length is not None
                    and expr.array.id not in self._static_arrays
                    and not isinstance(expr.array.type, BytesType)
                    and (expr.bounds is BoundsRule.STATIC_IN_RANGE
                         or id(expr) in self._unguarded)):
                index = self._homed_operand(expr.index, frame)
                if index is not None and index not in (RSP, RBP):
                    return True
                if self._homed_index_fold(expr, frame) is not None:
                    return True
                if self._slot_index_fold(expr, frame) is not None:
                    return True
                if isinstance(expr.index, VarIR):
                    if self._slot_operand(expr.index, frame) is not None:
                        return True
        return False

    def _forwarded_leaf_key(self, expr: ExprIR, frame: _Frame) -> tuple | None:
        """The forwarding key a leaf load would look up, if any (N2.19).

        When the accumulator already holds this leaf's value (the adjacent
        store-to-load fact of N2.7), the general path is one register copy --
        or none -- and beats reloading the leaf into a destination register,
        so every leaf-to-destination rule defers to it.
        """
        if isinstance(expr, VarIR):
            return ("scalar", expr.binding.id)
        if isinstance(expr, FieldIR):
            return ("field", expr.binding.id, expr.index)
        if isinstance(expr, ArrayLoadIR) and isinstance(expr.index, LiteralIR):
            location = self._static_element(expr.array, expr.index, expr.bounds, frame)
            if location is not None:
                return ("element", expr.array.id, expr.index.value)
        return None

    def _is_forwarded_leaf(self, expr: ExprIR, frame: _Frame) -> bool:
        key = self._forwarded_leaf_key(expr, frame)
        return key is not None and self._forwarded_load(key)

    def _emit_leaf_let(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """``<let>``/``<set>`` straight into its own home for a leaf (N2.18/19).

        When the bound value is a single non-faulting load -- a literal, a
        scalar local, a struct field or a statically proven array element --
        the value is loaded once, directly into the destination's register
        home: the ``MOV dst, RAX`` copy and the ``MOV RAX, src`` reload the
        accumulator model would otherwise emit both disappear. A local whose
        home is already ``dst`` (including a coalesced copy, N2.19) emits
        nothing. The load is exactly the one the general path would perform
        for the value, so no fault or evaluation order changes, and RAX no
        longer holds the result, which is why the forwarded-load fact is
        cleared. A value already forwarded in RAX defers to the general path.
        """
        if not self._optimize_operands:
            return False
        if not self._is_leaf(expr, frame):
            return False
        if self._is_forwarded_leaf(expr, frame):
            return False
        if not self._emit_leaf(expr, frame, dst):
            return False
        self._forward = None
        return True

    def _emit_slot_element_update(self, slot: int, node: StoreIR, frame: _Frame) -> bool:
        """Emit ``a[i] = a[i] op k`` straight into the element's slot (N2.36).

        The element is a statically proven literal index whose home is a stack
        slot and the stored value is that same element combined with a literal
        operand: ``INC/DEC [slot]`` or ``op [slot], imm32`` replaces the load /
        apply / store round trip. A literal cannot fault and the load is a
        fixed in-range element, so the evaluation order is unchanged.
        """
        if not self._optimize_operands:
            return False
        expr = node.value
        if not isinstance(expr, BinaryIR) or expr.type not in (Type.U64, Type.I64):
            return False
        digits = {BinaryOp.ADD: 0, BinaryOp.OR: 1, BinaryOp.AND: 4,
                  BinaryOp.SUB: 5, BinaryOp.XOR: 6}
        digit = digits.get(expr.op)
        if digit is None or not isinstance(node.index, LiteralIR):
            return False
        for load, other, is_left in ((expr.left, expr.right, True),
                                     (expr.right, expr.left, False)):
            if not isinstance(load, ArrayLoadIR) or not isinstance(other, LiteralIR):
                continue
            if expr.op is BinaryOp.SUB and not is_left:
                continue
            if load.array.id != node.array.id or load.bounds is not BoundsRule.STATIC_IN_RANGE:
                continue
            if not (isinstance(load.index, LiteralIR)
                    and load.index.value == node.index.value):
                continue
            immediate = self._signed_imm32(other)
            if immediate is None:
                continue
            if immediate == 1 and expr.op in (BinaryOp.ADD, BinaryOp.SUB):
                self.asm.mem_inc_dec(slot, expr.op is BinaryOp.ADD)
            else:
                self.asm.mem_alu_imm(digit, slot, immediate)
            self._forward = None
            return True
        return False

    def _emit_indexed_element_update(self, node: StoreIR, frame: _Frame) -> bool:
        """Emit ``a[i] = a[i] op k`` for a computed index straight in memory (N2.38).

        N2.36 did this for a statically proven literal index whose home is a
        stack slot. The same shape appears with a variable index: the load and
        the store name the same array binding and the same index binding, both
        are runtime-checked against the same length, and the stored value is
        that element combined with a literal operand. One guard and
        ``INC/DEC [rbp + index*8 + disp]`` or ``op [rbp + index*8 + disp], imm32``
        replace the load / apply / store round trip. The guard checks the same
        binding against the same length at the position the load's guard took,
        the literal cannot fault, and the element is a 64-bit word, so
        evaluation order and faults are unchanged. The index is named by the
        instruction (its register home, or RAX after its own load); the
        forwarding fact is cleared because RAX no longer holds the result.

        N2.78 extends the non-literal side: when the other operand is any
        call-free value instead of a literal, a register-homed index names the
        destination and the value is the source of
        ``op [rbp + index*8 + disp], reg`` (RCX for a leaf, RAX otherwise). The
        guard is still emitted before the value is evaluated, so a faulting
        value keeps its place after the index's own bounds fault.
        """
        if not self._optimize_operands:
            return False
        if not isinstance(node.index, VarIR) or node.bounds is not BoundsRule.RUNTIME_CHECKED:
            return False
        array_type = node.array.type
        if (not isinstance(array_type, ArrayType) or array_type.length is None
                or node.array.id in self._static_arrays):
            return False
        expr = node.value
        if not isinstance(expr, BinaryIR) or expr.type not in (Type.U64, Type.I64):
            return False
        digits = {BinaryOp.ADD: 0, BinaryOp.OR: 1, BinaryOp.AND: 4,
                  BinaryOp.SUB: 5, BinaryOp.XOR: 6}
        digit = digits.get(expr.op)
        if digit is None:
            return False
        for load, other, is_left in ((expr.left, expr.right, True),
                                     (expr.right, expr.left, False)):
            if not isinstance(load, ArrayLoadIR):
                continue
            if expr.op is BinaryOp.SUB and not is_left:
                continue
            if load.array.id != node.array.id or load.bounds is not BoundsRule.RUNTIME_CHECKED:
                continue
            if not (isinstance(load.index, VarIR)
                    and load.index.binding.id == node.index.binding.id):
                continue
            immediate = (self._signed_imm32(other)
                         if isinstance(other, LiteralIR) else None)
            if immediate is None:
                if not _call_free_expr(other):
                    continue
            asm = self.asm
            disp = frame.slot(node.array.id)
            index = self._homed_operand(node.index, frame)
            if index is not None and index not in frame.homes():
                index = None
            if immediate is None:
                # N2.78: the other operand is any call-free value, not just a
                # literal. The element is read-modify-written in place with the
                # value as a register source (``ADD [rbp + index*8 + disp], RCX``
                # / ``..., RAX``): the duplicate load of the destination and the
                # store back both disappear. The index must already be a stable
                # home so evaluating the value cannot overwrite it; the value's
                # own evaluation then happens at the same point in the source
                # order as the original (after the index and its guard). The
                # matching load of the destination is unguarded only when the
                # guard is already proven, so one guard covers both accesses.
                if index is None:
                    continue
                if id(node) not in self._unguarded or id(load) not in self._unguarded:
                    self._guard_index(array_type.length, reg=index)
                if self._emit_leaf(other, frame, RCX):
                    source = RCX
                else:
                    self._emit_expr(other, frame)
                    source = RAX
                asm.mem_alu_rr_indexed(_ALU_RMW[_BINARY_ALU[expr.op]], index, disp, source)
                self._forward = None
                self._compare_left_slot = None
                return True
            if index is None:
                self._emit_expr(node.index, frame)
                index = RAX
            if id(node) not in self._unguarded:
                self._guard_index(array_type.length, reg=index)
            if immediate == 1 and expr.op in (BinaryOp.ADD, BinaryOp.SUB):
                asm.mem_inc_dec_indexed(index, disp, expr.op is BinaryOp.ADD)
            else:
                asm.mem_alu_imm_indexed(digit, index, disp, immediate)
            self._forward = None
            return True
        return False

    def _emit_slot_literal(self, slot: int, expr: ExprIR, frame: _Frame) -> bool:
        """Store a literal straight into a frame slot as an immediate (N2.24).

        A slot write of a literal is ``MOV eax, imm`` plus ``MOV [slot], rax``;
        when the value fits a sign-extended imm32 the instruction can name the
        slot itself (``MOV qword [rbp+disp], imm32``). The literal cannot fault
        and nothing reads RAX afterwards, so evaluation order is unchanged; the
        forwarding fact is cleared because RAX no longer holds the value.
        """
        if not self._optimize_operands:
            return False
        immediate = self._signed_imm32(expr)
        if immediate is None or immediate == 0:
            # Zero already has a shorter idiom (XOR reg,reg + store).
            return False
        before = self.asm.position()
        self.asm.mov_store_imm32(slot, immediate)
        self._note_rax_zero_kept(before)
        self._forward = None
        return True

    def _emit_slot_leaf(self, slot: int, expr: ExprIR, frame: _Frame) -> bool:
        """Store a register-resident leaf straight into a frame slot (N2.37).

        A slot-homed local bound from a value that already lives in a
        register -- a register home, a pooled wide literal or a statically
        proven element home -- was lowered as ``MOV RAX, reg`` plus
        ``MOV [slot], RAX``. The store can name that register directly
        (``MOV [rbp+disp], reg``): one instruction, no accumulator round
        trip. Nothing else reads RAX afterwards, so evaluation order is
        unchanged; the forwarding fact is cleared because RAX no longer
        holds the value. A leaf still in memory (a slot local, a field) or
        a value already forwarded in RAX keeps the general path, which
        would only trade one load for the other.
        """
        if not self._optimize_operands:
            return False
        if self._is_forwarded_leaf(expr, frame):
            return False
        register = self._homed_operand(expr, frame)
        if register is None:
            return False
        before = self.asm.position()
        self.asm.mov_store(slot, register)
        self._note_rax_zero_kept(before)
        self._forward = None
        return True

    def _emit_leaf(self, expr: ExprIR, frame: _Frame, reg: int) -> bool:
        """Load a leaf operand straight into ``reg``; False when not a leaf."""
        asm = self.asm
        if _widening_u32_to_u64(expr):
            return self._emit_leaf(expr.argument, frame, reg)
        if self._narrowing_u32_noop(expr):
            return self._emit_leaf(expr.argument, frame, reg)
        if isinstance(expr, LiteralIR):
            home = frame.constant(expr.value)
            if home is not None:
                if reg != home:
                    asm.mov_rr(reg, home)
            elif self._allow_rip_literal() and _rip_literal(expr.value):
                # N2.63: a value only MOVABS can name is read from its pooled
                # .data word with a seven-byte RIP-relative load.
                asm.mov_load_rip_data(reg, self._wide_const(expr.value))
            elif expr.value == 0 and self._optimize_operands:
                # The 32-bit XOR zero idiom (2 B, 3 B with REX) is one byte
                # shorter than the 64-bit form and zero-extends to the same
                # 64-bit zero; every caller only reads flags set after this load.
                before = asm.position()
                if reg < 8:
                    asm.zero_r32(reg)
                else:
                    asm.alu_rr(_ALU["xor"], reg, reg)
                if reg != RAX:
                    self._note_rax_zero_kept(before)
            else:
                asm.mov_ri(reg, expr.value)
            return True
        if isinstance(expr, VarIR):
            frame.load(asm, reg, expr.binding.id)
            return True
        if isinstance(expr, FieldIR):
            asm.mov_load(reg, frame.field_slot(expr.binding.id, expr.index))
            return True
        if isinstance(expr, ArrayLoadIR):
            location = self._static_element(expr.array, expr.index, expr.bounds, frame)
            if location is not None:
                self._load_element(reg, location)
                return True
            if (self._optimize_operands
                    and isinstance(expr.array.type, ArrayType)
                    and expr.array.type.length is not None
                    and expr.array.id not in self._static_arrays
                    and not isinstance(expr.array.type, BytesType)
                    and (expr.bounds is BoundsRule.STATIC_IN_RANGE
                         or id(expr) in self._unguarded)):
                readonly = expr.array.id in self._readonly_arrays
                blob = self._readonly_blob(expr.array.id) if readonly else None
                index = self._homed_operand(expr.index, frame)
                if index is not None and index not in (RSP, RBP):
                    if readonly:
                        self.asm.mov_load_indexed_abs(reg, index, blob)
                    else:
                        self.asm.mov_load_indexed(reg, index, frame.slot(expr.array.id))
                    return True
                folded = self._homed_index_fold(expr, frame)
                if folded is not None:
                    home, delta = folded
                    if readonly:
                        self.asm.mov_load_indexed_abs(reg, home, blob, delta)
                    else:
                        self.asm.mov_load_indexed(
                            reg, home, frame.slot(expr.array.id) + delta)
                    return True
                slot_folded = self._slot_index_fold(expr, frame)
                if slot_folded is not None:
                    _, slot, delta = slot_folded
                    self.asm.mov_load(reg, slot)
                    if readonly:
                        self.asm.mov_load_indexed_abs(reg, reg, blob, delta)
                    else:
                        self.asm.mov_load_indexed(
                            reg, reg, frame.slot(expr.array.id) + delta)
                    return True
                if isinstance(expr.index, VarIR):
                    slot = self._slot_operand(expr.index, frame)
                    if slot is not None:
                        self.asm.mov_load(reg, slot)
                        if readonly:
                            self.asm.mov_load_indexed_abs(reg, reg, blob)
                        else:
                            self.asm.mov_load_indexed(reg, reg, frame.slot(expr.array.id))
                        return True
        return False

    def _homed_operand(self, expr: ExprIR, frame: _Frame) -> int | None:
        """A register that already holds this operand's value, else None (N2.9).

        The accumulator model keeps one side in RAX and copies the other into
        RCX before the operation. When that operand already lives in a register
        -- a register scalar home (N2.5), a register array element reached by a
        literal index (N2.7), or a pooled wide literal (N2.9) -- the copy is a
        register-to-register move the encoding can name directly as the
        instruction's source operand. Nothing is emitted here and no value is
        written: the caller passes the register to ``alu_rr``/``imul_rr``, so
        evaluation order, faults and every other register stay exactly as they
        were. RAX is never returned because it is the accumulator itself.
        """
        if not self._optimize_operands:
            return None
        register: int | None = None
        if isinstance(expr, VarIR):
            if frame.registers is not None:
                register = frame.registers.get(expr.binding.id)
        elif isinstance(expr, LiteralIR):
            register = frame.constant(expr.value)
        elif isinstance(expr, ArrayLoadIR):
            location = self._static_element(expr.array, expr.index, expr.bounds, frame)
            if location is not None and location[0] == "home":
                register = location[1]
        if register is None or register == RAX:
            return None
        return register

    def _slot_operand(self, expr: ExprIR, frame: _Frame) -> int | None:
        """Displacement of a leaf operand kept in its stack slot, else None (N2.20).

        The mirror of ``_homed_operand``: a scalar local without a register
        home, a struct field (a struct binding always keeps its slot block) or
        a statically proven array element that kept its slot. Each is one
        non-faulting ``MOV reg, [rbp+disp]`` on the general path, so an
        instruction that can name the memory operand directly reads exactly the
        same word with the same fault behaviour. A register home, a pooled
        literal, a ``.bss`` array element or any computed expression returns
        None and keeps the general path.
        """
        if not self._optimize_operands:
            return None
        if isinstance(expr, VarIR):
            if not isinstance(expr.binding.type, Type):
                return None
            if frame.registers is not None and expr.binding.id in frame.registers:
                return None
            return frame.slots.get(expr.binding.id)
        if isinstance(expr, FieldIR):
            base = frame.slots.get(expr.binding.id)
            return None if base is None else base + 8 * expr.index
        if isinstance(expr, ArrayLoadIR):
            location = self._static_element(expr.array, expr.index, expr.bounds, frame)
            if location is not None and location[0] == "slot":
                return location[1]
        return None

    def _emit_right_operand(self, expr: ExprIR, frame: _Frame,
                            *, allow_scratch: bool = True) -> int:
        """Keep the left in RAX for a non-faulting scalar RHS.

        Only a leaf (see ``_is_leaf``) can be loaded directly into RCX. All
        nested expressions retain the original left-to-right spill path,
        including calls, checked array loads and faulting arithmetic.
        """
        asm = self.asm
        if self._optimize_operands and self._emit_leaf(expr, frame, RCX):
            return RCX
        if (self._optimize_operands and isinstance(expr, BinaryIR)
                and expr.type in (Type.U64, Type.I64)
                and (expr.op in _BINARY_ALU or expr.op in (BinaryOp.DIV, BinaryOp.MOD))
                and isinstance(expr.right, LiteralIR)
                and self._is_leaf(expr.left, frame)
                and not self._is_forwarded_leaf(expr.left, frame)
                and self._emit_leaf_binary(RCX, expr, frame)):
            return RCX
        if (self._optimize_operands and allow_scratch and frame is not None
                and _call_free_expr(expr)):
            used = frame.homes() | self._reserved | self._scratch_busy
            for cand in (R8, R9, R10, R11, RSI, RDI):
                if cand not in used:
                    asm.mov_rr(cand, RAX)
                    with self._reserve_scratch(cand):
                        self._emit_expr(expr, frame)
                    return cand
        asm.push(RAX)
        self._emit_expr(expr, frame)
        asm.mov_rr(RCX, RAX)
        asm.pop(RAX)
        return RCX

    @staticmethod
    def _signed_imm32(expr: ExprIR) -> int | None:
        # x86-64 sign-extends these immediates. A literal is eligible only
        # if sign extension reproduces the exact original 64-bit pattern.
        if isinstance(expr, LiteralIR):
            value = expr.value
        elif isinstance(expr.type, Type) and expr.type.integer:
            value = _constant_value(expr)
            if value is None:
                return None
        else:
            return None
        if value >= 2 ** 63:
            value -= 2 ** 64
        return value if -2 ** 31 <= value < 2 ** 31 else None

    # -- N2.12: destination-directed LEA ---------------------------------
    def _emit_lea(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """Emit ``dst = expr`` as one LEA when the expression is an address form.

        ``LEA`` computes ``base + index*scale + disp`` in one instruction
        without touching the flags, which is exactly what 64-bit wrapping
        ``x*3 + 1``, ``x*5 + 7``, ``a + b`` and ``x*2 + b`` compute. Naming the
        *destination* as LEA's result is what makes it a win over the general
        lowering, which leaves the value in RAX: a store into a register home
        then costs a second copy, and the ``+ 1`` of ``(x >> 7) ... * 3 + 1``
        costs a separate ``ADD`` after the ``LEA``/``IMUL`` that made the
        product. On the fixed kernels that turns six instructions into four.

        Accepted only where the substitution is arithmetically identical:

        * the expression's own type is 64-bit, so modular ``base + index*scale
          + disp`` is the language's wrapping ``+``/``*`` exactly (a 32-bit
          result would still need its normalisation, and this emitter keeps
          32-bit values in canonical 64-bit form);
        * the displacement is a literal whose sign-extended imm32 field is the
          exact 64-bit value, the same rule every other immediate follows;
        * each operand is either a plain register load (a register home, a slot
          load, a literal) or a *pure* computed expression (``_select_pure``:
          no call, no fault), so evaluating one operand before another cannot
          reorder an observable effect. At most one operand may need computing,
          and it goes into RAX first.

        Returns False without emitting anything when the shape or an operand
        does not qualify; the caller then keeps the general lowering, and no
        check, fault path or register move is dropped on the accepted path
        either -- only the copy into the destination, which LEA performs.
        """
        if not self._optimize_operands or not isinstance(expr, BinaryIR):
            return False
        if expr.type not in (Type.U64, Type.I64):
            return False
        shape = _lea_shape(expr)
        if shape is None:
            return False
        index, scale, base, displacement = shape
        asm = self.asm
        # One node can be both operands (``x*3 + 1`` is ``x + x*2 + 1``), and
        # then it is read once and must be resolved once.
        same = base is index
        index_node, base_node = index, (None if same else base)
        index_reg = self._homed_operand(index_node, frame)
        base_reg = index_reg if same else (
            self._homed_operand(base_node, frame) if base_node is not None else None)
        # Decide every missing operand before emitting a byte: an operand that
        # has to be materialised must be a single non-faulting load or a pure
        # expression, and the two free scratch registers are RAX (when the
        # destination is not RAX) and RCX.
        pending = []
        if index_reg is None:
            pending.append(("index", index_node))
        if base_node is not None and base_reg is None:
            pending.append(("base", base_node))
        scratch = [RAX, RCX] if dst != RAX else [RCX]
        if len(pending) > len(scratch):
            return False
        computed = None
        steps = []
        for slot, (kind, node) in zip(scratch, pending):
            if _select_pure(node) and computed is None and slot == RAX:
                computed = node
                steps.append((kind, "compute", node, slot))
            elif self._is_leaf(node, frame):
                steps.append((kind, "load", node, slot))
            elif _select_pure(node) and computed is None and RCX not in scratch:
                return False
            else:
                return False
        # A computed operand goes first, because its lowering owns RAX and RCX;
        # the plain load that follows cannot fault, so that order is the source
        # order whenever the computed operand is the left one and unobservable
        # when it is not.
        steps.sort(key=lambda step: step[1] != "compute")
        for kind, action, node, slot in steps:
            if action == "compute":
                self._emit_expr(node, frame)
                register = RAX
            else:
                if not self._emit_leaf(node, frame, slot):  # pragma: no cover
                    raise AssertionError("an operand checked as a leaf was not one")
                register = slot
            if kind == "index":
                index_reg = register
            else:
                base_reg = register
        if same and base_reg is None:
            base_reg = index_reg
        if base_reg is None or index_reg is None:  # pragma: no cover - shape invariant
            raise AssertionError("LEA shape without both operands")
        if displacement or (base_reg & 7) == (RBP & 7):
            asm.lea_scaled_disp(dst, base_reg, index_reg, scale, displacement)
        else:
            asm.lea_scaled(dst, base_reg, index_reg, scale)
        return True

    def _emit_destination_form(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """Compute ``expr`` straight into ``dst`` in its own final form (N2.13).

        The shapes that name the destination as the instruction's result need
        never emit the ``MOV dst, RAX`` copy the general lowering leaves
        behind: the N2.12 address form (one ``LEA``), the shift-and-xor update
        ``X ^ (Y >> k)`` (``MOV dst, Y`` / ``SHR dst, k`` / ``XOR dst, X``,
        the exact three instructions GCC emits for ``a[i] = a[j] ^ (a[k]
        >> n)``), and the N2.19 two-operand leaf operation (``MOV dst, left`` /
        ``op dst, right``) below.
        """
        return (self._emit_literal_destination(dst, expr)
                or self._emit_lea(dst, expr, frame)
                or self._emit_shift_xor(dst, expr, frame)
                or self._emit_leaf_binary(dst, expr, frame)
                or self._emit_inline_call_destination(dst, expr, frame))

    def _emit_literal_destination(self, dst: int, expr: ExprIR) -> bool:
        """A scalar constant straight into the parked arm register ``dst``.

        A zero is one ``XOR r32, r32`` (N2.51 probe); any other compile-time
        constant is its own ``MOV r32/r64, imm`` without the general path's
        copy through RAX (N2.56). ``_constant_value`` applies the IR's own
        value rules and refuses effectful nodes and division by zero, so the
        value and its fault behaviour match the general lowering.
        """
        if not (self._optimize_operands and dst in (RDX, R8)
                and expr.type in (Type.U64, Type.I64, Type.U32, Type.I32)):
            return False
        if isinstance(expr, LiteralIR):
            value = expr.value
        elif self._optimize_constants:
            value = _constant_value(expr)
        else:
            return False
        if value is None:
            return False
        if value == 0:
            self.asm.zero_r32(dst)
        elif self._allow_rip_literal() and _rip_literal(value):
            self.asm.mov_load_rip_data(dst, self._wide_const(value))
        else:
            self.asm.mov_ri(dst, value)
        return True

    def _emit_shift_xor(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """Emit ``dst = X ^ (Y >> k)`` in place, or nothing when not exact.

        Both operands must be single loads (a literal, a scalar local, or a
        statically proven array element), so each can be named by the
        instruction instead of being materialised in RAX first, and neither can
        fault or call. ``SHR`` by a literal ``1..63`` on a 64-bit value is the
        language's own shift for every count it accepts (an overshift would
        yield zero, so those counts stay on the general path), and 64-bit
        wrapping ``XOR`` needs no width normalisation. ``dst`` must not already
        hold the value of ``X``: that value is read after the shift, so the
        shift has to be the copy of ``Y`` for the form to be exact.
        """
        if not self._optimize_operands or not isinstance(expr, BinaryIR):
            return False
        if expr.op is not BinaryOp.XOR:
            return False
        if expr.type not in (Type.U64, Type.I64):
            if not (isinstance(expr.type, Type) and expr.type.integer
                    and expr.type.width == 32 and not expr.type.signed
                    and _keeps_u32_canonical(expr)):
                return False
        for shifted, other in ((expr.right, expr.left), (expr.left, expr.right)):
            if (not isinstance(shifted, BinaryIR) or shifted.op is not BinaryOp.SHR
                    or not isinstance(shifted.right, LiteralIR)):
                continue
            if shifted.type not in (Type.U64, Type.I64):
                if not (isinstance(shifted.type, Type) and shifted.type.integer
                        and shifted.type.width == 32 and not shifted.type.signed
                        and _keeps_u32_canonical(shifted)):
                    continue
            count = shifted.right.value
            if not 1 <= count < 64 or not self._is_leaf(shifted.left, frame):
                continue
            source = self._homed_operand(other, frame)
            if source == dst:
                continue
            if source is None and not self._is_leaf(other, frame):
                continue
            asm = self.asm
            if not self._emit_leaf(shifted.left, frame, dst):  # pragma: no cover
                raise AssertionError("an operand checked as a leaf was not one")
            asm.shift_imm(dst, left=False, count=count)
            if source is None:
                if not self._emit_leaf(other, frame, RCX):  # pragma: no cover
                    raise AssertionError("an operand checked as a leaf was not one")
                source = RCX
            asm.alu_rr(_ALU["xor"], dst, source)
            return True
        return False

    def _apply_leaf_op(self, dst: int, op, operand: ExprIR, home: int | None,
                       frame: _Frame) -> None:
        """Apply ``dst op= operand`` for a 64-bit ALU/MUL ``op`` (N2.19).

        The operand is a leaf whose home register ``home`` (if any) the caller
        resolved. An imm32 literal becomes the instruction immediate, a pooled
        or homed operand is named as the source register, and any other leaf
        is a single load into RCX -- which is never a language home. FLAGS are
        defined by the emitted ALU instruction and nothing here reads them.
        """
        asm = self.asm
        immediate = self._signed_imm32(operand) if isinstance(operand, LiteralIR) else None
        source = home
        if immediate is None and source is None:
            if (self._allow_rip_literal() and isinstance(operand, LiteralIR)
                    and _rip_literal(operand.value)):
                # N2.63: the literal's .data word is the instruction's memory
                # operand (7 B ALU, 8 B IMUL) instead of MOVABS RCX + reg ALU.
                data = self._wide_const(operand.value)
                if op is BinaryOp.MUL:
                    asm.imul_r64_rip(dst, data)
                else:
                    asm.alu_r64_rip(_ALU_RM[_BINARY_ALU[op]], dst, data)
                return
            if not self._emit_leaf(operand, frame, RCX):  # pragma: no cover
                raise AssertionError("an operand checked as a leaf was not one")
            source = RCX
        if immediate is not None:
            if op is BinaryOp.MUL:
                asm.imul_imm(dst, dst, immediate)
            else:
                digits = {BinaryOp.ADD: 0, BinaryOp.OR: 1, BinaryOp.AND: 4,
                          BinaryOp.SUB: 5, BinaryOp.XOR: 6}
                self._emit_alu_imm(digits[op], dst, immediate)
        elif op is BinaryOp.MUL:
            asm.imul_rr(dst, source)
        else:
            asm.alu_rr(_ALU[_BINARY_ALU[op]], dst, source)

    def _u32_canonical_binary(self, expr: BinaryIR) -> bool:
        """True when a 32-bit unsigned leaf binary needs no MOV EAX,EAX (N2.56).

        The general lowering skips the width normalisation when the result is
        already canonical (``_exact_u32`` or ``_keeps_u32_canonical``) or when
        the constant-strength form cannot set a bit above bit 31; those same
        shapes are exact when the destination is the instruction's operand.
        """
        type_ = expr.type
        if not (isinstance(type_, Type) and type_.integer and type_.width == 32
                and not type_.signed):
            return False
        if id(expr) in self._exact_u32 or _keeps_u32_canonical(expr):
            return True
        if self._optimize_constants and isinstance(expr.right, LiteralIR):
            reduction = _reduced_binary(expr)
            if reduction is not None:
                kind = reduction[0]
                if kind is _FORM_LEFT or _keeps_constant_form_u32(kind, type_):
                    return True
        return False

    def _emit_leaf_binary(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """Compute a two-operand 64-bit operation straight into ``dst`` (N2.19).

        The general lowering evaluates into the accumulator RAX and then copies
        the result into its destination home. When both operands are single
        non-faulting loads (a literal, a scalar local, a struct field or a
        statically proven array element) and the operation is one the 64-bit
        canonical form performs exactly, the destination itself can be the
        instruction's operand: ``MOV dst, left`` / ``op dst, right`` (or ``op
        dst, imm32``). Either the destination already holds one operand -- its
        own home, as in ``v = v + bias`` or an in-place element update ``a[0] =
        a[0] ^ a[1]``, or a coalesced copy of it -- or the destination's old
        value is dead, because the inclusive intervals of ``_register_locals``
        never share a register with a live binding. A commutative operator may
        use the right operand in place of ``dst``; ``-`` only uses the left
        that way, because the right value would be destroyed before the
        subtraction. Both operands are non-faulting loads, so their order is
        unobservable; RCX is the only scratch register and is never a home.
        Constant-strength forms (``x * 0``, ``x / 2``, ``x % 4`` ...) keep their
        ``_reduced_binary`` lowering and are not handled here.

        N2.78 lets the left operand be a nested chain of the same leaf
        operations (see ``_emit_destination_left``): the chain is computed in
        ``dst`` itself (``MOV dst, leaf`` then one in-place operation per
        level). A zero-result form (overshift, multiply by zero) still requires
        a leaf left operand, because a nested tree may contain a division whose
        fault must keep happening.
        """
        if not self._optimize_operands or not isinstance(expr, BinaryIR):
            return False
        if expr.type not in (Type.U64, Type.I64):
            if not self._u32_canonical_binary(expr):
                return False
        op = expr.op
        left, right = expr.left, expr.right
        leaf_left = self._is_leaf(left, frame)
        if leaf_left and self._is_forwarded_leaf(left, frame):
            return False
        if not leaf_left and not isinstance(left, BinaryIR):
            return False
        if self._optimize_constants and _constant_value(expr) is not None:
            return False
        asm = self.asm
        if op in (BinaryOp.SHL, BinaryOp.SHR):
            if not isinstance(right, LiteralIR):
                return False
            count = right.value
            if count >= expr.type.width:
                if not leaf_left:
                    # A nested left tree is not evaluated by a zero result; it
                    # could hold a division or a checked load whose fault must
                    # still happen, so keep the general path.
                    return False
                self._emit_zero_register(dst)
            else:
                if not self._emit_destination_left(dst, left, frame):
                    return False
                if count:
                    asm.shift_imm(dst, left=op is BinaryOp.SHL, count=count)
            self._forward = None
            return True
        if (op not in _BINARY_ALU and op is not BinaryOp.MUL
                and not (op in (BinaryOp.DIV, BinaryOp.MOD)
                         and isinstance(right, LiteralIR)
                         and self._optimize_constants
                         and _reduced_binary(expr) is not None)):
            return False
        if not self._is_leaf(right, frame) or self._is_forwarded_leaf(right, frame):
            return False
        reduction = (_reduced_binary(expr)
                     if self._optimize_constants and isinstance(right, LiteralIR) else None)
        if reduction is not None:
            kind, argument = reduction
            if kind is _FORM_LEFT:
                if not self._emit_destination_left(dst, left, frame):
                    return False
            elif kind is _FORM_ZERO:
                if not leaf_left:
                    return False        # the left tree must still be evaluated
                self._emit_zero_register(dst)
            elif kind in (_FORM_SHL, _FORM_SHR):
                if argument >= expr.type.width:
                    if not leaf_left:
                        return False    # the left tree must still be evaluated
                    self._emit_zero_register(dst)
                else:
                    if not self._emit_destination_left(dst, left, frame):
                        return False
                    if argument:
                        asm.shift_imm(dst, left=kind is _FORM_SHL, count=argument)
            elif kind is _FORM_AND:
                if not self._emit_destination_left(dst, left, frame):
                    return False
                mask = argument
                if mask < 2 ** 31:
                    asm.alu_imm(4, dst, mask)
                else:
                    bits = mask.bit_length()
                    asm.shift_imm(dst, left=True, count=64 - bits)
                    asm.shift_imm(dst, left=False, count=64 - bits)
            elif kind is _FORM_LEA:
                if not self._emit_destination_left(dst, left, frame):
                    return False
                asm.lea_scaled(dst, dst, dst, argument)
            else:
                return False
            self._forward = None
            return True
        left_home = self._homed_operand(left, frame) if leaf_left else None
        right_home = self._homed_operand(right, frame)
        if not leaf_left and right_home == dst:
            # The destination already holds the right operand, which the nested
            # left tree would overwrite before it is read; keep the general path.
            return False
        if (self._optimize_operands and op in (BinaryOp.ADD, BinaryOp.SUB)
                and expr.type in (Type.U64, Type.I64)
                and left_home is not None and left_home != dst and right_home != dst
                and isinstance(right, LiteralIR)):
            # ``MOV dst, left; ADD/SUB dst, imm`` is one ``LEA dst, [left+imm]``
            # when the left operand already lives in a register (N2.48).
            immediate = self._signed_imm32(right)
            if immediate:
                delta = immediate if op is BinaryOp.ADD else -immediate
                if -2 ** 31 <= delta < 2 ** 31:
                    asm.lea_disp(dst, left_home, delta)
                    self._forward = None
                    return True
        if leaf_left and left_home != dst and right_home == dst:
            if op not in _COMMUTATIVE_OPERATORS:
                return False
            self._apply_leaf_op(dst, op, left, left_home, frame)
            self._forward = None
            return True
        if left_home != dst:
            if not self._emit_destination_left(dst, left, frame):
                return False
        self._apply_leaf_op(dst, op, right, right_home, frame)
        self._forward = None
        return True

    def _emit_destination_left(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """Write a leaf, or a nested leaf-binary tree, straight into ``dst`` (N2.78).

        N2.19's destination form covered a two-operand operation whose left
        operand is one load. A left operand that is itself a pure operation over
        loads -- ``(word >> 8) & 15`` -- was still materialised in RAX and then
        copied to its home. ``_emit_leaf_binary`` is already atomic (it emits
        only when every operand and operation is accepted), so recursing into it
        computes the whole tree in the destination register: ``MOV dst, leaf``
        followed by one in-place operation per level. Returns False, having
        emitted nothing, when the tree is not a chain of accepted leaf
        operations.
        """
        if self._is_leaf(expr, frame):
            return self._emit_leaf(expr, frame, dst)
        return self._emit_leaf_binary(dst, expr, frame)

    def _emit_scalar_update(self, node: SetIR, frame: _Frame) -> bool:
        """Lower a fault-free 64-bit left chain into its own stable home.

        Plan the entire chain before emitting anything. The right operands
        must be literals or distinct stable homes, never a second read of
        the original destination after it has been updated.
        """
        if not self._optimize_operands or node.binding.type not in (Type.U64, Type.I64):
            return False
        dst = (frame.registers or {}).get(node.binding.id)
        slot = None
        if dst is None:
            slot = frame.slot(node.binding.id)
        elif dst not in frame.homes():
            return False
        ops = []

        def plan(expr: ExprIR) -> bool:
            if isinstance(expr, VarIR):
                return expr.binding.id == node.binding.id
            if not isinstance(expr, BinaryIR) or expr.type != node.binding.type:
                return False
            rhs = expr.right
            immediate = self._signed_imm32(rhs)
            if (expr.op is BinaryOp.ADD and immediate is not None
                    and isinstance(expr.left, BinaryIR) and expr.left.op is BinaryOp.MUL
                    and isinstance(expr.left.right, LiteralIR)
                    and expr.left.right.value in (3, 5, 9)):
                if not plan(expr.left.left):
                    return False
                ops.append(("lea", expr.left.right.value - 1, immediate))
                return True
            if expr.op is BinaryOp.XOR:
                # ``v = v ^ (v >> k)``: the shift needs a copy of the old
                # value, so it goes through RCX (never a home) and the XOR
                # lands back in the home. RCX is the only scratch register.
                for shifted, other in ((expr.right, expr.left), (expr.left, expr.right)):
                    if (isinstance(other, VarIR) and other.binding.id == node.binding.id
                            and isinstance(shifted, BinaryIR) and shifted.op is BinaryOp.SHR
                            and shifted.type == node.binding.type
                            and isinstance(shifted.left, VarIR)
                            and shifted.left.binding.id == node.binding.id
                            and isinstance(shifted.right, LiteralIR)
                            and 1 <= shifted.right.value < 64):
                        ops.append(("xorshift", shifted.right.value, 0))
                        return True
            if not plan(expr.left):
                return False
            if expr.op in (BinaryOp.SHL, BinaryOp.SHR) and isinstance(rhs, LiteralIR):
                ops.append(("shift", expr.op is BinaryOp.SHL, rhs.value))
                return True
            if expr.op not in _BINARY_ALU and expr.op is not BinaryOp.MUL:
                return False
            reduction = _reduced_binary(expr)
            if reduction is not None:
                form, value = reduction
                if form == _FORM_LEFT:
                    return True
                if form == _FORM_ZERO:
                    ops.append(("zero", 0, 0))
                elif form == _FORM_SHL:
                    ops.append(("shift", True, value))
                elif form == _FORM_LEA:
                    ops.append(("lea", value, 0))
                else:
                    return False
                return True
            if immediate is not None:
                ops.append(("imm", expr.op, immediate))
                return True
            reg = self._homed_operand(rhs, frame)
            if reg is not None and reg != dst:
                ops.append(("reg", expr.op, reg))
                return True
            if isinstance(rhs, LiteralIR):
                ops.append(("literal", expr.op, rhs.value))
                return True
            if slot is not None:
                other = self._slot_operand(rhs, frame)
                if other is not None and other != slot:
                    # A second read of the destination itself still needs the
                    # value from before the chain updated the slot, so it
                    # keeps the general load / apply / store path (as the
                    # register branch above excludes its own home).
                    ops.append(("slot", expr.op, other))
                    return True
            if not ops and expr.op in _BINARY_ALU and dst != RAX:
                # N2.59: ``x = x op <expression>``. With the chain just the
                # destination itself, the right side is evaluated into RAX
                # while the home still holds the old value, then applied in
                # place: the result never has to be copied out of RAX.
                ops.append(("eval", expr.op, rhs))
                return True
            return False

        if not plan(node.value) or not ops:
            if slot is not None:
                return False
            # A single-shot address form (``x*3 + 1``) is still one LEA into
            # the home, which the general lowering would need two or three
            # instructions -- plus a copy into the home -- to produce.
            return self._emit_destination_form(dst, node.value, frame)
        if slot is not None and any(
                form not in ("imm", "reg", "shift", "zero", "slot") or op is BinaryOp.MUL
                or (form == "shift" and value >= 64)
                for form, op, value in ops):
            # The slot keeps the general load / apply / store lowering for
            # every step that has no exact memory-destination form.
            return False
        asm = self.asm
        digits = {BinaryOp.ADD: 0, BinaryOp.OR: 1, BinaryOp.AND: 4,
                  BinaryOp.SUB: 5, BinaryOp.XOR: 6}
        for form, op, value in ops:
            if slot is not None:
                # No RAX forwarding fact survives a store to this slot.
                self._forward = None
                if form == "zero":
                    asm.mov_store_imm32(slot, 0)
                elif form == "shift":
                    # A zero shift leaves the slot unchanged and an overshift
                    # clears it, exactly like the register-home branch below.
                    if value >= 64:
                        asm.mov_store_imm32(slot, 0)
                    elif value:
                        asm.mem_shift_imm(slot, op, value)
                elif form == "imm":
                    if value == 1 and digits[op] in (0, 5):
                        asm.mem_inc_dec(slot, digits[op] == 0)
                    else:
                        asm.mem_alu_imm(digits[op], slot, value)
                elif form == "slot":
                    asm.mov_load(RAX, value)
                    asm.mem_alu_rr(_ALU[_BINARY_ALU[op]], slot, RAX)
                else:  # "reg"
                    asm.mem_alu_rr(_ALU[_BINARY_ALU[op]], slot, value)
                continue
            if form == "eval":
                # Evaluate with the current forwarding fact intact: a value
                # just stored in RAX (e.g. a <for> index) is read directly.
                self._emit_expr(value, frame)
                self._forward = None
                asm.alu_rr(_ALU[_BINARY_ALU[op]], dst, RAX)
                continue
            # No RAX forwarding fact survives a store to this home.
            self._forward = None
            if form == "lea":
                asm.lea_scaled_disp(dst, dst, dst, op, value)
            elif form == "zero":
                self._emit_zero_register(dst)
            elif form == "shift":
                if value >= 64:
                    self._emit_zero_register(dst)
                elif value:
                    asm.shift_imm(dst, left=op, count=value)
            elif form == "xorshift":
                asm.mov_rr(RCX, dst)
                asm.shift_imm(RCX, left=False, count=op)
                asm.alu_rr(_ALU["xor"], dst, RCX)
            elif form == "imm":
                if op is BinaryOp.MUL:
                    asm.imul_imm(dst, dst, value)
                else:
                    self._emit_alu_imm(digits[op], dst, value)
            else:
                if form == "literal":
                    if self._allow_rip_literal() and _rip_literal(value):
                        data = self._wide_const(value)
                        if op is BinaryOp.MUL:
                            asm.imul_r64_rip(dst, data)
                        else:
                            asm.alu_r64_rip(_ALU_RM[_BINARY_ALU[op]], dst, data)
                        continue
                    asm.mov_ri(RCX, value)
                    value = RCX
                if op is BinaryOp.MUL:
                    asm.imul_rr(dst, value)
                else:
                    asm.alu_rr(_ALU[_BINARY_ALU[op]], dst, value)
        return True

    def _emit_binary(self, expr: BinaryIR, frame: _Frame) -> None:
        asm = self.asm
        if self._optimize_constants:
            # A constant operand becomes the instruction's immediate or its
            # strength-reduced form. Folding a subtree into a literal is
            # unobservable (``_constant_operand`` only stands for pure value),
            # and a literal left of a *commutative* operation may trade places
            # with the right: the literal cannot fault or call, so lowering the
            # right first changes nothing observable and the literal is then
            # applied as the immediate.
            literal = _constant_operand(expr.right)
            if literal is not None:
                expr = _replace_ir(expr, right=literal)
            if expr.op in _COMMUTATIVE_OPERATORS:
                left_literal = _constant_operand(expr.left)
                if left_literal is not None and not isinstance(expr.right, LiteralIR):
                    expr = _replace_ir(expr, left=expr.right, right=left_literal)
        if (self._optimize_operands and expr.op in (BinaryOp.ADD, BinaryOp.SUB)
                and expr.type in (Type.U64, Type.I64)
                and isinstance(expr.left, VarIR)
                and isinstance(expr.right, LiteralIR)
                and not self._is_forwarded_leaf(expr.left, frame)):
            # ``MOV RAX, home; ADD/SUB RAX, imm`` becomes one LEA when the left
            # operand already lives in a register (N2.48). LEA sets no flags,
            # and this backend never reads the arithmetic flags of an add/sub
            # (comparisons always precede their branch), so the value is exact.
            home = (frame.registers or {}).get(expr.left.binding.id)
            immediate = self._signed_imm32(expr.right)
            if home is not None and home != RSP and immediate:
                delta = immediate if expr.op is BinaryOp.ADD else -immediate
                if -2 ** 31 <= delta < 2 ** 31:
                    asm.lea_disp(RAX, home, delta)
                    self._forward = None
                    return
        if (self._optimize_operands and expr.op in _COMMUTATIVE_OPERATORS
                and self._is_leaf(expr.left, frame)
                and not self._is_leaf(expr.right, frame)):
            # The result of a commutative operation does not depend on operand
            # order, and the left side here is a single load that cannot fault
            # or call, so lowering the nested right side first is unobservable.
            # It then lands in RAX directly instead of going through the
            # PUSH/MOV/POP round trip that keeps a left value alive.
            self._emit_expr(expr.right, frame)
            source = self._homed_operand(expr.left, frame)
            if (source is None
                    and not self._is_forwarded_leaf(expr.left, frame)):
                slot = self._slot_operand(expr.left, frame)
                if slot is not None:
                    if expr.op is BinaryOp.MUL:
                        asm.imul_r64_rmem(RAX, slot)
                    else:
                        asm.alu_r64_rmem(_ALU_RM[_BINARY_ALU[expr.op]], RAX, slot)
                    self._normalize_binary(expr)
                    return
                if (self._allow_rip_literal() and isinstance(expr.left, LiteralIR)
                        and _rip_literal(expr.left.value)):
                    data = self._wide_const(expr.left.value)
                    if expr.op is BinaryOp.MUL:
                        asm.imul_r64_rip(RAX, data)
                    else:
                        asm.alu_r64_rip(_ALU_RM[_BINARY_ALU[expr.op]], RAX, data)
                    self._normalize_binary(expr)
                    return
            if source is None:
                if not self._emit_leaf(expr.left, frame, RCX):  # pragma: no cover
                    raise AssertionError("an operand checked as a leaf was not one")
                source = RCX
            if expr.op is BinaryOp.MUL:
                asm.imul_rr(RAX, source)
            else:
                asm.alu_rr(_ALU[_BINARY_ALU[expr.op]], RAX, source)
            self._normalize_binary(expr)
            return
        bounded_shift_shape = (
            self._optimize_operands
            and expr.op in (BinaryOp.SHL, BinaryOp.SHR)
            and expr.type.width == 64
            and id(expr) in self._bounded_shifts
            and isinstance(expr.right, BinaryIR)
            and expr.right.type is Type.U64
            and ((expr.right.op is BinaryOp.MOD
                  and isinstance(expr.right.right, LiteralIR)
                  and expr.right.right.value == 64)
                 or (expr.right.op is BinaryOp.AND
                     and isinstance(expr.right.right, LiteralIR)
                     and expr.right.right.value == 63))
            and self._is_leaf(expr.right.left, frame))
        if (bounded_shift_shape and expr.op is BinaryOp.SHL
                and isinstance(expr.left, LiteralIR)
                and 0 < expr.left.value <= 127
                and frame.constant(expr.left.value) is None
                and not (self._allow_rip_literal() and _rip_literal(expr.left.value))):
            # A small literal shift base is materialised by PUSH imm8; POP r64
            # (two stack uops) under the compact-immediate gate. The bounded
            # shift below runs once per loop iteration, so pay two bytes for
            # one MOV r32, imm32 uop instead (N2.75).
            asm.mov_r32_imm(RAX, expr.left.value)
        else:
            self._emit_expr(expr.left, frame)
        # A literal cannot fault. Evaluate the left even for zero/overshift,
        # because it can fault (array access, division, function call).
        if (self._optimize_operands and expr.op in (BinaryOp.SHL, BinaryOp.SHR)
                and isinstance(expr.right, LiteralIR)):
            self._emit_shift_immediate(expr.op is BinaryOp.SHL,
                                       expr.right.value, expr.type.width)
            self._normalize_binary(expr)
            return
        if self._optimize_constants and self._emit_constant_binary(expr, frame):
            return
        immediate = self._signed_imm32(expr.right) if self._optimize_operands else None
        if immediate is not None and expr.op in _BINARY_ALU:
            digit = {BinaryOp.ADD: 0, BinaryOp.OR: 1, BinaryOp.AND: 4,
                     BinaryOp.SUB: 5, BinaryOp.XOR: 6}[expr.op]
            self._emit_alu_imm(digit, RAX, immediate)
            self._normalize_binary(expr)
            return
        if immediate is not None and expr.op is BinaryOp.MUL:
            asm.imul_imm(RAX, RAX, immediate)
            self._normalize_binary(expr)
            return
        if (self._optimize_operands
                and (expr.op in _BINARY_ALU or expr.op is BinaryOp.MUL)
                and not self._is_forwarded_leaf(expr.right, frame)
                and isinstance(expr.right, LiteralIR)
                and self._homed_operand(expr.right, frame) is None
                and self._allow_rip_literal()
                and _rip_literal(expr.right.value)):
            # N2.63: a MOVABS-only literal the right operand cannot pool or
            # home is named as the instruction's .data memory operand.
            data = self._wide_const(expr.right.value)
            if expr.op is BinaryOp.MUL:
                asm.imul_r64_rip(RAX, data)
            else:
                asm.alu_r64_rip(_ALU_RM[_BINARY_ALU[expr.op]], RAX, data)
            self._normalize_binary(expr)
            return
        if (self._optimize_operands
                and (expr.op in _BINARY_ALU or expr.op is BinaryOp.MUL)
                and not self._is_forwarded_leaf(expr.right, frame)):
            slot = self._slot_operand(expr.right, frame)
            if slot is not None:
                if expr.op is BinaryOp.MUL:
                    asm.imul_r64_rmem(RAX, slot)
                else:
                    asm.alu_r64_rmem(_ALU_RM[_BINARY_ALU[expr.op]], RAX, slot)
                self._normalize_binary(expr)
                return
        if (self._optimize_operands and self._is_forwarded_leaf(expr.right, frame)
                and (expr.op in _BINARY_ALU or expr.op is BinaryOp.MUL)):
            # RAX already holds the right operand (it was just loaded from the
            # same place as the left), so the operation is v op v.
            if expr.op is BinaryOp.MUL:
                asm.imul_rr(RAX, RAX)
            else:
                asm.alu_rr(_ALU[_BINARY_ALU[expr.op]], RAX, RAX)
            self._normalize_binary(expr)
            return
        # N2.73: a bounded 64-bit shift whose count is `x % 64` or `x & 63`
        # keeps only the low six bits of `x`, and ``SHL/SHR r64, CL`` already
        # reads exactly those six bits (x86 masks CL to 6 bits). Loading `x`
        # straight into RCX and shifting therefore drops the ``AND RCX, 0x3F``
        # the count would otherwise compute. Only when the count is already
        # proven below 64 (``_bounded_shifts``, so the language's
        # overshift-to-zero rule cannot fire), the shift is 64 bits wide (a
        # 32-bit shift masks to 5 bits), the count is unsigned (a signed
        # ``x % 64`` can be negative) and `x` is a leaf: one non-faulting load,
        # so evaluating it after the shift's left side keeps fault and call
        # order unchanged.
        if (bounded_shift_shape
                and (self._homed_operand(expr.right.left, frame) == RCX
                     or not self._is_forwarded_leaf(expr.right.left, frame))
                and self._emit_leaf(expr.right.left, frame, RCX)):
            # An N2.83 count home in RCX is already the shift instruction's
            # count register: Frame.load emits nothing, and the load is skipped
            # even when RAX forwards the same value, because there is no copy
            # to avoid and no general-path RCX scratch to fall back to.
            self._emit_shift(expr)
            self._normalize_binary(expr)
            return
        # Division, remainder and shifts read their count/divisor from RCX, so
        # only the plain ALU and multiply forms can name a register directly.
        source = (None if expr.op in _RCX_OPERAND_OPERATORS
                  else self._homed_operand(expr.right, frame))
        if source is None:
            source = self._emit_right_operand(
                expr.right, frame,
                allow_scratch=expr.op in _COMMUTATIVE_OPERATORS)
        if expr.op in _BINARY_ALU:
            asm.alu_rr(_ALU[_BINARY_ALU[expr.op]], RAX, source)
        elif expr.op is BinaryOp.MUL:
            asm.imul_rr(RAX, source)
        elif expr.op in (BinaryOp.DIV, BinaryOp.MOD):
            self._emit_divmod(expr, frame)
        elif expr.op in (BinaryOp.SHL, BinaryOp.SHR):
            self._emit_shift(expr)
        else:  # pragma: no cover
            raise NativeBackendError(f"native backend: unknown binary op {expr.op}")
        self._normalize_binary(expr)

    def _emit_shift_immediate(self, left: bool, count: int, width: int) -> None:
        """Shift RAX by a literal count with the language's overshift rule."""
        if count >= width:
            self._emit_zero_register(RAX)
        elif count:
            self.asm.shift_imm(RAX, left=left, count=count)

    def _emit_mask_low_bits(self, count: int) -> None:
        """Zero every bit of RAX above bit ``count`` (1 <= count <= 63)."""
        asm = self.asm
        mask = (1 << count) - 1
        if mask < 2 ** 31:
            asm.alu_imm(4, RAX, mask)                 # AND RAX, imm32
        else:
            # No imm32 holds this mask: shift the wanted bits up and back.
            asm.shift_imm(RAX, left=True, count=64 - count)
            asm.shift_imm(RAX, left=False, count=64 - count)

    def _emit_constant_binary(self, expr: BinaryIR, frame: _Frame | None = None) -> bool:
        """Emit a constant-strength form of ``expr`` with its left already in RAX.

        Returns False -- emitting nothing -- when ``_reduced_binary`` has no
        form for this shape, so the caller keeps the existing immediate or
        general path. Every form is arithmetically identical to that path; what
        changes is the instruction, not the value.
        """
        reduction = _reduced_binary(expr)
        if reduction is None:
            return self._emit_magic_division(expr, frame)
        asm = self.asm
        kind, argument = reduction
        type_ = expr.type
        if kind == _FORM_LEFT:
            # The left value is already canonical for this expression's type.
            return True
        if kind == _FORM_ZERO:
            self._emit_zero_register(RAX)
        elif kind == _FORM_NEG:
            asm.unary_group3(3, RAX)                  # NEG wraps INT_MIN back
        elif kind == _FORM_SHL:
            self._emit_shift_immediate(left=True, count=argument, width=type_.width)
        elif kind == _FORM_SHR:
            self._emit_shift_immediate(left=False, count=argument, width=type_.width)
        elif kind == _FORM_AND:
            self._emit_mask_low_bits(argument.bit_length())
        elif kind == _FORM_SDIV or kind == _FORM_SMOD:
            # Truncating signed division needs the (2**k - 1) * sign bias the C
            # compiler also adds: RDX becomes 0 for a non-negative value and
            # 2**k - 1 for a negative one.
            asm.mov_rr(RDX, RAX)
            asm.sar_imm(RDX, 63)
            asm.shift_imm(RDX, left=False, count=64 - argument)
            asm.alu_rr(_ALU["add"], RAX, RDX)
            if kind == _FORM_SDIV:
                asm.sar_imm(RAX, argument)
            else:
                self._emit_mask_low_bits(argument)
                asm.alu_rr(_ALU["sub"], RAX, RDX)
        elif kind == _FORM_LEA:
            asm.lea_scaled(RAX, RAX, RAX, argument)
        else:  # pragma: no cover - internal invariant
            raise AssertionError(f"unknown constant-strength form {kind!r}")
        if not (self._optimize_operands and _keeps_constant_form_u32(kind, type_)):
            self._normalize(type_)
        return True

    def _emit_magic_division(self, expr: BinaryIR, frame: _Frame | None = None) -> bool:
        """Emit an unsigned constant / or % as MUL-high plus a shift.

        The reciprocal and its shift come from ``_unsigned_magic_divisor``,
        which only accepts divisors with a proven-exact, add-free form; any
        other divisor returns False and keeps the existing DIV path. The
        dividend is already canonical in RAX. When the synthetic reciprocal
        was pooled in this frame, MUL names its register directly instead of
        reloading MOVABS RCX inside the loop. For a remainder the dividend is
        parked in a free caller-saved scratch register rather than PUSH/POP.
        """
        magic = _magic_constant_division(expr)
        if magic is None:
            return False
        kind, M, s, d = magic
        asm = self.asm
        home = frame.constant(M) if frame is not None else None
        mr = RCX if home is None else home
        if kind == _FORM_UMAGIC_Q:
            if home is None:
                asm.mov_ri(RCX, M)
            asm.unary_group3(4, mr)               # MUL r -> RDX:RAX
            if s:
                asm.shift_imm(RDX, left=False, count=s)
            asm.mov_rr(RAX, RDX)                  # quotient
        else:
            reload = None
            if self._optimize_operands and frame is not None:
                # N2.70: a leaf dividend that still lives in a register home or
                # its slot is read again after the multiply-high instead of
                # being parked in scratch (or pushed). MUL/SHR/IMUL touch no
                # home or slot, so the re-read is the same x the subtraction
                # needs, in one instruction instead of a save plus a restore.
                home_reg = self._homed_operand(expr.left, frame)
                if home_reg is not None:
                    reload = ("reg", home_reg)
                else:
                    reload_slot = self._slot_operand(expr.left, frame)
                    if reload_slot is not None:
                        reload = ("slot", reload_slot)
            scratch = None
            if reload is None and self._optimize_operands and frame is not None:
                used = frame.homes() | self._reserved | self._scratch_busy
                for cand in MAGIC_MOD_SCRATCH:
                    if cand not in used and cand not in (RAX, RCX, RDX):
                        scratch = cand
                        break
            if reload is None:
                if scratch is not None:
                    asm.mov_rr(scratch, RAX)
                else:
                    asm.push(RAX)                     # keep x for the remainder
            if home is None:
                asm.mov_ri(RCX, M)
            asm.unary_group3(4, mr)               # MUL r -> RDX:RAX
            if s:
                asm.shift_imm(RDX, left=False, count=s)
            asm.imul_imm(RDX, RDX, d)             # q * d (d < 2**31 fits imm32)
            if reload is not None:
                if reload[0] == "reg":
                    asm.mov_rr(RAX, reload[1])
                else:
                    asm.mov_load(RAX, reload[1])
            elif scratch is not None:
                asm.mov_rr(RAX, scratch)
            else:
                asm.pop(RAX)
            asm.alu_rr(_ALU["sub"], RAX, RDX)     # x - q*d == x % d
        self._normalize(expr.type)
        return True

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
        if self._optimize_operands:
            asm.jcc(CONDITIONS["e"], self._helper("fault_divide_by_zero"))
            asm.bind(nonzero)
        else:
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
                self._emit_zero_register(RAX)     # x % -1 == 0
            asm.jmp(done)
            asm.bind(general)
            asm.cqo()
            asm.unary_group3(7, RCX)             # idiv rcx
        else:
            self._emit_zero_register(RDX)        # zero the high half of the dividend
            asm.unary_group3(6, RCX)             # div rcx
        if expr.op is BinaryOp.MOD:
            asm.code += _MOV_RAX_RDX             # MOV RAX, RDX
        asm.bind(done)

    def _emit_shift(self, expr: BinaryIR) -> None:
        """Shift by a count >= width yields 0, not x86's masked count."""
        asm = self.asm
        if id(expr) in self._bounded_shifts:
            asm.shift_cl(RAX, left=expr.op is BinaryOp.SHL)
            return
        zero, done = asm.label(), asm.label()
        asm.cmp_ri32(RCX, expr.type.width)
        asm.jcc(CONDITIONS["ae"], zero)
        asm.shift_cl(RAX, left=expr.op is BinaryOp.SHL)
        asm.jmp(done)
        asm.bind(zero)
        self._emit_zero_register(RAX)
        asm.bind(done)

    def _emit_compare(self, expr: CompareIR, frame: _Frame) -> None:
        condition = self._emit_compare_operands(expr, frame)
        self.asm.setcc(SETCC[condition])
        self.asm.movzx_eax_al()

    def _emit_compare_operands(self, expr: CompareIR, frame: _Frame) -> str:
        """Emit the CMP of a comparison and return its condition code name.

        The operands keep source order (left first, so a faulting left still
        wins) and the signed/unsigned table still comes from
        ``operand_type``; only the materialisation of the 0/1 result is left
        to the caller.
        """
        asm = self.asm
        table = _SIGNED_COMPARE if expr.operand_type.signed else _UNSIGNED_COMPARE
        self._compare_left_slot = None
        masked = self._emit_masked_test(expr, frame)
        if masked is not None:
            return masked
        if (self._optimize_operands and expr.operand_type.width == 64
                and not self._is_forwarded_leaf(expr.left, frame)):
            immediate = self._signed_imm32(expr.right)
            if immediate is not None and self._memory_compare(expr.left, frame, immediate):
                return table[expr.op]
        if self._optimize_operands:
            immediate = self._signed_imm32(expr.right)
            left_reg = self._homed_operand(expr.left, frame)
            if (left_reg is None and not self._is_forwarded_leaf(expr.left, frame)):
                # A slot leaf on the left and a register home on the right:
                # CMP reg, [slot] computes the opposite difference, so the
                # condition swaps (N2.56).
                right_reg = self._homed_operand(expr.right, frame)
                if right_reg is not None:
                    slot = self._slot_operand(expr.left, frame)
                    if slot is not None:
                        asm.alu_r64_rmem(_ALU_RM["cmp"], right_reg, slot)
                        self._forward = None
                        return _SWAPPED_CONDITION[table[expr.op]]
            if left_reg is not None and immediate is not None:
                if immediate == 0:
                    if not asm.logic_flags_hold(left_reg):
                        asm.alu_rr(_ALU["test"], left_reg, left_reg)
                else:
                    asm.alu_imm(7, left_reg, immediate)
                return table[expr.op]
            if left_reg is not None and self._is_leaf(expr.right, frame):
                # Both operands are already values in registers or single
                # non-faulting loads: compare the left home in place instead
                # of loading it through RAX first (N2.19).
                if self._is_forwarded_leaf(expr.right, frame):
                    source = RAX
                else:
                    source = self._homed_operand(expr.right, frame)
                    if source is None:
                        slot = self._slot_operand(expr.right, frame)
                        if slot is not None:
                            asm.alu_r64_rmem(_ALU_RM["cmp"], left_reg, slot)
                            return table[expr.op]
                    if (source is None and self._allow_rip_literal()
                            and isinstance(expr.right, LiteralIR)
                            and _rip_literal(expr.right.value)):
                        asm.alu_r64_rip(_ALU_RM["cmp"], left_reg,
                                        self._wide_const(expr.right.value))
                        return table[expr.op]
                    if source is None:
                        if not self._emit_leaf(expr.right, frame, RCX):  # pragma: no cover
                            raise AssertionError("an operand checked as a leaf was not one")
                        source = RCX
                asm.alu_rr(_ALU["cmp"], left_reg, source)
                return table[expr.op]
            if (immediate is not None and left_reg is None
                    and expr.operand_type.width == 64):
                # A 64-bit leaf left operand that lives in its stack slot is
                # compared in place against the immediate, one instruction
                # instead of a load into RAX and a register compare (N2.20).
                # The left is a non-faulting leaf and the right is a literal,
                # so evaluation order is unchanged; CMP r/m64, imm32 sets the
                # same flags as CMP r64, imm32. 32-bit comparisons keep the
                # general path so their width normalisation still runs.
                slot = self._slot_operand(expr.left, frame)
                if slot is not None and not self._is_forwarded_leaf(expr.left, frame):
                    asm.mem_cmp_imm(slot, immediate)
                    self._forward = None
                    return table[expr.op]
        self._emit_expr(expr.left, frame)
        if (self._optimize_operands and isinstance(expr.left, VarIR)
                and self._slot_operand(expr.left, frame) is not None):
            # The compare leaves this slot's value in RAX for the branch target
            # (every path below keeps RAX unless the scratch spill runs).
            self._compare_left_slot = expr.left.binding.id
        immediate = self._signed_imm32(expr.right) if self._optimize_operands else None
        if immediate is not None:
            if immediate == 0:
                # CMP r64, 0 and TEST r64, r64 leave ZF/SF/PF identical and
                # clear CF/OF for every condition this backend selects, and
                # TEST is four bytes shorter (N2.9 peephole). A preceding
                # AND/OR/XOR on RAX already set those flags (N2.56).
                if not asm.logic_flags_hold(RAX):
                    asm.alu_rr(_ALU["test"], RAX, RAX)
            else:
                asm.alu_imm(7, RAX, immediate)
        else:
            source = self._homed_operand(expr.right, frame)
            if source is None and self._optimize_operands \
                    and not self._is_forwarded_leaf(expr.right, frame):
                slot = self._slot_operand(expr.right, frame)
                if slot is not None:
                    asm.alu_r64_rmem(_ALU_RM["cmp"], RAX, slot)
                    return table[expr.op]
                if (self._allow_rip_literal() and isinstance(expr.right, LiteralIR)
                        and _rip_literal(expr.right.value)):
                    asm.alu_r64_rip(_ALU_RM["cmp"], RAX,
                                    self._wide_const(expr.right.value))
                    return table[expr.op]
            if source is None:
                source = self._emit_right_operand(expr.right, frame)
                if source != RCX:
                    # The scratch spill holds the left; the right is in RAX.
                    self._compare_left_slot = None
                    asm.alu_rr(_ALU["cmp"], source, RAX)
                    return table[expr.op]
            asm.alu_rr(_ALU["cmp"], RAX, source)
        return table[expr.op]

    def _memory_compare(self, expr: ExprIR, frame: _Frame, immediate: int) -> bool:
        """CMP [array element], imm32 without loading it into RAX first (N2.56).

        A dynamically indexed array load whose index is a home, a slot or a
        home plus a literal names the word through the scaled index. The flags
        are those of ``CMP left, immediate``, so the condition is unchanged.
        Slot leaves (scalar, field, static element) are already handled by the
        N2.20 path in ``_emit_compare_operands``.
        """
        asm = self.asm
        if not isinstance(expr, ArrayLoadIR):
            return False
        if not isinstance(expr.array.type, ArrayType) or expr.array.type.length is None:
            return False
        if (expr.array.id in self._static_arrays
                or isinstance(expr.array.type, BytesType)):
            return False
        if not (expr.bounds is BoundsRule.STATIC_IN_RANGE
                or (expr.bounds is BoundsRule.RUNTIME_CHECKED
                    and id(expr) in self._unguarded)):
            return False
        disp = frame.slots.get(expr.array.id)
        if disp is None:
            return False
        fold = self._homed_index_fold(expr, frame)
        if fold is not None:
            reg, delta = fold
            asm.cmp_mem_imm_indexed(reg, disp + delta, immediate)
            return True
        slot_fold = self._slot_index_fold(expr, frame)
        if slot_fold is not None:
            _, slot, delta = slot_fold
            asm.mov_load(RCX, slot)
            asm.cmp_mem_imm_indexed(RCX, disp + delta, immediate)
            return True
        index = expr.index
        if isinstance(index, VarIR) and isinstance(index.binding.type, Type):
            reg = self._homed_operand(index, frame)
            if reg is not None and reg in frame.homes() and reg not in (RSP, RBP):
                asm.cmp_mem_imm_indexed(reg, disp, immediate)
                return True
            if frame.registers is None or index.binding.id not in frame.registers:
                slot = frame.slots.get(index.binding.id)
                if slot is not None:
                    asm.mov_load(RCX, slot)
                    asm.cmp_mem_imm_indexed(RCX, disp, immediate)
                    return True
        return False

    def _emit_masked_test(self, expr: CompareIR, frame: _Frame) -> str | None:
        """Lower ``(x & mask) == 0`` / ``!= 0`` into a single TEST (N2.9).

        ``AND`` already sets the flags from its result, so testing that result
        against zero asks the same question twice; ``TEST r64, imm32`` answers
        it once, in one fewer instruction and cycle, and it can name a register
        home directly instead of copying the value through RAX. Only an
        equality against a literal zero qualifies -- every other comparison
        needs the ordering flags ``CMP`` supplies -- and only a mask whose
        sign-extended imm32 is the exact 64-bit value, which is the same rule
        every other immediate on this path follows. The masked side is still
        lowered exactly once, in the same order (the literal cannot fault).

        N2.55 also accepts ``(x & mask) == mask`` / ``!= mask`` when ``mask``
        is a single bit: ``x & mask`` is then either zero or ``mask`` itself,
        so equality against ``mask`` is the same question as ``!= 0`` and the
        condition name is flipped. Returns the condition code name (``"e"`` or
        ``"ne"``), or None when the comparison keeps the general path.
        """
        if not (self._optimize_operands
                and expr.op in (CompareOp.EQ, CompareOp.NE)
                and isinstance(expr.right, LiteralIR)
                and isinstance(expr.left, BinaryIR)):
            return None
        left = expr.left
        if left.op is BinaryOp.AND:
            immediate = self._signed_imm32(left.right)
            masked_expr = left.left
        elif (left.op is BinaryOp.MOD
              and isinstance(left.type, Type) and left.type.integer
              and not left.type.signed
              and isinstance(left.right, LiteralIR)
              and 2 <= left.right.value <= 2 ** 31
              and left.right.value & (left.right.value - 1) == 0):
            # An unsigned remainder by a power of two is the low-bit mask, so
            # the comparison is a TEST of that mask (N2.55).
            immediate = left.right.value - 1
            masked_expr = left.left
        elif (left.op is BinaryOp.MOD
              and isinstance(left.type, Type) and left.type.integer
              and not left.type.signed
              and expr.right.value == 0
              and isinstance(left.right, LiteralIR)
              and _magic_constant_division(left) is not None):
            # N2.70: ``x % d == 0`` for a magic-reciprocal divisor d. The
            # remainder is zero exactly when the rebuilt multiple q*d equals
            # x, so one CMP answers the question the SUB + TEST asked.
            return self._emit_magic_mod_zero_test(
                expr, left, _magic_constant_division(left), frame)
        else:
            return None
        if immediate is None:
            return None
        value = expr.right.value
        single_bit = (immediate > 0 and immediate & (immediate - 1) == 0)
        zero_test = value == 0
        mask_test = value == immediate and single_bit
        if not (zero_test or mask_test):
            return None
        source = self._homed_operand(masked_expr, frame)
        if source is None:
            self._emit_expr(masked_expr, frame)
            source = RAX
        self.asm.test_imm(source, immediate)
        table = _SIGNED_COMPARE if expr.operand_type.signed else _UNSIGNED_COMPARE
        condition = table[expr.op]
        return _INVERSE_CONDITION[condition] if mask_test else condition

    def _emit_magic_mod_zero_test(self, expr: CompareIR, left: BinaryIR,
                                  magic: tuple, frame: _Frame) -> str:
        """``(x % d) == 0`` / ``!= 0`` as CMP x, q*d for a magic divisor (N2.70).

        ``_emit_magic_division`` leaves the remainder x - q*d and the general
        compare then tests that result (SUB + TEST, two instructions). With the
        same reciprocal, q = floor(x / d) and q*d <= x, so the remainder is
        zero exactly when x == q*d: CMP RAX, RDX asks the same question with
        ZF, in one instruction and three bytes fewer. The dividend is evaluated
        once through the ordinary leaf path and re-read from its home or slot
        after the multiply-high, like the remainder form (an expression with
        effects is evaluated in place and parked in scratch). Returns the
        equality condition code name.
        """
        _kind, M, s, d = magic
        asm = self.asm
        dividend = left.left
        home_reg = self._homed_operand(dividend, frame)
        reload_slot = None
        if home_reg is None:
            reload_slot = self._slot_operand(dividend, frame)
        if self._is_forwarded_leaf(dividend, frame):
            pass                          # RAX already holds the leaf's value
        elif home_reg is not None:
            asm.mov_rr(RAX, home_reg)
        elif reload_slot is not None:
            asm.mov_load(RAX, reload_slot)
        else:
            self._emit_expr(dividend, frame)
        home = frame.constant(M)
        mr = RCX if home is None else home
        scratch = None
        if home_reg is None and reload_slot is None:
            used = frame.homes() | self._reserved | self._scratch_busy
            for cand in MAGIC_MOD_SCRATCH:
                if cand not in used and cand not in (RAX, RCX, RDX):
                    scratch = cand
                    break
            if scratch is not None:
                asm.mov_rr(scratch, RAX)
            else:
                asm.push(RAX)
        if home is None:
            asm.mov_ri(RCX, M)
        asm.unary_group3(4, mr)               # MUL r -> RDX:RAX
        if s:
            asm.shift_imm(RDX, left=False, count=s)
        asm.imul_imm(RDX, RDX, d)             # q * d
        if home_reg is not None:
            # The dividend still lives in its home register (MUL, SHR and IMUL
            # leave every home untouched), so compare it in place instead of
            # copying it back through RAX first (N2.81). CMP is symmetric for
            # the == / != zero test, so ZF is unchanged.
            asm.alu_rr(_ALU["cmp"], home_reg, RDX)
            return _UNSIGNED_COMPARE[expr.op]
        if reload_slot is not None:
            asm.mov_load(RAX, reload_slot)
        elif scratch is not None:
            asm.mov_rr(RAX, scratch)
        else:
            asm.pop(RAX)
        asm.alu_rr(_ALU["cmp"], RAX, RDX)     # ZF iff x == q*d iff x % d == 0
        return _UNSIGNED_COMPARE[expr.op]

    def _branch_if_false(self, expr: ExprIR, frame: _Frame, target: int) -> bool:
        """Linux conditions branch directly, without materializing booleans."""
        if not (self._optimize_operands and isinstance(expr, (CompareIR, BoolOpIR, NotIR))):
            return False
        self._emit_condition_branch(expr, frame, target, when_true=False)
        return True

    def _emit_condition_branch(self, expr: ExprIR, frame: _Frame,
                               target: int, *, when_true: bool) -> None:
        # Preserve left-to-right short circuiting, including array/division
        # faults. Labels invalidate store-to-load forwarding at joins.
        asm = self.asm
        if isinstance(expr, CompareIR):
            condition = self._emit_compare_operands(expr, frame)
            asm.jcc(CONDITIONS[condition if when_true else _INVERSE_CONDITION[condition]], target)
            if self._compare_left_slot is not None:
                # RAX still holds the compared slot value on both paths, so
                # the first statement of the body may read it from there (N2.56).
                self._forward = (("scalar", self._compare_left_slot), asm.position())
            self._compare_left_slot = None
        elif isinstance(expr, NotIR):
            self._emit_condition_branch(expr.operand, frame, target, when_true=not when_true)
        elif isinstance(expr, BoolOpIR):
            if (self._optimize_operands
                    and self._emit_range_chain_branch(expr, frame, target, when_true=when_true)):
                return
            is_and = expr.op.value == "and"
            if when_true != is_and:
                # OR true / AND false: any matching operand takes the branch.
                for operand in expr.operands:
                    self._emit_condition_branch(operand, frame, target, when_true=when_true)
            else:
                # AND true / OR false: skip the remaining operands as soon
                # as one fails the requested condition.
                short = asm.label()
                for operand in expr.operands[:-1]:
                    self._emit_condition_branch(operand, frame, short, when_true=not when_true)
                self._emit_condition_branch(expr.operands[-1], frame, target, when_true=when_true)
                asm.bind(short)
        else:
            self._emit_expr(expr, frame)
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["ne" if when_true else "e"], target)

    def _range_chain(self, expr: BoolOpIR):
        """Recognize ``x == a or ... x == b`` / ``x != a and ... x != b`` (N2.57).

        Every operand must be a same-binding integer comparison against a
        literal immediate; the distinct literals must form one consecutive
        interval of at least three values. Those operands are pure leaves, so
        a single range check has the same effects and short-circuit result.
        """
        if expr.op is BoolOpKind.OR:
            op, true_when_inside = CompareOp.EQ, True
        elif expr.op is BoolOpKind.AND:
            op, true_when_inside = CompareOp.NE, False
        else:
            return None
        if len(expr.operands) < 3:
            return None
        value = None
        literals: list[int] = []
        for operand in expr.operands:
            if not isinstance(operand, CompareIR) or operand.op is not op:
                return None
            if not isinstance(operand.operand_type, Type) or not operand.operand_type.integer:
                return None
            if not isinstance(operand.left, VarIR):
                return None
            immediate = self._signed_imm32(operand.right)
            if immediate is None:
                return None
            if value is None:
                value = operand.left
            elif operand.left.binding is not value.binding:
                return None
            literals.append(immediate)
        ordered = sorted(literals)
        if len(set(ordered)) != len(ordered):
            return None
        if ordered != list(range(ordered[0], ordered[-1] + 1)):
            return None
        low, high = ordered[0], ordered[-1]
        if low <= -2 ** 31 or high - low >= 2 ** 31:
            return None
        return value, low, high, true_when_inside

    def _emit_range_chain_branch(self, expr: BoolOpIR, frame: _Frame,
                                 target: int, *, when_true: bool) -> bool:
        """Branch on a consecutive equality chain as one unsigned range test."""
        chain = self._range_chain(expr)
        if chain is None:
            return False
        value, low, high, true_when_inside = chain
        asm = self.asm
        home = self._homed_operand(value, frame)
        if home is not None:
            if low:
                asm.lea_disp(RAX, home, -low)
            else:
                asm.mov_rr(RAX, home)
        else:
            slot = self._slot_operand(value, frame)
            if slot is not None:
                asm.mov_load(RAX, slot)
            else:
                self._emit_expr(value, frame)
            if low:
                self._emit_alu_imm(5, RAX, low)
        asm.cmp_ri32(RAX, high - low)
        inside = when_true == true_when_inside
        asm.jcc(CONDITIONS["be" if inside else "a"], target)
        self._compare_left_slot = None
        self._forward = None
        return True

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

    def _inline_call_frame(self, expr: CallIR, frame: _Frame):
        """Emit the arguments of an inlined call and return (frame, body).

        Returns None when the call is not inlined or an argument is itself a
        call (the inline form is only used for call-free arguments).
        """
        inline = self._inline_functions.get(expr.name)
        if inline is None or len(self._parameters[expr.name]) != len(expr.args):
            return None

        def call_free(argument: ExprIR) -> bool:
            return not isinstance(argument, CallIR) and all(call_free(c) for c in argument.children())

        if not all(call_free(arg) for arg in expr.args):
            return None
        asm = self.asm
        params, value = inline
        regs = (R8, R9, R10, R11)
        homes = {}
        slots: dict[int, int] = {}
        loaded: set[int] = set()

        def param_reads(node: ExprIR, binding_id: int) -> int:
            count = 1 if isinstance(node, VarIR) and node.binding.id == binding_id else 0
            for child in node.children():
                count += param_reads(child, binding_id)
            return count

        for param, arg, reg in zip(params, expr.args, regs):
            # An immutable argument value already in a stable caller
            # home cannot be changed by these call-free arguments.
            home = self._homed_operand(arg, frame)
            if home in CALLEE_SAVED_HOMES:
                homes[param.id] = home
                continue
            if (self._optimize_operands and isinstance(param.type, Type)
                    and self._is_leaf(arg, frame)
                    and param_reads(value, param.id) == 1):
                # A leaf argument that already lives in a frame slot is read
                # once by the inline body, so naming the caller's slot directly
                # saves loading it into a scratch register first (N2.56).
                slot = self._slot_operand(arg, frame)
                if slot is not None:
                    slots[param.id] = slot
                    continue
            with self._reserve_scratch(*loaded):
                if not self._emit_leaf(arg, frame, reg):
                    self._emit_expr(arg, frame)
                    asm.mov_rr(reg, RAX)
            homes[param.id] = reg
            loaded.add(reg)
        return _Frame(slots, {}, 0, homes, constants=frame.constants), value

    def _emit_inline_call_destination(self, dst: int, expr: ExprIR, frame: _Frame) -> bool:
        """Emit an inlined call whose result is computed straight into ``dst`` (N2.33).

        The inline body of a call such as ``f(x) = x + k`` is evaluated in a
        frame whose parameter homes are the caller's own registers, so the
        two-operand leaf form can compute the result in ``dst`` itself instead
        of the accumulator and a trailing copy.
        """
        if not self._optimize_operands or not isinstance(expr, CallIR):
            return False
        prepared = self._inline_call_frame(expr, frame)
        if prepared is None:
            return False
        inline_frame, value = prepared
        if self._emit_destination_form(dst, value, inline_frame):
            self._normalize(expr.type)
            return True
        self._emit_expr(value, inline_frame)
        self._normalize(expr.type)
        if dst != RAX:
            self.asm.mov_rr(dst, RAX)
        return True

    def _emit_call(self, expr: CallIR, frame: _Frame,
                   struct_return: int | None = None) -> None:
        asm = self.asm
        if expr.name not in self._function_labels:
            raise NativeBackendError(f"native backend: undefined function {expr.name!r}")
        if len(expr.args) > len(ARGUMENT_REGISTERS):  # pragma: no cover
            raise NativeBackendError(
                f"function {expr.name!r} has more parameters than this backend supports")
        parameters = self._parameters[expr.name]
        if len(parameters) != len(expr.args):
            raise NativeBackendError("native backend: inconsistent call arity")
        inline = self._inline_functions.get(expr.name)
        def call_free(argument: ExprIR) -> bool:
            return not isinstance(argument, CallIR) and all(call_free(c) for c in argument.children())

        prepared = self._inline_call_frame(expr, frame)
        if prepared is not None:
            inline_frame, value = prepared
            self._emit_expr(value, inline_frame)
            self._normalize(expr.type)
            return
        if (self._optimize_operands and inline is None
                and all(isinstance(parameter.type, Type) for parameter in parameters)
                and all(self._is_leaf(argument, frame) for argument in expr.args)
                and not (frame.homes() & frozenset(ARGUMENT_REGISTERS[:len(expr.args)]))):
            # Every argument is a single non-faulting load and no argument
            # register holds a frame value: load each one straight into its
            # ABI register instead of PUSH/POP through RAX (N2.19). One value
            # may already be forwarded in RAX; it is copied from there.
            forwarded = next((position for position, argument in enumerate(expr.args)
                              if self._is_forwarded_leaf(argument, frame)), None)
            for position, argument in enumerate(expr.args):
                target = ARGUMENT_REGISTERS[position]
                if position == forwarded:
                    asm.mov_rr(target, RAX)
                elif not self._emit_leaf(argument, frame, target):  # pragma: no cover
                    raise AssertionError("an argument checked as a leaf was not one")
            self._forward = None
            if struct_return is not None:
                asm.lea(R11, struct_return)
            asm.call(self._function_labels[expr.name])
            self._normalize_call_result(expr)
            return
        view_positions = [position for position, parameter in enumerate(parameters)
                          if isinstance(parameter.type, BytesType)
                          or (isinstance(parameter.type, ArrayType)
                              and parameter.type.length is None)]
        view_blocks = {position: index for index, position in enumerate(view_positions)}
        if view_positions:
            asm.add_ri32(RSP, -16 * len(view_positions))
            for position, block in view_blocks.items():
                argument = expr.args[position]
                disp = 16 * block
                if isinstance(parameters[position].type, BytesType):
                    if not (isinstance(argument, VarIR)
                            and isinstance(argument.binding.type, BytesType)):
                        raise NativeBackendError("native backend: inconsistent bytes argument")
                    binding = argument.binding
                    if binding.type.length is None:
                        asm.mov_load(RAX, frame.slot(binding.id))
                        asm.mov_store_base(RSP, disp, RAX)
                        asm.mov_load(RAX, frame.slot(binding.id) + 8)
                        asm.mov_store_base(RSP, disp + 8, RAX)
                    else:
                        asm.lea(RAX, frame.slot(binding.id))
                        asm.mov_store_base(RSP, disp, RAX)
                        asm.mov_ri(RAX, binding.type.length)
                        asm.mov_store_base(RSP, disp + 8, RAX)
                else:
                    if not (isinstance(argument, VarIR)
                            and isinstance(argument.binding.type, ArrayType)):
                        raise NativeBackendError("native backend: inconsistent array argument")
                    binding = argument.binding
                    if binding.type.length is None:
                        if frame.views is not None and binding.id in frame.views:
                            ptr_reg, len_reg = frame.views[binding.id]
                            asm.mov_store_base(RSP, disp, ptr_reg)
                            asm.mov_store_base(RSP, disp + 8, len_reg)
                        else:
                            asm.mov_load(RAX, frame.slot(binding.id))
                            asm.mov_store_base(RSP, disp, RAX)
                            asm.mov_load(RAX, frame.slot(binding.id) + 8)
                            asm.mov_store_base(RSP, disp + 8, RAX)
                    else:
                        if binding.id in self._static_arrays:
                            asm.lea_rip_bss(RAX, self._static_arrays[binding.id])
                        else:
                            asm.lea(RAX, frame.slot(binding.id))
                        asm.mov_store_base(RSP, disp, RAX)
                        asm.mov_ri(RAX, binding.type.length)
                        asm.mov_store_base(RSP, disp + 8, RAX)
        for position, (argument, param) in enumerate(zip(expr.args, parameters)):
            if isinstance(param.type, BytesType) or (
                    isinstance(param.type, ArrayType) and param.type.length is None):
                if isinstance(param.type, BytesType):
                    if not (isinstance(argument, VarIR)
                            and isinstance(argument.binding.type, BytesType)):
                        raise NativeBackendError("native backend: inconsistent bytes argument")
                elif not (isinstance(argument, VarIR)
                          and isinstance(argument.binding.type, ArrayType)):
                    raise NativeBackendError("native backend: inconsistent array argument")
                asm.mov_rr(RAX, RSP)
                asm.add_ri32(RAX, 8 * position + 16 * view_blocks[position])
            elif isinstance(param.type, StructType):
                if argument.struct_type != param.type:
                    raise NativeBackendError("native backend: inconsistent struct argument")
                # The callee reads the value through this address and copies it
                # into its own frame before its first statement, so the caller's
                # slots may change afterwards without touching the copy. No
                # argument expression can mutate the caller's locals and the
                # address never escapes.
                self._emit_struct_address(argument, frame)
            else:
                if (self._optimize_operands and isinstance(argument, LiteralIR)
                        and self._signed_imm32(argument) is not None):
                    # A literal argument is pushed as an immediate instead of
                    # MOV EAX, imm + PUSH RAX (N2.56).
                    asm.push_imm(self._signed_imm32(argument))
                    self._forward = None
                    continue
                self._emit_expr(argument, frame)
            asm.push(RAX)
        inline = self._inline_functions.get(expr.name)
        if inline is not None:
            params, value = inline
            # Arguments have all been evaluated before assigning these
            # caller-saved registers. Whitelisted bodies cannot call or
            # clobber R8..R11; nested argument calls have already finished.
            regs = (R8, R9, R10, R11)
            for index in reversed(range(len(expr.args))):
                asm.pop(regs[index])
            inline_frame = _Frame({}, {}, 0, {p.id: regs[i] for i, p in enumerate(params)},
                                  constants=frame.constants)
            self._emit_expr(value, inline_frame)
        else:
            for index in reversed(range(len(expr.args))):
                asm.pop(ARGUMENT_REGISTERS[index])
            if struct_return is not None:
                # A private HTMLK aggregate return: R11 points at the caller's
                # block, and the callee writes every slot of the result there.
                asm.lea(R11, struct_return)
            asm.call(self._function_labels[expr.name])
            if view_positions:
                asm.add_ri32(RSP, 16 * len(view_positions))
        self._normalize_call_result(expr)

    # -- runtime helpers --------------------------------------------------
    def _emit_text_write(self, message: bytes, fd: int) -> None:
        """Inline unbuffered ``write(fd, message, len)`` through the helper."""
        asm = self.asm
        index = self._data_blob(message)
        asm.mov_r32_data(RDI, index)
        asm.mov_ri(RSI, len(message), bits=32)
        asm.mov_ri(RDX, fd, bits=32)
        asm.call(self._helper("write_fd"))

    def _emit_stdout_bytes(self, message: bytes) -> None:
        """Append a literal byte string to the buffered Linux stdout."""
        asm = self.asm
        index = self._data_blob(message)
        asm.mov_r32_data(RDI, index)
        asm.mov_ri(RSI, len(message), bits=32)
        asm.call(self._helper("out_bytes"))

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
        loop, done, failed = asm.label(), asm.label(), asm.label()
        # Reorder the arguments once into the syscall's own registers
        # (write: rdi=fd, rsi=buf, rdx=count) with two XCHG swaps and keep the
        # loop state there; the kernel leaves rsi and rdx intact across a
        # syscall. No other register is touched (N2.44), so flush_stdout
        # saves nothing and no stack frame is needed. N2.56: the remaining
        # count is tested at the bottom where SUB already sets ZF, dropping
        # the entry TEST/JE and the unconditional back edge; every caller
        # passes a positive length (the stderr bytes path tests it).
        asm.xchg_rr(RDI, RDX)        # rdi = file descriptor, rdx = pointer
        asm.xchg_rr(RSI, RDX)        # rsi = message pointer, rdx = count
        asm.bind(loop)
        asm.mov_ri(RAX, 1, bits=32)  # write
        asm.syscall()
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["le"], failed)   # error: stop, never spin
        asm.alu_rr(_ALU["add"], RSI, RAX)
        asm.alu_rr(_ALU["sub"], RDX, RAX)
        asm.jcc(CONDITIONS["ne"], loop)
        asm.bind(done)
        asm.ret()
        asm.bind(failed)
        # A failed stdout write is remembered, exactly like C's ferror(stdout);
        # stderr write errors do not change the process exit status.
        if self._optimize_operands:
            # Every caller passes the fd zero-extended (32-bit MOV), so the
            # 32-bit compare is the same question in one byte less (N2.68).
            asm.cmp_r32_imm(RDI, 1)
        else:
            asm.cmp_ri32(RDI, 1)         # rdi still holds the fd
        asm.jcc(CONDITIONS["ne"], done)
        if self._optimize_operands:
            # The error word starts zero and is read as a qword: one byte
            # store leaves the same 64-bit value (N2.68).
            asm.mov_store_rip_bss_imm8(1, BSS_STDOUT_ERROR)
        else:
            asm.mov_store_rip_bss_imm32(1, BSS_STDOUT_ERROR)
        asm.ret()

    # -- Linux buffered I/O helpers (PR1) --------------------------------
    def _emit_flush_stdout(self) -> None:
        """flush_stdout(): write the buffered stdout bytes to fd 1 and reset.

        Preserves R8-R10 (write_fd clobbers none of them, N2.44) so the stdin
        refill path can call it while a read_line/read_word/input parser keeps
        its loop state there. RAX, RCX, RDX, RSI, RDI and R11 are scratch. An
        empty buffer costs one load and a test; a write error is ignored
        exactly as write_fd stops on one.
        """
        asm = self.asm
        done = asm.label()
        if self._optimize_operands:
            # The buffered count never exceeds IO_BUFFER_BYTES (0x10000), so
            # a 32-bit zero-extending load is the same value in one byte less.
            asm.mov_load_rip_bss32(RSI, BSS_STDOUT_COUNT)
        else:
            asm.mov_load_rip_bss(RSI, BSS_STDOUT_COUNT)
        asm.alu_rr(_ALU["test"], RSI, RSI)
        asm.jcc(CONDITIONS["e"], done)
        if self._optimize_constants:
            asm.mov_r32_bss(RDI, BSS_STDOUT_BUFFER)
        else:
            asm.lea_rip_bss(RDI, BSS_STDOUT_BUFFER)
        asm.mov_ri(RDX, 1, bits=32)          # stdout
        asm.call(self._helper("write_fd"))
        self._zero_reg_gated(RAX)
        if self._optimize_operands:
            asm.mov_store_rip_bss32(RAX, BSS_STDOUT_COUNT)
        else:
            asm.mov_store_rip_bss(RAX, BSS_STDOUT_COUNT)
        asm.bind(done)
        asm.ret()

    def _emit_out_bytes(self) -> None:
        """out_bytes(rdi=src, rsi=len): append bytes to buffered stdout.

        Small writes append to the 64 KiB .bss buffer. A write that does not
        fit flushes the buffer first; a write of a buffer size or more then
        goes straight to write_fd instead of being copied through the buffer.
        """
        asm = self.asm
        done, append, direct = asm.label(), asm.label(), asm.label()
        asm.alu_rr(_ALU["test"], RSI, RSI)
        asm.jcc(CONDITIONS["e"], done)
        asm.mov_load_rip_bss(R8, BSS_STDOUT_COUNT)
        if self._optimize_operands:
            # count + len <= capacity: one LEA and one CMP instead of the
            # 0x10000 - count subtraction (N2.57). count <= 65536 holds, so
            # the unsigned sum wraps only for a length near 2^64.
            asm.lea_scaled(RAX, R8, RSI, 1)
            asm.cmp_rax_imm32(IO_BUFFER_BYTES)
            asm.jcc(CONDITIONS["be"], append)
        else:
            asm.mov_ri(RAX, IO_BUFFER_BYTES, bits=32)
            asm.alu_rr(_ALU["sub"], RAX, R8)    # free space in the buffer
            asm.alu_rr(_ALU["cmp"], RSI, RAX)
            asm.jcc(CONDITIONS["be"], append)
        # Does not fit: flush the buffered bytes, keeping src/len across it.
        asm.push(RDI)
        asm.push(RSI)
        asm.call(self._helper("flush_stdout"))
        asm.pop(RSI)
        asm.pop(RDI)
        asm.cmp_ri32(RSI, IO_BUFFER_BYTES)
        asm.jcc(CONDITIONS["ae"], direct)
        self._zero_reg_gated(R8)     # buffer is empty after the flush
        asm.bind(append)
        asm.mov_rr(RCX, RSI)                 # length, added to R8 before REP MOVSB
        asm.mov_rr(RSI, RDI)                 # source pointer
        if self._optimize_operands:
            # buffer address + count in one LEA (N2.58); count is R8.
            asm.lea_bss_base(RDI, R8, BSS_STDOUT_BUFFER)
        else:
            if self._optimize_constants:
                asm.mov_r32_bss(RDI, BSS_STDOUT_BUFFER)
            else:
                asm.lea_rip_bss(RDI, BSS_STDOUT_BUFFER)
            asm.alu_rr(_ALU["add"], RDI, R8)
        if self._optimize_operands:
            # The count is updated in place: REP MOVSB leaves RCX at zero,
            # so add the length to the .bss word before the copy (N2.68).
            asm.alu_store_rip_bss(_ALU["add"], RCX, BSS_STDOUT_COUNT)
        else:
            asm.alu_rr(_ALU["add"], R8, RCX)
        asm.rep_movsb()
        if not self._optimize_operands:
            asm.mov_store_rip_bss(R8, BSS_STDOUT_COUNT)
        asm.bind(done)
        asm.ret()
        asm.bind(direct)
        asm.mov_ri(RDX, 1, bits=32)
        if self._optimize_operands:
            # out_bytes has no frame and returns nothing: write_fd returns
            # straight to out_bytes' caller, so a tail JMP replaces
            # CALL (5 B) + RET (1 B) with a 2-5 B jump (N2.68).
            asm.jmp(self._helper("write_fd"))
        else:
            asm.call(self._helper("write_fd"))
            asm.ret()

    def _emit_stdin_getc(self) -> None:
        """stdin_getc() -> RAX: one stdin byte (0..255) or -1 at EOF.

        Serves the byte from the 64 KiB .bss refill buffer; when it is empty a
        single read(0, buffer, 65536) refills it. Short reads are used as the
        returned length; EINTR retries the read; 0 or any other error is EOF.
        Before blocking on read(0, ...) the buffered stdout is flushed so a
        prompt printed without a newline is visible first. R8-R10 are preserved
        for the read_line/read_word/input parsers; RAX, RSI, RDI, RDX, RCX and
        R11 are scratch (the same contract as the old one-byte getc).
        """
        asm = self.asm
        have, retry, refilled = asm.label(), asm.label(), asm.label()
        asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
        if self._optimize_operands:
            # N2.70: compare the buffered position against the end word in
            # place, without loading RDX first (the hot path runs per byte).
            asm.cmp_r64_rip_bss(RSI, BSS_STDIN_END)
        else:
            asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
            asm.alu_rr(_ALU["cmp"], RSI, RDX)
        asm.jcc(CONDITIONS["b"], have)
        asm.call(self._helper("flush_stdout"))
        asm.bind(retry)
        self._zero_reg_gated(RAX)    # SYS_read = 0
        self._zero_reg_gated(RDI)    # fd 0
        asm.lea_rip_bss(RSI, BSS_STDIN_BUFFER)
        asm.mov_ri(RDX, IO_BUFFER_BYTES, bits=32)
        asm.syscall()
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["g"], refilled)
        asm.cmp_ri32(RAX, -LINUX_EINTR)
        asm.jcc(CONDITIONS["e"], retry)
        asm.mov_ri(RAX, -1)
        asm.ret()
        asm.bind(refilled)
        asm.lea_rip_bss(RSI, BSS_STDIN_BUFFER)
        asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
        asm.mov_rr(RDX, RSI)
        asm.alu_rr(_ALU["add"], RDX, RAX)
        asm.mov_store_rip_bss(RDX, BSS_STDIN_END)
        asm.bind(have)
        asm.movzx_load_base(RAX, RSI)
        asm.inc_rr(RSI)
        asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
        asm.ret()

    def _emit_print_u64_raw(self) -> None:
        """print_u64_raw(rdi=value): decimal digits only, on stdout (no newline)."""
        asm = self.asm
        digits = asm.label()
        if self._optimize_operands:
            asm.enter_frame(32)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -32)
        asm.lea(RSI, 0)              # one past the highest digit slot [rbp-1]
        asm.mov_rr(R8, RSI)          # end position
        if self._optimize_operands:
            asm.xchg_rr(RAX, RDI)    # rdi is dead after entry (N2.69)
        else:
            asm.mov_rr(RAX, RDI)
        if self._optimize_constants and self._loop_value_print:
            magic_data = self._wide_const(U64_DIV100_MAGIC)
            table = self._data_blob(TWO_DIGIT_TABLE)
            asm.lea_rip_data_linux(R11, table)
        elif self._optimize_constants:
            magic_data = self._wide_const(U64_DIV10_MAGIC)
        else:
            asm.mov_ri(RCX, 10)
        asm.bind(digits)
        if self._optimize_constants and self._loop_value_print:
            # N2.70: two decimal digits per multiply-high from a 100-entry pair
            # table (loops that print values; the table is not emitted for a
            # program that never prints a value inside a loop).  y = x >> 2
            # and MUL [M100] give q = x / 100 in RDX; r = x - 100*q indexes
            # the table word holding the two ASCII digits.
            asm.mov_rr(RCX, RAX)              # x for the remainder
            asm.shift_imm(RAX, left=False, count=2)   # y = x >> 2
            asm.unary_group3_rip(4, magic_data)  # MUL [M100] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV100_SHIFT)  # q = y / 100
            asm.mov_rr(RAX, RDX)              # q = x / 100 (next x)
            asm.imul_imm(R9, RAX, -100)       # -100*q
            asm.alu_rr(_ALU["add"], RCX, R9)  # r = x - 100*q, 0..99
            asm.movzx_load_base_indexed(RDX, R11, RCX, 2)  # two ASCII digits
            asm.alu_imm(5, RSI, 2)            # SUB RSI, 2
            asm.mov_store16_base(RSI, RDX)    # MOV [RSI], DX
        elif self._optimize_constants:
            asm.mov_rr(RCX, RAX)              # original x for the digit
            asm.unary_group3_rip(4, magic_data)  # MUL [rip+magic] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV10_SHIFT)
            asm.xchg_rr(RAX, RDX)             # RAX = quotient, RDX = old x
            asm.imul_imm(RDX, RAX, -10)       # -10*q, so one LEA makes the digit
            asm.lea_scaled_disp(RCX, RCX, RDX, 1, 0x30)  # x - q*10 + '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RCX)
        else:
            asm.mov_ri(RDX, 0, bits=32)
            asm.unary_group3(6, RCX)          # div rcx -> rax quotient, rdx digit
            asm.code += b"\x80\xC2\x30"       # ADD DL, '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RDX)        # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        if self._optimize_constants and self._loop_value_print:
            # The top pair may be a padded 0d for an odd digit count (00 for
            # zero); drop that one leading '0'.
            no_trim = asm.label()
            asm.movzx_load_base(RAX, RSI)
            asm.cmp_r32_imm(RAX, 0x30)
            asm.jcc(CONDITIONS["ne"], no_trim)
            asm.inc_rr(RSI)
            asm.bind(no_trim)
        asm.mov_rr(RDI, RSI)         # start of digits
        asm.mov_rr(RSI, R8)
        asm.alu_rr(_ALU["sub"], RSI, RDI)
        asm.call(self._helper("out_bytes"))
        asm.leave()
        asm.ret()

    def _emit_print_u64(self) -> None:
        """print_u64(rdi=value): decimal digits, then a newline, on stdout."""
        asm = self.asm
        digits = asm.label()
        if self._optimize_operands:
            asm.enter_frame(32)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -32)
        asm.lea(RSI, -1)
        if self._optimize_operands:
            asm.mov_byte_imm_base(RSI, 10)   # newline at [rbp-1] (N2.56)
        else:
            asm.mov_byte_imm(-1, 10)     # newline at [rbp-1]
        if self._optimize_operands:
            asm.xchg_rr(RAX, RDI)    # rdi is dead after entry (N2.69)
        else:
            asm.mov_rr(RAX, RDI)
        if self._optimize_constants and self._loop_value_print:
            magic_data = self._wide_const(U64_DIV100_MAGIC)
            table = self._data_blob(TWO_DIGIT_TABLE)
            asm.lea_rip_data_linux(R11, table)
        elif self._optimize_constants:
            magic_data = self._wide_const(U64_DIV10_MAGIC)
        else:
            asm.mov_ri(RCX, 10)
        asm.bind(digits)
        if self._optimize_constants and self._loop_value_print:
            # N2.70: two decimal digits per multiply-high from a 100-entry pair
            # table (loops that print values; the table is not emitted for a
            # program that never prints a value inside a loop).  y = x >> 2
            # and MUL [M100] give q = x / 100 in RDX; r = x - 100*q indexes
            # the table word holding the two ASCII digits.
            asm.mov_rr(RCX, RAX)              # x for the remainder
            asm.shift_imm(RAX, left=False, count=2)   # y = x >> 2
            asm.unary_group3_rip(4, magic_data)  # MUL [M100] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV100_SHIFT)  # q = y / 100
            asm.mov_rr(RAX, RDX)              # q = x / 100 (next x)
            asm.imul_imm(R9, RAX, -100)       # -100*q
            asm.alu_rr(_ALU["add"], RCX, R9)  # r = x - 100*q, 0..99
            asm.movzx_load_base_indexed(RDX, R11, RCX, 2)  # two ASCII digits
            asm.alu_imm(5, RSI, 2)            # SUB RSI, 2
            asm.mov_store16_base(RSI, RDX)    # MOV [RSI], DX
        elif self._optimize_constants:
            asm.mov_rr(RCX, RAX)              # original x for the digit
            asm.unary_group3_rip(4, magic_data)  # MUL [rip+magic] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV10_SHIFT)
            asm.xchg_rr(RAX, RDX)             # RAX = quotient, RDX = old x
            asm.imul_imm(RDX, RAX, -10)       # -10*q, so one LEA makes the digit
            asm.lea_scaled_disp(RCX, RCX, RDX, 1, 0x30)  # x - q*10 + '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RCX)
        else:
            asm.mov_ri(RDX, 0, bits=32)
            asm.unary_group3(6, RCX)          # div rcx -> rax quotient, rdx digit
            asm.code += b"\x80\xC2\x30"       # ADD DL, '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RDX)        # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        if self._optimize_constants and self._loop_value_print:
            # The top pair may be a padded 0d for an odd digit count (00 for
            # zero); drop that one leading '0'.
            no_trim = asm.label()
            asm.movzx_load_base(RAX, RSI)
            asm.cmp_r32_imm(RAX, 0x30)
            asm.jcc(CONDITIONS["ne"], no_trim)
            asm.inc_rr(RSI)
            asm.bind(no_trim)
        asm.mov_rr(RDI, RSI)         # start of digits
        asm.mov_rr(RSI, RBP)         # one past the newline byte at [rbp-1]
        asm.alu_rr(_ALU["sub"], RSI, RDI)   # the newline byte is in the span
        asm.call(self._helper("out_bytes"))
        asm.leave()
        asm.ret()

    def _emit_print_i64_raw(self) -> None:
        """print_i64_raw(rdi=sign-extended value): optional '-' then digits."""
        asm = self.asm
        negative = asm.label()
        asm.alu_rr(_ALU["test"], RDI, RDI)
        asm.jcc(CONDITIONS["s"], negative)
        asm.jmp(self._helper("print_u64_raw"))
        asm.bind(negative)
        if self._optimize_operands:
            asm.enter_frame(16)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -16)
        asm.mov_store(-16, RDI)
        asm.mov_byte_imm(-1, 0x2D)   # '-'
        asm.lea(RDI, -1)
        asm.mov_ri(RSI, 1, bits=32)
        asm.call(self._helper("out_bytes"))
        asm.mov_load(RDI, -16)
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        if self._optimize_operands:
            asm.leave()
            asm.jmp(self._helper("print_u64_raw"))
        else:
            asm.call(self._helper("print_u64_raw"))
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
        if self._optimize_operands:
            asm.enter_frame(16)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -16)
        asm.mov_store(-16, RDI)      # saved value, clear of the '-' byte below
        asm.mov_byte_imm(-1, 0x2D)   # '-'
        asm.lea(RDI, -1)
        asm.mov_ri(RSI, 1, bits=32)
        asm.call(self._helper("out_bytes"))
        asm.mov_load(RDI, -16)
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        if self._optimize_operands:
            asm.leave()
            asm.jmp(self._helper("print_u64"))
        else:
            asm.call(self._helper("print_u64"))
            asm.leave()
            asm.ret()

    def _emit_eprint_u64_raw(self) -> None:
        """eprint_u64_raw(rdi=value): decimal digits only, on stderr (no newline)."""
        asm = self.asm
        digits = asm.label()
        if self._optimize_operands:
            asm.enter_frame(32)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -32)
        asm.lea(RSI, 0)              # one past the highest digit slot [rbp-1]
        asm.mov_rr(R8, RSI)          # end position
        if self._optimize_operands:
            asm.xchg_rr(RAX, RDI)    # rdi is dead after entry (N2.69)
        else:
            asm.mov_rr(RAX, RDI)
        if self._optimize_constants and self._loop_value_print:
            magic_data = self._wide_const(U64_DIV100_MAGIC)
            table = self._data_blob(TWO_DIGIT_TABLE)
            asm.lea_rip_data_linux(R11, table)
        elif self._optimize_constants:
            magic_data = self._wide_const(U64_DIV10_MAGIC)
        else:
            asm.mov_ri(RCX, 10)
        asm.bind(digits)
        if self._optimize_constants and self._loop_value_print:
            # N2.70: two decimal digits per multiply-high from a 100-entry pair
            # table (loops that print values; the table is not emitted for a
            # program that never prints a value inside a loop).  y = x >> 2
            # and MUL [M100] give q = x / 100 in RDX; r = x - 100*q indexes
            # the table word holding the two ASCII digits.
            asm.mov_rr(RCX, RAX)              # x for the remainder
            asm.shift_imm(RAX, left=False, count=2)   # y = x >> 2
            asm.unary_group3_rip(4, magic_data)  # MUL [M100] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV100_SHIFT)  # q = y / 100
            asm.mov_rr(RAX, RDX)              # q = x / 100 (next x)
            asm.imul_imm(R9, RAX, -100)       # -100*q
            asm.alu_rr(_ALU["add"], RCX, R9)  # r = x - 100*q, 0..99
            asm.movzx_load_base_indexed(RDX, R11, RCX, 2)  # two ASCII digits
            asm.alu_imm(5, RSI, 2)            # SUB RSI, 2
            asm.mov_store16_base(RSI, RDX)    # MOV [RSI], DX
        elif self._optimize_constants:
            asm.mov_rr(RCX, RAX)              # original x for the digit
            asm.unary_group3_rip(4, magic_data)  # MUL [rip+magic] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV10_SHIFT)
            asm.xchg_rr(RAX, RDX)             # RAX = quotient, RDX = old x
            asm.imul_imm(RDX, RAX, -10)       # -10*q, so one LEA makes the digit
            asm.lea_scaled_disp(RCX, RCX, RDX, 1, 0x30)  # x - q*10 + '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RCX)
        else:
            asm.mov_ri(RDX, 0, bits=32)
            asm.unary_group3(6, RCX)          # div rcx -> rax quotient, rdx digit
            asm.code += b"\x80\xC2\x30"       # ADD DL, '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RDX)        # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        if self._optimize_constants and self._loop_value_print:
            # The top pair may be a padded 0d for an odd digit count (00 for
            # zero); drop that one leading '0'.
            no_trim = asm.label()
            asm.movzx_load_base(RAX, RSI)
            asm.cmp_r32_imm(RAX, 0x30)
            asm.jcc(CONDITIONS["ne"], no_trim)
            asm.inc_rr(RSI)
            asm.bind(no_trim)
        asm.mov_rr(RDI, RSI)         # start of digits
        asm.mov_rr(RSI, R8)
        asm.alu_rr(_ALU["sub"], RSI, RDI)
        asm.mov_ri(RDX, 2, bits=32)  # stderr
        if self._optimize_operands:
            asm.leave()
            asm.jmp(self._helper("write_fd"))
        else:
            asm.call(self._helper("write_fd"))
            asm.leave()
            asm.ret()

    def _emit_eprint_u64(self) -> None:
        """eprint_u64(rdi=value): decimal digits, then a newline, on stderr."""
        asm = self.asm
        digits = asm.label()
        if self._optimize_operands:
            asm.enter_frame(32)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -32)
        asm.lea(RSI, -1)
        if self._optimize_operands:
            asm.mov_byte_imm_base(RSI, 10)   # newline at [rbp-1] (N2.56)
        else:
            asm.mov_byte_imm(-1, 10)     # newline at [rbp-1]
        if self._optimize_operands:
            asm.xchg_rr(RAX, RDI)    # rdi is dead after entry (N2.69)
        else:
            asm.mov_rr(RAX, RDI)
        if self._optimize_constants and self._loop_value_print:
            magic_data = self._wide_const(U64_DIV100_MAGIC)
            table = self._data_blob(TWO_DIGIT_TABLE)
            asm.lea_rip_data_linux(R11, table)
        elif self._optimize_constants:
            magic_data = self._wide_const(U64_DIV10_MAGIC)
        else:
            asm.mov_ri(RCX, 10)
        asm.bind(digits)
        if self._optimize_constants and self._loop_value_print:
            # N2.70: two decimal digits per multiply-high from a 100-entry pair
            # table (loops that print values; the table is not emitted for a
            # program that never prints a value inside a loop).  y = x >> 2
            # and MUL [M100] give q = x / 100 in RDX; r = x - 100*q indexes
            # the table word holding the two ASCII digits.
            asm.mov_rr(RCX, RAX)              # x for the remainder
            asm.shift_imm(RAX, left=False, count=2)   # y = x >> 2
            asm.unary_group3_rip(4, magic_data)  # MUL [M100] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV100_SHIFT)  # q = y / 100
            asm.mov_rr(RAX, RDX)              # q = x / 100 (next x)
            asm.imul_imm(R9, RAX, -100)       # -100*q
            asm.alu_rr(_ALU["add"], RCX, R9)  # r = x - 100*q, 0..99
            asm.movzx_load_base_indexed(RDX, R11, RCX, 2)  # two ASCII digits
            asm.alu_imm(5, RSI, 2)            # SUB RSI, 2
            asm.mov_store16_base(RSI, RDX)    # MOV [RSI], DX
        elif self._optimize_constants:
            asm.mov_rr(RCX, RAX)              # original x for the digit
            asm.unary_group3_rip(4, magic_data)  # MUL [rip+magic] -> RDX:RAX
            asm.shift_imm(RDX, left=False, count=U64_DIV10_SHIFT)
            asm.xchg_rr(RAX, RDX)             # RAX = quotient, RDX = old x
            asm.imul_imm(RDX, RAX, -10)       # -10*q, so one LEA makes the digit
            asm.lea_scaled_disp(RCX, RCX, RDX, 1, 0x30)  # x - q*10 + '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RCX)
        else:
            asm.mov_ri(RDX, 0, bits=32)
            asm.unary_group3(6, RCX)          # div rcx -> rax quotient, rdx digit
            asm.code += b"\x80\xC2\x30"       # ADD DL, '0'
            asm.code += b"\x48\xFF\xCE"       # DEC RSI
            asm.mov_byte_reg(RSI, RDX)        # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        if self._optimize_constants and self._loop_value_print:
            # The top pair may be a padded 0d for an odd digit count (00 for
            # zero); drop that one leading '0'.
            no_trim = asm.label()
            asm.movzx_load_base(RAX, RSI)
            asm.cmp_r32_imm(RAX, 0x30)
            asm.jcc(CONDITIONS["ne"], no_trim)
            asm.inc_rr(RSI)
            asm.bind(no_trim)
        asm.mov_rr(RDI, RSI)         # start of digits
        asm.mov_rr(RSI, RBP)         # one past the newline byte at [rbp-1]
        asm.alu_rr(_ALU["sub"], RSI, RDI)   # the newline byte is in the span
        asm.mov_ri(RDX, 2, bits=32)  # stderr
        if self._optimize_operands:
            asm.leave()
            asm.jmp(self._helper("write_fd"))
        else:
            asm.call(self._helper("write_fd"))
            asm.leave()
            asm.ret()

    def _emit_eprint_i64_raw(self) -> None:
        """eprint_i64_raw(rdi=sign-extended value): optional '-' then digits."""
        asm = self.asm
        negative = asm.label()
        asm.alu_rr(_ALU["test"], RDI, RDI)
        asm.jcc(CONDITIONS["s"], negative)
        asm.jmp(self._helper("eprint_u64_raw"))
        asm.bind(negative)
        if self._optimize_operands:
            asm.enter_frame(16)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -16)
        asm.mov_store(-16, RDI)
        asm.mov_byte_imm(-1, 0x2D)   # '-'
        asm.lea(RDI, -1)
        asm.mov_ri(RSI, 1, bits=32)
        asm.mov_ri(RDX, 2, bits=32)  # stderr
        asm.call(self._helper("write_fd"))
        asm.mov_load(RDI, -16)
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        if self._optimize_operands:
            asm.leave()
            asm.jmp(self._helper("eprint_u64_raw"))
        else:
            asm.call(self._helper("eprint_u64_raw"))
            asm.leave()
            asm.ret()

    def _emit_eprint_i64(self) -> None:
        """eprint_i64(rdi=sign-extended value): optional '-' then eprint_u64."""
        asm = self.asm
        negative = asm.label()
        asm.alu_rr(_ALU["test"], RDI, RDI)
        asm.jcc(CONDITIONS["s"], negative)
        asm.jmp(self._helper("eprint_u64"))
        asm.bind(negative)
        if self._optimize_operands:
            asm.enter_frame(16)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -16)
        asm.mov_store(-16, RDI)      # saved value, clear of the '-' byte below
        asm.mov_byte_imm(-1, 0x2D)   # '-'
        asm.lea(RDI, -1)
        asm.mov_ri(RSI, 1, bits=32)
        asm.mov_ri(RDX, 2, bits=32)  # stderr
        asm.call(self._helper("write_fd"))
        asm.mov_load(RDI, -16)
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        if self._optimize_operands:
            asm.leave()
            asm.jmp(self._helper("eprint_u64"))
        else:
            asm.call(self._helper("eprint_u64"))
            asm.leave()
            asm.ret()

    def _emit_fault_divide_by_zero(self) -> None:
        if self.ring3:
            self._emit_abort_syscall()
            return
        asm = self.asm
        # Flush buffered stdout before the stderr marker so output printed
        # before the fault is never lost (the C path's exit() flushes stdio).
        asm.call(self._helper("flush_stdout"))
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
        asm.call(self._helper("flush_stdout"))
        self._emit_text_write(ARRAY_BOUNDS_MESSAGE, 2)
        asm.mov_ri(RAX, 231, bits=32)
        asm.mov_ri(RDI, 66, bits=32)
        asm.syscall()
        asm.ud2()

    def _emit_fault_stack_overflow(self) -> None:
        """Bounded recursion overflow: flush stdout, stderr marker, exit 68."""
        asm = self.asm
        asm.call(self._helper("flush_stdout"))
        self._emit_text_write(STACK_OVERFLOW_MESSAGE, 2)
        asm.mov_ri(RAX, 231, bits=32)
        asm.mov_ri(RDI, STACK_OVERFLOW_EXIT, bits=32)
        asm.syscall()
        asm.ud2()

    # -- Linux <input> helpers -------------------------------------------
    def _emit_fault_input(self, message: bytes) -> None:
        """Input fault: flush stdout, exact stderr marker, exit_group(67), UD2."""
        asm = self.asm
        asm.call(self._helper("flush_stdout"))
        self._emit_text_write(message, 2)
        asm.mov_ri(RAX, 231, bits=32)
        asm.mov_ri(RDI, INPUT_ERROR_EXIT, bits=32)
        asm.syscall()
        asm.ud2()

    def _emit_input_stdin(self) -> None:
        """input_stdin(rdi=kind, rsi=nonfatal) -> RAX=value, RDX=ok."""
        self._emit_input_parse(arg_mode=False)

    def _emit_input_arg(self) -> None:
        """input_arg(rdi=argv index, rsi=kind, rdx=nonfatal) -> RAX=value, RDX=ok."""
        self._emit_input_parse(arg_mode=True)

    def _emit_input_parse(self, *, arg_mode: bool) -> None:
        """Token reader shared by the stdin and argv entry points.

        The token grammar and the numeric ranges are byte-for-byte the same
        rules as the generated C helper: optional whitespace, an optional '-'
        only at the first character, decimal digits, then whitespace/end.
        Frame slots: [rbp-8] kind, [rbp-16] argv text pointer (arg mode),
        [rbp-24] nonfatal flag. On success RAX = value and RDX = 1. A failure
        with nonfatal = 0 calls the same fault_input_* helper as before (flush
        stdout, stderr marker, exit 67); with nonfatal = 1 (<input ok="flag">)
        it returns RAX = 0 and RDX = 0 without writing stderr or exiting.
        stdin bytes come from the shared 64 KiB buffered stdin_getc.
        R8 = magnitude, R9 = flags (1 negative, 2 digits seen, 4 invalid,
        8 overflow), R10 = kind.
        """
        asm = self.asm
        if self._optimize_operands:
            asm.enter_frame(64)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -64)

        fail_stubs: dict[str, int] = {}

        def fail(helper_name: str) -> None:
            if self._optimize_operands:
                # One shared failure tail per fault helper (N2.65): a site
                # jumps to its stub instead of repeating the 22-byte block
                # (nonfatal return or fatal call + UD2) inline. The stub
                # starts with a load and a TEST, so no flag, register or
                # memory value from the site is read before it is set.
                stub = fail_stubs.get(helper_name)
                if stub is None:
                    stub = asm.label()
                    fail_stubs[helper_name] = stub
                asm.jmp(stub)
                return
            fatal = asm.label()
            asm.mov_load(RAX, -24)               # nonfatal
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["e"], fatal)
            self._zero_reg_gated(RAX)     # value = 0
            self._zero_reg_gated(RDX)     # ok = false
            asm.leave()
            asm.ret()
            asm.bind(fatal)
            asm.call(self._helper(helper_name))
            asm.ud2()

        if arg_mode:
            asm.mov_store(-8, RSI)
            asm.mov_store(-24, RDX)
            asm.mov_load_base(RAX, R15, 0)       # argc at initial [rsp]
            present = asm.label()
            asm.alu_rr(_ALU["cmp"], RAX, RDI)
            asm.jcc(CONDITIONS["a"], present)    # argc > k (unsigned)
            fail("fault_input_missing_arg")
            asm.bind(present)
            asm.mov_rr(RSI, R15)
            asm.add_ri32(RSI, 8)                 # &argv[0]
            asm.mov_ri(RCX, 8)
            asm.imul_rr(RCX, RDI)                # 8 * k
            asm.alu_rr(_ALU["add"], RSI, RCX)
            asm.mov_load_base(RSI, RSI, 0)       # argv[k]
            asm.mov_store(-16, RSI)
        else:
            asm.mov_store(-8, RDI)               # kind
            asm.mov_store(-24, RSI)              # nonfatal
        asm.mov_load(R10, -8)
        self._zero_reg_gated(R8)          # magnitude = 0
        self._zero_reg_gated(R9)          # flags = 0

        def next_char(eof_label: int) -> None:
            if arg_mode:
                asm.mov_load(RSI, -16)
                asm.movzx_load_base(RAX, RSI)
                asm.alu_rr(_ALU["test"], RAX, RAX)
                asm.jcc(CONDITIONS["e"], eof_label)
                asm.inc_rr(RSI)
                asm.mov_store(-16, RSI)
            else:
                asm.call(self._helper("stdin_getc"))
                if self._optimize_operands:
                    asm.cmp_r32_imm(RAX, -1)
                else:
                    asm.cmp_ri32(RAX, -1)
                asm.jcc(CONDITIONS["e"], eof_label)

        def is_space(space_label: int) -> None:
            asm.cmp_ri32(RAX, 0x20)
            asm.jcc(CONDITIONS["e"], space_label)
            if self._optimize_operands:
                asm.lea_disp(RCX, RAX, -0x09)    # c - 9 in one LEA (N2.70)
            else:
                asm.mov_rr(RCX, RAX)
                asm.alu_imm(5, RCX, 0x09)
            asm.cmp_ri32(RCX, 4)
            asm.jcc(CONDITIONS["be"], space_label)

        def feed() -> None:
            not_dash, multiply, overflow = asm.label(), asm.label(), asm.label()
            invalid, after = asm.label(), asm.label()
            asm.cmp_ri32(RAX, 0x2D)              # '-'
            asm.jcc(CONDITIONS["ne"], not_dash)
            asm.test_imm(R9, 3)
            asm.jcc(CONDITIONS["ne"], invalid)
            asm.alu_imm(1, R9, 1)                # flags |= NEG
            asm.jmp(after)
            asm.bind(not_dash)
            if self._optimize_operands:
                asm.lea_disp(RCX, RAX, -0x30)    # digit = c - '0' (N2.70)
            else:
                asm.mov_rr(RCX, RAX)
                asm.alu_imm(5, RCX, 0x30)        # digit = c - '0'
            asm.cmp_ri32(RCX, 9)
            asm.jcc(CONDITIONS["a"], invalid)
            asm.alu_imm(1, R9, 2)                # flags |= DIGITS
            asm.test_imm(R9, 8)
            asm.jcc(CONDITIONS["ne"], after)
            if self._allow_rip_literal():
                asm.alu_r64_rip(_ALU_RM["cmp"], R8,
                                self._wide_const(1844674407370955161))
            else:
                asm.mov_ri(R11, 1844674407370955161)  # UINT64_MAX // 10
                asm.alu_rr(_ALU["cmp"], R8, R11)
            asm.jcc(CONDITIONS["b"], multiply)
            asm.jcc(CONDITIONS["a"], overflow)
            asm.cmp_ri32(RCX, 5)
            asm.jcc(CONDITIONS["a"], overflow)
            asm.bind(multiply)
            asm.imul_imm(R8, R8, 10)
            asm.alu_rr(_ALU["add"], R8, RCX)
            asm.jmp(after)
            asm.bind(overflow)
            asm.alu_imm(1, R9, 8)                # flags |= OVERFLOW
            asm.jmp(after)
            asm.bind(invalid)
            asm.alu_imm(1, R9, 4)                # flags |= INVALID
            asm.bind(after)

        skip = asm.label()
        skip_eof = asm.label()
        read_loop = asm.label()
        ws_seen = asm.label()
        finish = asm.label()
        asm.bind(skip)
        next_char(skip_eof)
        is_space(skip)
        feed()
        asm.bind(read_loop)
        next_char(finish)
        is_space(ws_seen)
        feed()
        asm.jmp(read_loop)
        asm.bind(ws_seen)
        if arg_mode:
            trail = asm.label()
            asm.bind(trail)
            next_char(finish)
            is_space(trail)
            asm.alu_imm(1, R9, 4)                # non-space after the token
            asm.jmp(finish)
        else:
            asm.jmp(finish)                      # stdin consumed the space
        asm.bind(skip_eof)
        fail("fault_input_invalid_token" if arg_mode else "fault_input_eof")
        asm.bind(finish)
        have_digits = asm.label()
        asm.test_imm(R9, 2)
        asm.jcc(CONDITIONS["ne"], have_digits)
        asm.alu_imm(1, R9, 4)                    # empty token is invalid
        asm.bind(have_digits)
        valid = asm.label()
        asm.test_imm(R9, 4)
        asm.jcc(CONDITIONS["e"], valid)
        fail("fault_input_invalid_token")
        asm.bind(valid)
        in_range = asm.label()
        asm.test_imm(R9, 8)
        asm.jcc(CONDITIONS["e"], in_range)
        fail("fault_input_out_of_range")
        asm.bind(in_range)

        def range_fault() -> None:
            fail("fault_input_out_of_range")

        kind_u64, kind_u32, kind_bool = asm.label(), asm.label(), asm.label()
        kind_i32, kind_i64, done = asm.label(), asm.label(), asm.label()
        asm.cmp_ri32(R10, 1)
        asm.jcc(CONDITIONS["e"], kind_u64)
        asm.cmp_ri32(R10, 0)
        asm.jcc(CONDITIONS["e"], kind_u32)
        asm.cmp_ri32(R10, 4)
        asm.jcc(CONDITIONS["e"], kind_bool)
        asm.cmp_ri32(R10, 2)
        asm.jcc(CONDITIONS["e"], kind_i32)
        asm.jmp(kind_i64)

        def unsigned_limit_check(limit: int) -> None:
            not_negative = asm.label()
            asm.test_imm(R9, 1)
            asm.jcc(CONDITIONS["e"], not_negative)
            range_fault()
            asm.bind(not_negative)
            ok = asm.label()
            if self._allow_rip_literal() and _rip_literal(limit):
                asm.alu_r64_rip(_ALU_RM["cmp"], R8, self._wide_const(limit))
            else:
                asm.mov_ri(R11, limit)
                asm.alu_rr(_ALU["cmp"], R8, R11)
            asm.jcc(CONDITIONS["be"], ok)
            range_fault()
            asm.bind(ok)
            asm.mov_rr(RAX, R8)
            asm.jmp(done)

        def signed_check(positive: int, negative: int) -> None:
            neg_label, checked = asm.label(), asm.label()
            asm.test_imm(R9, 1)
            asm.jcc(CONDITIONS["ne"], neg_label)
            compared = (self._allow_rip_literal() and _rip_literal(positive)
                        and _rip_literal(negative))
            if compared:
                # N2.63: compare against each arm's .data word in place; the
                # CMP flags survive the JMP to the shared Jcc below.
                asm.alu_r64_rip(_ALU_RM["cmp"], R8,
                                self._wide_const(positive))
                asm.jmp(checked)
                asm.bind(neg_label)
                asm.alu_r64_rip(_ALU_RM["cmp"], R8,
                                self._wide_const(negative))
            else:
                asm.mov_ri(R11, positive)
                asm.jmp(checked)
                asm.bind(neg_label)
                asm.mov_ri(R11, negative)
            asm.bind(checked)
            ok = asm.label()
            if not compared:
                asm.alu_rr(_ALU["cmp"], R8, R11)
            asm.jcc(CONDITIONS["be"], ok)
            range_fault()
            asm.bind(ok)
            asm.mov_rr(RAX, R8)
            positive_done = asm.label()
            asm.test_imm(R9, 1)
            asm.jcc(CONDITIONS["e"], positive_done)
            asm.unary_group3(3, RAX)             # NEG RAX: two's complement
            asm.bind(positive_done)
            asm.jmp(done)

        asm.bind(kind_u64)
        not_negative = asm.label()
        asm.test_imm(R9, 1)
        asm.jcc(CONDITIONS["e"], not_negative)
        range_fault()
        asm.bind(not_negative)
        asm.mov_rr(RAX, R8)
        asm.jmp(done)
        asm.bind(kind_u32)
        unsigned_limit_check(4294967295)
        asm.bind(kind_bool)
        unsigned_limit_check(1)
        asm.bind(kind_i32)
        signed_check(2147483647, 2147483648)
        asm.bind(kind_i64)
        signed_check(9223372036854775807, 9223372036854775808)
        asm.bind(done)
        asm.mov_ri(RDX, 1, bits=32)             # ok = true
        asm.leave()
        asm.ret()
        if self._optimize_operands:
            for helper_name, stub in fail_stubs.items():
                fatal = asm.label()
                asm.bind(stub)
                asm.mov_load(RAX, -24)               # nonfatal
                asm.alu_rr(_ALU["test"], RAX, RAX)
                asm.jcc(CONDITIONS["e"], fatal)
                self._zero_reg_gated(RAX)     # value = 0
                self._zero_reg_gated(RDX)     # ok = false
                asm.leave()
                asm.ret()
                asm.bind(fatal)
                asm.call(self._helper(helper_name))
                asm.ud2()

    # -- Linux <read> helpers --------------------------------------------
    def _emit_read_line(self) -> None:
        """read_line(rdi=buf, rsi=cap, rdx=allow_eof) -> RAX=count, RDX=done.

        The same state machine as htmlk_read_line() in the generated C: LF
        ends a line without being stored, a CR immediately followed by LF is
        stripped, any other CR is a content byte whose next byte is
        reprocessed, and EOF ends the line. EOF before any content byte sets
        done=1/count=0 (allow_eof) or exits 67 with HTMLK_INPUT_ERROR: EOF. A
        content byte beyond cap exits 67 with HTMLK_INPUT_ERROR: OUT_OF_RANGE.

        Frame slots: [rbp-8] buf, [rbp-16] cap, [rbp-24] allow_eof.

        N2.82 (Linux gate): the line scanner keeps the stdin cursor (RSI), its
        end (RDX), the destination buffer (RDI), cap (RCX) and a 256-entry
        byte classifier table (R11) in registers for the whole call instead of
        calling stdin_getc and a store stub per byte. stdin_getc still refills
        the buffer (and reports EOF) once per 64 KiB; the .bss cursor is
        written only on the way into that call and on return. Once the buffered
        bytes left after the current byte strictly exceed the capacity left
        (RDX - RSI > cap - n), no byte or CR lookahead the cap check accepts
        can reach the buffer end, so the fast loop drops the per-byte buffer
        check (8 instructions per content byte). Buffer boundaries, refills and
        tight caps stay on the slow register loop.
        """
        if self._optimize_operands:
            self._emit_read_line_scanner()
            return
        asm = self.asm
        getc = self._helper("stdin_getc")
        loop, have_pending, have_char = asm.label(), asm.label(), asm.label()
        at_cr, at_eof, finish, store = (asm.label(), asm.label(),
                                        asm.label(), asm.label())
        fault_eof, out_of_range = asm.label(), asm.label()
        asm.push(RBP)
        asm.mov_rr(RBP, RSP)
        asm.add_ri32(RSP, -48)
        asm.mov_store(-8, RDI)
        asm.mov_store(-16, RSI)
        asm.mov_store(-24, RDX)
        self._zero_reg_gated(R8)       # n = 0
        self._zero_reg_gated(R10)     # no pending byte
        asm.bind(loop)
        asm.alu_rr(_ALU["test"], R10, R10)
        asm.jcc(CONDITIONS["ne"], have_pending)
        asm.call(getc)
        asm.jmp(have_char)
        asm.bind(have_pending)
        asm.mov_rr(RAX, R9)
        self._zero_reg_gated(R10)
        asm.bind(have_char)
        asm.cmp_ri32(RAX, -1)                  # EOF
        asm.jcc(CONDITIONS["e"], at_eof)
        asm.cmp_ri32(RAX, 10)                  # LF ends the line
        asm.jcc(CONDITIONS["e"], finish)
        asm.cmp_ri32(RAX, 13)                  # CR needs a one-byte lookahead
        asm.jcc(CONDITIONS["e"], at_cr)
        asm.mov_rr(R9, RAX)
        asm.call(store)
        asm.jmp(loop)
        asm.bind(at_cr)
        asm.call(getc)
        asm.cmp_ri32(RAX, 10)
        asm.jcc(CONDITIONS["e"], finish)       # CRLF is stripped
        asm.mov_ri(R9, 13, bits=32)            # lone CR is a content byte
        asm.call(store)
        asm.cmp_ri32(RAX, -1)
        asm.jcc(CONDITIONS["e"], finish)       # content ended at EOF
        asm.mov_rr(R9, RAX)
        asm.mov_ri(R10, 1, bits=32)
        asm.jmp(loop)
        asm.bind(store)
        asm.mov_load(RDX, -16)
        asm.alu_rr(_ALU["cmp"], R8, RDX)
        asm.jcc(CONDITIONS["ae"], out_of_range)
        asm.mov_load(RDX, -8)
        asm.lea_scaled_disp(RDX, RDX, R8, 1, 0)
        asm.mov_byte_reg(RDX, R9)
        asm.inc_rr(R8)
        asm.ret()
        asm.bind(at_eof)
        asm.alu_rr(_ALU["test"], R8, R8)
        asm.jcc(CONDITIONS["ne"], finish)
        asm.mov_load(RAX, -24)                 # allow_eof
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], fault_eof)
        self._zero_reg_gated(RAX)     # count = 0
        asm.mov_ri(RDX, 1, bits=32)            # done = true
        asm.leave()
        asm.ret()
        asm.bind(finish)
        asm.mov_rr(RAX, R8)
        self._zero_reg_gated(RDX)     # done = false
        asm.leave()
        asm.ret()
        asm.bind(fault_eof)
        asm.call(self._helper("fault_input_eof"))
        asm.ud2()
        asm.bind(out_of_range)
        asm.call(self._helper("fault_input_out_of_range"))
        asm.ud2()

    def _emit_read_line_scanner(self) -> None:
        """N2.82: Linux-gate register-cursor read_line with a fast scanner.

        Register roles for the whole call: RSI = stdin cursor, RDX = stdin
        buffer end, RDI = destination buffer, RCX = cap, R11 = the 256-entry
        INPUT_LINE_TABLE (0 content, 1 CR, 2 LF), R8 = n. RAX holds the byte
        being classified and R9/R10 are scratch. stdin_getc clobbers
        RAX/RCX/RDX/RSI/RDI/R11 and preserves R8-R10, so the refill stubs
        reload the live state from the frame slots and the .bss words exactly
        like the N2.71/N2.80 word scanner.

        Fast-path invariant: with RAX the current byte, RSI just past it and
        A = RDX - RSI buffered bytes after it, the gate requires A > cap - n
        (the capacity left). Every byte the cap check accepts stores one byte
        (n += 1, capacity left -= 1) and every byte that does not store ends
        the line (LF, or CR followed by LF), so A > cap - n keeps the next
        fetch and a CR lookahead inside the buffer until the line ends or the
        cap check faults. The gate subtracts and tests CF/ZF (BE), so a huge
        cap or A <= cap - n never enters the fast path and no cap + 2 is ever
        formed.
        """
        asm = self.asm
        getc = self._helper("stdin_getc")
        table = self._data_blob(INPUT_LINE_TABLE)
        finish, out_of_range, fault_eof = (asm.label(), asm.label(),
                                           asm.label())
        fast_classify, fast_loop, fast_not_content, fast_cr = (
            asm.label(), asm.label(), asm.label(), asm.label())
        slow_fetch, slow_refill, slow_classify, slow_content = (
            asm.label(), asm.label(), asm.label(), asm.label())
        slow_cr, slow_cr_refill, slow_cr_have, slow_cr_eof, slow_eof = (
            asm.label(), asm.label(), asm.label(), asm.label(), asm.label())
        asm.enter_frame(48)
        asm.mov_store(-8, RDI)
        asm.mov_store(-16, RSI)
        asm.mov_store(-24, RDX)
        self._zero_reg_gated(R8)       # n = 0
        asm.mov_rr(RCX, RSI)           # cap (argument RSI before the cursor load)
        asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
        asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
        asm.lea_rip_data_linux(R11, table)
        # Entry gate before the first byte is fetched: the fast path needs
        # A = RDX - RSI >= (cap - n) + 2 bytes (the first byte, then A' > r).
        # R9 = A - 1 (CF when A == 0) must be strictly above r = RCX - R8.
        asm.mov_rr(R9, RDX)
        asm.alu_rr(_ALU["sub"], R9, RSI)
        asm.alu_imm(5, R9, 1)
        asm.jcc(CONDITIONS["b"], slow_fetch)
        asm.mov_rr(R10, RCX)
        asm.alu_rr(_ALU["sub"], R10, R8)
        asm.alu_rr(_ALU["sub"], R9, R10)
        asm.jcc(CONDITIONS["be"], slow_fetch)
        asm.movzx_load_base(RAX, RSI)
        asm.inc_rr(RSI)
        # Fast path: RAX is the current byte and A = RDX - RSI > cap - n.
        asm.bind(fast_classify)
        asm.cmp_byte_base_index_imm8(R11, RAX, 0)
        asm.jcc(CONDITIONS["ne"], fast_not_content)
        # Fast content loop: the cap check is the only per-byte check (8
        # instructions per content byte); the terminator byte is classified
        # once at the bottom.
        asm.bind(fast_loop)
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], out_of_range)
        asm.mov_byte_store_base_indexed(RDI, R8, RAX)
        asm.inc_rr(R8)
        asm.movzx_load_base(RAX, RSI)
        asm.inc_rr(RSI)
        asm.cmp_byte_base_index_imm8(R11, RAX, 0)
        asm.jcc(CONDITIONS["e"], fast_loop)
        asm.bind(fast_not_content)
        asm.cmp_byte_base_index_imm8(R11, RAX, 2)
        asm.jcc(CONDITIONS["e"], finish)      # LF ends the line, not stored
        # CR (table 1): the lookahead byte is inside the buffer on the fast
        # path. CRLF ends the line; any other next byte stores the CR first.
        asm.bind(fast_cr)
        asm.movzx_load_base(RAX, RSI)
        asm.inc_rr(RSI)
        asm.cmp_byte_base_index_imm8(R11, RAX, 2)
        asm.jcc(CONDITIONS["e"], finish)      # CRLF is stripped
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], out_of_range)
        asm.mov_ri(R9, 13, bits=32)
        asm.mov_byte_store_base_indexed(RDI, R8, R9)
        asm.inc_rr(R8)
        asm.jmp(fast_classify)                # the lookahead is the next byte
        # Slow path: the N2.71-style register loop that checks the buffer end
        # after every byte and refills through stdin_getc only at a boundary.
        asm.bind(slow_fetch)
        asm.alu_rr(_ALU["cmp"], RSI, RDX)
        asm.jcc(CONDITIONS["ae"], slow_refill)
        asm.movzx_load_base(RAX, RSI)
        asm.inc_rr(RSI)
        asm.jmp(slow_classify)
        asm.bind(slow_refill)
        asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
        asm.call(getc)
        asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
        asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
        asm.mov_load(RDI, -8)
        asm.mov_load(RCX, -16)
        asm.lea_rip_data_linux(R11, table)
        asm.cmp_r32_imm(RAX, -1)
        asm.jcc(CONDITIONS["e"], slow_eof)
        # After a refill the fresh 64 KiB buffer usually covers the rest of
        # the line capacity, so try the fast gate again with this byte.
        asm.mov_rr(R9, RDX)
        asm.alu_rr(_ALU["sub"], R9, RSI)
        asm.mov_rr(R10, RCX)
        asm.alu_rr(_ALU["sub"], R10, R8)
        asm.alu_rr(_ALU["sub"], R9, R10)
        asm.jcc(CONDITIONS["be"], slow_classify)
        asm.jmp(fast_classify)
        asm.bind(slow_classify)              # RAX = current byte (0..255)
        asm.cmp_byte_base_index_imm8(R11, RAX, 0)
        asm.jcc(CONDITIONS["e"], slow_content)
        asm.cmp_byte_base_index_imm8(R11, RAX, 2)
        asm.jcc(CONDITIONS["e"], finish)
        asm.bind(slow_cr)                    # CR needs a one-byte lookahead
        asm.alu_rr(_ALU["cmp"], RSI, RDX)
        asm.jcc(CONDITIONS["ae"], slow_cr_refill)
        asm.movzx_load_base(RAX, RSI)
        asm.inc_rr(RSI)
        asm.jmp(slow_cr_have)
        asm.bind(slow_cr_refill)
        asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
        asm.call(getc)
        asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
        asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
        asm.mov_load(RDI, -8)
        asm.mov_load(RCX, -16)
        asm.lea_rip_data_linux(R11, table)
        asm.cmp_r32_imm(RAX, -1)
        asm.jcc(CONDITIONS["e"], slow_cr_eof)
        asm.bind(slow_cr_have)               # RAX = lookahead byte
        asm.cmp_byte_base_index_imm8(R11, RAX, 2)
        asm.jcc(CONDITIONS["e"], finish)      # CRLF is stripped
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], out_of_range)
        asm.mov_ri(R9, 13, bits=32)           # lone CR is a content byte
        asm.mov_byte_store_base_indexed(RDI, R8, R9)
        asm.inc_rr(R8)
        asm.jmp(slow_classify)                # the lookahead is the next byte
        asm.bind(slow_content)
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], out_of_range)
        asm.mov_byte_store_base_indexed(RDI, R8, RAX)
        asm.inc_rr(R8)
        asm.jmp(slow_fetch)
        asm.bind(slow_cr_eof)                # CR at EOF: store it, then end
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], out_of_range)
        asm.mov_ri(R9, 13, bits=32)
        asm.mov_byte_store_base_indexed(RDI, R8, R9)
        asm.inc_rr(R8)
        asm.jmp(finish)
        asm.bind(slow_eof)
        asm.alu_rr(_ALU["test"], R8, R8)
        asm.jcc(CONDITIONS["ne"], finish)     # content ended at EOF
        asm.mov_load(RAX, -24)                # allow_eof
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], fault_eof)
        self._zero_reg_gated(RAX)     # count = 0
        asm.mov_ri(RDX, 1, bits=32)           # done = true
        asm.leave()
        asm.ret()
        asm.bind(finish)
        asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
        asm.mov_rr(RAX, R8)
        self._zero_reg_gated(RDX)     # done = false
        asm.leave()
        asm.ret()
        asm.bind(fault_eof)
        asm.call(self._helper("fault_input_eof"))
        asm.ud2()
        asm.bind(out_of_range)
        asm.call(self._helper("fault_input_out_of_range"))
        asm.ud2()

    def _emit_read_word(self) -> None:
        """read_word(rdi=buf, rsi=cap, rdx=allow_eof) -> RAX=count, RDX=done.

        Skips ASCII whitespace (space 0x20 and 0x09..0x0D, the same predicate
        as htmlk_input_space / the <input> token reader), then stores
        non-whitespace bytes up to cap or the next whitespace/EOF byte, never
        storing the terminator. EOF while skipping is the EOF sentinel/fault;
        a content byte beyond cap is OUT_OF_RANGE.

        Frame slots: [rbp-8] buf, [rbp-16] cap, [rbp-24] allow_eof.

        N2.71 (Linux gate): the word scanner keeps the stdin cursor (RSI), its
        end (RDX), the buffer (RDI) and cap (RCX) in registers for the whole
        call and classifies each byte with one 256-entry .data table (R11)
        instead of calling stdin_getc per byte. stdin_getc still refills the
        buffer (and reports EOF) once per 64 KiB; the .bss cursor is written
        only on the way into that call and on return.

        N2.80 (Linux gate): once a word starts and the remaining buffered
        bytes strictly exceed cap (RDX - RSI > RCX), no byte the cap check
        accepts can reach the buffer end, so the fast content loop drops the
        per-byte refill check (8 instructions per content byte instead of 10).
        The slow loop below stays exact for the boundary cases (remaining
        bytes <= cap, i.e. near a refill or with a tiny buffer).
        """
        asm = self.asm
        getc = self._helper("stdin_getc")
        skip, eof_skip = asm.label(), asm.label()
        word_loop, finish = asm.label(), asm.label()
        fault_eof, out_of_range = asm.label(), asm.label()
        if self._optimize_operands:
            skip_classify, word_classify = asm.label(), asm.label()
            fast_word_loop = asm.label()
            refill_skip, refill_word = asm.label(), asm.label()
            table = self._data_blob(INPUT_WORD_TABLE)
            asm.enter_frame(48)
            asm.mov_store(-8, RDI)
            asm.mov_store(-16, RSI)
            asm.mov_store(-24, RDX)
            self._zero_reg_gated(R8)       # n = 0
            asm.mov_rr(RCX, RSI)           # cap (argument RSI before the cursor load)
            asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
            asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
            asm.lea_rip_data_linux(R11, table)
            # Skip whitespace: table[byte] == 0 loops, first content byte
            # falls through the N2.80 gate into the content loop with RAX = byte.
            asm.bind(skip)
            asm.alu_rr(_ALU["cmp"], RSI, RDX)
            asm.jcc(CONDITIONS["ae"], refill_skip)
            asm.movzx_load_base(RAX, RSI)
            asm.inc_rr(RSI)
            asm.bind(skip_classify)
            asm.cmp_byte_base_index_imm8(R11, RAX, 0)
            asm.jcc(CONDITIONS["e"], skip)
            # N2.80 gate: A = RDX - RSI is the remaining buffered byte count
            # (non-negative: RSI <= RDX on every path that reaches here,
            # including after a stdin_getc refill). Unsigned A > cap means
            # A - cap leaves CF=0 and ZF=0; a borrow (A < cap) or equality
            # (A == cap) keeps the slow loop. This never forms cap + 1, so
            # cap = 2^64 - 1 also lands in the slow loop.
            asm.mov_rr(R9, RDX)
            asm.alu_rr(_ALU["sub"], R9, RSI)
            asm.alu_rr(_ALU["sub"], R9, RCX)
            asm.jcc(CONDITIONS["be"], word_loop)
            # Fast content loop: A > cap guarantees RSI < RDX for every byte
            # the cap check lets through, so only the cap check remains.
            asm.bind(fast_word_loop)
            asm.alu_rr(_ALU["cmp"], R8, RCX)
            asm.jcc(CONDITIONS["ae"], out_of_range)
            asm.mov_byte_store_base_indexed(RDI, R8, RAX)
            asm.inc_rr(R8)
            asm.movzx_load_base(RAX, RSI)
            asm.inc_rr(RSI)
            asm.cmp_byte_base_index_imm8(R11, RAX, 0)
            asm.jcc(CONDITIONS["ne"], fast_word_loop)
            asm.jmp(finish)
            # Slow path: the exact N2.71 loop, kept for buffer boundaries.
            # Store a content byte (AL), then fetch and classify the next one.
            asm.bind(word_loop)
            asm.alu_rr(_ALU["cmp"], R8, RCX)
            asm.jcc(CONDITIONS["ae"], out_of_range)
            asm.mov_byte_store_base_indexed(RDI, R8, RAX)
            asm.inc_rr(R8)
            asm.alu_rr(_ALU["cmp"], RSI, RDX)
            asm.jcc(CONDITIONS["ae"], refill_word)
            asm.movzx_load_base(RAX, RSI)
            asm.inc_rr(RSI)
            asm.bind(word_classify)
            asm.cmp_byte_base_index_imm8(R11, RAX, 0)
            asm.jcc(CONDITIONS["ne"], word_loop)
            # The whitespace terminator was consumed: done=false, count=n.
            asm.bind(finish)
            asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
            asm.mov_rr(RAX, R8)
            self._zero_reg_gated(RDX)      # done = false
            asm.leave()
            asm.ret()
            # Buffer exhausted: stdin_getc refills the 64 KiB buffer (flushing
            # stdout first) and returns the next byte or -1 at EOF. It clobbers
            # RAX/RCX/RDX/RSI/RDI/R11 but preserves R8-R10, so the live state is
            # reloaded from the frame slots and the .bss words afterwards.
            asm.bind(refill_skip)
            asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
            asm.call(getc)
            asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
            asm.mov_load(RDI, -8)
            asm.mov_load(RCX, -16)
            asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
            asm.lea_rip_data_linux(R11, table)
            asm.cmp_r32_imm(RAX, -1)
            asm.jcc(CONDITIONS["e"], eof_skip)
            asm.jmp(skip_classify)
            asm.bind(refill_word)
            asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
            asm.call(getc)
            asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
            asm.mov_load(RDI, -8)
            asm.mov_load(RCX, -16)
            asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
            asm.lea_rip_data_linux(R11, table)
            asm.cmp_r32_imm(RAX, -1)
            asm.jcc(CONDITIONS["e"], finish)
            asm.jmp(word_classify)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -48)
            asm.mov_store(-8, RDI)
            asm.mov_store(-16, RSI)
            asm.mov_store(-24, RDX)
            self._zero_reg_gated(R8)       # n = 0
            asm.bind(skip)
            asm.call(getc)
            asm.cmp_ri32(RAX, -1)
            asm.jcc(CONDITIONS["e"], eof_skip)
            asm.mov_rr(R9, RAX)
            asm.cmp_ri32(R9, 0x20)
            asm.jcc(CONDITIONS["e"], skip)
            asm.mov_rr(R10, R9)
            asm.alu_imm(5, R10, 0x09)          # SUB R10, 9
            asm.cmp_ri32(R10, 4)
            asm.jcc(CONDITIONS["be"], skip)
            asm.bind(word_loop)
            asm.mov_load(RDX, -16)
            asm.alu_rr(_ALU["cmp"], R8, RDX)
            asm.jcc(CONDITIONS["ae"], out_of_range)
            asm.mov_load(RDX, -8)
            asm.lea_scaled_disp(RDX, RDX, R8, 1, 0)
            asm.mov_byte_reg(RDX, R9)
            asm.inc_rr(R8)
            asm.call(getc)
            asm.cmp_ri32(RAX, -1)
            asm.jcc(CONDITIONS["e"], finish)
            asm.mov_rr(R9, RAX)
            asm.cmp_ri32(R9, 0x20)
            asm.jcc(CONDITIONS["e"], finish)
            asm.mov_rr(R10, R9)
            asm.alu_imm(5, R10, 0x09)
            asm.cmp_ri32(R10, 4)
            asm.jcc(CONDITIONS["be"], finish)
            asm.jmp(word_loop)
        asm.bind(eof_skip)
        asm.mov_load(RAX, -24)                 # allow_eof
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], fault_eof)
        self._zero_reg_gated(RAX)     # count = 0
        asm.mov_ri(RDX, 1, bits=32)            # done = true
        asm.leave()
        asm.ret()
        if not self._optimize_operands:
            asm.bind(finish)
            asm.mov_rr(RAX, R8)
            self._zero_reg_gated(RDX)     # done = false
            asm.leave()
            asm.ret()
        asm.bind(fault_eof)
        asm.call(self._helper("fault_input_eof"))
        asm.ud2()
        asm.bind(out_of_range)
        asm.call(self._helper("fault_input_out_of_range"))
        asm.ud2()

    def _emit_read_arg(self) -> None:
        """read_arg(rdi=argv index, rsi=buf, rdx=cap) -> RAX=length.

        The same contract as htmlk_read_arg() in the generated C: flush
        buffered stdout first, then exit 67 with HTMLK_INPUT_ERROR:
        MISSING_ARG when index >= argc, or OUT_OF_RANGE when strlen(argv[index])
        exceeds cap. On success the raw bytes of argv[index] (without the
        terminating NUL) are copied into buf and their count returned in RAX,
        so an empty argument succeeds with count 0 and leaves buf untouched.

        Frame slots: [rbp-8] index, [rbp-16] buf, [rbp-24] cap, [rbp-32] argv[k].
        R8 = length, R9 = source pointer.
        """
        asm = self.asm
        present, scan, scanned, out_of_range = (asm.label(), asm.label(),
                                                asm.label(), asm.label())
        if self._optimize_operands:
            asm.enter_frame(48)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -48)
        asm.mov_store(-8, RDI)
        asm.mov_store(-16, RSI)
        asm.mov_store(-24, RDX)
        asm.call(self._helper("flush_stdout"))
        asm.mov_load(RDI, -8)
        asm.mov_load_base(RAX, R15, 0)       # argc at initial [rsp]
        asm.alu_rr(_ALU["cmp"], RAX, RDI)
        asm.jcc(CONDITIONS["a"], present)    # argc > k (unsigned)
        asm.call(self._helper("fault_input_missing_arg"))
        asm.ud2()
        asm.bind(present)
        asm.mov_rr(RSI, R15)
        asm.add_ri32(RSI, 8)                 # &argv[0]
        asm.mov_ri(RCX, 8)
        asm.imul_rr(RCX, RDI)                # 8 * k
        asm.alu_rr(_ALU["add"], RSI, RCX)
        asm.mov_load_base(RSI, RSI, 0)       # argv[k]
        asm.mov_store(-32, RSI)
        self._zero_reg_gated(R8)      # length = 0
        asm.mov_rr(R9, RSI)                  # p = argv[k]
        asm.bind(scan)
        asm.movzx_load_base(RAX, R9)
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], scanned)
        asm.inc_rr(R8)
        asm.inc_rr(R9)
        asm.jmp(scan)
        asm.bind(scanned)
        asm.mov_load(RDX, -24)
        asm.alu_rr(_ALU["cmp"], R8, RDX)
        asm.jcc(CONDITIONS["a"], out_of_range)  # length > cap (unsigned)
        asm.mov_load(RDI, -16)               # destination buffer
        asm.mov_load(RSI, -32)               # source argv[k]
        asm.mov_rr(RCX, R8)
        asm.rep_movsb()
        asm.mov_rr(RAX, R8)
        asm.leave()
        asm.ret()
        asm.bind(out_of_range)
        asm.call(self._helper("fault_input_out_of_range"))
        asm.ud2()

    def _emit_read_bytes(self) -> None:
        """read_bytes(rdi=buf, rsi=cap, rdx=want, rcx=allow_eof)
        -> RAX=count, RDX=done.

        The same contract as htmlk_read_bytes() in the generated C: flush
        buffered stdout, reject want > cap (unsigned) with OUT_OF_RANGE exit 67
        before consuming stdin, read nothing for want == 0 (done=false), then
        copy up to want raw stdin bytes unchanged (0x00, LF, CR, 0x80..0xFF
        included). EOF before any byte is done=true (allow_eof) or the exit-67
        EOF failure; a partial read returns count<want with done=false.

        Frame slots: [rbp-8] buf, [rbp-16] cap, [rbp-24] want, [rbp-32] allow_eof.

        N2.84 (Linux gate): the helper copies whole runs of the 64 KiB stdin
        buffer with REP MOVSB instead of calling stdin_getc per byte. R8 is the
        destination cursor (buf + n), R9 the destination end (buf + want), RSI
        the stdin cursor and RDX the stdin buffer end; RCX and R10 are the
        per-chunk scratch (need / available). stdin_getc clobbers RAX/RCX/RDX/
        RSI/RDI/R11 and preserves R8-R10, so the two destination registers
        survive a refill and the cursor pair is reloaded from the .bss words.
        The copy loop takes min(buffered, still wanted) bytes per REP MOVSB and
        rewinds the byte stdin_getc consumed on a refill, so every byte is
        copied exactly once and EOF is observed only when the buffer is empty
        with bytes still wanted. The ungated path below is the original
        per-byte stdin_getc loop, kept for a disabled Linux gate.
        """
        asm = self.asm
        getc = self._helper("stdin_getc")
        finish, zero = asm.label(), asm.label()
        fault_eof, out_of_range = asm.label(), asm.label()
        if self._optimize_operands:
            loop_top, refill, at_eof = (asm.label(), asm.label(),
                                        asm.label())
            asm.enter_frame(48)
            asm.mov_store(-8, RDI)
            asm.mov_store(-16, RSI)
            asm.mov_store(-24, RDX)
            asm.mov_store(-32, RCX)
            asm.call(self._helper("flush_stdout"))
            asm.mov_load(RAX, -24)                 # want
            asm.mov_load(R9, -16)                  # cap
            asm.alu_rr(_ALU["cmp"], RAX, R9)
            asm.jcc(CONDITIONS["a"], out_of_range)
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["e"], zero)
            # R8 = destination cursor (buf), R9 = destination end (buf + want).
            asm.mov_load(R8, -8)
            asm.mov_rr(R9, R8)
            asm.alu_rr(_ALU["add"], R9, RAX)
            asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
            asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
            asm.bind(loop_top)
            asm.mov_rr(RCX, R9)
            asm.alu_rr(_ALU["sub"], RCX, R8)       # still wanted
            asm.jcc(CONDITIONS["be"], finish)      # want satisfied
            asm.mov_rr(R10, RDX)
            asm.alu_rr(_ALU["sub"], R10, RSI)      # buffered bytes
            asm.jcc(CONDITIONS["be"], refill)      # buffer empty
            asm.alu_rr(_ALU["cmp"], R10, RCX)      # buffered < wanted?
            asm.cmov_rr(CONDITIONS["b"], RCX, R10)  # take the smaller run
            asm.mov_rr(RDI, R8)
            asm.rep_movsb()                        # advances RSI and RDI by RCX
            asm.mov_rr(R8, RDI)
            asm.jmp(loop_top)
            # Buffer exhausted: stdin_getc flushes stdout, refills the 64 KiB
            # buffer (or returns -1 at EOF, leaving PTR == END) and consumes
            # its first byte. Rewind PTR by one so the whole refill is copied.
            asm.bind(refill)
            asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
            asm.call(getc)
            asm.cmp_r32_imm(RAX, -1)
            asm.jcc(CONDITIONS["e"], at_eof)
            asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
            asm.dec_rr(RSI)
            asm.mov_load_rip_bss(RDX, BSS_STDIN_END)
            asm.jmp(loop_top)
            asm.bind(at_eof)
            # stdin_getc clobbers RSI on its EOF path; the cursor word already
            # holds the true position (stored just before the call).
            asm.mov_load_rip_bss(RSI, BSS_STDIN_PTR)
            # No byte read (dest cursor == buf): allow_eof -> (0, true), else
            # the exit-67 EOF fault; otherwise a partial read returns count.
            asm.mov_load(RCX, -8)
            asm.alu_rr(_ALU["cmp"], R8, RCX)
            asm.jcc(CONDITIONS["ne"], finish)
            asm.mov_load(RAX, -32)                 # allow_eof
            asm.alu_rr(_ALU["test"], RAX, RAX)
            asm.jcc(CONDITIONS["e"], fault_eof)
            self._zero_reg_gated(RAX)      # count = 0
            asm.mov_ri(RDX, 1, bits=32)            # done = true
            asm.leave()
            asm.ret()
            asm.bind(zero)
            self._zero_reg_gated(RAX)      # count = 0
            self._zero_reg_gated(RDX)      # done = false
            asm.leave()
            asm.ret()
            asm.bind(finish)
            asm.mov_store_rip_bss(RSI, BSS_STDIN_PTR)
            asm.mov_rr(RAX, R8)
            asm.mov_load(RCX, -8)                  # buf
            asm.alu_rr(_ALU["sub"], RAX, RCX)      # count = dest - buf
            self._zero_reg_gated(RDX)      # done = false
            asm.leave()
            asm.ret()
            asm.bind(fault_eof)
            asm.call(self._helper("fault_input_eof"))
            asm.ud2()
            asm.bind(out_of_range)
            asm.call(self._helper("fault_input_out_of_range"))
            asm.ud2()
            return
        loop, at_eof = asm.label(), asm.label()
        asm.enter_frame(48)
        asm.mov_store(-8, RDI)
        asm.mov_store(-16, RSI)
        asm.mov_store(-24, RDX)
        asm.mov_store(-32, RCX)
        asm.call(self._helper("flush_stdout"))
        asm.mov_load(RAX, -24)                 # want
        asm.mov_load(R9, -16)                  # cap
        asm.alu_rr(_ALU["cmp"], RAX, R9)
        asm.jcc(CONDITIONS["a"], out_of_range)
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], zero)
        self._zero_reg_gated(R8)       # n = 0
        asm.bind(loop)
        asm.call(getc)
        asm.cmp_ri32(RAX, -1)
        asm.jcc(CONDITIONS["e"], at_eof)
        asm.mov_load(RDX, -8)
        asm.lea_scaled_disp(RDX, RDX, R8, 1, 0)
        asm.mov_byte_reg(RDX, RAX)
        asm.inc_rr(R8)
        asm.mov_load(RAX, -24)
        asm.alu_rr(_ALU["cmp"], R8, RAX)
        asm.jcc(CONDITIONS["b"], loop)
        asm.jmp(finish)
        asm.bind(at_eof)
        asm.alu_rr(_ALU["test"], R8, R8)
        asm.jcc(CONDITIONS["ne"], finish)
        asm.mov_load(RAX, -32)                 # allow_eof
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], fault_eof)
        self._zero_reg_gated(RAX)      # count = 0
        asm.mov_ri(RDX, 1, bits=32)            # done = true
        asm.leave()
        asm.ret()
        asm.bind(zero)
        self._zero_reg_gated(RAX)      # count = 0
        self._zero_reg_gated(RDX)      # done = false
        asm.leave()
        asm.ret()
        asm.bind(finish)
        asm.mov_rr(RAX, R8)
        self._zero_reg_gated(RDX)      # done = false
        asm.leave()
        asm.ret()
        asm.bind(fault_eof)
        asm.call(self._helper("fault_input_eof"))
        asm.ud2()
        asm.bind(out_of_range)
        asm.call(self._helper("fault_input_out_of_range"))
        asm.ud2()

    def _emit_read_line_trunc(self) -> None:
        """read_line_trunc(rdi=buf, rsi=cap, rdx=allow_eof)
        -> RAX=count, RDX=done, RCX=truncated.

        The same state machine as htmlk_read_line_trunc() in the generated C:
        LF ends a line, CR immediately before LF is stripped, any other CR is
        content (with a one-byte lookahead), and EOF ends the line. A content
        byte when n == cap fills the buffer to cap, sets truncated=1 and
        discards the rest of the line through its LF/CRLF/EOF so the next read
        starts at the next line. A line of exactly cap bytes followed by
        LF/CRLF/EOF keeps truncated=0. EOF before any byte sets done=1 with
        allow_eof or exits 67 with HTMLK_INPUT_ERROR: EOF.

        Frame slots: [rbp-8] buf, [rbp-16] cap, [rbp-24] allow_eof,
        [rbp-32] cut. R8 = n, R9 = pending byte, R10 = pending flag (all three
        preserved by stdin_getc; RAX/RCX/RDX/RSI/RDI/R11 are reloaded).
        """
        asm = self.asm
        getc = self._helper("stdin_getc")
        loop, have_pending, have_char = asm.label(), asm.label(), asm.label()
        at_cr, at_eof, finish = asm.label(), asm.label(), asm.label()
        cr_continue, cr_mark_cut, mark_cut, fault_eof = (
            asm.label(), asm.label(), asm.label(), asm.label())
        asm.enter_frame(48)
        asm.mov_store(-8, RDI)
        asm.mov_store(-16, RSI)
        asm.mov_store(-24, RDX)
        self._zero_reg_gated(RAX)
        asm.mov_store(-32, RAX)                # cut = 0
        asm.call(self._helper("flush_stdout"))
        self._zero_reg_gated(R8)       # n = 0
        self._zero_reg_gated(R10)      # no pending byte
        asm.bind(loop)
        asm.alu_rr(_ALU["test"], R10, R10)
        asm.jcc(CONDITIONS["ne"], have_pending)
        asm.call(getc)
        asm.jmp(have_char)
        asm.bind(have_pending)
        asm.mov_rr(RAX, R9)
        self._zero_reg_gated(R10)
        asm.bind(have_char)
        asm.cmp_ri32(RAX, -1)                  # EOF
        asm.jcc(CONDITIONS["e"], at_eof)
        asm.cmp_ri32(RAX, 10)                  # LF ends the line
        asm.jcc(CONDITIONS["e"], finish)
        asm.cmp_ri32(RAX, 13)                  # CR needs a one-byte lookahead
        asm.jcc(CONDITIONS["e"], at_cr)
        asm.mov_load(RDX, -32)                 # cut?
        asm.alu_rr(_ALU["test"], RDX, RDX)
        asm.jcc(CONDITIONS["ne"], loop)        # discard the rest of the line
        asm.mov_load(RCX, -16)                 # cap
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], mark_cut)
        asm.mov_load(RDX, -8)
        asm.lea_scaled_disp(RDX, RDX, R8, 1, 0)
        asm.mov_byte_reg(RDX, RAX)
        asm.inc_rr(R8)
        asm.jmp(loop)
        asm.bind(mark_cut)
        asm.mov_ri(RDX, 1, bits=32)
        asm.mov_store(-32, RDX)                # cut = 1
        asm.jmp(loop)
        asm.bind(at_cr)
        asm.call(getc)
        asm.cmp_ri32(RAX, 10)
        asm.jcc(CONDITIONS["e"], finish)       # CRLF is stripped
        asm.mov_load(RDX, -32)                 # cut?
        asm.alu_rr(_ALU["test"], RDX, RDX)
        asm.jcc(CONDITIONS["ne"], cr_continue)  # discard CR and lookahead
        asm.mov_load(RCX, -16)                 # cap
        asm.alu_rr(_ALU["cmp"], R8, RCX)
        asm.jcc(CONDITIONS["ae"], cr_mark_cut)
        asm.mov_load(RDX, -8)
        asm.lea_scaled_disp(RDX, RDX, R8, 1, 0)
        asm.mov_ri(R9, 13, bits=32)
        asm.mov_byte_reg(RDX, R9)
        asm.inc_rr(R8)
        asm.jmp(cr_continue)
        asm.bind(cr_mark_cut)
        asm.mov_ri(RDX, 1, bits=32)
        asm.mov_store(-32, RDX)                # cut = 1
        asm.bind(cr_continue)
        asm.cmp_ri32(RAX, -1)
        asm.jcc(CONDITIONS["e"], finish)
        asm.mov_rr(R9, RAX)
        asm.mov_ri(R10, 1, bits=32)
        asm.jmp(loop)
        asm.bind(at_eof)
        asm.alu_rr(_ALU["test"], R8, R8)
        asm.jcc(CONDITIONS["ne"], finish)
        asm.mov_load(RAX, -24)                 # allow_eof
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["e"], fault_eof)
        self._zero_reg_gated(RAX)      # count = 0
        asm.mov_ri(RDX, 1, bits=32)            # done = true
        self._zero_reg_gated(RCX)      # truncated = false
        asm.leave()
        asm.ret()
        asm.bind(finish)
        asm.mov_rr(RAX, R8)
        self._zero_reg_gated(RDX)      # done = false
        asm.mov_load(RCX, -32)                 # truncated = cut
        asm.leave()
        asm.ret()
        asm.bind(fault_eof)
        asm.call(self._helper("fault_input_eof"))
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

    # -- ring-0 helpers (the `kernel` target) -----------------------------
    def _emit_out_byte(self) -> None:
        """out_byte(al): QEMU debugcon 0xe9 first, then COM1 0x3f8.

        This is the generated C kernel's ``outb(v)`` exactly: the same two
        writes in the same order, so a boot's serial trace is identical.
        """
        asm = self.asm
        asm.out_imm8_al(KERNEL_DEBUG_PORT)
        asm.mov_dx_imm32(KERNEL_COM1_PORT)
        asm.out_dx_al()
        asm.ret()

    def _emit_kernel_print_u64_raw(self) -> None:
        """print_u64_raw(rdi=value): decimal digits only, through out_byte."""
        asm = self.asm
        digits = asm.label()
        emit = asm.label()
        if self._optimize_operands:
            asm.enter_frame(32)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -32)
        asm.lea(RSI, 0)              # one past the highest digit slot [rbp-1]
        asm.mov_rr(R8, RSI)          # end position
        asm.mov_rr(RAX, RDI)
        asm.mov_ri(RCX, 10, bits=32)
        asm.bind(digits)
        asm.mov_ri(RDX, 0, bits=32)
        asm.unary_group3(6, RCX)     # div rcx -> rax quotient, rdx digit
        asm.code += b"\x80\xC2\x30"  # ADD DL, '0'
        asm.dec_rr(RSI)
        asm.mov_byte_reg(RSI, RDX)   # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        asm.mov_rr(R9, R8)
        asm.alu_rr(_ALU["sub"], R9, RSI)
        asm.bind(emit)
        asm.mov_byte_load(RAX, RSI)
        asm.inc_rr(RSI)
        asm.call(self._helper("out_byte"))
        asm.dec_rr(R9)
        asm.jcc(CONDITIONS["ne"], emit)
        asm.leave()
        asm.ret()

    def _emit_kernel_print_u64(self) -> None:
        """print_u64(rdi=value): decimal digits then a newline, through out_byte.

        Same algorithm as the C helper (divide by ten, right-to-left buffer,
        one newline), so the observable byte stream matches for every value
        including UINT64_MAX.
        """
        asm = self.asm
        digits = asm.label()
        emit = asm.label()
        if self._optimize_operands:
            asm.enter_frame(32)
        else:
            asm.push(RBP)
            asm.mov_rr(RBP, RSP)
            asm.add_ri32(RSP, -32)
        asm.lea(RSI, -1)             # last buffer byte
        asm.mov_byte_imm(-1, 10)     # newline at [rbp-1]
        asm.mov_rr(R8, RSI)          # newline position
        asm.mov_rr(RAX, RDI)
        asm.mov_ri(RCX, 10, bits=32)
        asm.bind(digits)
        asm.mov_ri(RDX, 0, bits=32)
        asm.unary_group3(6, RCX)     # div rcx -> rax quotient, rdx digit
        asm.code += b"\x80\xC2\x30"  # ADD DL, '0'
        asm.dec_rr(RSI)
        asm.mov_byte_reg(RSI, RDX)   # MOV [RSI], DL
        asm.alu_rr(_ALU["test"], RAX, RAX)
        asm.jcc(CONDITIONS["ne"], digits)
        asm.mov_rr(R9, R8)
        asm.alu_rr(_ALU["sub"], R9, RSI)
        asm.inc_rr(R9)               # byte count including the newline
        asm.bind(emit)
        asm.mov_byte_load(RAX, RSI)
        asm.inc_rr(RSI)
        asm.call(self._helper("out_byte"))
        asm.dec_rr(R9)
        asm.jcc(CONDITIONS["ne"], emit)
        asm.leave()
        asm.ret()

    def _emit_kernel_print_i64_raw(self) -> None:
        """print_i64_raw(rdi=sign-extended value): optional '-' then digits."""
        asm = self.asm
        asm.alu_rr(_ALU["test"], RDI, RDI)
        asm.jcc(CONDITIONS["ns"], self._helper("print_u64_raw"))
        asm.mov_al_imm8(0x2D)        # '-'
        asm.call(self._helper("out_byte"))
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        asm.jmp(self._helper("print_u64_raw"))

    def _emit_kernel_print_i64(self) -> None:
        """print_i64(rdi=sign-extended value): optional '-' then print_u64."""
        asm = self.asm
        asm.alu_rr(_ALU["test"], RDI, RDI)
        asm.jcc(CONDITIONS["ns"], self._helper("print_u64"))
        asm.mov_al_imm8(0x2D)        # '-'
        asm.call(self._helper("out_byte"))
        asm.unary_group3(3, RDI)     # magnitude; INT64_MIN stays representable
        asm.jmp(self._helper("print_u64"))

    def _emit_kernel_fault_divide_by_zero(self) -> None:
        """The C kernel's htmlk_divide_by_zero(): marker, test exit 0x11, park."""
        self._emit_kernel_text(DIVIDE_BY_ZERO_MESSAGE)
        self._emit_kernel_halt(KERNEL_QEMU_DIVIDE_FAULT)

    def _emit_kernel_fault_array_bounds(self) -> None:
        """The C kernel's htmlk_array_bounds_fault(): marker, test exit 0x12."""
        self._emit_kernel_text(ARRAY_BOUNDS_MESSAGE)
        self._emit_kernel_halt(KERNEL_QEMU_ARRAY_BOUNDS_FAULT)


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


@deep_recursion
def build(program: ProgramIR) -> NativeImage:
    """Lower one typed program into a native Linux x86-64 executable image."""
    if program.target is not Target.LINUX:
        raise NativeBackendError(
            f"native backend: the Linux ELF packager emits only the 'linux' target; "
            f"{program.target.value!r} needs build_hkex() for Ring3 HKEX (N3) "
            f"or build_kernel_object() for the kernel object (N4)")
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
    total = data_offset + len(data)
    bss_offset = _align(total, 0x1000)
    asm.patch(ELF_BASE, addresses, bss_offset=bss_offset, text_offset=text_offset)
    code = bytes(asm.code)

    ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\x00" * 8
    header = struct.pack(
        "<16sHHIQQQIHHHHHH", ident, 2, 62, 1, ELF_BASE + text_offset,
        ELF_HEADER_SIZE, 0, 0, ELF_HEADER_SIZE, PROGRAM_HEADER_SIZE,
        PROGRAM_HEADER_COUNT, 0, 0, 0)
    load = struct.pack("<IIQQQQQQ", 1, 5, 0, ELF_BASE, ELF_BASE, total, total, 0x1000)
    note = struct.pack("<IIQQQQQQ", 4, 4, attestation_offset,
                       ELF_BASE + attestation_offset, ELF_BASE + attestation_offset,
                       len(attestation), len(attestation), NOTE_ALIGN)
    # RW .bss PT_LOAD: zero file size, bss_size bytes at the next page after the
    # file's RX mapping (I/O buffers plus static array storage).
    bss_size = generator.bss_size
    bss_load = struct.pack("<IIQQQQQQ", 1, 6, bss_offset,
                           ELF_BASE + bss_offset, ELF_BASE + bss_offset,
                           0, bss_size, 0x1000)
    image = bytearray(total)
    image[0:len(header)] = header
    image[ELF_HEADER_SIZE:ELF_HEADER_SIZE + len(load)] = load
    image[ELF_HEADER_SIZE + len(load):header_size - len(bss_load)] = note
    image[header_size - len(bss_load):header_size] = bss_load
    image[attestation_offset:attestation_offset + len(attestation)] = attestation
    image[text_offset:text_offset + len(code)] = code
    image[data_offset:data_offset + len(data)] = data
    return NativeImage(elf=bytes(image), entry=ELF_BASE + text_offset,
                       text_offset=text_offset, text=code, data=data,
                       attestation_offset=attestation_offset,
                       source_sha256=program.source_sha256)


@deep_recursion
def compile_program(program: ProgramIR) -> NativeImage:
    """Build a native image for an already typed program (idempotent, pure)."""
    return build(program)


@deep_recursion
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


@deep_recursion
def build_hkex(program: ProgramIR) -> HkexImage:
    """Lower one typed Ring3 program into a position-independent HKEX image.

    Everything the kernel later validates is enforced here first: one 4 KiB
    read-only code page (code plus literal data), one 4 KiB writable stack,
    96-byte printable text reports (already bounded by the typed IR for the
    ``user`` target) and an exit status in 0..255. Reports stream: the kernel's
    mandatory x2APIC CPU-time limit, not a count, bounds a Ring3 run.
    """
    if program.target is not Target.RING3:
        raise NativeBackendError(
            f"native backend: the Ring3 HKEX packager emits only the 'user' target; "
            f"{program.target.value!r} needs the Linux ELF (build) or the kernel "
            f"object (build_kernel_object)")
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
            f"plus {RING3_STACK_RESERVE} bytes reserved for calls and expressions, "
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


@deep_recursion
def compile_user_program(program: ProgramIR) -> HkexImage:
    """Package an already typed Ring3 program (idempotent, pure)."""
    return build_hkex(program)


@deep_recursion
def compile_user_source(source: str) -> HkexImage:
    """Type-check a Ring3 ``user`` source with the canonical front end, then encode it."""
    return build_hkex(lower(source, target=Target.RING3.value))


# --------------------------------------------------------------------------
# Relocatable kernel object (N4)
# --------------------------------------------------------------------------
#
# The object is a normal ELF64 ``ET_REL`` file: the system linker (already used
# by ``scripts/build_boot.py`` for the unrelated ``boot/`` runtime) places
# ``.text`` at the Limine higher-half address, folds ``.rodata`` into the
# kernel's read-only segment, and resolves the RIP-relative relocations below.
# Nothing about the HTMLK program is produced by a C compiler or an assembler.

@dataclass(frozen=True)
class KernelRelocation:
    """One entry of ``.rela.text``, in the terms the linker reads."""

    offset: int          # byte offset inside .text of the disp32 field
    symbol: str          # the .rodata blob symbol it targets
    addend: int = -4     # RIP-relative: next IP is the field end
    kind: str = "R_X86_64_PC32"


@dataclass(frozen=True)
class KernelSymbol:
    """One ``.symtab`` entry, in the terms ``readelf -s`` prints."""

    name: str
    kind: str            # FUNC / OBJECT / SECTION / NOTYPE
    binding: str         # LOCAL / GLOBAL
    section: str         # .text / .rodata / UNDEF
    value: int
    size: int


@dataclass(frozen=True)
class KernelObjectImage:
    """One complete relocatable ELF64 object defining ``kernel_main``."""

    obj: bytes
    text: bytes
    rodata: bytes
    relocations: tuple[KernelRelocation, ...]
    symbols: tuple[KernelSymbol, ...]
    attestation: bytes
    attestation_offset: int
    entry_size: int
    source_sha256: str
    backend: str = KERNEL_BACKEND_ID
    target: str = "kernel"
    test_exit: bool = True

    def __len__(self) -> int:
        return len(self.obj)

    @property
    def entry_symbol(self) -> str:
        return KERNEL_SYMBOL

    def write(self, path: Path, *, executable: bool = False) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.obj)
        if executable:  # pragma: no cover - an object is not a runnable file
            path.chmod(0o755)
        return path


def _kernel_attestation(program: ProgramIR) -> bytes:
    """A one-line provenance record kept in ``.rodata``.

    Unlike the N2 ``PT_NOTE`` this is plain data, so the link and the ISO keep
    it: ``strings`` on the booted ``kernel.elf`` shows the exact source digest
    and backend that produced the object.
    """
    return (f"htmlk-native backend={KERNEL_BACKEND_ID} target=kernel "
            f"source-sha256={program.source_sha256}\n").encode("ascii")


def _strtab(names: list[str]) -> tuple[bytes, list[int]]:
    """Build a string table plus each name's offset, in the order given."""
    table = bytearray(b"\x00")
    offsets = []
    for name in names:
        offsets.append(len(table))
        table += name.encode("ascii") + b"\x00"
    return bytes(table), offsets


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def _encode_kernel_object(*, text: bytes, rodata: bytes, entry_size: int,
                          relocations: list[KernelRelocation],
                          blob_symbols: list[tuple[str, int, int]]) -> bytes:
    """Write the whole ELF64 ``ET_REL`` file, section by section."""
    section_names = [".text", ".rela.text", ".rodata", ".note.GNU-stack",
                     ".symtab", ".strtab", ".shstrtab"]
    shstrtab, shstr_offsets = _strtab(section_names)
    TEXT, RELA, RODATA, NOTE, SYMTAB, STRTAB, SHSTRTAB = range(1, 8)

    # Symbols: all locals first (sh_info of .symtab is the first global index).
    symbol_names = ["", ""] + [name for name, _offset, _size in blob_symbols] + [KERNEL_SYMBOL]
    strtab, name_offsets = _strtab(symbol_names[2:])   # offset 0 is the empty name
    local_count = 3 + len(blob_symbols)   # NULL + two section symbols + blobs
    symbols: list[tuple[str, int, int, int, int, int]] = [
        ("", 0, 0, 0, 0, 0),                                  # STN_UNDEF
        ("", (STB_LOCAL << 4) | STT_SECTION, 0, TEXT, 0, 0),
        ("", (STB_LOCAL << 4) | STT_SECTION, 0, RODATA, 0, 0),
    ]
    for name, offset, size in blob_symbols:
        symbols.append((name, (STB_LOCAL << 4) | STT_OBJECT, 0, RODATA,
                        offset, size))
    symbols.append((KERNEL_SYMBOL, (STB_GLOBAL << 4) | STT_FUNC, 0, TEXT,
                    0, entry_size))
    blob_index = {name: 3 + i for i, (name, _o, _s) in enumerate(blob_symbols)}

    def symbol_bytes() -> bytes:
        out = bytearray()
        for index, (name, info, other, shndx, value, size) in enumerate(symbols):
            # STN_UNDEF and the two section symbols keep the empty name; every
            # later symbol takes its own offset from .strtab.
            st_name = 0 if index < 3 else name_offsets[index - 3]
            out += struct.pack("<IBBHQQ", st_name, info, other, shndx, value, size)
        return bytes(out)

    rela = bytearray()
    for relocation in relocations:
        info = (blob_index[relocation.symbol] << 32) | R_X86_64_PC32
        rela += struct.pack("<QQq", relocation.offset, info, relocation.addend)

    cursor = ELF_HEADER_SIZE
    text_offset = cursor
    cursor += len(text)
    cursor = _align(cursor, 8)
    rodata_offset = cursor
    cursor += len(rodata)
    cursor = _align(cursor, 8)
    rela_offset = cursor
    cursor += len(rela)
    cursor = _align(cursor, 8)
    symtab_offset = cursor
    cursor += len(symbols) * SYMBOL_SIZE
    cursor = _align(cursor, 8)
    strtab_offset = cursor
    cursor += len(strtab)
    shstrtab_offset = cursor
    cursor += len(shstrtab)
    cursor = _align(cursor, 8)
    shoff = cursor
    total = shoff + SECTION_HEADER_SIZE * 8

    image = bytearray(total)
    image[0:ELF_HEADER_SIZE] = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\x00" * 8,
        ET_REL, EM_X86_64, 1, 0, 0, shoff, 0, ELF_HEADER_SIZE, 0, 0,
        SECTION_HEADER_SIZE, 8, SHSTRTAB)
    image[text_offset:text_offset + len(text)] = text
    image[rodata_offset:rodata_offset + len(rodata)] = rodata
    image[rela_offset:rela_offset + len(rela)] = bytes(rela)
    image[symtab_offset:symtab_offset + len(symbols) * SYMBOL_SIZE] = symbol_bytes()
    image[strtab_offset:strtab_offset + len(strtab)] = strtab
    image[shstrtab_offset:shstrtab_offset + len(shstrtab)] = shstrtab

    headers = [
        (0, 0, 0, 0, 0, 0, 0, 0, 0),                             # SHN_UNDEF
        (shstr_offsets[0], SHT_PROGBITS, SHF_ALLOC | SHF_EXECINSTR, text_offset,
         len(text), 0, 0, 16, 0),
        (shstr_offsets[1], SHT_RELA, 0, rela_offset, len(rela), SYMTAB, TEXT, 8,
         RELA_SIZE),
        (shstr_offsets[2], SHT_PROGBITS, SHF_ALLOC, rodata_offset, len(rodata),
         0, 0, 8, 0),
        (shstr_offsets[3], SHT_PROGBITS, 0, 0, 0, 0, 0, 1, 0),    # .note.GNU-stack
        (shstr_offsets[4], SHT_SYMTAB, 0, symtab_offset,
         len(symbols) * SYMBOL_SIZE, STRTAB, local_count, 8, SYMBOL_SIZE),
        (shstr_offsets[5], SHT_STRTAB, 0, strtab_offset, len(strtab), 0, 0, 1, 0),
        (shstr_offsets[6], SHT_STRTAB, 0, shstrtab_offset, len(shstrtab), 0, 0, 1, 0),
    ]
    for index, header in enumerate(headers):
        name, kind, flags, offset, size, link, info, alignment, entsize = header
        image[shoff + index * SECTION_HEADER_SIZE:
              shoff + (index + 1) * SECTION_HEADER_SIZE] = struct.pack(
            "<IIQQQQIIQQ", name, kind, flags, 0, offset, size, link, info,
            alignment, entsize)
    return bytes(image)


@deep_recursion
def build_kernel_object(program: ProgramIR, *, test_exit: bool = True) -> KernelObjectImage:
    """Lower one typed kernel program into a relocatable ELF64 object.

    ``test_exit`` mirrors the C path's ``-DHTMLK_QEMU_TEST_EXIT``: when true the
    object writes QEMU's isa-debug-exit port (0x10 on success, 0x11/0x12 on the
    language's two faults) so a boot has a deterministic status; when false it
    masks interrupts and parks, exactly like a production C kernel.
    """
    if program.target is not Target.KERNEL:
        raise NativeBackendError(
            f"native backend: the kernel object packager emits only the 'kernel' "
            f"target; {program.target.value!r} needs build() for the Linux ELF "
            f"or build_hkex() for Ring3 HKEX")
    generator = _CodeGen(program, kernel=True, test_exit=test_exit)
    generator.run()
    asm = generator.asm

    attestation = _kernel_attestation(program)
    blobs = list(generator._data) + [attestation]
    rodata = bytearray()
    blob_symbols: list[tuple[str, int, int]] = []
    offsets: list[int] = []
    for index, blob in enumerate(blobs):
        offsets.append(len(rodata))
        blob_symbols.append((f"htmlk_ro_{index:03d}", len(rodata), len(blob)))
        rodata += blob
    attestation_offset = offsets[-1]

    asm.patch(0, [])
    relocations = [KernelRelocation(offset=fixup.offset,
                                    symbol=blob_symbols[fixup.blob][0],
                                    addend=fixup.addend)
                   for fixup in sorted(asm.relocations, key=lambda item: item.offset)]
    text = bytes(asm.code)
    obj = _encode_kernel_object(text=text, rodata=bytes(rodata),
                                entry_size=generator.entry_size,
                                relocations=relocations,
                                blob_symbols=blob_symbols)
    symbols = [KernelSymbol(name="", kind="SECTION", binding="LOCAL",
                            section=".text", value=0, size=0),
               KernelSymbol(name="", kind="SECTION", binding="LOCAL",
                            section=".rodata", value=0, size=0)]
    symbols += [KernelSymbol(name=name, kind="OBJECT", binding="LOCAL",
                            section=".rodata", value=offset, size=size)
                for name, offset, size in blob_symbols]
    symbols.append(KernelSymbol(name=KERNEL_SYMBOL, kind="FUNC", binding="GLOBAL",
                                section=".text", value=0,
                                size=generator.entry_size))
    return KernelObjectImage(obj=obj, text=text, rodata=bytes(rodata),
                             relocations=tuple(relocations),
                             symbols=tuple(symbols), attestation=attestation,
                             attestation_offset=attestation_offset,
                             entry_size=generator.entry_size,
                             source_sha256=program.source_sha256,
                             test_exit=test_exit)


def compile_kernel_program(program: ProgramIR, *,
                           test_exit: bool = True) -> KernelObjectImage:
    """Package an already typed kernel program (idempotent, pure)."""
    return build_kernel_object(program, test_exit=test_exit)


@deep_recursion
def compile_kernel_source(source: str, *, test_exit: bool = True) -> KernelObjectImage:
    """Type-check a ``kernel`` source with the canonical front end, then encode it."""
    return build_kernel_object(lower(source, target=Target.KERNEL.value),
                               test_exit=test_exit)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile HTML Kernel source directly to native x86-64 machine "
                    "code: a Linux ELF executable, a kernel object or a Ring3 "
                    "HKEX user program, without generated C.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--target", choices=("linux", "kernel", "user"),
                        default="linux",
                        help="'linux' (ELF process), 'kernel' (relocatable ELF64 "
                             "object defining kernel_main) or 'user' (Ring3 HKEX)")
    parser.add_argument("--qemu-test-exit", action="store_true",
                        help="kernel target only: write QEMU's isa-debug-exit port "
                             "(0x10 success, 0x11/0x12 fault), like -DHTMLK_QEMU_TEST_EXIT")
    args = parser.parse_args(argv)
    if args.qemu_test_exit and args.target != "kernel":
        parser.error("--qemu-test-exit is only meaningful for --target kernel")
    try:
        source = args.input.read_text(encoding="utf-8")
        if args.target == "user":
            hkex = compile_user_source(source)
            hkex.write(args.out)
            print(f"Generated {args.out} (user Ring3 HKEX, {len(hkex)} bytes, "
                  f"code {hkex.code_length} bytes, fnv1a "
                  f"{hkex.code_checksum:08x}, source sha256 {hkex.source_sha256})")
            return 0
        if args.target == "kernel":
            obj = compile_kernel_source(source, test_exit=args.qemu_test_exit)
            obj.write(args.out)
            print(f"Generated {args.out} (kernel x86-64 ELF relocatable object, "
                  f"{len(obj)} bytes, .text {len(obj.text)} bytes, .rodata "
                  f"{len(obj.rodata)} bytes, {len(obj.relocations)} PC32 "
                  f"relocations, symbol {obj.entry_symbol}, source sha256 "
                  f"{obj.source_sha256})")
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
