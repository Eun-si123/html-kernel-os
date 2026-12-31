"""M5-F3: shared HTML grammar, streaming reports and loop expansion."""
from __future__ import annotations
from pathlib import Path
import unittest

from compiler.htmlk import compile_html
from compiler.language import CompileError

ROOT=Path(__file__).resolve().parents[1]
SOURCE=(ROOT/'examples/user-programs/html-multireport.html').read_text()


class HtmlUserMultiReportTests(unittest.TestCase):
    def test_repeated_text_and_numeric_final_report_compile(self):
        generated=compile_html(SOURCE,target='user')
        self.assertIn('htmlk_loop_0',generated)
        self.assertIn('htmlk_user_call_text',generated)
        self.assertIn('UINT64_C(2026)',generated)
        self.assertIn('htmlk_user_call(UINT64_C(1), UINT64_C(0))',generated)
        self.assertNotIn('outb',generated)
        self.assertEqual(generated,compile_html(SOURCE,target='user'))

    def test_bounded_if_else_and_while_reports(self):
        original=SOURCE.replace('<repeat times="2"><print>tick</print></repeat>',
            '<if test="1 == 1"><print>yes</print><else><print>no</print></else></if>'
            '<while test="1 == 1" max="3"><print>go</print><break/></while>')
        output=compile_html(original,target='user')
        self.assertIn('htmlk_user_call_text',output)
        self.assertIn('if (',output)
        self.assertIn('for (',output)

    def test_final_report_contract_still_refuses_a_missing_final_print(self):
        samples=[
          SOURCE.replace('<print value="2026"/>',
                         '<repeat times="2"><print value="2026"/></repeat>'),
          SOURCE.replace('<print value="2026"/>',
                         '<if test="1 == 1"><print value="2026"/></if>'),
          SOURCE.replace('<print value="2026"/>',''),
        ]
        for sample in samples:
            with self.subTest(sample=sample[-130:]):
                with self.assertRaises(CompileError):compile_html(sample,target='user')

    def test_reports_stream_on_ring3_and_stay_eight_in_the_browser(self):
        # Owner decision 2026-12-31: the mandatory x2APIC CPU-time limit bounds
        # a Ring3 run, so the report count is not capped there; the untimed
        # browser guest keeps the 8-report static budget.
        from compiler.numeric_types import check_untimed_user
        content=SOURCE.replace('times="2"','times="7"')
        self.assertIn('htmlk_user_call_text',compile_html(content,target='user'))
        check_untimed_user(content)
        for times in ('8','64','100000'):
            many=content.replace('times="7"',f'times="{times}"')
            self.assertIn('htmlk_user_call_text',compile_html(many,target='user'))
            with self.assertRaises(CompileError):
                check_untimed_user(many)

if __name__=='__main__':unittest.main()
