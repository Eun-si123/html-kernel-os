"""N2.60: baseline SSE2 16-byte reduction for counted byte-sum loops.

A counted ``<while>`` (with or without ``max=``) or an indexed ``<for>`` whose
body is exactly ``acc = acc + buf[k]`` followed by ``k = k + 1`` (or the
indexed-for equivalent), where ``acc`` is a 64-bit integer binding and ``buf``
is a fixed-length local ``<bytes>`` buffer with a bounds-proven load, is
emitted as a 16-byte SSE2 reduction (MOVDQU + PSADBW against zero + PADDQ)
plus a scalar tail for a remainder below 16. The encoding uses only x86-64
baseline SSE2 instructions on the Linux gate; Ring3 and kernel bytes are
untouched (bytes buffers are refused there already).

Every case compares the direct backend's real process output with the exact
integer value computed by Python, so a wrong lane layout, tail, wrapping or
index update fails the test.
"""
from __future__ import annotations

import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import native_x86  # noqa: E402
from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import (  # noqa: E402
    RAX, RCX, R8, R10, XMM0, XMM1, XMM2, _Assembler, _CodeGen, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
MASK = (1 << 64) - 1
BYTE_AT = [(i * 37 + 11) & 0xFF for i in range(1100)]


def native_program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def encoded(action) -> bytes:
    asm = _Assembler(compact_frame=True, compact_immediates=True, relax_branches=True)
    action(asm)
    return bytes(asm.code)


def plans(source: str):
    """``[(source, start, count)]`` of the N2.60 plans in one Linux program."""
    gen = _CodeGen(lower(source, target="linux"))
    return gen, [(plan.source, plan.start, plan.count)
                 for plan in gen._simd_byte_sums.values()]


def run_native(source: str, work: Path) -> subprocess.CompletedProcess:
    binary = work / "native"
    compile_source(source).write(binary)
    return subprocess.run([str(binary)], capture_output=True, timeout=30, check=False)


def filled_bytes_body(length: int) -> str:
    return (f'<let name="buf" type="bytes" length="{length}"/>'
            '<let name="i" type="u64" value="0"/>'
            f'<while test="i &lt; {length}" max="{length}">'
            '<store name="buf" index="i" value="i * 37 + 11"/>'
            '<set name="i" value="i + 1"/></while>')


def while_sum_source(length: int, start: int = 0, bound: int | None = None,
                     acc_type: str = "u64", acc_value: str = "0",
                     value: str = "s + buf[k]", order: str = "normal",
                     extra: str = "", max_attr: bool = True) -> str:
    bound = length if bound is None else bound
    if order == "normal":
        body = (f'<set name="s" value="{value}"/><set name="k" value="k + 1"/>'
                + extra)
    else:
        body = (f'<set name="k" value="k + 1"/><set name="s" value="{value}"/>'
                + extra)
    limit = f' max="{bound}"' if max_attr else ""
    return native_program(
        filled_bytes_body(length)
        + f'<let name="s" type="{acc_type}" value="{acc_value}"/>'
        + f'<let name="k" type="u64" value="{start}"/>'
        + f'<while test="k &lt; {bound}"{limit}>{body}</while>'
        + '<print value="s"/><print value="k"/>')


def for_sum_source(length: int, first: int, last: int,
                   acc_value: str = "0") -> str:
    return native_program(
        filled_bytes_body(length)
        + f'<let name="s" type="u64" value="{acc_value}"/>'
        + f'<for name="j" from="{first}" to="{last}">'
        + '<set name="s" value="s + buf[j]"/></for>'
        + '<print value="s"/>')


class Sse2ByteSumN260Tests(unittest.TestCase):
    """N2.60 baseline SSE2 byte-sum reduction."""

    def test_assembler_sse2_encodings(self) -> None:
        self.assertEqual(encoded(lambda a: a.pxor_xmm(XMM0, XMM0)),
                         bytes.fromhex("66 0f ef c0"))
        self.assertEqual(encoded(lambda a: a.pxor_xmm(1, 1)),
                         bytes.fromhex("66 0f ef c9"))
        # [rbp + R10 - 1032]: REX.X for R10, SIB index 2, base RBP.
        self.assertEqual(encoded(lambda a: a.movdqu_load_indexed(XMM2, R10, -1032)),
                         bytes.fromhex("f3 42 0f 6f 94 15 f8 fb ff ff"))
        # [rbp + R8 - 64] with a compact one-byte displacement.
        self.assertEqual(encoded(lambda a: a.movdqu_load_indexed(XMM2, R8, -64)),
                         bytes.fromhex("f3 42 0f 6f 54 05 c0"))
        # RAX as the index needs no REX prefix.
        self.assertEqual(encoded(lambda a: a.movdqu_load_indexed(XMM2, RAX, -16)),
                         bytes.fromhex("f3 0f 6f 54 05 f0"))
        self.assertEqual(encoded(lambda a: a.psadbw_xmm(XMM2, XMM0)),
                         bytes.fromhex("66 0f f6 d0"))
        self.assertEqual(encoded(lambda a: a.paddq_xmm(XMM1, XMM2)),
                         bytes.fromhex("66 0f d4 ca"))
        self.assertEqual(encoded(lambda a: a.psrldq_xmm(XMM1, 8)),
                         bytes.fromhex("66 0f 73 d9 08"))
        self.assertEqual(encoded(lambda a: a.movq_gpr_xmm(RAX, XMM1)),
                         bytes.fromhex("66 48 0f 7e c8"))
        self.assertEqual(encoded(lambda a: a.movq_gpr_xmm(RCX, XMM1)),
                         bytes.fromhex("66 48 0f 7e c9"))
        with self.assertRaises(native_x86.NativeBackendError):
            encoded(lambda a: a.psrldq_xmm(XMM1, 16))
        with self.assertRaises(native_x86.NativeBackendError):
            encoded(lambda a: a.movdqu_load_indexed(XMM2, 4, -8))

    def test_loop_shapes_that_get_a_plan(self) -> None:
        _, basic = plans(while_sum_source(37))
        self.assertEqual(basic, [("while", 0, 37)])
        # Commutative operand order and an explicit i64 conversion.
        _, swapped = plans(while_sum_source(37, value="buf[k] + s"))
        self.assertEqual(swapped, [("while", 0, 37)])
        _, signed = plans(while_sum_source(37, acc_type="i64",
                                           value="s + i64(buf[k])"))
        self.assertEqual(signed, [("while", 0, 37)])
        # Unbounded Linux <while> with a constant bound is still counted.
        _, unbounded = plans(while_sum_source(37, max_attr=False))
        self.assertEqual(unbounded, [("while", 0, 37)])
        # A nonzero start counts only the tail from start to bound.
        _, started = plans(while_sum_source(33, start=17, bound=33))
        self.assertEqual(started, [("while", 17, 16)])
        # Indexed <for>, from zero (alias-homed index) and nonzero (slot index).
        _, for_zero = plans(for_sum_source(64, 0, 63))
        self.assertEqual(for_zero, [("for", 0, 64)])
        _, for_offset = plans(for_sum_source(64, 2, 17))
        self.assertEqual(for_offset, [("for", 2, 16)])

    def test_non_qualifying_loops_keep_the_scalar_path(self) -> None:
        cases = {
            "short": while_sum_source(15),
            "reverse order": while_sum_source(37, order="reverse"),
            "u32 accumulator": while_sum_source(37, acc_type="u32",
                                                value="s + u32(buf[k])"),
            "extra statement": while_sum_source(
                64, extra='<set name="s" value="s"/>'),
            "buffer store in body": while_sum_source(
                64, extra='<store name="buf" index="k" value="0"/>'),
            "break in body": while_sum_source(
                64, extra='<if test="k == 5"><break/></if>'),
            "continue in body": while_sum_source(
                64, extra='<if test="k == 5"><continue/></if>'),
            "bounds not proven": while_sum_source(32, bound=64),
            "extra for statement": for_sum_source(64, 0, 63).replace(
                "</for>", '<set name="s" value="s"/></for>'),
            "short for": for_sum_source(15, 0, 14),
            "wrong index": while_sum_source(37, value="s + buf[i]"),
        }
        for name, source in cases.items():
            with self.subTest(case=name):
                _, found = plans(source)
                self.assertEqual(found, [], name)

    def test_bytes_parameter_buffer_and_ring3_gate_have_no_plan(self) -> None:
        source = native_program(
            '<let name="b" type="bytes" length="64"/>'
            '<print value="sum(b)"/>',
            functions=(
                '<function name="sum" params="buf:bytes" returns="u64">'
                '<let name="s" type="u64" value="0"/>'
                '<let name="k" type="u64" value="0"/>'
                '<while test="k &lt; 64" max="64">'
                '<set name="s" value="s + buf[k]"/>'
                '<set name="k" value="k + 1"/></while>'
                '<return value="s"/></function>'))
        gen, found = plans(source)
        self.assertEqual(found, [])
        # The SSE2 pass sits behind the Linux-only operand gate.
        ir = lower(while_sum_source(37), target="linux")
        self.assertEqual(_CodeGen(ir, ring3=True)._simd_byte_sums, {})
        self.assertEqual(_CodeGen(ir, kernel=True)._simd_byte_sums, {})

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_while_sums_match_the_oracle_across_odd_lengths(self) -> None:
        for length in (1, 15, 16, 17, 31, 32, 33, 1023, 1024, 1025):
            with self.subTest(length=length):
                source = while_sum_source(length)
                expected = (f"{sum(BYTE_AT[:length])}\n{length}\n").encode()
                with tempfile.TemporaryDirectory(prefix="htmlk-n260-while-") as directory:
                    observed = run_native(source, Path(directory))
                self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                                 (0, expected, b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_nonzero_start_and_partial_buffer_window(self) -> None:
        for length, start, bound in ((33, 1, 33), (33, 3, 19), (64, 16, 48),
                                     (32, 0, 32), (64, 0, 32)):
            with self.subTest(start=start, bound=bound):
                source = while_sum_source(length, start=start, bound=bound)
                total = sum(BYTE_AT[start:bound])
                expected = f"{total}\n{bound}\n".encode()
                with tempfile.TemporaryDirectory(prefix="htmlk-n260-window-") as directory:
                    observed = run_native(source, Path(directory))
                self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                                 (0, expected, b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_for_loops_from_zero_and_offset_match_the_oracle(self) -> None:
        for length, first, last in ((64, 0, 15), (64, 0, 31), (64, 0, 32),
                                    (64, 0, 63), (65, 0, 64), (64, 2, 17),
                                    (64, 2, 18), (64, 5, 44), (1025, 0, 1024),
                                    (1025, 2, 1025 - 1)):
            with self.subTest(first=first, last=last):
                source = for_sum_source(length, first, last)
                expected = f"{sum(BYTE_AT[first:last + 1])}\n".encode()
                with tempfile.TemporaryDirectory(prefix="htmlk-n260-for-") as directory:
                    observed = run_native(source, Path(directory))
                self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                                 (0, expected, b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_nonzero_accumulator_and_unsigned_signed_wrapping(self) -> None:
        length = 37
        total = sum(BYTE_AT[:length])
        cases = (
            ("u64", "0", total),
            ("u64", str(MASK - 5), (MASK - 5 + total) & MASK),
            ("u64", "18446744073709551615", (MASK + total) & MASK),
        )
        for acc_type, acc_value, expected in cases:
            with self.subTest(acc_type=acc_type, acc_value=acc_value):
                source = while_sum_source(length, acc_type=acc_type,
                                          acc_value=acc_value)
                with tempfile.TemporaryDirectory(prefix="htmlk-n260-wrap-") as directory:
                    observed = run_native(source, Path(directory))
                self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                                 (0, f"{expected}\n{length}\n".encode(), b""))
        # Signed i64 accumulator with a negative starting value wraps in two's
        # complement exactly like the scalar adds.
        source = while_sum_source(length, acc_type="i64", acc_value="-10",
                                  value="s + i64(buf[k])")
        signed = (-10 + total) & MASK
        signed_text = str(signed - (1 << 64) if signed >= (1 << 63) else signed)
        with tempfile.TemporaryDirectory(prefix="htmlk-n260-signed-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, f"{signed_text}\n{length}\n".encode(), b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_unbounded_while_and_swapped_operands(self) -> None:
        source = while_sum_source(37, max_attr=False, value="buf[k] + s")
        self.assertEqual(plans(source)[1], [("while", 0, 37)])
        expected = f"{sum(BYTE_AT[:37])}\n37\n".encode()
        with tempfile.TemporaryDirectory(prefix="htmlk-n260-unbounded-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, expected, b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_buffer_changed_between_repeat_passes_is_read_fresh(self) -> None:
        source = native_program(
            filled_bytes_body(32)
            + '<let name="s" type="u64" value="0"/>'
            + '<repeat times="3"><let name="k" type="u64" value="0"/>'
            + '<while test="k &lt; 32" max="32">'
            + '<set name="s" value="s + buf[k]"/>'
            + '<set name="k" value="k + 1"/></while>'
            + '<set name="i" value="16"/>'
            + '<store name="buf" index="i" value="255"/>'
            + '<set name="i" value="17"/>'
            + '<store name="buf" index="i" value="1"/></repeat>'
            + '<print value="s"/>')
        data = list(BYTE_AT[:32])
        total = 0
        for _ in range(3):
            total += sum(data)
            data[16] = 255
            data[17] = 1
        with tempfile.TemporaryDirectory(prefix="htmlk-n260-repeat-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, f"{total}\n".encode(), b""))

    @unittest.skipUnless(HOST, "the direct x86-64 backend runs on x86-64 Linux only")
    def test_slot_resident_index_and_accumulator_use_the_scalar_slot_path(self) -> None:
        # Eight live scalars take every caller-saved home, so both the loop
        # index and the accumulator stay in frame slots (the RDX index and
        # memory-accumulator paths). The sum mixes 16-byte blocks and a tail.
        dummies = "".join(f'<let name="d{i}" type="u64" value="x + {i}"/>'
                          for i in range(8))
        adds = " + ".join(f"d{i}" for i in range(8))
        source = (
            '<program><function name="mix" params="x:u64" returns="u64">'
            + filled_bytes_body(37)
            + dummies
            + '<let name="acc" type="u64" value="0"/>'
            + f'<repeat times="1000"><set name="acc" value="acc + {adds}"/></repeat>'
            + '<let name="s" type="u64" value="0"/>'
            + '<let name="k" type="u64" value="0"/>'
            + '<while test="k &lt; 37" max="37">'
            + '<set name="s" value="s + buf[k]"/><set name="k" value="k + 1"/></while>'
            + f'<return value="s + {adds} + acc + x"/>'
            + '</function><main><print value="mix(1)"/><halt/></main></program>')
        gen, found = plans(source)
        self.assertEqual(found, [("while", 0, 37)])
        x = 1
        dummies_values = [x + i for i in range(8)]
        repeated = sum(dummies_values) * 1000
        expected = (repeated + sum(BYTE_AT[:37]) + sum(dummies_values) + x) & MASK
        with tempfile.TemporaryDirectory(prefix="htmlk-n260-slots-") as directory:
            observed = run_native(source, Path(directory))
        self.assertEqual((observed.returncode, observed.stdout, observed.stderr),
                         (0, f"{expected}\n".encode(), b""))

    def test_stream_emits_the_sse2_loop_and_no_avx_or_sse4_bytes(self) -> None:
        source = (ROOT / "benchmarks" / "compute" / "stream.html").read_text(encoding="utf-8")
        gen, found = plans(source)
        self.assertEqual(found, [("while", 0, 1024)])
        gen.run()
        code = bytes(gen.asm.code)
        self.assertIn(b"\xf3\x42\x0f\x6f", code)          # MOVDQU xmm2, [rbp+r10]
        self.assertIn(b"\x66\x0f\xf6\xd0", code)          # PSADBW xmm2, xmm0
        self.assertIn(b"\x66\x0f\xd4\xca", code)          # PADDQ xmm1, xmm2
        self.assertIn(b"\x66\x48\x0f\x7e\xc8", code)      # MOVQ rax, xmm1
        # No SSE4/SSSE3 opcode map (0F 38 / 0F 3A) is used by the reduction.
        self.assertNotIn(b"\x0f\x38", code)
        self.assertNotIn(b"\x0f\x3a", code)


if __name__ == "__main__":
    unittest.main()
