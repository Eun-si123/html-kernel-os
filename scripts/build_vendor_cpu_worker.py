#!/usr/bin/env python3
"""Build site/vendor/cpu-worker.js from the pinned v64 source.

The pinned `site/vendor/libv86.mjs` (v64 build 6448e1f, BSD-2-Clause) creates its
CPU Worker with `new Worker(cpu_worker_url)`. That worker is a separate bundle
that v64 publishes only for its own current build, and the current one speaks a
different init protocol (it expects a MessagePort), so it fails against the
pinned host. This script rebuilds the matching worker from the same source
commit, with the compiler version and flags v64 pins for that target in its own
Makefile, and prints (or checks) the digest that site/vendor/cpu-worker.build.json
records.

Not part of CI: it needs a JDK, the network and a few minutes. `--check`
rebuilds into a temporary directory and fails if the result differs from the
committed file, which is how the manifest digest was confirmed to be
reproducible.

    python3 scripts/build_vendor_cpu_worker.py --check
    python3 scripts/build_vendor_cpu_worker.py --out /tmp/cpu-worker.js

What this does NOT prove: that the worker is correct. Running it is the browser
evidence in docs/WEBSITE_DESIGN.md and scripts/check_site_browser.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "site/vendor"
MANIFEST = VENDOR / "cpu-worker.build.json"
CACHE = ROOT / "build/.cache/cpu-worker"
# Recipe-specific arguments of v64's Makefile target `build/cpu-worker.js`.
TARGET = "build/cpu-worker.js"
TARGET_ARGS = ("--define=DEBUG=false", "--compilation_level", "SIMPLE",
               "--jscomp_off=missingProperties")
ENTRY_FILES = ("src/browser/cpu_worker_runtime.js", "src/browser/cpu_worker_entry.js")
# The minified ATAPI CD-ROM code assigns `this.atapi_sense_key=0`, which the
# repository's Gitleaks scan reads as a generic `key = <value>` secret. It is a
# register field, not a credential, and the repository cannot silence it from a
# pull request (the scan uses the base branch's ignore file), so the build marks
# those lines with Gitleaks' own inline allow comment. No code changes.
ALLOW_MARKER = "/* gitleaks:allow */"
ALLOW_LINE_MARK = "atapi_sense_key"
MAX_DOWNLOAD = 512 * 1024 * 1024


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def download(url: str, target: Path, expected: str) -> Path:
    if target.is_file() and digest(target) == expected:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(url, timeout=120) as response:  # noqa: S310 - pinned https URL
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise SystemExit(f"download too large: {url}")
    target.write_bytes(data)
    actual = digest(target)
    if actual != expected:
        raise SystemExit(f"{target.name}: sha256 {actual} != pinned {expected}")
    return target


def expand(value: str, values: dict[str, str], depth: int = 0) -> str:
    """Resolve $(VAR) and $(addprefix PREFIX,$(VAR)) as this Makefile writes them."""
    if depth > 5:
        raise SystemExit("nested make variable too deep")

    def addprefix(match: re.Match[str]) -> str:
        prefix = match.group(1)
        names = values.get(match.group(2), "").split()
        if not names:
            raise SystemExit(f"$(addprefix): unknown list $({match.group(2)})")
        return " ".join(prefix + name for name in names)

    value = re.sub(r"\$\(addprefix ([^,]+),\$\(([A-Z_]+)\)\)", addprefix, value)
    return re.sub(r"\$\(([A-Z_]+)\)",
                  lambda m: expand(values.get(m.group(1), ""), values, depth + 1), value)


def makefile_vars(text: str) -> dict[str, str]:
    """Read VAR=... / VAR:=... assignments in file order, expanding each one."""
    joined: list[str] = []
    pending = ""
    for line in text.splitlines():
        pending += line + "\n"
        if pending.rstrip("\n").endswith("\\"):
            pending = pending.rstrip("\n")[:-1] + " "
            continue
        joined.append(pending)
        pending = ""
    values: dict[str, str] = {}
    for line in joined:
        match = re.match(r"^([A-Z_]+)\s*:?=\s*(.*)$", line, re.S)
        if not match:
            continue
        name = match.group(1)
        values[name] = " ".join(expand(match.group(2), values).split())
    return values


def source_files(source: Path) -> tuple[list[str], list[str]]:
    values = makefile_vars((source / "Makefile").read_text(encoding="utf-8"))
    # The Makefile adds its own directory prefixes through addprefix
    # assignments, so these values are already repository-relative paths.
    files: list[str] = []
    for name in ("CORE_FILES", "LIB_FILES", "BROWSER_FILES"):
        paths = values[name].split()
        missing = [item for item in paths if not (source / item).is_file()]
        if missing:
            raise SystemExit(f"{name}: source file missing: {missing[0]}")
        files += paths
    flags = values["CLOSURE_FLAGS"].split()
    externs = re.search(r"--externs (\S+)", " ".join(flags))
    if externs and not (source / externs.group(1)).is_file():
        raise SystemExit(f"externs file missing: {externs.group(1)}")
    return files, flags


def mark_false_positive_secrets(out: Path) -> None:
    """Append Gitleaks' inline allow comment to the ATAPI sense-key assignments."""
    text = out.read_text(encoding="utf-8")
    lines = text.split("\n")
    marked = 0
    for index, line in enumerate(lines):
        if ALLOW_LINE_MARK in line and ALLOW_MARKER not in line:
            lines[index] = line + ALLOW_MARKER
            marked += 1
    if marked == 0:
        raise SystemExit(f"no line mentions {ALLOW_LINE_MARK!r}: the build changed shape")
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"marked {marked} line(s) for the Gitleaks generic-api-key false positive")


