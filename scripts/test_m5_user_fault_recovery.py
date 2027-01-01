#!/usr/bin/env python3
"""M5-E1 real x86-64 CPU user fault -> frame reclaim -> live COM1 prompt."""
from __future__ import annotations
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from test_boot import ROOT, SUCCESS_EXIT
from test_m5_interactive_run import exercise, APP_TRACE, BASE, HTML

FAULTS=(
 (b"run /apps/fault-io.hke\r", b"M5_E_USER_GP_0\n"),
 (b"run /apps/fault-pf.hke\r", b"M5_E_USER_PF_5\n"),
 (b"run /apps/fault-ro.hke\r", b"M5_E_USER_PF_7\n"),
 (b"run /apps/fault-ud.hke\r", b"M5_E_USER_UD\n"),
 (b"run /apps/fault-de.hke\r", b"M5_E_USER_DE\n"),
 (b"run /apps/fault-db.hke\r", b"M5_E_USER_DB\n"),
 (b"run /apps/fault-bp.hke\r", b"M5_E_USER_BP\n"),
)

def build(source:Path,iso:Path,work:Path,cache:Path,*extra:str)->None:
    # These images prove fault recovery with the x2APIC timer off. HTML Ring3
    # apps get the timer by default, so ask for the bounded untimed opt-out.
    if '--user-app-html' in extra and '--user-untimed-bounded' not in extra:
        extra=(*extra,'--user-untimed-bounded')
    result=subprocess.run([
        sys.executable,str(ROOT/'scripts/build_boot.py'),
        '--source',str(source),'--out',str(iso),
        '--cache-dir',str(cache),'--work-dir',str(work),
        '--exception-idt','--tss-ist','--romfs-run-console',
        '--user-fault-recover','--test-exit',*extra],
        cwd=ROOT,capture_output=True,text=True,timeout=180)
    if result.returncode:
        raise AssertionError(f'M5-E1 build failed:\n{result.stdout}\n{result.stderr}')
    assert 'ROMFS_CONTENT_SHA256=' in result.stdout,result.stdout

def recover_gp_selector_ldt_index_zero(work: Path, cache: Path, source: Path) -> None:
    """F-1: CPL3 #GP(selector) word 0x0004 (LDT index 0, selector 0x4) retires
    only the active task instead of panicking the whole recovery shell.

    The builder's default fault-recover ROMFS is already at the 16-file cap
    with its seven programs plus the base files, hello.hke and spin.hke, so
    this case ships its own minimal ROMFS root rather than widening the list.
    """
    from build_user_image import build as build_user_image
    image_root = work / 'romfs-gp-sel4'
    shutil.copytree(ROOT / 'examples/romfs', image_root)
    build_user_image(ROOT / 'examples/user-programs/fault-gp-sel4.S',
                     image_root / 'gp-sel4.hke')
    iso = work / 'gp-sel4.iso'
    build(source, iso, work, cache, '--romfs-root', str(image_root))
    trace, uart = exercise(iso, [
        (b'run /gp-sel4.hke\r', b'M5_ERR_USER_FAULT'),
        (b'run /apps/hello.hke\r', APP_TRACE),
        (b'exit\r', b'M5_CONSOLE_EXIT\n' + HTML)], HTML)
    assert trace.count(b'M5_E_USER_GP_SEL\n') == 1, trace
    assert trace.count(b'M5_E_FAULT_FRAMES_RECLAIMED\n') == 1, trace
    assert trace.count(b'M5_ERR_USER_FAULT\n') == 1, trace
    assert trace.count(b'M5_RUN_DONE\n') == 1, trace
    assert b'M3_EXCEPTION' not in trace, trace
    assert uart.count(b'M5_ERR_USER_FAULT\n') == 1, uart
    assert uart.count(b'M5_C_USER_VALUE=2026\n') == 1, uart
    print('M5 F-1 REAL QEMU: CPL3 #GP(selector word 0x0004) -> M5_E_USER_GP_SEL -> RECLAIM -> HEALTHY RERUN PASS')


