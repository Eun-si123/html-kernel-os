#!/usr/bin/env python3
"""HTML Kernel Language developer CLI: check, bundle, describe, fmt, explain, run, build, starters and new.

All builds use the real shared compiler. 'run' executes a *Linux userspace*
binary on the host; it NEVER boots or runs a kernel on the host.

`--native` (accepted by check, build and run) selects the direct x86-64
backend in ``compiler/native_x86.py`` instead of generated C, with no C
compiler, assembler or linker on the path (Issue #118 N2/N3/N4). `build
--native` writes a static Linux ELF64 executable, a Ring3 ``HKEX`` image or a
relocatable kernel object; `check --native` encodes those same bytes in memory
without writing an artifact; `run --native` executes only the Linux ELF64
executable. It either succeeds or fails closed: a command that was asked for
``--native`` never falls back to C.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler import modules  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from htmlk_check import read_source  # noqa: E402
from build_html_user_image import build as build_user_image  # noqa: E402
from htmlk_bundle import MAX_LIBRARIES, bundle  # noqa: E402
from htmlk_explain import (  # noqa: E402
    add_arguments as add_explain_arguments, run as run_explain,
)
from htmlk_fmt import add_arguments as add_fmt_arguments, run as run_fmt  # noqa: E402
from htmlk_report import (  # noqa: E402
    UsageError, display_source, failure_report, render_human, toolchain_error,
)
from htmlk_starters import (  # noqa: E402
    DEFAULT_TEMPLATE, catalog as starter_catalog, destination_error,
    find as find_starter, next_commands, read as read_starter, render_catalog,
    render_created, verify as verify_starter, verify_all as verify_all_starters,
)

MAX_RUN_OUTPUT = 16384
BUILD_TIMEOUT = 30
RUN_TIMEOUT = 10
# Package magic per target, so a mislabelled artifact is refused instead of
# published: one static ELF64 executable, one HKEX user image, one ELF64 object.
NATIVE_MAGIC = {"linux": b"\x7fELF", "user": b"HKEX", "kernel": b"\x7fELF"}


def gcc_linux(source: str, dest: Path) -> str:
    """Compile already checked HTMLK source using the single Linux codegen."""
    generated = compile_html(source, target="linux")
    c_path = dest.with_suffix(".c")
    c_path.write_text(generated, encoding="utf-8")
    try:
        result = subprocess.run(
            ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
             str(c_path), "-o", str(dest)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=BUILD_TIMEOUT,
            check=False,
        )
    except FileNotFoundError as missing:
        raise toolchain_error(str(missing.filename or "gcc")) from missing
    if result.returncode:
        raise RuntimeError("Linux GCC compilation failed: " +
                           result.stderr.decode("utf-8", errors="replace")[:2000])
    return hashlib.sha256(generated.encode("utf-8")).hexdigest()


def generated_c_artifact(source: str, *, target: str,
                         tempdir: Path) -> tuple[Path, dict]:
    """The generated-C path: produce only inside a temporary directory.

    The returned facts are the same keys the direct backend reports, so an
    agent reads one build record whichever code generator ran.
    """
    snapshot = tempdir / "input.html"
    snapshot.write_text(source, encoding="utf-8")
    if target == "linux":
        artifact = tempdir / "program"
        digest = gcc_linux(source, artifact)
    elif target == "user":
        artifact = tempdir / "program.hke"
        generated = compile_html(source, target="user")
        digest = hashlib.sha256(generated.encode("utf-8")).hexdigest()
        try:
            build_user_image(snapshot, artifact)
        except FileNotFoundError as missing:
            raise toolchain_error(str(missing.filename or "ld")) from missing
    else:
        raise ValueError("only Linux executable and native Ring3 HKEX builds are supported")
    if not artifact.is_file() or not artifact.stat().st_size:
        raise RuntimeError("compiler did not produce an executable artifact")
    return artifact, {"codegen": "generated-c", "backend": None,
                      "generated_c_sha256": digest, "native": None}


def native_backend():
    """The direct x86-64 backend, imported only when `--native` asks for it."""
    try:
        from compiler import native_x86
    except (ImportError, OSError) as error:  # pragma: no cover - repository defect
        raise RuntimeError(
            "the direct native backend is unavailable: " + str(error)) from error
    return native_x86


def native_encode(source: str, *, target: str,
                  test_exit: bool = False) -> tuple[bytes, bool, dict]:
    """Encode already checked source as machine code, writing nothing.

    `check --native` and a real `--native` build share this one call, so the
    limits an agent verifies are the limits the artifact obeys. A target the
    backend cannot package raises here; nothing is rebuilt through C instead.
    """
    backend = native_backend()
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    if target == "linux":
        image = backend.compile_source(source)
        data, executable = image.elf, True
        facts = {"backend": image.backend, "entry": image.entry,
                 "text_bytes": len(image.text), "data_bytes": len(image.data),
                 "attestation_offset": image.attestation_offset}
    elif target == "user":
        image = backend.compile_user_source(source)
        data, executable = image.image, False
        facts = {"backend": image.backend, "code_bytes": image.code_length,
                 "code_checksum": f"{image.code_checksum:08x}"}
    elif target == "kernel":
        image = backend.compile_kernel_source(source, test_exit=test_exit)
        data, executable = image.obj, False
        facts = {"backend": image.backend, "text_bytes": len(image.text),
                 "rodata_bytes": len(image.rodata),
                 "relocations": len(image.relocations),
                 "entry_symbol": image.entry_symbol, "test_exit": test_exit}
    else:  # pragma: no cover - argparse restricts --target
        raise ValueError(f"the direct native backend has no {target!r} package")
    if image.source_sha256 != digest:
        raise RuntimeError("the direct backend did not attest the exact checked "
                           "source bytes")
    if not data.startswith(NATIVE_MAGIC[target]):
        raise RuntimeError(f"the direct backend produced a {target} artifact "
                           "without its package magic")
    facts.update(source_sha256=digest,
                 artifact_sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    return data, executable, facts


def native_artifact(source: str, *, target: str, tempdir: Path,
                    test_exit: bool = False) -> tuple[Path, dict]:
    """Stage the direct backend's bytes in the temporary directory."""
    data, executable, facts = native_encode(source, target=target,
                                            test_exit=test_exit)
    artifact = tempdir / ("program.hke" if target == "user" else
                          "program.o" if target == "kernel" else "program")
    artifact.write_bytes(data)
    if executable:
        artifact.chmod(0o755)
    return artifact, {"codegen": "native", "backend": facts["backend"],
                      "generated_c_sha256": None, "native": facts}


