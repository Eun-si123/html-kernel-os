#!/usr/bin/env python3
"""M5-E3-F genuine CPL3 #DE with poisoned user RSP -> process-only abort.

Regression: a real DIV0 with RSP=0 previously killed the whole kernel
(QEMU exit 45). Tests the exact 5-word CPU exception frame, not software
simulated messages or the 160-byte timer/syscall IRQ frame.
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
MARKER=b'M5_E3_USER_DE_BAD_RSP_RETIRED\n'
MF_INTACT=b'M5_E_USER_MF\n'
MF_BAD_RSP=b'M5_E3_USER_MF_BAD_RSP_RETIRED\n'
FAULT=b'M5_ERR_USER_FAULT\n'
RECLAIM=b'M5_E_FAULT_FRAMES_RECLAIMED\n'
GOOD=b'M5_C_USER_FRAMES_RECLAIMED\n'
ASM_HEADER='.section .text\n.global htmlk_user_program_start\nhtmlk_user_program_start:\n'
ASM_END='.section .note.GNU-stack,"",@progbits\n'


def mf_body(stack:str)->str:
    """Unmasked x87 0/0 reported by WAIT as a genuine CPU #MF (vector 16)."""
    return (ASM_HEADER+' movq $0x1234,%rdi\n xorl %eax,%eax\n int $0x80\n'
            ' movw $0x0000,-8(%rsp)\n fldcw -8(%rsp)\n'
            + (f' {stack}\n' if stack else '')+
            ' fldz\n fdiv %st(0),%st(0)\n fwait\n ud2\n'+ASM_END)


HOST_MF_POLICY = r'''
#include "user_fault_policy.h"
#include "user_pages.h"
#include <assert.h>
#include <stdint.h>

static bool ok(unsigned v,uint64_t rip,uint64_t cs,uint64_t flags,uint64_t rsp,
               uint64_t ss,uint64_t err,uint64_t cr3,uint64_t root,uint64_t len){
    return htmlk_m5_user_fault_frame_valid(v,rip,cs,flags,rsp,ss,err,cr3,root,len);
}
#define GOOD(v,e) ok(v,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U, \
                     0x33U,e,0x2000U,0x2000U,64U)
int main(void){
    /* Strict five-word CPL3 policy: #MF is fault-class, error word 0. */
    assert(GOOD(16U,0U));
    assert(!GOOD(16U,1U));
    assert(!GOOD(16U,0x100U));
    /* Fault-class RIP: code end and below-base never accepted. */
    assert(!ok(16U,HTMLK_M4_USER_BASE+64U,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE-1U,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,64U));
    /* Privilege, selector, CR3, length, RFLAGS and stack bounds unchanged. */
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x08U,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x10U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x3002U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,64U));
    /* NT (bit 14) is CPL3-settable with POPFQ: owned user state for retirement. */
    assert(ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x4002U,HTMLK_M4_USER_STACK-16U,
              0x33U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x20002U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_BASE+4096U,
               0x33U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK+1U,
               0x33U,0U,0x2000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x3000U,0x2000U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2001U,64U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,0U));
    assert(!ok(16U,HTMLK_M4_USER_BASE,0x2bU,0x2U,HTMLK_M4_USER_STACK-16U,
               0x33U,0U,0x2000U,0x2000U,4096U));
    /* Vector classification stays exact and does not widen #DE/#UD. */
    assert(htmlk_m5_bad_fpu_fault_vector(16U));
    for (unsigned v=0;v<32U;++v) if (v!=16U) assert(!htmlk_m5_bad_fpu_fault_vector(v));
    assert(!htmlk_m5_bad_noerr_fault_vector(16U));
    assert(htmlk_m5_bad_noerr_fault_vector(0U) && htmlk_m5_bad_noerr_fault_vector(6U));
    struct htmlk_m5_bad_noerr_owner mf={
        .frame_address=UINT64_C(0xffff800000200000)-40U,
        .tss_rsp0=UINT64_C(0xffff800000200000),
        .rip=HTMLK_M4_USER_BASE+3U,.cs=0x2bU,.ss=0x33U,.rflags=0x202U,
        .user_rsp=0U,
        .active_cr3=0x2000U,.owned_cr3=0x2000U,
        .saved_cr3=0x3000U,.saved_main_rsp=UINT64_C(0xffff800000300000),
        .code_bytes=64U,.live_frames=6U,
        .has_active_app=true,.already_terminated=false,.expected_if=true,
    };
    assert(htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.user_rsp=HTMLK_M4_USER_STACK-16U;
    assert(!htmlk_m5_bad_fpu_stack_owned(&mf));   /* valid stack is not this path */
    mf.user_rsp=0U;
    for (uint64_t bad_rsp=0;bad_rsp<2;++bad_rsp){
        mf.user_rsp=bad_rsp?UINT64_C(0xffff800000100000):UINT64_MAX;
        assert(htmlk_m5_bad_fpu_stack_owned(&mf));
    }
    mf.user_rsp=0U;
    mf.frame_address-=8U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.frame_address+=8U;
    mf.frame_address=mf.tss_rsp0-48U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.frame_address=mf.tss_rsp0-40U;
    mf.cs=0x8U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));mf.cs=0x2bU;
    mf.ss=0x10U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));mf.ss=0x33U;
    mf.rip=HTMLK_M4_USER_BASE+64U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.rip=HTMLK_M4_USER_BASE-1U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.rip=HTMLK_M4_USER_BASE+3U;
    mf.rflags=0x2U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.rflags=0x202U;assert(htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.expected_if=false;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.expected_if=true;
    mf.rflags|=UINT64_C(3)<<12;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.rflags=0x202U;
    mf.rflags|=UINT64_C(1)<<17;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.rflags=0x202U;
    mf.active_cr3=0x3000U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.active_cr3=0x2000U;
    mf.owned_cr3=0x2001U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.owned_cr3=0x2000U;
    mf.saved_cr3=0x2000U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.saved_cr3=0x3000U;
    mf.saved_main_rsp=0U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.saved_main_rsp=UINT64_C(0xffff800000300000);
    mf.tss_rsp0=0U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.tss_rsp0=UINT64_C(0xffff800000200000);
    mf.live_frames=5U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));mf.live_frames=6U;
    mf.has_active_app=false;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.has_active_app=true;
    mf.already_terminated=true;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));
    mf.already_terminated=false;
    mf.code_bytes=0U;assert(!htmlk_m5_bad_fpu_stack_owned(&mf));mf.code_bytes=64U;
    assert(!htmlk_m5_bad_fpu_stack_owned(0));
    return 0;
}
'''


