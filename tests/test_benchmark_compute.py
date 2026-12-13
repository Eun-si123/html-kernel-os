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

    def test_new_workload_reference_and_group_boundaries(self):
        for name, expected in (("branch",16332692676644036005), ("array",3153664568040185299), ("calls",14315735986755901996)):
            with self.subTest(name=name):
                self.assertEqual(bench.oracle(20261212,50000,name),expected)
                text=(bench.FIX/f'{name}.html').read_text()
                helpers=('step',) if name=='calls' else ()
                self.assertGreater(len(bench.function_bytes(text,helpers=helpers)),0)
        text=(bench.FIX/'calls.html').read_text()
        with self.assertRaises(ValueError): bench.function_bytes(text)
        bad=text.replace('(a ^ b) * 3 + 11400714819323198485','a / b')
        with self.assertRaisesRegex(RuntimeError,'outside code or data'):
            bench.function_bytes(bad,helpers=('step',))
        with self.assertRaises(ValueError): bench.run(17,3,42,False,'missing')

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy')), 'native toolchain unavailable')
    def test_new_workload_real_execution(self):
        for name in ('branch','array','calls','compound'):
            with self.subTest(name=name):
                result=bench.run(17,3,42,False,name)
                self.assertEqual(result['workload'],name)
                self.assertEqual(result['checksum'],bench.oracle(42,17,name))
                self.assertEqual(set(result['backends']),{'direct','gcc'})

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy')), 'native toolchain unavailable')
    def test_actual_two_backend_execution(self):
        result=bench.run(17,3,42,False)
        self.assertEqual(result['checksum'],bench.oracle(42,17))
        self.assertEqual(set(result['backends']),{'direct','gcc'})
        for data in result['backends'].values():
            self.assertEqual(len(data['samples']),3)

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy','g++','rustc')), 'optional reference tools unavailable')
    def test_actual_four_backend_execution(self):
        for name in bench.WORKLOADS:
            with self.subTest(name=name):
                result=bench.run(17,3,bench.MASK,True,name)
                self.assertEqual(result['checksum'],bench.oracle(bench.MASK,17,name))
                self.assertEqual(set(result['backends']),{'direct','gcc','g++','rustc'})
