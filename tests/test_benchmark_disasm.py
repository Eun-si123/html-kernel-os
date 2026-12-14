"""Static instruction-count gate for the four-backend disassembly comparison."""
import shutil
import unittest

from scripts import bench_disasm
from tests.test_algorithm_examples import HOST

TOOLS = ('gcc', 'g++', 'rustc', 'nm', 'objdump')


class DisassemblyTests(unittest.TestCase):
    @unittest.skipUnless(HOST and all(shutil.which(tool) for tool in TOOLS),
                         'requires x86-64 Linux with GCC, G++ and rustc')
    def test_single_kernel_counts(self):
        report = bench_disasm.run(['branch'])
        row = report['workloads']['branch']
        self.assertEqual(set(row['backends']), {'direct', 'gcc', 'g++', 'rustc'})
        direct = row['backends']['direct']
        self.assertEqual(direct['function_bytes'], row['native_function_bytes'])
        for kind, counts in row['backends'].items():
            with self.subTest(backend=kind):
                self.assertGreater(counts['instructions'], 0)
                self.assertGreater(counts['function_bytes'], 0)
                self.assertEqual(counts['loads'] + counts['stores'], counts['memory_operands'])
        # N2.11 removed the frame from this leaf function (N2.11), so the direct
        # emitter now reaches the same zero stack operands as the compilers.
        self.assertEqual(direct['stack_operands'], 0)
        for kind in ('gcc', 'g++'):
            self.assertEqual(row['backends'][kind]['stack_operands'], 0)

    def test_unknown_workload_is_rejected(self):
        with self.assertRaises(Exception):
            bench_disasm.run(['not-a-workload'])
