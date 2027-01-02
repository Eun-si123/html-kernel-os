#!/usr/bin/env python3
"""Build an actual BIOS/UEFI Limine x86-64 ISO from HTML-generated code."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LIMINE_VERSION = "v12.11.1"
LIMINE_TAR_SHA256 = "953aba25c23abc6d6b4e85e20ec8b9f3a8605450a26997103fa3fddf00e658e6"
PROTOCOL_REV = "877c2d4c50e170575f8b8e7fbf7b8fa89b1dc157"
HEADER_SHA256 = "bd2fa78d45353725952d7f9bd1fec17e3e19e4721af95f961d4d6b9285a1ffeb"
LIMINE_URL = f"https://github.com/Limine-Bootloader/Limine/releases/download/{LIMINE_VERSION}/limine-binary.tar.gz"
HEADER_URL = f"https://raw.githubusercontent.com/limine-bootloader/limine-protocol/{PROTOCOL_REV}/include/limine.h"


#: HTML-compiled Ring3 programs have no static loop, work or report caps; the
#: real x2APIC CPU-time limit is what ends a runaway run, so it is mandatory.
HTML_RING3_TIMEOUT_REQUIRED = (
    "HTML Ring3 programs run only in the guarded --romfs-run-console mode, "
    "where the x2APIC CPU-time limit (--user-timeout) is on by default")
HTML_RING3_UNTIMED_USAGE = (
    "--user-untimed-bounded needs --user-app-html and excludes --user-timeout "
    "and the --user-app-html-proof backends")

PROOF_IMPORT_REFUSED = (
    "--user-app-html-proof recompiles one snapshot file byte-exactly and "
    "cannot resolve <import>: bundle it into one file first "
    "(htmlk bundle --library ...) or pass --user-app-image")


def _compiler_modules():
    """Import `compiler.modules` with the repository root on sys.path."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from compiler import modules
    return modules


def _module_message(source: Path, error: Exception, document=None) -> str:
    """Name the file and line a module diagnostic really came from.

    `modules.translate` maps a composed-document position back to the file it
    was spliced from, so a builder never reports a line of its own snapshot.
    """
    if document is not None:
        error = _compiler_modules().translate(error, document)
    file = getattr(error, "file", None) or str(source)
    return f"{file}: {error}"


def composed_source(source: Path):
    """The resolved document when `source` uses `<import>`, else None.

    Only a source that actually imports a module takes the module route: an
    import-free file returns None, so every existing builder command line and
    its artifact bytes stay exactly what they were.
    """
    modules = _compiler_modules()
    text = source.read_text(encoding="utf-8")
    try:
        document = modules.prepare(text, path=str(source))
    except modules.CompileError as error:  # missing file, cycle, duplicate name
        raise ValueError(_module_message(source, error)) from None
    if document.text == text and not document.resolved:
        return None
    return document


def kernel_native_command(source: Path, out: Path, *, test_exit: bool) -> list[str]:
    """The N4 kernel backend command: `compiler/native_x86.py --target kernel`.

    A module program is handed over as its resolved snapshot; an import-free
    source is passed exactly as it came, so its command line and its object
    bytes are what this builder always produced.
    """
    command = [sys.executable, str(ROOT / "compiler/native_x86.py"),
               str(source), "--target", "kernel", "--out", str(out)]
    if test_exit:
        command.append("--qemu-test-exit")
    return command


def kernel_c_source(source: Path, document) -> str:
    """Generated C for a resolved kernel document, in the application's terms."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from compiler.htmlk import compile_html
    from compiler.language import CompileError
    try:
        return compile_html(document.text, target="kernel")
    except CompileError as error:
        raise ValueError(_module_message(source, error, document)) from None


def check_kernel_native_source(source: Path, document) -> None:
    """Lower a resolved kernel document before the native backend sees it.

    The backend runs on a snapshot file, so a front-end error has to surface
    here, against the application file and line it really came from.
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from compiler.ir import lower
    from compiler.language import CompileError
    try:
        lower(document.text, target="kernel")
    except CompileError as error:
        raise ValueError(_module_message(source, error, document)) from None


def untimed_bounded_check(source: Path) -> None:
    """An untimed HTML Ring3 build must prove termination statically."""
    sys.path.insert(0, str(ROOT))
    from compiler.language import CompileError
    from compiler.numeric_types import check_untimed_user
    document = composed_source(source)
    text = source.read_text(encoding="utf-8") if document is None else document.text
    try:
        check_untimed_user(text)
    except CompileError as error:
        if document is not None:
            raise ValueError("--user-untimed-bounded: "
                             + _module_message(source, error, document)) from None
        raise ValueError(f"--user-untimed-bounded: {error}") from None

def run(*args: str, cwd: Path | None = None) -> None:
    print("+", " ".join(map(str, args)), flush=True)
    subprocess.run(list(map(str, args)), cwd=cwd, check=True)
