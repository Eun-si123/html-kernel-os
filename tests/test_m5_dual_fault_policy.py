"""M5 dual-runtime CPL3 exception classification under native UBSan O0/O3.

The dual build (`boot/user_dual.c`) does not link `user_fault_policy.c`; its
architected #GP error-word and no-error-code vector classification comes from
the header-inline predicate in `boot/user_dual_policy.h`. This compiles the
host oracle at both optimization levels with undefined-behavior traps.
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DualFaultPolicyTests(unittest.TestCase):
    def test_dual_cpl3_exception_classification_ubsan_O0_O3(self) -> None:
        with tempfile.TemporaryDirectory(prefix="htmlk-dual-policy-") as folder:
            for opt in ("-O0", "-O3"):
                exe = Path(folder) / (opt + ".exe")
                subprocess.run(
                    ["gcc", "-std=c11", opt, "-fsanitize=undefined",
                     "-fno-sanitize-recover=all", "-Wall", "-Wextra",
                     "-Werror", "-I", str(ROOT / "boot"),
                     str(ROOT / "tests/native/test_m5_dual_policy.c"),
                     "-o", str(exe)],
                    check=True, timeout=25)
                result = subprocess.run([str(exe)], capture_output=True,
                                        text=True, check=True, timeout=10)
                self.assertEqual(result.stdout,
                                 "M5 DUAL USER FAULT CLASSIFICATION PASS\n")


if __name__ == "__main__":
    unittest.main()
