"""M3 bounded kernel heap over a kernel virtual window: host C11 oracle.

Compiles boot/kernel_heap.c with boot/kernel_vm.c over a real page-aligned
16-page host arena plus a real mapped 16-page window and a real 512-entry page
table, together with the exact scenario the native QEMU probe runs, at -O0 and
-O3 under UBSan and ASan.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "boot/page_pool.c",
    "boot/frame_owner.c",
    "boot/kernel_vm.c",
    "boot/kernel_heap.c",
    "boot/kernel_handle_pool.c",
    "boot/kernel_job_queue.c",
    "boot/kernel_heap_selftest.c",
    "tests/native/test_kernel_heap_vm.c",
)


@unittest.skipUnless(shutil.which("gcc"), "GCC unavailable; native CI is mandatory")
class KernelHeapVmTests(unittest.TestCase):
    def test_window_mapping_unmapping_ownership_and_leak(self):
        for optimize in ("-O0", "-O3"):
            with self.subTest(optimize=optimize):
                with tempfile.TemporaryDirectory(prefix="htmlk-heap-vm-") as work:
                    binary = Path(work) / "kernel-heap-vm"
                    build = subprocess.run(
                        ["gcc", "-std=c11", optimize, "-Wall", "-Wextra",
                         "-Werror", "-fsanitize=undefined,address",
                         "-fno-sanitize-recover=all",
                         "-I", str(ROOT / "boot"),
                         *[str(ROOT / source) for source in SOURCES],
                         "-o", str(binary)],
                        capture_output=True, text=True, timeout=60,
                    )
                    self.assertEqual(build.returncode, 0, build.stderr)
                    run = subprocess.run(
                        [str(binary)], capture_output=True, text=True, timeout=120)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(
                        run.stdout, "M3 KERNEL HEAP VM HOST CONTRACT PASS\n")
                    self.assertFalse(run.stderr)


if __name__ == "__main__":
    unittest.main()