def find_java() -> str:
    java = shutil.which("java")
    if java:
        return java
    for candidate in sorted(Path("/workspace/.tools").glob("jdk-*/bin/java")):
        return str(candidate)
    raise SystemExit("java not found: install a JDK (the pinned compiler is a jar)")


def build(out: Path) -> None:
    # The compiler runs with cwd=source, so a relative output path would land
    # inside the extracted tree instead of where the caller asked.
    out = Path(out).expanduser().resolve()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    source_info = manifest["source"]
    tarball = download(source_info["tarball"], CACHE / "v64.tar.gz",
                       source_info["tarball_sha256"])
    jar = download(source_info["compiler_jar"], CACHE / "closure.jar",
                   source_info["compiler_jar_sha256"])
    with tempfile.TemporaryDirectory(prefix="cpu-worker-src-") as temp:
        with tarfile.open(tarball) as archive:
            archive.extractall(temp, filter="data")
        roots = [entry for entry in Path(temp).iterdir() if entry.is_dir()]
        if len(roots) != 1:
            raise SystemExit("unexpected tarball layout")
        source = roots[0]
        files, flags = source_files(source)
        # Same argument order as the Makefile recipe: the target's own flags come
        # after CLOSURE_FLAGS, and --jscomp_off there overrides the error flag.
        command = [find_java(), "-jar", str(jar), "--js_output_file", str(out), *flags,
                   *TARGET_ARGS]
        # Relative paths with cwd=source, exactly as the Makefile recipe runs.
        for name in files:
            command += ["--js", name]
        for name in ENTRY_FILES:
            path = source / name
            if not path.is_file():
                raise SystemExit(f"entry file missing: {name}")
            command += ["--js", name]
        out.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(command, cwd=source, capture_output=True, text=True)
        if result.returncode != 0:
            sys.stderr.write(result.stdout[-4000:] + result.stderr[-4000:])
            raise SystemExit(f"closure-compiler failed with {result.returncode}")
        mark_false_positive_secrets(out)
        print(result.stdout.strip().splitlines()[-1] if result.stdout.strip() else "compiled")


def manifest_value(manifest: dict, *keys: str) -> None:
    value = manifest
    for key in keys:
        value = value[key]
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="write the bundle here instead of checking it")
    parser.add_argument("--check", action="store_true",
                        help="rebuild and compare with site/vendor/cpu-worker.js")
    args = parser.parse_args()
    if not args.out and not args.check:
        parser.error("choose --out PATH or --check")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    expected_sha = manifest_value(manifest, "sha256")
    expected_bytes = manifest_value(manifest, "bytes")
    committed = VENDOR / manifest_value(manifest, "file")
    if not args.out:
        with tempfile.TemporaryDirectory(prefix="cpu-worker-out-") as temp:
            rebuilt = Path(temp) / "cpu-worker.js"
            build(rebuilt)
            actual = digest(rebuilt)
            size = rebuilt.stat().st_size
        if actual != expected_sha or size != expected_bytes:
            raise SystemExit(
                f"rebuilt worker differs from the manifest: {actual} ({size} B) "
                f"!= {expected_sha} ({expected_bytes} B)")
        committed_sha = digest(committed) if committed.is_file() else None
        if committed_sha != expected_sha:
            raise SystemExit(
                f"{committed} does not match the manifest: {committed_sha} != {expected_sha}")
        print(f"cpu-worker.js reproducible: {actual} ({size} bytes)")
        return
    build(args.out)
    actual = digest(args.out)
    print(f"{args.out}: {actual} ({args.out.stat().st_size} bytes)")
    if actual != expected_sha:
        print(f"note: manifest records {expected_sha}; update it only with new evidence")
    if committed.is_file():
        print(f"committed site/vendor/{committed.name}: {digest(committed)}")


if __name__ == "__main__":
    main()
