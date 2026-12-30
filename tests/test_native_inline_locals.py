"""N2.61: inline pure straight-line helpers with let temporaries and drop
unreachable inlined-only functions from Linux images."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

from compiler.ir import BinaryIR, lower
from compiler.native_x86 import (_CodeGen, _small_inline_expression,
                                 compile_kernel_source, compile_source,
                                 compile_user_source)

HOST = sys.platform == 'linux' and platform.machine() == 'x86_64'
MASK = (1 << 64) - 1


def program(functions, body):
    return f'<program>{functions}<main>{body}</main></program>'


def let_function(name, params, statements, returns='u64'):
    return (f'<function name="{name}" params="{params}" returns="{returns}">'
            f'{statements}</function>')


def run(source):
    with tempfile.TemporaryDirectory() as temp:
        binary = Path(temp) / 'program'
        compile_source(source).write(binary)
        result = subprocess.run([str(binary)], capture_output=True, timeout=20)
        return result.returncode, result.stdout, result.stderr


class InlineSelectionTests(unittest.TestCase):
    def expression(self, statements, params='a:u64, b:u64'):
        source = program(let_function('f', params, statements),
                         '<print value="f(2, 5)"/>')
        function = lower(source, target='linux').functions[0]
        return _small_inline_expression(function)

    def test_a_single_use_let_is_substituted_into_the_return(self):
        value = self.expression('<let name="t" type="u64" value="a ^ b"/>'
                                '<return value="t * 3 + 7"/>')
        self.assertIsInstance(value, BinaryIR)

    def test_a_chain_of_single_use_lets_inlines(self):
        value = self.expression('<let name="x" type="u64" value="a ^ 1"/>'
                                '<let name="y" type="u64" value="x * 3"/>'
                                '<return value="y + 1"/>')
        self.assertIsInstance(value, BinaryIR)

    def test_a_let_read_twice_or_never_is_rejected(self):
        self.assertIsNone(self.expression(
            '<let name="t" type="u64" value="a ^ b"/><return value="t + t"/>'))
        self.assertIsNone(self.expression(
            '<let name="t" type="u64" value="a ^ b"/><return value="a"/>'))

    def test_faulting_values_are_rejected(self):
        self.assertIsNone(self.expression(
            '<let name="t" type="u64" value="a / b"/><return value="t + 1"/>'))

    def test_call_values_are_rejected(self):
        source = program(
            let_function('inner', 'x:u64', '<return value="x + 1"/>')
            + let_function('f', 'a:u64',
                           '<let name="t" type="u64" value="inner(a)"/>'
                           '<return value="t"/>'),
            '<print value="f(2)"/>')
        function = next(f for f in lower(source, target='linux').functions
                        if f.name == 'f')
        self.assertIsNone(_small_inline_expression(function))

    def test_non_let_statements_are_rejected(self):
        self.assertIsNone(self.expression(
            '<array name="arr" type="u64" length="2"/>'
            '<let name="t" type="u64" value="a"/>'
            '<return value="t"/>'))

    def test_expansion_respects_the_node_budget(self):
        # The expanded tree, not each let value alone, is limited to 12 nodes.
        self.assertIsInstance(self.expression(
            '<let name="t" type="u64" value="a + a + a + a + a"/>'
            '<return value="t + b"/>'), BinaryIR)
        self.assertIsNone(self.expression(
            '<let name="t" type="u64" value="a + a + a + a + a + a"/>'
            '<return value="t + b"/>'))


class InlineExecutionTests(unittest.TestCase):
    FUNCTIONS = (
        let_function('step', 'a:u64, b:u64',
                     '<let name="t" type="u64" value="a ^ b"/>'
                     '<return value="t * 3 + 11400714819323198485"/>')
        + let_function('mix', 'x:u64',
                       '<let name="v" type="u64" value="x"/>'
                       '<repeat times="64"><set name="v" value="step(v, v &gt;&gt; 17)"/></repeat>'
                       '<return value="v"/>'))

    def test_let_helper_in_a_loop_matches_the_python_oracle(self):
        if not HOST:
            self.skipTest('requires x86-64 Linux')
        expected = 20261212
        for _ in range(64):
            expected = (((expected ^ (expected >> 17)) * 3
                         + 11400714819323198485) & MASK)
        code, out, err = run(program(self.FUNCTIONS, f'<print value="mix(20261212)"/>'))
        self.assertEqual((code, out, err), (0, f'{expected}\n'.encode(), b''))

    def test_helper_with_a_let_temporary_is_inlined_and_dropped(self):
        gen = _CodeGen(lower(program(self.FUNCTIONS, '<print value="mix(1)"/>'),
                             target='linux'))
        gen.run()
        self.assertIn('step', gen._inline_functions)
        self.assertEqual(gen._live_functions, frozenset({'mix'}))
        self.assertNotIn(gen._function_labels['step'], gen.asm._labels)

    def test_faulting_arguments_still_run_in_source_order(self):
        if not HOST:
            self.skipTest('requires x86-64 Linux')
        functions = let_function('first', 'a:u64, b:u64',
                                 '<let name="t" type="u64" value="a"/>'
                                 '<return value="t"/>')
        body = ('<let name="z" type="u64" value="0"/>'
                '<print value="first(1, 10 / z)"/>')
        self.assertEqual(run(program(functions, body)),
                         (65, b'', b'HTMLK_DIVIDE_BY_ZERO\n'))
        body = ('<array name="arr" type="u64" length="2"/>'
                '<let name="i" type="u64" value="2"/><let name="z" type="u64" value="0"/>'
                '<print value="first(1 / z, arr[i])"/>')
        self.assertEqual(run(program(functions, body)),
                         (65, b'', b'HTMLK_DIVIDE_BY_ZERO\n'))


class DeadFunctionTests(unittest.TestCase):
    TINY = let_function('tiny', 'a:u64, b:u64',
                        '<let name="t" type="u64" value="a ^ b"/>'
                        '<return value="t * 3 + 7"/>')
    IDENTITY = let_function('identity', 'x:u64', '<return value="x"/>')

    def test_a_fully_inlined_helper_is_not_emitted(self):
        gen = _CodeGen(lower(program(self.TINY, '<print value="tiny(1, 2)"/>'),
                             target='linux'))
        gen.run()
        self.assertEqual(gen._live_functions, frozenset())
        self.assertNotIn(gen._function_labels['tiny'], gen.asm._labels)

    def test_a_partly_inlined_helper_keeps_its_standalone_copy(self):
        if not HOST:
            self.skipTest('requires x86-64 Linux')
        body = ('<print value="tiny(1, 2)"/>'
                '<print value="tiny(identity(1), 2)"/>')
        gen = _CodeGen(lower(program(self.TINY + self.IDENTITY, body), target='linux'))
        gen.run()
        self.assertEqual(gen._live_functions, frozenset({'tiny'}))
        self.assertIn(gen._function_labels['tiny'], gen.asm._labels)
        self.assertNotIn(gen._function_labels['identity'], gen.asm._labels)
        self.assertEqual(run(program(self.TINY + self.IDENTITY, body)),
                         (0, b'16\n16\n', b''))

    def test_a_five_parameter_helper_is_not_inlined_or_dropped(self):
        big = let_function('big', 'a:u64, b:u64, c:u64, d:u64, e:u64',
                           '<return value="a + b + c + d + e"/>')
        gen = _CodeGen(lower(program(big, '<print value="big(1, 2, 3, 4, 5)"/>'),
                             target='linux'))
        gen.run()
        self.assertEqual(gen._live_functions, frozenset({'big'}))
        self.assertIn(gen._function_labels['big'], gen.asm._labels)

    def test_an_uncalled_function_is_dropped_on_linux(self):
        unused = let_function('unused', 'x:u64', '<return value="x + 1"/>')
        gen = _CodeGen(lower(program(self.TINY + unused,
                                     '<print value="tiny(4, 5)"/>'), target='linux'))
        gen.run()
        self.assertEqual(gen._live_functions, frozenset())
        self.assertNotIn(gen._function_labels['unused'], gen.asm._labels)
        self.assertNotIn(gen._function_labels['tiny'], gen.asm._labels)

    def test_a_non_inlined_call_keeps_both_caller_and_callee(self):
        if not HOST:
            self.skipTest('requires x86-64 Linux')
        wrapper = let_function('wrapper', 'x:u64',
                               '<return value="tiny(x, identity(1))"/>')
        source = program(self.TINY + self.IDENTITY + wrapper,
                         '<print value="wrapper(4)"/>')
        gen = _CodeGen(lower(source, target='linux'))
        gen.run()
        self.assertEqual(gen._live_functions, frozenset({'wrapper', 'tiny'}))
        for name in ('wrapper', 'tiny'):
            self.assertIn(gen._function_labels[name], gen.asm._labels)
        self.assertNotIn(gen._function_labels['identity'], gen.asm._labels)
        self.assertEqual(run(source), (0, b'22\n', b''))

    def test_recursion_is_never_inlined_or_dropped(self):
        recursive = ('<function name="fact" params="n:u64" returns="u64">'
                     '<if test="n &lt;= 1"><return value="1"/></if>'
                     '<return value="n * fact(n - 1)"/></function>')
        gen = _CodeGen(lower(program(recursive, '<print value="fact(5)"/>'), target='linux'))
        gen.run()
        self.assertEqual(gen._live_functions, frozenset({'fact'}))
        self.assertIn(gen._function_labels['fact'], gen.asm._labels)

    def test_ring3_and_kernel_keep_every_function(self):
        functions = (
            '<function name="unused" params="x:u64" returns="u64">'
            '<return value="x + 1"/></function>'
            '<function name="tiny" params="a:u64" returns="u64">'
            '<let name="t" type="u64" value="a + 1"/><return value="t"/></function>')
        kernel = (f'<kernel arch="x86_64">{functions}'
                  '<onboot><print value="tiny(1)"/><halt/></onboot></kernel>')
        user = kernel
        self.assertTrue(compile_kernel_source(kernel).obj)
        self.assertTrue(compile_user_source(user).image)
        for target, kernel_flag, ring3_flag in (('kernel', True, False),
                                                 ('user', False, True)):
            prog = lower(user, target=target)
            gen = _CodeGen(prog, kernel=kernel_flag, ring3=ring3_flag)
            gen.run()
            self.assertEqual(gen._live_functions,
                             frozenset(f.name for f in prog.functions))
            for function in prog.functions:
                self.assertIn(gen._function_labels[function.name], gen.asm._labels)


if __name__ == '__main__':
    unittest.main()
