#!/usr/bin/env python3
"""Re-measure the N5 function-only compute baseline on a host whose CPU clock is coarse.

The repository runner (``scripts/benchmark_compute.py``) validates every trial
with both ``CLOCK_MONOTONIC_RAW`` and ``CLOCK_PROCESS_CPUTIME_ID`` and rejects a
trial whose CPU time reads zero. A virtualised host may quantise the process
CPU clock to whole accounting intervals, so its 17-call edge check reads exactly
0 ns even though the program ran and its checksum matched. This wrapper keeps
that runner unchanged -- same fixtures, same driver, same function extraction
and refusal rules, same independent Python oracle, same shuffled order, same
per-trial output validation -- and replaces only the clock sanity rule: wall
time is required and recorded, process CPU time is recorded as observed and may
be zero.

It also adds what a before/after comparison needs and the raw runner leaves to
the reader: median, first/third quartile and IQR of each backend's samples, and
the compiled size of the benchmarked function per backend (a second compile of
the same sources with the same flags, used only to read symbol sizes).

New output path only, fixed repository-owned fixtures only. Not a public HTMLK
ABI, an arbitrary-code runner, or a performance threshold for CI.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from compiler.htmlk import compile_html
from scripts import benchmark_compute as bench

# The name the fixture gives its timed function in every backend.
FUNCTION_SYMBOLS = ("htmlk_fn_mix", "mix")


def execute(binary, seed, calls, expected):
    """One timed trial: identical to the runner's, minus the CPU-clock demand."""
    result = bench.command([binary, seed, calls])
    fields = result.stdout.split()
    if result.stderr or len(fields) != 3 or any(not field.isdigit() for field in fields):
        raise RuntimeError("invalid driver output")
    got, wall, cpu = map(int, fields)
    if got != expected or wall <= 0:
        raise RuntimeError("checksum or wall clock mismatch")
    return {"wall_ns": wall, "cpu_ns": cpu}


def quartiles(values: list[int]) -> dict[str, float | int]:
    """Median, Q1, Q3, IQR and extremes of one sample vector."""
    ordered = sorted(values)
    if len(ordered) < 3:  # pragma: no cover - the runner requires >= 3 trials
        raise RuntimeError("quartiles need at least three trials")
    first, _, third = statistics.quantiles(ordered, n=4)
    return {"median": statistics.median(ordered), "q1": first, "q3": third,
            "iqr": third - first, "min": ordered[0], "max": ordered[-1]}


def symbol_size(objects: dict[str, Path]) -> dict[str, int | None]:
    """Compiled bytes of the timed function in each backend's object file."""
    nm = shutil.which("nm")
    sizes: dict[str, int | None] = {}
    for kind, path in objects.items():
        sizes[kind] = None
        if nm is None:  # pragma: no cover - binutils ships with the C compiler
            continue
        result = subprocess.run([nm, "--print-size", "--defined-only", str(path)],
                                capture_output=True, text=True, timeout=60)
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) == 4 and fields[3] in FUNCTION_SYMBOLS:
                try:
                    sizes[kind] = int(fields[1], 16)
                except ValueError:  # pragma: no cover - nm format change
                    sizes[kind] = None
                break
    return sizes


def compiled_sizes(workload: str) -> dict[str, int | None]:
    """The timed function's bytes per backend, from a size-only rebuild.

    Same fixtures, source extraction and flags the timed run uses; nothing here
    is timed or executed. ``direct`` is the exact extracted machine-code range,
    which the runner also records, and the reference backends report their own
    compiled function symbol.
    """
    text = (bench.FIX / f"{workload}.html").read_text(encoding="utf-8")
    helpers = bench.WORKLOAD_HELPERS.get(workload, ())
    external = bench.WORKLOAD_EXTERNAL.get(workload, ())
    exact = bench.function_bytes(text, helpers=helpers, external_helpers=external)
    sizes: dict[str, int | None] = {"direct": len(exact)}
    tools = {name: shutil.which(name) for name in ("gcc", "g++", "rustc")}
    with tempfile.TemporaryDirectory(prefix="htmlk-size-") as temp:
        work = Path(temp)
        asm = work / "direct.S"
        asm.write_text(".text\n.globl htmlk_fn_mix\n.type htmlk_fn_mix,@function\n"
                       "htmlk_fn_mix:\n"
                       + ".byte " + ",".join(str(byte) for byte in exact) + "\n"
                       ".size htmlk_fn_mix,.-htmlk_fn_mix\n"
                       ".section .note.GNU-stack,\"\",@progbits\n")
        bench.command([tools["gcc"], "-c", asm, "-o", work / "direct.o"])
        c_source = work / "mix.c"
        c_source.write_text(compile_html(text, target="linux"))
        bench.command([tools["gcc"], "-std=c11", *bench.FLAGS, "-Dmain=htmlk_fixture_main",
                       "-c", c_source, "-o", work / "gcc.o"])
        objects = {"direct": work / "direct.o", "gcc": work / "gcc.o"}
        if tools["g++"]:
            bench.command([tools["g++"], "-std=c++20", *bench.FLAGS,
                           "-c", bench.FIX / f"{workload}.cpp", "-o", work / "g++.o"])
            objects["g++"] = work / "g++.o"
        if tools["rustc"]:
            bench.command([tools["rustc"], *bench.RUST_FLAGS, bench.FIX / f"{workload}.rs",
                           "-o", work / "rustc.o"])
            objects["rustc"] = work / "rustc.o"
        sizes.update(symbol_size(objects))
    return sizes


def run(calls: int, trials: int, seed: int, include_refs: bool, workload: str) -> dict:
    original = bench.execute
    bench.execute = execute
    try:
        report = bench.run(calls, trials, seed, include_refs, workload)
    finally:
        bench.execute = original
    for data in report["backends"].values():
        wall = [sample["wall_ns"] for sample in data["samples"]]
        cpu = [sample["cpu_ns"] for sample in data["samples"]]
        data["wall"] = quartiles(wall)
        data["cpu"] = quartiles(cpu) if all(value > 0 for value in cpu) else None
    report["statistics"] = {
        "metric": "median wall-clock ns around the measured call loop",
        "quartile_method": "statistics.quantiles n=4 (linear interpolation)",
        "trials_per_backend": trials,
        "order": "per-trial shuffle seeded with the input seed",
    }
    report["clock"] = {
        "cpu_clock_usable": all(data["cpu"] is not None for data in report["backends"].values()),
        "note": ("CLOCK_PROCESS_CPUTIME_ID is recorded as observed and may be quantised "
                 "by the host, so wall time is the comparison metric"),
    }
    report["function_bytes"] = compiled_sizes(workload)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=50000)
    parser.add_argument("--trials", type=int, default=9)
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--htmlk-only", action="store_true")
    parser.add_argument("--workload", choices=bench.WORKLOADS, default="mix")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("output already exists")
    report = run(args.calls, args.trials, args.seed, not args.htmlk_only, args.workload)
    with args.out.open("x") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    for kind, data in report["backends"].items():
        wall = data["wall"]
        print(f"{kind}: wall median {wall['median'] / 1e6:.3f} ms "
              f"IQR {wall['iqr'] / 1e6:.3f} ms, function {report['function_bytes'].get(kind)} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
