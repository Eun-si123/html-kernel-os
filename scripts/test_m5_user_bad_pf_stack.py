#!/usr/bin/env python3
"""M5-E3-H/J/V actual CPL3 #PF on IST2 after poisoning the user RSP.

Real QEMU positive/negative oracles, not a synthetic CPU-frame mock.

M5-E3-V completes this family: when the *poisoned RSP itself* forms the faulting
address, a real `push`/`call`/`pop`/`ret` or a far stack-relative load faults at
0, at RSP-8, at a large displacement or just below the code page, not inside the
single guard page above the stack top. M5-E3-H deliberately left the
not-present forms outside that page fatal (see docs/M5_USER_POISONED_SP.md);
real BIOS QEMU proved each one killed the whole shell with exit 45.
"""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import tempfile

from build_user_image import build as build_image
from test_boot import ROOT, boot
from test_m5_interactive_run import exercise, HTML
from test_m5_user_timeout import build as build_timer, CPU, SPIN_TRACE
from test_m5_user_fault_recovery import build as build_no_timer
from test_m5_user_loader import make_iso as make_legacy
from test_m5_user_bad_ud_stack import BAD_USER_STACKS

PF5 = b'M5_E3_USER_PF5_BAD_RSP_RETIRED\n'
PF7 = b'M5_E3_USER_PF7_BAD_RSP_RETIRED\n'
PF4_SP = b'M5_E3_USER_PF4_POISONED_SP_RETIRED\n'
PF6_SP = b'M5_E3_USER_PF6_POISONED_SP_RETIRED\n'
RECLAIM = b'M5_E_FAULT_FRAMES_RECLAIMED\n'
FAULT = b'M5_ERR_USER_FAULT\n'
GOOD = b'M5_C_USER_FRAMES_RECLAIMED\n'
HTML_USER = ROOT / 'examples/user-programs/html-message.html'
ASM_HEADER = '.section .text\n.global htmlk_user_program_start\nhtmlk_user_program_start:\n'
ASM_END = ' ud2\n.section .note.GNU-stack,"",@progbits\n'
# Five genuine stack instructions whose own stack pointer is already outside
# the task's two mapped private pages. Each real CPU fault address is formed by
# that pointer: push/call write RSP-8 = 0xFFFFFFFFFFFFFFF8, pop reads 0, a
# 0x1000-byte stack displacement reads 0x1000, and RSP at the code page base
# pushes into BASE-8, one page below the private mapping.
POISONED_SP = {
    'sp-push0': ' xorq %rsp,%rsp\n push %rax\n',
    'sp-call0': ' xorq %rsp,%rsp\n call 1f\n1:\n',
    'sp-pop0': ' xorq %rsp,%rsp\n pop %rax\n',
    'sp-far': ' xorq %rsp,%rsp\n mov 0x1000(%rsp),%rax\n',
    'sp-codebase': ' movabsq $0x0000400000000000,%rsp\n push %rax\n',
}
POISONED_MARKER = {'sp-push0': PF6_SP, 'sp-call0': PF6_SP, 'sp-pop0': PF4_SP,
                   'sp-far': PF4_SP, 'sp-codebase': PF6_SP}


def make_bad(root: Path, work: Path) -> Path:
    """Build the poisoned-RSP #PF programs the no-timer boot runs.

    Only the `null` #PF5 stack variant is needed here; the other three
    stack shapes are added later for the timer image so the 16-file ROMFS
    cap stays intact while the supervisor-write #PF7 program fits.
    """
    src = work / 'bad-pf5-null.S'
    src.write_text(ASM_HEADER + f' {BAD_USER_STACKS["null"]}\n'
                   ' movabsq $0xffffffff80001000,%rax\n'
                   ' movq (%rax),%rax\n' + ASM_END)
    build_image(src, root / 'bad-pf5-null.hke')
    src = work / 'bad-pf7-null.S'
    src.write_text(ASM_HEADER + ' xorq %rsp,%rsp\n'
                   ' movabsq $0x0000400000000000,%rax\n'
                   ' movq $0x12,(%rax)\n' + ASM_END)
    build_image(src, root / 'bad-pf7-null.hke')
    # The write form of a real CPL3 #PF7: a store to the inherited present
    # supervisor kernel mapping. With the poisoned RSP it used to fail-stop.
    src = work / 'bad-pf7-super.S'
    src.write_text(ASM_HEADER + ' xorq %rsp,%rsp\n'
                   ' movabsq $0xffffffff80001000,%rax\n'
                   ' movq $0x12,(%rax)\n' + ASM_END)
    build_image(src, root / 'bad-pf7-super.hke')
    # M5-E3-V: the same poisoned RSP, but a non-present user read far from the
    # guard page. M5-E3-H proved this stayed a whole-kernel failure; on merged
    # main `0bf95b5` it is a real CPL3 #PF4 at CR2=0x400000005000 that no gate
    # admitted. It is now owned and retired instead of killing the shell.
    src = work / 'bad-pf4-null.S'
    src.write_text(ASM_HEADER + ' xorq %rsp,%rsp\n'
                   ' movabsq $0x0000400000005000,%rax\n'
                   ' movq (%rax),%rax\n' + ASM_END)
    build_image(src, root / 'bad-pf4-null.hke')
    return work / 'bad-pf5-null.S'


