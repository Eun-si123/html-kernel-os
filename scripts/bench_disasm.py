#!/usr/bin/env python3
"""Instruction-level comparison of the four backends on the fixed compute kernels.

Each kernel is compiled to an object with the same exported symbol
(htmlk_fn_mix) for the direct backend, generated C, C++20 and Rust, then
disassembled with objdump. Counts are static properties of the emitted code, not
timing: they explain the measured ratios rather than replace them.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.htmlk import compile_html
import scripts.benchmark_compute as compute

FIX = ROOT / "benchmarks" / "compute"
SYMBOL = "htmlk_fn_mix"
LINE = re.compile(r"^\s+([0-9a-f]+):\t[0-9a-f ]+\t(.*)$")
STACK = re.compile(r"\(%r(sp|bp)[^)]*\)|%r(sp|bp)")


def instructions(path, size):
    """Disassemble exactly the SYMBOL bytes; stop at the recorded symbol size."""
    out = subprocess.run(["objdump", "-d", f"--disassemble={SYMBOL}", str(path)],
                         check=True, capture_output=True, text=True, timeout=60).stdout
    lines = []
    for raw in out.splitlines():
        match = LINE.match(raw)
        if match and int(match.group(1), 16) < size:
            lines.append(match.group(2).strip())
    return lines


def classify(lines):
    def operands(line):
        return line.split(None, 1)[1] if len(line.split(None, 1)) > 1 else ""

    def mnemonic(line):
        return line.split(None, 1)[0]

    def is_memory(extra):
        return "(" in extra or "%rip" in extra

    memory, stores = 0, 0
    for line in lines:
        parts = [part.strip() for part in operands(line).split(",")]
        if any(is_memory(part) for part in parts):
            memory += 1
            if parts and is_memory(parts[-1]):
                stores += 1
    return {"instructions": len(lines),
            "memory_operands": memory,
            "stack_operands": len([line for line in lines if STACK.search(operands(line))]),
            "stores": stores,
            "loads": memory - stores,
            "conditional_branches": len([line for line in lines if mnemonic(line).startswith("j")
                                         and mnemonic(line) != "jmp"]),
            "jumps": len([line for line in lines if mnemonic(line) == "jmp"]),
            "calls": len([line for line in lines if mnemonic(line) == "call"]),
            "imul": len([line for line in lines if mnemonic(line).startswith("imul")])}


def symbol_size(path):
    out = subprocess.run(["nm", "-S", "--defined-only", str(path)], check=True,
                         capture_output=True, text=True, timeout=60).stdout
    for line in out.splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[3] == SYMBOL:
            return int(fields[1], 16)
    raise RuntimeError(f"missing {SYMBOL} size")


def build_objects(workload, work, tools):
    text = (FIX / f"{workload}.html").read_text(encoding="utf-8")
    exact = compute.function_bytes(
        text, helpers=compute.WORKLOAD_HELPERS.get(workload, ()),
        external_helpers=compute.WORKLOAD_EXTERNAL.get(workload, ()))
    asm = work / "direct.S"
    asm.write_text(".text\n.globl " + SYMBOL + "\n.type " + SYMBOL + ",@function\n" + SYMBOL + ":\n"
                   + ".byte " + ",".join(str(b) for b in exact) + "\n.size " + SYMBOL + ",.-" + SYMBOL
                   + "\n.section .note.GNU-stack,\"\",@progbits\n")
    c = work / "generated.c"
    c.write_text(compile_html(text, target="linux"), encoding="utf-8")
    objects = {}
    compute.command([tools["gcc"], "-c", asm, "-o", work / "direct.o"])
    compute.command([tools["gcc"], "-std=c11", *compute.FLAGS, "-Dmain=htmlk_fixture_main",
                     "-c", c, "-o", work / "gcc.o"])
    compute.command([tools["g++"], "-std=c++20", *compute.FLAGS, "-c", FIX / f"{workload}.cpp",
                     "-o", work / "g++.o"])
    compute.command([tools["rustc"], *compute.RUST_FLAGS, FIX / f"{workload}.rs", "-o", work / "rustc.o"])
    for kind in ("direct", "gcc", "g++", "rustc"):
        objects[kind] = work / f"{kind}.o"
    return objects, len(exact)


def run(workloads):
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError("requires x86-64 Linux")
    tools = {name: shutil.which(name) for name in ("gcc", "g++", "rustc")}
    if not all(tools.values()):
        raise RuntimeError("missing compiler")
    cpuinfo = Path("/proc/cpuinfo").read_text().splitlines()
    report = {"scope": "static instruction counts of the exact benchmark function; not timing",
              "head": subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip(),
              "host": {"cpu": next((l.split(":", 1)[1].strip() for l in cpuinfo if l.startswith("model name")), None),
                       "kernel": platform.release()},
              "tools": {k: compute.command([v, "--version"]).stdout.decode().splitlines()[0] for k, v in tools.items()},
              "flags": {"gcc": ["-std=c11", *compute.FLAGS, "-Dmain=htmlk_fixture_main"],
                        "g++": ["-std=c++20", *compute.FLAGS], "rustc": compute.RUST_FLAGS},
              "workloads": {}}
    with tempfile.TemporaryDirectory(prefix="htmlk-disasm-") as temp:
        for workload in workloads:
            work = Path(temp) / workload
            work.mkdir()
            objects, exact_bytes = build_objects(workload, work, tools)
            row = {"native_function_bytes": exact_bytes, "backends": {}}
            if workload == "calls":
                row["region_note"] = ("the direct region contains the separately emitted step copy "
                                      "(14 instructions, 59 bytes) that the timed loop does not execute")
            elif workload in compute.WORKLOAD_EXTERNAL:
                row["region_note"] = ("the direct region keeps an allowlisted relative fault-helper "
                                      "target (" + ", ".join(compute.WORKLOAD_EXTERNAL[workload])
                                      + ") that the timing driver never takes")
            for kind, path in objects.items():
                size = symbol_size(path)
                lines = instructions(path, size)
                if not lines:
                    raise RuntimeError(f"empty disassembly for {workload}/{kind}")
                row["backends"][kind] = classify(lines)
                row["backends"][kind]["function_bytes"] = size
                if kind == "direct" and size != exact_bytes:
                    raise RuntimeError("disassembled direct size differs from emitted bytes")
            report["workloads"][workload] = row
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", choices=compute.WORKLOADS, action="append",
                        help="repeatable; default is every workload")
    parser.add_argument("--out", type=Path, required=True, help="new JSON report, never overwrite")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("output already exists")
    report = run(args.workload or list(compute.WORKLOADS))
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    print(f"{'workload':18}{'backend':8}{'insns':>7}{'bytes':>7}{'mem':>6}{'stack':>7}{'ld':>5}{'st':>5}{'jcc':>5}{'jmp':>5}{'call':>6}")
    for workload, row in report["workloads"].items():
        for kind, c in row["backends"].items():
            print(f"{workload:18}{kind:8}{c['instructions']:7d}{c['function_bytes']:7d}"
                  f"{c['memory_operands']:6d}{c['stack_operands']:7d}{c['loads']:5d}{c['stores']:5d}"
                  f"{c['conditional_branches']:5d}{c['jumps']:5d}{c['calls']:6d}")


if __name__ == "__main__":
    main()
