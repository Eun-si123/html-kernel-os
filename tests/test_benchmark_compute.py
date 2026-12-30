"""Function extraction correctness, not timing thresholds."""
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from compiler.native_x86 import compile_source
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

    def test_extended_workload_oracles_and_guarded_extraction(self):
        self.assertEqual(bench.oracle(20261212,50000,'dyn-array'),380356584773082817)
        self.assertEqual(bench.oracle(20261212,50000,'noninline'),14315735986755901996)
        # The stream oracle simulates the 1024-byte fill per call, so its
        # reference vector is pinned at 500 calls to keep the suite fast.
        self.assertEqual(bench.oracle(20261212,500,'stream'),18160992631899531996)
        for name in ('dyn-array','noninline','stream'):
            with self.subTest(name=name):
                text=(bench.FIX/f'{name}.html').read_text()
                helpers=bench.WORKLOAD_HELPERS.get(name,())
                external=bench.WORKLOAD_EXTERNAL.get(name,())
                exact=bench.function_bytes(text,helpers=helpers,external_helpers=external)
                self.assertEqual(exact,bench.function_bytes(text,helpers=helpers,external_helpers=external))
                self.assertGreater(len(exact),0)
                if not external:
                    self.assertEqual(bench.function_bytes(text,helpers=helpers),exact)
        guarded=(bench.FIX/'dyn-array.html').read_text()
        # The guarded kernel really references the bounds helper: without the
        # allowlist the extraction still refuses, and only that one name is valid.
        if bench.WORKLOAD_EXTERNAL['dyn-array']==('fault_array_bounds',):
            with self.assertRaisesRegex(RuntimeError,'outside code or data'):
                bench.function_bytes(guarded)
        with self.assertRaisesRegex(ValueError,'not allowlisted'):
            bench.function_bytes(guarded,external_helpers=('fault_stack_overflow',))
        # Allowlisting the bounds helper does not permit any other outside target.
        mixed=guarded.replace('<return value="v"/>','<return value="v / x"/>')
        self.assertNotEqual(mixed,guarded)
        with self.assertRaisesRegex(RuntimeError,'outside code or data'):
            bench.function_bytes(mixed,external_helpers=('fault_array_bounds',))

    @unittest.skipUnless(HOST,'requires x86-64 Linux')
    def test_guarded_kernel_traps_out_of_range_index(self):
        source=('<program><function name="mix" params="x:u64" returns="u64">'
                '<array name="a" type="u64" length="64"/>'
                '<store name="a" index="x" value="7"/>'
                '<return value="a[x]"/></function>'
                '<main><print value="mix(64)"/><halt/></main></program>')
        self.assertGreater(len(bench.function_bytes(source,external_helpers=('fault_array_bounds',))),0)
        with self.assertRaisesRegex(RuntimeError,'outside code or data'):
            bench.function_bytes(source)
        with tempfile.TemporaryDirectory(prefix='htmlk-guard-') as temp:
            image=Path(temp)/'bounds.elf'
            compile_source(source).write(image)
            result=subprocess.run([str(image)],capture_output=True,timeout=30)
        self.assertEqual(result.returncode,66)
        self.assertEqual(result.stderr,b'HTMLK_ARRAY_BOUNDS\n')

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy')), 'native toolchain unavailable')
    def test_new_workload_real_execution(self):
        for name in ('branch','array','calls','compound'):
            with self.subTest(name=name):
                result=bench.run(17,3,42,False,name)
                self.assertEqual(result['workload'],name)
                self.assertEqual(result['checksum'],bench.oracle(42,17,name))
                self.assertEqual(set(result['backends']),{'direct','gcc'})

    @unittest.skipUnless(HOST and all(shutil.which(x) for x in ('gcc','objcopy')), 'native toolchain unavailable')
    def test_extended_workload_real_execution(self):
        for name in ('dyn-array','noninline','stream'):
            with self.subTest(name=name):
                result=bench.run(17,3,42,False,name)
                self.assertEqual(result['workload'],name)
                self.assertEqual(result['checksum'],bench.oracle(42,17,name))
                self.assertEqual(result['external_helpers'],list(bench.WORKLOAD_EXTERNAL.get(name,())))
                self.assertTrue(result['workload_description'])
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
