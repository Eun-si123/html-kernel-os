"""Transactional resident process frame ownership on real backing arrays."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class UserSpaceTests(unittest.TestCase):
    def test_transaction_and_retirement(self):
        with tempfile.TemporaryDirectory(prefix="htmlk-user-space-") as tmp:
            for opt in ("-O0", "-O3"):
                with self.subTest(opt=opt):
                    exe = Path(tmp) / ("spaces" + opt)
                    subprocess.run(["gcc", "-std=c11", opt, "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-fno-sanitize-recover=all", "-I", str(ROOT/"boot"),
                        str(ROOT/"boot/frame_owner.c"), str(ROOT/"boot/user_space.c"),
                        str(ROOT/"tests/native/test_user_space.c"), "-o", str(exe)],
                        check=True, timeout=30)
                    result = subprocess.run([str(exe)], check=True, capture_output=True,
                                            text=True, timeout=10)
                    self.assertEqual(result.stdout, "USER SPACE TRANSACTION/OWNERSHIP/SCRUB/REUSE PASS\n")
