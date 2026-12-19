#!/usr/bin/env python3
"""Prove the N2 direct x86-64 backend against the unchanged C backend.

For every checked Linux example this builds the source twice — once with the
direct machine-code backend (``compiler/native_x86.py``, no C in the path) and
once through the C backend plus ``gcc`` — then executes both and requires the
same stdout, stderr and exit status. Also checks byte-identical rebuilds,
changed-source behaviour, the two fault paths and a Ring3-only refusal.

This script proves a *host Linux process* executing generated machine code. It
does not boot a kernel, does not run at CPL3 and says nothing about physical
hardware.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from compiler.native_x86 import compile_source  # noqa: E402

EXAMPLES = ROOT / "examples"
# libraries-app.html only compiles after bundling; html-u64-report.html is a
# Ring3 program whose halt code the Linux target rejects on purpose.
SKIPPED = {"libraries-app.html", "html-u64-report.html"}
TIMEOUT = 20


def examples() -> list[Path]:
    paths = sorted(EXAMPLES.glob("*.html")) + sorted((EXAMPLES / "user-programs").glob("*.html"))
    return [path for path in paths if path.name not in SKIPPED]


def run(binary: Path) -> subprocess.CompletedProcess:
    # stdin is an empty stream, so examples that read stdin (<input>/<read>)
    # see a deterministic EOF instead of whatever the host terminal holds.
    return subprocess.run([str(binary)], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=TIMEOUT, check=False)


def native_build(source: str, work: Path, name: str) -> Path:
    target = work / name
    compile_source(source).write(target)
    return target


def c_build(source: str, work: Path, name: str) -> Path:
    c_source = work / f"{name}.c"
    c_source.write_text(compile_html(source, target="linux"), encoding="utf-8")
    binary = work / name
    result = subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", str(c_source),
         "-o", str(binary)], capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise AssertionError("gcc rejected the C backend output:\n" + result.stderr)
    return binary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=None)
    args = parser.parse_args()
    failures = 0
    with tempfile.TemporaryDirectory(prefix="htmlk-native-", dir=args.work_dir) as temporary:
        work = Path(temporary)
        for path in examples():
            source = path.read_text(encoding="utf-8")
            image = compile_source(source)
            native = native_build(source, work, f"{path.stem}-native")
            oracle = c_build(source, work, f"{path.stem}-c")
            got, want = run(native), run(oracle)
            problems = []
            if (got.stdout, got.returncode) != (want.stdout, want.returncode):
                problems.append(f"native rc={got.returncode} stdout={got.stdout!r} != "
                                f"oracle rc={want.returncode} stdout={want.stdout!r}")
            if got.stderr != want.stderr:
                problems.append(f"native stderr={got.stderr!r} != oracle stderr={want.stderr!r}")
            twice = compile_source(source).elf
            if twice != image.elf:
                problems.append("rebuild is not byte-identical")
            failures += bool(problems)
            status = "PASS" if not problems else "FAIL"
            print(f"{status} {path.name}: native {len(image)} bytes, "
                  f"sha256 {hashlib.sha256(image.elf).hexdigest()[:16]}, "
                  f"stdout {got.stdout!r}")
            for problem in problems:
                print("  " + problem)

        # Changed source must change the artifact and the observed output.
        source = (EXAMPLES / "math-kernel.html").read_text(encoding="utf-8")
        mutated = source.replace('value="2 + 3 * 4"', 'value="2 + 3 * 5"')
        original_out = run(native_build(source, work, "mutation-original")).stdout
        mutated_out = run(native_build(mutated, work, "mutation-changed")).stdout
        if original_out == mutated_out or b"\n17\n" not in mutated_out:
            failures += 1
            print("FAIL mutation: changed source did not change the executed result")
        else:
            print(f"PASS mutation: {original_out!r} -> {mutated_out!r}")

        # Fault paths must match the C backend exactly.
        for name, body, status_code, marker in (
            ("divide-by-zero", '<let name="z" value="0" type="u64"/>'
                               '<let name="a" value="10" type="u64"/><print value="a / z"/>',
             65, b"HTMLK_DIVIDE_BY_ZERO\n"),
            ("array-bounds", '<array name="v" type="u64" length="4"/>'
                             '<let name="i" value="7" type="u64"/><print value="v[i]"/>',
             66, b"HTMLK_ARRAY_BOUNDS\n"),
        ):
            program_source = f"<program><main>{body}</main></program>"
            result = run(native_build(program_source, work, name))
            oracle = run(c_build(program_source, work, f"{name}-c"))
            observed = (result.returncode, result.stdout, result.stderr)
            reference = (oracle.returncode, oracle.stdout, oracle.stderr)
            if observed != reference or observed != (status_code, b"", marker):
                failures += 1
                print(f"FAIL {name}: native={observed!r} oracle={reference!r}")
            else:
                print(f"PASS {name}: exit {status_code} with {marker!r} on stderr")

        # Linux packaging must still reject a Ring3-only halt code.
        ring3 = (EXAMPLES / "user-programs/html-u64-report.html").read_text(encoding="utf-8")
        try:
            compile_source(ring3)
        except CompileError as exc:
            print(f"PASS ring3 refusal: {exc}")
        else:
            failures += 1
            print("FAIL ring3 refusal: Linux-target compile unexpectedly succeeded")

    print(f"\n{'ALL NATIVE PROOFS PASS' if not failures else f'{failures} FAILURE(S)'}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