def run_linux_process(command: list[str], *, cwd: str, timeout: float,
                      measure: bool = True) -> dict:
    """Run one Linux userspace child and report that child's own usage.

    Inherited stdin and bounded pipes behave as the earlier ``subprocess.run``
    call did. ``os.wait4`` returns the resource usage of *this* child, so
    ``elapsed_ms`` and ``cpu_ms`` describe the program that ran and not this
    CLI. Output past ``MAX_RUN_OUTPUT`` is drained and dropped rather than
    blocking the child on a full pipe; the caller keeps its 16 KiB result-cap
    error and the timeout error unchanged.

    ``max_rss_kb`` is the child's own peak resident set (``VmHWM``), sampled
    from ``/proc/<pid>/status`` once the child has exec'd a different image
    (``/proc/<pid>/exe`` is no longer ours), because Linux counts the forked
    parent's pages in the child's ``ru_maxrss``: a 100 KiB program under this
    CLI measured 65 MiB there. A program that finishes before the first
    post-exec sample leaves ``max_rss_kb`` as ``None``; ``measure=False``
    skips sampling entirely for the plain, non-JSON path.
    """
    started = time.monotonic()
    child = subprocess.Popen(command, cwd=cwd, stdin=None,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    captured = {"stdout": bytearray(), "stderr": bytearray()}
    keep = MAX_RUN_OUTPUT + 1

    def drain(stream, key):
        try:
            while True:
                block = stream.read(65536)
                if not block:
                    break
                room = keep - len(captured[key])
                if room > 0:
                    captured[key] += block[:room]
        finally:
            stream.close()

    readers = [
        threading.Thread(target=drain, args=(child.stdout, "stdout"),
                         daemon=True),
        threading.Thread(target=drain, args=(child.stderr, "stderr"),
                         daemon=True),
    ]
    for reader in readers:
        reader.start()
    peak_rss_kb: int | None = None
    stop_probe = threading.Event()
    probe = None
    if measure:
        own_exe = os.path.realpath("/proc/self/exe")
        seen = {"kb": None}

        def sample_rss():
            status_path = f"/proc/{child.pid}/status"
            exe_path = f"/proc/{child.pid}/exe"
            while not stop_probe.is_set():
                try:
                    exe = os.path.realpath(os.readlink(exe_path))
                except OSError:
                    return
                try:
                    with open(status_path, "rb") as status:
                        data = status.read()
                except OSError:
                    return
                hwm = None
                for line in data.splitlines():
                    if line.startswith(b"VmHWM:"):
                        hwm = int(line.split()[1])
                        break
                if hwm is None:  # a zombie has no mm left to measure
                    return
                if exe != own_exe and (seen["kb"] is None or hwm > seen["kb"]):
                    seen["kb"] = hwm
                time.sleep(0.001)

        probe = threading.Thread(target=sample_rss, daemon=True)
        probe.start()
    expired = threading.Event()
    reaped = threading.Event()

    def on_timeout():
        if reaped.is_set():
            return
        expired.set()
        try:
            child.kill()
        except OSError:  # the child exited between the check and the signal
            pass

    watchdog = threading.Timer(timeout, on_timeout)
    watchdog.daemon = True
    watchdog.start()
    try:
        _, status, usage = os.wait4(child.pid, 0)
    finally:
        reaped.set()
        watchdog.cancel()
    elapsed_ms = round((time.monotonic() - started) * 1000, 3)
    child.returncode = os.waitstatus_to_exitcode(status)
    stop_probe.set()
    if probe is not None:
        probe.join(timeout=1)
        peak_rss_kb = seen["kb"]
    for reader in readers:
        reader.join()
    stdout, stderr = bytes(captured["stdout"]), bytes(captured["stderr"])
    if expired.is_set():
        raise subprocess.TimeoutExpired(command, timeout, output=stdout,
                                        stderr=stderr)
    return {
        "returncode": child.returncode, "stdout": stdout, "stderr": stderr,
        "elapsed_ms": elapsed_ms,
        "cpu_ms": round((usage.ru_utime + usage.ru_stime) * 1000, 3),
        "max_rss_kb": peak_rss_kb,
    }


def library_source_error(error: Exception, path: str) -> Exception:
    """A selected --library could not be read; name that library, not the app."""
    message = f"library {path}: {error}"
    if isinstance(error, UnicodeError):
        return UsageError(
            "HK002_UTF8", message,
            "Save the library as valid UTF-8 without replacing invalid bytes.")
    if isinstance(error, OSError):
        return UsageError(
            "HK003_FILE", message,
            "Confirm the library file exists and is readable.")
    if isinstance(error, ValueError):
        return ValueError(message)
    return error


def result_error(error: Exception, *, target: str | None, json_mode: bool,
                 file: str | None = None, source: str | None = None) -> int:
    """Report a failure through the one version-1 schema and human renderer.

    The JSON keys and the human caret output are the same as `htmlk_check.py`,
    so a beginner reads one error format and an agent parses one contract.
    """
    report = failure_report(source, target=target, file=file, error=error)
    if json_mode:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(render_human(report, display_source(error, source)), file=sys.stderr)
    return 1


def module_facts(document) -> dict:
    """Provenance for a resolved document: the exact module bytes compiled."""
    if not document.resolved:
        return {}
    return {"resolved_sha256": document.digest, "modules": document.manifest()}


def atomic_copy(src: Path, dst: Path, *, overwrite: bool) -> None:
    """No partially written destination if the compiler or copy fails."""
    if dst.is_symlink() or (dst.exists() and not overwrite):
        raise FileExistsError("destination already exists (or is a symlink): " + str(dst))
    if not dst.parent.is_dir():
        raise FileNotFoundError("destination parent directory does not exist: " +
                                str(dst.parent))
    fd, staging = tempfile.mkstemp(prefix=".htmlk-", dir=dst.parent)
    os.close(fd)
    stage_path = Path(staging)
    try:
        shutil.copyfile(src, stage_path)
        os.chmod(stage_path, src.stat().st_mode & 0o777)
        if dst.is_symlink() or (dst.exists() and not overwrite):
            raise FileExistsError("destination changed during build: " + str(dst))
        if overwrite:
            os.replace(stage_path, dst)
        else:
            # Atomic no-clobber even if another agent creates the same path
            # after the last existence check. Both files share this directory.
            os.link(stage_path, dst)
    finally:
        stage_path.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    command_help = {
        "check": "Check HTMLK source with the canonical compiler (writes no artifact)",
        "run": "Run a Linux userspace HTMLK program on the host",
        "build": "Build a Linux ELF or Ring3 HKEX image, or a kernel object with --native",
    }
    native_help = {
        "check": "Use the direct x86-64 backend instead of generated C to encode "
                 "this --target in memory: a static Linux ELF, a Ring3 HKEX "
                 "image, or a relocatable kernel object. Writes no artifact; it "
                 "needs no C toolchain.",
        "run": "Use the direct x86-64 backend instead of generated C to run the "
               "Linux ELF form of this program on the host (run accepts no target "
               "and never executes kernel or Ring3 artifacts). It needs no C "
               "toolchain.",
        "build": "Use the direct x86-64 backend instead of generated C: a static "
                 "Linux ELF (--target linux), a Ring3 HKEX image (--target user), "
                 "or a relocatable kernel object (--target kernel; regenerated and "
                 "linked into a bootable ISO by scripts/build_boot.py). It needs "
                 "no C toolchain.",
    }
    for cmd in ("check", "run", "build"):
        p = sub.add_parser(cmd, help=command_help[cmd])
        p.add_argument("source", help="UTF-8 HTML Kernel Language source file")
        p.add_argument("--json", action="store_true", help="Machine-readable result")
        p.add_argument("--native", action="store_true", help=native_help[cmd])
        if cmd == "run":
            p.add_argument("program_args", nargs="*", metavar="ARG",
                           help="Arguments passed to the Linux program as argv[1]... "
                                "(read with <input arg=\"1\" .../>)")
        if cmd in ("check", "build"):
            p.add_argument("--target", choices=("kernel", "linux", "user"),
                           default="linux")
        if cmd == "build":
            p.add_argument("--out", required=True, type=Path, help="Output file")
            p.add_argument("--force", action="store_true", help="Overwrite existing output")
            p.add_argument(
                "--qemu-test-exit", action="store_true",
                help="--native --target kernel only: also write QEMU's "
                     "isa-debug-exit port (0x10/0x11/0x12), like "
                     "scripts/build_boot.py --test-exit")
    bundler = sub.add_parser("bundle", help="Combine explicitly selected function libraries into one checked HTMLK source")
    bundler.add_argument("source", help="UTF-8 HTMLK application or kernel source")
    bundler.add_argument("--library", action="append", required=True, help="Explicit HTMLK function-fragment file or @stdlib/<name>.html; repeat up to eight times")
    bundler.add_argument("--target", choices=("kernel", "linux", "user"), default="linux")
    bundler.add_argument("--out", required=True, type=Path, help="New self-contained HTMLK source file (no overwrite)")
    bundler.add_argument("--json", action="store_true")
    desc = sub.add_parser("describe", help="Discover actual accepted grammar and limits")
    desc.add_argument("--json", action="store_true")
    desc.add_argument("--brief", action="store_true",
                      help="Short pre-flight sheet: limits, capabilities (bytes, <read>, "
                           "<input>, <print> newline) and four patterns inside them")
    lister = sub.add_parser(
        "starters", help="List compiler-verified starter templates for a first program")
    lister.add_argument("--json", action="store_true")
    creator = sub.add_parser(
        "new", help="Create a checked starter source file, e.g. 'new hello --out hello.html'")
    creator.add_argument("template", nargs="?", default=DEFAULT_TEMPLATE,
                         help=f"Starter template id (default: {DEFAULT_TEMPLATE})")
    creator.add_argument("--out", required=True, type=Path,
                         help="New source file; an existing file is never replaced")
    creator.add_argument("--json", action="store_true")
    formatter = sub.add_parser(
        "fmt", help="Canonical layout for HTMLK source (preview, --check, --write, --json)")
    add_fmt_arguments(formatter)
    explainer = sub.add_parser(
        "explain",
        help="Explain one diagnostic code with a compiler-verified failing and fixed example")
    add_explain_arguments(explainer)
    args = ap.parse_args()
    if getattr(args, "qemu_test_exit", False) and not (
            args.native and getattr(args, "target", None) == "kernel"):
        ap.error("--qemu-test-exit requires --native --target kernel")

    if args.command == "check" and args.native:
        checked: str | None = None
        document = None
        try:
            checked = read_source(args.source, args.target)
            document = modules.prepare(checked, path=args.source, fragment_ok=True)
            _, _, facts = native_encode(document.text, target=args.target)
        except (OSError, UnicodeError, ValueError, RuntimeError) as error:
            if document is not None and isinstance(error, CompileError):
                error = modules.translate(error, document)
            return result_error(error, target=args.target, json_mode=args.json,
                                file=args.source, source=checked)
        # `source_sha256` is the checked application file's own bytes, exactly
        # as `htmlk check` reports it; `native.source_sha256` stays the hash of
        # the resolved (import-expanded) source the backend encoded.
        report = {"schema_version": 1, "ok": True, "file": args.source,
                  "target": args.target,
                  "source_sha256": hashlib.sha256(
                      checked.encode("utf-8")).hexdigest(),
                  "generated_c_sha256": None, "diagnostics": [],
                  "codegen": "native", "backend": facts["backend"],
                  "native": facts}
        if document.fragment:
            report["kind"] = "module"
        if document.resolved:
            report["resolved_sha256"] = document.digest
            report["modules"] = document.manifest()
        print(json.dumps(report, ensure_ascii=False, sort_keys=True) if args.json else
              f"OK {args.source} [{args.target}] — source valid; direct x86-64 "
              f"machine code encoded in memory (no artifact)")
        return 0

    if args.command == "fmt":
        return run_fmt(args)

    if args.command == "explain":
        return run_explain(args)

    if args.command == "starters":
        try:
            verify_all_starters()
            document = starter_catalog()
        except (OSError, UnicodeError, ValueError) as error:
            return result_error(error, target=None, json_mode=args.json)
        print(json.dumps(document, ensure_ascii=False, sort_keys=True)
              if args.json else render_catalog(document))
        return 0

    if args.command == "new":
        try:
            starter = find_starter(args.template)
            raw, source = read_starter(starter)
            verify_starter(starter, source)
            if args.out.is_symlink() or args.out.exists():
                raise FileExistsError(
                    "refusing to overwrite existing destination " + str(args.out))
            digest = hashlib.sha256(raw).hexdigest()
            atomic_copy(starter.path, args.out, overwrite=False)
            if hashlib.sha256(args.out.read_bytes()).hexdigest() != digest:
                raise RuntimeError("created file does not match the checked template "
                                   "bytes; remove " + str(args.out) + " and retry")
            size = args.out.stat().st_size
            report = {
                "schema_version": 1, "ok": True, "template": starter.id,
                "artifact": str(args.out), "bytes": size, "sha256": digest,
                "targets": list(starter.targets),
                "expected_values": list(starter.expected),
                "next_commands": next_commands(args.out, starter),
            }
            print(json.dumps(report, ensure_ascii=False, sort_keys=True)
                  if args.json else render_created(args.out, starter, digest, size))
            return 0
        except (FileExistsError, FileNotFoundError) as error:
            return result_error(destination_error(error), target=None,
                                json_mode=args.json, file=str(args.out))
        except (OSError, UnicodeError, ValueError, RuntimeError) as error:
            return result_error(error, target=None, json_mode=args.json,
                                file=str(args.out))

    if args.command in ("check", "describe"):
        command = [sys.executable, str(ROOT / "scripts/htmlk_check.py")]
        if args.command == "describe":
            command.append("--describe")
            if args.brief:
                command.append("--brief")
        else:
            command.extend((args.source, "--target", args.target))
        if args.json:
            command.append("--json")
        return subprocess.run(command, check=False).returncode

    if args.command == "bundle":
        source: str | None = None
        try:
            if len(args.library) > MAX_LIBRARIES:
                raise ValueError(f"bundle requires 1..{MAX_LIBRARIES} explicit libraries")
            if "-" in [args.source, *args.library]:
                raise ValueError("bundle requires explicit regular source files, not stdin")
            if args.out.exists() or args.out.is_symlink():
                return result_error(
                    destination_error(FileExistsError(
                        "refusing to overwrite existing bundle destination " +
                        str(args.out))),
                    target=args.target, json_mode=args.json, file=str(args.out))
            source = read_source(args.source, args.target)
            libraries = []
            # The display path each library is reported under: the file path
            # as given, or the @stdlib/<name>.html token for a shipped module.
            library_paths: list[str] = []
            for path in args.library:
                try:
                    if path.startswith("@"):
                        absolute, display = modules.resolve_stdlib_token(path)
                        libraries.append(read_source(str(absolute), args.target))
                    else:
                        display = path
                        libraries.append(read_source(path, args.target))
                    library_paths.append(display)
                except modules.ModuleError as error:
                    return result_error(error, target=args.target,
                                        json_mode=args.json, file=path,
                                        source=source)
                except (OSError, UnicodeError, ValueError) as error:
                    return result_error(library_source_error(error, path),
                                        target=args.target, json_mode=args.json,
                                        file=path, source=source)
            combined = bundle(source, libraries, target=args.target,
                              paths=[args.source, *library_paths])
            with tempfile.TemporaryDirectory(prefix="htmlk-bundle-") as temp:
                artifact = Path(temp) / "bundle.html"
                artifact.write_bytes(combined.encode("utf-8"))
                try:
                    atomic_copy(artifact, args.out, overwrite=False)
                except (FileExistsError, FileNotFoundError) as error:
                    return result_error(destination_error(error),
                                        target=args.target, json_mode=args.json,
                                        file=str(args.out))
            report = {"schema_version": 1, "ok": True, "target": args.target,
                      "artifact": str(args.out), "library_count": len(libraries),
                      "sha256": hashlib.sha256(combined.encode("utf-8")).hexdigest()}
            print(json.dumps(report, sort_keys=True) if args.json else
                  f"Bundled {args.out} ({len(libraries)} libraries, {args.target})")
            return 0
        except (OSError, UnicodeError, ValueError) as error:
            return result_error(error, target=args.target, json_mode=args.json,
                                file=args.source, source=source)

    target = "linux" if args.command == "run" else args.target
    source = None
    if target == "kernel" and not args.native:
        return result_error(UsageError(
            "HK100_COMPILE",
            "a kernel artifact is not produced through generated C: `--native "
            "--target kernel` writes the relocatable object that "
            "scripts/build_boot.py links into a bootable ISO, and htmlk never "
            "boots a privileged kernel on the host",
            "Build the object with `htmlk build app.html --native --target "
            "kernel --out app.o`, and the bootable ISO with "
            "`scripts/build_boot.py --kernel-native`, which regenerates the "
            "same object and links it. Without `--native`, a kernel source is "
            "only ever built as that ISO."),
            target=target, json_mode=args.json, file=args.source)
    document = None
    try:
        source = read_source(args.source, target)
        if args.command == "build":
            if args.out.is_symlink() or (args.out.exists() and not args.force):
                return result_error(
                    destination_error(FileExistsError(
                        "refusing to overwrite existing destination " +
                        str(args.out))),
                    target=target, json_mode=args.json, file=str(args.out))
        document = modules.prepare(source, path=args.source)
        # The compiled text is the resolved document, but every diagnostic and
        # the reported `source_sha256` stay about the application file the
        # reader wrote: `modules.translate` maps a composed line back to the
        # file (and that file's own bytes) it really came from.
        composed = document.text
        with tempfile.TemporaryDirectory(prefix="htmlk-cli-") as root:
            if args.native:
                artifact, codegen = native_artifact(
                    composed, target=target, tempdir=Path(root),
                    test_exit=getattr(args, "qemu_test_exit", False))
            else:
                artifact, codegen = generated_c_artifact(
                    composed, target=target, tempdir=Path(root))
            if args.command == "build":
                try:
                    atomic_copy(artifact, args.out, overwrite=args.force)
                except (FileExistsError, FileNotFoundError) as error:
                    return result_error(destination_error(error), target=target,
                                        json_mode=args.json, file=str(args.out))
                report = {
                    "schema_version": 1, "ok": True, "target": target,
                    "artifact": str(args.out), "bytes": args.out.stat().st_size,
                    "sha256": hashlib.sha256(args.out.read_bytes()).hexdigest(),
                    **codegen,
                }
                report.update(module_facts(document))
                if args.json:
                    print(json.dumps(report, sort_keys=True))
                else:
                    how = ("direct x86-64 machine code, no C compiler" if args.native
                           else "generated C")
                    print(f"Built {args.out} ({target}, {report['bytes']} bytes, {how})")
                return 0
            if target != "linux":
                # Defense in depth: only a Linux userspace executable may run on
                # this host. A kernel object or HKEX image is built, never run.
                raise ValueError("only a Linux userspace executable runs here; "
                                 "kernel and Ring3 artifacts are built, not executed")
            # Only vetted generated Linux userspace code runs here, not kernel
            # binaries or imported HKEX. This is NOT an OS-level sandbox.
            # stdin is inherited (stdin=None) so `echo 5 | htmlk.py run ...`
            # reaches the program's <input>; an empty or closed stdin still
            # gives the program a clean EOF. stdout/stderr stay bounded pipes.
            done = run_linux_process([str(artifact), *args.program_args],
                                     cwd=root, timeout=RUN_TIMEOUT,
                                     measure=args.json)
            if (len(done["stdout"]) > MAX_RUN_OUTPUT
                    or len(done["stderr"]) > MAX_RUN_OUTPUT):
                raise RuntimeError(
                    "Linux program output exceeded the 16 KiB (16384-byte) `run` "
                    "result cap. Build the binary and run it directly instead: "
                    "`python3 scripts/htmlk.py build SOURCE --out PROGRAM` "
                    "(add `--native` for the direct x86-64 backend), then run "
                    "PROGRAM directly to see the full output.")
            if args.json:
                print(json.dumps({
                    "schema_version": 1, "ok": done["returncode"] == 0,
                    "target": "linux", "exit_code": done["returncode"],
                    "stdout": done["stdout"].decode("utf-8", errors="replace"),
                    "stderr": done["stderr"].decode("utf-8", errors="replace"),
                    "stdout_b64": base64.b64encode(done["stdout"]).decode("ascii"),
                    "elapsed_ms": done["elapsed_ms"],
                    "cpu_ms": done["cpu_ms"],
                    "max_rss_kb": done["max_rss_kb"],
                    **codegen, **module_facts(document),
                }, ensure_ascii=False, sort_keys=True))
            else:
                sys.stdout.buffer.write(done["stdout"])
                sys.stderr.buffer.write(done["stderr"])
            return done["returncode"] if done["returncode"] >= 0 else 1
    except (OSError, UnicodeError, ValueError, RuntimeError,
            subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        if document is not None and isinstance(e, CompileError):
            e = modules.translate(e, document)
        return result_error(e, target=target, json_mode=args.json,
                            file=args.source, source=source)


if __name__ == "__main__":
    raise SystemExit(main())
