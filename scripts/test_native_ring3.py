#!/usr/bin/env python3
"""N3 proof: direct machine-code Ring3 HKEX vs the C/HKEX path, in real QEMU.

For every checked ``user`` program this script builds the same source twice:

* ``compiler/native_x86.py --target user`` — the N3 backend, which emits the
  HKEX bytes directly from the typed IR with no C compiler, assembler or
  linker anywhere in the path;
* ``scripts/build_html_user_image.py`` — the C/HKEX path (generated C, ``gcc``,
  ``ld``, ``objcopy``) that already has real CPL3 evidence.

Each image is then embedded in a real Limine BIOS ISO and executed at CPL3 by
the actual CPU inside QEMU (guarded ``--romfs-run-console`` with the x2APIC
user timeout). The script requires the two runs to produce the same kernel
``M5_*`` report/exit events and requires the native run to prove the exact
``int 0x80`` ABI the kernel enforces (probe 0, report 2/3/4, exit 1).

It also proves: changed source -> changed HKEX and changed CPU output; the
language's zero-divisor and array-bound faults become real syscall aborts with
frame reclaim and a surviving shell; a native image offered as an ``HTML``
program *without* ``--user-app-native-proof`` keeps the legacy single-report
ABI instead of silently gaining one; and a tampered image is rejected before an
ISO exists.

This proves a one-page CPL3 user program on single-vCPU QEMU BIOS. It is not a
kernel, UEFI, SMP or physical-hardware result, and the HKEX checksum is only
corruption detection.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from build_html_user_image import build as build_c_html_image
from compiler.native_x86 import (
    HKE_HEADER_BYTES, HKE_MAX_CODE_BYTES, compile_user_source,
)
from test_boot import ROOT
from test_m5_interactive_run import HTML, build, exercise

#: Examples proved by another real-QEMU gate instead of this one. The long-loop
#: program is the subject of ``scripts/test_m5_ring3_timed_runtime.py``, which
#: boots it from both backends under the mandatory x2APIC limit; proving it here
#: too would only spend two more guests on the same claim.
COVERED_ELSEWHERE = {
    "html-long-loop.html": "scripts/test_m5_ring3_timed_runtime.py",
}

PROGRAMS = (
    # (source file, expected CPL3 events, the run's completion marker)
    ("html-hello.html", [b"M5_C_USER_VALUE=2026\n", b"M5_C_RING3_EXIT_OK\n"],
     b"M5_RUN_DONE\n"),
    ("html-message.html", [b"M5_F2_USER_TEXT=Hello from HTML user mode!\n"],
     b"M5_RUN_DONE\n"),
    ("html-multireport.html", [b"M5_F2_USER_TEXT=tick\n"] * 2 +
     [b"M5_C_USER_VALUE=2026\n"], b"M5_RUN_DONE\n"),
    ("html-i64-report.html", [b"M5_C_USER_VALUE=-2147483648\n",
                              b"M5_C_USER_VALUE=-7\n",
                              b"M5_C_USER_VALUE=-9223372036854775808\n",
                              b"M5_C_USER_VALUE=9223372036854775807\n",
                              b"M5_C_USER_VALUE=0\n",
                              b"M5_C_USER_VALUE=18446744073709551615\n"],
     b"M5_RUN_DONE\n"),
    ("html-u64-report.html", [b"M5_C_USER_VALUE=4294967296\n"] * 2 +
     [b"M5_C_USER_VALUE=18446744073709551615\n",
      b"M5_RUN_EXIT_CODE=7\n"], b"M5_RUN_EXIT_CODE=7\n"),
    ("html-tcc-stress.html", [b"M5_C_USER_VALUE=14\n",
                              b"M5_C_USER_VALUE=4611686018427387904\n",
                              b"M5_C_USER_VALUE=3\n"], b"M5_RUN_DONE\n"),
    ("html-nested-struct-report.html", [b"M5_C_USER_VALUE=10\n",
                                       b"M5_C_USER_VALUE=27\n",
                                       b"M5_C_USER_VALUE=-2\n",
                                       b"M5_F2_USER_TEXT=nested struct\n"],
     b"M5_RUN_DONE\n"),
    ("html-struct-report.html", [b"M5_C_USER_VALUE=-21\n",
                                 b"M5_C_USER_VALUE=4294967295\n",
                                 b"M5_C_USER_VALUE=-1\n",
                                 b"M5_C_USER_VALUE=0\n",
                                 b"M5_C_USER_VALUE=6\n",
                                 b"M5_F2_USER_TEXT=struct parity\n"], b"M5_RUN_DONE\n"),
    # M2-UX28: struct return, by-value parameter, whole copy, struct array
    # element and equality, all through the private aggregate convention.
    ("html-struct-values-report.html", [b"M5_C_USER_VALUE=7\n",
                                        b"M5_C_USER_VALUE=7\n",
                                        b"M5_C_USER_VALUE=14\n",
                                        b"M5_C_USER_VALUE=1\n",
                                        b"M5_F2_USER_TEXT=struct values\n"],
     b"M5_RUN_DONE\n"),
)

# The N3 milestone text asks for a differential at width/sign/overflow,
# control flow, functions, arrays and faults. This one program packs seven
# distinct semantics into the eight-report budget (the last report is the
# required final print), so the same bytes must produce the same values on both
# backends -- and the values must be the language's defined results.
SEMANTICS = '''<program>
  <function name="clamp" params="x:u64" returns="u64">
    <if test="x &gt; 100"><return value="100"/></if>
    <return value="x"/>
  </function>
  <main>
    <array name="v" type="u64" length="4"/>
    <store name="v" index="0" value="5"/>
    <store name="v" index="1" value="9"/>
    <let name="n" type="u64" value="0"/>
    <let name="acc" type="u64" value="0"/>
    <while test="n &lt; 10" max="10">
      <set name="n" value="n + 1"/>
      <if test="n == 3"><continue/></if>
      <if test="n == 6"><break/></if>
      <set name="acc" value="acc + n"/>
    </while>
    <print value="u32(4294967295) + 1"/>
    <print value="i32(2147483647) + 1"/>
    <print value="i32(-2147483648) / i32(-1)"/>
    <print value="i32(-2147483648) % i32(-1)"/>
    <print value="u64(1) &lt;&lt; 64"/>
    <print value="acc + v[0] + v[1]"/>
    <print value="clamp(250) * 2"/>
    <print value="2026"/>
    <halt/>
  </main>
</program>'''

SEMANTICS_EVENTS = [
    b"M5_C_USER_VALUE=0\n",             # u32 wrap 0xffffffff + 1
    b"M5_C_USER_VALUE=-2147483648\n",   # i32 overflow
    b"M5_C_USER_VALUE=-2147483648\n",   # INT_MIN / -1
    b"M5_C_USER_VALUE=0\n",             # INT_MIN % -1
    b"M5_C_USER_VALUE=0\n",             # shift >= width
    b"M5_C_USER_VALUE=26\n",            # while + break/continue + array
    b"M5_C_USER_VALUE=200\n",           # function + if + comparison
    b"M5_C_USER_VALUE=2026\n",          # required final report
    b"M5_C_RING3_EXIT_OK\n",
    b"M5_C_USER_FRAMES_RECLAIMED\n",
    b"M5_RUN_DONE\n",
]

# A three-slot stride, a call during an indexed store, and a signed field
# modified inside the callee. Neither the original nor its neighbours change.
STRUCTS = '''<program>
  <struct name="Sample">
    <field name="id" type="u64"/>
    <field name="weight" type="i32"/>
    <field name="score" type="i32"/>
  </struct>
  <function name="scaled" params="sample:Sample, factor:i32" returns="i32">
    <set name="sample.weight" value="sample.weight * factor"/>
    <return value="sample.weight + sample.score"/>
  </function>
  <main>
    <let name="s" type="Sample"/>
    <set name="s.weight" value="-7"/>
    <set name="s.score" value="1"/>
    <array name="rows" type="Sample" length="3"/>
    <let name="i" value="2"/>
    <set name="rows[1].score" value="19"/>
    <set name="rows[i].id" value="4294967296"/>
    <set name="rows[i].score" value="scaled(s, 3)"/>
    <print value="rows[2].score"/>
    <print value="s.weight"/>
    <print value="rows[1].score"/>
    <print value="rows[i].weight"/>
    <print value="rows[i].id"/>
    <halt/>
  </main>
</program>'''

STRUCT_EVENTS = [b"M5_C_USER_VALUE=-20\n", b"M5_C_USER_VALUE=-7\n",
                 b"M5_C_USER_VALUE=19\n", b"M5_C_USER_VALUE=0\n",
                 b"M5_C_USER_VALUE=4294967296\n", b"M5_C_RING3_EXIT_OK\n"]

# Fault programs: the language defines a fault, and the Ring3 ABI answers
# it with syscall 99 (the C path's htmlk_user_abort) rather than a value.
FAULTS = (
    ("divide-by-zero",
     '<program><main><let name="z" type="u64" value="0"/>'
     '<let name="a" type="u64" value="10"/>'
     '<print value="9"/><print value="a / z"/><halt/></main></program>'),
    ("array-bounds",
     '<program><main><array name="v" type="u64" length="4"/>'
     '<let name="i" type="u64" value="9"/>'
     '<print value="9"/><print value="v[i]"/><halt/></main></program>'),
    ("struct-load",
     '<program><struct name="Pair"><field name="x" type="u64"/>'
     '<field name="y" type="u64"/></struct><main>'
     '<array name="pairs" type="Pair" length="2"/><let name="i" value="2"/>'
     '<print value="9"/><print value="pairs[i].y"/><halt/></main></program>'),
)


def native_image(source: Path, destination: Path) -> bytes:
    """Build the HKEX with the N3 backend and re-parse its own header."""
    image = compile_user_source(source.read_text(encoding="utf-8")).image
    destination.write_bytes(image)
    magic, version, header, flags = struct.unpack("<4sBBH", image[:8])
    assert magic == b"HKEX" and version == 1 and header == HKE_HEADER_BYTES
    assert flags == 0 and image[8:12] == bytes(4) and image[20:32] == bytes(12)
    length = struct.unpack("<I", image[12:16])[0]
    assert 0 < length <= HKE_MAX_CODE_BYTES == 4096 - HKE_HEADER_BYTES
    assert length == len(image) - HKE_HEADER_BYTES
    return image


def trace_events(trace: bytes) -> list[bytes]:
    """The kernel's CPL3 user-program events, in order (timing lines removed)."""
    events = []
    for line in trace.splitlines(keepends=True):
        if line.startswith((b"M5_C_USER_VALUE=", b"M5_F2_USER_TEXT=",
                            b"M5_C_RING3_EXIT_OK", b"M5_RUN_EXIT_CODE=",
                            b"M5_RUN_DONE", b"M5_C_USER_FRAMES_RECLAIMED")):
            events.append(line)
    return events


