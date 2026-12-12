#!/usr/bin/env python3
"""M5-E3-G/P genuine CPL3 #GP with poisoned or intact user RSP -> task abort.

Regression: a real PRIVILEGED_IO with RSP=0 previously killed the whole kernel
(QEMU exit 45). M5-E3-P additionally reproduces that a real CPL3 segment-register
load against a kernel GDT descriptor (legacy selector error word 0x10) killed the
whole kernel for BOTH an intact and a poisoned user stack. Covers the exact
5-word CPU exception frame plus the separate 6-word selector error-word class;
never software simulated messages or the 160-byte timer/syscall IRQ frame.

The ROMFS limit is 16 files, so the timer image keeps the four original
error-zero poisoned-stack variants plus one selector variant; the no-timer image
carries all three selector cases (intact, null stack, kernel stack).
"""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import tempfile
from build_user_image import build as build_image
from test_boot import ROOT,boot
from test_m5_html_user_text import TRACE, TEXT
from test_m5_interactive_run import exercise,BASE,HTML
from test_m5_user_timeout import build,CPU,SPIN_TRACE,TIMER
from test_m5_user_fault_recovery import build as build_no_timer
from test_m5_user_loader import make_iso as make_legacy

# Reuse the exact independent bad-user-RSP fixtures from the #UD suite.
from test_m5_user_bad_ud_stack import BAD_USER_STACKS
MARKER=b'M5_E3_USER_GP_BAD_RSP_RETIRED\n'
SELECTOR_MARKER=b'M5_E3_USER_GP_SEL_BAD_RSP_RETIRED\n'
STRICT_SELECTOR=b'M5_E_USER_GP_SEL\n'
IDT_MARKER=b'M5_E3_USER_GP_IDT_BAD_RSP_RETIRED\n'
STRICT_IDT=b'M5_E_USER_GP_IDT\n'
FAULT=b'M5_ERR_USER_FAULT\n'
RECLAIM=b'M5_E_FAULT_FRAMES_RECLAIMED\n'
GOOD=b'M5_C_USER_FRAMES_RECLAIMED\n'


def selector_load(stack:str='')->str:
    """CPL3 kernel-GDT selector load -> genuine CPU #GP(selector) error 0x10."""
    return (f' {stack}\n' if stack else '')+' movw $0x10,%ax\n movw %ax,%ds\n ud2\n'


def write_app(path:Path, body:str, out:Path)->None:
    path.write_text('.section .text\n.global htmlk_user_program_start\n'
                    'htmlk_user_program_start:\n'+body+
                    '.section .note.GNU-stack,"",@progbits\n')
    build_image(path,out)


