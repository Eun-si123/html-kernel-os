"""M5-E3-N/S: stack execute denial and owned out-of-image control transfers.

E3-N proves that a CPL3 instruction fetch on the private writable stack is
refused once NX is active. E3-S adds the rest of the same family: an owned CPL3
task can transfer control outside the verified HKEX image - into the zero-filled
tail of its own executable code page, into an unmapped private address or into
the supervisor half - and fault there. Those faults belong to that task alone,
so the offending task retires and the live UART shell keeps running.
"""
import os
from pathlib import Path
import shutil
import tempfile
from test_boot import ROOT, boot
from test_m5_interactive_run import exercise, HTML
from test_m5_user_fault_recovery import build as plain
from test_m5_user_timeout import build as timed_build, CPU, SPIN_TRACE
from test_m5_user_loader import make_iso as make_legacy
from build_user_image import build as build_image

GOOD=b"M5_RUN_DONE\n"
FAULT=b"M5_ERR_USER_FAULT\n"
NX=b"M5_E3_USER_NX_STACK_RETIRED\n"
TAIL=b"M5_E3_USER_OFFIMAGE_PF_RETIRED\n"
GP_TAIL=b"M5_E3_USER_OFFIMAGE_GP_RETIRED\n"
FETCH=b"M5_E3_USER_OFFIMAGE_FETCH_RETIRED\n"
OFFIMAGE_EXEC=b"M5_E3_USER_OFFIMAGE_EXEC_RETIRED\n"
HEADER=".section .text\n.global htmlk_user_program_start\nhtmlk_user_program_start:\n"
END='.section .note.GNU-stack,"",@progbits\n'
HANDSHAKE=' movq $0x1234,%rdi\n xorl %eax,%eax\n int $0x80\n'
# A one-byte RET routine on our own stack; on the baseline it executes
# successfully. On the NX build the actual instruction fetch must fault.
BODY=""" movb $0xc3,-16(%rsp)
 leaq -16(%rsp),%rax
 call *%rax
 movq $0,%rax
 movq $0x1234,%rdi
 int $0x80
 movq $2,%rax
 movq $2026,%rdi
 int $0x80
 movq $1,%rax
 xorq %rdi,%rdi
 int $0x80
 ud2
.section .note.GNU-stack,"",@progbits
"""
# 0x00 0x00 in the zero-filled tail of the own code page: with RAX=0 the CPU
# raises a real CPL3 data #PF while the saved RIP is past the verified image.
TAIL_APP=HEADER+HANDSHAKE+(
    ' xorq %rax,%rax\n leaq 1f(%rip),%rbx\n addq $32,%rbx\n jmp *%rbx\n'
    '1:\n ud2\n')+END
# Same tail bytes, but the saved user RSP is already destroyed.
TAIL_NULL_APP=HEADER+HANDSHAKE+(
    ' xorq %rax,%rax\n leaq 1f(%rip),%rbx\n addq $32,%rbx\n xorq %rsp,%rsp\n'
    ' jmp *%rbx\n1:\n ud2\n')+END
# A non-canonical data address in the same tail bytes is a real CPL3 #GP(0),
# which keeps the RSP0-48 error word / RSP0-40 frame layout.
GP_TAIL_APP=HEADER+HANDSHAKE+(
    ' movabs $0x8000000000000000,%rax\n leaq 1f(%rip),%rbx\n'
    ' addq $32,%rbx\n jmp *%rbx\n1:\n ud2\n')+END
# A branch into the supervisor half is refused by the CPU at instruction fetch
# (error word 0x14), so no data address is ever touched.
FETCH_APP=HEADER+HANDSHAKE+(
    ' movabs $0xffff800000000000,%rbx\n jmp *%rbx\n ud2\n')+END
# A UD2 written onto the own writable stack page and executed there. With NX the
# fetch itself faults (E3-N); without NX the CPU executes it and raises #UD with
# a saved RIP inside the private stack page.
STACK_UD_APP=HEADER+HANDSHAKE+(
    ' subq $32,%rsp\n movb $0x0f,(%rsp)\n movb $0x0b,1(%rsp)\n'
    ' movq %rsp,%rbx\n jmp *%rbx\n')+END
# H-1: the last byte of the zero-filled code page (offset 0xFFF) is 0x00;
# fetching its ModRM byte from the next (NX stack) page raises instruction-
# fetch #PF 0x15 with RIP=0x0FFF and CR2=0x1000 (RIP != CR2).
TAIL4095_APP=HEADER+HANDSHAKE+(
    ' movabs $0x400000000fff,%rax\n jmp *%rax\n ud2\n')+END
# Same page-spanning fetch with the saved user RSP already destroyed.
TAIL4095_NULL_APP=HEADER+HANDSHAKE+(
    ' movabs $0x400000000fff,%rax\n xorq %rsp,%rsp\n jmp *%rax\n ud2\n')+END