def recover_syscall_instruction_fault(work: Path, cache: Path, source: Path) -> None:
    """F-3: CPL3 SYSCALL with EFER.SCE forced clear raises #UD (vector 6),
    never an IDT-bypassing ring 0 entry, and retires only the active task.

    Uses its own minimal ROMFS root for the same 16-file cap reason as F-1.
    """
    from build_user_image import build as build_user_image
    image_root = work / 'romfs-efer-sce'
    shutil.copytree(ROOT / 'examples/romfs', image_root)
    build_user_image(ROOT / 'examples/user-programs/fault-syscall.S',
                     image_root / 'fault-syscall.hke')
    iso = work / 'efer-sce.iso'
    build(source, iso, work, cache, '--romfs-root', str(image_root))
    trace, uart = exercise(iso, [
        (b'run /fault-syscall.hke\r', b'M5_ERR_USER_FAULT'),
        (b'run /apps/hello.hke\r', APP_TRACE),
        (b'exit\r', b'M5_CONSOLE_EXIT\n' + HTML)], HTML)
    assert trace.count(b'M5_E_USER_UD\n') == 1, trace
    assert trace.count(b'M5_E_FAULT_FRAMES_RECLAIMED\n') == 1, trace
    assert trace.count(b'M5_ERR_USER_FAULT\n') == 1, trace
    assert trace.count(b'M5_RUN_DONE\n') == 1, trace
    assert b'M3_EXCEPTION' not in trace, trace
    assert uart.count(b'M5_ERR_USER_FAULT\n') == 1, uart
    assert uart.count(b'M5_C_USER_VALUE=2026\n') == 1, uart
    print('M5 F-3 REAL QEMU: CPL3 SYSCALL with EFER.SCE clear -> M5_E_USER_UD -> RECLAIM -> HEALTHY RERUN PASS')


def recover_df_set_fault(work: Path, cache: Path, source: Path) -> None:
    """M5 F-4: a CPL3 `std` sets RFLAGS.DF=1 and the CPU leaves DF set on
    exception entry (a GCC `interrupt` handler emits no CLD). #UD and #BP
    must retire only the task and the kernel must resume with DF=0, so the
    live shell and a healthy `/apps/hello.hke` rerun still work.

    Uses its own minimal ROMFS root for the same 16-file cap reason as F-1.
    """
    from build_user_image import build as build_user_image
    image_root = work / 'romfs-df-set'
    shutil.copytree(ROOT / 'examples/romfs', image_root)
    build_user_image(ROOT / 'examples/user-programs/fault-std.S',
                     image_root / 'fault-std.hke')
    asm = work / 'df-bp.S'
    asm.write_text('.section .text\n.global htmlk_user_program_start\n'
                   'htmlk_user_program_start:\nstd\nint3\n'
                   '.section .note.GNU-stack,"",@progbits\n')
    build_user_image(asm, image_root / 'df-bp.hke')
    iso = work / 'df-set.iso'
    build(source, iso, work, cache, '--romfs-root', str(image_root))
    trace, uart = exercise(iso, [
        (b'run /fault-std.hke\r', b'M5_ERR_USER_FAULT'),
        (b'run /df-bp.hke\r', b'M5_ERR_USER_FAULT'),
        (b'run /apps/hello.hke\r', APP_TRACE),
        (b'exit\r', b'M5_CONSOLE_EXIT\n' + HTML)], HTML)
    assert trace.count(b'M5_E_USER_UD\n') == 1, trace
    assert trace.count(b'M5_E_USER_BP\n') == 1, trace
    assert trace.count(b'M5_E_FAULT_FRAMES_RECLAIMED\n') == 2, trace
    assert trace.count(b'M5_ERR_USER_FAULT\n') == 2, trace
    assert trace.count(b'M5_RUN_DONE\n') == 1, trace
    assert b'M3_EXCEPTION' not in trace, trace
    assert uart.count(b'M5_ERR_USER_FAULT\n') == 2, uart
    assert uart.count(b'M5_C_USER_VALUE=2026\n') == 1, uart
    print('M5 F-4 REAL QEMU: CPL3 STD+UD2 and STD+INT3 -> #UD/#BP RECLAIM -> HEALTHY RERUN PASS')


