#!/usr/bin/env python3
"""Real Ring3 spawn, bounded IPC, child wait/cancel, slot reuse and accounting."""
from pathlib import Path
import re
import tempfile
from test_m4_user_preempt import build
from test_m5_interactive_run import exercise, HTML
from test_m5_dual_hkex import make_asm, ENTER
from test_boot import ROOT

def call(n):
    return f"mov ${n},%eax\nint $0x80\n"
def expect(reg,val):
    return f"cmp ${val},%{reg}\njne fail\n"
def report(value):
    return f"movabs ${value},%rdi\n"+call(2)
def finish(value=0):
    return f"mov ${value},%edi\n"+call(1)+"fail: ud2\n"

# Sorted paths: /bad.hke=0, /dual-child.hke=1, /dual-parent.hke=2,
# /dual-spin.hke=3. No user-supplied pointer is passed to the kernel.
PARENT=ENTER+call(16)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"+call(17)+expect("rax",0)
PARENT+="mov $999,%edi\n"+call(18)+expect("rax",0)+"xor %edi,%edi\n"+call(18)+expect("rax",0)
PARENT+="mov $1,%edi\n"+call(18)+"test %rax,%rax\njz fail\nmov %rax,%r13\n"
PARENT+=call(24)+expect("rax",0)+expect("rdx",123456)
# Give child time to enter receive wait. Waiting for a blocked child
# must return AGAIN, not block both sides.
PARENT+=call(21)+expect("rax",0)+"mov %r13,%rdi\n"+call(22)+expect("rax",2)
PARENT+="mov %r13,%rdi\nmov $-1,%rsi\n"+call(19)+expect("rax",0)
PARENT+="mov %r13,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",1)+expect("rsi",7)
PARENT+="mov %r13,%rdi\n"+call(22)+expect("rax",1)
PARENT+="mov $3,%edi\n"+call(18)+"test %rax,%rax\njz fail\ncmp %r13,%rax\nje fail\nmov %rax,%r14\n"
PARENT+="mov %r13,%rdi\nmov $88,%esi\n"+call(19)+expect("rax",1)
# Queue fill without consumption; ninth must fail, then cancel live child.
for value in range(8):
    PARENT+=f"mov %r14,%rdi\nmov ${value},%esi\n"+call(19)+expect("rax",0)
PARENT+="mov %r14,%rdi\nmov $9,%esi\n"+call(19)+expect("rax",2)
PARENT+="mov %r14,%rdi\n"+call(23)+expect("rax",0)
PARENT+="mov %r14,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",5)+expect("rsi",0)
PARENT+="mov %r14,%rdi\n"+call(23)+expect("rax",1)
# The first child and spin child are retired; five more launches reach
# the total eight-process batch cap (parent+7 children).
for _ in range(5):
    PARENT+="mov $3,%edi\n"+call(18)+"test %rax,%rax\njz fail\ncmp %r14,%rax\nje fail\nmov %rax,%r14\n"
    PARENT+="mov %r14,%rdi\n"+call(23)+expect("rax",0)
    PARENT+="mov %r14,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",5)
PARENT+="mov $3,%edi\n"+call(18)+expect("rax",0)+report(9001)+finish()

CHILD=ENTER+call(16)+"test %rax,%rax\njz fail\n"+call(17)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"
CHILD+="mov %r12,%rdi\n"+call(23)+expect("rax",1)
CHILD+="mov %r12,%rdi\n"+call(22)+expect("rax",1)
CHILD+="mov $3,%edi\n"+call(18)+expect("rax",0)
CHILD+=call(20)+expect("rax",2)
CHILD+="mov %r12,%rdi\nmov $123456,%esi\n"+call(19)+expect("rax",0)
CHILD+=call(24)+expect("rax",0)+expect("rdx",-1)
CHILD+=call(21)+expect("rax",0)+"mov %rdx,%rdi\n"+call(2)+finish(7)
SPIN=ENTER+"1: pause\njmp 1b\n"

