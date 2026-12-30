"""CLI real native code execution and failure-path proof for human/agent users.

Two code generators are covered here, and they are not interchangeable:

* the default **generated-C** path (``compile_html`` + ``gcc``/``ld``), whose
  tests need a host C toolchain;
* ``--native``, the **direct x86-64** path (``compiler/native_x86.py``), which
  must produce a Linux ELF, a Ring3 ``HKEX`` image or a relocatable kernel
  object with no C compiler, assembler or linker involved (Issue #118
  N2/N3/N4) and must never silently fall back to C when it fails.

Every native test below runs with a **poisoned** ``PATH`` whose ``gcc``, ``ld``,
``readelf``, ``objdump`` and ``as`` write a marker and fail, so a successful
native build is evidence that the C path was not used, and a failed native
build is evidence that no C retry happened.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.native_x86 import compile_source, compile_user_source
from scripts.build_html_user_image import build as build_user_image

ROOT = Path(__file__).resolve().parents[1]
CMD = ROOT / "scripts/htmlk.py"
NATIVE_CLI = ROOT / "compiler/native_x86.py"
EXAMPLE = ROOT / "examples/human-agent-hello.html"
EXPECTED = b"3\n3\n3\n4294967296\n"
C_TOOLS = ("gcc", "cc", "ld", "readelf", "objdump", "as")


def cli(*args: str | Path, env: dict[str, str] | None = None):
    return subprocess.run([sys.executable, str(CMD), *map(str, args)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=45,
                          env={**os.environ, **env} if env else None)


def poisoned_toolchain(temp: Path) -> tuple[dict[str, str], Path]:
    """A PATH on which every C tool writes a marker and fails.

    Nothing else changes, so a command that still succeeds proves it never
    invoked one of them, whatever the host machine has installed.
    """
    trap = temp / "poisoned-toolchain"
    trap.mkdir()
    marker = temp / "c-toolchain-invoked.log"
    for name in C_TOOLS:
        script = trap / name
        script.write_text(f"#!/bin/sh\necho \"{name} $@\" >> {marker}\nexit 99\n")
        script.chmod(0o755)
    return {"PATH": str(trap)}, marker


class HtmlkDeveloperCliTests(unittest.TestCase):
    def test_run_real_linux_native_output(self):
        result = cli("run", EXAMPLE)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, EXPECTED, b""))

    def test_run_json_stable_source_semantics(self):
        result = cli("run", EXAMPLE, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["target"], "linux")
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["stdout"].encode(), EXPECTED)
        self.assertEqual(data["stderr"], "")
        self.assertEqual(data["generated_c_sha256"], hashlib.sha256(
            compile_html(EXAMPLE.read_text(), target="linux").encode()).hexdigest())

    def test_build_linux_produces_real_elf_and_reproducible_output(self):
        with tempfile.TemporaryDirectory() as temp:
            artifact = Path(temp) / "program"
            result = cli("build", EXAMPLE, "--target", "linux",
                         "--out", artifact, "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["sha256"], hashlib.sha256(
                artifact.read_bytes()).hexdigest())
            self.assertEqual(artifact.read_bytes()[:4], b"\x7fELF")
            self.assertTrue(artifact.stat().st_mode & 0o111)
            executed = subprocess.run([str(artifact)], capture_output=True, timeout=5)
            self.assertEqual((executed.returncode, executed.stdout), (0, EXPECTED))

    def test_build_user_matches_canonical_hkex(self):
        with tempfile.TemporaryDirectory() as temp:
            artifact = Path(temp) / "program.hke"
            result = cli("build", EXAMPLE, "--target", "user",
                         "--out", artifact, "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["target"], "user")
            self.assertEqual(data["bytes"], len(artifact.read_bytes()))
            self.assertEqual(artifact.read_bytes()[:4], b"HKEX")
            reference = Path(temp) / "reference.hke"
            build_user_image(EXAMPLE, reference)
            self.assertEqual(reference.read_bytes(), artifact.read_bytes())

    def test_build_requires_explicit_force_to_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "program"
            dest.write_bytes(b"KEEP_EXISTING_DATA")
            original = cli("build", EXAMPLE, "--out", dest)
            self.assertEqual(original.returncode, 1)
            self.assertEqual(dest.read_bytes(), b"KEEP_EXISTING_DATA")
            forced = cli("build", EXAMPLE, "--out", dest, "--force")
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(dest.read_bytes()[:4], b"\x7fELF")

    def test_symlink_output_is_never_overwritten_even_with_force(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "user-data"
            target.write_bytes(b"IMPORTANT")
            symlink = Path(temp) / "app"
            symlink.symlink_to(target)
            result = cli("build", EXAMPLE, "--out", symlink, "--force")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(target.read_bytes(), b"IMPORTANT")
            self.assertTrue(symlink.is_symlink())

    def test_kernel_build_and_run_are_never_supported(self):
        """Generated C never makes a kernel artifact; `--native` makes the object."""
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "kernel"
            result = cli("build", EXAMPLE, "--target", "kernel",
                         "--out", dest, "--json")
            self.assertEqual(result.returncode, 1)
            self.assertFalse(dest.exists())
            diagnostic, = json.loads(result.stdout)["diagnostics"]
            self.assertEqual(diagnostic["code"], "HK100_COMPILE")
            self.assertIn("never boots a privileged kernel", diagnostic["message"])
            self.assertIn("--native --target kernel", diagnostic["message"])
            self.assertIn("scripts/build_boot.py", diagnostic["message"])
            self.assertIn("scripts/build_boot.py --kernel-native",
                          diagnostic["hint"])
            human = cli("build", EXAMPLE, "--target", "kernel", "--out", dest)
            self.assertEqual((human.returncode, human.stdout), (1, b""))
            self.assertIn(b"error HK100_COMPILE", human.stderr)
            self.assertIn(b"  hint: Build the object with", human.stderr)
            self.assertFalse(dest.exists())
        self.assertEqual(cli("run", EXAMPLE, "--target", "kernel").returncode, 2)

    def test_native_help_names_the_no_toolchain_fact_and_the_kernel_link_step(self):
        """Each command's `--native` help states exactly what that command makes."""
        combined = []
        for command in ("check", "build", "run"):
            with self.subTest(command=command):
                result = cli(command, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                # argparse wraps help text, so compare on normalized spaces.
                text = " ".join(result.stdout.decode().split())
                combined.append(text)
                self.assertIn("--native", text)
                self.assertIn("needs no C toolchain", text)
        check_text, build_text, run_text = combined
        self.assertIn("encode this --target in memory", check_text)
        self.assertIn("relocatable kernel object", check_text)
        self.assertIn("Writes no artifact", check_text)
        self.assertIn("relocatable kernel object", build_text)
        self.assertIn("scripts/build_boot.py", build_text)
        self.assertIn("Linux ELF form", run_text)
        self.assertNotIn("relocatable kernel object", run_text)
        self.assertNotIn("scripts/build_boot.py", run_text)
        self.assertNotIn("--target", run_text)

    def test_top_level_help_lists_every_command_and_describes_each(self):
        top = " ".join(cli("--help").stdout.decode().split())
        self.assertIn("check, bundle, describe, fmt, explain, run, build, "
                      "starters and new", top)
        for description in (
                "Check HTMLK source with the canonical compiler (writes no artifact)",
                "Run a Linux userspace HTMLK program on the host",
                "Build a Linux ELF or Ring3 HKEX image, or a kernel object with --native",
                "Combine explicitly selected function libraries",
                "Discover actual accepted grammar and limits",
                "List compiler-verified starter templates",
                "Create a checked starter source file",
                "Canonical layout for HTMLK source",
                "Explain one diagnostic code"):
            self.assertIn(description, top)
        brief = " ".join(cli("describe", "--help").stdout.decode().split())
        self.assertIn("four patterns", brief)
        self.assertNotIn("three patterns", brief)

    def test_build_overwrite_refusal_names_the_destination_not_the_source(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            dest = work / "program"
            dest.write_bytes(b"KEEP_EXISTING_DATA")
            result = cli("build", EXAMPLE, "--native", "--out", dest, "--json")
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            diagnostic, = report["diagnostics"]
            self.assertEqual(diagnostic["code"], "HK006_DEST")
            self.assertEqual(report["file"], str(dest))
            self.assertIn(str(dest), diagnostic["message"])
            self.assertIn("never replaced", diagnostic["hint"])
            self.assertEqual(dest.read_bytes(), b"KEEP_EXISTING_DATA")
            human = cli("build", EXAMPLE, "--native", "--out", dest)
            self.assertEqual((human.returncode, human.stdout), (1, b""))
            self.assertIn(str(dest).encode() + b": error HK006_DEST", human.stderr)
            self.assertNotIn(b"Confirm the input file", human.stderr)
            self.assertEqual(dest.read_bytes(), b"KEEP_EXISTING_DATA")

    def test_invalid_source_produces_no_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / "invalid.html"
            bad.write_text("<kernel><onboot><unknown/></onboot></kernel>")
            dest = Path(temp) / "missing-parent" / "program"
            result = cli("build", bad, "--out", dest, "--json")
            self.assertEqual(result.returncode, 1)
            self.assertFalse(dest.parent.exists())
            data = json.loads(result.stdout)
            self.assertFalse(data["ok"])
            self.assertEqual(data["diagnostics"][0]["code"], "HK101_TAG")

    def test_empty_missing_symlink_source_and_invalid_utf8_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for name, content in (("badutf8.html", b"\xff\xfe"),
                                  ("too-big.html", b"X"*131073),
                                  ("empty.html", b"")):
                source = base / name
                source.write_bytes(content)
                result = cli("run", source, "--json")
                self.assertEqual(result.returncode, 1)
                self.assertFalse(json.loads(result.stdout)["ok"])
            link = base / "link.html"
            link.symlink_to(EXAMPLE)
            self.assertEqual(cli("run", link).returncode, 1)
            self.assertEqual(cli("run", base/"not-found.html").returncode, 1)

    def test_check_and_describe_reuse_existing_json_checker(self):
        direct = subprocess.run([sys.executable, str(ROOT/"scripts/htmlk_check.py"),
                                 str(EXAMPLE), "--target", "user", "--json"],
                                capture_output=True, timeout=6)
        via_cli = cli("check", EXAMPLE, "--target", "user", "--json")
        self.assertEqual(via_cli.stdout, direct.stdout)
        self.assertEqual(via_cli.returncode, direct.returncode)
        schema = json.loads(cli("describe", "--json").stdout)
        self.assertEqual(schema["schema_version"], 1)
        self.assertIn("kernel", schema["tags"])

    def test_concurrent_build_same_output_never_clobbers(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / "concurrent-app"
            processes = [subprocess.Popen([
                sys.executable, str(CMD), "build", str(EXAMPLE),
                "--target", "linux", "--out", str(destination),
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
            statuses = [proc.communicate(timeout=20) for proc in processes]
            self.assertEqual(sorted(proc.returncode for proc in processes), [0, 1],
                             statuses)
            self.assertTrue(destination.read_bytes().startswith(b"\x7fELF"))
            result = subprocess.run([str(destination)], capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout), (0, EXPECTED))

    def test_build_changed_html_changes_real_native_behavior(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)/"changed.html"
            original = EXAMPLE.read_text()
            source.write_text(original.replace('name="count" type="u64" value="3"',
                                               'name="count" type="u64" value="5"'))
            result = cli("run", source, "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["stdout"],
                             "5\n5\n5\n4294967296\n")
            a = Path(temp)/"a.hke"
            b = Path(temp)/"b.hke"
            self.assertEqual(cli("build", EXAMPLE, "--target", "user",
                                 "--out", a).returncode, 0)
            self.assertEqual(cli("build", source, "--target", "user",
                                 "--out", b).returncode, 0)
            self.assertNotEqual(a.read_bytes(), b.read_bytes())

    def test_every_failing_command_reports_the_same_version_one_schema(self):
        """run/build/bundle failures are the exact check --json document shape."""
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp)/"invalid.html"
            bad.write_text('<kernel arch="x86_64">\n<onboot>\n'
                           '<prnit>Hello</prnit>\n</onboot>\n</kernel>\n')
            checked = json.loads(subprocess.run(
                [sys.executable, str(ROOT/"scripts/htmlk_check.py"), str(bad),
                 "--json"], capture_output=True, timeout=10).stdout)
            artifact = Path(temp)/"program"
            for command in (("run", bad, "--json"),
                            ("build", bad, "--json", "--out", artifact)):
                with self.subTest(command=command[0]):
                    result = cli(*command)
                    self.assertEqual(result.returncode, 1)
                    report = json.loads(result.stdout)
                    self.assertEqual(set(report), set(checked))
                    self.assertEqual((report["schema_version"], report["ok"]),
                                     (1, False))
                    self.assertEqual(report["file"], str(bad))
                    self.assertEqual(report["source_sha256"],
                                     hashlib.sha256(bad.read_bytes()).hexdigest())
                    self.assertIsNone(report["generated_c_sha256"])
                    self.assertEqual(report["diagnostics"], checked["diagnostics"])
                    self.assertFalse(artifact.exists())

    def test_human_failure_matches_the_checker_location_caret_and_hint(self):
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp)/"typo.html"
            bad.write_text('<program>\n  <main>\n    <prnit value="1"/>\n'
                           '    <halt/>\n  </main>\n</program>\n')
            expected = subprocess.run(
                [sys.executable, str(ROOT/"scripts/htmlk_check.py"), str(bad)],
                capture_output=True, timeout=10).stderr
            self.assertIn(f"{bad}:3:5:".encode(), expected)
            for command in (("run", bad), ("build", bad, "--out",
                                            Path(temp)/"out")):
                with self.subTest(command=command[0]):
                    result = cli(*command)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, b"")
                    self.assertEqual(result.stderr, expected)
                    self.assertIn(b"Did you mean <print>?", result.stderr)

    def test_bundle_destination_misuse_is_an_actionable_usage_error(self):
        with tempfile.TemporaryDirectory() as temp:
            app = Path(temp)/"app.html"
            app.write_text('<program><main><print value="1"/>'
                           '<halt/></main></program>')
            library = Path(temp)/"lib.html"
            library.write_text('<function name="one" params="x:u64" returns="u64">'
                               '<return value="x"/></function>')
            existing = Path(temp)/"bundle.html"
            existing.write_text("MINE")
            result = cli("bundle", app, "--library", library, "--out", existing,
                         "--json")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(existing.read_text(), "MINE")
            report = json.loads(result.stdout)
            diagnostic, = report["diagnostics"]
            self.assertEqual(diagnostic["code"], "HK006_DEST")
            self.assertEqual(report["file"], str(existing))
            self.assertIn(str(existing), diagnostic["message"])
            self.assertIn("never replaced", diagnostic["hint"])

    def test_toolchain_hint_names_the_generated_c_path_and_the_native_escape(self):
        """`HK310_TOOLCHAIN` is about generated C; `--native` needs no C toolchain.

        The hint used to read "Native build/run needs the x86-64 C toolchain",
        which the `--native` backend (PR #191) turned into a wrong claim. It must
        name the default generated-C path, point at `--native` as the way out,
        and keep one story in both the JSON and the human documents. The same
        empty `PATH` that produces this failure is used to run `--native`.
        """
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            empty = work / "no-tools"
            empty.mkdir()
            env = {"PATH": str(empty), "HOME": str(work), "LC_ALL": "C"}
            artifact = work / "program"
            for command in (("run", EXAMPLE, "--json"),
                            ("build", EXAMPLE, "--json", "--out", artifact)):
                with self.subTest(command=command[0]):
                    result = cli(*command, env=env)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual((report["schema_version"], report["ok"]),
                                     (1, False))
                    self.assertEqual(report["target"], "linux")
                    self.assertIsNone(report["generated_c_sha256"])
                    diagnostic, = report["diagnostics"]
                    self.assertEqual(diagnostic["code"], "HK310_TOOLCHAIN")
                    self.assertIn("gcc", diagnostic["message"])
                    self.assertIsNone(diagnostic["line"])
                    hint = diagnostic["hint"]
                    self.assertIn("generated C", hint)
                    self.assertIn("--native", hint)
                    self.assertIn("needs no host toolchain", hint)
                    self.assertNotIn("Native build/run needs", hint)
                    self.assertFalse(artifact.exists())
            human = cli("run", EXAMPLE, env=env)
            self.assertEqual(human.returncode, 1)
            self.assertEqual(human.stdout, b"")
            self.assertIn(b"error HK310_TOOLCHAIN", human.stderr)
            self.assertIn(b"hint: Building or running without `--native`", human.stderr)
            # The escape the hint names is real on this very `PATH`.
            native = cli("run", EXAMPLE, "--native", env=env)
            self.assertEqual((native.returncode, native.stdout, native.stderr),
                             (0, EXPECTED, b""))


class HtmlkNativeCliTests(unittest.TestCase):
    """`--native`: the direct x86-64 backend behind the same CLI contract.

    Each test runs the CLI with a poisoned ``PATH`` (see
    ``poisoned_toolchain``), so a pass means the C path was not used and a
    failure means it was not retried through C either.
    """

    def test_native_run_executes_machine_code_without_a_c_toolchain(self):
        with tempfile.TemporaryDirectory() as temp:
            env, marker = poisoned_toolchain(Path(temp))
            plain = cli("run", EXAMPLE, "--native", env=env)
            self.assertEqual((plain.returncode, plain.stdout, plain.stderr),
                             (0, EXPECTED, b""), plain.stderr)
            result = cli("run", EXAMPLE, "--native", "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual((data["schema_version"], data["ok"]), (1, True))
            self.assertEqual(data["target"], "linux")
            self.assertEqual(data["codegen"], "native")
            self.assertEqual(data["exit_code"], 0)
            self.assertEqual(data["stdout"].encode(), EXPECTED)
            self.assertEqual(data["stderr"], "")
            self.assertIsNone(data["generated_c_sha256"])
            self.assertTrue(data["backend"].startswith("htmlk-native-x86-64-n2"))
            source = EXAMPLE.read_text(encoding="utf-8")
            self.assertEqual(data["native"]["source_sha256"],
                             hashlib.sha256(source.encode("utf-8")).hexdigest())
            # The process that ran is exactly the direct backend's image.
            self.assertEqual(data["native"]["artifact_sha256"],
                             hashlib.sha256(compile_source(source).elf).hexdigest())
            self.assertFalse(marker.exists(), "the C toolchain was invoked")

    def test_native_build_linux_is_a_real_elf_that_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            env, marker = poisoned_toolchain(work)
            artifact = work / "program"
            result = cli("build", EXAMPLE, "--native", "--out", artifact,
                         "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            payload = artifact.read_bytes()
            self.assertEqual(data["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(data["bytes"], len(payload))
            self.assertEqual(data["artifact"], str(artifact))
            self.assertEqual((data["codegen"], data["target"]), ("native", "linux"))
            self.assertIsNone(data["generated_c_sha256"])
            self.assertEqual(data["native"]["artifact_sha256"], data["sha256"])
            self.assertEqual(payload[:4], b"\x7fELF")
            self.assertEqual(struct.unpack_from("<H", payload, 16)[0], 2)  # ET_EXEC
            self.assertEqual(struct.unpack_from("<Q", payload, 24)[0],
                             data["native"]["entry"])
            self.assertGreater(data["native"]["text_bytes"], 0)
            self.assertTrue(artifact.stat().st_mode & 0o111)
            executed = subprocess.run([str(artifact)], capture_output=True, timeout=5)
            self.assertEqual((executed.returncode, executed.stdout), (0, EXPECTED))
            again = work / "again"
            rebuilt = cli("build", EXAMPLE, "--native", "--out", again, env=env)
            self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
            self.assertEqual(again.read_bytes(), payload)
            self.assertFalse(marker.exists(), "the C toolchain was invoked")

    def test_native_build_user_is_byte_identical_to_the_direct_backend(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            env, marker = poisoned_toolchain(work)
            for name in ("human-agent-hello.html", "user-programs/html-message.html"):
                source_path = ROOT / "examples" / name
                artifact = work / (source_path.stem + ".hke")
                result = cli("build", source_path, "--native", "--target", "user",
                             "--out", artifact, "--json", env=env)
                with self.subTest(example=name):
                    self.assertEqual(result.returncode, 0, result.stderr)
                    data = json.loads(result.stdout)
                    image = compile_user_source(source_path.read_text(encoding="utf-8"))
                    self.assertEqual(artifact.read_bytes(), image.image)
                    self.assertEqual(artifact.read_bytes()[:4], b"HKEX")
                    self.assertEqual(data["bytes"], len(image.image))
                    self.assertEqual(data["native"]["code_bytes"], image.code_length)
                    self.assertEqual(data["native"]["code_checksum"],
                                     f"{image.code_checksum:08x}")
                    self.assertEqual(data["native"]["artifact_sha256"],
                                     data["sha256"])
                    self.assertTrue(data["backend"].startswith("htmlk-native-x86-64-n3"))
                    self.assertIsNone(data["generated_c_sha256"])
                    # HKEX is a data image for the kernel loader, not a process.
                    self.assertEqual(artifact.stat().st_mode & 0o111, 0)
            # The same bytes build_boot.py --user-app-native-proof regenerates.
            reference = work / "reference.hke"
            direct = subprocess.run(
                [sys.executable, str(NATIVE_CLI), str(EXAMPLE), "--target", "user",
                 "--out", str(reference)],
                capture_output=True, timeout=45, env={**os.environ, **env}, check=False)
            self.assertEqual(direct.returncode, 0, direct.stderr)
            self.assertEqual(reference.read_bytes(),
                             (work / "human-agent-hello.hke").read_bytes())
            self.assertFalse(marker.exists(), "the C toolchain was invoked")

    def test_native_build_kernel_is_a_relocatable_object_never_executed(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            env, marker = poisoned_toolchain(work)
            source = ROOT / "examples/kernel.html"
            artifact = work / "kernel.o"
            result = cli("build", source, "--native", "--target", "kernel",
                         "--out", artifact, "--json", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            payload = artifact.read_bytes()
            self.assertEqual(payload[:4], b"\x7fELF")
            self.assertEqual(struct.unpack_from("<H", payload, 16)[0], 1)  # ET_REL
            self.assertEqual(struct.unpack_from("<H", payload, 18)[0], 62)  # x86-64
            self.assertIn(b"kernel_main", payload)
            self.assertEqual(data["native"]["entry_symbol"], "kernel_main")
            self.assertFalse(data["native"]["test_exit"])
            self.assertGreaterEqual(data["native"]["relocations"], 1)
            self.assertGreater(data["native"]["rodata_bytes"], 0)
            self.assertTrue(data["backend"].startswith("htmlk-native-x86-64-n4"))
            self.assertIsNone(data["generated_c_sha256"])
            self.assertEqual(artifact.stat().st_mode & 0o111, 0)
            test_exit = work / "kernel-test-exit.o"
            again = cli("build", source, "--native", "--target", "kernel",
                        "--qemu-test-exit", "--out", test_exit, "--json", env=env)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertTrue(json.loads(again.stdout)["native"]["test_exit"])
            self.assertNotEqual(test_exit.read_bytes(), payload)
            # A kernel object is built here and never booted or executed.
            self.assertEqual(cli("run", source, "--native", "--target", "kernel")
                             .returncode, 2)
            self.assertFalse((work / "c-kernel").exists())
            self.assertFalse(marker.exists(), "the C toolchain was invoked")

    def test_native_check_predicts_the_exact_bytes_of_every_target(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            env, marker = poisoned_toolchain(work)
            for target in ("linux", "user", "kernel"):
                checked = cli("check", EXAMPLE, "--native", "--target", target,
                              "--json", env=env)
                with self.subTest(target=target):
                    self.assertEqual(checked.returncode, 0, checked.stderr)
                    report = json.loads(checked.stdout)
                    self.assertEqual((report["schema_version"], report["ok"]), (1, True))
                    self.assertEqual(report["diagnostics"], [])
                    self.assertEqual((report["codegen"], report["target"]),
                                     ("native", target))
                    self.assertIsNone(report["generated_c_sha256"])
                    built = cli("build", EXAMPLE, "--native", "--target", target,
                                "--out", work / f"program-{target}", "--json", env=env)
                    self.assertEqual(built.returncode, 0, built.stderr)
                    build_report = json.loads(built.stdout)
                    self.assertEqual(build_report["sha256"],
                                     report["native"]["artifact_sha256"])
                    self.assertEqual(build_report["native"], report["native"])
                    self.assertFalse(marker.exists(), "the C toolchain was invoked")

    def test_native_refusal_is_a_diagnostic_and_never_a_retry_through_c(self):
        """One source the C front end accepts and the Ring3 packager refuses."""
        arrays = "".join(f'<array name="a{i}" type="u64" length="64"/>'
                          for i in range(8))
        stores = "".join(f'<store name="a{i}" index="63" value="{i}"/>'
                          for i in range(8))
        prints = "".join(f'<print value="a{i}[63]"/>' for i in range(8))
        source = f"<program><main>{arrays}{stores}{prints}<halt/></main></program>"
        # The generated-C route really could have compiled this program, so a
        # fallback would have succeeded; it must not be taken.
        self.assertGreater(len(compile_html(source, target="user")), 0)
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            env, marker = poisoned_toolchain(work)
            file = work / "eight-arrays.html"
            file.write_text(source, encoding="utf-8")
            artifact = work / "app.hke"
            built = cli("build", file, "--native", "--target", "user",
                        "--out", artifact, "--json", env=env)
            self.assertEqual(built.returncode, 1)
            report = json.loads(built.stdout)
            self.assertEqual((report["schema_version"], report["ok"]), (1, False))
            self.assertIsNone(report["generated_c_sha256"])
            diagnostic, = report["diagnostics"]
            self.assertIn("user stack page", diagnostic["message"])
            self.assertEqual(diagnostic["code"], "HK212_NATIVE_SCOPE")
            self.assertIn("768 bytes reserved", diagnostic["message"])
            self.assertIn("--native --target user", diagnostic["hint"])
            self.assertFalse(artifact.exists())
            human = cli("build", file, "--native", "--target", "user", "--out", artifact)
            self.assertEqual(human.returncode, 1)
            self.assertEqual(human.stdout, b"")
            self.assertIn(b"error HK212_NATIVE_SCOPE", human.stderr)
            self.assertIn(b"user stack page", human.stderr)
            checked = cli("check", file, "--native", "--target", "user", "--json", env=env)
            self.assertEqual(checked.returncode, 1)
            self.assertEqual(set(json.loads(checked.stdout)), set(report))
            self.assertFalse(marker.exists(), "a C retry was attempted")

    def test_native_invalid_source_keeps_the_shared_failure_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            bad = work / "invalid.html"
            bad.write_text("<kernel><onboot><unknown/></onboot></kernel>")
            checked = json.loads(subprocess.run(
                [sys.executable, str(ROOT / "scripts/htmlk_check.py"), str(bad),
                 "--json"], capture_output=True, timeout=10).stdout)
            artifact = work / "missing-parent" / "program"
            result = cli("build", bad, "--native", "--out", artifact, "--json")
            self.assertEqual(result.returncode, 1)
            report = json.loads(result.stdout)
            self.assertEqual(set(report), set(checked))
            self.assertEqual(report["diagnostics"], checked["diagnostics"])
            self.assertEqual(report["source_sha256"],
                             hashlib.sha256(bad.read_bytes()).hexdigest())
            self.assertFalse(artifact.parent.exists())

    def test_native_build_keeps_destination_safety(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            env, marker = poisoned_toolchain(work)
            existing = work / "program"
            existing.write_bytes(b"KEEP_EXISTING_DATA")
            refused = cli("build", EXAMPLE, "--native", "--out", existing, env=env)
            self.assertEqual(refused.returncode, 1)
            self.assertEqual(existing.read_bytes(), b"KEEP_EXISTING_DATA")
            forced = cli("build", EXAMPLE, "--native", "--out", existing,
                         "--force", env=env)
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(existing.read_bytes()[:4], b"\x7fELF")
            target = work / "user-data"
            target.write_bytes(b"IMPORTANT")
            symlink = work / "app"
            symlink.symlink_to(target)
            symlinked = cli("build", EXAMPLE, "--native", "--out", symlink,
                            "--force", env=env)
            self.assertEqual(symlinked.returncode, 1)
            self.assertEqual(target.read_bytes(), b"IMPORTANT")
            self.assertTrue(symlink.is_symlink())
            self.assertFalse(marker.exists(), "the C toolchain was invoked")

    def test_native_flag_is_refused_where_it_cannot_build(self):
        self.assertEqual(cli("fmt", EXAMPLE, "--native").returncode, 2)
        self.assertEqual(cli("explain", "HK101", "--native").returncode, 2)
        self.assertEqual(cli("starters", "--native").returncode, 2)
        self.assertEqual(cli("bundle", EXAMPLE, "--native").returncode, 2)
        self.assertEqual(cli("check", EXAMPLE, "--native", "--qemu-test-exit")
                         .returncode, 2)
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            created = work / "new.html"
            self.assertEqual(cli("new", "--native", "--out", created).returncode, 2)
            self.assertFalse(created.exists())
            artifact = work / "program"
            self.assertEqual(cli("build", EXAMPLE, "--native", "--qemu-test-exit",
                                 "--out", artifact).returncode, 2)
            self.assertFalse(artifact.exists())


if __name__ == "__main__":
    unittest.main()