# H-2: TF=1 is armed through IRETQ (with whatever IF this build uses) and RIP
# at offset 0x0FFE, where the zero-filled bytes `00 00` decode as
# `add %al,(%rax)` with RAX pointing at writable stack. The instruction
# completes, so the trap-class #DB saves the post-instruction RIP one past the
# code page: 0x400000001000.
_IRET_TF_TAIL=(
    ' movq $0x400000001ff0,%rax\n pushfq\n orq $0x100,(%rsp)\n'
    ' popq %rbx\n pushq $0x33\n movq $_RSP_,%rcx\n pushq %rcx\n'
    ' pushq %rbx\n pushq $0x2b\n movq $0x400000000ffe,%rbx\n pushq %rbx\n'
    ' iretq\n')+END
IRET_TF_TAIL_APP=HEADER+HANDSHAKE+_IRET_TF_TAIL.replace(
    '$_RSP_','$0x400000001fe0')
IRET_TF_TAIL_NULL_APP=HEADER+HANDSHAKE+_IRET_TF_TAIL.replace(
    '$_RSP_','$0')
# H-2 on a CPU without NX: INT3 (0xCC) in the last byte of the executable
# private stack page; the trap-class #BP saves RIP one past the page: STACK.
STACKEND_BP_APP=HEADER+HANDSHAKE+(
    ' movabs $0x400000001fff,%rax\n movb $0xcc,(%rax)\n jmp *%rax\n ud2\n')+END

