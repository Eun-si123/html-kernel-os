#!/usr/bin/env python3
"""M5-E3: interleave real Ring3 program exits, syscalls, CPU faults and IRQ timeouts.

This is a single-vCPU QEMU regression, not a multi-process stress/sandbox claim.
M5-E3-Q adds the guarded x87 error (#MF) class to the same interleaved lifecycle:
the task runs with CR0.NE enabled (SMSW reports 0x33) so an unmasked x87 error is
really delivered as vector 16, then only that owned task is retired.
"""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import tempfile

from test_boot import ROOT
from test_m5_interactive_run import exercise, BASE, HTML
from test_m5_user_timeout import build, GOOD_TRACE, SPIN_TRACE, CPU
from build_user_image import build as build_user_image

ASM_HEADER='.section .text\n.global htmlk_user_program_start\nhtmlk_user_program_start:\n'
ASM_END='.section .note.GNU-stack,"",@progbits\n'
# SMSW proves the task itself runs with CR0.NE set (PE|MP|NE|ET = 0x33), then
# an unmasked 0/0 is reported by the following WAIT as a real #MF.
MF_APP=(ASM_HEADER+' movq $0x1234,%rdi\n xorl %eax,%eax\n int $0x80\n'
        ' smsw %ax\n movzwl %ax,%edi\n movl $2,%eax\n int $0x80\n'
        ' movw $0x0000,-8(%rsp)\n fldcw -8(%rsp)\n'
        ' fldz\n fdiv %st(0),%st(0)\n fwait\n ud2\n'+ASM_END)
# Same genuine #MF but with the saved user RSP already destroyed.
MF_NULL_APP=(ASM_HEADER+' movq $0x1234,%rdi\n xorl %eax,%eax\n int $0x80\n'
             ' movw $0x0000,-8(%rsp)\n fldcw -8(%rsp)\n xorq %rsp,%rsp\n'
             ' fldz\n fdiv %st(0),%st(0)\n fwait\n ud2\n'+ASM_END)
# M5-E3-V: a real stack instruction whose own poisoned RSP forms the fault
# address (#PF6 at 0xFFFFFFFFFFFFFFF8), interleaved with the other outcomes.
SP_PUSH_APP=(ASM_HEADER+' movq $0x1234,%rdi\n xorl %eax,%eax\n int $0x80\n'
             ' xorq %rsp,%rsp\n push %rax\n'+ASM_END)