def main()->None:
    with tempfile.TemporaryDirectory(prefix='htmlk-bad-user-gp-') as td:
        work=Path(td)
        cache=Path(os.environ.get('HTMLK_CACHE_DIR',str(ROOT/'build/.cache')))
        # Separate roots: the immutable ROMFS is capped at 16 files and the
        # timer image additionally needs the non-yielding spin program.
        def prepare_root(named:str, error0:tuple[str,...], selector:tuple[str,...],
                         intact:bool)->Path:
            root=work/named
            shutil.copytree(ROOT/'examples/romfs',root)
            for name in error0:
                write_app(work/(name+'.S'),
                          f' {BAD_USER_STACKS[name]}\n movb $0x41,%al\n'
                          ' outb %al,$0xe9\n ud2\n',
                          root/(f'bad-gp-{name}.hke'))
            for name in selector:
                write_app(work/(f'sel-{name}.S'),
                          selector_load(BAD_USER_STACKS[name]),
                          root/(f'bad-gp-sel-{name}.hke'))
            if intact:
                # Intact user stack: the same real selector #GP must also stay
                # a per-process failure, not the whole-kernel panic seen before.
                build_image(ROOT/'examples/user-programs/fault-gp-sel.S',
                            root/'gp-sel-valid.hke')
            return root
        no_timer_root=prepare_root('romfs-no-timer',('null',),('null','kernel'),True)
        # No timer: #GP recovery must work from the real CPU privilege
        # transition with an intact stack and with two corrupted user RSPs.
        no_timer=work/'no-timer.iso'
        build_no_timer(ROOT/'examples/kernel.html',no_timer,work,cache,
                       '--romfs-root',str(no_timer_root),
                       '--user-app-html',str(ROOT/'examples/user-programs/html-message.html'))
        expected_good=TRACE.replace(TIMER,b'')
        e1_actions=[
           (b'run /bad-gp-null.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'run /gp-sel-valid.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'run /bad-gp-sel-null.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'run /bad-gp-sel-kernel.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML),
        ]
        trace,uart=exercise(no_timer,e1_actions,HTML)
        assert trace.count(MARKER)==1,trace
        assert trace.count(STRICT_SELECTOR)==1,trace
        assert trace.count(SELECTOR_MARKER)==2,trace
        assert trace.count(RECLAIM)==4,trace
        assert trace.count(GOOD)==4,trace
        assert trace.count(FAULT)==4,trace
        assert trace.count(expected_good)==4,(trace,uart)
        assert uart.count(TEXT)==4 and uart.count(FAULT)==4,(trace,uart)
        assert b'M3_EXCEPTION' not in trace,trace
        assert b'M5_E2_X2APIC_TIMER_READY' not in trace
        print('M5-E3-G/P E1 NO-TIMER: ACTUAL PRIVILEGED_IO AND GDT SELECTOR #GP '
              'ABORT ONLY THE TASK, PRIVATE FRAME RECLAIM, UART RERUN PASS',flush=True)
        iso=work/'timer.iso'
        timer_root=prepare_root('romfs-timer',tuple(BAD_USER_STACKS),('null',),False)
        build(ROOT/'examples/kernel.html',iso,work,cache,
              '--romfs-root',str(timer_root),
              '--user-app-html',str(ROOT/'examples/user-programs/html-message.html'))
        operations=[(b'help\r',b'M5_HELP help ls cat /path run /path exit')]
        for name in BAD_USER_STACKS:
            operations.extend(((f'run /bad-gp-{name}.hke\r'.encode(),FAULT),
                               (b'run /apps/hello.hke\r',TRACE)))
        operations.append((b'run /bad-gp-sel-null.hke\r',FAULT))
        operations.append((b'run /apps/hello.hke\r',TRACE))
        operations.extend(((b'run /apps/spin.hke\r',SPIN_TRACE),
                           (b'run /apps/hello.hke\r',TRACE),
                           (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML)))
        faults=len(BAD_USER_STACKS)+1
        for attempt in range(3):
            trace,uart=exercise(iso,operations,HTML,cpu=CPU)
            assert trace.startswith(BASE) and trace.endswith(b'M5_CONSOLE_EXIT\n'+HTML)
            assert trace.count(MARKER)==len(BAD_USER_STACKS),(attempt,trace)
            assert trace.count(SELECTOR_MARKER)==1,(attempt,trace)
            assert trace.count(RECLAIM)==faults,(attempt,trace)
            assert trace.count(FAULT)==faults,(attempt,trace)
            assert trace.count(b'M5_E2_TIMEOUT_FRAMES_RECLAIMED\n')==1,(attempt,trace)
            assert trace.count(GOOD)==faults+1,(attempt,trace)
            assert trace.count(TRACE)==faults+1,(attempt,trace)
            assert uart.count(TEXT)==faults+1,(attempt,uart)
            assert uart.count(FAULT)==faults,(attempt,uart)
            assert b'M3_EXCEPTION V=0D' not in trace
            assert b'M4_USER_FRAME_LEAK' not in trace
            assert b'M5_E2_UNTRUSTED_RING3_IRQ_CONTEXT' not in trace
            print(f'M5-E3-G/P QEMU {attempt+1}/3: {len(BAD_USER_STACKS)} INVALID RSP '
                  'PRIVILEGED_IO + 1 INVALID RSP GDT SELECTOR #GP, '
                  f'{faults+1} HTML RERUNS, TRUE x2APIC, NO FATAL PASS',flush=True)
        legacy=work/'legacy.iso'
        make_legacy(ROOT/'examples/kernel.html',legacy,work,cache,
                    '--user-app-source',str(work/'null.S'))
        code,log=boot(legacy,timeout=18)
        assert code==45 and 'M3_EXCEPTION V=0D' in log,(code,log)
        assert 'M5_E3_USER_GP_BAD_RSP_RETIRED' not in log and 'M5_RUN_DONE' not in log
        print('M5-E3-G LEGACY M5-C1 #GP WITH BAD RSP REMAINS FAIL-STOP EXIT45',flush=True)
        # The same real selector #GP must stay fatal without the opt-in guard.
        selector_legacy=work/'selector-legacy.iso'
        make_legacy(ROOT/'examples/kernel.html',selector_legacy,work,cache,
                    '--user-app-source',str(ROOT/'examples/user-programs/fault-gp-sel.S'))
        code,log=boot(selector_legacy,timeout=18)
        assert code==45 and 'M3_EXCEPTION V=0D' in log,(code,log)
        assert 'M3_ERROR=0x0000000000000010' in log,log
        assert 'M5_E_USER_GP_SEL' not in log and 'M5_RUN_DONE' not in log
        print('M5-E3-P LEGACY NON-OPT-IN GDT SELECTOR #GP REMAINS FAIL-STOP EXIT45',flush=True)

        # M5-E3-U: a CPL3 `int n` targeting a gate the kernel does not publish
        # for user calls raises a genuine #GP whose error word is the IDT index
        # (EXT=0, IDT=1, vector*8+2). It used to take the whole UART shell down
        # (exit 45, M3_EXCEPTION V=0D) from a two-byte instruction. Vector 0 is
        # the present DPL0 #DE gate, 0x40 and 0xff are unpublished in this
        # no-timer build, so all three are real CPU gate faults.
        idt_root=work/'romfs-idt'
        shutil.copytree(ROOT/'examples/romfs',idt_root)
        for name,body in (('int0',' int $0\n'),('int40',' int $0x40\n'),
                          ('intff',' int $0xff\n')):
            write_app(work/(name+'.S'),body+' ud2\n',idt_root/(f'idt-{name}.hke'))
        write_app(work/'idtnull.S',' xorq %rsp,%rsp\n int $0xff\n',
                  idt_root/'idt-null.hke')
        idt_iso=work/'idt.iso'
        build_no_timer(ROOT/'examples/kernel.html',idt_iso,work,cache,
                       '--romfs-root',str(idt_root),
                       '--user-app-html',str(ROOT/'examples/user-programs/html-message.html'))
        idt_actions=[]
        for name,marker in (('int0',STRICT_IDT),('int40',STRICT_IDT),
                            ('intff',STRICT_IDT),('null',IDT_MARKER)):
            idt_actions.extend(((f'run /idt-{name}.hke\r'.encode(),FAULT),
                                (b'run /apps/hello.hke\r',expected_good)))
        idt_actions.append((b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML))
        trace,uart=exercise(idt_iso,idt_actions,HTML)
        assert trace.count(STRICT_IDT)==3,trace
        assert trace.count(IDT_MARKER)==1,trace
        assert trace.count(STRICT_SELECTOR)==0 and trace.count(SELECTOR_MARKER)==0,trace
        assert trace.count(MARKER)==0,trace
        assert trace.count(FAULT)==4 and trace.count(GOOD)==4,trace
        assert trace.count(expected_good)==4,(trace,uart)
        assert uart.count(TEXT)==4 and uart.count(FAULT)==4,(trace,uart)
        assert b'M3_EXCEPTION' not in trace,trace
        print('M5-E3-U E1 REAL CPL3 int $0/$0x40/$0xff GATE #GP (IDT ERROR WORD) '
              'RETIRES ONLY THE TASK, INTACT AND POISONED RSP, UART RERUN PASS',flush=True)
        # Same two-byte instruction without the opt-in guard stays fail-stop.
        idt_legacy=work/'idt-legacy.iso'
        make_legacy(ROOT/'examples/kernel.html',idt_legacy,work,cache,
                    '--user-app-source',str(work/'intff.S'))
        code,log=boot(idt_legacy,timeout=18)
        assert code==45 and 'M3_EXCEPTION V=0D' in log,(code,log)
        assert 'M3_ERROR=0x00000000000007FA' in log,log
        assert 'M5_E_USER_GP_IDT' not in log and 'M5_RUN_DONE' not in log,(code,log)
        print('M5-E3-U LEGACY M5-C1 int $0xff GATE #GP REMAINS FAIL-STOP EXIT45',flush=True)
    print('M5-E3-G/P FULL ACTUAL CPU TRUSTED #GP FRAME/OWNER AND SELECTOR '
          'ERROR-WORD RECOVERY ACCEPTANCE PASS')

if __name__=='__main__':main()