def add_pf5_variants(root: Path, work: Path) -> None:
    for name, stack in BAD_USER_STACKS.items():
        if name == 'null':
            continue
        src = work / f'bad-pf5-{name}.S'
        src.write_text(ASM_HEADER + f' {stack}\n'
                       ' movabsq $0xffffffff80001000,%rax\n'
                       ' movq (%rax),%rax\n' + ASM_END)
        build_image(src, root / f'bad-pf5-{name}.hke')


def make_poisoned_sp(root: Path, work: Path) -> Path:
    first = None
    for name, body in POISONED_SP.items():
        src = work / f'{name}.S'
        src.write_text(ASM_HEADER + body + ASM_END)
        build_image(src, root / f'{name}.hke')
        if first is None: first = src
    assert first is not None
    return first


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='htmlk-bad-user-pf-ist2-') as td:
        work = Path(td)
        cache = Path(os.environ.get('HTMLK_CACHE_DIR', str(ROOT/'build/.cache')))
        romfs = work / 'romfs'
        shutil.copytree(ROOT/'examples/romfs', romfs)
        first = make_bad(romfs, work)
        # Before attempting the x2APIC IRQ path, prove the same CPU IST2
        # user-PF recovery also works with user IF=0 / no timer.
        no_timer = work / 'no-timer.iso'
        build_no_timer(ROOT/'examples/kernel.html', no_timer, work, cache,
                       '--romfs-root', str(romfs),
                       '--user-app-html', str(HTML_USER))
        commands = [
            (b'run /bad-pf5-null.hke\r', FAULT),
            (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
            (b'run /bad-pf7-null.hke\r', FAULT),
            (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
            (b'run /bad-pf7-super.hke\r', FAULT),
            (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
            (b'run /bad-pf4-null.hke\r', PF4_SP),
            (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
            (b'exit\r', b'M5_CONSOLE_EXIT\n'+HTML),
        ]
        out, uart = exercise(no_timer, commands, HTML)
        assert out.count(PF5) == 1 and out.count(PF7) == 2 and out.count(PF4_SP) == 1, out
        assert out.count(PF6_SP) == 0, out
        assert out.count(RECLAIM) == 4 and out.count(GOOD) == 4, out
        assert out.count(b'M3_IST_PF_STACK_OK\n') == 4, out
        assert b'M3_EXCEPTION' not in out and b'M5_CONSOLE_FATAL' not in out, out
        assert b'M5_E2_X2APIC_TIMER_READY' not in out
        print('M5-E3-H/V E1 NO TIMER: actual poisoned-RSP #PF5/#PF7 code-page/'
              '#PF7 supervisor-write/#PF4 owned IST2 recovery PASS')
        # The 16-file ROMFS cap is a safety contract: keep the timer image
        # inside it by dropping the no-timer-only images and adding back the
        # remaining #PF5 stack variants only for this build.
        (romfs / 'bad-pf4-null.hke').unlink()
        (romfs / 'bad-pf7-super.hke').unlink()
        add_pf5_variants(romfs, work)


        timed = work / 'timer.iso'
        build_timer(ROOT/'examples/kernel.html', timed, work, cache,
                    '--romfs-root', str(romfs),
                    '--user-app-html', str(HTML_USER))
        operations = [(b'help\r', b'M5_HELP help ls cat /path run /path exit')]
        for name in BAD_USER_STACKS:
            operations.extend(((f'run /bad-pf5-{name}.hke\r'.encode(), FAULT),
                               (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n')))
        operations.extend(((b'run /bad-pf7-null.hke\r', FAULT),
                           (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
                           (b'run /apps/spin.hke\r', SPIN_TRACE),
                           (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
                           (b'exit\r', b'M5_CONSOLE_EXIT\n'+HTML)))
        for attempt in range(3):
            out, uart = exercise(timed, operations, HTML, cpu=CPU)
            assert out.count(PF5) == 4 and out.count(PF7) == 1, (attempt,out)
            assert out.count(FAULT) == out.count(RECLAIM) == 5, (attempt,out)
            assert out.count(GOOD) == 6, (attempt,out)
            assert out.count(b'M3_IST_PF_STACK_OK\n') == 5, (attempt,out)
            assert out.count(b'M5_E2_TIMEOUT_FRAMES_RECLAIMED\n') == 1, (attempt,out)
            assert out.endswith(b'M5_CONSOLE_EXIT\n'+HTML), (attempt,out)
            print(f'M5-E3-H genuine IST2 #PF5×4/#PF7×1, '
                  f'HTML reruns×6, x2APIC timeout QEMU {attempt+1}/3 PASS')

        # M5-E3-V: genuine stack instructions whose own poisoned pointer forms
        # the fault address. Two complete x2APIC boots, five owned faults and
        # six healthy HTML reruns each, plus one real nonyielding timeout.
        sp_romfs = work / 'romfs-poisoned-sp'
        shutil.copytree(ROOT/'examples/romfs', sp_romfs)
        sp_first = make_poisoned_sp(sp_romfs, work)
        sp_iso = work / 'poisoned-sp.iso'
        build_timer(ROOT/'examples/kernel.html', sp_iso, work, cache,
                    '--romfs-root', str(sp_romfs),
                    '--user-app-html', str(HTML_USER))
        sp_operations = [(b'help\r', b'M5_HELP help ls cat /path run /path exit')]
        for name, marker in POISONED_MARKER.items():
            sp_operations.extend(((f'run /{name}.hke\r'.encode(), marker),
                                  (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n')))
        sp_operations.extend(((b'run /apps/spin.hke\r', SPIN_TRACE),
                              (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
                              (b'run /apps/fault-pf.hke\r', FAULT),
                              (b'run /apps/hello.hke\r', b'M5_RUN_DONE\n'),
                              (b'exit\r', b'M5_CONSOLE_EXIT\n'+HTML)))
        for attempt in range(2):
            out, uart = exercise(sp_iso, sp_operations, HTML, cpu=CPU)
            assert out.count(PF6_SP) == 3 and out.count(PF4_SP) == 2, (attempt,out)
            assert out.count(FAULT) == out.count(RECLAIM) == 6, (attempt,out)
            assert out.count(GOOD) == 7, (attempt,out)
            assert out.count(b'M3_IST_PF_STACK_OK\n') == 6, (attempt,out)
            assert out.count(b'M5_E2_TIMEOUT_FRAMES_RECLAIMED\n') == 1, (attempt,out)
            assert b'M5_E_USER_PF_5' in out, (attempt,out)
            assert b'M3_EXCEPTION' not in out, (attempt,out)
            assert out.endswith(b'M5_CONSOLE_EXIT\n'+HTML), (attempt,out)
            print(f'M5-E3-V genuine poisoned-SP #PF6×3/#PF4×2, '
                  f'HTML reruns×7, x2APIC timeout QEMU {attempt+1}/2 PASS')

        # Older standalone M5-C1 must still fatal-trap a genuinely corrupt
        # user RSP. This preserves the opt-in fault-recovery boundary for both
        # the present-page and the new poisoned-pointer forms.
        legacy = work / 'legacy.iso'
        make_legacy(ROOT/'examples/kernel.html', legacy, work, cache,
                    '--user-app-source', str(first))
        code, output = boot(legacy, timeout=20)
        assert code == 45 and 'M3_EXCEPTION V=0E' in output, (code,output)
        print('M5-E3-H LEGACY M5-C1 REAL #PF V=0E fail-stop exit45 PASS')
        legacy_sp = work / 'legacy-sp.iso'
        make_legacy(ROOT/'examples/kernel.html', legacy_sp, work, cache,
                    '--user-app-source', str(sp_first))
        code, output = boot(legacy_sp, timeout=20)
        assert code == 45 and 'M3_EXCEPTION V=0E' in output, (code,output)
        assert 'M5_E3_USER_PF6_POISONED_SP_RETIRED' not in output, output
        print('M5-E3-V LEGACY M5-C1 REAL poisoned-SP #PF V=0E fail-stop exit45 PASS')


if __name__ == '__main__':
    main()
