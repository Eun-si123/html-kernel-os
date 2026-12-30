"""Bounded Linux return-only inlining: semantics, argument order and fallback."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from compiler.ir import lower
from compiler.native_x86 import _CodeGen, compile_source, _small_inline_expression

HOST = sys.platform == 'linux' and platform.machine() == 'x86_64'


def source(functions, body):
    return f'<program>{functions}<main>{body}</main></program>'


def fn(name, params, value, returns='u64'):
    return f'<function name="{name}" params="{params}" returns="{returns}"><return value="{value}"/></function>'


class InlineSelectionTests(unittest.TestCase):
    def test_selection_is_bounded_and_excludes_faulting_or_nested_bodies(self):
        functions = (fn('tiny','a:u64, b:u64','(a ^ b) * 3 + 7')
                     + fn('fault','a:u64, b:u64','a / b')
                     + fn('nested','a:u64','tiny(a,a)')
                     + fn('large','a:u64','a + a + a + a + a + a + a'))
        program = lower(source(functions,'<print value="tiny(1,2)"/>'),target='linux')
        self.assertEqual([f.name for f in program.functions if _small_inline_expression(f) is not None],['tiny'])
        gen = _CodeGen(program)
        gen.run()
        target = gen._function_labels['tiny']
        # The small call in main and in nested both inline, and nested itself
        # is unreachable from main, so no non-inlined call to tiny remains and
        # its standalone copy is not emitted (N2.61).
        self.assertNotIn('tiny', gen._live_functions)
        self.assertNotIn(target,gen.asm._labels)
        self.assertFalse(any(f.label == target for f in gen.asm._fixups))


@unittest.skipUnless(HOST,'requires x86-64 Linux')
class InlineExecutionTests(unittest.TestCase):
    def execute(self, functions, body):
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)/'program'
            compile_source(source(functions,body)).write(out)
            result=subprocess.run([str(out)],capture_output=True,timeout=20)
            return result.returncode,result.stdout,result.stderr

    def test_four_arguments_nested_calls_and_parameter_reuse(self):
        functions=(fn('mix','a:u64, b:u64, c:u64, d:u64','(a - b) * c + d + a')
                   +fn('inc','x:u64','x + 1')
                   +fn('identity','x:u64','x'))
        body='<print value="mix(inc(8), inc(1), identity(4), inc(5))"/><print value="mix(1,2,3,4)"/><print value="inc(inc(9))"/>'
        self.assertEqual(self.execute(functions,body),(0,b'43\n2\n11\n',b''))

    def test_width_normalization_and_variable_shift(self):
        functions=(fn('signed','a:i32, b:i32','a * b + a','i32')
                   +fn('shift','a:u32, b:u32','a &lt;&lt; b','u32')
                   +fn('narrow','a:u64','u32(a)','u32'))
        body='<print value="signed(i32(-2147483648),i32(2))"/><print value="shift(u32(1),u32(31))"/><print value="shift(u32(1),u32(32))"/><print value="narrow(18446744073709551615)"/>'
        self.assertEqual(self.execute(functions,body),(0,b'-2147483648\n2147483648\n0\n4294967295\n',b''))

    def test_unused_arguments_still_fault_in_source_order(self):
        functions=fn('first','a:u64, b:u64','a')
        base='<array name="a" type="u64" length="2"/><let name="i" type="u64" value="2"/><let name="z" type="u64" value="0"/>'
        self.assertEqual(self.execute(functions,base+'<print value="first(7,1 / z)"/>'),(65,b'',b'HTMLK_DIVIDE_BY_ZERO\n'))
        self.assertEqual(self.execute(functions,base+'<print value="first(a[i],1 / z)"/>'),(66,b'',b'HTMLK_ARRAY_BOUNDS\n'))
        self.assertEqual(self.execute(functions,base+'<print value="first(1 / z,a[i])"/>'),(65,b'',b'HTMLK_DIVIDE_BY_ZERO\n'))

    def test_non_inline_fault_and_call_fallback(self):
        functions=fn('div','a:u64, b:u64','a / b')+fn('wrapper','a:u64','div(a,2)')
        self.assertEqual(self.execute(functions,'<print value="wrapper(10)"/>'),(0,b'5\n',b''))
        self.assertEqual(self.execute(functions,'<let name="z" type="u64" value="0"/><print value="div(1,z)"/>'),(65,b'',b'HTMLK_DIVIDE_BY_ZERO\n'))
