"""Correctness and fail-closed gates for the whole-program Linux benchmark harness; never timing thresholds."""
import io
import json
import platform
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import benchmark_linux as bench

HOST = sys.platform == "linux" and platform.machine() == "x86_64"


class BenchmarkLinuxTests(unittest.TestCase):
    def test_reference_oracles_are_pinned(self):
        self.assertEqual(bench.oracle("bytes-upper-loop"), b"65\n80\n")
        fizz = bench.oracle("fizzbuzz")
        self.assertEqual(len(fizz), 6274073)
        self.assertEqual(bench.digest(fizz), "95195a65da8ddd2b9147e90a13efc6bade06c20a7c64a41b247d23a487e14d06")
        self.assertTrue(fizz.startswith(b"1\n2\nFizz\n4\nBuzz\nFizz\n7\n"))
        text = bench.wordcount_text(23068672)
        self.assertEqual(len(text), 23068672)
        self.assertEqual(bench.digest(text), "4a26a79b1b74577f4333a9209fb14b81d089e969edea8f16fccca4f8090dd466")
        self.assertEqual(bench.oracle("wordcount", text), b"4352580\n18716093\n")
        self.assertEqual(bench.oracle("sieve", bench.sieve_input(100)), b"25\n1060\n")
        self.assertEqual(bench.oracle("sieve", bench.sieve_input(1000)), b"168\n76127\n")
        self.assertEqual(bench.oracle("sieve", bench.sieve_input(10000)), b"1229\n5736396\n")
        self.assertEqual(bench.tiny_cpu_input(1), b"20 1\n")
        self.assertEqual(bench.oracle("tiny-cpu", bench.tiny_cpu_input(1)),
                         b"0\n10\n10\n2\n1\n0\n1\n" + b"1\n" + b"0\n" * 14 + b"1\n")
        self.assertEqual(bench.oracle("tiny-cpu", bench.tiny_cpu_input(3)),
                         b"0\n18\n10\n4\n6\n0\n1\n" + b"6\n" + b"0\n" * 14 + b"3\n")
        self.assertEqual(bench.oracle("tiny-cpu", bench.tiny_cpu_input(1000)),
                         b"0\n4006\n10\n1001\n500500\n0\n1\n" + b"500500\n" + b"0\n" * 14 + b"1000\n")

    def test_wordcount_generator_is_deterministic_and_bounded(self):
        small = bench.wordcount_text(1024)
        self.assertEqual(len(small), 1024)
        self.assertEqual(small, bench.wordcount_text(1024))
        self.assertTrue(small.startswith(
            b"alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu\nnu "))
        for bad in (1023, bench.MAX_WORDCOUNT_BYTES + 1, True, 1.5, "1024"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bench.wordcount_text(bad)

    def test_sieve_generator_is_deterministic_and_bounded(self):
        self.assertEqual(bench.sieve_input(100), b"100\n")
        self.assertEqual(bench.sieve_input(bench.MAX_SIEVE_N),
                         f"{bench.MAX_SIEVE_N}\n".encode("ascii"))
        for bad in (1, bench.MAX_SIEVE_N + 1, True, 1.5, "100"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bench.sieve_input(bad)

    def test_tiny_cpu_generator_is_deterministic_and_bounded(self):
        self.assertEqual(bench.tiny_cpu_input(1), b"20 1\n")
        self.assertEqual(bench.tiny_cpu_input(1000), b"4016 1000\n")
        self.assertEqual(bench.tiny_cpu_input(bench.MAX_TINY_CPU_LIMIT),
                         f"{bench.MAX_TINY_CPU_LIMIT * 4 + 16} {bench.MAX_TINY_CPU_LIMIT}\n".encode("ascii"))
        for bad in (0, bench.MAX_TINY_CPU_LIMIT + 1, True, 1.5, "100"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bench.tiny_cpu_input(bad)

    def test_tiny_cpu_reference_stops_at_the_fuel_bound(self):
        # Ten fetched instructions on a limit-5 guest: the guest cannot halt inside the budget.
        out = bench.tiny_cpu_reference(10, 5).split()
        self.assertEqual(out[:3], [b"4", b"10", b"6"])
        self.assertEqual(len(out), 23)

    def test_oracle_rejects_unknown_workload_and_bad_input(self):
        with self.assertRaises(ValueError):
            bench.oracle("missing")
        with self.assertRaises(ValueError):
            bench.oracle("bytes-upper-loop", b"x")
        with self.assertRaises(ValueError):
            bench.oracle("wordcount")
        with self.assertRaises(ValueError):
            bench.oracle("sieve")
        for bad in (b"abc\n", b"1\n", f"{bench.MAX_SIEVE_N + 1}\n".encode("ascii"), b"\xff\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bench.oracle("sieve", bad)
        with self.assertRaises(ValueError):
            bench.oracle("tiny-cpu")
        for bad in (b"abc\n", b"20\n", b"0 5\n", b"20 0\n", b"1 2 3\n",
                    f"20 {bench.MAX_TINY_CPU_LIMIT + 1}\n".encode("ascii"), b"\xff\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bench.oracle("tiny-cpu", bad)

    def test_check_output_fails_closed_on_mismatch_stderr_or_exit(self):
        for code, stdout, stderr in [(0, b"wrong", b""), (0, b"ok", b"warning"), (1, b"ok", b"")]:
            with self.subTest(code=code, stdout=stdout, stderr=stderr):
                with self.assertRaises(RuntimeError):
                    bench.check_output(subprocess.CompletedProcess([], code, stdout, stderr), b"ok", "case")
        bench.check_output(subprocess.CompletedProcess([], 0, b"ok", b""), b"ok", "case")

    def test_parameter_bounds_are_enforced(self):
        good = dict(trials=3, warmups=0, seed=0, timeout_s=1, wordcount_bytes=bench.MIN_WORDCOUNT_BYTES,
                    order="abba", workloads=["bytes-upper-loop"], sieve_n=bench.MIN_SIEVE_N,
                    tiny_cpu_limit=bench.MIN_TINY_CPU_LIMIT)
        self.assertEqual(bench.validate_parameters(**good), ["bytes-upper-loop"])
        bad_changes = [
            {"trials": 2}, {"trials": 52}, {"trials": True},
            {"warmups": -1}, {"warmups": 11},
            {"seed": -1}, {"seed": 1 << 64},
            {"timeout_s": 0}, {"timeout_s": 121},
            {"wordcount_bytes": 1023}, {"wordcount_bytes": bench.MAX_WORDCOUNT_BYTES + 1},
            {"sieve_n": 1}, {"sieve_n": bench.MAX_SIEVE_N + 1}, {"sieve_n": True}, {"sieve_n": 1.5},
            {"tiny_cpu_limit": 0}, {"tiny_cpu_limit": bench.MAX_TINY_CPU_LIMIT + 1},
            {"tiny_cpu_limit": True}, {"tiny_cpu_limit": 1.5},
            {"order": "random"},
            {"workloads": []}, {"workloads": ["bytes-upper-loop", "bytes-upper-loop"]},
            {"workloads": ["missing"]},
        ]
        for change in bad_changes:
            args = dict(good)
            args.update(change)
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    bench.validate_parameters(**args)

    def test_stats_keys_carry_the_measured_unit(self):
        self.assertEqual(set(bench.stats([10, 20, 30])),
                         {"median_ns", "min_ns", "max_ns", "samples_ns"})
        self.assertEqual(bench.stats([10, 20, 30], "kib"),
                         {"median_kib": 20, "min_kib": 10, "max_kib": 30, "samples_kib": [10, 20, 30]})

    def test_abba_and_seeded_shuffle_schedules(self):
        kinds = ["direct", "gcc", "g++"]
        abba = bench.order_schedule(kinds, 4, "abba")
        self.assertEqual(abba, [kinds, kinds[::-1], kinds, kinds[::-1]])
        first = bench.order_schedule(kinds, 9, "shuffle", random.Random(118))
        second = bench.order_schedule(kinds, 9, "shuffle", random.Random(118))
        other = bench.order_schedule(kinds, 9, "shuffle", random.Random(119))
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        for row in first:
            self.assertEqual(sorted(row), sorted(kinds))
        self.assertEqual(bench.order_schedule(["direct", "gcc"], 2, "abba"),
                         [["direct", "gcc"], ["gcc", "direct"]])
        with self.assertRaises(ValueError):
            bench.order_schedule(kinds, 3, "shuffle")

    def test_output_path_guard_refuses_existing_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            fresh = work / "report.json"
            self.assertEqual(bench.guard_output_path(fresh), fresh)
            fresh.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                bench.guard_output_path(fresh)
            with self.assertRaises(ValueError):
                bench.guard_output_path(work / "missing-dir" / "report.json")
            link = work / "link.json"
            link.symlink_to(fresh)
            with self.assertRaises(ValueError):
                bench.guard_output_path(link)
            with mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as caught:
                    bench.main(["--out", str(fresh), "--htmlk-only", "--workloads", "bytes-upper-loop",
                                "--trials", "3", "--warmups", "0"])
            self.assertEqual(caught.exception.code, 2)
            self.assertEqual(fresh.read_text(encoding="utf-8"), "{}")
            unreached = work / "unreached.json"
            with mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    bench.main(["--out", str(unreached), "--trials", "2"])
            self.assertFalse(unreached.exists())

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_elf_text_bytes_parses_section_table(self):
        text = (bench.FIX / "bytes-upper-loop.html").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "direct"
            _ns, emitted, compile_ns = bench.build_direct(text, binary)
            self.assertGreater(emitted, 0)
            self.assertGreater(compile_ns, 0)
            # The direct image has no section table; its exact emitted length is the .text figure.
            self.assertIsNone(bench.elf_text_bytes(binary))
            strtab = b"\0.text\0.shstrtab\0"
            header = bytearray(64)
            header[:4] = b"\x7fELF"
            header[4] = 2
            header[5] = 1
            header[6] = 1
            struct.pack_into("<Q", header, 0x28, 64)
            struct.pack_into("<H", header, 0x3A, 64)
            struct.pack_into("<H", header, 0x3C, 3)
            struct.pack_into("<H", header, 0x3E, 2)
            text_section = bytearray(64)
            struct.pack_into("<I", text_section, 0, 1)
            struct.pack_into("<Q", text_section, 32, 123)
            str_section = bytearray(64)
            struct.pack_into("<I", str_section, 0, 7)
            struct.pack_into("<Q", str_section, 24, 256)
            synthetic = Path(directory) / "synthetic.elf"
            synthetic.write_bytes(bytes(header) + bytes(64) + bytes(text_section) + bytes(str_section) + strtab)
            self.assertEqual(bench.elf_text_bytes(synthetic), 123)
            wrong = Path(directory) / "not-elf"
            wrong.write_bytes(b"not an elf")
            self.assertIsNone(bench.elf_text_bytes(wrong))
            self.assertIsNone(bench.elf_text_bytes(Path(directory) / "missing"))

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_timed_run_enforces_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            sleeper = Path(directory) / "sleeper"
            sleeper.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
            sleeper.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                bench._run_quiet(sleeper, (), None, 1)

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_mismatched_oracle_rejects_run_without_timing(self):
        wrong = mock.Mock(side_effect=lambda name, stdin_bytes=None: b"definitely not the program output\n")
        with mock.patch.object(bench, "oracle", wrong):
            with self.assertRaisesRegex(RuntimeError, "differs from independent oracle"):
                bench.run(workloads=["bytes-upper-loop"], trials=3, warmups=0, seed=7,
                          order="abba", aa=False, htmlk_only=True,
                          wordcount_bytes=bench.MIN_WORDCOUNT_BYTES, timeout_s=10)

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_real_direct_run_reports_schema_and_aa_noise_floor(self):
        report = bench.run(workloads=["bytes-upper-loop", "wordcount"], trials=3, warmups=1, seed=11,
                           order="abba", aa=True, htmlk_only=True,
                           wordcount_bytes=65536, timeout_s=10)
        self.assertEqual(report["schema"], 2)
        self.assertTrue(report["aa_enabled"])
        self.assertTrue(report["htmlk_only"])
        self.assertEqual(set(report["cases"]), {"bytes-upper-loop", "wordcount"})
        self.assertEqual(report["cases"]["bytes-upper-loop"]["expected_stdout"]["sha256"],
                         bench.digest(b"65\n80\n"))
        for key in ("cpu", "kernel", "python", "affinity", "load_before", "load_after", "microcode"):
            self.assertIn(key, report["host"])
        self.assertIn("benchmarks/linux/bytes-upper-loop.html", report["source_sha256"])
        self.assertIn("compiler/native_x86.py", report["source_sha256"])
        self.assertIn("gcc", report["flags"])
        for name, case in report["cases"].items():
            with self.subTest(name=name):
                self.assertEqual(set(case["backends"]), {"direct"})
                row = case["backends"]["direct"]
                self.assertEqual(row["status"], "ok")
                self.assertEqual(len(row["run"]["samples_ns"]), 3)
                self.assertEqual(len(row["child_cpu"]["samples_ns"]), 3)
                self.assertGreater(row["text_bytes"], 0)
                self.assertEqual(row["text_bytes"], row["emitted_text_bytes"])
                self.assertGreater(row["compile_ns"], 0)
                self.assertLessEqual(row["compile_ns"], row["build_ns"])
                peak = row["peak_rss"]
                if peak is None:
                    self.assertIn("VmHWM sample", row["peak_rss_unavailable"])
                else:
                    self.assertEqual(set(peak), {"median_kib", "min_kib", "max_kib", "samples_kib"})
                    self.assertLessEqual(len(peak["samples_kib"]), bench.RSS_PROBES)
                    self.assertTrue(peak["samples_kib"])
                    self.assertGreater(peak["median_kib"], 0)
                    self.assertLessEqual(peak["min_kib"], peak["median_kib"])
                    self.assertLessEqual(peak["median_kib"], peak["max_kib"])
                self.assertEqual(case["ratios"], {})
                self.assertEqual(case["order_schedule"], [["direct"]] * 3)
                aa = case["aa"]
                self.assertEqual(set(aa["arms"]), {"direct_a", "direct_b"})
                self.assertEqual(len(aa["arms"]["direct_a"]["run"]["samples_ns"]), 3)
                self.assertEqual(len(aa["arms"]["direct_b"]["child_cpu"]["samples_ns"]), 3)
                self.assertGreater(aa["wall_median_ratio_a_over_b"], 0)
        wordcount = report["cases"]["wordcount"]
        self.assertEqual(wordcount["input"]["bytes"], 65536)
        expected = bench.oracle("wordcount", bench.wordcount_text(65536))
        self.assertEqual(wordcount["expected_stdout"]["sha256"], bench.digest(expected))

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_real_direct_sieve_run_matches_oracle(self):
        report = bench.run(workloads=["sieve"], trials=3, warmups=1, seed=5, order="abba",
                           aa=False, htmlk_only=True, sieve_n=10000, timeout_s=10)
        case = report["cases"]["sieve"]
        self.assertEqual(report["sieve_n"], 10000)
        self.assertEqual(case["input"]["bytes"], 6)
        self.assertEqual(case["input"]["generator"],
                         "sieve_input(n): decimal n followed by a newline")
        self.assertEqual(case["expected_stdout"]["sha256"], bench.digest(b"1229\n5736396\n"))
        row = case["backends"]["direct"]
        self.assertEqual(row["status"], "ok")
        self.assertGreater(row["text_bytes"], 0)
        self.assertEqual(len(row["run"]["samples_ns"]), 3)

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_real_direct_tiny_cpu_run_matches_oracle(self):
        report = bench.run(workloads=["tiny-cpu"], trials=3, warmups=1, seed=5, order="abba",
                           aa=False, htmlk_only=True, tiny_cpu_limit=1000, timeout_s=10)
        case = report["cases"]["tiny-cpu"]
        self.assertEqual(report["tiny_cpu_limit"], 1000)
        self.assertEqual(case["input"]["bytes"], len(b"4016 1000\n"))
        self.assertEqual(case["input"]["generator"],
                         "tiny_cpu_input(limit): interpreter fuel 4 * limit + 16, "
                         "a space, then the guest loop limit")
        self.assertEqual(case["expected_stdout"]["sha256"],
                         bench.digest(bench.oracle("tiny-cpu", b"4016 1000\n")))
        row = case["backends"]["direct"]
        self.assertEqual(row["status"], "ok")
        self.assertGreater(row["text_bytes"], 0)
        self.assertEqual(len(row["run"]["samples_ns"]), 3)

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_peak_rss_is_the_childs_own_resident_set_in_kib(self):
        # A sub-1 KB static ELF: its own resident high-water mark is a few dozen KiB, far
        # below the harness's own ~20 MB resident set, so a value polluted by the parent
        # (wait4 ru_maxrss) fails this check.
        report = bench.run(workloads=["bytes-upper-loop"], trials=3, warmups=0, seed=3,
                           order="abba", aa=False, htmlk_only=True, timeout_s=10)
        row = report["cases"]["bytes-upper-loop"]["backends"]["direct"]
        peak = row["peak_rss"]
        if peak is not None:
            self.assertLessEqual(len(peak["samples_kib"]), bench.RSS_PROBES)
            self.assertTrue(all(isinstance(value, int) and value > 0 for value in peak["samples_kib"]))
            self.assertLess(peak["max_kib"], 4096)
            self.assertLessEqual(peak["min_kib"], peak["max_kib"])
        else:
            self.assertIn("VmHWM sample", row["peak_rss_unavailable"])
        self.assertGreater(row["compile_ns"], 0)
        self.assertLessEqual(row["compile_ns"], row["build_ns"])

        # Repeat the probe: a sample taken before the child exec'd shows the harness's
        # shared mm (its own ~20 MB resident set), which this bound catches.
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "tiny-cpu-direct"
            bench.build_direct((bench.FIX / "tiny-cpu.html").read_text(encoding="utf-8"), binary)
            stdin_path = Path(directory) / "stdin.bin"
            stdin_path.write_bytes(bench.tiny_cpu_input(1_000_000))
            for _ in range(10):
                value = bench._peak_rss_probe(binary, (), stdin_path, 10)
                self.assertTrue(value is None or value < 4096, value)

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_peak_rss_probe_fails_closed_on_failure_and_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            failing = Path(directory) / "failing"
            failing.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
            failing.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "exit status 3"):
                bench._peak_rss_probe(failing, (), None, 5)
            sleeper = Path(directory) / "sleeper"
            sleeper.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
            sleeper.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                bench._peak_rss_probe(sleeper, (), None, 1)

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_reference_backends_degrade_honestly_or_match_oracle(self):
        report = bench.run(workloads=["bytes-upper-loop"], trials=3, warmups=1, seed=118,
                           order="abba", aa=False, htmlk_only=False,
                           wordcount_bytes=bench.MIN_WORDCOUNT_BYTES, timeout_s=20)
        case = report["cases"]["bytes-upper-loop"]
        self.assertEqual(case["expected_stdout"]["sha256"], bench.digest(b"65\n80\n"))
        for kind in ("gcc", "g++", "rustc"):
            tool = bench.TOOL_NAMES[kind]
            row = case["backends"][kind]
            with self.subTest(kind=kind):
                if not shutil.which(tool):
                    self.assertEqual(row["status"], "unavailable")
                    self.assertIn("not found on PATH", row["reason"])
                    self.assertEqual(report["backends"][kind]["status"], "unavailable")
                    self.assertNotIn(kind, case["ratios"])
                else:
                    self.assertEqual(row["status"], "ok", row)
                    self.assertEqual(len(row["run"]["samples_ns"]), 3)
                    self.assertGreater(row["text_bytes"], 0)
                    if row["peak_rss"] is not None:
                        self.assertGreater(row["peak_rss"]["median_kib"], 0)
                    if kind == "gcc":
                        self.assertGreater(row["compile_ns"], 0)
                        self.assertLessEqual(row["compile_ns"], row["build_ns"])
                    else:
                        self.assertIsNone(row["compile_ns"])
                    self.assertIn(kind, case["ratios"])
                    self.assertGreater(case["ratios"][kind]["wall_median_direct_over_ref"], 0)
                    self.assertEqual(report["backends"][kind]["status"], "available")
                    self.assertIn("version", report["backends"][kind])

    @unittest.skipUnless(HOST and shutil.which("gcc"), "requires GCC on PATH")
    def test_htmlk_only_never_invokes_reference_tools(self):
        report = bench.run(workloads=["bytes-upper-loop"], trials=3, warmups=0, htmlk_only=True, timeout_s=20)
        self.assertEqual(set(report["backends"]), {"direct"})
        self.assertEqual(set(report["cases"]["bytes-upper-loop"]["backends"]), {"direct"})

    @unittest.skipUnless(HOST, "requires x86-64 Linux")
    def test_cli_writes_new_json_report(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "report.json"
            command = [sys.executable, str(bench.ROOT / "scripts" / "benchmark_linux.py"),
                       "--htmlk-only", "--workloads", "bytes-upper-loop",
                       "--trials", "3", "--warmups", "0", "--out", str(out)]
            completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], 2)
            self.assertEqual(payload["cases"]["bytes-upper-loop"]["backends"]["direct"]["status"], "ok")
            again = subprocess.run(command, capture_output=True, text=True, timeout=60)
            self.assertEqual(again.returncode, 2)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8")), payload)