SP6=b'M5_E3_USER_PF6_POISONED_SP_RETIRED\n'


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='htmlk-e3-') as tmp:
        work=Path(tmp)
        romfs=work/'romfs'
        shutil.copytree(ROOT/'examples/romfs',romfs)
        build_user_image(ROOT/'examples/user-programs/bad-syscall.S',
                         romfs/'bad-id.hke')
        build_user_image(ROOT/'examples/user-programs/bad-argument.S',
                         romfs/'bad-argument.hke')
        (work/'mf.S').write_text(MF_APP)
        build_user_image(work/'mf.S',romfs/'mf.hke')
        (work/'mf-null.S').write_text(MF_NULL_APP)
        build_user_image(work/'mf-null.S',romfs/'mf-null.hke')
        (work/'sp-push.S').write_text(SP_PUSH_APP)
        build_user_image(work/'sp-push.S',romfs/'sp-push.hke')
        cache=Path(os.environ.get('HTMLK_CACHE_DIR',str(ROOT/'build/.cache')))
        iso=work/'lifecycle.iso'
        build(ROOT/'examples/kernel.html',iso,work,cache,
              '--romfs-root',str(romfs))
        cmds=[
            (b'help\r', b'M5_HELP help ls cat /path run /path exit status history'),
            (b'status\r', b'M5_STATUS completed=0 ok=0 nonzero=0 fault=0 syscall=0 timeout=0\n'),
            (b'history\r', b'M5_HISTORY_BEGIN count=0\nM5_HISTORY_END\n'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /bad-id.hke\r',b'M5_ERR_USER_SYSCALL'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /apps/spin.hke\r',SPIN_TRACE),
            (b'inspect 4\r', b'M5_INSPECT id=4 result=timeout exit=- reports=0 frames_reclaimed=6 verified_irq_ticks=4 path=/apps/spin.hke\n'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /apps/fault-io.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /bad-argument.hke\r',b'M5_ERR_USER_SYSCALL'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /apps/fault-pf.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/fault-ro.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/spin.hke\r',SPIN_TRACE),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /apps/fault-ud.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/fault-de.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/fault-db.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/fault-bp.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /mf.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /mf-null.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /sp-push.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'run /apps/hello.hke\r',GOOD_TRACE),
            (b'cat /welcome.txt\r',b'M5_CAT_END'),
            (b'run /wrong.hke\r',b'M5_ERR_NOT_FOUND'),
            (b'run /welcome.txt\r',b'M5_ERR_BAD_EXEC'),
            (b'status\r', b'M5_STATUS completed=24 ok=10 nonzero=0 fault=10 syscall=2 timeout=2\n'),
            (b'history\r', b'M5_HISTORY_BEGIN count=8\n'
             b'M5_HISTORY id=17 result=fault exit=- path=/apps/fault-bp.hke\n'
             b'M5_HISTORY id=18 result=fault exit=- path=/mf.hke\n'
             b'M5_HISTORY id=19 result=ok exit=0 path=/apps/hello.hke\n'
             b'M5_HISTORY id=20 result=fault exit=- path=/mf-null.hke\n'
             b'M5_HISTORY id=21 result=ok exit=0 path=/apps/hello.hke\n'
             b'M5_HISTORY id=22 result=fault exit=- path=/sp-push.hke\n'
             b'M5_HISTORY id=23 result=ok exit=0 path=/apps/hello.hke\n'
             b'M5_HISTORY id=24 result=ok exit=0 path=/apps/hello.hke\n'
             b'M5_HISTORY_END\n'),
            (b'inspect 4\r', b'M5_ERR_RUN_NOT_RETAINED\n'),
            (b'inspect 24\r', b'M5_INSPECT id=24 result=ok exit=0 reports=1 frames_reclaimed=6 verified_irq_ticks='),
            (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML),
        ]
        for boot in range(3):
            transcript,uart=exercise(iso,cmds,HTML,cpu=CPU)
            assert transcript.startswith(BASE) and transcript.endswith(b'M5_CONSOLE_EXIT\n'+HTML)
            for command, expected in cmds:
                if command in (b'status\r', b'history\r') or command.startswith(b'inspect '):
                    assert transcript.count(expected) == 1, (boot, expected, transcript)
                    assert uart.count(expected) == 1, (boot, expected, uart)
            import re
            last = rb'M5_INSPECT id=24 result=ok exit=0 reports=1 frames_reclaimed=6 verified_irq_ticks=[0-3] path=/apps/hello.hke\n'
            assert len(re.findall(last, transcript)) == len(re.findall(last, uart)) == 1
            assert transcript.count(GOOD_TRACE)==10,(boot,transcript)
            assert transcript.count(SPIN_TRACE)==2,(boot,transcript)
            assert transcript.count(b'M5_E2_REAL_USER_IRQ_LIMIT')==2,(boot,transcript)
            assert transcript.count(b'M5_E2_TIMEOUT_FRAMES_RECLAIMED')==2,(boot,transcript)
            assert transcript.count(b'M5_E_BAD_SYSCALL_FRAMES_RECLAIMED')==2,(boot,transcript)
            assert transcript.count(b'M5_E_FAULT_FRAMES_RECLAIMED')==10,(boot,transcript)
            assert transcript.count(b'M5_C_USER_FRAMES_RECLAIMED')==10,(boot,transcript)
            assert transcript.count(b'M5_ERR_USER_SYSCALL')==2,(boot,transcript)
            assert transcript.count(b'M5_ERR_USER_TIMEOUT')==2,(boot,transcript)
            assert transcript.count(b'M5_ERR_USER_FAULT')==10,(boot,transcript)
            assert transcript.count(b'M5_RUN_DONE')==10,(boot,transcript)
            for marker in (b'M5_E_USER_DE\n',b'M5_E_USER_DB\n',b'M5_E_USER_BP\n'):
                assert transcript.count(marker)==1,(boot,marker,transcript)
            # M5-E3-Q: intact and poisoned-stack x87 errors retire only their
            # own task, with CR0.NE proven from inside the task itself.
            assert transcript.count(b'M5_E_USER_MF\n')==1,(boot,transcript)
            assert transcript.count(b'M5_E3_USER_MF_BAD_RSP_RETIRED\n')==1,(boot,transcript)
            assert transcript.count(b'\nM5_C_USER_VALUE=51\n')==1,(boot,transcript)
            # M5-E3-V: a real stack instruction with a poisoned RSP is a
            # task-only #PF inside the same interleaved lifecycle.
            assert transcript.count(SP6)==1,(boot,transcript)
            assert b'M5_E3_USER_CR0_NOT_RESTORED' not in transcript,(boot,transcript)
            assert b'M4_UNKNOWN_SYSCALL_REJECTED' not in transcript
            assert b'M5_CONSOLE_FATAL' not in transcript
            assert b'M5_E2_UNTRUSTED_RING3_IRQ_CONTEXT' not in transcript
            assert uart.count(b'M5_ERR_USER_SYSCALL')==2,(boot,uart)
            assert uart.count(b'M5_ERR_USER_TIMEOUT')==2,(boot,uart)
            assert uart.count(b'M5_C_USER_VALUE=2026')==10,(boot,uart)
            assert uart.count(b'M5_ERR_USER_FAULT')==10,(boot,uart)
            assert uart.count(b'M5_C_USER_VALUE=2026')==10,(boot,uart)
            print(f'M5-E3 INTERLEAVED QEMU BOOT {boot+1}/3: 10 OK + 2 TIMEOUT + 10 CPU FAULT (incl. 2 REAL #MF + 1 poisoned-SP #PF) + 2 SYSCALL ERR + 1 MISSING + EXIT PASS',flush=True)
    print('M5-E3 ACTUAL CPU MIXED RING3 LIFECYCLE/OWNER REUSE 3x ACCEPTANCE PASS')

if __name__=='__main__': main()