def main():
    with tempfile.TemporaryDirectory(prefix="htmlk-runtime-life-") as tmp:
        work=Path(tmp);root=work/"romfs";root.mkdir()
        (root/"bad.hke").write_bytes(b"not executable")
        make_asm(work,root,"child",CHILD)
        make_asm(work,root,"parent",PARENT)
        make_asm(work,root,"spin",SPIN)
        iso=work/"runtime.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-console","--romfs-root",str(root),"--kernel-native"))
        done=b"M5_BATCH_DONE\nM5_PROMPT> "
        summary=b"M5_STATUS completed=16 ok=2 nonzero=2 fault=0 syscall=0 timeout=0 cancelled=12\n"
        history=b"M5_HISTORY_BEGIN count=8\n"+b"M5_HISTORY id=9 result=nonzero exit=7 path=/dual-child.hke\n"+b"".join(f"M5_HISTORY id={i} result=cancelled exit=- path=/dual-spin.hke\n".encode() for i in range(10,16))+b"M5_HISTORY id=16 result=ok exit=0 path=/dual-parent.hke\nM5_HISTORY_END\n"
        commands=[(b"catalog\r",b"M5_APP_INDEX 3 /dual-spin.hke\n"),
                  (b"run /dual-parent.hke\r",done),(b"run /dual-parent.hke\r",done),
                  (b"status\r",summary),(b"history\r",history),
                  (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)]
        for n in range(3):
            trace,uart=exercise(iso,commands,HTML,cpu="qemu64,+x2apic")
            for output in (trace,uart):
                assert output.count(summary)==output.count(history)==1,output
                assert output.count(b"spawned\n")==14,output
                assert output.count(b"cancelled=0 ticks=")==12,output
                assert output.count(b"value=18446744073709551615\n")==2,output
                assert output.count(b"value=9001\n")==2,output
                assert output.count(b"reclaimed=6\n")==16,output
                assert output.count(b"wait-child\n")==2 and output.count(b"child-woke\n")==2,output
                assert output.count(b"wait-message\n")>=2,output
                # The runtime's own end-of-batch invariant (both slots
                # retired, registry empty, original CR3/RSP0/stack restored)
                # ran once per batch, independently of the retire lines.
                assert output.count(b"M5_DUAL_ALL_RECLAIMED\n")==2,output
            print(f"M5 RUNTIME boot {n+1}/3: two batches, 16 generations, blocking wait/IPC, 12 cancellations, exact accounting PASS",flush=True)