def main():
    with tempfile.TemporaryDirectory(prefix="htmlk-nx-stack-") as td:
        work=Path(td)
        cache=Path(os.environ.get("HTMLK_CACHE_DIR",str(ROOT/"build/.cache")))
        root=work/"romfs"
        shutil.copytree(ROOT/"examples/romfs",root)
        apps=(("stack",HEADER+BODY),("tail",TAIL_APP),
              ("tail-null",TAIL_NULL_APP),("gptail",GP_TAIL_APP),
              ("fetch",FETCH_APP),("stackud",STACK_UD_APP))
        for name,body in apps:
            asm=work/(name+".S")
            asm.write_text(body)
            build_image(asm,root/(name+".hke"))
        # Built into its own no-NX ROMFS root below; the shared root is at the
        # 16-file cap.
        (work/"stackend-bp.S").write_text(STACKEND_BP_APP)
        # The timer build keeps its own copy: the executable-stack fixture is
        # only meaningful on the no-NX CPU model and the ROMFS holds 16 files.
        root_timed=work/"romfs-timed"
        shutil.copytree(root,root_timed)
        (root_timed/"stackud.hke").unlink()
        for timed in (False,True):
            iso=work/("timed.iso" if timed else "plain.iso")
            (timed_build if timed else plain)(ROOT/"examples/kernel.html",iso,work,
                cache,"--romfs-root",str(root_timed if timed else root))
            if not timed:
                # Same binary, actual CPU advertises no NX capability: the RET on
                # the stack really runs, and only the out-of-image gate stops the
                # stack-resident UD2 from destroying the shell.
                log,uart=exercise(iso,[(b"run /stack.hke\r",GOOD),
                    (b"run /stackud.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                    (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML,cpu="qemu64,-nx")
                for data in (log,uart):
                    # /stack.hke really ran its own stack byte and then a healthy
                    # program ran again; the stack-resident UD2 retired instead.
                    assert data.count(b"M5_C_USER_VALUE=2026\n")==2 and NX not in data,data
                    assert data.count(OFFIMAGE_EXEC)==1,data
                    assert data.count(FAULT)==1,data
                    assert b"M3_EXCEPTION" not in data,data
                print("M5-E3-N/S CPU without NX executes stack code; owned #UD on the"
                      " stack page retires, shell survives",flush=True)
                # M5 F-3/N-2: the same NX-less entry still clears and reads back
                # EFER.SCE, so a CPL3 SYSCALL raises #UD and retires only the
                # task. Own minimal ROMFS root: the shared one is at the 16-file
                # cap. Limine hands off with SCE=0, so this proves survival, not
                # the write itself.
                sce_root=work/"romfs-efer-sce"
                shutil.copytree(ROOT/"examples/romfs",sce_root)
                build_image(ROOT/"examples/user-programs/fault-syscall.S",
                            sce_root/"fault-syscall.hke")
                build_image(work/"stackend-bp.S",
                            sce_root/"stackend-bp.hke")
                sce_iso=work/"nx-syscall.iso"
                plain(ROOT/"examples/kernel.html",sce_iso,work,cache,
                      "--romfs-root",str(sce_root))
                log,uart=exercise(sce_iso,[(b"run /fault-syscall.hke\r",FAULT),
                    (b"run /apps/hello.hke\r",GOOD),
                    (b"run /stackend-bp.hke\r",FAULT),
                    (b"run /apps/hello.hke\r",GOOD),
                    (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML,cpu="qemu64,-nx")
                for data in (log,uart):
                    assert data.count(b"M5_E_USER_UD\n")==1,data
                    assert data.count(OFFIMAGE_EXEC)==1,data
                    assert data.count(b"M5_E_FAULT_FRAMES_RECLAIMED\n")==2,data
                    assert data.count(b"M5_C_USER_VALUE=2026\n")==2 and NX not in data,data
                    assert data.count(FAULT)==2,data
                    assert b"M3_EXCEPTION" not in data,data
                print("M5 F-3/N-2 CPU without NX: CPL3 SYSCALL -> M5_E_USER_UD ->"
                      " RECLAIM -> HEALTHY RERUN PASS",flush=True)
                print("M5 H-2 CPU without NX: stack-end INT3 #BP one-past-page RIP ->"
                      " OFFIMAGE EXEC RETIRE -> RECLAIM -> HEALTHY RERUN PASS",flush=True)
            cmds=[(b"run /stack.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /tail.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /tail-null.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /gptail.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /fetch.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD)]
            if timed:
                cmds += [(b"run /apps/spin.hke\r",SPIN_TRACE),(b"run /apps/hello.hke\r",GOOD)]
            cmds += [(b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)]
            for attempt in range(3 if timed else 1):
                log,uart=exercise(iso,cmds,HTML,cpu=CPU if timed else None)
                for data in (log,uart):
                    assert data.count(NX)==1,data
                    assert data.count(TAIL)==2,data
                    assert data.count(GP_TAIL)==1 and data.count(FETCH)==1,data
                    assert data.count(OFFIMAGE_EXEC)==0,data
                    assert data.count(FAULT)==5,data
                    assert data.count(b"M5_E_FAULT_FRAMES_RECLAIMED\n")==5,data
                    assert data.count(b"M5_C_USER_VALUE=2026\n")==5+int(timed),data
                    assert data.count(b"M5_C_USER_FRAMES_RECLAIMED\n")==5+int(timed),data
                    assert data.count(b"M5_E2_TIMEOUT_FRAMES_RECLAIMED\n")==int(timed),data
                    assert b"M3_EXCEPTION" not in data,data
                    assert data.endswith(b"M5_CONSOLE_EXIT\n"+HTML),data
                print(f"M5-E3-N/S actual NX stack denial, code-tail #PF/#GP and refused"
                      f" fetch retire, shell survives timed={timed} run={attempt+1} PASS",flush=True)
        # H-1/H-2 page-boundary family. The shared ROMFS already sits at the
        # 16-file cap, so these four programs get their own root and ISOs.
        boundary=work/"romfs-boundary"
        shutil.copytree(ROOT/"examples/romfs",boundary)
        bapps=(("tail4095",TAIL4095_APP),
               ("tail4095-null",TAIL4095_NULL_APP),
               ("irettf",IRET_TF_TAIL_APP),
               ("irettf-null",IRET_TF_TAIL_NULL_APP))
        for name,body in bapps:
            asm=work/(name+".S")
            asm.write_text(body)
            build_image(asm,boundary/(name+".hke"))
        for timed in (False,True):
            iso=work/("boundary-timed.iso" if timed else "boundary.iso")
            (timed_build if timed else plain)(ROOT/"examples/kernel.html",iso,work,
                cache,"--romfs-root",str(boundary))
            cmds=[(b"run /tail4095.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /tail4095-null.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /irettf.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD),
                  (b"run /irettf-null.hke\r",FAULT),(b"run /apps/hello.hke\r",GOOD)]
            if timed:
                cmds += [(b"run /apps/spin.hke\r",SPIN_TRACE),
                         (b"run /apps/hello.hke\r",GOOD)]
            cmds += [(b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)]
            for attempt in range(3 if timed else 1):
                log,uart=exercise(iso,cmds,HTML,cpu=CPU if timed else None)
                for data in (log,uart):
                    assert data.count(FETCH)==2,data
                    assert data.count(OFFIMAGE_EXEC)==2,data
                    assert data.count(NX)==0,data
                    assert data.count(TAIL)==0 and data.count(GP_TAIL)==0,data
                    assert data.count(FAULT)==4,data
                    assert data.count(b"M5_E_FAULT_FRAMES_RECLAIMED\n")==4,data
                    assert data.count(b"M5_C_USER_VALUE=2026\n")==4+int(timed),data
                    assert data.count(b"M5_C_USER_FRAMES_RECLAIMED\n")==4+int(timed),data
                    assert data.count(b"M5_E2_TIMEOUT_FRAMES_RECLAIMED\n")==int(timed),data
                    assert b"M3_EXCEPTION" not in data,data
                    assert data.endswith(b"M5_CONSOLE_EXIT\n"+HTML),data
                print(f"M5 H-1/H-2 page-boundary fetch and trap one-past-page retire,"
                      f" shell survives timed={timed} run={attempt+1} PASS",flush=True)
        # The retirement stays opt-in: the same code-tail program outside the
        # guarded shell still fail-stops the whole kernel.
        legacy=work/"legacy-tail.iso"
        make_legacy(ROOT/"examples/kernel.html",legacy,work,cache,
                    "--user-app-source",str(work/"tail.S"))
        code,log=boot(legacy,timeout=18)
        assert code==45 and "M3_EXCEPTION V=0E" in log,(code,log)
        assert "M5_RUN_DONE" not in log and TAIL.decode().strip() not in log,(code,log)
        print("M5-E3-S LEGACY M5-C1 CODE-TAIL #PF REMAINS FAIL-STOP EXIT45",flush=True)
if __name__=="__main__":main()
