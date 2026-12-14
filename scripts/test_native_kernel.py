#!/usr/bin/env python3
"""N4 proof: a native x86-64 kernel object vs the C kernel, in real BIOS QEMU.

For every kernel example this script builds the same source twice:

* ``scripts/build_boot.py --kernel-native`` — the N4 path, which asks
  ``compiler/native_x86.py --target kernel`` for a relocatable ELF64 object
  and links it with the unchanged ``boot/`` runtime. No C compiler and no
  assembler ever see the HTMLK program;
* ``scripts/build_boot.py`` — the generated-C path (``compiler/htmlk.py`` +
  ``gcc``) that already has real BIOS QEMU evidence and remains the oracle.

Each ISO is booted by QEMU's own BIOS with the debugcon trace and the
isa-debug-exit device, and the two runs must agree byte for byte: the same
serial text and the same status (33 for a completed kernel, 35/37 for the
language's zero-divisor and array-bound faults).

The script also proves that the booted kernel really executes the object: the
linked ``kernel.elf`` must contain the exact ``.text`` bytes the backend
emitted, a changed source must change both the object's bytes and the CPU's
output, and the same source compiled twice must be byte-identical.

This proves one single-vCPU BIOS QEMU boot of a ring-0 kernel whose own program
is machine code emitted in this repository. It is not a UEFI, SMP or physical
hardware result, and the framebuffer channel is not wired on this path.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.native_x86 import (  # noqa: E402
    KERNEL_BACKEND_ID, KERNEL_SYMBOL, compile_kernel_source,
)
from test_boot import SUCCESS_EXIT, boot  # noqa: E402

# Keep an explicit list so a removed example still fails the boot proof.
PROGRAMS = (
    "array-kernel.html",
    "division-kernel.html",
    "else-kernel.html",
    "elseif-kernel.html",
    "framebuffer-kernel.html",
    "functions-kernel.html",
    "human-agent-hello.html",
    "kernel.html",
    "m2-exercises-kernel.html",
    "math-kernel.html",
    "nested-structs-kernel.html",
    "scoped-functions-kernel.html",
    "signed-bits-kernel.html",
    "structs-kernel.html",
    "switch-structs-kernel.html",
    "u32-kernel.html",
    "while-kernel.html",
)
BUILD_TIMEOUT = 300
BOOT_TIMEOUT = 20

# The callee doubles its own copy (area = 6 * 4). Both originals stay at 3.
EXPECTED_OUTPUT = {
    "switch-structs-kernel.html": (
        "Switch and struct members!\n3\n4\n24\n3\n3\n11\n19\nsix\n"
        "switch and struct PASS\n"),
}

# A dynamic zero divisor and a dynamic out-of-range index: the two faults the
# language defines and the C kernel reports on debugcon with a distinct exit.
FAULT_DIVIDE = ('<kernel arch="x86_64"><onboot>'
                '<print>Native kernel divide fault</print>'
                '<let name="a" type="u64" value="10"/>'
                '<let name="z" type="u64" value="0"/>'
                '<print value="a / z"/><halt/>'
                '</onboot></kernel>')
FAULT_BOUNDS = ('<kernel arch="x86_64"><onboot>'
                '<print>Native kernel bounds fault</print>'
                '<array name="v" type="u64" length="4"/>'
                '<let name="i" type="u64" value="9"/>'
                '<print value="v[i]"/><halt/>'
                '</onboot></kernel>')
FAULT_STRUCT_STORE = (
    '<kernel arch="x86_64"><struct name="Pair">'
    '<field name="x" type="u64"/><field name="y" type="u64"/></struct>'
    '<onboot><array name="pairs" type="Pair" length="2"/>'
    '<let name="i" value="2"/><set name="pairs[i].y" value="1"/>'
    '<print value="pairs[0].x"/><halt/></onboot></kernel>')


def build_iso(source: Path, out: Path, cache: Path, work: Path, *,
              native: bool) -> str:
    """Build one Limine ISO, returning the build log for provenance checks."""
    command = [sys.executable, str(ROOT / "scripts/build_boot.py"),
               "--source", str(source), "--out", str(out),
               "--cache-dir", str(cache), "--work-dir", str(work),
               "--test-exit"]
    if native:
        command.append("--kernel-native")
    result = subprocess.run(command, capture_output=True, text=True,
                            timeout=BUILD_TIMEOUT, check=False)
    if result.returncode:
        raise AssertionError(f"{'native' if native else 'C'} build failed for "
                            f"{source.name}:\n{result.stdout[-4000:]}")
    return result.stdout


def linked_text(elf: Path) -> bytes:
    """The linked kernel's ``.text`` bytes, extracted with objcopy."""
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
        path = Path(handle.name)
    try:
        subprocess.run(["objcopy", "-O", "binary", "--only-section=.text",
                        str(elf), str(path)], check=True, capture_output=True,
                       timeout=120)
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def emitted_code_is_linked(linked: bytes, text: bytes,
                           relocation_offsets) -> bool:
    """True when ``linked`` contains ``text``, ignoring the relocated disp32s.

    The object's ``R_X86_64_PC32`` fields are rewritten by the linker, so those
    four-byte windows are wildcards; every other byte must match at one offset.
    """
    wild = set()
    for offset in relocation_offsets:
        wild.update(range(offset, offset + 4))
    first_solid = next((index for index in range(len(text))
                        if index not in wild), None)
    if first_solid is None:  # pragma: no cover - a code section that is all fields
        return True
    marker = bytes([text[first_solid]])
    start = 0
    while True:
        index = linked.find(marker, start)
        if index < 0:
            return False
        begin = index - first_solid
        if 0 <= begin and begin + len(text) <= len(linked):
            if all(position in wild or linked[begin + position] == text[position]
                   for position in range(len(text))):
                return True
        start = index + 1