def edge_cases():
    with tempfile.TemporaryDirectory(prefix="htmlk-runtime-edges-") as tmp:
        work=Path(tmp);root=work/"romfs";root.mkdir()
        # /dual-a.hke index 0, /dual-b.hke index 1, /dual-c.hke index 2.
        # Parent keeps the first cancelled child's result while reusing
        # its slot, then waits on the replacement's independent timeout.
        a=ENTER+"mov $1,%edi\n"+call(18)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"
        a+="mov %r12,%rdi\n"+call(23)+expect("rax",0)
        a+="mov $1,%edi\n"+call(18)+"test %rax,%rax\njz fail\ncmp %r12,%rax\nje fail\nmov %rax,%r13\n"
        a+="mov %r12,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",5)
        a+="mov %r13,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",4)
        a+=report(31337)+finish()
        make_asm(work,root,"a",a);make_asm(work,root,"b",SPIN)
        # C runs alone and tests empty queue plus no live peer.
        c=ENTER+call(20)+expect("rax",2)+call(24)+expect("rax",1)+report(707)+finish()
        make_asm(work,root,"c",c)
        iso=work/"edge.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-console","--romfs-root",str(root)))
        done=b"M5_BATCH_DONE\nM5_PROMPT> "
        summary=b"M5_STATUS completed=4 ok=2 nonzero=0 fault=0 syscall=0 timeout=1 cancelled=1\n"
        trace,uart=exercise(iso,[(b"run /dual-a.hke\r",done),(b"run /dual-c.hke\r",done),
            (b"status\r",summary),(b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML,cpu="qemu64,+x2apic")
        for output in (trace,uart):
            assert output.count(summary)==1 and output.count(b"reclaimed=6\n")==4,output
            assert output.count(b"wait-child\n")==output.count(b"child-woke\n")==1,output
            assert b"M5_DUAL 1 timeout=0 ticks=4 reports=0 reclaimed=6\n" in output,output
        print("M5 RUNTIME retained old child result across slot reuse; blocked parent wakes on child timeout PASS",flush=True)

        # Both processes try to block for an empty message queue. Whichever
        # one reaches receive-wait first blocks; the second returns AGAIN,
        # exits, and that exit wakes the blocked receiver with INVALID.
        # Neither program may assume which slot gets there first, so both
        # accept either outcome and report it as a value only that slot can
        # print (110+slot closed, 210+slot still runnable). The log's own
        # ids then say which slot actually blocked, and the second batch
        # (slot 0 yields once) drives the mirrored interleaving, so both
        # directions are real boots instead of one assumed order.
        def empty_receive(slot,yield_first=False):
            body=ENTER+(call(21)+expect("rax",0) if yield_first else "")
            body+=call(24)+"cmp $2,%rax\nje again\ncmp $1,%rax\njne fail\n"
            body+=report(110+slot)+"mov $0,%edi\n"+call(1)
            body+="again:\n"+report(210+slot)+"mov $0,%edi\n"+call(1)+"fail: ud2\n"
            return body
        make_asm(work,root,"a",empty_receive(0))
        make_asm(work,root,"b",empty_receive(1,True))
        make_asm(work,root,"c",empty_receive(0,True))
        make_asm(work,root,"d",empty_receive(1))
        iso=work/"peer-close.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-console","--romfs-root",str(root)))
        trace,uart=exercise(iso,[(b"runpair /dual-a.hke /dual-b.hke\r",done),
            (b"runpair /dual-c.hke /dual-d.hke\r",done),
            (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML,cpu="qemu64,+x2apic")
        for output in (trace,uart):
            batches=re.findall(rb"M5_DUAL_TWO_HKEX_READY\n(.*?)M5_DUAL_ALL_RECLAIMED\n",output,re.S)
            assert len(batches)==2,output
            assert output.count(b"wait-message\n")==output.count(b"peer-closed\n")==2,output
            assert output.count(b"reclaimed=6\n")==4,output
            blocked=[]
            for batch in batches:
                waiting=re.search(rb"^M5_DUAL ([01]) wait-message$",batch,re.M)
                closed=re.search(rb"^M5_DUAL ([01]) peer-closed$",batch,re.M)
                # Only the slot that blocked may be the one woken by closure.
                assert waiting and closed and waiting.group(1)==closed.group(1),batch
                who=int(waiting.group(1))
                seen={int(i):int(v) for i,v in re.findall(rb"^M5_DUAL ([01]) value=(\d+)$",batch,re.M)}
                assert seen=={who:110+who,1-who:210+(1-who)},batch
                blocked.append(who)
            assert blocked==[0,1],blocked
        print("M5 RUNTIME two-sided empty wait avoids stall in both launch orders; peer closure wakes the blocked receiver PASS",flush=True)

        # Parent exits without collecting the child. The child remains
        # live and must not inherit a pending message from an earlier
        # lifetime. It can spawn another child in the retired slot.
        a=ENTER+"mov $1,%edi\n"+call(18)+"test %rax,%rax\njz fail\n"+report(101)+finish()
        b=ENTER+call(20)+expect("rax",2)+call(24)+expect("rax",1)
        b+="mov $2,%edi\n"+call(18)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"
        # C has no dependencies and exits 0; parent waits for it.
        b+="mov %r12,%rdi\n"+call(22)+expect("rax",0)+expect("rdx",0)+report(202)+finish()
        c=ENTER+call(20)+expect("rax",2)+report(303)+finish()
        make_asm(work,root,"a",a);make_asm(work,root,"b",b);make_asm(work,root,"c",c)
        iso=work/"orphan.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-console","--romfs-root",str(root)))
        summary=b"M5_STATUS completed=3 ok=3 nonzero=0 fault=0 syscall=0 timeout=0 cancelled=0\n"
        trace,uart=exercise(iso,[(b"run /dual-a.hke\r",done),(b"status\r",summary),
            (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML,cpu="qemu64,+x2apic")
        for output in (trace,uart):
            assert output.count(summary)==1 and output.count(b"reclaimed=6\n")==3,output
            for value in (101,202,303): assert f"value={value}\n".encode() in output,output
        print("M5 RUNTIME orphan survives parent exit, spawns in retired slot, collects descendant PASS",flush=True)

        # FIFO order across reuse of the circular queue and genuine
        # blocked-receiver delivery. Parent sends first four, child
        # acknowledges, parent sends eight more. Consumer verifies every
        # full-width payload, not just the number of messages.
        a=ENTER+call(17)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"
        for v in (10,11,12,13):
            a+=f"mov %r12,%rdi\nmov ${v},%esi\n"+call(19)+expect("rax",0)
        a+=call(24)+expect("rax",0)+expect("rdx",100)
        for v in range(20,28):
            a+=f"mov %r12,%rdi\nmov ${v},%esi\n"+call(19)+expect("rax",0)
        a+=call(24)+expect("rax",0)+expect("rdx",200)+report(404)+finish()
        b=ENTER+call(17)+"test %rax,%rax\njz fail\nmov %rax,%r12\n"
        for v in (10,11,12,13):
            b+=call(24)+expect("rax",0)+expect("rdx",v)
        b+="mov %r12,%rdi\nmov $100,%esi\n"+call(19)+expect("rax",0)
        for v in range(20,28):
            b+=call(24)+expect("rax",0)+expect("rdx",v)
        b+="mov %r12,%rdi\nmov $200,%esi\n"+call(19)+expect("rax",0)+report(505)+finish()
        make_asm(work,root,"a",a);make_asm(work,root,"b",b)
        iso=work/"fifo-order.iso"
        build(ROOT/"examples/kernel.html",iso,work,("--dual-hkex","--dual-console","--romfs-root",str(root)))
        summary=b"M5_STATUS completed=2 ok=2 nonzero=0 fault=0 syscall=0 timeout=0 cancelled=0\n"
        trace,uart=exercise(iso,[(b"runpair /dual-a.hke /dual-b.hke\r",done),
            (b"status\r",summary),(b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML,cpu="qemu64,+x2apic")
        for output in (trace,uart):
            assert output.count(summary)==1 and output.count(b"reclaimed=6\n")==2,output
            assert b"value=404\n" in output and b"value=505\n" in output,output
        print("M5 RUNTIME actual FIFO payload order and repeated queue use PASS",flush=True)

if __name__=="__main__":
    main()
    edge_cases()
