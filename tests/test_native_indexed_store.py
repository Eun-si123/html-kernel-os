"""Direct scalar-index register addressing must preserve bounds and calls."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from compiler.ir import lower
from compiler.native_x86 import (
    RAX, RCX, _Assembler, _CodeGen, _make_frame, compile_source,
)

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


def encoding(action):
    asm = _Assembler(compact_frame=True, compact_immediates=True)
    action(asm)
    return bytes(asm.code)


# The index has to stay runtime-checked for these encodings to exist at all, so
# it is produced by a call: a literal or constant-folded index is now proven in
# range (N2.10) and lowered through the static element path instead.
PICK = ('<function name="pick" params="x:u64" returns="u64">'
        '<return value="x"/></function>')
SOURCE = program(
    '<array name="a" type="u64" length="4"/>'
    '<let name="i" value="pick(2)"/>'
    '<store name="a" index="i" value="17"/>'
    '<print value="a[i]"/>',
    PICK)


class EncodingTests(unittest.TestCase):
    def test_homed_index_is_checked_and_used_directly(self):
        ir = lower(SOURCE, target="linux")
        frame = _make_frame(ir.entry, register_locals=True)
        array, index = ir.entry[:2]
        reg = frame.registers[index.binding.id]
        disp = frame.slot(array.binding.id)
        optimized = compile_source(SOURCE).text
        with patch.object(_CodeGen, "_homed_array_index", return_value=None):
            fallback = compile_source(SOURCE).text
        self.assertIn(encoding(lambda a: a.cmp_ri32(reg, 4)), optimized)
        self.assertIn(encoding(lambda a: a.mov_store_indexed(reg, disp, RAX)), optimized)
        self.assertIn(encoding(lambda a: a.mov_load_indexed(RAX, reg, disp)), optimized)
        self.assertLess(len(optimized), len(fallback))

    def test_computed_index_leaf_store_uses_no_spill(self):
        source = program(
            '<array name="a" type="u64" length="4"/>'
            '<let name="i" value="pick(1)"/>'
            '<store name="a" index="i + 1" value="17"/>'
            '<print value="a[i + 1]"/>',
            PICK)
        ir = lower(source, target="linux")
        disp = _make_frame(ir.entry, register_locals=True).slot(ir.entry[0].binding.id)
        text = compile_source(source).text
        self.assertIn(encoding(lambda a: a.mov_store_indexed(RAX, disp, RCX)), text)


@unittest.skipUnless(HOST, "executes Linux x86-64 machine code")
class ExecutionTests(unittest.TestCase):
    def execute(self, source):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "app"
            compile_source(source).write(exe)
            p = subprocess.run([str(exe)], capture_output=True, timeout=10)
            return p.returncode, p.stdout, p.stderr

    def test_index_survives_non_inlined_callee_and_aliasing(self):
        fn = ('<function name="work" params="x:u64" returns="u64">'
              '<let name="n" value="x"/>'
              '<repeat times="3"><set name="n" value="n + 7"/></repeat>'
              '<return value="n"/></function>')
        source = program(
            '<array name="a" type="u64" length="4"/>'
            '<let name="i" value="2"/>'
            '<store name="a" index="i" value="i"/>'
            '<store name="a" index="i" value="work(a[i])"/>'
            '<print value="a[i]"/><print value="i"/>'
            '<set name="i" value="3"/><store name="a" index="i" value="a[i - 1]"/>'
            '<print value="a[i]"/>', fn)
        self.assertEqual(self.execute(source), (0, b"23\n2\n23\n", b""))

    def test_index_and_value_fault_order(self):
        for i in (0, 1, 2, 2**64-1):
            for index in ("i", "i + 0"):
                with self.subTest(i=i, index=index):
                    body = ('<array name="a" type="u64" length="2"/>'
                            f'<let name="i" value="{i}"/><let name="z" value="0"/>'
                            '<print value="i"/>'
                            f'<store name="a" index="{index}" value="1 / z"/>')
                    expected = (65, b"HTMLK_DIVIDE_BY_ZERO\n") if i < 2 else (66, b"HTMLK_ARRAY_BOUNDS\n")
                    self.assertEqual(self.execute(program(body)),
                                     (expected[0], f"{i}\n".encode(), expected[1]))

    def test_stack_index_leaf_and_nonleaf_store(self):
        body = ('<array name="a" type="u64" length="4"/>'
                '<repeat times="2"><let name="i" value="1"/>'
                '<store name="a" index="i" value="7"/>'
                '<store name="a" index="i" value="a[i] * 3"/>'
                '<print value="a[i]"/></repeat>')
        self.assertEqual(self.execute(program(body)), (0, b"21\n21\n", b""))

    def test_wrapping_types_and_dynamic_reads(self):
        for kind, value, result in (("u32", "4294967295", 4294967295),
                                    ("i32", "-2147483648", -2147483648),
                                    ("u64", "18446744073709551615", 2**64-1),
                                    ("i64", "-9223372036854775808", -2**63)):
            with self.subTest(kind=kind):
                body = (f'<array name="a" type="{kind}" length="2"/>'
                        '<let name="i" value="1"/>'
                        f'<let name="v" type="{kind}" value="{value}"/>'
                        '<store name="a" index="i" value="v"/>'
                        '<print value="a[i]"/><print value="v"/>')
                self.assertEqual(self.execute(program(body)),
                                 (0, f"{result}\n{result}\n".encode(), b""))
