#!/usr/bin/env python3
"""Boot newly accepted, still bounded conditional function work on real CPU emulation."""
import os
from pathlib import Path
import tempfile
from test_boot import ROOT, assert_boot, build as build_kernel
from test_m5_interactive_run import build, exercise, HTML


def main():
    cache=Path(os.environ.get("HTMLK_CACHE_DIR",str(ROOT/"build/.cache")))
    source=(ROOT/"examples/branch-budget.html").read_text()
    with tempfile.TemporaryDirectory(prefix="htmlk-branch-bounds-") as td:
        work=Path(td)
        previous=None
        fixtures=[
            ("then", source, 12288),
            ("else", source.replace("choose(0)","choose(1)"), 12352),
            ("constant-index", '<program><main><array name="a" values="10,20"/>'
             '<store name="a" index="(2*3)%5" value="99"/>'
             '<print value="a[u32(4294967295)+2]"/><halt/></main></program>', 99),
            ("cast", '<program><main><array name="a" values="10,20"/>'
             '<store name="a" index="u32(4294967297)" value="99"/>'
             '<print value="a[u64(u32(4294967297))]"/><halt/></main></program>', 99),
        ]
        for mode,app_source,expected in fixtures:
            app=work/f"app-{mode}.html"
            app.write_text(app_source)
            kernel=work/f"kernel-{mode}.html"
            kernel.write_text(app.read_text().replace("<program>","<kernel>").replace("</program>","</kernel>").replace("<main>","<onboot>").replace("</main>","</onboot>"))
            kernel_iso=work/f"kernel-{mode}.iso"
            result=build_kernel(kernel,kernel_iso,cache,work)
            assert result.returncode==0,result.stdout
            assert_boot(kernel_iso,f"{expected}\n")
            iso=work/f"app-{mode}.iso"
            build(ROOT/"examples/kernel.html",iso,work,cache,extra=["--user-app-html",str(app),"--user-fault-recover","--user-timeout"])
            trace,uart=exercise(iso,[
                (b"run /apps/hello.hke\r",b"M5_RUN_DONE\n"),
                (b"run /apps/hello.hke\r",b"M5_RUN_DONE\n"),
                (b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML),
            ],HTML,cpu="qemu64,+x2apic")
            for data in (trace,uart):
                reports=[int(line.split(b"=")[1]) for line in data.splitlines() if line.startswith(b"M5_C_USER_VALUE=")]
                assert reports==[expected]*2,(reports,data)
                assert data.count(b"M5_C_USER_FRAMES_RECLAIMED\n")==2,data
            current=iso.read_bytes()
            assert current!=previous
            previous=current
            print(f"branch bounds kernel and Ring3 x2: {expected}; reclaim PASS",flush=True)


if __name__=="__main__":
    main()
