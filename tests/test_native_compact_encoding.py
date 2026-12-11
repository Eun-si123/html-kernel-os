"""Linux compact encoding: exact bytes, signed boundaries and actual execution."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from compiler.native_x86 import _Assembler, RAX, RCX, R8, NativeBackendError, compile_source

HOST = sys.platform == 'linux' and platform.machine() == 'x86_64'


class CompactEncodingTests(unittest.TestCase):
    def test_frame_displacement_boundaries(self):
        asm = _Assembler(compact_frame=True)
        for disp in (-129, -128, -1, 0, 127, 128):
            asm.mov_load(RAX, disp)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            '48 8b 85 7f ff ff ff 48 8b 45 80 48 8b 45 ff '
            '48 8b 45 00 48 8b 45 7f 48 8b 85 80 00 00 00'))
        asm = _Assembler(compact_frame=True)
        asm.mov_load_indexed(R8, RCX, -128)
        asm.mov_store_indexed(RCX, 128, R8)
        self.assertEqual(bytes(asm.code), bytes.fromhex('4c 8b 44 cd 80 4c 89 84 cd 80 00 00 00'))
        asm = _Assembler()
        asm.mov_load(RAX, -8)
        self.assertEqual(bytes(asm.code), bytes.fromhex('48 8b 85 f8 ff ff ff'))

    def test_immediate_boundaries_and_encoding(self):
        asm = _Assembler()
        asm.alu_imm(0, RAX, -128)
        asm.alu_imm(7, R8, 128)
        asm.imul_imm(RAX, RCX, -1)
        asm.imul_imm(R8, RCX, 2147483647)
        self.assertEqual(bytes(asm.code), bytes.fromhex(
            '48 83 c0 80 49 81 f8 80 00 00 00 48 6b c1 ff 4c 69 c1 ff ff ff 7f'))
        for value in (-2147483649,2147483648):
            with self.subTest(value=value), self.assertRaises(NativeBackendError):
                asm.alu_imm(0,RAX,value)
            with self.assertRaises(NativeBackendError):
                asm.imul_imm(RAX,RAX,value)
        with self.assertRaises(NativeBackendError):
            asm.alu_imm(2,RAX,0)


@unittest.skipUnless(HOST,'requires x86-64 Linux')
class CompactExecutionTests(unittest.TestCase):
    def execute(self, body):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/'program'
            source = f'<program><main>{body}</main></program>'
            compile_source(source).write(binary)
            result = subprocess.run([str(binary)],capture_output=True,timeout=20)
            return result.returncode,result.stdout,result.stderr

    def test_unsigned_immediate_sign_extension(self):
        for width in (32,64):
            mask=(1<<width)-1
            for b in (0,127,128,2147483647,2147483648,(1<<width)-1, (1<<width)-128):
                a=mask-17
                body=f'<let name="a" type="u{width}" value="{a}"/>'
                want=[]
                for op,fn in (('+',lambda x,y:x+y),('-',lambda x,y:x-y),('*',lambda x,y:x*y),('&amp;',lambda x,y:x&y),('|',lambda x,y:x|y),('^',lambda x,y:x^y)):
                    body+=f'<print value="a {op} {b}"/>'
                    want.append(fn(a,b)&mask)
                body+=f'<if test="a &lt; {b}"><print value="1"/><else><print value="0"/></else></if>'
                want.append(int(a<b))
                self.assertEqual(self.execute(body),(0,('\n'.join(map(str,want))+'\n').encode(),b''))

    def test_signed_immediate_boundaries(self):
        for width in (32,64):
            for b in (-2147483648,-129,-128,-1,0,127,128,2147483647):
                a=-(1<<(width-1))+3
                mask=(1<<width)-1
                def signed(v):
                    v &= mask
                    return v-(1<<width) if v >= 1<<(width-1) else v
                body=f'<let name="a" type="i{width}" value="{a}"/>'
                body+=f'<print value="a + ({b})"/><print value="a * ({b})"/><if test="a &lt; ({b})"><print value="1"/><else><print value="0"/></else></if>'
                want=[signed(a+b),signed(a*b),int(a<b)]
                self.assertEqual(self.execute(body),(0,('\n'.join(map(str,want))+'\n').encode(),b''))

    def test_small_and_large_frames_and_array_bounds(self):
        for length in (4,16,17,64):
            body=f'<array name="a" type="u64" length="{length}"/><let name="i" type="u64" value="{length-1}"/><store name="a" index="i" value="123456"/><print value="a[i]"/><print value="a[0]"/>'
            self.assertEqual(self.execute(body),(0,b'123456\n0\n',b''))
            body=f'<array name="a" type="u64" length="{length}"/><let name="i" type="u64" value="{length}"/><print value="a[i] + 1"/>'
            self.assertEqual(self.execute(body),(66,b'',b'HTMLK_ARRAY_BOUNDS\n'))
