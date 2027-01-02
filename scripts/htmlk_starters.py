#!/usr/bin/env python3
"""Compiler-verified starter templates for a first HTML Kernel program.

A beginner or coding agent should not have to copy a snippet out of the
documentation and hope it is still valid. Every template here is a real
repository file under `examples/starters/` compiled by the one canonical typed
compiler for each target it declares. `htmlk new` copies the checked bytes
unchanged, so the first file someone edits already compiles, and a coding agent
can read the declared printed values instead of guessing them.

This module adds no grammar, parser, interpreter or relaxed validation.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import check_with_c  # noqa: E402
from compiler.language import MAX_SOURCE_BYTES  # noqa: E402

if __package__:  # imported as scripts.htmlk_starters (tests, libraries)
    from scripts.htmlk_report import UsageError
else:  # executed as scripts/htmlk.py or scripts/htmlk_starters.py
    from htmlk_report import UsageError

STARTER_DIR = ROOT / "examples" / "starters"
TARGETS = ("kernel", "linux", "user")
DEFAULT_TEMPLATE = "hello"
MAX_EXPECTED_VALUES = 64
TEMPLATE_ERROR = "HK004_TEMPLATE"
DESTINATION_ERROR = "HK006_DEST"


@dataclass(frozen=True)
class Starter:
    """One shipped template and the exact values it prints, in order."""

    id: str
    title: str
    summary: str
    targets: tuple[str, ...]
    expected: tuple[str, ...]

    @property
    def path(self) -> Path:
        return STARTER_DIR / f"{self.id}.html"


STARTERS: tuple[Starter, ...] = (
    Starter("hello", "Smallest program",
            "One value, one print, halt. Start here and change the value.",
            ("linux", "user"), ("42",)),
    Starter("count", "Counted loop",
            "A <repeat> body updates a variable and prints each step.",
            ("linux", "user"), ("1", "2", "3", "3")),
    Starter("choose", "If and else",
            "Branch on a comparison; score 72 becomes 82.",
            ("linux", "user"), ("82",)),
    Starter("total", "Array and for range",
            "Checked array, inclusive <for> range and a guarded sum.",
            ("linux", "user"), ("12",)),
    Starter("helper", "Function helper",
            "Define a <function> with one parameter and a return value, then call it.",
            ("linux", "user"), ("6",)),
    Starter("kernel", "Kernel entrypoint",
            "The <kernel><onboot> form; the same source also runs on Linux and Ring3.",
            ("kernel", "linux", "user"), ("3", "3", "3", "3")),
    Starter("stdlib", "Module import",
            "Import the @stdlib math module and call gcd_u64(84, 36).",
            ("linux", "user"), ("12",)),
)


def destination_error(error: OSError) -> UsageError:
    """A destination problem with the step the user can actually take next."""
    hint = ("Choose a new --out path; an existing file or symlink is never replaced."
            if isinstance(error, FileExistsError) else
            "Create the parent directory first; htmlk never creates directories.")
    return UsageError(DESTINATION_ERROR, str(error), hint)


def find(name: str) -> Starter:
    """Look up a template by id, or fail with the usable choices."""
    for starter in STARTERS:
        if starter.id == name:
            return starter
    raise UsageError(
        TEMPLATE_ERROR, f"unknown starter template {name!r}",
        "Available templates: " + ", ".join(s.id for s in STARTERS) + ".")


def read(starter: Starter) -> tuple[bytes, str]:
    """Read a shipped template exactly; symlinks and bad encodings fail closed."""
    path = starter.path
    if path.is_symlink():
        raise UsageError(TEMPLATE_ERROR,
                         f"starter template {starter.id!r} cannot be a symlink",
                         "Restore the canonical file under examples/starters/.")
    if not path.is_file():
        raise UsageError(TEMPLATE_ERROR,
                         f"missing starter template {starter.id!r}",
                         "Restore the canonical file under examples/starters/.")
    raw = path.read_bytes()
    if len(raw) > MAX_SOURCE_BYTES:
        raise UsageError(TEMPLATE_ERROR,
                         f"starter template {starter.id!r} exceeds the source limit",
                         "Keep shipped templates small.")
    return raw, raw.decode("utf-8", errors="strict")


def verify(starter: Starter, source: str | None = None) -> str:
    """Reject a template the canonical compiler does not accept for its targets."""
    text = read(starter)[1] if source is None else source
    for target in starter.targets:
        report, _ = check_with_c(text, target=target, file=str(starter.path))
        if not report["ok"]:
            code = report["diagnostics"][0]["code"]
            raise UsageError(
                TEMPLATE_ERROR,
                f"starter template {starter.id!r} does not compile for "
                f"{target} ({code})",
                "Fix the shipped template; never relax compiler validation to "
                "make a starter pass.")
    return text


def verify_all() -> None:
    for starter in STARTERS:
        verify(starter)


def catalog() -> dict:
    """Deterministic version-1 catalog for humans and coding agents."""
    entries = []
    for starter in STARTERS:
        raw = read(starter)[0]
        entries.append({
            "id": starter.id, "title": starter.title, "summary": starter.summary,
            "targets": list(starter.targets), "path": str(starter.path.relative_to(ROOT)),
            "source_bytes": len(raw), "source_sha256": sha256(raw).hexdigest(),
            "expected_values": list(starter.expected),
        })
    return {"schema_version": 1, "ok": True, "default": DEFAULT_TEMPLATE,
            "templates": entries}


def cli_command(*args: str) -> str:
    """A command that works from any directory (absolute repository script)."""
    return " ".join(("python3", str(ROOT / "scripts" / "htmlk.py"), *args))


def render_catalog(document: dict) -> str:
    """Short human listing with the values each template prints."""
    width = max(len(entry["id"]) for entry in document["templates"])
    lines = [f"Compiler-verified starter templates ({STARTER_DIR.relative_to(ROOT)}):"]
    for entry in document["templates"]:
        targets = ", ".join(entry["targets"])
        values = " ".join(entry["expected_values"])
        lines.append(f"  {entry['id']:<{width}}  {entry['title']:<22} "
                     f"[{targets}] prints: {values}")
    lines.append("Create one: " + cli_command(
        "new", document["default"], "--out", document["default"] + ".html"))
    lines.append("Checking a template with the real compiler is not a QEMU boot "
                 "or a measured usability study.")
    return "\n".join(lines)


def next_commands(out: Path, starter: Starter) -> dict:
    """Exact commands this created file can use; no claim of a native boot."""
    primary = "linux" if "linux" in starter.targets else starter.targets[0]
    commands = {
        "check": cli_command("check", str(out), "--target", primary),
        "run": cli_command("run", str(out)),
    }
    if "user" in starter.targets:
        commands["build"] = cli_command("build", str(out),
                                        "--target", "user", "--out", "app.hke")
    elif "linux" in starter.targets:
        commands["build"] = cli_command("build", str(out),
                                        "--target", "linux", "--out", "app.elf")
    if "kernel" in starter.targets:
        commands["kernel_note"] = ("kernel ISO: scripts/build_boot.py; "
                                   "htmlk.py never builds or runs a kernel")
    return commands


def render_created(out: Path, starter: Starter, digest: str, size: int) -> str:
    commands = next_commands(out, starter)
    lines = [f"Created {out} from starter {starter.id!r} "
             f"({', '.join(starter.targets)}, {size} bytes, sha256 {digest[:16]}…)"]
    lines.append("It already compiles for: " + ", ".join(starter.targets) +
                 "; expected printed values: " + " ".join(starter.expected))
    lines.append("Next:")
    for name, command in commands.items():
        if name.endswith("_note"):
            lines.append(f"  note:  {command}")
        else:
            lines.append(f"  {name + ':':<7}{command}")
    return "\n".join(lines)


def json_catalog() -> str:
    return json.dumps(catalog(), ensure_ascii=False, sort_keys=True)