def host_policy(work:Path)->None:
    """GCC UBSan -O0/-O3 proof of the vector-16 accept/reject matrix."""
    import subprocess
    import sys
    source=work/'host-mf-policy.c'
    source.write_text(HOST_MF_POLICY)
    for opt in ('0','3'):
        binary=work/f'host-mf-policy-{opt}'
        command=['gcc','-std=c11','-O'+opt,'-fsanitize=undefined',
                 '-fno-sanitize-recover=all','-Wall','-Wextra','-Werror',
                 '-I','boot',str(ROOT/'boot/user_fault_policy.c'),
                 str(source),'-o',str(binary)]
        subprocess.run(command,cwd=ROOT,check=True,capture_output=True,text=True)
        # Locally the pinned GCC may keep libubsan outside the default loader
        # path; in CI it is found normally and this is a no-op prepend.
        runtime=subprocess.run(['gcc','-print-file-name=libubsan.so.1'],
                               capture_output=True,text=True,check=True
                               ).stdout.strip()
        environment=os.environ.copy()
        if runtime and Path(runtime).is_file():
            previous=environment.get('LD_LIBRARY_PATH','')
            environment['LD_LIBRARY_PATH']=str(Path(runtime).parent)+(
                ':'+previous if previous else '')
        subprocess.run([str(binary)],check=True,env=environment)
    print('M5-E3-Q HOST UBSan O0/O3 #MF FRAME/OWNER/CLASSIFIER MATRIX PASS',
          file=sys.stdout,flush=True)


