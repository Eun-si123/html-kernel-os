#!/usr/bin/env python3
"""One version-1 failure report and one human renderer for every htmlk command.

`check`, `run`, `build`, `bundle`, `new` and `starters` all report a failure
through this module, so a beginner sees the same `file:line:column`, source
line, caret and hint whichever command failed, and a coding agent parses the
same JSON keys. This is a presentation layer only: it never reparses, repairs,
relaxes or executes source, and it does not invent a position the canonical
compiler did not supply.
"""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import Diagnostic, diagnostic_from  # noqa: E402


class UsageError(ValueError):
    """A command/template misuse with a stable code an agent can branch on."""

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint


TOOLCHAIN_ERROR = "HK310_TOOLCHAIN"


def toolchain_error(tool: str) -> UsageError:
    """A missing host tool is not a source problem; say which tool and why."""
    return UsageError(
        TOOLCHAIN_ERROR,
        f"required host tool {tool!r} is not installed or not on PATH",
        "Building or running without `--native` goes through generated C, which "
        "needs the x86-64 C toolchain (gcc, ld, readelf). `--native` emits "
        "machine code in this repository and needs no host toolchain, and "
        "checking or describing source never needs one.")


def diagnostic_for(error: Exception, *, source: str | None = None,
                   target: str | None = None) -> Diagnostic:
    """The one diagnostic a failing command reports.

    `source` and `target` let context-aware hints name what the reader wrote
    (a typo close to a declared name, the tag on that line), exactly as
    `check` does; callers that do not have the source keep the old defaults.
    """
    if isinstance(error, UsageError):
        return Diagnostic("error", error.code, str(error), None, None, error.hint)
    return diagnostic_from(error, source=source, target=target)


def source_digest(source: str | None) -> str | None:
    """SHA-256 of the checked source bytes, or None when no source was read."""
    return None if source is None else sha256(source.encode("utf-8")).hexdigest()


def failure_report(source: str | None, *, target: str | None, file: str | None,
                   error: Exception) -> dict[str, Any]:
    """The exact `check --json` document shape, shared by every failing command.

    A module diagnostic reports the file it is actually about, so `file` in the
    document and the `file:line:column` a reader opens both name that file.
    """
    # Only read context hints from this source while the error's line and
    # column still refer to it (an imported module reports its own file).
    context_source = (source if getattr(error, "file", None) in (None, file)
                      else None)
    return {
        "schema_version": 1, "ok": False,
        "file": getattr(error, "file", None) or file, "target": target,
        "source_sha256": source_digest(source), "generated_c_sha256": None,
        "diagnostics": [asdict(diagnostic_for(
            error, source=context_source, target=target))],
    }


def display_source(error: Exception, fallback: str | None) -> str | None:
    """The text a caret must be drawn in: the module's own bytes if known."""
    return getattr(error, "source_text", None) or fallback


def render_human(report: dict[str, Any], source: str | None) -> str:
    """Human text: location, source line, caret and hint, one diagnostic each."""
    text_lines = source.splitlines() if source is not None else []
    rendered: list[str] = []
    for diagnostic in report["diagnostics"]:
        line = diagnostic["line"]
        column = diagnostic["column"]
        if line is not None and column is not None:
            where = (f"{report['file']}:{line}:{column}" if report.get("file")
                     else f"line {line}, column {column}")
        else:
            where = report.get("file") or ""
        head = f"error {diagnostic['code']}: {diagnostic['message']}"
        rendered.append(f"{where}: {head}" if where else head)
        if (line is not None and column is not None
                and 1 <= line <= len(text_lines)):
            rendered.append(f"  {line:4d} | {text_lines[line - 1]}")
            rendered.append(f"       | {' ' * min(max(column - 1, 0), 200)}^")
        if diagnostic["hint"]:
            rendered.append(f"  hint: {diagnostic['hint']}")
    return "\n".join(rendered)