NT_PREFIX = 'pushfq\norq $0x4000,(%rsp)\npopfq\n'
NT_FAULTS = (
    # name, CPL3 body after setting RFLAGS.NT, guest marker
    ('nt-gp', 'cli\n', b'M5_E_USER_GP_0\n'),
    ('nt-pf', 'movabsq $0x0000400000000000,%rax\nmovq $0x12,(%rax)\nud2\n',
     b'M5_E_USER_PF_7\n'),
    ('nt-bp', 'int3\nud2\n', b'M5_E_USER_BP\n'),
)


def recover_nt_flag_faults(work: Path, cache: Path, source: Path) -> None:
    """CPL3 POPFQ can set RFLAGS.NT (bit 14). A later #UD/#GP/#PF/#BP saves
    NT=1 in the CPU frame; it is still owned user state, so only the task is
    retired and the live shell runs a healthy program afterwards.

    Before the fix every retirement gate rejected NT and the first such fault
    fail-stopped the whole shell (`M3_EXCEPTION V=06`, QEMU exit 45). Uses its
    own minimal ROMFS root for the same 16-file cap reason as F-1.
    """
    from build_user_image import build as build_user_image
    image_root = work / 'romfs-nt-flag'
    shutil.copytree(ROOT / 'examples/romfs', image_root)
    build_user_image(ROOT / 'examples/user-programs/fault-nt.S',
                     image_root / 'nt-ud.hke')
    for name, body, _ in NT_FAULTS:
        asm = work / (name + '.S')
        asm.write_text('.section .text\n.global htmlk_user_program_start\n'
                       'htmlk_user_program_start:\n' + NT_PREFIX + body +
                       '.section .note.GNU-stack,"",@progbits\n')
        build_user_image(asm, image_root / (name + '.hke'))
    iso = work / 'nt-flag.iso'
    build(source, iso, work, cache, '--romfs-root', str(image_root))
    cases = (('nt-ud', b'M5_E_USER_UD\n'),) + tuple(
        (name, marker) for name, _, marker in NT_FAULTS)
    commands = []
    for name, _ in cases:
        commands.append((b'run /' + name.encode() + b'.hke\r',
                         b'M5_ERR_USER_FAULT'))
        commands.append((b'run /apps/hello.hke\r', APP_TRACE))
    commands.append((b'exit\r', b'M5_CONSOLE_EXIT\n' + HTML))
    trace, uart = exercise(iso, commands, HTML)
    for _, marker in cases:
        assert trace.count(marker) == 1, (marker, trace)
    assert trace.count(b'M5_E_FAULT_FRAMES_RECLAIMED\n') == len(cases), trace
    assert trace.count(b'M5_ERR_USER_FAULT\n') == len(cases), trace
    assert trace.count(b'M5_RUN_DONE\n') == len(cases), trace
    assert b'M3_EXCEPTION' not in trace, trace
    assert uart.count(b'M5_ERR_USER_FAULT\n') == len(cases), uart
    assert uart.count(b'M5_C_USER_VALUE=2026\n') == len(cases), uart
    print('M5 NT REAL QEMU: CPL3 RFLAGS.NT=1 + #UD/#GP(0)/#PF7/#BP -> RECLAIM -> HEALTHY RERUN PASS')


