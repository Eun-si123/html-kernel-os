"""Verify library source changes reach native kernel and Ring3 machine code."""
import os
from pathlib import Path
import subprocess
import tempfile
from test_boot import ROOT, assert_boot, build as build_kernel
from test_m5_interactive_run import build, exercise, HTML
import sys
sys.path.insert(0, str(ROOT))
from htmlk_bundle import bundle

MODULE_LIB = """\
<function name="twice" params="x:u64" returns="u64">
  <return value="x * 2"/>
</function>
"""
MODULE_KERNEL = """\
<kernel arch="x86_64">
  <import path="./module-lib.html"/>
  <onboot>
    <print value="twice(21)"/>
    <halt/>
  </onboot>
</kernel>
"""
MODULE_USER = """\
<program>
  <import path="./module-lib.html"/>
  <main>
    <print value="twice(21)"/>
    <halt/>
  </main>
</program>
"""

def build_module_iso(source, iso, cache, work, extra=()):
    """Build one ISO through scripts/build_boot.py, returning the build log."""
    result = subprocess.run([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--source", str(source), "--out", str(iso),
        "--cache-dir", str(cache), "--work-dir", str(work),
        "--test-exit", *extra,
    ], capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout

def check_modules(work, cache):
    """A <import> program goes straight into an ISO: no bundle step first."""
    (work / "module-lib.html").write_text(MODULE_LIB)
    kernel = work / "module-kernel.html"
    kernel.write_text(MODULE_KERNEL)
    for extra, name in (((), "c"), (("--kernel-native",), "native")):
        iso = work / f"module-kernel-{name}.iso"
        log = build_module_iso(kernel, iso, cache, work, extra)
        if name == "native":
            assert "compiler/native_x86.py" in log, log[-2000:]
            assert "compiler/htmlk.py" not in log, log[-2000:]
        assert_boot(iso, "42\n")
        print(f"module <import> kernel ISO ({name} path) boots 42 PASS", flush=True)
    user = work / "module-user.html"
    user.write_text(MODULE_USER)
    iso = work / "module-user.iso"
    build(ROOT / "examples/kernel.html", iso, work, cache,
          extra=["--user-app-html", str(user), "--user-fault-recover"])
    trace, uart = exercise(iso, [
        (b"run /apps/hello.hke\r", b"M5_RUN_DONE\n"),
        (b"run /apps/hello.hke\r", b"M5_RUN_DONE\n"),
        (b"exit\r", b"M5_CONSOLE_EXIT\n" + HTML),
    ], HTML)
    for data in (trace, uart):
        assert data.count(b"M5_C_USER_VALUE=42\n") == 2, data
        assert data.count(b"M5_C_USER_FRAMES_RECLAIMED\n") == 2, data
    print("module <import> Ring3 --user-app-html boots 42, reclaim PASS", flush=True)
    broken = work / "module-broken.html"
    broken.write_text(MODULE_KERNEL.replace("./module-lib.html", "./missing-lib.html"))
    denied = work / "module-broken.iso"
    result = subprocess.run([
        sys.executable, str(ROOT / "scripts/build_boot.py"),
        "--source", str(broken), "--out", str(denied),
        "--cache-dir", str(cache), "--work-dir", str(work), "--test-exit",
    ], capture_output=True, text=True, timeout=300)
    assert result.returncode != 0 and not denied.exists(), result.stdout
    assert "missing-lib.html" in result.stderr, result.stderr[-2000:]
    print("module <import> missing module refused, naming the module file PASS", flush=True)


def main():
    cache=Path(os.environ.get("HTMLK_CACHE_DIR",str(ROOT/"build/.cache")))
    app=(ROOT/"examples/libraries-app.html").read_text()
    library=(ROOT/"examples/libraries/math.html").read_text()
    with tempfile.TemporaryDirectory(prefix="htmlk-bundle-qemu-") as td:
        work=Path(td)
        for offset, expected in [(0,25),(1,27)]:
            lib=library.replace('value="x * x"',f'value="x * x + {offset}"')
            user=work/f"user-{offset}.html"
            user.write_text(bundle(app,[lib],target="user"))
            kernel=work/f"kernel-{offset}.html"
            kernel.write_text(bundle(app.replace("<program>","<kernel>").replace("</program>","</kernel>").replace("<main>","<onboot>").replace("</main>","</onboot>"),[lib],target="kernel"))
            kernel_iso=work/f"kernel-{offset}.iso"
            result=build_kernel(kernel,kernel_iso,cache,work)
            assert result.returncode==0,result.stdout
            assert_boot(kernel_iso,f"{expected}\n")
            iso=work/f"user-{offset}.iso"
            build(ROOT/"examples/kernel.html",iso,work,cache,extra=["--user-app-html",str(user),"--user-fault-recover"])
            trace,uart=exercise(iso,[(b"run /apps/hello.hke\r",b"M5_RUN_DONE\n"),(b"run /apps/hello.hke\r",b"M5_RUN_DONE\n"),(b"exit\r",b"M5_CONSOLE_EXIT\n"+HTML)],HTML)
            for data in (trace,uart):
                assert data.count(f"M5_C_USER_VALUE={expected}\n".encode())==2,data
                assert data.count(b"M5_C_USER_FRAMES_RECLAIMED\n")==2,data
            print(f"bundle library mutation: kernel and Ring3 x2 output {expected}, reclaim PASS",flush=True)
        check_modules(work,cache)

if __name__=="__main__":
    main()