def pinned_file(path: Path, url: str, expected: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
        return path
    if path.exists():
        raise RuntimeError(f"cached dependency digest mismatch: {path}")
    with urlopen(url, timeout=40) as response:
        data = response.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise RuntimeError(f"dependency too large: {url}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected:
        raise RuntimeError(f"pinned dependency checksum mismatch: {url}: {digest}")
    path.write_bytes(data)
    return path


def get_limine(cache: Path) -> tuple[Path, Path]:
    archive = pinned_file(cache / "limine-v12.11.1.tar.gz", LIMINE_URL, LIMINE_TAR_SHA256)
    header = pinned_file(cache / "limine.h", HEADER_URL, HEADER_SHA256)
    dist = cache / "limine-v12.11.1"
    tool = dist / "limine-binary" / "limine"
    if not tool.is_file():
        dist.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(dist, filter="data")
        run("make", "-C", dist / "limine-binary")
    return dist / "limine-binary", header
def build(source: Path, out: Path, cache: Path, work_root: Path, test_exit: bool,
          memory_probe: bool = False, memory_probe_badmap: bool = False,
          video_console: bool = False, video_test: bool = False,
          exception_idt: bool = False, fault_test: str | None = None,
          paging_probe: bool = False, paging_fault_test: bool = False,
          paging_recover_test: bool = False, owned_frame_test: bool = False,
          tss_ist: bool = False, double_fault_test: bool = False,
          multi_page_test: bool = False, multi_page_fault_test: bool = False,
          task_probe: bool = False, task_negative_test: bool = False,
          timer_probe: bool = False, timer_mask_test: bool = False,
          preempt_probe: bool = False, preempt_timer_mask: bool = False,
          preempt_bad_frame: bool = False,
          user_probe: bool = False, user_bad_syscall: bool = False,
          user_privileged_io: bool = False, user_read_kernel: bool = False,
          user_write_code: bool = False, isolation_probe: bool = False,
          isolation_gp: bool = False, isolation_ro: bool = False,
          isolation_forged: bool = False,
          isolation_survivor_fault: bool = False,
          user_preempt: bool = False, user_preempt_mask: bool = False,
          user_preempt_bad_frame: bool = False,
          user_preempt_fault: bool = False,
          user_preempt_survivor_fault: bool = False,
          user_preempt_fault_gp: bool = False,
          user_preempt_fault_ro: bool = False,
          user_preempt_corrupt_gpr: bool = False,
          user_preempt_bad_cr3: bool = False,
          user_preempt_revoke_b: bool = False,
          romfs_probe: bool = False, romfs_negative: bool = False,
          romfs_root: Path | None = None,
          romfs_console: bool = False,
          user_loader: bool = False, user_app_source: Path | None = None,
          user_app_image: Path | None = None,
          interactive_run: bool = False,
          user_fault_recover: bool = False,
          user_timeout: bool = False,
          user_timeout_mask: bool = False,
          user_app_html: Path | None = None,
          user_app_html_proof: Path | None = None,
          user_app_tcc_proof: bool = False,
          user_app_tcc_path: str = 'tcc',
          user_app_js_proof: bool = False,
          user_app_js_node: str | None = None,
          user_app_native_proof: bool = False,
          kernel_native: bool = False,
          heap_probe: bool = False,
          heap_vm_probe: bool = False,
          heap_vm_revoke_fault: bool = False,
          heap_vm_nx_fault: bool = False,
          heap_vm_guard_fault: bool = False,
          dual_hkex: bool = False,
          dual_console: bool = False,
          dual_fxstate: bool = False,
          user_untimed_bounded: bool = False) -> None:
    if dual_fxstate and not dual_hkex:
        raise ValueError("dual FX state requires --dual-hkex")
    if dual_console and not dual_hkex:
        raise ValueError("dual console requires --dual-hkex")
    if dual_hkex and (not user_preempt or not test_exit or not exception_idt or not tss_ist or
                      any((user_preempt_mask,user_preempt_bad_frame,user_preempt_fault,
                           user_preempt_survivor_fault,user_preempt_fault_gp,user_preempt_fault_ro,
                           user_preempt_corrupt_gpr,user_preempt_bad_cr3,user_preempt_revoke_b,
                           romfs_probe,romfs_console,user_loader,interactive_run))):
        raise ValueError("dual HKEX requires standalone user-preempt, IDT, TSS and test-exit")
    if kernel_native and (video_console or video_test):
        raise ValueError("--kernel-native emits the serial/debugcon channel only; "
                         "the mapped RGB framebuffer console is not implemented (N4 limit)")
    if heap_probe and any((
            memory_probe, memory_probe_badmap, video_console, video_test,
            exception_idt, fault_test is not None, paging_probe,
            paging_fault_test, paging_recover_test, owned_frame_test, tss_ist,
            double_fault_test, multi_page_test, multi_page_fault_test,
            task_probe, task_negative_test, timer_probe, timer_mask_test,
            preempt_probe, preempt_timer_mask, preempt_bad_frame, user_probe,
            user_bad_syscall, user_privileged_io, user_read_kernel,
            user_write_code, isolation_probe, isolation_gp, isolation_ro,
            isolation_forged, isolation_survivor_fault, user_preempt,
            user_preempt_mask, user_preempt_bad_frame, user_preempt_fault,
            user_preempt_survivor_fault, user_preempt_fault_gp,
            user_preempt_fault_ro, user_preempt_corrupt_gpr,
            user_preempt_bad_cr3, user_preempt_revoke_b, romfs_probe,
            romfs_negative, romfs_console, user_loader, interactive_run,
            user_fault_recover, user_timeout, user_timeout_mask)):
        raise ValueError("the M3 kernel heap probe runs alone; memory, paging, "
                         "IDT/TSS, ROMFS and Ring3 proof images are separate")
    if sum((heap_vm_revoke_fault, heap_vm_nx_fault, heap_vm_guard_fault)) > 1:
        raise ValueError("kernel-window revoked-page, NX and guard fault images are "
                         "mutually exclusive")
    if (heap_vm_revoke_fault or heap_vm_nx_fault or heap_vm_guard_fault) and not (exception_idt and heap_vm_probe):
        raise ValueError("a kernel-window fault image requires --heap-vm-probe and --exception-idt")
    if heap_vm_probe and (heap_probe or any((
            memory_probe, memory_probe_badmap, video_console, video_test,
            fault_test is not None, paging_probe, paging_fault_test,
            paging_recover_test, owned_frame_test, (tss_ist and not heap_vm_guard_fault),
            double_fault_test, multi_page_test, multi_page_fault_test, task_probe,
            task_negative_test, timer_probe, timer_mask_test, preempt_probe,
            preempt_timer_mask, preempt_bad_frame, user_probe, user_bad_syscall,
            user_privileged_io, user_read_kernel, user_write_code,
            isolation_probe, isolation_gp, isolation_ro, isolation_forged,
            isolation_survivor_fault, user_preempt, user_preempt_mask,
            user_preempt_bad_frame, user_preempt_fault,
            user_preempt_survivor_fault, user_preempt_fault_gp,
            user_preempt_fault_ro, user_preempt_corrupt_gpr, user_preempt_bad_cr3,
            user_preempt_revoke_b, romfs_probe, romfs_negative, romfs_console,
            user_loader, interactive_run, user_fault_recover, user_timeout,
            user_timeout_mask))):
        raise ValueError("the M3 kernel-window heap probe runs alone apart from an "
                         "optional exception IDT; other proof images are separate")
    if user_untimed_bounded and (user_app_html is None or user_timeout
                                 or user_app_html_proof is not None):
        raise ValueError(HTML_RING3_UNTIMED_USAGE)
    if user_app_html is not None or user_app_html_proof is not None:
        # The x2APIC CPU-time limit is mandatory for every HTML Ring3 run
        # (see main), unless the program is statically bounded and the
        # untimed build is asked for explicitly.
        if not interactive_run:
            raise ValueError(HTML_RING3_TIMEOUT_REQUIRED)
        if user_untimed_bounded:
            untimed_bounded_check(user_app_html)
        else:
            user_fault_recover = user_timeout = True
    if sum(p is not None for p in
           (user_app_html,user_app_source,user_app_image)) > 1:
        raise ValueError("M5 user app HTML, assembly and binary are exclusive")
    if user_app_html is not None and (
        user_app_html.is_symlink() or not user_app_html.is_file()):
        raise ValueError("M5 user HTML source must be a regular non-symlink file")
    if (user_app_tcc_proof and user_app_js_proof) or \
            (user_app_native_proof and (user_app_tcc_proof or user_app_js_proof)):
        raise ValueError('TinyCC, browser JS and native proofs are exclusive backends')
    if (user_app_tcc_proof or user_app_js_proof or user_app_native_proof) and \
            user_app_html_proof is None:
        raise ValueError('TinyCC/browser/native proof requires an explicit HTML source '
                         'and prebuilt HKEX')
    if user_app_tcc_proof and not (interactive_run and user_fault_recover and
                                   user_timeout and exception_idt and tss_ist):
        raise ValueError('TinyCC user ABI requires guarded interactive x2APIC timeout mode')
    if user_app_js_proof and not (interactive_run and user_fault_recover and
                                  user_timeout and exception_idt and tss_ist):
        raise ValueError('browser JS user ABI requires guarded interactive x2APIC timeout mode')
    if user_app_html_proof is not None:
        if user_app_image is None or user_app_html is not None or user_app_source is not None:
            raise ValueError("HTML proof requires exactly --user-app-image")
        if user_app_html_proof.is_symlink() or not user_app_html_proof.is_file():
            raise ValueError("HTML proof must be a real non-symlink regular file")
        if user_app_image.is_symlink() or not user_app_image.is_file():
            raise ValueError("HTML proof image must be a real non-symlink regular file")
        # The proof recompiles this one file byte-exactly, so it has to be the
        # whole program: an <import> is refused here, before anything is fetched.
        with user_app_html_proof.open("rb") as handle:
            head = handle.read(131073).decode("utf-8", errors="replace")
        if _compiler_modules().scan(head).imports:
            raise ValueError(PROOF_IMPORT_REFUSED)
    if user_app_native_proof and user_app_html_proof is None:
        raise ValueError("native Ring3 proof requires --user-app-html-proof source and --user-app-image")
    if user_app_native_proof and not (interactive_run and user_fault_recover and
                                      user_timeout and exception_idt and tss_ist):
        raise ValueError('native Ring3 user ABI requires guarded interactive x2APIC timeout mode')
    if user_app_html is not None and not (user_loader or interactive_run):
        raise ValueError("M5 user HTML source requires a user loader or run console")
    if user_timeout and not (user_fault_recover and interactive_run and
                             exception_idt and tss_ist):
        raise ValueError("M5-E2 requires full M5-E1 interactive mode")
    if user_timeout_mask and not (user_timeout and test_exit):
        raise ValueError("M5-E2 masked timer negative needs --test-exit")
    if user_fault_recover and not (interactive_run and exception_idt and tss_ist):
        raise ValueError("M5-E1 requires interactive run + exception IDT and TSS")
    if interactive_run:
        if not (exception_idt and tss_ist) or any((
            memory_probe, video_console, paging_probe, task_probe,
            timer_probe, preempt_probe, user_probe, isolation_probe,
            user_preempt, romfs_probe, romfs_console, user_loader,
            fault_test is not None, double_fault_test,
            paging_fault_test, paging_recover_test, romfs_negative,
            user_bad_syscall, user_privileged_io, user_read_kernel,
            user_write_code, isolation_gp, isolation_ro, isolation_forged,
            isolation_survivor_fault, user_preempt_mask, user_preempt_bad_frame,
            user_preempt_fault, user_preempt_survivor_fault,
            user_preempt_fault_gp, user_preempt_fault_ro)):
            raise ValueError("M5-D1 needs IDT/TSS and no other probes")
    if user_loader:
        if not (exception_idt and tss_ist) or any((
            memory_probe, video_console, paging_probe, task_probe,
            timer_probe, preempt_probe, user_probe, isolation_probe,
            user_preempt, romfs_probe, romfs_console,
            fault_test is not None, double_fault_test,
            paging_fault_test, paging_recover_test, romfs_negative,
            user_bad_syscall, user_privileged_io, user_read_kernel,
            user_write_code, isolation_gp, isolation_ro,
            isolation_forged, isolation_survivor_fault,
            user_preempt_mask, user_preempt_bad_frame,
            user_preempt_fault, user_preempt_survivor_fault,
            user_preempt_fault_gp, user_preempt_fault_ro)):
            raise ValueError("M5-C1 requires IDT+TSS only, no other probes")
        if user_app_source is not None and user_app_image is not None:
            raise ValueError("M5-C1 source and prebuilt image are exclusive")
    elif not interactive_run and (user_app_source is not None or user_app_image is not None):
        raise ValueError("M5-C1 app parameters require --user-loader-probe")
    if romfs_console and romfs_probe:
        raise ValueError("M5-A probe and M5-B console are exclusive")
    if romfs_negative and not (romfs_probe and test_exit):
        raise ValueError("M5-A denial requires ROMFS probe and test exit")
    if (romfs_probe or romfs_console) and any((memory_probe, video_console, exception_idt,
                            paging_probe, tss_ist, task_probe, timer_probe,
                            preempt_probe, user_probe, isolation_probe,
                            user_preempt)):
        raise ValueError("M5-A ROMFS is independent of M4 IRQ/user probes")
    dist, header = get_limine(cache)
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="htmlk-boot-", dir=work_root) as temp:
        build_dir = Path(temp)
        proved_image: bytes | None = None
        if user_app_html_proof is not None:
            # M2-UX2: a precompiled HKEX can opt into HTML-specific checked
            # syscalls ONLY if the exact source regenerates the exact bytes.
            # Preserve a snapshot to prevent a source/image TOCTOU mismatch.
            proof_source = user_app_html_proof.read_bytes()
            if not proof_source or len(proof_source) > 131072:
                raise ValueError("HTML proof source must contain 1..131072 bytes")
            proof_snapshot = build_dir / "proof-source.html"
            proof_snapshot.write_bytes(proof_source)
            proved_image = user_app_image.read_bytes()
            if not 0 < len(proved_image) <= 4096:
                raise ValueError("HTML proof image must contain 1..4096 bytes")
            rebuilt_image = build_dir / "proof-recompiled.hke"
            # Never use TCC's ABI privileges merely because the image has
            # an HKEX header. Rebuild from a snapshot of canonical HTMLK with
            # the SELECTED backend and compare the ENTIRE generated image.
            if user_app_native_proof:
                # N3: the direct machine-code backend must regenerate the exact
                # image bytes. No C compiler, assembler or linker is involved.
                proof_args = [sys.executable, ROOT / 'compiler' / 'native_x86.py',
                              '--target', 'user', str(proof_snapshot),
                              '--out', str(rebuilt_image)]
            else:
                backend_script = ('build_tcc_html_user_image.py' if user_app_tcc_proof else
                                  'build_browser_hkex.py' if user_app_js_proof else
                                  'build_html_user_image.py')
                proof_args = [sys.executable, ROOT / 'scripts' / backend_script,
                              '--source', proof_snapshot, '--out', rebuilt_image]
                if user_app_tcc_proof:
                    proof_args.extend(('--tcc', user_app_tcc_path))
                if user_app_js_proof and user_app_js_node:
                    proof_args.extend(('--node', user_app_js_node))
            run(*proof_args)
            if rebuilt_image.read_bytes() != proved_image:
                raise ValueError("HTML source proof does not match precompiled HKEX bytes")
        generated = build_dir / "kernel.c"
        generated_obj = build_dir / "html_kernel.o"
        entry_obj = build_dir / "entry.o"
        kernel = build_dir / "kernel.elf"
        iso_root = build_dir / "iso_root"
        composed = composed_source(source)
        if kernel_native:
            # N4: the HTMLK kernel program is a relocatable ELF64 object written
            # byte by byte by the in-repository backend. No C compiler and no
            # assembler ever see this source; GCC compiles only boot/ below.
            native_source = source.resolve()
            if composed is not None:
                # A module program is resolved first: the backend compiles the
                # resolved document from a snapshot, and a front-end error was
                # already reported against the file and line it came from.
                check_kernel_native_source(source, composed)
                native_source = build_dir / "composed-source.html"
                native_source.write_text(composed.text, encoding="utf-8")
            run(*kernel_native_command(native_source, generated_obj,
                                       test_exit=test_exit))
            run("readelf", "-h", generated_obj)
            run("readelf", "-s", generated_obj)
        elif composed is not None:
            generated.write_text(kernel_c_source(source, composed), encoding="utf-8")
        else:
            run(sys.executable, ROOT / "compiler/htmlk.py", source.resolve(), "--out", generated)
        # Deterministic guest ISA: hosted GCC may target BMI2 (SHLX),
        # but baseline QEMU qemu64 deliberately lacks that extension.
        # `-mcld` emits CLD before GCC-generated string instructions
        # (`rep stosq`/`rep movs`) as defense in depth: exception entry
        # does not clear RFLAGS.DF, and explicit entry CLDs live in the
        # exception handlers and kernel return paths.
        flags = ["-std=c11", "-O2", "-march=x86-64", "-mtune=generic",
                 "-mno-bmi2", "-mcld", "-ffreestanding", "-fno-builtin",
                 "-fno-stack-protector", "-fno-pie", "-fno-pic", "-fno-common",
                 "-mno-red-zone", "-mcmodel=kernel", "-mgeneral-regs-only",
                 "-fcf-protection=none", "-Wall", "-Wextra", "-Werror"]
        define = ["-DHTMLK_QEMU_TEST_EXIT"] if test_exit else []
        if user_app_html is not None or user_app_html_proof is not None:
            define.append("-DHTMLK_M5_USER_TEXT")
            define.append("-DHTMLK_M5_USER_MULTI_REPORT")
            define.append("-DHTMLK_M5_USER_EXIT_STATUS")
            define.append("-DHTMLK_M5_USER_U64_OUTPUT")
            define.append("-DHTMLK_M5_USER_I64_OUTPUT")
        if user_loader or interactive_run:
            define.append("-DHTMLK_M5_USER_LOADER")
        if interactive_run:
            define.extend(("-DHTMLK_M5_INTERACTIVE_RUN", "-DHTMLK_M5_SERIAL_CONSOLE"))
        if user_fault_recover:
            define.append("-DHTMLK_M5_USER_FAULT_RECOVER")
        if user_timeout:
            define.append("-DHTMLK_M5_USER_TIMEOUT")
        if user_timeout_mask:
            define.append("-DHTMLK_M5_USER_TIMEOUT_MASK")
        if romfs_probe:
            define.append("-DHTMLK_M5_ROMFS_PROBE")
        if romfs_console:
            define.append("-DHTMLK_M5_SERIAL_CONSOLE")
        if romfs_negative:
            define.append("-DHTMLK_M5_ROMFS_NEGATIVE")
        if isolation_probe and (not exception_idt or not tss_ist or user_probe or user_preempt or
                                memory_probe or paging_probe or video_console or
                                task_probe or timer_probe or preempt_probe or
                                fault_test is not None or double_fault_test):
            raise ValueError("M4 isolation requires only IDT+TSS/IST")
        iso_negatives = (isolation_gp, isolation_ro, isolation_forged,
                         isolation_survivor_fault)
        if any(iso_negatives) and not (isolation_probe and test_exit):
            raise ValueError("M4 isolation negatives require probe and test-exit")
        if sum(bool(x) for x in iso_negatives) > 1:
            raise ValueError("M4 isolation negatives are exclusive")
        if isolation_probe:
            define.append("-DHTMLK_M4_USER_ISOLATION")
        if isolation_gp:
            define.append("-DHTMLK_M4_ISO_GP")
        if isolation_ro:
            define.append("-DHTMLK_M4_ISO_RO")
        if isolation_forged:
            define.append("-DHTMLK_M4_ISO_FORGED_FRAME")
        if isolation_survivor_fault:
            define.append("-DHTMLK_M4_ISO_SURVIVOR_FAULT")
        if user_probe and (not exception_idt or not tss_ist or user_preempt or
                           memory_probe or paging_probe or video_console or
                           task_probe or timer_probe or preempt_probe or
                           fault_test is not None or double_fault_test):
            raise ValueError("M4 user probe requires only IDT and TSS/IST")
        user_negatives = (user_bad_syscall, user_privileged_io,
                          user_read_kernel, user_write_code)
        if any(user_negatives) and not (user_probe and test_exit):
            raise ValueError("M4 user negatives require --user-probe --test-exit")
        if sum(bool(x) for x in user_negatives) > 1:
            raise ValueError("M4 ring3 negative controls are exclusive")
        if user_probe:
            define.append("-DHTMLK_M4_USER_PROBE")
        if user_bad_syscall:
            define.append("-DHTMLK_M4_USER_BAD_SYSCALL")
        if user_privileged_io:
            define.append("-DHTMLK_M4_USER_PRIVILEGED_IO")
        if user_read_kernel:
            define.append("-DHTMLK_M4_USER_READ_KERNEL")
        if user_write_code:
            define.append("-DHTMLK_M4_USER_WRITE_CODE")
        if preempt_probe and (user_preempt or not exception_idt or task_probe or timer_probe or
                              paging_probe or memory_probe or video_console or
                              tss_ist or fault_test is not None):
            raise ValueError("M4 x2APIC preemption requires only the IDT (no other probes)")
        if preempt_bad_frame and not (preempt_probe and test_exit):
            raise ValueError("M4 bad-frame negative requires preempt-probe and test-exit")
        if preempt_bad_frame:
            define.append("-DHTMLK_M4_PREEMPT_BAD_FRAME_TEST")
        if preempt_timer_mask and not (preempt_probe and test_exit):
            raise ValueError("M4 x2APIC masked negative requires preempt-probe and test-exit")
        if preempt_probe:
            define.append("-DHTMLK_M4_X2APIC_PREEMPT")
        if preempt_timer_mask:
            define.append("-DHTMLK_M4_PREEMPT_TIMER_MASK_TEST")
        if user_preempt:
            if (not exception_idt or not tss_ist or user_probe or isolation_probe or
                    preempt_probe or memory_probe or paging_probe or video_console or
                    task_probe or timer_probe or fault_test is not None or double_fault_test):
                raise ValueError("M4 D1 user preemption requires only IDT and TSS")
            define.append("-DHTMLK_M4_USER_PREEMPT")
            if dual_hkex:
                define.append("-DHTMLK_M5_DUAL_HKEX")
                if dual_fxstate:
                    define.append("-DHTMLK_M5_DUAL_FXSTATE")
                if dual_console:
                    define.append("-DHTMLK_M5_DUAL_CONSOLE")
        d1_negatives=(user_preempt_mask, user_preempt_bad_frame,
                      user_preempt_corrupt_gpr, user_preempt_bad_cr3,
                      user_preempt_revoke_b)
        if any(d1_negatives) and not (user_preempt and test_exit):
            raise ValueError("M4 D1 negatives require probe and test-exit")
        if sum(bool(x) for x in d1_negatives)>1:
            raise ValueError("M4 D1 negative controls are exclusive")
        if user_preempt_mask:
            define.append("-DHTMLK_M4_D1_TIMER_MASK")
        if user_preempt_bad_frame:
            define.append("-DHTMLK_M4_D1_BAD_FRAME")
        if user_preempt_corrupt_gpr:
            define.append("-DHTMLK_M4_D1_CORRUPT_GPR")
        if user_preempt_bad_cr3:
            define.append("-DHTMLK_M4_D1_WRONG_CR3")
        if user_preempt_revoke_b:
            define.append("-DHTMLK_M4_D1_REVOKE_B_CODE")
        if (user_preempt_fault or user_preempt_survivor_fault) and not (
                user_preempt and test_exit):
            raise ValueError("M4 D2 fault requires user preempt and test-exit")
        if user_preempt_survivor_fault and not user_preempt_fault:
            raise ValueError("M4 D2 survivor fault requires A recovery first")
        if user_preempt_fault and any(d1_negatives):
            raise ValueError("M4 D2 fault cannot mix D1 negatives")
        if user_preempt_fault:
            define.append("-DHTMLK_M4_D2_FAULT")
        if user_preempt_survivor_fault:
            define.append("-DHTMLK_M4_D2_B_FAULT")
        if (user_preempt_fault_gp or user_preempt_fault_ro) and not (
                user_preempt_fault and test_exit):
            raise ValueError("M4 D2 A alternate faults require D2 + test-exit")
        if (user_preempt_fault_gp and user_preempt_fault_ro) or (
                user_preempt_survivor_fault and
                (user_preempt_fault_gp or user_preempt_fault_ro)):
            raise ValueError("M4 D2 alternate CPU fault probes are exclusive")
        if user_preempt_fault_gp:
            define.append("-DHTMLK_M4_D2_A_GP")
        if user_preempt_fault_ro:
            define.append("-DHTMLK_M4_D2_A_RO")
        if timer_probe and not (exception_idt and task_probe):
            raise ValueError("M4 PIT timer requires --exception-idt and --task-probe")
        if timer_mask_test and not (timer_probe and test_exit):
            raise ValueError("M4 timer mask negative requires --timer-probe --test-exit")
        if timer_probe:
            define.append("-DHTMLK_M4_TIMER_PROBE")
        if timer_mask_test:
            define.append("-DHTMLK_M4_TIMER_MASK_TEST")
        if task_negative_test and not task_probe:
            raise ValueError("M4 negative task oracle needs task probe")
        if task_probe:
            define.append("-DHTMLK_M4_TASK_PROBE")
        if task_negative_test:
            define.append("-DHTMLK_M4_TASK_NEGATIVE_TEST")
        if multi_page_test and not paging_probe:
            raise ValueError("multi-page test requires paging probe")
        if multi_page_fault_test and not (multi_page_test and exception_idt and test_exit):
            raise ValueError("multi-page fault test requires mapping, IDT and test-exit")
        if multi_page_fault_test and paging_recover_test:
            raise ValueError("multi-page revocation and recovery tests are exclusive")
        if multi_page_test:
            define.append("-DHTMLK_M3_MULTI_PAGE_TEST")
        if multi_page_fault_test:
            define.append("-DHTMLK_M3_MULTI_PAGE_FAULT_TEST")
        if tss_ist and not exception_idt:
            raise ValueError("TSS/IST needs an installed exception IDT")
        if double_fault_test and not (tss_ist and exception_idt and test_exit):
            raise ValueError("real #DF injection requires TSS/IST, IDT and test-exit")
        if double_fault_test and fault_test is not None:
            raise ValueError("double-fault and other CPU fault injections are exclusive")
        if tss_ist:
            define.append("-DHTMLK_M3_IST_STACK")
        if double_fault_test:
            define.append("-DHTMLK_M3_DOUBLE_FAULT_TEST")
        if fault_test is not None and not exception_idt:
            raise ValueError("CPU fault injection requires the opt-in exception IDT")
        if paging_fault_test and not (paging_probe and exception_idt):
            raise ValueError("paging fault injection needs paging probe and exception IDT")
        if paging_recover_test and not (paging_probe and exception_idt):
            raise ValueError("paging recovery needs paging probe and exception IDT")
        if paging_fault_test and paging_recover_test:
            raise ValueError("paging fail-stop and recovery test modes are mutually exclusive")
        if owned_frame_test and not paging_probe:
            raise ValueError("owned frame test needs paging probe")
        if paging_recover_test:
            define.append("-DHTMLK_M3_PAGING_RECOVER_TEST")
        if owned_frame_test:
            define.append("-DHTMLK_M3_OWNED_FRAME_TEST")
        if paging_probe:
            define.append("-DHTMLK_M3_PAGING_PROBE")
        if paging_fault_test:
            define.append("-DHTMLK_M3_PAGING_UNMAP_FAULT_TEST")
        if exception_idt:
            define.append("-DHTMLK_M3_EXCEPTION_IDT")
        faults = {"ud": "UD", "page": "PF", "divide": "DE", "general": "GP"}
        if fault_test is not None:
            if fault_test not in faults:
                raise ValueError(f"unsupported CPU fault test {fault_test!r}")
            define.append("-DHTMLK_M3_FAULT_" + faults[fault_test])
        if memory_probe_badmap and not memory_probe:
            raise ValueError("bad-map injection requires an explicit M3 memory probe")
        if heap_probe:
            define.append("-DHTMLK_M3_HEAP_PROBE")
        if heap_vm_probe:
            define.append("-DHTMLK_M3_HEAP_VM_PROBE")
        if heap_vm_revoke_fault:
            define.append("-DHTMLK_M3_HEAP_VM_REVOKE_FAULT")
        if heap_vm_nx_fault:
            define.append("-DHTMLK_M3_HEAP_VM_NX_FAULT")
        if heap_vm_guard_fault:
            define.append("-DHTMLK_M3_HEAP_VM_GUARD_FAULT")
        if video_test and not video_console:
            raise ValueError("framebuffer pixel oracle requires --video-console")
        if video_console:
            define.append("-DHTMLK_FB_CONSOLE")
        if video_test:
            define.append("-DHTMLK_FB_TEST")
        if memory_probe:
            define.append("-DHTMLK_M3_MEMORY_PROBE")
        if memory_probe_badmap:
            define.append("-DHTMLK_M3_BAD_MAP_TEST")
        if not kernel_native:
            run("gcc", *flags, *define, "-c", generated, "-o", generated_obj)
        run("gcc", *flags, *define, "-I", header.parent, "-c",
            ROOT / "boot/kernel_entry.c", "-o", entry_obj)
        extra_objects: list[Path] = []
        if memory_probe or video_console or exception_idt or paging_probe or tss_ist or task_probe or preempt_probe or user_probe or isolation_probe or user_preempt or romfs_probe or romfs_console or user_loader or interactive_run or heap_probe or heap_vm_probe:
            sources = (["page_pool"] if (memory_probe or paging_probe or user_probe or isolation_probe or user_preempt or user_loader or interactive_run or heap_probe or heap_vm_probe) else [])
            if heap_probe:
                sources.extend(("frame_owner", "kernel_vm", "kernel_heap",
                                "kernel_handle_pool", "kernel_job_queue", "kernel_heap_selftest", "kernel_heap_probe"))
            if heap_vm_probe:
                sources.extend(("frame_owner", "kernel_vm", "kernel_heap",
                                "kernel_handle_pool", "kernel_job_queue", "kernel_heap_selftest", "kernel_vm_probe"))
            if memory_probe:
                sources.append("memory_probe")
            if romfs_probe:
                sources.extend(("romfs", "romfs_probe"))
            if romfs_console or interactive_run:
                sources.extend(("romfs", "serial_command", "serial_console"))
            if user_loader or interactive_run:
                sources.extend(("user_image", "frame_owner", "user_pages", "user_space", "user_probe"))
            if user_loader:
                sources.append("romfs")
            if user_app_html is not None or user_app_html_proof is not None:
                sources.append("user_text_policy")
            if user_fault_recover:
                sources.extend(("user_fault_policy", "user_syscall_policy"))
            if user_timeout:
                sources.extend(("user_timeout_frame", "user_timeout"))
            if task_probe or heap_probe or heap_vm_probe:
                sources.extend(("task_model", "task_runtime"))
            if timer_probe:
                sources.append("timer_irq")
            if preempt_probe:
                sources.append("preempt_x2apic")
            if paging_probe:
                sources.extend(("frame_owner", "paging_tables", "paging_probe"))
            if user_probe:
                sources.extend(("frame_owner", "user_pages", "user_space", "user_probe"))
            if user_preempt:
                sources.extend(("frame_owner", "user_pages", "user_space"))
                if dual_hkex:
                    sources.extend(("romfs", "user_image", "user_dual"))
                    if dual_fxstate:
                        sources.append("user_fxstate")
                    if dual_console:
                        sources.extend(("serial_command","serial_console"))
                else:
                    sources.extend(("user_preempt_frame", "user_preempt"))
            if isolation_probe:
                sources.extend(("frame_owner", "user_pages",
                                "isolation_policy", "user_isolation"))
            if exception_idt:
                sources.append("exception_idt")
            if tss_ist:
                sources.append("tss_ist")
            if video_console:
                sources.append("console_fb")
            for source_name in sources:
                obj = build_dir / (source_name + ".o")
                run("gcc", *flags, *define, "-I", header.parent, "-I", ROOT / "boot",
                    "-c", ROOT / "boot" / (source_name + ".c"), "-o", obj)
                extra_objects.append(obj)
            if romfs_probe or romfs_console or user_loader or interactive_run or dual_hkex:
                generated_romfs = build_dir / "romfs_generated.c"
                selected_root = (romfs_root or ROOT / "examples/romfs").resolve()
                if user_loader or interactive_run:
                    # Preserve the existing ROMFS source directory unchanged.
                    # Keep symlinks as symlinks so gen_romfs rejects them.
                    selected_root = build_dir / "romfs_with_app"
                    shutil.copytree((romfs_root or ROOT / "examples/romfs").resolve(),
                                    selected_root, symlinks=True)
                    app_dir = selected_root / "apps"
                    if app_dir.exists() or app_dir.is_symlink():
                        raise ValueError("M5-C1 ROMFS apps/ is reserved for the image builder")
                    app_dir.mkdir()
                    app_file = app_dir / "hello.hke"
                    if user_app_image is not None:
                        chosen = user_app_image.resolve()
                        if not chosen.is_file() or chosen.stat().st_size > 4096:
                            raise ValueError("M5-C1 prebuilt image must be <=4096 bytes")
                        if proved_image is not None:
                            image = proved_image
                        else:
                            with chosen.open("rb") as handle:
                                image = handle.read(4097)
                        if len(image) > 4096:
                            raise ValueError("M5-C1 prebuilt image too large")
                        app_file.write_bytes(image)
                    elif user_app_html is not None:
                        run(sys.executable, ROOT / "scripts/build_html_user_image.py",
                            "--source", user_app_html.resolve(),
                            "--out", app_file)
                    else:
                        run(sys.executable, ROOT / "scripts/build_user_image.py",
                            "--source", (user_app_source or ROOT / "examples/user-programs/hello.S").resolve(),
                            "--out", app_file)
                    if user_timeout:
                        run(sys.executable, ROOT / "scripts/build_user_image.py",
                            "--source", ROOT / "examples/user-programs/spin.S",
                            "--out", app_dir / "spin.hke")
                    if user_fault_recover:
                        for dest, source in (
                            ("fault-io.hke", "privileged-io.S"),
                            ("fault-pf.hke", "fault-pf.S"),
                            ("fault-ro.hke", "fault-ro.S"),
                            ("fault-ud.hke", "fault-ud.S"),
                            ("fault-de.hke", "fault-de.S"),
                            ("fault-db.hke", "fault-db.S"),
                            ("fault-bp.hke", "fault-bp.S"),
                        ):
                            run(sys.executable, ROOT / "scripts/build_user_image.py",
                                "--source", ROOT / "examples/user-programs" / source,
                                "--out", app_dir / dest)
                run(sys.executable, ROOT / "scripts/gen_romfs.py",
                    "--root", selected_root, "--out", generated_romfs)
                generated_romfs_obj = build_dir / "romfs_generated.o"
                run("gcc", *flags, *define, "-I", ROOT / "boot", "-c",
                    generated_romfs, "-o", generated_romfs_obj)
                extra_objects.append(generated_romfs_obj)
            if task_probe or heap_probe or heap_vm_probe:
                obj = build_dir / "task_switch.o"
                run("gcc", "-c", "-m64", "-fno-pie", "-fno-pic",
                    ROOT / "boot/task_switch.S", "-o", obj)
                extra_objects.append(obj)
            if preempt_probe:
                obj = build_dir / "preempt_switch.o"
                run("gcc", "-c", "-m64", "-fno-pie", "-fno-pic",
                    ROOT / "boot/preempt_switch.S", "-o", obj)
                extra_objects.append(obj)
            if user_probe or isolation_probe or user_loader or interactive_run:
                obj = build_dir / "user_entry.o"
                run("gcc", "-c", "-m64", "-fno-pie", "-fno-pic",
                    *define, ROOT / "boot/user_entry.S", "-o", obj)
                extra_objects.append(obj)
            if user_timeout:
                # One-vCPU M5-E2 reuses the proven M4-D 15-GPR IRQ/IRET ABI.
                obj = build_dir / "m5_timeout_irq.o"
                run("gcc", "-c", "-m64", "-fno-pie", "-fno-pic",
                    *define, ROOT / "boot/user_preempt_switch.S", "-o", obj)
                extra_objects.append(obj)
            if user_preempt:
                for name in (("user_preempt_switch",) if dual_hkex else ("user_preempt_switch", "user_preempt_payload")):
                    obj = build_dir / (name + ".o")
                    run("gcc", "-c", "-m64", "-fno-pie", "-fno-pic",
                        *define, ROOT / "boot" / (name + ".S"), "-o", obj)
                    extra_objects.append(obj)
            if isolation_probe:
                obj = build_dir / "user_isolation_payload.o"
                run("gcc", "-c", "-m64", "-fno-pie", "-fno-pic",
                    *define, ROOT / "boot/user_isolation_payload.S", "-o", obj)
                extra_objects.append(obj)
        run("gcc", "-nostdlib", "-no-pie", "-Wl,--build-id=none",
            "-Wl,-z,max-page-size=0x1000", "-Wl,-T," + str(ROOT / "boot/linker.ld"),
            "-o", kernel, entry_obj, generated_obj, *extra_objects)
        run("readelf", "-h", kernel)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(kernel, out.with_suffix(".elf"))
        boot = iso_root / "boot"
        limine = boot / "limine"
        limine.mkdir(parents=True)
        (iso_root / "EFI/BOOT").mkdir(parents=True)
        shutil.copy2(kernel, boot / "kernel")
        shutil.copy2(ROOT / "boot/limine.conf", limine / "limine.conf")
        for name in ("limine-bios.sys", "limine-bios-cd.bin", "limine-uefi-cd.bin"):
            shutil.copy2(dist / name, limine / name)
        shutil.copy2(dist / "BOOTX64.EFI", iso_root / "EFI/BOOT/BOOTX64.EFI")
        out.parent.mkdir(parents=True, exist_ok=True)
        run("xorriso", "-as", "mkisofs", "-R", "-r", "-J",
            "-b", "boot/limine/limine-bios-cd.bin", "-no-emul-boot",
            "-boot-load-size", "4", "-boot-info-table",
            "--efi-boot", "boot/limine/limine-uefi-cd.bin",
            "-efi-boot-part", "--efi-boot-image", "--protective-msdos-label",
            "-o", out.resolve(), iso_root)
        run(dist / "limine", "bios-install", out.resolve())
    print(f"ISO: {out} SHA256={hashlib.sha256(out.read_bytes()).hexdigest()}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "examples/kernel.html")
    parser.add_argument("--out", type=Path, default=ROOT / "build/html-kernel.iso")
    parser.add_argument("--kernel-native", action="store_true",
                        help="N4: emit the kernel program as a native relocatable "
                             "ELF64 object (compiler/native_x86.py --target kernel) "
                             "instead of generated C + GCC")
    parser.add_argument("--cache-dir", type=Path, default=Path(os.getenv(
        "HTMLK_CACHE_DIR", str(ROOT / "build/.cache"))))
    parser.add_argument("--work-dir", type=Path, default=Path(os.getenv(
        "HTMLK_WORK_DIR", str(ROOT / "build"))))
    parser.add_argument("--test-exit", action="store_true",
                        help="Enable QEMU debug-exit port for deterministic CI assertion")
    parser.add_argument("--memory-probe", action="store_true",
                        help="Opt-in M3 Limine map + 16-page HHDM allocator test")
    parser.add_argument("--memory-probe-badmap", action="store_true",
                        help="M3 negative test only; corrupt a local map copy")
    parser.add_argument("--heap-probe", action="store_true",
                        help="Opt-in M3 bounded kernel heap over owned 4KiB HHDM frames")
    parser.add_argument("--heap-vm-probe", action="store_true",
                        help="Opt-in M3 bounded kernel heap over an owned-frame kernel virtual window")
    parser.add_argument("--heap-vm-revoke-fault", action="store_true",
                        help="Real #PF on a revoked kernel-window page; needs --heap-vm-probe and --exception-idt")
    parser.add_argument("--heap-vm-nx-fault", action="store_true",
                        help="Real #PF when executing a live NX heap page; needs --heap-vm-probe and --exception-idt")
    parser.add_argument("--heap-vm-guard-fault", action="store_true",
                        help="Real #PF from a task writing to its stack guard; requires --heap-vm-probe and --exception-idt")
    parser.add_argument("--video-console", action="store_true",
                        help="Opt-in M3 native Limine RGB framebuffer text output")
    parser.add_argument("--video-test", action="store_true",
                        help="QEMU-only framebuffer on-device pixel verification")
    parser.add_argument("--exception-idt", action="store_true",
                        help="Opt-in M3 32-vector x86-64 fail-stop exception handling")
    parser.add_argument("--fault-test", choices=("ud", "page", "divide", "general"),
                        help="Test-only genuine CPU fault; requires --exception-idt")
    parser.add_argument("--paging-probe", action="store_true",
                        help="Opt-in M3 private 4KiB CR3 mapping, alias and unmap probe")
    parser.add_argument("--paging-fault-test", action="store_true",
                        help="Real post-unmap #PF; needs --paging-probe and --exception-idt")
    parser.add_argument("--paging-recover-test", action="store_true",
                        help="One-shot lazy #PF recovery; requires paging probe and IDT")
    parser.add_argument("--owned-frame-test", action="store_true",
                        help="QEMU negative frame ownership/reclaim/exhaustion oracle")
    parser.add_argument("--tss-ist", action="store_true",
                        help="Opt-in x86-64 GDT/TSS IST1 #DF and IST2 #PF stacks; needs IDT")
    parser.add_argument("--double-fault-test", action="store_true",
                        help="Test-only corrupted IST2 -> real #DF; requires IDT/TSS/test-exit")
    parser.add_argument("--multi-page-test", action="store_true",
                        help="Opt-in M3 three extra private 4KiB aliases and reclaimed frames")
    parser.add_argument("--multi-page-fault-test", action="store_true",
                        help="Real #PF after reclaiming additional page; needs IDT and test-exit")
    parser.add_argument("--task-probe", action="store_true",
                        help="Opt-in M4-A real ring-0 cooperative task contexts")
    parser.add_argument("--task-negative-test", action="store_true",
                        help="Reject unsafe task states in native QEMU; needs task probe")
    parser.add_argument("--timer-probe", action="store_true",
                        help="Opt-in real QEMU PIT/PIC IRQ0 task progress, needs IDT and tasks")
    parser.add_argument("--timer-mask-test", action="store_true",
                        help="Intentionally mask IRQ0 for bounded QEMU timeout negative oracle")
    parser.add_argument("--preempt-probe", action="store_true",
                        help="Opt-in M4-B2 actual x2APIC IRQ driven ring-0 preemption")
    parser.add_argument("--preempt-timer-mask", action="store_true",
                        help="M4-B2 QEMU negative: mask x2APIC timer interrupt")
    parser.add_argument("--preempt-bad-frame", action="store_true",
                        help="M4-B2 QEMU negative: reject intentionally misaligned task context")
    parser.add_argument("--user-probe", action="store_true",
                        help="Opt-in M4-C1 real ring3 int80 proof (IDT + TSS required)")
    parser.add_argument("--user-bad-syscall", action="store_true",
                        help="QEMU negative: unrecognized CPL3 syscall")
    parser.add_argument("--user-privileged-io", action="store_true",
                        help="QEMU negative: CPL3 attempts forbidden port I/O")
    parser.add_argument("--user-read-kernel", action="store_true",
                        help="M4 negative: ring3 read of supervisor kernel #PF")
    parser.add_argument("--user-write-code", action="store_true",
                        help="M4 negative: ring3 write to read-only user code #PF")
    parser.add_argument("--user-isolation-probe", action="store_true",
                        help="M4-C2: separate CPL3 task CR3s and survive actual #PF")
    parser.add_argument("--user-isolation-gp", action="store_true",
                        help="M4-C2: survive real ring3 privileged port #GP")
    parser.add_argument("--user-isolation-ro", action="store_true",
                        help="M4-C2: survive real ring3 RO-code write #PF")
    parser.add_argument("--user-isolation-forged", action="store_true",
                        help="M4-C2: reject forged CPL0 fault context before execution")
    parser.add_argument("--user-isolation-survivor-fault", action="store_true",
                        help="M4-C2: survivor faults must not be incorrectly recovered")
    parser.add_argument("--user-preempt-probe", action="store_true",
                        help="M4-D1 actual x2APIC preempted CPL3 tasks, independent CR3/TSS.RSP0")
    parser.add_argument("--user-preempt-mask", action="store_true",
                        help="M4-D1 negative: masked timer cannot preempt CPL3 busy loop")
    parser.add_argument("--user-preempt-bad-frame", action="store_true",
                        help="M4-D1 negative: forged next user CS is rejected")
    parser.add_argument("--user-preempt-fault", action="store_true",
                        help="M4-D2: real CPL3 #PF after preemption, surviving ring3 B")
    parser.add_argument("--user-preempt-survivor-fault", action="store_true",
                        help="M4-D2 negative: unexpected B #GP is fail-stop")
    parser.add_argument("--user-preempt-fault-gp", action="store_true",
                        help="M4-D2: actual A #GP error0 instead of supervisor read #PF5")
    parser.add_argument("--user-preempt-fault-ro", action="store_true",
                        help="M4-D2: actual A read-only code write #PF7")
    parser.add_argument("--user-preempt-corrupt-gpr", action="store_true",
                        help="M4-D hardening: corrupted A R15 must cause actual CPU #UD")
    parser.add_argument("--user-preempt-bad-cr3", action="store_true",
                        help="M4-D hardening: wrong active CR3 owner rejected in APIC IRQ")
    parser.add_argument("--user-preempt-revoke-b", action="store_true",
                        help="M4-D hardening: revoked B code causes #PF after CR3 reload")
    parser.add_argument("--user-loader-probe", action="store_true",
                        help="M5-C1 load a standalone bounded ROMFS HKEX binary into actual CPL3")
    parser.add_argument("--user-app-source", type=Path,
                        help="M5-C1 relocation-free x86-64 assembly for external Ring3 program")
    parser.add_argument("--user-app-html", type=Path,
                        help="M5-F1 compile shared typed HTML-like language into a separate Ring3 HKEX app")
    parser.add_argument("--user-untimed-bounded", action="store_true",
                        help="build the --user-app-html program WITHOUT the x2APIC "
                             "CPU-time limit; only a statically bounded program is "
                             "accepted (64-iteration loops, 20000 steps, 8 reports, "
                             "as in the browser guest), and the kernel keeps its "
                             "8-report cap")
    parser.add_argument("--user-app-image", type=Path,
                        help="M5-C1 prebuilt HKEX file (guest validates integrity/format)")
    parser.add_argument("--user-app-html-proof", type=Path,
                        help="Opt-in HTML ABI only when this source recompiles byte-exactly to --user-app-image")
    parser.add_argument('--user-app-tcc-proof', action='store_true',
                        help='EXPERIMENTAL: rebuild HTML with strict TinyCC backend for byte-exact HTML ABI proof')
    parser.add_argument('--user-app-native-proof', action='store_true',
                        help='N3: accept the HTML ABI only when compiler/native_x86.py '
                             '--target user regenerates this exact HKEX image')
    parser.add_argument('--user-app-tcc-path', default='tcc',
                        help='Trusted host TinyCC x86-64 executable (only for --user-app-tcc-proof)')
    parser.add_argument('--user-app-js-proof', action='store_true',
                        help='EXPERIMENTAL: rebuild HTML with the browser x86-64 code generator for byte-exact HTML ABI proof')
    parser.add_argument('--user-app-js-node', default=None,
                        help='Node.js executable used by --user-app-js-proof (default: $HTMLK_NODE then PATH)')
    parser.add_argument("--user-fault-recover", action="store_true",
                        help="M5-E1 guarded real CPL3 #PF/#GP/#UD recovery to UART prompt")
    parser.add_argument("--user-timeout", action="store_true",
                        help="M5-E2 actual x2APIC IRQ finite Ring3 execution budget")
    parser.add_argument("--user-timeout-mask", action="store_true",
                        help="M5-E2 negative: masked real timer leaves nonyielding Ring3 spinning")
    parser.add_argument("--romfs-run-console", action="store_true",
                        help="M5-D1 interactive COM1 run /apps/hello.hke in actual CPL3")
    parser.add_argument("--romfs-probe", action="store_true",
                        help="M5-A opt-in bounded read-only files in native ELF")
    parser.add_argument("--romfs-console", action="store_true",
                        help="M5-B interactive QEMU COM1 help/ls/cat/exit")
    parser.add_argument("--romfs-negative", action="store_true",
                        help="M5-A rejection oracle, ROMFS + test-exit required")
    parser.add_argument("--dual-fxstate", action="store_true", help="Opt-in x87/SSE and FS/GS context; requires --dual-hkex")
    parser.add_argument("--dual-console", action="store_true", help="Interactive single/pair HKEX execution (requires --dual-hkex)")
    parser.add_argument("--dual-hkex", action="store_true", help="Opt-in two ROMFS HKEX scheduler; requires user-preempt/IDT/TSS/test-exit")
    parser.add_argument("--romfs-root", type=Path, default=ROOT / "examples/romfs",
                        help="Trusted ROMFS input (16 files, up to 4KiB each)")
    a = parser.parse_args()
    if sum(x is not None for x in (a.user_app_html, a.user_app_source,
                                    a.user_app_image)) > 1:
        parser.error("--user-app-html, --user-app-source and --user-app-image are exclusive")
    if a.user_app_html_proof is not None and (
            a.user_app_image is None or a.user_app_html is not None or
            a.user_app_source is not None):
        parser.error("--user-app-html-proof requires --user-app-image only")
    if a.user_app_tcc_proof and a.user_app_html_proof is None:
        parser.error('--user-app-tcc-proof requires --user-app-html-proof and --user-app-image')
    if a.user_app_tcc_proof and a.user_app_native_proof:
        parser.error('--user-app-tcc-proof and --user-app-native-proof are exclusive')
    if a.user_app_native_proof and a.user_app_html_proof is None:
        parser.error('--user-app-native-proof requires --user-app-html-proof and --user-app-image')
    if a.user_app_tcc_proof and not (a.romfs_run_console and a.user_fault_recover
                                     and a.user_timeout and a.exception_idt and a.tss_ist):
        parser.error('--user-app-tcc-proof requires guarded interactive x2APIC timeout mode')
    if a.user_app_native_proof and not (a.romfs_run_console and a.user_fault_recover
                                       and a.user_timeout and a.exception_idt and a.tss_ist):
        parser.error('--user-app-native-proof requires guarded interactive x2APIC timeout mode')
    if a.user_app_tcc_path != 'tcc' and not a.user_app_tcc_proof:
        parser.error('--user-app-tcc-path is only valid with --user-app-tcc-proof')
    if a.user_app_js_proof and a.user_app_html_proof is None:
        parser.error('--user-app-js-proof requires --user-app-html-proof and --user-app-image')
    if a.user_app_js_proof and a.user_app_tcc_proof:
        parser.error('--user-app-js-proof and --user-app-tcc-proof are exclusive')
    if a.user_app_js_proof and a.user_app_native_proof:
        parser.error('--user-app-js-proof and --user-app-native-proof are exclusive')
    if a.user_app_js_proof and not (a.romfs_run_console and a.user_fault_recover
                                    and a.user_timeout and a.exception_idt and a.tss_ist):
        parser.error('--user-app-js-proof requires guarded interactive x2APIC timeout mode')
    if a.user_app_js_node is not None and not a.user_app_js_proof:
        parser.error('--user-app-js-node is only valid with --user-app-js-proof')
    if a.user_app_html is not None and not (a.user_loader_probe or a.romfs_run_console):
        parser.error("--user-app-html requires --romfs-run-console")
    if a.user_untimed_bounded and (a.user_app_html is None or a.user_timeout
                                   or a.user_app_html_proof is not None):
        parser.error(HTML_RING3_UNTIMED_USAGE)
    if a.user_app_html is not None or a.user_app_html_proof is not None:
        # Owner decision 2026-12-31: an HTML-compiled Ring3 run is bounded by
        # the real x2APIC CPU-time limit instead of static loop/step/report
        # caps, so the guarded timeout mode is on by default. The only way
        # out is --user-untimed-bounded, which re-imposes the static caps.
        if not a.romfs_run_console:
            parser.error(HTML_RING3_TIMEOUT_REQUIRED)
        if not a.user_untimed_bounded:
            a.user_fault_recover = a.user_timeout = True
    if a.user_timeout and not (a.user_fault_recover and a.romfs_run_console and
                               a.exception_idt and a.tss_ist):
        parser.error("M5-E2 needs --user-fault-recover plus interactive IDT/TSS")
    if a.user_timeout_mask and not (a.user_timeout and a.test_exit):
        parser.error("M5-E2 timer masking requires --user-timeout --test-exit")
    if a.user_fault_recover and not (a.romfs_run_console and
                                      a.exception_idt and a.tss_ist):
        parser.error("M5-E1 needs --romfs-run-console --exception-idt --tss-ist")
    if a.romfs_run_console:
        if not (a.exception_idt and a.tss_ist) or any((
            a.user_loader_probe, a.user_probe, a.user_isolation_probe,
            a.user_preempt_probe, a.romfs_console, a.romfs_probe,
            a.memory_probe, a.video_console, a.paging_probe,
            a.task_probe, a.timer_probe, a.preempt_probe,
            a.fault_test is not None, a.double_fault_test,
            a.romfs_negative, a.user_preempt_fault_gp,
            a.user_preempt_fault_ro)):
            parser.error("--romfs-run-console requires IDT+TSS alone")
    if a.user_loader_probe:
        if not (a.exception_idt and a.tss_ist) or any((
            a.memory_probe, a.video_console, a.paging_probe,
            a.task_probe, a.timer_probe, a.preempt_probe,
            a.user_probe, a.user_isolation_probe, a.user_preempt_probe,
            a.romfs_probe, a.romfs_console, a.fault_test is not None,
            a.double_fault_test, a.romfs_negative,
            a.user_preempt_fault_gp, a.user_preempt_fault_ro)):
            parser.error("M5-C1 loader requires IDT+TSS only, no other probes")
        if a.user_app_source and a.user_app_image:
            parser.error("M5-C1 source and image options are exclusive")
    elif (a.user_app_source or a.user_app_image) and not a.romfs_run_console:
        parser.error("M5-C1 app options require --user-loader-probe or --romfs-run-console")
    if a.romfs_console and a.romfs_probe:
        parser.error("--romfs-console and --romfs-probe are exclusive")
    if a.romfs_negative and not (a.romfs_probe and a.test_exit):
        parser.error("--romfs-negative requires --romfs-probe --test-exit")
    if (a.romfs_probe or a.romfs_console) and any((a.memory_probe, a.video_console,
                              a.exception_idt, a.paging_probe, a.tss_ist,
                              a.task_probe, a.timer_probe, a.preempt_probe,
                              a.user_probe, a.user_isolation_probe,
                              a.user_preempt_probe)):
        parser.error("M5-A ROMFS must run alone (separate M4 proof)")
    if (a.user_preempt_fault or a.user_preempt_survivor_fault) and not (
        a.user_preempt_probe and a.test_exit):
        parser.error("M4 D2 faults need --user-preempt-probe --test-exit")
    if a.user_preempt_survivor_fault and not a.user_preempt_fault:
        parser.error("M4 D2 B fault requires A fault")
    if (a.user_preempt_fault_gp or a.user_preempt_fault_ro) and not (
            a.user_preempt_fault and a.test_exit):
        parser.error("M4 D2 alternate A fault requires D2 + test-exit")
    if (a.user_preempt_fault_gp and a.user_preempt_fault_ro) or (
            a.user_preempt_survivor_fault and
            (a.user_preempt_fault_gp or a.user_preempt_fault_ro)):
        parser.error("M4 D2 alternate fault probes are exclusive")
    if a.user_preempt_fault and any((a.user_preempt_mask, a.user_preempt_bad_frame,
                                     a.user_preempt_corrupt_gpr, a.user_preempt_bad_cr3,
                                     a.user_preempt_revoke_b)):
        parser.error("M4 D2 faults cannot combine D1 negative controls")
    if a.user_preempt_probe and (
        not a.exception_idt or not a.tss_ist or a.user_probe or
        a.user_isolation_probe or a.preempt_probe or a.task_probe or
        a.timer_probe or a.memory_probe or a.paging_probe or
        a.video_console or a.fault_test is not None or a.double_fault_test):
        parser.error("--user-preempt-probe needs only --exception-idt --tss-ist")
    d1_negatives=(a.user_preempt_mask, a.user_preempt_bad_frame,
                  a.user_preempt_corrupt_gpr, a.user_preempt_bad_cr3,
                  a.user_preempt_revoke_b)
    if any(d1_negatives) and not (a.user_preempt_probe and a.test_exit):
        parser.error("M4 D1 negative requires --user-preempt-probe --test-exit")
    if sum(bool(x) for x in d1_negatives)>1:
        parser.error("M4 D1 negatives are mutually exclusive")
    if a.user_isolation_probe and (
        not a.exception_idt or not a.tss_ist or a.user_probe or
        a.memory_probe or a.paging_probe or a.video_console or
        a.task_probe or a.timer_probe or a.preempt_probe or
        a.fault_test is not None or a.double_fault_test):
        parser.error("--user-isolation-probe needs only --exception-idt --tss-ist")
    iso_negatives = (a.user_isolation_gp, a.user_isolation_ro,
                     a.user_isolation_forged, a.user_isolation_survivor_fault)
    if any(iso_negatives) and not (a.user_isolation_probe and a.test_exit):
        parser.error("M4 isolation negatives need --user-isolation-probe --test-exit")
    if sum(bool(x) for x in iso_negatives) > 1:
        parser.error("M4 isolation negatives cannot be combined")
    if a.user_probe and (not a.exception_idt or not a.tss_ist or
                         a.memory_probe or a.paging_probe or a.video_console or
                         a.task_probe or a.timer_probe or a.preempt_probe or
                         a.fault_test is not None or a.double_fault_test):
        parser.error("--user-probe needs --exception-idt --tss-ist only")
    user_negatives = (a.user_bad_syscall, a.user_privileged_io,
                      a.user_read_kernel, a.user_write_code)
    if any(user_negatives) and not (a.user_probe and a.test_exit):
        parser.error("M4 user negative probes require --user-probe --test-exit")
    if sum(bool(x) for x in user_negatives) > 1:
        parser.error("M4 user negative probes cannot be combined")
    if a.preempt_probe and (not a.exception_idt or a.task_probe or a.timer_probe or
                            a.paging_probe or a.memory_probe or a.video_console or
                            a.tss_ist or a.fault_test is not None):
        parser.error("--preempt-probe needs --exception-idt alone (no other probes)")
    if a.preempt_bad_frame and not (a.preempt_probe and a.test_exit):
        parser.error("--preempt-bad-frame needs --preempt-probe --test-exit")
    if a.preempt_timer_mask and not (a.preempt_probe and a.test_exit):
        parser.error("--preempt-timer-mask needs --preempt-probe --test-exit")
    if a.timer_probe and not (a.exception_idt and a.task_probe):
        parser.error("--timer-probe requires --exception-idt and --task-probe")
    if a.timer_mask_test and not (a.timer_probe and a.test_exit):
        parser.error("--timer-mask-test requires --timer-probe and --test-exit")
    if a.task_negative_test and not a.task_probe:
        parser.error("--task-negative-test requires --task-probe")
    if a.multi_page_test and not a.paging_probe:
        parser.error("--multi-page-test requires --paging-probe")
    if a.multi_page_fault_test and not (a.multi_page_test and a.exception_idt and a.test_exit):
        parser.error("--multi-page-fault-test requires --multi-page-test, --exception-idt and --test-exit")
    if a.multi_page_fault_test and a.paging_recover_test:
        parser.error("--multi-page-fault-test conflicts with --paging-recover-test")
    if a.tss_ist and not a.exception_idt:
        parser.error("--tss-ist requires --exception-idt")
    if a.double_fault_test and not (a.tss_ist and a.exception_idt and a.test_exit):
        parser.error("--double-fault-test requires --tss-ist, --exception-idt and --test-exit")
    if a.double_fault_test and a.fault_test is not None:
        parser.error("--double-fault-test conflicts with --fault-test")
    if a.paging_recover_test and not (a.paging_probe and a.exception_idt):
        parser.error("--paging-recover-test requires --paging-probe and --exception-idt")
    if a.paging_fault_test and a.paging_recover_test:
        parser.error("--paging-fault-test and --paging-recover-test are mutually exclusive")
    if a.owned_frame_test and not a.paging_probe:
        parser.error("--owned-frame-test requires --paging-probe")
    if a.paging_fault_test and not (a.paging_probe and a.exception_idt):
        parser.error("--paging-fault-test requires --paging-probe and --exception-idt")
    if a.fault_test is not None and not a.exception_idt:
        parser.error("--fault-test requires --exception-idt")
    if a.video_test and not a.video_console:
        parser.error("--video-test requires --video-console")
    if a.kernel_native and (a.video_console or a.video_test):
        parser.error("--kernel-native emits the serial/debugcon channel only; the "
                     "mapped RGB framebuffer console is not implemented (N4 limit)")
    if a.memory_probe_badmap and not a.memory_probe:
        parser.error("--memory-probe-badmap requires --memory-probe")
    if a.heap_probe and any((
            a.memory_probe, a.memory_probe_badmap, a.video_console,
            a.video_test, a.exception_idt, a.fault_test is not None,
            a.paging_probe, a.paging_fault_test, a.paging_recover_test,
            a.owned_frame_test, a.tss_ist, a.double_fault_test,
            a.multi_page_test, a.multi_page_fault_test, a.task_probe,
            a.task_negative_test, a.timer_probe, a.timer_mask_test,
            a.preempt_probe, a.preempt_timer_mask, a.preempt_bad_frame,
            a.user_probe, a.user_bad_syscall, a.user_privileged_io,
            a.user_read_kernel, a.user_write_code, a.user_isolation_probe,
            a.user_isolation_gp, a.user_isolation_ro,
            a.user_isolation_forged, a.user_isolation_survivor_fault,
            a.user_preempt_probe, a.user_preempt_mask,
            a.user_preempt_bad_frame, a.user_preempt_fault,
            a.user_preempt_survivor_fault, a.user_preempt_fault_gp,
            a.user_preempt_fault_ro, a.user_preempt_corrupt_gpr,
            a.user_preempt_bad_cr3, a.user_preempt_revoke_b, a.romfs_probe,
            a.romfs_negative, a.romfs_console, a.user_loader_probe,
            a.romfs_run_console, a.user_fault_recover, a.user_timeout,
            a.user_timeout_mask)):
        parser.error("--heap-probe runs alone (memory, paging, IDT/TSS, ROMFS and "
                     "Ring3 proofs are separate images)")
    if sum((a.heap_vm_revoke_fault, a.heap_vm_nx_fault, a.heap_vm_guard_fault)) > 1:
        parser.error("kernel-window fault probes are mutually exclusive")
    if (a.heap_vm_revoke_fault or a.heap_vm_nx_fault or a.heap_vm_guard_fault) and not a.heap_vm_probe:
        parser.error("kernel-window fault probes require --heap-vm-probe")
    if (a.heap_vm_revoke_fault or a.heap_vm_nx_fault or a.heap_vm_guard_fault) and not a.exception_idt:
        parser.error("a kernel-window fault image requires --heap-vm-probe and --exception-idt")
    if a.heap_vm_probe and (a.heap_probe or any((
            a.memory_probe, a.memory_probe_badmap, a.video_console,
            a.video_test, a.fault_test is not None, a.paging_probe,
            a.paging_fault_test, a.paging_recover_test, a.owned_frame_test,
            (a.tss_ist and not a.heap_vm_guard_fault), a.double_fault_test,
            a.multi_page_test, a.multi_page_fault_test, a.task_probe, a.task_negative_test,
            a.timer_probe, a.timer_mask_test, a.preempt_probe,
            a.preempt_timer_mask, a.preempt_bad_frame, a.user_probe,
            a.user_bad_syscall, a.user_privileged_io, a.user_read_kernel,
            a.user_write_code, a.user_isolation_probe, a.user_isolation_gp,
            a.user_isolation_ro, a.user_isolation_forged,
            a.user_isolation_survivor_fault, a.user_preempt_probe,
            a.user_preempt_mask, a.user_preempt_bad_frame,
            a.user_preempt_fault, a.user_preempt_survivor_fault,
            a.user_preempt_fault_gp, a.user_preempt_fault_ro,
            a.user_preempt_corrupt_gpr, a.user_preempt_bad_cr3,
            a.user_preempt_revoke_b, a.romfs_probe, a.romfs_negative,
            a.romfs_console, a.user_loader_probe, a.romfs_run_console,
            a.user_fault_recover, a.user_timeout, a.user_timeout_mask))):
        parser.error("--heap-vm-probe runs alone apart from an optional "
                     "--exception-idt (other proof images are separate)")
    build(a.source, a.out, a.cache_dir, a.work_dir, a.test_exit,
          a.memory_probe, a.memory_probe_badmap,
          a.video_console, a.video_test, a.exception_idt, a.fault_test,
          a.paging_probe, a.paging_fault_test,
          a.paging_recover_test, a.owned_frame_test,
          a.tss_ist, a.double_fault_test,
          a.multi_page_test, a.multi_page_fault_test,
          a.task_probe, a.task_negative_test,
          a.timer_probe, a.timer_mask_test,
          a.preempt_probe, a.preempt_timer_mask, a.preempt_bad_frame,
          a.user_probe, a.user_bad_syscall, a.user_privileged_io,
          a.user_read_kernel, a.user_write_code,
          a.user_isolation_probe, a.user_isolation_gp,
          a.user_isolation_ro, a.user_isolation_forged,
          a.user_isolation_survivor_fault,
          a.user_preempt_probe, a.user_preempt_mask, a.user_preempt_bad_frame,
          a.user_preempt_fault, a.user_preempt_survivor_fault,
          a.user_preempt_fault_gp, a.user_preempt_fault_ro,
          a.user_preempt_corrupt_gpr, a.user_preempt_bad_cr3,
          a.user_preempt_revoke_b,
          a.romfs_probe, a.romfs_negative, a.romfs_root,
          a.romfs_console, a.user_loader_probe,
          a.user_app_source, a.user_app_image,
          a.romfs_run_console, a.user_fault_recover,
          a.user_timeout, a.user_timeout_mask,
          a.user_app_html, a.user_app_html_proof,
          a.user_app_tcc_proof, a.user_app_tcc_path,
          a.user_app_js_proof, a.user_app_js_node,
          a.user_app_native_proof, a.kernel_native, a.heap_probe,
          a.heap_vm_probe, a.heap_vm_revoke_fault, a.heap_vm_nx_fault,
          a.heap_vm_guard_fault, a.dual_hkex, a.dual_console, a.dual_fxstate,
          user_untimed_bounded=a.user_untimed_bounded)


if __name__ == "__main__":
    main()
