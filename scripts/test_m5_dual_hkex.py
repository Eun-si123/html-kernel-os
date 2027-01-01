#!/usr/bin/env python3
"""Two independent ROMFS HKEX images on real one-vCPU x2APIC/IRET.

This gate does not certify untrusted binaries or general process security.
"""
from pathlib import Path
import re
import tempfile
import subprocess
import sys
from build_user_image import build as asm
from build_html_user_image import build as c_image
from test_native_ring3 import native_image
from test_m4_user_preempt import boot, build, txt, HTML
from test_boot import ROOT, SUCCESS_EXIT

PREFIX = "M3_TSS_IST_READY\nM3_IDT_READY\n"
READY = PREFIX + "M5_DUAL_TWO_HKEX_READY\n"
END = "M5_DUAL_ALL_RECLAIMED\n" + HTML
ENTER = ".text\nmov $0x1234,%rdi\nxor %eax,%eax\nint $0x80\n"
NT = "pushfq\norq $0x4000,(%rsp)\npopfq\n"

def app(value, code):
    return (ENTER + f"movabs ${value},%rdi\nmov $2,%eax\nint $0x80\n"
            f"mov ${code},%rdi\nmov $1,%eax\nint $0x80\n")

def make_asm(work, root, slot, source):
    path = work / f"{slot}.S"
    path.write_text(source)
    asm(path, root / f"dual-{slot}.hke")

def make_iso(work, root, name, *extra):
    iso = work / (name + ".iso")
    build(ROOT/"examples/kernel.html", iso, work,
          ("--dual-hkex", "--romfs-root", str(root), *extra))
    return iso

def run(iso):
    r=boot(iso)
    trace=txt(r)
    assert r.returncode==SUCCESS_EXIT and trace.startswith(READY) and trace.endswith(END), (r.returncode,trace,r.stderr)
    return trace[len(READY):-len(END)]

def expect(trace, pattern):
    assert re.search(pattern,trace,re.M), (pattern, trace)

