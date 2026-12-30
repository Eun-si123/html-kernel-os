"""Literal-only array address optimization; dynamic checks stay in force."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from compiler.language import CompileError
from compiler.native_x86 import compile_source

HOST = sys.platform == 'linux' and platform.machine() == 'x86_64'


def program(body):
    return f'<program><main>{body}</main></program>'


class ArrayAddressTests(unittest.TestCase):
    def test_out_of_range_literal_is_refused(self):
        for statement in ('<print value="a[4]"/>', '<store name="a" index="4" value="2"/>'):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(program('<array name="a" type="u64" length="4"/>'+statement))

    def test_fixed_offset_load_and_store(self):
        # One access per element does not earn a register home (N2.7), so each
        # element is still reached through its own fixed slot displacement.
        # N2.19 loads the printed element straight into RDI; N2.24 stores the
        # literal straight into its slot as an immediate (N2.65: PUSH imm8;
        # POP qword [rbp-8] for a small value).
        source=program('<array name="a" type="u64" length="4"/><store name="a" index="3" value="123"/><print value="a[2]"/>')
        image=compile_source(source)
        self.assertIn(bytes.fromhex('6a 7b 8f 45 f8'),image.text)  # a[3] at rbp-8 = 123 (N2.65)
        self.assertIn(bytes.fromhex('48 8b 7d f0'),image.text)      # a[2] at rbp-16 into RDI
        self.assertEqual(image.elf,compile_source(source).elf)

    def test_a_stored_and_read_element_is_homed_in_a_register(self):
        # Storing an element and reading it back is exactly the round trip
        # N2.7 removes: one fixed home instead of a slot store and reload, and
        # the reload is never emitted. N2.19 writes the literal straight into
        # the home and prints from the home into RDI.
        source=program('<array name="a" type="u64" length="4"/><store name="a" index="3" value="123"/><print value="a[3]"/>')
        image=compile_source(source)
        self.assertIn(bytes.fromhex('6a 7b 41 5c'),image.text)  # PUSH 123; POP R12 (N2.64)
        self.assertIn(bytes.fromhex('4c 89 e7'),image.text)          # MOV RDI, R12 (print)
        self.assertNotIn(bytes.fromhex('4c 89 e0'),image.text)       # reload forwarded away
        self.assertNotIn(bytes.fromhex('48 89 45 f8'),image.text)
        self.assertEqual(image.elf,compile_source(source).elf)


@unittest.skipUnless(HOST,'requires x86-64 Linux')
class ArrayAddressExecutionTests(unittest.TestCase):
    def execute(self, body):
        with tempfile.TemporaryDirectory() as temp:
            binary=Path(temp)/'program'
            compile_source(program(body)).write(binary)
            result=subprocess.run([str(binary)],capture_output=True,timeout=20)
            return result.returncode,result.stdout,result.stderr

    def test_scalar_and_indexed_accesses_across_types_and_frame_sizes(self):
        for length in (4,16,17,64):
            for typ,value in (('u32',4294967295),('i32',-2147483648),('u64',18446744073709551615),('i64',-9223372036854775808)):
                with self.subTest(length=length,typ=typ):
                    end=length-1
                    body=f'<array name="a" type="{typ}" length="{length}"/><let name="i" type="u64" value="{end}"/>'
                    body+=f'<store name="a" index="{end}" value="{value}"/><print value="a[i]"/><print value="a[{end}]"/>'
                    body+='<store name="a" index="i" value="1"/><print value="a[0] + a[i]"/>'
                    body+=f'<print value="a[0] + a[{end}]"/>'
                    self.assertEqual(self.execute(body),(0,f'{value}\n{value}\n1\n1\n'.encode(),b''))

    def test_faulting_rhs_is_not_skipped_and_dynamic_guard_precedes_store_value(self):
        base='<array name="a" type="u64" length="4"/><let name="z" type="u64" value="0"/><let name="i" type="u64" value="4"/>'
        self.assertEqual(self.execute(base+'<store name="a" index="0" value="1 / z"/><print value="a[0]"/>'),(65,b'',b'HTMLK_DIVIDE_BY_ZERO\n'))
        self.assertEqual(self.execute(base+'<store name="a" index="i" value="1 / z"/><print value="a[0]"/>'),(66,b'',b'HTMLK_ARRAY_BOUNDS\n'))
        self.assertEqual(self.execute(base+'<print value="1 + a[i]"/>'),(66,b'',b'HTMLK_ARRAY_BOUNDS\n'))
        self.assertEqual(self.execute(base+'<print value="(1 / z) + a[0]"/>'),(65,b'',b'HTMLK_DIVIDE_BY_ZERO\n'))

    def test_constant_expression_and_shadowing_remain_correct(self):
        body='<array name="a" type="u64" length="4"/><store name="a" index="1 + 1" value="7"/><if test="1 == 1"><array name="a" type="u64" length="4"/><store name="a" index="2" value="9"/><print value="a[2]"/></if><print value="a[2]"/>'
        self.assertEqual(self.execute(body),(0,b'9\n7\n',b''))
