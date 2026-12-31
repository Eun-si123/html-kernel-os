"""Bounded syntax conveniences, not new unchecked execution semantics."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from compiler.htmlk import compile_html, CompileError
from compiler.diagnostics import describe

ROOT = Path(__file__).resolve().parents[1]


def program(body, functions=""):
    return f"<program>{functions}<main>{body}</main></program>"


class ErgonomicLanguageTests(unittest.TestCase):
    def run_native(self, source, expected):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)
            (p/'a.c').write_text(compile_html(source,target='linux'))
            for opt in ('-O0','-O2'):
                subprocess.run(['gcc','-std=c11',opt,'-Wall','-Wextra','-Werror',
                    '-fsanitize=undefined','-fno-sanitize-recover=all',p/'a.c','-o',p/'a'],
                    check=True,capture_output=True,timeout=15)
                result=subprocess.run([p/'a'],capture_output=True,timeout=5)
                self.assertEqual((result.returncode,result.stdout,result.stderr),(0,expected,b''))

    def test_example_all_targets_and_native(self):
        source=(ROOT/'examples/ergonomic-program.html').read_text()
        explicit=source.replace('<program>','<program><main>').replace('</program>','</main></program>')
        legacy=explicit.replace('<program>','<kernel>').replace('</program>','</kernel>').replace('<main>','<onboot>').replace('</main>','</onboot>')
        for target in ('linux','user'):
            self.assertEqual(compile_html(source,target=target),compile_html(explicit,target=target))
            self.assertEqual(compile_html(source,target=target),compile_html(legacy,target=target))
        self.run_native(source,b'12\n')
        self.assertIn('kernel_main',compile_html(legacy))
        with self.assertRaisesRegex(CompileError,'for Linux or Ring3'):
            compile_html(source)

    def test_raw_and_escaped_operators_match_exactly(self):
        body='<let name="x" value="3"/><if test="x < 5 and x > 0"><print value="x & 1"/></if><print value="x << 1"/><halt/>'
        encoded=body.replace('x < 5','x &lt; 5').replace('x > 0','x &gt; 0').replace('x & 1','x &amp; 1').replace('x << 1','x &lt;&lt; 1')
        for target in ('linux','user'):
            self.assertEqual(compile_html(program(body),target=target),compile_html(program(encoded),target=target))
        self.run_native(program(body),b'1\n6\n')

    def test_array_initializers_match_explicit_stores(self):
        for typ,values in [('u64','0,18446744073709551615'),('i64','-9223372036854775808,7'),('u32','0,4294967295'),('i32','-2147483648,2147483647')]:
            short=f'<array name="a" type="{typ}" values="{values}"/>'
            expanded=f'<array name="a" type="{typ}" length="2"/>'+''.join(f'<store name="a" index="{i}" value="{v}"/>' for i,v in enumerate(values.split(',')))
            for target in ('linux','user'):
                self.assertEqual(compile_html(program(short+'<print value="a[1]"/><halt/>'),target=target),compile_html(program(expanded+'<print value="a[1]"/><halt/>'),target=target))
        self.run_native(program('<array name="a" values="-3,2"/><print value="a[0]"/><print value="a[1]"/>'),b'-3\n2\n')

    def test_inclusive_range_scope_and_unsigned_max(self):
        body='<let name="i" value="99"/><for name="i" from="1" to="3"><print value="i"/><set name="i" value="7"/></for><print value="i"/><for name="j" from="18446744073709551615" to="18446744073709551615"><print value="j"/></for>'
        self.run_native(program(body),b'1\n2\n3\n99\n18446744073709551615\n')
        self.run_native(program('<let name="sum" value="0"/><for name="i" from="1" to="64"><set name="sum" value="sum+i"/></for><print value="sum"/>'),b'2080\n')

    def test_functions_break_continue_nested_and_array(self):
        fn='<function name="f" params="" returns="u64"><array name="a" values="5,6,7"/><let name="s" value="0"/><for name="i" from="0" to="2"><if test="i == 1"><continue/></if><for name="j" from="1" to="2"><set name="s" value="s+a[i]"/><break/></for></for><return value="s"/></function>'
        self.run_native(program('<print value="f()"/>',fn),b'12\n')
        self.run_native(program('<let name="s" value="0"/><for name="i" from="1" to="4"><if test="i == 2"><continue/></if><if test="i == 4"><break/></if><set name="s" value="s+i"/></for><print value="s"/>'),b'4\n')

    def test_negative_and_resource_bounds(self):
        cases=[
            '<for name="i" from="5" to="1"/>',
            '<for name="i" from="-1" to="2"/>',
            '<for name="i" from="0" to="18446744073709551616"/>',
            '<for name="i" from="0" to="n"/>',
            '<for name="i" from="0" to="1"><let name="i" value="2"/></for>',
            '<for name="i" from="0" to="1"/><print value="i"/>',
            '<repeat times="2" name="i" from="1"/>',
            '<array name="a" values=""/>',
            '<array name="a" values="1,2,"/>',
            '<array name="a" values="1+2"/>',
            '<array name="a" values="1" length="1"/>',
            '<array name="a" type="u32" values="4294967296"/>',
            '<array name="a" type="u64" values="-1"/>',
            '<array name="a" values="18446744073709551616"/>',
            '<array name="a" values="'+','.join(['1']*65537)+'"/>',
            '<array name="a" type="u64"/>',
        ]
        for body in cases:
            with self.subTest(body=body),self.assertRaises(CompileError):
                compile_html(program(body+'<print>done</print>'),target='linux')
        # The 64-iteration loop cap and the 20,000-step budget are lifted on
        # Linux and timed Ring3; the ring0 kernel target still refuses both.
        lifted = (
            '<for name="i" from="0" to="64"/>',
            '<for name="i" from="1" to="64"><for name="j" from="1" to="64">'
            '<for name="k" from="1" to="64"/></for></for>',
        )
        for body in lifted:
            with self.subTest(body=body, target='kernel'),self.assertRaises(CompileError):
                compile_html('<kernel><onboot>'+body+'<print>done</print></onboot></kernel>',
                             target='kernel')
            compile_html(program(body+'<print>done</print>'),target='linux')
            compile_html(program(body+'<print>done</print><halt/>'),target='user')
        for source in ('<program><print>hi</print><main><print>bye</print></main></program>',
            '<program><main><print>hi</print></main><print>bye</print></program>',
            '<program><print>hi</print><halt/><print>bye</print></program>',
            '<program><print>hi</print><function name="f" params="" returns="u64"><return value="0"/></function></program>',
            '<program><function name="f" params="" returns="u64"><return value="0"/></function><print>hi</print></program>',
            '<kernel><print>hi</print></kernel>'):
            with self.subTest(source=source),self.assertRaises(CompileError):
                compile_html(source,target='linux')
        # Timed Ring3 streams reports (owner decision 2026-12-31); only the
        # untimed browser guest keeps the 8-report static budget.
        nine=program('<for name="i" from="1" to="8"><print value="i"/></for><print value="0"/><halt/>')
        compile_html(nine,target='user')
        from compiler.numeric_types import check_untimed_user
        with self.assertRaisesRegex(CompileError,'8 syscall'):
            check_untimed_user(nine)
        with self.assertRaises(CompileError):
            compile_html('<program><print value="1"/></program>',target='user')

    def test_metadata(self):
        tags=describe()['tags']
        self.assertEqual(tags['for']['required_attributes'],['from','name','to'])
        self.assertIn('for',tags['break']['parents'])
        self.assertIn('program',tags['print']['parents'])
        self.assertEqual(tags['array']['required_attributes'],['name'])


if __name__=='__main__':
    unittest.main()
