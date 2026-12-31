#!/usr/bin/env python3
"""Ring3 general-purpose runtime under the mandatory x2APIC CPU-time limit.

Owner decision 2026-12-31: HTML-compiled Ring3 programs have no static loop,
work or report caps. What stops a runaway program is the real local x2APIC
timer, which every HTML Ring3 build now enables (scripts/build_boot.py). This
real BIOS QEMU gate proves the three halves of that claim on one guest:

* an unbounded <while> of 100000 iterations (five times the old 20000-step
  budget) that streams 12 reports (the old cap was 8) finishes normally, both
  as the generated-C image and as the N3 direct-backend image;
* an HTML program that loops forever is stopped by a genuine timer IRQ, its six
  pages are reclaimed and the UART shell keeps working;
* an HTML program that reports forever (streaming output) is stopped the same
  way, after it has delivered far more than eight reports;

and after each runaway the healthy program runs again and the original HTML
kernel still produces its exact output. The build also refuses an HTML Ring3
image without the guarded run console, so no HTML Ring3 run is untimed.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import re
import time

from test_boot import ROOT, SUCCESS_EXIT
from test_m5_interactive_run import BASE, HTML
from test_m5_user_timeout import CPU, TIMER
from test_m5_html_user_text import build

sys.path.insert(0, str(ROOT))
from compiler.ir import lower  # noqa: E402
from compiler.native_x86 import compile_user_program  # noqa: E402

PROGRAMS = ROOT / 'examples/user-programs'
LONG = PROGRAMS / 'html-long-loop.html'
# Non-terminating on purpose, so they live outside examples/ (which every
# example sweep runs to completion).
RUNAWAYS = ROOT / 'tests/fixtures/ring3'
RUNAWAY = RUNAWAYS / 'html-runaway.html'
STREAM = RUNAWAYS / 'html-runaway-reports.html'
SUM = 5000050000
LONG_VALUES = [SUM // k for k in range(1, 11)]
LONG_REPORTS = (b''.join(b'M5_C_USER_VALUE=%d\n' % value for value in LONG_VALUES)
                + b'M5_F2_USER_TEXT=loop done\n'
                + b'M5_C_USER_VALUE=%d\n' % SUM)
DONE = b'M5_C_RING3_EXIT_OK\nM5_C_USER_FRAMES_RECLAIMED\nM5_RUN_DONE\nM5_PROMPT> '
TIMEOUT_TAIL = (b'M5_E2_REAL_USER_IRQ_LIMIT\nM5_E2_CPL3_TIMEOUT\n'
                b'M5_E2_TIMEOUT_FRAMES_RECLAIMED\nM5_ERR_USER_TIMEOUT\nM5_PROMPT> ')


#: A run that finishes may still take up to three verified timer IRQs (the
#: fourth ends it), depending on host speed; their trace lines are not part of
#: the program's output, so expected transcripts are compared without them.
TICK = re.compile(rb'M5_E2_REAL_USER_IRQ_[0-9]+\n')


def without_ticks(data: bytes) -> bytes:
    return TICK.sub(b'', data)


def exercise(iso: Path, instructions: list[tuple[bytes, bytes]]) -> tuple[bytes, bytes]:
    """test_m5_interactive_run.exercise, but COM1 stdout is drained live.

    A streaming program can print more than a pipe buffer holds before the
    timer stops it; an undrained stdout pipe would stall the emulated UART
    and with it the guest. Same QEMU machine, same checks otherwise.
    """
    with tempfile.TemporaryDirectory(prefix='ring3-timed-serial-') as temporary:
        debug = Path(temporary) / 'debugcon.log'
        guest = subprocess.Popen(
            ['qemu-system-x86_64', '-M', 'q35', '-m', '256M', '-cpu', CPU,
             '-cdrom', str(iso), '-boot', 'd', '-display', 'none', '-monitor', 'none',
             '-net', 'none', '-serial', 'stdio', '-debugcon', f'file:{debug}',
             '-global', 'isa-debugcon.iobase=0xe9',
             '-device', 'isa-debug-exit,iobase=0xf4,iosize=0x04', '-no-reboot'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        uart = bytearray()

        def drain() -> None:
            assert guest.stdout is not None
            while chunk := guest.stdout.read1(65536):
                uart.extend(chunk)
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()

        def current() -> bytes:
            return without_ticks(debug.read_bytes() if debug.is_file() else b'')

        def until(data: bytes, count: int, seconds: float = 60) -> bytes:
            start = time.monotonic()
            while time.monotonic() - start < seconds:
                transcript = current()
                if transcript.count(data) >= count:
                    return transcript
                if guest.poll() is not None:
                    raise AssertionError(('early exit', guest.returncode, data, transcript[-3000:]))
                time.sleep(.02)
            raise AssertionError(('guest timeout', data, current()[-3000:]))
        try:
            assert until(BASE, 1) == BASE, current()
            previous = BASE
            for payload, expected in instructions:
                target = current().count(expected) + 1
                for byte in payload:
                    assert guest.stdin is not None
                    guest.stdin.write(bytes((byte,)))
                    guest.stdin.flush()
                    time.sleep(.007)
                result = until(expected, target)
                assert result.startswith(previous)
                previous = result
            guest.stdin.close()
            guest.wait(timeout=30)
            reader.join(timeout=10)
            result = current()
            assert guest.returncode == SUCCESS_EXIT, (guest.returncode, result[-3000:])
            return result, without_ticks(bytes(uart))
        finally:
            if guest.poll() is None:
                guest.kill()
                guest.wait(timeout=5)


def native_image(source: Path, out: Path) -> None:
    out.write_bytes(compile_user_program(lower(source.read_text(), target='user')).image)


def refused_without_timer(work: Path) -> None:
    """No HTML Ring3 image can be built into an untimed (non-console) mode."""
    out = work / 'untimed.iso'
    for flags in (('--user-loader-probe', '--exception-idt', '--tss-ist'),
                  ('--exception-idt', '--tss-ist')):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/build_boot.py'),
             '--source', str(ROOT / 'examples/kernel.html'),
             '--user-app-html', str(LONG), '--out', str(out), *flags],
            cwd=ROOT, capture_output=True, text=True, timeout=60)
        assert result.returncode != 0 and not out.exists(), (flags, result.stderr)
    print('RING3 TIMED: HTML RING3 BUILD WITHOUT THE x2APIC RUN CONSOLE REFUSED')


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='htmlk-ring3-timed-') as folder:
        work = Path(folder)
        cache = Path(os.getenv('HTMLK_CACHE_DIR', str(ROOT / 'build/.cache')))
        refused_without_timer(work)
        romfs = work / 'romfs'
        shutil.copytree(ROOT / 'examples/romfs', romfs)
        native_image(LONG, romfs / 'long-n3.hke')
        native_image(RUNAWAY, romfs / 'runaway.hke')
        native_image(STREAM, romfs / 'stream.hke')
        iso = work / 'ring3-timed.iso'
        # Deliberately no --user-timeout / --user-fault-recover: the HTML app
        # makes the guarded x2APIC timeout mode mandatory by itself.
        command = [sys.executable, str(ROOT / 'scripts/build_boot.py'),
                   '--source', str(ROOT / 'examples/kernel.html'),
                   '--user-app-html', str(LONG), '--romfs-root', str(romfs),
                   '--out', str(iso), '--work-dir', str(work), '--cache-dir', str(cache),
                   '--exception-idt', '--tss-ist', '--romfs-run-console', '--test-exit']
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                timeout=180)
        assert result.returncode == 0 and 'HKEX_HTML_USER_IMAGE_BYTES=' in result.stdout, (
            result.stdout, result.stderr)
        print('RING3 TIMED: HTML APP BUILD ENABLED THE x2APIC TIMEOUT BY ITSELF')
        for trial in range(2):
            operations = [
                (b'run /apps/hello.hke\r', LONG_REPORTS + DONE),
                (b'run /long-n3.hke\r', LONG_REPORTS + DONE),
                (b'run /runaway.hke\r', TIMEOUT_TAIL),
                (b'run /apps/hello.hke\r', LONG_REPORTS + DONE),
                (b'run /stream.hke\r', TIMEOUT_TAIL),
                (b'status\r', b'M5_STATUS completed=5 ok=3 nonzero=0 fault=0 '
                              b'syscall=0 timeout=2\n'),
                (b'inspect 1\r', b'M5_INSPECT id=1 result=ok exit=0 reports=12 '
                                 b'frames_reclaimed=6 verified_irq_ticks='),
                (b'run /long-n3.hke\r', LONG_REPORTS + DONE),
                (b'exit\r', b'M5_CONSOLE_EXIT\n' + HTML),
            ]
            log, uart = exercise(iso, operations)
            assert log.startswith(BASE) and log.endswith(b'M5_CONSOLE_EXIT\n' + HTML)
            assert log.count(TIMER) == 6, (trial, log[-4000:])
            assert log.count(LONG_REPORTS + DONE) == 4, (trial, log[-4000:])
            assert uart.count(LONG_REPORTS) == 4, (trial, uart[-4000:])
            assert log.count(b'M5_E2_CPL3_TIMEOUT\n') == 2
            assert log.count(b'M5_E2_TIMEOUT_FRAMES_RECLAIMED\n') == 2
            assert log.count(b'M5_C_USER_FRAMES_RECLAIMED\n') == 4
            # The runaway loop never reaches its final report.
            runaway = log.split(b'M5_RUN_START /runaway.hke\n', 1)[1]
            runaway = runaway.split(b'M5_ERR_USER_TIMEOUT\n', 1)[0]
            assert b'M5_C_USER_VALUE=' not in runaway, runaway
            # The streaming program delivered far more than the old 8 reports,
            # consecutively from 1, before the timer stopped it.
            stream = log.split(b'M5_RUN_START /stream.hke\n', 1)[1]
            stream = stream.split(b'M5_ERR_USER_TIMEOUT\n', 1)[0]
            values = [int(line.split(b'=', 1)[1]) for line in stream.split(b'\n')
                      if line.startswith(b'M5_C_USER_VALUE=')]
            assert len(values) > 8 and values == list(range(1, len(values) + 1)), values[:20]
            assert b'M5_CONSOLE_FATAL' not in log and b'M5_E2_TICK_BUDGET_OVERFLOW' not in log
            print(f'RING3 TIMED QEMU {trial + 1}/2: 100000-ITERATION LOOP + 12 REPORTS '
                  f'(GCC AND N3), RUNAWAY LOOP AND {len(values)}-REPORT STREAM '
                  'STOPPED BY REAL x2APIC IRQ, SHELL AND KERNEL SURVIVE', flush=True)
    print('RING3 TIMED GENERAL-PURPOSE RUNTIME PASS')


if __name__ == '__main__':
    main()
