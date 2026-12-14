#!/usr/bin/env python3
"""Real COM1 launches and repeats single/pair HKEX batches in one boot."""
from pathlib import Path
import tempfile
from test_m4_user_preempt import build
from test_m5_interactive_run import exercise, HTML, BASE
from test_m5_dual_hkex import app, make_asm, ENTER
from test_native_ring3 import native_image
from test_boot import ROOT

DONE=b"M5_BATCH_DONE\nM5_PROMPT> "
def main():
    with tempfile.TemporaryDirectory(prefix="htmlk-dual-console-") as tmp:
        work=Path(tmp); root=work/"romfs";root.mkdir()
        make_asm(work,root,"a",ENTER+"mov $111,%edi\nmov $2,%eax\nint $0x80\n1: pause\njmp 1b\n")
        make_asm(work,root,"b",app(29,7))
        make_asm(work,root,"fault",ENTER+"ud2\n")
        native_image(ROOT/"examples/user-programs/html-hello.html",root/"ok.hke")
        (root/"bad.hke").write_bytes(b"not an HKEX")
        iso=work/"console.iso"
        build(ROOT/"examples/kernel.html",iso,work,
              ("--dual-hkex","--dual-console","--romfs-root",str(root),"--kernel-native"))
        assert exercise(iso,[],HTML,idle=True,cpu="qemu64,+x2apic")[0]==BASE
        summary=b"M5_STATUS completed=9 ok=1 nonzero=3 fault=1 syscall=0 timeout=4 cancelled=0\n"
        history=(b"M5_HISTORY_BEGIN count=8\n"
                 b"M5_HISTORY id=2 result=timeout exit=- path=/dual-a.hke\n"
                 b"M5_HISTORY id=3 result=ok exit=0 path=/ok.hke\n"
                 b"M5_HISTORY id=4 result=fault exit=- path=/dual-fault.hke\n"
                 b"M5_HISTORY id=5 result=timeout exit=- path=/dual-a.hke\n"
                 b"M5_HISTORY id=6 result=nonzero exit=7 path=/dual-b.hke\n"
                 b"M5_HISTORY id=7 result=nonzero exit=7 path=/dual-b.hke\n"
                 b"M5_HISTORY id=8 result=timeout exit=- path=/dual-a.hke\n"
                 b"M5_HISTORY id=9 result=timeout exit=- path=/dual-a.hke\n"
                 b"M5_HISTORY_END\n")
        detail=b"M5_INSPECT id=9 result=timeout exit=- reports=1 frames_reclaimed=6 verified_irq_ticks=4 path=/dual-a.hke\n"
        commands=[
          (b"help\r",b"M5_HELP help ls cat /path run /path runpair /a /b catalog exit status history inspect ID\n"),
          (b"status\r",b"M5_STATUS completed=0 ok=0 nonzero=0 fault=0 syscall=0 timeout=0 cancelled=0\n"),
          (b"runpair /dual-a.hke /missing.hke\r",b"M5_ERR_BATCH_REJECTED\nM5_PROMPT> "),
          (b"runpair /dual-a.hke /bad.hke\r",b"M5_ERR_BATCH_REJECTED\nM5_PROMPT> "),
          (b"runpair /dual-a.hke /../bad.hke\r",b"M5_ERR_INVALID_PATH\nM5_PROMPT> "),
          (b"runpair /dual-a.hke /dual-b.hke /ok.hke\r",b"M5_ERR_INVALID_PATH\nM5_PROMPT> "),
          (b"runpair /dual-a.hke /dual-b.hke\r",DONE),
          (b"run /ok.hke\r",DONE),
          (b"runpair /dual-fault.hke /dual-a.hke\r",DONE),
          (b"runpair /dual-b.hke /dual-b.hke\r",DONE),
          (b"runpair /dual-a.hke /dual-a.hke\r",DONE),
          (b"status\r",summary),
          (b"history\r",history),
          (b"inspect 1\r",b"M5_ERR_RUN_NOT_RETAINED\n"),
          (b"inspect 9\r",detail),
          (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML),
        ]
        for n in range(3):
            trace,uart=exercise(iso,commands,HTML,cpu="qemu64,+x2apic")
            for data in (trace,uart):
                assert data.count(summary)==data.count(history)==data.count(detail)==1,data
                assert data.count(b"M5_BATCH_DONE\n")==5,data
                assert data.count(b"M5_DUAL_ALL_RECLAIMED\n")==5,data
                assert data.count(b"reclaimed=6\n")==9,data
                assert data.count(b"M5_DUAL 0 value=2026\n")==1,data
                assert data.count(b"M5_ERR_BATCH_REJECTED\n")==2,data
                assert data.count(b"M5_DUAL_TWO_HKEX_READY\n")==4,data
                assert data.count(b"M5_DUAL_ONE_HKEX_READY\n")==1,data
                assert data.count(b"timeout=0 ticks=4 reports=1 reclaimed=6\n")==4,data
            print(f"M5 DUAL CONSOLE boot {n+1}/3: five repeated batches, nine completions, exact COM1/history/usage PASS",flush=True)
if __name__=="__main__":
    main()