def prove_pair(workspace: Path, cache: Path, source: Path,
               expected: list[bytes], done: bytes, native: Path,
               images: dict) -> None:
    """Run the same program from both backends and compare real CPU events."""
    hke = native_image(source, native)
    c_image = workspace / (source.stem + "-c.hke")
    build_c_html_image(source, c_image)
    c_hke = c_image.read_bytes()
    assert c_hke != hke, f"{source.name}: backends produced identical bytes?"

    native_iso = workspace / (source.stem + "-native.iso")
    c_iso = workspace / (source.stem + "-c.iso")
    build(ROOT / "examples/kernel.html", native_iso, workspace, cache,
          extra=["--user-app-image", str(native), "--user-app-html-proof",
                 str(source), "--user-app-native-proof", "--user-fault-recover",
                 "--user-timeout"])
    build(ROOT / "examples/kernel.html", c_iso, workspace, cache,
          extra=["--user-app-image", str(c_image), "--user-app-html-proof",
                 str(source), "--user-fault-recover"])

    run = [(b"run /apps/hello.hke\r", done),
           (b"exit\r", b"M5_CONSOLE_EXIT\n" + HTML)]
    native_trace, _ = exercise(native_iso, run, HTML, cpu="qemu64,+x2apic")
    c_trace, _ = exercise(c_iso, run, HTML, cpu="qemu64,+x2apic")

    native_events = trace_events(native_trace)
    c_events = trace_events(c_trace)
    for marker in expected:
        assert marker in native_events, (source.name, marker, native_events)
    # Membership alone cannot detect a lost duplicate or two reversed reports.
    reports = (b"M5_C_USER_VALUE=", b"M5_F2_USER_TEXT=")
    observed = [event for event in native_events if event.startswith(reports)]
    required = [event for event in expected if event.startswith(reports)]
    assert observed == required, (source.name, observed, required)
    assert native_events == c_events, (source.name, native_events, c_events)
    assert b"M5_C_RING3_STACK_OK\n" in native_trace, source.name
    assert b"M5_C_USER_FRAMES_RECLAIMED\n" in native_trace, source.name
    assert b"M5_E_" not in native_trace, (source.name, native_trace)
    images[source.name] = (hashlib.sha256(hke).hexdigest(),
                           len(hke), len(c_hke))
    print(f"PASS {source.name}: native {len(hke)} B / C {len(c_hke)} B, "
          f"identical CPL3 events {[e.decode().strip() for e in native_events]}",
          flush=True)


