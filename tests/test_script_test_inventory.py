"""Every scripts/test_*.py is reachable from CI or declared manual.

CI runs two kinds of checks from ``scripts/``:

  * unittest modules, through ``python -m unittest discover -s scripts -p 'test_*.py'``
    in the full-validation job, and
  * standalone scripts, named one by one in ``.github/workflows/ci.yml``.

A standalone script that is neither a unittest module nor named in the workflow
is an orphan: nothing runs it, so nothing notices when it breaks. This test
fails when an orphan appears, and when a manual-only entry stops being
manual-only (the allowlist is only for checks a CI runner cannot provide, such
as a real Chromium/Pyodide browser or a QEMU guest with extra tools).
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"

# Standalone scripts that stay out of CI on purpose, with the runner they need.
MANUAL = {
    "test_browser_compiler_real.py": "needs a real Chromium/Pyodide browser session",
    "test_browser_hkex_cpu.py": "optional local CPU oracle, run by the browser backend tests on demand",
    "test_browser_hkex_qemu.py": "needs a browser-built image plus a real QEMU guest",
    "test_m5_dual_console.py": "long real-COM1 dual-image QEMU boot, kept as a local proof",
    "test_m5_dual_hkex.py": "long real QEMU dual-HKEX boot, kept as a local proof",
    "test_m5_fxstate.py": "long real QEMU x87/SSE/FS/GS context proof, kept local",
    "test_m5_runtime_lifecycle.py": "long real QEMU Ring3 lifecycle proof, kept local",
    "test_native_frame_order.py": "frame-order differential, run beside the fuzz check locally",
    "test_native_fuzz.py": "random differential fuzz, run locally before an N2 slice merges",
}


def is_unittest_module(text: str) -> bool:
    """True when unittest discovery will import and run this module's tests."""
    return "unittest.TestCase" in text


def classify(scripts: Path, workflow_text: str, manual: dict[str, str]) -> dict[str, list[str]]:
    """Sort every scripts/test_*.py into unittest, named-in-CI, manual or orphan."""
    groups: dict[str, list[str]] = {"unittest": [], "named": [], "manual": [], "orphan": []}
    for path in sorted(scripts.glob("test_*.py")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if is_unittest_module(text):
            groups["unittest"].append(path.name)
        elif path.name in workflow_text:
            groups["named"].append(path.name)
        elif path.name in manual:
            groups["manual"].append(path.name)
        else:
            groups["orphan"].append(path.name)
    return groups


class ScriptTestInventoryTests(unittest.TestCase):
    def test_no_script_test_is_an_orphan(self) -> None:
        groups = classify(ROOT / "scripts", WORKFLOW.read_text(encoding="utf-8"), MANUAL)
        self.assertEqual(groups["orphan"], [],
                         "scripts/test_*.py neither unittest-discovered nor named in ci.yml")
        self.assertGreater(len(groups["unittest"]), 0)
        self.assertGreater(len(groups["named"]), 0)

    def test_manual_entries_still_exist_and_are_still_standalone(self) -> None:
        workflow_text = WORKFLOW.read_text(encoding="utf-8")
        groups = classify(ROOT / "scripts", workflow_text, MANUAL)
        for name in MANUAL:
            with self.subTest(name=name):
                path = ROOT / "scripts" / name
                self.assertTrue(path.exists(), "manual entry no longer exists")
                self.assertNotIn(name, groups["unittest"],
                                 "entry became a unittest module; drop it from MANUAL")
                self.assertNotIn(name, groups["named"],
                                 "entry is now named in ci.yml; drop it from MANUAL")

    def test_an_orphan_is_reported(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            scripts = Path(directory)
            (scripts / "test_orphan.py").write_text("print('standalone')\n", encoding="utf-8")
            (scripts / "test_unit.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    pass\n", encoding="utf-8")
            (scripts / "test_named.py").write_text("print('named')\n", encoding="utf-8")
            groups = classify(scripts, "run test_named.py", {})
            self.assertEqual(groups["orphan"], ["test_orphan.py"])
            self.assertEqual(groups["unittest"], ["test_unit.py"])
            self.assertEqual(groups["named"], ["test_named.py"])

    def test_every_named_script_is_a_real_file(self) -> None:
        workflow_text = WORKFLOW.read_text(encoding="utf-8")
        named = set(re.findall(r"scripts/(test_[a-z0-9_]+\.py)", workflow_text))
        for name in sorted(named):
            with self.subTest(name=name):
                self.assertTrue((ROOT / "scripts" / name).exists(),
                                "ci.yml names a script that does not exist")


if __name__ == "__main__":
    unittest.main()