def main()->None:
    with tempfile.TemporaryDirectory(prefix='htmlk-bad-user-de-') as td:
        work=Path(td)
        cache=Path(os.environ.get('HTMLK_CACHE_DIR',str(ROOT/'build/.cache')))
        host_policy(work)
        root=work/'romfs';shutil.copytree(ROOT/'examples/romfs',root)
        for name,stack in BAD_USER_STACKS.items():
            asm=work/(name+'.S')
            asm.write_text('.section .text\n.global htmlk_user_program_start\n'
                           'htmlk_user_program_start:\n'
                           f' {stack}\n xorq %rdx,%rdx\n movq $19,%rax\n xorq %rcx,%rcx\n divq %rcx\n ud2\n'
                           '.section .note.GNU-stack,"",@progbits\n')
            build_image(asm,root/(f'bad-de-{name}.hke'))
        # M5-E3-Q: #MF is the third fault-class, no-error-code vector next to
        # #DE/#UD. The poisoned-stack variant fits the shared 16-file ROMFS;
        # the intact-stack variant gets its own copy of the root.
        (work/'bad-mf-null.S').write_text(mf_body('xorq %rsp,%rsp'))
        build_image(work/'bad-mf-null.S',root/'bad-mf-null.hke')
        (work/'bad-mf.S').write_text(mf_body(''))
        root_e1=work/'romfs-e1';shutil.copytree(root,root_e1)
        build_image(work/'bad-mf.S',root_e1/'bad-mf.hke')
        # No timer: #DE recovery must work from the real CPU privilege
        # transition even if the user RSP has been corrupted.
        no_timer=work/'no-timer.iso'
        build_no_timer(ROOT/'examples/kernel.html',no_timer,work,cache,
                       '--romfs-root',str(root_e1),
                       '--user-app-html',str(ROOT/'examples/user-programs/html-message.html'))
        expected_good=TRACE.replace(TIMER,b'')
        e1_actions=[
           (b'run /bad-de-null.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'run /bad-mf.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'run /bad-mf-null.hke\r',FAULT),
           (b'run /apps/hello.hke\r',expected_good),
           (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML),
        ]
        trace,uart=exercise(no_timer,e1_actions,HTML)
        assert MARKER in trace and trace.count(RECLAIM)==3,trace
        assert trace.count(MF_INTACT)==1 and trace.count(MF_BAD_RSP)==1,trace
        assert trace.count(GOOD)==3 and uart.count(TEXT)==3,(trace,uart)
        assert b'M5_E2_X2APIC_TIMER_READY' not in trace
        print('M5-E3-F/Q E1 NO-TIMER: ACTUAL DIV0 AND x87 #MF BAD RSP TASK ABORT, PRIVATE FRAME RECLAIM, UART RERUN PASS',flush=True)
        iso=work/'timer.iso'
        build(ROOT/'examples/kernel.html',iso,work,cache,
              '--romfs-root',str(root),
              '--user-app-html',str(ROOT/'examples/user-programs/html-message.html'))
        operations=[(b'help\r',b'M5_HELP help ls cat /path run /path exit')]
        for name in BAD_USER_STACKS:
            operations.extend(((f'run /bad-de-{name}.hke\r'.encode(),FAULT),
                               (b'run /apps/hello.hke\r',TRACE)))
        operations.extend(((b'run /apps/spin.hke\r',SPIN_TRACE),
                           (b'run /apps/hello.hke\r',TRACE),
                           (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML)))
        for attempt in range(3):
            trace,uart=exercise(iso,operations,HTML,cpu=CPU)
            assert trace.startswith(BASE) and trace.endswith(b'M5_CONSOLE_EXIT\n'+HTML)
            assert trace.count(MARKER)==4,(attempt,trace)
            assert trace.count(RECLAIM)==4,(attempt,trace)
            assert trace.count(FAULT)==4,(attempt,trace)
            assert trace.count(b'M5_E2_TIMEOUT_FRAMES_RECLAIMED\n')==1,(attempt,trace)
            assert trace.count(GOOD)==5,(attempt,trace)
            assert trace.count(TRACE)==5,(attempt,trace)
            assert uart.count(TEXT)==5,(attempt,uart)
            assert uart.count(FAULT)==4,(attempt,uart)
            assert b'M3_EXCEPTION V=00' not in trace
            assert b'M4_USER_FRAME_LEAK' not in trace
            assert b'M5_E2_UNTRUSTED_RING3_IRQ_CONTEXT' not in trace
            print(f'M5-E3-F QEMU {attempt+1}/3: 4 DIFFERENT INVALID RSP DIV0, 5 HTML RERUNS, TRUE x2APIC, NO FATAL PASS',flush=True)
        legacy=work/'legacy.iso'
        make_legacy(ROOT/'examples/kernel.html',legacy,work,cache,
                    '--user-app-source',str(work/'null.S'))
        code,log=boot(legacy,timeout=18)
        assert code==45 and 'M3_EXCEPTION V=00' in log,(code,log)
        assert 'M5_E3_USER_DE_BAD_RSP_RETIRED' not in log and 'M5_RUN_DONE' not in log
        print('M5-E3-F LEGACY M5-C1 #DE WITH BAD RSP REMAINS FAIL-STOP EXIT45',flush=True)
        # M5-E3-Q: the same genuine #MF outside the guarded opt-in shell must
        # still fail stop the whole kernel; the retirement is opt-in only.
        legacy_mf=work/'legacy-mf.iso'
        make_legacy(ROOT/'examples/kernel.html',legacy_mf,work,cache,
                    '--user-app-source',str(work/'bad-mf-null.S'))
        code,log=boot(legacy_mf,timeout=18)
        assert code==45 and 'M3_EXCEPTION V=10' in log,(code,log)
        assert 'M5_E3_USER_MF_BAD_RSP_RETIRED' not in log and 'M5_RUN_DONE' not in log
        print('M5-E3-Q LEGACY M5-C1 REAL #MF V=10 REMAINS FAIL-STOP EXIT45',flush=True)
    print('M5-E3-F FULL ACTUAL CPU TRUSTED #DE FRAME/OWNER RECOVERY ACCEPTANCE PASS')

if __name__=='__main__':main()