def recover_invalid_syscall_and_reexecute(work: Path, cache: Path,
                                         source: Path, app_source: Path,
                                         label: str) -> None:
    """Bad Ring3 syscall must retire only that task, not the UART shell."""
    from build_user_image import build as build_user_image
    image_root = work / ('romfs-' + label)
    shutil.copytree(ROOT / 'examples/romfs', image_root)
    build_user_image(ROOT / 'examples/user-programs/hello.S',
                     image_root / 'good.hke')
    iso = work / (label + '-syscall.iso')
    build(source, iso, work, cache, '--romfs-root',str(image_root),
          '--user-app-source',str(app_source))
    good_trace = APP_TRACE.replace(b'/apps/hello.hke',b'/good.hke')
    trace, uart = exercise(iso,[
        (b'run /good.hke\r',good_trace),
        (b'run /apps/hello.hke\r',b'M5_ERR_USER_SYSCALL'),
        (b'help\r',b'M5_HELP help ls cat /path run /path exit'),
        (b'run /good.hke\r',good_trace),
        (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML)],HTML)
    assert trace.count(b'M5_E_USER_BAD_SYSCALL\n')==1,trace
    assert trace.count(b'M5_E_BAD_SYSCALL_FRAMES_RECLAIMED\n')==1,trace
    assert trace.count(b'M5_ERR_USER_SYSCALL\n')==1,trace
    assert trace.count(b'M5_RUN_DONE\n')==2,trace
    assert trace.count(b'M5_C_USER_FRAMES_RECLAIMED\n')==2,trace
    assert trace.count(b'M5_C_USER_VALUE=2026\n')==2,trace
    assert uart.count(b'M5_ERR_USER_SYSCALL\n')==1,uart
    assert uart.count(b'M5_C_USER_VALUE=2026')==2,uart
    assert b'M4_UNKNOWN_SYSCALL_REJECTED' not in trace,trace


