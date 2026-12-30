#!/usr/bin/env python3
"""Actual x87/SSE and FS/GS context switch and fresh generation evidence."""
from pathlib import Path
import tempfile
import re
import subprocess
import sys
from test_m4_user_preempt import build,boot,txt,HTML
from test_m5_dual_hkex import make_asm,ENTER,app
from test_m5_runtime_lifecycle import call,expect,report,finish
from test_m5_interactive_run import exercise
from test_boot import ROOT,SUCCESS_EXIT
CPU="qemu64,+x2apic,+fsgsbase"

def fresh():
    # Default control words and zero XMM0..15/bases at every first entry.
    s=""
    for i in range(16):
        s+=f"movdqu %xmm{i},-16(%rsp)\ncmpq $0,-16(%rsp)\njne fail\ncmpq $0,-8(%rsp)\njne fail\n"
    s+="rdfsbase %rax\n"+expect("rax",0)+"rdgsbase %rax\n"+expect("rax",0)
    s+="xor %eax,%eax\nmovw %fs,%ax\n"+expect("rax",0)+"movw %gs,%ax\n"+expect("rax",0)
    s+="fnstcw -8(%rsp)\nmovzwl -8(%rsp),%eax\n"+expect("rax",0x37f)
    s+="stmxcsr -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",0x1f80)
    return s

def program(value):
    s=ENTER+fresh()
    for i in range(16):
        token=value*100+i
        s+=f"movq ${token},-16(%rsp)\nmovq ${-token},-8(%rsp)\nmovdqu -16(%rsp),%xmm{i}\n"
    s+=f"movl ${value+100},-8(%rsp)\nfildl -8(%rsp)\nmovl ${value},-8(%rsp)\nfildl -8(%rsp)\n"
    s+=f"mov ${0x33 if value==11 else 0},%eax\nmovw %ax,%fs\nmov ${0 if value==11 else 0x33},%eax\nmovw %ax,%gs\n"
    s+=f"mov ${value*4096},%rax\nwrfsbase %rax\nmov ${value*8192},%rax\nwrgsbase %rax\n"
    s+=f"movw ${0x37f if value==11 else 0x77f},-8(%rsp)\nfldcw -8(%rsp)\n"
    s+=f"movl ${0x1f80 if value==11 else 0x3f80},-8(%rsp)\nldmxcsr -8(%rsp)\n"
    s+="mov $3,%r12d\nloop_check:\n"+call(21)+expect("rax",0)
    for i in range(16):
        token=value*100+i
        s+=f"movdqu %xmm{i},-16(%rsp)\ncmpq ${token},-16(%rsp)\njne fail\ncmpq ${-token},-8(%rsp)\njne fail\n"
    s+="rdfsbase %rax\n"+expect("rax",value*4096)+"rdgsbase %rax\n"+expect("rax",value*8192)
    s+="xor %eax,%eax\nmovw %fs,%ax\n"+expect("rax",0x33 if value==11 else 0)+"movw %gs,%ax\n"+expect("rax",0 if value==11 else 0x33)
    s+="fistl -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",value)
    s+="fxch %st(1)\nfistl -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",value+100)+"fxch %st(1)\n"
    s+="fnstcw -8(%rsp)\nmovzwl -8(%rsp),%eax\n"+expect("rax",0x37f if value==11 else 0x77f)
    s+="stmxcsr -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",0x1f80 if value==11 else 0x3f80)
    s+="dec %r12d\njnz loop_check\n"+report(value)+finish()
    return s