def main() -> int:
    examples = ROOT / "examples/user-programs"
    missing = ({p.name for p in examples.glob("*.html")}
               - {name for name, _, _ in PROGRAMS}
               - set(COVERED_ELSEWHERE))
    if missing:
        raise AssertionError(f"Ring3 examples missing from the boot proof: {sorted(missing)}")
    failures = 0
    with tempfile.TemporaryDirectory(prefix="htmlk-n3-") as temporary:
        workspace = Path(temporary)
        cache = Path(os.environ.get("HTMLK_CACHE_DIR", str(ROOT / "build/.cache")))
        images: dict[str, tuple[str, int, int]] = {}

        for name, expected, done in PROGRAMS:
            source = examples / name
            try:
                prove_pair(workspace, cache, source, expected, done,
                           workspace / (source.stem + "-native.hke"), images)
            except AssertionError as error:
                failures += 1
                print(f"FAIL {name}: {error}", flush=True)

        for label, body, events in (("semantics", SEMANTICS, SEMANTICS_EVENTS),
                                    ("structs", STRUCTS, STRUCT_EVENTS)):
            source = workspace / f"{label}.html"
            source.write_text(body, encoding="utf-8")
            try:
                prove_pair(workspace, cache, source, events, b"M5_RUN_DONE\n",
                           workspace / f"{label}-native.hke", images)
            except AssertionError as error:
                failures += 1
                print(f"FAIL {label} differential: {error}", flush=True)

        # Determinism and changed-source provenance on the artifact itself.
        source = examples / "html-hello.html"
        original = source.read_text(encoding="utf-8")
        first = compile_user_source(original).image
        assert first == compile_user_source(original).image, "rebuild not identical"
        assert original.count("- 1046") == 1
        changed_source = original.replace("- 1046", "- 1047")
        assert changed_source != original
        changed = compile_user_source(changed_source).image
        assert changed != first, "changed source kept identical bytes"
        mutated = workspace / "changed-hello.html"
        mutated.write_text(changed_source, encoding="utf-8")
        prove_pair(workspace, cache, mutated,
                   [b"M5_C_USER_VALUE=2025\n", b"M5_C_RING3_EXIT_OK\n"],
                   b"M5_RUN_DONE\n", workspace / "changed-hello.hke", images)
        print(f"PASS determinism and source provenance: {len(first)} B -> "
              f"{len(changed)} B", flush=True)

        # A Ring3 fault is the ABI's abort, never a silent value.
        for label, body in FAULTS:
            fault_source = workspace / f"fault-{label}.html"
            fault_source.write_text(body, encoding="utf-8")
            app = workspace / f"fault-{label}.hke"
            native_image(fault_source, app)
            iso = workspace / f"fault-{label}.iso"
            build(ROOT / "examples/kernel.html", iso, workspace, cache,
                  extra=["--user-app-image", str(app), "--user-app-html-proof",
                         str(fault_source), "--user-app-native-proof",
                         "--user-fault-recover", "--user-timeout"])
            trace, _ = exercise(iso, [
                (b"run /apps/hello.hke\r", b"M5_PROMPT> "),
                (b"run /apps/hello.hke\r", b"M5_PROMPT> "),
                (b"exit\r", b"M5_CONSOLE_EXIT\n" + HTML),
            ], HTML, cpu="qemu64,+x2apic")
            report = b"M5_C_USER_VALUE=9\n"
            assert trace.count(b"M5_E_USER_BAD_SYSCALL\n") == 2, trace
            assert trace.count(b"M5_E_BAD_SYSCALL_FRAMES_RECLAIMED\n") == 2, trace
            assert trace.count(report) == 2, trace
            assert b"M5_C_RING3_EXIT_OK" not in trace, trace
            assert b"M5_CONSOLE_FATAL" not in trace, trace
            print(f"PASS {label} fault: two real aborts, frames reclaimed, "
                  f"shell alive and re-runnable", flush=True)

        # No proof, no widening: the same native bytes offered as a plain
        # prebuilt image keep the legacy single numeric report ABI, so the
        # RIP-relative text report is an unknown syscall for that kernel.
        message = examples / "html-message.html"
        app = workspace / "legacy-message.hke"
        native_image(message, app)
        legacy = workspace / "legacy.iso"
        build(ROOT / "examples/kernel.html", legacy, workspace, cache,
              extra=["--user-app-image", str(app), "--user-fault-recover"])
        trace, _ = exercise(legacy, [
            (b"run /apps/hello.hke\r", b"M5_E_BAD_SYSCALL_FRAMES_RECLAIMED\n"),
            (b"exit\r", b"M5_CONSOLE_EXIT\n" + HTML),
        ], HTML)
        assert b"M5_E_USER_BAD_SYSCALL\n" in trace, trace
        assert b"M5_F2_USER_TEXT" not in trace, trace
        print("PASS no native proof: legacy ABI denial, no silent widening",
              flush=True)

        # A tampered image must fail the byte-exact native proof before an ISO
        # is produced.
        broken = bytearray((workspace / "legacy-message.hke").read_bytes())
        broken[-1] ^= 0x20
        tampered = workspace / "tampered.hke"
        tampered.write_bytes(bytes(broken))
        target = workspace / "tampered.iso"
        process = subprocess.run([
            sys.executable, str(ROOT / "scripts/build_boot.py"),
            "--source", str(ROOT / "examples/kernel.html"), "--out", str(target),
            "--cache-dir", str(cache), "--work-dir", str(workspace),
            "--exception-idt", "--tss-ist", "--romfs-run-console",
            "--user-fault-recover", "--user-timeout",
            "--user-app-image", str(tampered),
            "--user-app-html-proof", str(message), "--user-app-native-proof",
        ], capture_output=True, text=True, timeout=180)
        assert process.returncode != 0 and not target.exists(), process.stdout
        print("PASS tampered native image rejected by the byte-exact proof",
              flush=True)

    print()
    for name, (digest, native_size, c_size) in images.items():
        print(f"  {name}: native {native_size} B sha256 {digest[:16]}, "
              f"C/HKEX {c_size} B")
    print("\n" + ("N3 NATIVE RING3 HKEX PROOF PASS" if not failures
                  else f"{failures} N3 FAILURE(S)"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
