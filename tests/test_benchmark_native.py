"""Correctness gates for the exploratory N5 benchmark, never timing thresholds."""
import shutil
import subprocess
import unittest

from scripts import benchmark_native as bench
from tests.test_algorithm_examples import HOST


class BenchmarkTests(unittest.TestCase):
    def test_wrong_output_stderr_and_exit_fail_closed(self):
        for code, stdout, stderr in [(0,b'wrong',b''), (0,b'ok',b'warning'), (1,b'ok',b'')]:
            with self.subTest(code=code, stdout=stdout, stderr=stderr):
                with self.assertRaises(RuntimeError):
                    bench.check_output(subprocess.CompletedProcess([],code,stdout,stderr),b'ok')
        bench.check_output(subprocess.CompletedProcess([],0,b'ok',b''),b'ok')

    def test_statistics_preserve_all_observations(self):
        self.assertEqual(bench.stats([7,2,5]), {'median_ns':5,'min_ns':2,'max_ns':7,'samples_ns':[7,2,5]})

    def test_every_program_has_independent_references(self):
        self.assertEqual(set(bench.REFS), set(bench.cases()))
        for name, (cpp, rust) in bench.REFS.items():
            with self.subTest(program=name):
                self.assertTrue(cpp.is_file(), cpp)
                self.assertTrue(rust.is_file(), rust)

    @unittest.skipUnless(HOST and shutil.which('gcc'), 'requires x86-64 Linux and GCC')
    def test_short_real_run(self):
        report = bench.run(1,4,118,False)
        self.assertEqual(set(report['cases']), set(bench.cases()))
        self.assertEqual(report['runs'],4)
        self.assertEqual(report['schema'],3)
        self.assertEqual(len(report['cases']),14)
        for name, case in report['cases'].items():
            self.assertEqual(case['oracle_stdout_sha256'],bench.digest(bench.cases()[name]))
            self.assertEqual(set(case['backends']),{'direct','gcc'})
            for row in case['backends'].values():
                self.assertEqual(len(row['build']['samples_ns']),1)
                self.assertEqual(len(row['run']['samples_ns']),4)
                self.assertGreater(row['artifact_bytes'],0)
                self.assertGreater(row['text_bytes'],0)
                self.assertEqual(len(row['child_cpu']['samples_ns']),4)
                self.assertIsNone(row['reference'])

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','g++','rustc','objcopy')),
                         'optional independent compilers unavailable')
    def test_independent_references(self):
        report=bench.run(1,4,118,True)
        for name, case in report['cases'].items():
            with self.subTest(program=name):
                self.assertEqual(set(case['backends']),{'direct','gcc','g++','rustc'})
                self.assertEqual(case['backends']['g++']['reference'],bench.REFS[name][0].relative_to(bench.ROOT).as_posix())
                self.assertEqual(case['backends']['rustc']['reference'],bench.REFS[name][1].relative_to(bench.ROOT).as_posix())