def main():
    with tempfile.TemporaryDirectory(prefix="htmlk-dual-hkex-") as tmp:
        work=Path(tmp); root=work/"romfs";root.mkdir()
        make_asm(work,root,"a",app(17,7))
        make_asm(work,root,"b",app(29,255))
        iso=make_iso(work,root,"normal")
        for _ in range(3):
            trace=run(iso)
            for id,value,code in ((0,17,7),(1,29,255)):
                expect(trace,rf"^M5_DUAL {id} value={value}$")
                expect(trace,rf"^M5_DUAL {id} exit={code} ticks=[0-3] reports=1 reclaimed=6$")
            assert trace.count("reclaimed=6")==2,trace
        print("M5 DUAL distinct HKEX reports/exit 7,255; 3 real boots PASS",flush=True)
        # Independent non-yielding tasks: no syscall-based yield. Each
        # reports once and loops checking a private stack value.
        for slot,value in (("a",111),("b",222)):
            make_asm(work,root,slot,ENTER+f"mov ${value},%rdi\nmov $2,%eax\nint $0x80\nmovq ${value},-8(%rsp)\n"
                     f"1: cmpq ${value},-8(%rsp)\njne 2f\npause\njmp 1b\n2: ud2\n")
        iso=make_iso(work,root,"spin")
        for _ in range(3):
            trace=run(iso)
            irqs=re.findall(r"^M5_DUAL ([01]) irq=([1-4])$",trace,re.M)
            assert irqs==[(str(id),str(tick)) for tick in range(1,5) for id in range(2)],trace
            for id,value in ((0,111),(1,222)):
                expect(trace,rf"^M5_DUAL {id} value={value}$")
                expect(trace,rf"^M5_DUAL {id} timeout=0 ticks=4 reports=1 reclaimed=6$")
            assert trace.count("reclaimed=6")==2 and "fault=" not in trace,trace
        print("M5 DUAL real alternating IRQs 1..4 for both nonyielding HKEX, isolated stack tokens PASS",flush=True)
        # A may retire early or after a slice; B must still execute its
        # own normal ABI and finish. Also test reversed offender. Besides #UD,
        # #NM, #GP(0) and #PF, CPL3 divide error (#DE), the ICEBP debug trap
        # (#DB) and every architected user #GP error word (legacy selector,
        # including selector 0x4's LDT-index-0 word 0x0004, and `int n` IDT
        # gate index: DPL0 `int $0x00`, `int3`, timer gate `int $0x40`,
        # unpublished `int $0x81`) retire only the caller.
        for name,body,result in (
            ("ud","ud2\n","fault=6"),
            ("gp","outb %al,$0xe9\n","fault=13"),
            ("de","movq $42,%rax\nxorq %rdx,%rdx\nxorq %rcx,%rcx\ndivq %rcx\nud2\n","fault=0"),
            ("db",".byte 0xf1\nud2\n","fault=1"),
            ("gp-sel","movw $0x10,%ax\nmovw %ax,%ds\nud2\n","fault=13"),
            ("gp-sel4","mov $4,%ax\nmov %ax,%ds\nud2\n","fault=13"),
            ("gp-int0","int $0x00\nud2\n","fault=13"),
            ("gp-int3","int3\nud2\n","fault=13"),
            ("gp-int40","int $0x40\nud2\n","fault=13"),
            ("gp-int81","int $0x81\nud2\n","fault=13"),
            ("pf","movabs $0x0000400000000000,%rax\nmovq $1,(%rax)\n","fault=14"),
            ("nm","fninit\n","fault=7"),
            # CPL3 `std` sets RFLAGS.DF=1; the CPU does not clear DF on
            # exception entry. Each fault path must clear DF before kernel C
            # runs, or GCC -O2 `rep stosq` in finish_inactive() walks
            # backwards over the dual runtime's static state.
            ("df-ud","std\nud2\n","fault=6"),
            ("df-de","std\nmovq $42,%rax\nxorq %rdx,%rdx\nxorq %rcx,%rcx\ndivq %rcx\nud2\n","fault=0"),
            ("df-pf","std\nmovabs $0x0000400000000000,%rax\nmovq $1,(%rax)\n","fault=14"),
            ("df-int3","std\nint3\nud2\n","fault=13"),
            ("syscall-insn","syscall\nud2\n","fault=6"),
            ("sysret-insn","sysretq\nud2\n","fault=13"),
            ("syscall","mov $999,%eax\nint $0x80\n","syscall=999"),
            ("eof-report","mov $2,%eax\nmov $5,%edi\nint $0x80\n","syscall=2"),
            ("bad-frame","xor %rsp,%rsp\n1: pause\njmp 1b\n","bad-frame=0"),
            # CPL3 POPFQ may set RFLAGS.NT; an NT=1 saved frame is owned user
            # state for retirement (fault=...). Resumption still rejects NT,
            # so an NT=1 syscall or timer tick retires instead of resuming.
            ("nt-ud",NT+"ud2\n","fault=6"),
            ("nt-gp",NT+"outb %al,$0xe9\n","fault=13"),
            ("nt-pf",NT+"movabs $0x0000400000000000,%rax\nmovq $1,(%rax)\n","fault=14"),
            ("nt-db",NT+".byte 0xf1\nud2\n","fault=1"),
            ("nt-report",NT+"mov $2,%eax\nmov $5,%edi\nint $0x80\nud2\n","syscall=2"),
            ("nt-spin",NT+"1: pause\njmp 1b\n","bad-frame=0"),
        ):
            for offender in (0,1):
                make_asm(work,root,"a",ENTER+body if offender==0 else app(101,0))
                make_asm(work,root,"b",ENTER+body if offender==1 else app(202,0))
                trace=run(make_iso(work,root,f"{name}-{offender}"))
                expect(trace,rf"^M5_DUAL {offender} {result} ticks=[0-3] reports=0 reclaimed=6$")
                expect(trace,rf"^M5_DUAL {1-offender} value={202 if offender==0 else 101}$")
                expect(trace,rf"^M5_DUAL {1-offender} exit=0 ticks=[0-3] reports=1 reclaimed=6$")
                assert trace.count("reclaimed=6")==2,trace
            print(f"M5 DUAL {name} retirement for either slot, healthy peer survives PASS",flush=True)
        # Keep the healthy peer live across the other's actual fault.
        # In the reversed slot case A must be preempted before B can fault.
        # The offender faults with DF=1 (`std; ud2`) so the pre-retirement
        # switch to the live peer must survive the kernel CLD fix.
        spin=ENTER+"mov $777,%edi\nmov $2,%eax\nint $0x80\n1: pause\njmp 1b\n"
        for offender in (0,1):
            make_asm(work,root,"a",ENTER+"std\nud2\n" if offender==0 else spin)
            make_asm(work,root,"b",ENTER+"std\nud2\n" if offender==1 else spin)
            trace=run(make_iso(work,root,f"live-peer-{offender}"))
            fault=rf"^M5_DUAL {offender} fault=6 ticks=[0-3] reports=0 reclaimed=6$"
            survivor=rf"^M5_DUAL {1-offender} timeout=0 ticks=4 reports=1 reclaimed=6$"
            f=re.search(fault,trace,re.M); t=re.search(survivor,trace,re.M)
            assert f and t and f.start()<t.start(),trace
            expect(trace,rf"^M5_DUAL {1-offender} value=777$")
            expect(trace,rf"^M5_DUAL {1-offender} irq=4$")
            assert trace.count("reclaimed=6")==2,trace
        print("M5 DUAL each offender retires while peer is live; peer reaches its own IRQ budget PASS",flush=True)
        # The stack is actually NX; a poisoned RSP must not be used as
        # the trusted page-fault handler stack.
        for name,body in (
            ("nx-stack","movb $0xc3,-8(%rsp)\nlea -8(%rsp),%rax\njmp *%rax\n"),
            ("pf-bad-sp","xor %rsp,%rsp\nmovabs $0x0000400000000000,%rax\nmovq $1,(%rax)\n"),
        ):
            make_asm(work,root,"a",ENTER+body)
            make_asm(work,root,"b",app(303,0))
            trace=run(make_iso(work,root,name))
            expect(trace,r"^M5_DUAL 0 fault=14 ticks=[0-3] reports=0 reclaimed=6$")
            expect(trace,r"^M5_DUAL 1 exit=0 ticks=[0-3] reports=1 reclaimed=6$")
        print("M5 DUAL actual NX and poisoned-RSP page faults contained on IST2 PASS",flush=True)
        # Independent report caps: A's ninth report is rejected; B still
        # receives its own full eight-report allowance. Signed minimum
        # exercises the magnitude conversion without signed overflow.
        signed=ENTER+"movabs $0x8000000000000000,%rdi\nmov $4,%eax\nint $0x80\n"
        repeated="mov $9,%edi\nmov $2,%eax\nint $0x80\n"
        make_asm(work,root,"a",signed+repeated*8+"ud2\n")
        make_asm(work,root,"b",signed+repeated*7+"xor %edi,%edi\nmov $1,%eax\nint $0x80\n")
        trace=run(make_iso(work,root,"report-limit"))
        for id in (0,1):
            expect(trace,rf"^M5_DUAL {id} value=-9223372036854775808$")
            assert trace.count(f"M5_DUAL {id} value=9\n")==7,trace
        expect(trace,r"^M5_DUAL 0 syscall=2 ticks=[0-3] reports=8 reclaimed=6$")
        expect(trace,r"^M5_DUAL 1 exit=0 ticks=[0-3] reports=8 reclaimed=6$")
        print("M5 DUAL signed minimum and independent eight-report budgets PASS",flush=True)
        # Compiled programs from different source/backends, including
        # direct x86-64 emission. Numeric-only user ABI.
        src_a=ROOT/"examples/user-programs/html-hello.html"
        src_b=ROOT/"examples/user-programs/html-u64-report.html"
        c_image(src_a,root/"dual-a.hke")
        native_image(src_b,root/"dual-b.hke")
        trace=run(make_iso(work,root,"compiled","--kernel-native"))
        expect(trace,r"^M5_DUAL 0 value=2026$")
        expect(trace,r"^M5_DUAL 0 exit=0 ticks=[0-3] reports=1 reclaimed=6$")
        expect(trace,r"^M5_DUAL 1 value=18446744073709551615$")
        expect(trace,r"^M5_DUAL 1 exit=7 ticks=[0-3] reports=3 reclaimed=6$")
        print("M5 DUAL C HKEX + direct native HKEX on direct HTMLK kernel PASS",flush=True)
        # Reject before either task or timer starts.
        image=root/"dual-b.hke"
        saved=image.read_bytes()
        image.write_bytes(saved[:-1]+bytes([saved[-1]^1]))
        r=boot(make_iso(work,root,"corrupt"))
        assert (r.returncode,txt(r))==(SUCCESS_EXIT,PREFIX+"M5_DUAL 1 preflight-rejected\n"+HTML)
        image.unlink()
        r=boot(make_iso(work,root,"missing"))
        assert (r.returncode,txt(r))==(SUCCESS_EXIT,PREFIX+"M5_DUAL 1 preflight-rejected\n"+HTML)
        print("M5 DUAL corrupted/missing second image rejected before execution PASS",flush=True)
        for flags in ((), ("--user-preempt-probe", "--exception-idt", "--tss-ist"),
                      ("--user-preempt-probe", "--exception-idt", "--tss-ist", "--test-exit", "--user-preempt-fault"),
                      ("--user-preempt-probe", "--exception-idt", "--tss-ist", "--test-exit", "--user-preempt-mask")):
            invalid=work/"invalid.iso"
            result=subprocess.run([sys.executable,str(ROOT/"scripts/build_boot.py"),
                                   "--out",str(invalid),"--dual-hkex",*flags],
                                  cwd=ROOT,capture_output=True,timeout=30)
            assert result.returncode!=0 and not invalid.exists(),(flags,result.stderr)
        print("M5 DUAL incompatible build modes rejected PASS",flush=True)

if __name__=="__main__":
    main()
