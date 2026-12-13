#!/usr/bin/env python3
"""M3 bounded kernel heap: host sanitizer oracle + real QEMU BIOS probe."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

from test_boot import ROOT, SUCCESS_EXIT, boot

MARKERS = ("M3_HEAP_READY\n"
           "M3_HEAP_ALLOC_OK\n"
           "M3_HEAP_ALIGN_OK\n"
           "M3_HEAP_REUSE_OK\n"
           "M3_HEAP_COALESCE_OK\n"
           "M3_HEAP_CORRUPTION_OK\n"
           "M3_HEAP_NEGATIVE_OK\n"
           "M3_HEAP_OOM_HANDLED\n"
           "M3_HEAP_NO_LEAK\n")
KERNEL = "Hello from HTML Kernel!\nNative code, not a browser.\n"
FAULT_EXIT = 59  # QEMU isa-debug-exit with value 0x1d
SOURCES = ("boot/page_pool.c", "boot/frame_owner.c", "boot/kernel_heap.c",
           "boot/kernel_heap_selftest.c", "tests/native/test_kernel_heap.c")


def command(args: list[str], *, timeout: int = 100) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                          check=False, timeout=timeout)


def host_oracle(work: Path) -> None:
    """The same allocator and the same scenario the guest runs, over a real
    page-aligned 16-page host arena, with UBSan *and* ASan."""
    for opt in ("-O0", "-O3"):
        binary = work / f"heap-{opt[1:]}"
        args = [
            "gcc", "-std=c11", opt, "-Wall", "-Wextra", "-Werror",
            "-fsanitize=undefined,address", "-fno-sanitize-recover=all",
            "-I", str(ROOT / "boot"),
            *[str(ROOT / source) for source in SOURCES],
            "-o", str(binary),
        ]
        built = command(args, timeout=90)
        if built.returncode:
            raise AssertionError(f"M3 heap {opt} host C error: {built.stderr}")
        actual = command([str(binary)], timeout=180)
        if (actual.returncode != 0 or
                actual.stdout != "M3 KERNEL HEAP HOST CONTRACT PASS\n" or
                actual.stderr):
            raise AssertionError(f"M3 heap host oracle {opt}: "
                                 f"{actual.returncode}, {actual.stdout!r}, "
                                 f"{actual.stderr!r}")
        print(f"M3 HOST KERNEL HEAP {opt} UBSAN+ASAN PASS")


def build_heap(source: Path, iso: Path, cache: Path, work: Path) -> None:
    result = command([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--source", str(source), "--out", str(iso),
        "--cache-dir", str(cache), "--work-dir", str(work),
        "--test-exit", "--heap-probe",
    ], timeout=240)
    if result.returncode:
        raise AssertionError(f"M3 heap QEMU build failed: {result.stdout}\n"
                             f"{result.stderr}")


def expect_rejected(iso: Path, extra: list[str], cache: Path,
                    work: Path) -> None:
    """Conflicting proof images must be refused before any ISO is produced."""
    if iso.exists():
        iso.unlink()
    result = command([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--out", str(iso), "--cache-dir", str(cache), "--work-dir", str(work),
        "--test-exit", "--heap-probe", *extra,
    ], timeout=60)
    if result.returncode == 0:
        raise AssertionError(f"M3 heap probe accepted conflicting flags {extra}")
    if iso.exists():
        raise AssertionError(f"M3 heap probe wrote an ISO for {extra}")
    print(f"M3 HEAP PROBE CLI REJECTION PASS: {' '.join(extra)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "build/.cache")
    parser.add_argument("--work-dir", type=Path, default=ROOT / "build")
    opts = parser.parse_args()
    opts.work_dir.mkdir(parents=True, exist_ok=True)
    source = ROOT / "examples/kernel.html"
    original = source.read_text(encoding="utf-8")
    if original.count("Hello from HTML Kernel!") != 1:
        raise AssertionError("base HTML kernel fixture was changed")
    with tempfile.TemporaryDirectory(prefix="htmlk-heap-e2e-",
                                     dir=opts.work_dir) as td:
        work = Path(td)
        host_oracle(work)

        iso = work / "heap.iso"
        build_heap(source, iso, opts.cache_dir, opts.work_dir)
        code, output = boot(iso)
        if code != SUCCESS_EXIT or output != MARKERS + KERNEL:
            raise AssertionError(
                f"M3 actual BIOS QEMU heap probe failed: {code}, {output!r}")
        print("M3 QEMU OWNED-FRAME HEAP ALLOC/WRITE/READ/FREE/REUSE/"
              "COALESCE/CORRUPTION/OOM PASS")

        changed = work / "changed.html"
        changed.write_text(original.replace(
            "Hello from HTML Kernel!",
            "Altered HTML runs after the M3 heap probe!"
        ), encoding="utf-8")
        second = work / "heap-changed.iso"
        build_heap(changed, second, opts.cache_dir, opts.work_dir)
        code, output = boot(second)
        expected = MARKERS + KERNEL.replace(
            "Hello from HTML Kernel!",
            "Altered HTML runs after the M3 heap probe!")
        if code != SUCCESS_EXIT or output != expected:
            raise AssertionError(
                f"M3 modified HTML not executed after heap probe: {code}, "
                f"{output!r}")
        if iso.read_bytes() == second.read_bytes():
            raise AssertionError("M3 heap source mutation failed to change ISO")
        print("M3 HEAP CHANGED-SOURCE PROVENANCE PASS")

        expect_rejected(work / "conflict1.iso", ["--memory-probe"],
                        opts.cache_dir, opts.work_dir)
        expect_rejected(work / "conflict2.iso", ["--exception-idt"],
                        opts.cache_dir, opts.work_dir)
    print("M3 BOUNDED KERNEL HEAP E2E PASS")


if __name__ == "__main__":
    main()
