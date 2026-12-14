#!/usr/bin/env python3
"""M3 bounded kernel heap: host sanitizer oracle + real QEMU BIOS probe.

Two images are proven here, both over owned 4KiB frames:

* the plain heap (`--heap-probe`) whose payload addresses are Limine HHDM
  aliases, and
* the heap over a bounded kernel virtual window (`--heap-vm-probe`) where every
  payload address comes from a page table this kernel wrote: a private PML4
  copy, one leaf window, CR3 switched to it, `invlpg` on every map/unmap and the
  frame returned to the registry only after its mapping is gone.

The window image also proves the hardware half in real BIOS QEMU: writes through
the window are visible through the HHDM alias of the same frame, a reused window
slot follows its new frame, and the fault-injection images each provoke exactly one
genuine CPU #PF - a read of a revoked window address (error 0) and an instruction
fetch from a live writable NX heap page (error 0x11) whose same byte executes
successfully once the test-only control clears NX. Dedicated guarded stacks
also prove a guard write and a boundary PUSH fault on independent IST2.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from test_boot import ROOT, SUCCESS_EXIT, boot

WORKER = ("M3_JOB_STACK_ALLOC_OK\n"
          "M3_JOB_STACK_DISPATCH_REJECT_OK\n"
          "M3_JOB_WORKER_WAIT\n"
          "M3_JOB_WORKER_SUBMITTED\n"
          "M3_JOB_WORKER_DRAINED\n"
          "M3_JOB_WORKER_ACK\n"
          "M3_JOB_STACK_GUARD_FREE_OK\n"
          "M3_JOB_WORKER_OK\n"
          "M3_LIFECYCLE_ALLOC_ROLLBACK_OK\n"
          "M3_LIFECYCLE_CYCLE_REJECTED\n"
          "M3_LIFECYCLE_STALL_RECOVERED\n"
          "M3_LIFECYCLE_JOIN_CANCELLED\n"
          "M3_LIFECYCLE_JOIN_COMPLETE\n"
          "M3_LIFECYCLE_SURVIVOR_RAN\n"
          "M3_LIFECYCLE_REPLACEMENT_RAN\n"
          "M3_LIFECYCLE_OK\n")
MARKERS = ("M3_HEAP_READY\n"
           "M3_HEAP_ALLOC_OK\n"
           "M3_HEAP_ALIGN_OK\n"
           "M3_HEAP_REUSE_OK\n"
           "M3_HEAP_COALESCE_OK\n"
           "M3_HEAP_CORRUPTION_OK\n"
           "M3_HEAP_NEGATIVE_OK\n"
           "M3_HEAP_OOM_HANDLED\n"
           "M3_HEAP_HANDLES_OK\n"
           "M3_HEAP_JOBS_OK\n"
           "M3_HEAP_NO_LEAK\n" + WORKER)
# Same scenario, now every payload address is a kernel window address.
GUARDED = ("M3_GUARDED_STACKS_ROLLBACK_OK\n"
           "M3_GUARDED_STACKS_MAPPED\n"
           "M3_GUARDED_STACKS_EXECUTED\n"
           "M3_GUARDED_STACKS_RECLAIMED\n")
MARKERS_VM = ("M3_VM_ACTIVE\n"
              "M3_HEAP_ALLOC_OK\n"
              "M3_HEAP_ALIGN_OK\n"
              "M3_HEAP_REUSE_OK\n"
              "M3_HEAP_COALESCE_OK\n"
              "M3_HEAP_CORRUPTION_OK\n"
              "M3_HEAP_NEGATIVE_OK\n"
              "M3_HEAP_OOM_HANDLED\n"
              "M3_HEAP_HANDLES_OK\n"
              "M3_HEAP_JOBS_OK\n"
              "M3_VM_WINDOW_OK\n"
              "M3_HEAP_NO_LEAK\n" + WORKER + GUARDED +
              "M3_VM_HHDM_ALIAS_OK\n"
              "M3_VM_REMAP_OK\n"
              "M3_VM_TABLE_FRAMES_RECLAIMED\n"
              "M3_VM_NO_FRAME_LEAK\n")
# The window is still active (and the fault must therefore come from the window's
# own entries) before these two markers; both fault images stop there.
MARKERS_VM_FAULT = MARKERS_VM[:MARKERS_VM.index("M3_VM_TABLE_FRAMES_RECLAIMED")]
KERNEL = "Hello from HTML Kernel!\nNative code, not a browser.\n"
FAULT_EXIT = 45  # QEMU isa-debug-exit with value 0x16 (M3 exception panic)
HEAP_FAIL_EXIT = 59  # QEMU isa-debug-exit with value 0x1d
VM_FAIL_EXIT = 67  # QEMU isa-debug-exit with value 0x21
WINDOW_BASE = 0xFFFFC00000000000
WINDOW_BYTES = 16 * 4096
PANIC = re.compile(r"M3_EXCEPTION V=0E\nM3_RIP=0x([0-9A-F]{16})\n"
                   r"M3_ERROR=0x([0-9A-F]{16})\nM3_CR2=0x([0-9A-F]{16})\n")
SOURCES = ("boot/page_pool.c", "boot/frame_owner.c", "boot/kernel_vm.c",
           "boot/kernel_heap.c",
           "boot/kernel_handle_pool.c", "boot/kernel_job_queue.c", "boot/kernel_heap_selftest.c", "tests/native/test_kernel_heap.c")
VM_SOURCES = ("boot/page_pool.c", "boot/frame_owner.c", "boot/kernel_vm.c",
              "boot/kernel_heap.c", "boot/kernel_handle_pool.c", "boot/kernel_job_queue.c", "boot/kernel_heap_selftest.c",
              "tests/native/test_kernel_heap_vm.c")


def command(args: list[str], *, timeout: int = 100) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                          check=False, timeout=timeout)


def host_oracle(work: Path, sources: tuple[str, ...], pass_marker: str,
                label: str, sanitizers: str) -> None:
    """The same allocator and the same scenario the guest runs, over a real
    page-aligned 16-page host arena (and, for the window variant, a real mapped
    16-page window plus a real 512-entry page table)."""
    for opt in ("-O0", "-O3"):
        binary = work / f"{label}-{opt[1:]}"
        args = [
            "gcc", "-std=c11", opt, "-Wall", "-Wextra", "-Werror",
            f"-fsanitize={sanitizers}", "-fno-sanitize-recover=all",
            "-I", str(ROOT / "boot"),
            *[str(ROOT / source) for source in sources],
            "-o", str(binary),
        ]
        built = command(args, timeout=90)
        if built.returncode:
            raise AssertionError(f"{label} {opt} host C error: {built.stderr}")
        actual = command([str(binary)], timeout=180)
        if (actual.returncode != 0 or actual.stdout != pass_marker or
                actual.stderr):
            raise AssertionError(f"{label} host oracle {opt}: "
                                 f"{actual.returncode}, {actual.stdout!r}, "
                                 f"{actual.stderr!r}")
        print(f"{label} {opt} SANITIZER({sanitizers}) PASS")


def build(source: Path, iso: Path, cache: Path, work: Path,
          flag: str) -> None:
    result = command([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--source", str(source), "--out", str(iso),
        "--cache-dir", str(cache), "--work-dir", str(work),
        "--test-exit", flag,
    ], timeout=240)
    if result.returncode:
        raise AssertionError(f"{flag} QEMU build failed: {result.stdout}\n"
                             f"{result.stderr}")


def build_vm(source: Path, iso: Path, cache: Path, work: Path,
             extra: tuple[str, ...] = ()) -> None:
    result = command([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--source", str(source), "--out", str(iso),
        "--cache-dir", str(cache), "--work-dir", str(work),
        "--test-exit", "--heap-vm-probe", *extra,
    ], timeout=240)
    if result.returncode:
        raise AssertionError(f"kernel-window build failed: {result.stdout}\n"
                             f"{result.stderr}")


def expect_rejected(iso: Path, base: list[str], extra: list[str], cache: Path,
                    work: Path) -> None:
    """Conflicting proof images must be refused before any ISO is produced."""
    if iso.exists():
        iso.unlink()
    result = command([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--out", str(iso), "--cache-dir", str(cache), "--work-dir", str(work),
        "--test-exit", *base, *extra,
    ], timeout=60)
    if result.returncode == 0:
        raise AssertionError(f"probe accepted conflicting flags {extra}")
    if iso.exists():
        raise AssertionError(f"probe wrote an ISO for {extra}")
    print(f"PROBE CLI REJECTION PASS: {' '.join(base + extra)}")


def window_address(value: int) -> bool:
    return WINDOW_BASE <= value < WINDOW_BASE + WINDOW_BYTES


def expect_panic(output: str, *, error: int, cr2: int | None,
                 rip_matches_cr2: bool, prefix: str) -> None:
    """The image must print exactly the expected markers and then one genuine
    CPU #PF with the documented error code and faulting address."""
    if not output.startswith(prefix):
        raise AssertionError(f"unexpected pre-fault output: {output!r}")
    match = PANIC.fullmatch(output[len(prefix):])
    if match is None:
        raise AssertionError(f"no single genuine CPU #PF: {output!r}")
    rip, code, address = (int(group, 16) for group in match.groups())
    if code != error:
        raise AssertionError(f"page-fault error {code:#x} != {error:#x}")
    if cr2 is not None and address != cr2:
        raise AssertionError(f"CR2 {address:#x} != expected {cr2:#x}")
    if rip_matches_cr2 and rip != address:
        raise AssertionError(f"RIP {rip:#x} != CR2 {address:#x}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "build/.cache")
    parser.add_argument("--work-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--sanitizers", default="undefined,address",
                        help="GCC -fsanitize list for the host oracle "
                             "(CI uses the default; a sandbox that cannot map "
                             "the ASan shadow may pass 'undefined')")
    opts = parser.parse_args()
    opts.work_dir.mkdir(parents=True, exist_ok=True)
    source = ROOT / "examples/kernel.html"
    original = source.read_text(encoding="utf-8")
    if original.count("Hello from HTML Kernel!") != 1:
        raise AssertionError("base HTML kernel fixture was changed")
    with tempfile.TemporaryDirectory(prefix="htmlk-heap-e2e-",
                                     dir=opts.work_dir) as td:
        work = Path(td)
        host_oracle(work, SOURCES, "M3 KERNEL HEAP HOST CONTRACT PASS\n",
                    "M3 HOST KERNEL HEAP", opts.sanitizers)
        host_oracle(work, VM_SOURCES, "M3 KERNEL HEAP VM HOST CONTRACT PASS\n",
                    "M3 HOST KERNEL HEAP VM", opts.sanitizers)

        iso = work / "heap.iso"
        build(source, iso, opts.cache_dir, opts.work_dir, "--heap-probe")
        code, output = boot(iso)
        if code != SUCCESS_EXIT or output != MARKERS + KERNEL:
            raise AssertionError(
                f"M3 actual BIOS QEMU heap probe failed: {code}, {output!r}")
        print("M3 QEMU OWNED-FRAME HEAP ALLOC/WRITE/READ/FREE/REUSE/"
              "COALESCE/CORRUPTION/OOM PASS")

        vm_iso = work / "heap-vm.iso"
        build_vm(source, vm_iso, opts.cache_dir, opts.work_dir)
        code, output = boot(vm_iso, timeout=30)
        if code != SUCCESS_EXIT or output != MARKERS_VM + KERNEL:
            raise AssertionError(
                f"M3 kernel-window heap probe failed: {code}, {output!r}")
        print("M3 QEMU KERNEL-WINDOW HEAP MAP/WRITE/READ/UNMAP/HHDM-ALIAS/"
              "REMAP/TABLE-RECLAIM/NO-LEAK PASS")

        # Also run the shared C runtime probe before a directly emitted
        # HTMLK kernel. Compare the complete output and verify its linked code.
        from test_native_kernel import (compile_kernel_source, linked_text,
                                        emitted_code_is_linked)
        image = compile_kernel_source(original, test_exit=True)
        for flag, markers in (("--heap-probe", MARKERS),
                              ("--heap-vm-probe", MARKERS_VM)):
            direct_iso = work / (flag[2:] + "-native.iso")
            result = command([
                sys.executable, str(ROOT / "scripts/build_boot.py"),
                "--source", str(source), "--out", str(direct_iso),
                "--cache-dir", str(opts.cache_dir), "--work-dir", str(opts.work_dir),
                "--test-exit", flag, "--kernel-native",
            ], timeout=240)
            if result.returncode or "compiler/native_x86.py" not in result.stdout:
                raise AssertionError(f"{flag} native kernel build failed: {result.stdout}\n{result.stderr}")
            if not emitted_code_is_linked(linked_text(direct_iso.with_suffix(".elf")),
                                          image.text, [r.offset for r in image.relocations]):
                raise AssertionError("direct HTMLK kernel bytes not linked")
            code, output = boot(direct_iso, timeout=30)
            if code != SUCCESS_EXIT or output != markers + KERNEL:
                raise AssertionError(f"{flag} direct native kernel boot: {code}, {output!r}")
            print(f"M3 QEMU {flag} + DIRECT HTMLK KERNEL PASS")

        changed = work / "changed.html"
        altered = "Altered HTML runs after the M3 kernel-window heap probe!"
        changed.write_text(original.replace("Hello from HTML Kernel!", altered),
                           encoding="utf-8")
        vm_changed = work / "heap-vm-changed.iso"
        build_vm(changed, vm_changed, opts.cache_dir, opts.work_dir)
        code, output = boot(vm_changed, timeout=30)
        expected = MARKERS_VM + KERNEL.replace("Hello from HTML Kernel!", altered)
        if code != SUCCESS_EXIT or output != expected:
            raise AssertionError(
                f"M3 modified HTML not executed after the window probe: {code}, "
                f"{output!r}")
        if vm_iso.read_bytes() == vm_changed.read_bytes():
            raise AssertionError("M3 kernel-window source mutation kept the ISO")
        print("M3 KERNEL-WINDOW CHANGED-SOURCE PROVENANCE PASS")

        # A revoked window address must fault for the CPU, not for software.
        revoke_iso = work / "heap-vm-revoke.iso"
        build_vm(source, revoke_iso, opts.cache_dir, opts.work_dir,
                 ("--exception-idt", "--heap-vm-revoke-fault"))
        code, output = boot(revoke_iso, timeout=30)
        if code != FAULT_EXIT:
            raise AssertionError(
                f"revoked window page did not fault: {code}, {output!r}")
        expect_panic(output, error=0, cr2=WINDOW_BASE + 3 * 4096,
                     rip_matches_cr2=False,
                     prefix="M3_IDT_READY\n" + MARKERS_VM_FAULT)
        print("M3 QEMU REVOKED WINDOW PAGE GENUINE #PF (error 0) PASS")

        # An instruction fetch from a live, writable, NX heap page must fault,
        # while the same byte executes once the test-only control clears NX.
        nx_iso = work / "heap-vm-nx.iso"
        build_vm(source, nx_iso, opts.cache_dir, opts.work_dir,
                 ("--exception-idt", "--heap-vm-nx-fault"))
        code, output = boot(nx_iso, timeout=30)
        if code != FAULT_EXIT:
            raise AssertionError(
                f"NX heap page was executable: {code}, {output!r}")
        prefix = ("M3_IDT_READY\n" + MARKERS_VM_FAULT +
                  "M3_VM_NX_CONTROL_EXECUTED\n")
        expect_panic(output, error=0x11, cr2=None, rip_matches_cr2=True,
                     prefix=prefix)
        panics = PANIC.search(output)
        if panics is None or not window_address(int(panics.group(3), 16)):
            raise AssertionError(f"NX fault address is not a window page: {output!r}")
        if int(panics.group(3), 16) & 0xFFF != 0x40:
            raise AssertionError(f"NX fault is not at a heap payload: {output!r}")
        print("M3 QEMU NX HEAP PAGE FETCH DENIAL (error 0x11) + RWX CONTROL PASS")

        guard_iso = work / "heap-vm-guard.iso"
        build_vm(source, guard_iso, opts.cache_dir, opts.work_dir,
                 ("--exception-idt", "--heap-vm-guard-fault"))
        code, output = boot(guard_iso, timeout=30)
        if code != FAULT_EXIT:
            raise AssertionError(f"stack guard did not fault: {code}, {output!r}")
        expect_panic(output, error=2, cr2=WINDOW_BASE + 4096 - 8,
                     rip_matches_cr2=False,
                     prefix="M3_IDT_READY\n" +
                     MARKERS_VM[:MARKERS_VM.index("M3_GUARDED_STACKS_EXECUTED")] +
                     "M3_GUARDED_STACK_FAULT_WRITE\n")
        print("M3 REAL QEMU ACTIVE TASK STACK GUARD WRITE #PF (error 2) PASS")
        overflow_iso = work / "heap-vm-guard-overflow.iso"
        build_vm(source, overflow_iso, opts.cache_dir, opts.work_dir,
                 ("--exception-idt", "--tss-ist", "--heap-vm-guard-fault"))
        code, output = boot(overflow_iso, timeout=30)
        if code != FAULT_EXIT:
            raise AssertionError(f"stack push overflow did not fault: {code}, {output!r}")
        expect_panic(output, error=2, cr2=WINDOW_BASE + 4096 - 8,
                     rip_matches_cr2=False,
                     prefix="M3_TSS_IST_READY\nM3_IDT_READY\n" +
                     MARKERS_VM[:MARKERS_VM.index("M3_GUARDED_STACKS_EXECUTED")] +
                     "M3_GUARDED_STACK_FAULT_PUSH\nM3_IST_PF_STACK_OK\n")
        print("M3 REAL QEMU STACK PUSH OVERFLOW #PF ON INDEPENDENT IST2 PASS")
        expect_rejected(work / "guard-no-idt.iso", ["--heap-vm-probe"],
                        ["--heap-vm-guard-fault"], opts.cache_dir, opts.work_dir)
        expect_rejected(work / "guard-no-vm.iso", ["--exception-idt"],
                        ["--heap-vm-guard-fault"], opts.cache_dir, opts.work_dir)
        expect_rejected(work / "guard-conflict.iso",
                        ["--heap-vm-probe", "--exception-idt", "--heap-vm-nx-fault"],
                        ["--heap-vm-guard-fault"], opts.cache_dir, opts.work_dir)

        expect_rejected(work / "conflict1.iso", ["--heap-probe"],
                        ["--heap-vm-probe"], opts.cache_dir, opts.work_dir)
        expect_rejected(work / "conflict2.iso", ["--heap-vm-probe"],
                        ["--memory-probe"], opts.cache_dir, opts.work_dir)
        expect_rejected(work / "conflict3.iso", ["--heap-vm-probe"],
                        ["--paging-probe"], opts.cache_dir, opts.work_dir)
        expect_rejected(work / "conflict4.iso", ["--heap-vm-probe"],
                        ["--heap-vm-revoke-fault"], opts.cache_dir,
                        opts.work_dir)
        expect_rejected(work / "conflict5.iso",
                        ["--heap-vm-probe", "--exception-idt"],
                        ["--heap-vm-revoke-fault", "--heap-vm-nx-fault"],
                        opts.cache_dir, opts.work_dir)
    print("M3 BOUNDED KERNEL HEAP E2E PASS")
    print(f"M3 KERNEL-WINDOW FAIL/FAULT EXIT CODES: {HEAP_FAIL_EXIT} "
          f"(heap fail), {VM_FAIL_EXIT} (window fail), {FAULT_EXIT} (CPU #PF)")


if __name__ == "__main__":
    main()