def main():
    with tempfile.TemporaryDirectory(prefix='htmlk-m5-e1-') as temp:
        work=Path(temp)
        cache=Path(os.getenv('HTMLK_CACHE_DIR',str(ROOT/'build/.cache')))
        source=ROOT/'examples/kernel.html'
        original=work/'e1.iso'
        build(source,original,work,cache)
        for repeat in range(3):
            commands=[(b'help\r',b'M5_HELP help ls cat /path run /path exit'),
                      (b'cat /welcome.txt\r',b'M5_CAT_END')]
            for command,expected in FAULTS:
                commands.append((command,b'M5_ERR_USER_FAULT'))
                commands.append((b'run /apps/hello.hke\r',APP_TRACE))
            commands.append((b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML))
            transcript,uart=exercise(original,commands,HTML)
            assert transcript.startswith(BASE)
            assert transcript.count(b'M5_ERR_USER_FAULT')==len(FAULTS)
            assert transcript.count(b'M5_E_FAULT_FRAMES_RECLAIMED')==len(FAULTS)
            assert transcript.count(b'M5_C_USER_FRAMES_RECLAIMED')==len(FAULTS)
            assert transcript.count(APP_TRACE)==len(FAULTS)
            assert transcript.count(b'M5_RUN_DONE')==len(FAULTS)
            assert transcript.endswith(b'M5_CONSOLE_EXIT\n'+HTML)
            for _,expected in FAULTS:
                assert transcript.count(expected)==1,(expected,transcript)
            assert b'M3_IST_PF_STACK_BAD' not in transcript
            assert transcript.count(b'M3_IST_PF_STACK_OK')==2
            assert uart.count(b'M5_ERR_USER_FAULT')==len(FAULTS)
            assert uart.count(b'M5_C_USER_VALUE=2026')==len(FAULTS)
        print('M5-E3 REAL QEMU 3x: #GP/#PF5/#PF7/#UD/#DE/#DB/#BP -> CLEANUP -> RE-RUN CPL3 PASS')
        trace,_=exercise(original,[],HTML,idle=True)
        assert trace==BASE
        print('M5-E1 IDLE: NO UART INPUT -> NO USER EXECUTION')

        edited_html=work/'changed.html'
        original_html=source.read_text()
        assert original_html.count('Hello from HTML Kernel!')==1
        edited_html.write_text(original_html.replace('Hello from HTML Kernel!',
                                                    'M5-E1 CHANGED HTML!'))
        html_iso=work/'changed-html.iso'
        build(edited_html,html_iso,work,cache)
        expected_html=HTML.replace(b'Hello from HTML Kernel!',b'M5-E1 CHANGED HTML!')
        trace,_=exercise(html_iso,[
            (b'run /apps/fault-ud.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/hello.hke\r',APP_TRACE),
            (b'exit\r',b'M5_CONSOLE_EXIT\n'+expected_html)],expected_html)
        assert html_iso.read_bytes()!=original.read_bytes()
        assert trace.endswith(b'M5_CONSOLE_EXIT\n'+expected_html)
        assert HTML not in trace
        print('M5-E1 MUTATED HTML SOURCE CHANGES NATIVE ISO AND REAL GUEST OUTPUT')

        changed_app=work/'modified.S'
        asm=(ROOT/'examples/user-programs/hello.S').read_text()
        assert asm.count('$2026')==1
        changed_app.write_text(asm.replace('$2026','$2027'))
        app_iso=work/'changed-user.iso'
        build(source,app_iso,work,cache,'--user-app-source',str(changed_app))
        changed_trace=APP_TRACE.replace(b'M5_C_USER_VALUE=2026',b'M5_C_USER_VALUE=2027')
        trace,uart=exercise(app_iso,[
            (b'run /apps/fault-pf.hke\r',b'M5_ERR_USER_FAULT'),
            (b'run /apps/hello.hke\r',changed_trace),
            (b'exit\r',b'M5_CONSOLE_EXIT\n'+HTML)],HTML)
        assert app_iso.read_bytes()!=original.read_bytes()
        assert b'M5_C_USER_VALUE=2026' not in trace
        assert b'M5_C_USER_VALUE=2027' in uart
        print('M5-E1 MUTATED USER IMAGE CHANGES REAL CPL3 SYSCALL OUTPUT')

        recover_gp_selector_ldt_index_zero(work,cache,source)
        recover_syscall_instruction_fault(work,cache,source)
        recover_df_set_fault(work,cache,source)
        recover_nt_flag_faults(work,cache,source)
        recover_invalid_syscall_and_reexecute(work,cache,source,
            ROOT/'examples/user-programs/bad-syscall.S','invalid-id')
        recover_invalid_syscall_and_reexecute(work,cache,source,
            ROOT/'examples/user-programs/bad-argument.S','invalid-argument')
        print('M5-E1 INVALID SYSCALL ID/ARG: USER RETIRED, LIVE SHELL AND RE-RUN PASS')

        for opts in (('--user-fault-recover',),
                     ('--user-fault-recover','--exception-idt','--tss-ist'),
                     ('--user-fault-recover','--romfs-run-console'),
                     ('--user-fault-recover','--romfs-run-console',
                      '--exception-idt','--tss-ist','--romfs-console'),
                     ('--user-fault-recover','--romfs-run-console',
                      '--exception-idt','--tss-ist','--user-preempt-probe')):
            target=work/'invalid.iso'
            result=subprocess.run([sys.executable,str(ROOT/'scripts/build_boot.py'),
                                   '--out',str(target),*opts],
                                  capture_output=True,text=True,timeout=15)
            assert result.returncode!=0 and not target.exists(),(opts,result.stderr)
        print('M5-E1 UNSUPPORTED BUILD FLAGS REJECTED BEFORE ISO')
    print('M5-E1 ACTUAL NATIVE USER FAULT SURVIVAL ACCEPTANCE PASS')

if __name__=='__main__':main()
