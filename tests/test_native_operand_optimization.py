"""Linux-only scalar operand lowering, including wrapping and fault boundaries."""
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import unittest

from compiler.native_x86 import _Assembler, RAX, R8, NativeBackendError, compile_source

HOST = sys.platform == 'linux' and platform.machine() == 'x86_64'


def program(body):
    return f'<program><main>{body}</main></program>'


class OperandEncodingTests(unittest.TestCase):
    def test_immediate_shift_encoding_and_refusal(self):
        asm = _Assembler()
        asm.shift_imm(RAX, True, 31)
        asm.shift_imm(RAX, False, 63)
        asm.shift_imm(R8, False, 1)
        self.assertEqual(bytes(asm.code), bytes.fromhex('48 c1 e0 1f 48 c1 e8 3f 49 c1 e8 01'))
        for invalid in (-1, 0, 64, 255):
            with self.subTest(invalid=invalid), self.assertRaises(NativeBackendError):
                asm.shift_imm(RAX, True, invalid)

    def test_literal_shift_uses_immediate_instruction(self):
        source = program('<let name="x" type="u64" value="123"/><print value="x &gt;&gt; 30"/>')
        image = compile_source(source)
        self.assertIn(bytes.fromhex('48 c1 e8 1e'), image.text)
        self.assertEqual(image.elf, compile_source(source).elf)
        self.assertEqual(image.backend, 'htmlk-native-x86-64-n2.4')


@unittest.skipUnless(HOST, 'requires x86-64 Linux')
class OperandExecutionTests(unittest.TestCase):
    def run_body(self, body):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp)/'app'
            compile_source(program(body)).write(binary)
            result = subprocess.run([str(binary)], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=20)
            return result.returncode, result.stdout, result.stderr

    def test_unsigned_shift_boundaries(self):
        for width in (32, 64):
            mask = (1 << width) - 1
            for value in (0, 1, 1 << (width-1), mask, 0x12345678):
                with self.subTest(width=width, value=value):
                    body = f'<let name="x" type="u{width}" value="{value}"/>'
                    want = []
                    for count in (0, 1, width-1, width, width+1, mask):
                        body += f'<print value="x &lt;&lt; {count}"/><print value="x &gt;&gt; {count}"/>'
                        want += [(value << count) & mask if count < width else 0,
                                 value >> count if count < width else 0]
                    self.assertEqual(self.run_body(body),(0,('\n'.join(map(str,want))+'\n').encode(),b''))

    def test_left_fault_is_not_elided_by_overshift_or_zero_shift(self):
        for count in (0, 64, 65):
            with self.subTest(count=count):
                body = f'<let name="z" type="u64" value="0"/><print value="(10 / z) &lt;&lt; {count}"/>'
                self.assertEqual(self.run_body(body),(65,b'',b'HTMLK_DIVIDE_BY_ZERO\n'))
                body = f'<array name="a" type="u64" length="2"/><let name="i" type="u64" value="2"/><print value="a[i] &gt;&gt; {count}"/>'
                self.assertEqual(self.run_body(body),(66,b'',b'HTMLK_ARRAY_BOUNDS\n'))

    def test_random_scalar_operands_and_signed_comparisons(self):
        rng = random.Random(118)
        for width in (32,64):
            mask=(1<<width)-1
            for _ in range(12):
                a,b = rng.getrandbits(width), rng.getrandbits(width)
                body=f'<let name="a" type="u{width}" value="{a}"/><let name="b" type="u{width}" value="{b}"/>'
                expected=[]
                for symbol, fn in (('+',lambda x,y:x+y),('-',lambda x,y:x-y),('*',lambda x,y:x*y),('^',lambda x,y:x^y),('&amp;',lambda x,y:x&y),('|',lambda x,y:x|y)):
                    body+=f'<print value="a {symbol} b"/><print value="a {symbol} {b}"/>'
                    expected += [fn(a,b)&mask]*2
                body+='<if test="a &lt; b"><print value="1"/><else><print value="0"/></else></if>'
                expected.append(int(a<b))
                self.assertEqual(self.run_body(body),(0,('\n'.join(map(str,expected))+'\n').encode(),b''))
        body='<let name="a" type="i64" value="-3"/><let name="b" type="i64" value="-7"/><print value="a - b"/><if test="b &lt; -1"><print value="1"/></if>'
        self.assertEqual(self.run_body(body),(0,b'4\n1\n',b''))
