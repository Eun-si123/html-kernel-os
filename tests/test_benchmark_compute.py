"""Function extraction correctness, not timing thresholds."""
import platform
import shutil
import sys
import unittest
from scripts import benchmark_compute as bench

HOST = sys.platform == 'linux' and platform.machine() == 'x86_64'


class ComputeBenchmarkTests(unittest.TestCase):
    def test_reference_known_checksum(self):
        self.assertEqual(bench.oracle(20261212,50000),14014068777135859040)
        self.assertEqual(bench.oracle(42,0),42)

    def test_exact_function_bytes_and_refusal(self):
        source=(bench.FIX/'mix.html').read_text()
        self.assertEqual(bench.function_bytes(source),bench.function_bytes(source))
        self.assertGreater(len(bench.function_bytes(source)),0)
        fault='<program><function name="mix" params="x:u64" returns="u64"><return value="10 / x"/></function><main><print value="mix(1)"/></main></program>'
        with self.assertRaisesRegex(RuntimeError,'outside code or data'):
            bench.function_bytes(fault)
        mismatch='<program><function name="mix" params="x:u32" returns="u32"><return value="x"/></function><main><print value="mix(u32(1))"/></main></program>'
        with self.assertRaisesRegex(ValueError,'ABI'):
            bench.function_bytes(mismatch)

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy')), 'native toolchain unavailable')
    def test_actual_two_backend_execution(self):
        result=bench.run(17,3,42,False)
        self.assertEqual(result['checksum'],bench.oracle(42,17))
        self.assertEqual(set(result['backends']),{'direct','gcc'})
        for data in result['backends'].values():
            self.assertEqual(len(data['samples']),3)

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy','g++','rustc')), 'optional reference tools unavailable')
    def test_actual_four_backend_execution(self):
        result=bench.run(17,3,bench.MASK,True)
        self.assertEqual(result['checksum'],bench.oracle(bench.MASK,17))
        self.assertEqual(set(result['backends']),{'direct','gcc','g++','rustc'})
