#!/usr/bin/env python3
"""Check real HTML Kernel language files for humans or coding agents.

Examples:
  python3 scripts/htmlk_check.py examples/human-agent-hello.html --target user
  python3 scripts/htmlk_check.py - --target linux --format json < source.html

No output image or executable is created by this command.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.diagnostics import brief, check, describe, render_brief  # noqa: E402
from compiler import modules  # noqa: E402
from compiler.language import source_size_limit  # noqa: E402

if __package__:  # imported as scripts.htmlk_check (tests, formatting)
    from scripts.htmlk_report import failure_report, render_human
else:  # executed as scripts/htmlk_check.py
    from htmlk_report import failure_report, render_human


def read_source(path: str, target: str = "kernel") -> str:
    limit = source_size_limit(target)  # 8 MiB on Linux, 128 KiB elsewhere
    too_big = f"line 1, column 1: source exceeds {limit} bytes"
    if path == "-":
        data = sys.stdin.buffer.read(limit + 1)
    else:
        file = Path(path)
        if file.is_symlink():
            raise ValueError("source cannot be a symlink")
        if not file.is_file():
            raise OSError("source is not an existing regular file")
        if file.stat().st_size > limit:
            raise ValueError(too_big)
        data = file.read_bytes()
    if len(data) > limit:
        raise ValueError(too_big)
    if data.startswith(modules.UTF8_BOM_BYTES):
        # Valid UTF-8, but the invisible BOM is not HTMLK source; say so
        # instead of letting the parser call it stray text at 1:1.
        raise ValueError("line 1, column 1: " + modules.BOM_MESSAGE)
    return data.decode("utf-8", errors="strict")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", help="UTF-8 HTML Kernel source file; '-' reads stdin")
    parser.add_argument("--target", choices=("kernel", "linux", "user"), default="linux",
                        help="Check the same language for Linux, kernel, or native Ring3")
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="Human error snippets or stable machine-readable JSON v1")
    parser.add_argument("--json", action="store_true", help="Alias for --format json")
    parser.add_argument("--describe", action="store_true",
                        help="Print supported tags/attributes/limits for humans or agents")
    parser.add_argument("--brief", action="store_true",
                        help="Print the short pre-flight sheet: limits, capabilities "
                             "(bytes, <read>, <input>, <print> newline) and three "
                             "patterns inside them")
    args = parser.parse_args()
    fmt = "json" if args.json else args.format
    if args.brief:
        sheet = brief()
        if fmt == "json":
            print(json.dumps(sheet, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
        else:
            print(render_brief(sheet))
        return 0
    if args.describe:
        schema = describe()
        if fmt == "json":
            print(json.dumps(schema, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
        else:
            print("HTML Kernel Language (strict HTML-shaped, native compiled subset)")
            print("Targets: " + ", ".join(schema["supported_targets"]))
            print("Example: " + schema["example"])
            inside_function = "/".join(
                schema["capabilities"]["print"]["inside_function_forms"])
            for tag, entry in schema["tags"].items():
                suffix = ""
                if tag == "print":
                    suffix = (f"; inside <function> only {inside_function}: "
                              '<print value="buf" length="n"/>; text/numeric '
                              "<print> belong in <main>/<onboot>")
                print(f"  <{tag}> under {', '.join(entry['parents'])}; "
                      f"required {', '.join(entry['required_attributes']) or '(none)'}{suffix}")
            for tag, entry in schema["declarations"].items():
                print(f"  <{tag} {' '.join(a + '=\"...\"' for a in entry['attributes'])}/> "
                      "resolved before parsing under "
                      f"{', '.join(entry['parents'])}")
            aliases = ", ".join(f"<{alias}>=<{tag}>"
                                for alias, tag in schema["tag_aliases"].items())
            print("Alias spellings: " + aliases)
            print("Run --describe --json for all attributes, types and size limits.")
        return 0
    if args.input is None:
        parser.error("input is required unless --describe is supplied")
    readable: str | None = None
    try:
        readable = read_source(args.input, args.target)
    except (OSError, UnicodeError, ValueError) as error:
        report = failure_report(None, target=args.target, file=args.input, error=error)
    else:
        report = check(readable, target=args.target, file=args.input)
    if fmt == "json":
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    elif report["ok"] and report.get("kind") == "module":
        print(f"OK {args.input} [{args.target}] — module fragment valid; "
              "checked inside a synthetic entrypoint")
    elif report["ok"]:
        print(f"OK {args.input} [{args.target}] — source valid; generated C checked in memory")
    else:
        display = readable
        if report.get("file") and report["file"] != args.input:
            display = modules.source_text(report["file"]) or readable
        print(render_human(report, display), file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
