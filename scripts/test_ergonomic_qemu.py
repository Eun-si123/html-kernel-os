#!/usr/bin/env python3
"""Actual kernel and guarded Ring3 tests of bounded shorthand syntax."""
import os
from pathlib import Path
import tempfile
from test_boot import ROOT, assert_boot, build as build_kernel
from test_m5_interactive_run import build, exercise, HTML


def main():
    cache=Path(os.environ.get("HTMLK_CACHE_DIR",str(ROOT/"build/.cache")))
    source=(ROOT/"examples/ergonomic-program.html").read_text()
    with tempfile.TemporaryDirectory(prefix="htmlk-ergonomics-") as td:
        work=Path(td)
        previous=None
        for values,expected in [("3, 7, 2",12),("3, 8, 2",13)]:
            app=work/f"app-{expected}.html"
            app.write_text(source.replace("3, 7, 2",values))
            kernel=work/f"kernel-{expected}.html"
            kernel.write_text(app.read_text().replace("<program>","<kernel><onboot>").replace("</program>","</onboot></kernel>"))
            kernel_iso=work/f"kernel-{expected}.iso"
            result=build_kernel(kernel,kernel_iso,cache,work)
            assert result.returncode==0,result.stdout
            assert_boot(kernel_iso,f"{expected}\n")
            iso=work/f"app-{expected}.iso"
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
            print(f"ergonomics kernel and Ring3 x2: {expected}; reclaim PASS",flush=True)


if __name__=="__main__":
    main()