def prove(source: Path, work: Path, cache: Path, *, expected_text: str | None = None,
          expected_code: int = SUCCESS_EXIT) -> dict:
    """Build both ISOs for one source and require identical real-CPU behaviour."""
    stem = source.stem
    native_iso = work / f"{stem}-native.iso"
    c_iso = work / f"{stem}-c.iso"
    native_log = build_iso(source, native_iso, cache, work, native=True)
    c_log = build_iso(source, c_iso, cache, work, native=False)

    # The native build must not generate or compile any C for this program.
    for forbidden in ("compiler/htmlk.py", "kernel.c"):
        if forbidden in native_log:
            raise AssertionError(f"{stem}: native build mentioned {forbidden}:\n"
                                 f"{native_log[-2000:]}")
    if "compiler/native_x86.py" not in native_log:
        raise AssertionError(f"{stem}: native build did not run the native "
                             f"backend:\n{native_log[-2000:]}")

    image = compile_kernel_source(source.read_text(encoding="utf-8"),
                                  test_exit=True)
    text = linked_text(native_iso.with_suffix(".elf"))
    if not emitted_code_is_linked(text, image.text,
                                  [item.offset for item in image.relocations]):
        raise AssertionError(f"{stem}: the booted kernel.elf does not contain "
                             f"the native .text ({len(image.text)} bytes)")

    native_code, native_out = boot(native_iso, timeout=BOOT_TIMEOUT)
    c_code, c_out = boot(c_iso, timeout=BOOT_TIMEOUT)
    if (native_code, native_out) != (c_code, c_out):
        raise AssertionError(
            f"{stem}: native exit={native_code} trace={native_out!r} != "
            f"C exit={c_code} trace={c_out!r}")
    if native_code != expected_code:
        raise AssertionError(f"{stem}: exit {native_code}, expected {expected_code}; "
                             f"trace={native_out!r}")
    if source.name in EXPECTED_OUTPUT and native_out != EXPECTED_OUTPUT[source.name]:
        raise AssertionError(f"{stem}: unexpected complete trace {native_out!r}")
    if expected_text is not None and expected_text not in native_out:
        raise AssertionError(f"{stem}: {expected_text!r} missing from "
                             f"{native_out!r}")
    if not native_out:
        raise AssertionError(f"{stem}: the kernel produced no debugcon output")
    print(f"PASS {stem}: exit={native_code} identical C/native trace "
          f"({len(native_out)} bytes, native .text {len(image.text)} bytes, "
          f"{len(image.relocations)} PC32 relocations)", flush=True)
    return {"text": len(image.text), "rodata": len(image.rodata),
            "relocations": len(image.relocations),
            "obj": hashlib.sha256(image.obj).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=Path(os.environ.get(
        "HTMLK_CACHE_DIR", str(ROOT / "build/.cache"))))
    parser.add_argument("--work-dir", type=Path, default=Path(os.environ.get(
        "HTMLK_WORK_DIR", str(ROOT / "build"))))
    args = parser.parse_args()
    args.work_dir.mkdir(parents=True, exist_ok=True)

    missing = {p.name for p in (ROOT / "examples").glob("*-kernel.html")} - set(PROGRAMS)
    if missing:
        raise AssertionError(f"kernel examples missing from the boot proof: {sorted(missing)}")

    failures = 0
    sizes: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="htmlk-n4-", dir=args.work_dir) as temporary:
        work = Path(temporary)

        # 1. Every kernel example: same source, two backends, one CPU trace.
        for name in PROGRAMS:
            source = ROOT / "examples" / name
            if not source.is_file():
                failures += 1
                print(f"FAIL {name}: missing example", flush=True)
                continue
            try:
                sizes[name] = prove(source, work, args.cache_dir)
            except AssertionError as error:
                failures += 1
                print(f"FAIL {name}: {error}", flush=True)

        # 2. A reported value the source decides, not a constant in the build.
        baseline = (ROOT / "examples/kernel.html").read_text(encoding="utf-8")
        greeting = "Hello from HTML Kernel!"
        if baseline.count(greeting) != 1:
            raise AssertionError("kernel.html fixture unexpectedly changed")
        changed_source = work / "changed-kernel.html"
        changed_source.write_text(
            baseline.replace(greeting, "Changed source, native object boot!"),
            encoding="utf-8")
        try:
            prove(changed_source, work, args.cache_dir,
                  expected_text="Changed source, native object boot!\n")
        except AssertionError as error:
            failures += 1
            print(f"FAIL source mutation: {error}", flush=True)

        # 3. Rebuild determinism and changed-source provenance of the object.
        first = compile_kernel_source(baseline, test_exit=True)
        second = compile_kernel_source(baseline, test_exit=True)
        changed = compile_kernel_source(
            baseline.replace(greeting, "Changed source, native object boot!"),
            test_exit=True)
        if first.obj != second.obj:
            failures += 1
            print("FAIL determinism: two builds of one source differ", flush=True)
        elif first.text == changed.text:
            failures += 1
            print("FAIL provenance: changed source kept identical .text", flush=True)
        else:
            print(f"PASS determinism and source provenance: object "
                  f"sha256 {hashlib.sha256(first.obj).hexdigest()[:16]} -> "
                  f"{hashlib.sha256(changed.obj).hexdigest()[:16]}", flush=True)

        # 4. Both fault paths: the language's marker and the C kernel's status.
        for label, body, marker, status in (
                ("divide-by-zero", FAULT_DIVIDE, "HTMLK_DIVIDE_BY_ZERO\n", 35),
                ("array-bounds", FAULT_BOUNDS, "HTMLK_ARRAY_BOUNDS\n", 37),
                ("struct-store", FAULT_STRUCT_STORE, "HTMLK_ARRAY_BOUNDS\n", 37)):
            source = work / f"fault-{label}.html"
            source.write_text(body, encoding="utf-8")
            try:
                prove(source, work, args.cache_dir, expected_text=marker,
                      expected_code=status)
            except AssertionError as error:
                failures += 1
                print(f"FAIL {label}: {error}", flush=True)

        # 5. The framebuffer channel is a documented N4 limit, not a silent gap.
        refused = work / "refused.iso"
        process = subprocess.run([
            sys.executable, str(ROOT / "scripts/build_boot.py"),
            "--source", str(ROOT / "examples/kernel.html"), "--out", str(refused),
            "--cache-dir", str(args.cache_dir), "--work-dir", str(work),
            "--kernel-native", "--video-console", "--test-exit",
        ], capture_output=True, text=True, timeout=BUILD_TIMEOUT, check=False)
        if process.returncode == 0 or refused.exists():
            failures += 1
            print("FAIL framebuffer refusal: --kernel-native --video-console built",
                  flush=True)
        else:
            print("PASS framebuffer limit: --kernel-native --video-console refused",
                  flush=True)

    print()
    for name, size in sizes.items():
        print(f"  {name}: .text {size['text']} B, .rodata {size['rodata']} B, "
              f"{size['relocations']} relocations, object "
              f"sha256 {size['obj'][:16]}")
    print(f"\nBackend {KERNEL_BACKEND_ID} defines global symbol {KERNEL_SYMBOL}.")
    print("\n" + ("N4 NATIVE KERNEL OBJECT + BIOS QEMU DIFFERENTIAL PASS"
                  if not failures else f"{failures} N4 FAILURE(S)"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
