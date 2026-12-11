#!/usr/bin/env python3
"""HTML Kernel Language developer CLI: check, describe, fmt, explain, run and build.

All builds use the real shared compiler. 'run' executes a *Linux userspace*
binary on the host; it NEVER boots or runs a kernel on the host.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from htmlk_check import read_source  # noqa: E402
from build_html_user_image import build as build_user_image  # noqa: E402
from htmlk_bundle import MAX_LIBRARIES, bundle  # noqa: E402
from htmlk_explain import (  # noqa: E402
    add_arguments as add_explain_arguments, run as run_explain,
)
from htmlk_fmt import add_arguments as add_fmt_arguments, run as run_fmt  # noqa: E402
from htmlk_report import failure_report, render_human, toolchain_error  # noqa: E402
from htmlk_starters import (  # noqa: E402
    DEFAULT_TEMPLATE, catalog as starter_catalog, destination_error,
    find as find_starter, next_commands, read as read_starter, render_catalog,
    render_created, verify as verify_starter, verify_all as verify_all_starters,
)

MAX_RUN_OUTPUT = 16384
BUILD_TIMEOUT = 30
RUN_TIMEOUT = 10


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


def native_artifact(source: str, *, target: str, tempdir: Path) -> tuple[Path, str]:
    """Produce only inside a temporary directory; publish after whole success."""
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
    return artifact, digest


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
        print(render_human(report, source), file=sys.stderr)
    return 1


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
    for cmd in ("check", "run", "build"):
        p = sub.add_parser(cmd)
        p.add_argument("source", help="UTF-8 HTML Kernel Language source file")
        p.add_argument("--json", action="store_true", help="Machine-readable result")
        if cmd in ("check", "build"):
            p.add_argument("--target", choices=("kernel", "linux", "user"),
                           default="linux" if cmd == "check" else "linux")
        if cmd == "build":
            p.add_argument("--out", required=True, type=Path, help="Output file")
            p.add_argument("--force", action="store_true", help="Overwrite existing output")
    bundler = sub.add_parser("bundle", help="Combine explicitly selected function libraries into one checked HTMLK source")
    bundler.add_argument("source", help="UTF-8 HTMLK application or kernel source")
    bundler.add_argument("--library", action="append", required=True, help="Explicit HTMLK function-fragment file; repeat up to eight times")
    bundler.add_argument("--target", choices=("kernel", "linux", "user"), default="linux")
    bundler.add_argument("--out", required=True, type=Path, help="New self-contained HTMLK source file (no overwrite)")
    bundler.add_argument("--json", action="store_true")
    desc = sub.add_parser("describe", help="Discover actual accepted grammar and limits")
    desc.add_argument("--json", action="store_true")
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
                raise FileExistsError("refusing to overwrite existing bundle destination")
            source = read_source(args.source)
            libraries = [read_source(path) for path in args.library]
            combined = bundle(source, libraries, target=args.target)
            with tempfile.TemporaryDirectory(prefix="htmlk-bundle-") as temp:
                artifact = Path(temp) / "bundle.html"
                artifact.write_bytes(combined.encode("utf-8"))
                atomic_copy(artifact, args.out, overwrite=False)
            report = {"schema_version": 1, "ok": True, "target": args.target,
                      "artifact": str(args.out), "library_count": len(libraries),
                      "sha256": hashlib.sha256(combined.encode("utf-8")).hexdigest()}
            print(json.dumps(report, sort_keys=True) if args.json else
                  f"Bundled {args.out} ({len(libraries)} libraries, {args.target})")
            return 0
        except (FileExistsError, FileNotFoundError) as error:
            return result_error(destination_error(error), target=args.target,
                                json_mode=args.json, file=args.source, source=source)
        except (OSError, UnicodeError, ValueError) as error:
            return result_error(error, target=args.target, json_mode=args.json,
                                file=args.source, source=source)

    target = "linux" if args.command == "run" else args.target
    source = None
    if target == "kernel":
        return result_error(ValueError(
            "kernel artifacts must be built as ISO using scripts/build_boot.py; "
            "never execute privileged kernels on the host"),
            target=target, json_mode=args.json, file=args.source)
    try:
        source = read_source(args.source)
        if args.command == "build":
            if args.out.is_symlink() or (args.out.exists() and not args.force):
                raise FileExistsError("refusing to overwrite existing destination " +
                                      str(args.out))
        with tempfile.TemporaryDirectory(prefix="htmlk-cli-") as root:
            executable, c_hash = native_artifact(source, target=target,
                                                  tempdir=Path(root))
            if args.command == "build":
                atomic_copy(executable, args.out, overwrite=args.force)
                report = {
                    "schema_version": 1, "ok": True, "target": target,
                    "artifact": str(args.out), "bytes": args.out.stat().st_size,
                    "sha256": hashlib.sha256(args.out.read_bytes()).hexdigest(),
                    "generated_c_sha256": c_hash,
                }
                if args.json:
                    print(json.dumps(report, sort_keys=True))
                else:
                    print(f"Built {args.out} ({target}, {report['bytes']} bytes)")
                return 0
            # Only vetted generated Linux userspace code runs here, not kernel
            # binaries or imported HKEX. This is NOT an OS-level sandbox.
            done = subprocess.run([str(executable)], cwd=root,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=RUN_TIMEOUT,
                                  check=False)
            if len(done.stdout) > MAX_RUN_OUTPUT or len(done.stderr) > MAX_RUN_OUTPUT:
                raise RuntimeError("Linux program output exceeded bounded 16 KiB result")
            if args.json:
                print(json.dumps({
                    "schema_version": 1, "ok": done.returncode == 0,
                    "target": "linux", "exit_code": done.returncode,
                    "stdout": done.stdout.decode("utf-8", errors="replace"),
                    "stderr": done.stderr.decode("utf-8", errors="replace"),
                    "generated_c_sha256": c_hash,
                }, ensure_ascii=False, sort_keys=True))
            else:
                sys.stdout.buffer.write(done.stdout)
                sys.stderr.buffer.write(done.stderr)
            return done.returncode if done.returncode >= 0 else 1
    except (OSError, UnicodeError, ValueError, RuntimeError,
            subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        return result_error(e, target=target, json_mode=args.json,
                            file=args.source, source=source)


if __name__ == "__main__":
    raise SystemExit(main())