def main():
    with tempfile.TemporaryDirectory(prefix="htmlk-fxstate-") as tmp:
        work=Path(tmp);root=work/"romfs";root.mkdir()
        make_asm(work,root,"a",program(11));make_asm(work,root,"b",program(22))
        iso=work/"fx.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-fxstate","--dual-console","--romfs-root",str(root),"--kernel-native"))
        done=b"M5_BATCH_DONE\nM5_PROMPT> "
        summary=b"M5_STATUS completed=4 ok=4 nonzero=0 fault=0 syscall=0 timeout=0 cancelled=0\n"
        trace,uart=exercise(iso,[(b"runpair /dual-a.hke /dual-b.hke\r",done),
            (b"runpair /dual-a.hke /dual-b.hke\r",done),(b"status\r",summary),
            (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML.encode())],HTML.encode(),cpu=CPU)
        for output in (trace,uart):
            assert output.count(summary)==1 and output.count(b"reclaimed=6\n")==4,output
            assert output.count(b"M5_DUAL_FXSTATE_READY\n")==output.count(b"M5_DUAL_FXSTATE_RESTORED\n")==2,output
            assert output.count(b"value=11\n")==output.count(b"value=22\n")==2,output
        print("M5 FXSTATE independent x87/XMM0..15/control words/FS/GS across repeated real switches and fresh launches PASS",flush=True)
        # The same checks run indefinitely without a yield. Exact real
        # timer interleaving and both timeouts prove hardware preemption.
        for slot,value in (("a",11),("b",22)):
            body=program(value).replace("mov $3,%r12d\nloop_check:\n"+call(21)+expect("rax",0),
                                        report(value)+"loop_check:\n")
            body=body.replace("dec %r12d\njnz loop_check\n"+report(value)+finish(),"jmp loop_check\nfail: ud2\n")
            make_asm(work,root,slot,body)
        iso=work/"fx-irq.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-fxstate","--romfs-root",str(root)))
        result=boot(iso,cpu=CPU);trace=txt(result)
        assert result.returncode==SUCCESS_EXIT and trace.endswith(HTML),trace
        assert re.findall(r"M5_DUAL ([01]) irq=([1-4])",trace)==[(str(i),str(t)) for t in range(1,5) for i in (0,1)],trace
        assert trace.count("timeout=0 ticks=4 reports=1 reclaimed=6")==2 and "fault=" not in trace,trace
        print("M5 FXSTATE actual alternating timer preemption preserves x87/XMM0..15/MXCSR/FS/GS PASS",flush=True)

        # Child must start pristine even while the parent has live
        # floating-point/segment state; wait must restore that parent.
        parent=ENTER+"mov $777,%eax\nmovq %rax,%xmm15\nmov $0x12345000,%eax\nwrfsbase %rax\n"
        parent+="mov $1,%edi\n"+call(18)+"test %rax,%rax\njz fail\nmov %rax,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",0)
        parent+="movq %xmm15,%rax\n"+expect("rax",777)+"rdfsbase %rax\n"+expect("rax",0x12345000)+report(888)+finish()
        make_asm(work,root,"a",parent);make_asm(work,root,"b",program(22))
        iso=work/"fx-child.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-fxstate","--dual-console","--romfs-root",str(root)))
        summary=b"M5_STATUS completed=4 ok=4 nonzero=0 fault=0 syscall=0 timeout=0 cancelled=0\n"
        trace,uart=exercise(iso,[(b"run /dual-a.hke\r",done),(b"run /dual-a.hke\r",done),
            (b"status\r",summary),(b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML.encode())],HTML.encode(),cpu=CPU)
        for output in (trace,uart):
            assert output.count(summary)==1 and output.count(b"value=888\n")==output.count(b"value=22\n")==2,output
            assert output.count(b"child-woke\n")==2,output
        print("M5 FXSTATE dynamic child receives pristine state, blocked parent recovers own state PASS",flush=True)

        # A live child that already set its own extended state is cancelled;
        # the next generation in the freed slot must still enter pristine and
        # the parent's own x87/XMM/FS/GS state must survive the child's yield,
        # the cancel, the respawn and the wait. Both processes read their own
        # registers and report a value only when every check held, so the
        # oracle is not a log marker.
        def own_state():
            return ("movq %xmm15,%rax\n"+expect("rax",777)
                +"rdfsbase %rax\n"+expect("rax",0x12345000)
                +"fnstcw -8(%rsp)\nmovzwl -8(%rsp),%eax\n"+expect("rax",0x37f)
                +"stmxcsr -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",0x1f80))
        parent=ENTER+"mov $777,%eax\nmovq %rax,%xmm15\nmov $0x12345000,%eax\nwrfsbase %rax\n"
        parent+="movl $111,-8(%rsp)\nfildl -8(%rsp)\nmovl $11,-8(%rsp)\nfildl -8(%rsp)\n"
        parent+="mov $1,%edi\n"+call(18)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"
        parent+=call(21)+expect("rax",0)  # the spinner sets its own state
        parent+="mov %r12,%rdi\n"+call(23)+expect("rax",0)
        parent+=own_state()
        # A new generation in the cancelled slot must not inherit it.
        parent+="mov $2,%edi\n"+call(18)+"test %rax,%rax\njz fail\ncmp %r12,%rax\nje fail\nmov %rax,%r13\n"
        parent+="mov %r13,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",0)+expect("rsi",0)
        parent+=own_state()
        parent+="fistl -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",11)
        parent+="fxch %st(1)\nfistl -8(%rsp)\nmov -8(%rsp),%eax\n"+expect("rax",111)+"fxch %st(1)\n"
        parent+=report(888)+finish()
        spinner=ENTER+"mov $555,%eax\nmovq %rax,%xmm0\nmov $0xabcd0000,%eax\nwrfsbase %rax\n"
        spinner+="movl $66,-8(%rsp)\nfildl -8(%rsp)\n"+call(21)+expect("rax",0)
        spinner+="1: pause\njmp 1b\nfail: ud2\n"  # only the parent's cancel ends it
        make_asm(work,root,"a",parent);make_asm(work,root,"b",spinner)
        make_asm(work,root,"c",ENTER+fresh()+report(22)+finish())
        iso=work/"fx-cancel.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-fxstate","--dual-console","--romfs-root",str(root)))
        summary=b"M5_STATUS completed=3 ok=2 nonzero=0 fault=0 syscall=0 timeout=0 cancelled=1\n"
        trace,uart=exercise(iso,[(b"run /dual-a.hke\r",done),(b"status\r",summary),
            (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML.encode())],HTML.encode(),cpu=CPU)
        for output in (trace,uart):
            assert output.count(summary)==1 and output.count(b"reclaimed=6\n")==3,output
            assert re.search(rb"^M5_DUAL 1 cancelled=0 ticks=[0-3] reports=0 reclaimed=6$",output,re.M),output
            assert b"M5_DUAL 0 value=888\n" in output and b"M5_DUAL 1 value=22\n" in output,output
            assert output.count(b"M5_DUAL_FXSTATE_READY\n")==output.count(b"M5_DUAL_FXSTATE_RESTORED\n")==1,output
        print("M5 FXSTATE cancelled child's extended state never reaches the reused slot; survivor checks its own x87/XMM/FS PASS",flush=True)

        # Real unmasked x87 invalid operation and unsupported AVX, with
        # a healthy peer that retains and checks its own extended state.
        for name,body,vector,cpu in (
            ("mf","fninit\nfnstcw -8(%rsp)\nandw $0xfffe,-8(%rsp)\nfldcw -8(%rsp)\nfldz\nfldz\nfdivp\nfwait\n",16,CPU),
            # F-2: with CR4.OSXMMEXCPT kept clear an unmasked SIMD FP
            # exception must never become #XM (vector 19, fail-stop).
            ("xm","movl $0x1f00,-8(%rsp)\nldmxcsr -8(%rsp)\nxorps %xmm0,%xmm0\ndivps %xmm0,%xmm0\nud2\n",6,CPU),
            ("avx","vpxor %xmm0,%xmm0,%xmm0\n",6,"max,+x2apic"),
        ):
            make_asm(work,root,"a",ENTER+body+report(999)+finish())
            make_asm(work,root,"b",program(22))
            iso=work/(name+".iso")
            build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-fxstate","--romfs-root",str(root)))
            result=boot(iso,cpu=cpu);trace=txt(result)
            assert result.returncode==SUCCESS_EXIT and trace.endswith(HTML),trace
            assert "value=999" not in trace,trace
            assert re.search(rf"M5_DUAL 0 fault={vector} ticks=[0-3] reports=0 reclaimed=6",trace),trace
            assert re.search(r"M5_DUAL 1 exit=0 ticks=[0-3] reports=1 reclaimed=6",trace),trace
            print(f"M5 FXSTATE {name} fault isolated; healthy peer completes PASS",flush=True)
        result=boot(iso,cpu="qemu64,+x2apic,-fsgsbase")
        assert result.returncode!=SUCCESS_EXIT and "M5_DUAL_FXSTATE_UNSUPPORTED" in txt(result),txt(result)
        invalid=work/"invalid.iso"
        result=subprocess.run([sys.executable,str(ROOT/"scripts/build_boot.py"),"--out",str(invalid),"--dual-fxstate"],
                              cwd=ROOT,capture_output=True,timeout=30)
        assert result.returncode!=0 and not invalid.exists()
        print("M5 FXSTATE unsupported CPU and incompatible flags fail closed PASS",flush=True)
if __name__=="__main__":
    main()
