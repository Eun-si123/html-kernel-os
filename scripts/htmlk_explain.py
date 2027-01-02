#!/usr/bin/env python3
"""The HTMLK error catalog: what every diagnostic code means, with a fixed example.

`htmlk explain <CODE>` answers the question a beginner and a coding agent both
ask first: *what does this code mean, and what exactly do I write instead?*
Each catalog entry carries

  * a plain-language meaning and the situations that produce it,
  * a minimal failing example and a minimal fixed example,
  * the exact code, line, column and hint the failing example produces,
  * related codes and the document that explains the rule.

This module adds no grammar, parser, interpreter or relaxed validation. Every
example is checked against the one canonical compiler by
`tests/test_htmlk_explain.py` (which CI runs): the failing example must produce
that entry's code with the recorded position and hint, and the fixed example
must compile cleanly (or, for a command/tooling code, be accepted by the exact
command in the entry). A catalog that drifts from the compiler therefore fails
CI instead of teaching a wrong fix.

Codes are grouped by what the reader has to change:

  input    the file or path passed to the tool
  language the HTMLK source itself
  target   the target-specific output contract
  tooling  the command, its arguments, or the host toolchain
  editor   the editor protocol connection

Runtime failure markers (`HTMLK_DIVIDE_BY_ZERO`, `HTMLK_ARRAY_BOUNDS`,
`HTMLK_STACK_OVERFLOW`, `HTMLK_INPUT_ERROR: EOF|MISSING_ARG|INVALID_TOKEN|OUT_OF_RANGE`)
are not compile-time codes: they are the stderr lines a compiled program writes
when it traps. They are explained from `compiler.diagnostics.RUNTIME_FAILURES`,
the same table `describe --json` publishes as `capabilities.runtime_failures`,
and render as `kind: "runtime_failure"` documents. Every runtime row is
verified by executing a witness program on generated C and `--native` in
`tests/test_runtime_failures.py` (kernel/QEMU exit values are documentation
evidence only, marked `kernel_evidence: "docs"`).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from difflib import get_close_matches
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import check, runtime_failures  # noqa: E402
from compiler import modules  # noqa: E402
from compiler.language import (  # noqa: E402
    MAX_ELSEIF_CLAUSES, MAX_LINUX_SWITCH_CASES, MAX_SWITCH_CASES)

if __package__:  # imported as scripts.htmlk_explain (tests, libraries)
    from scripts.htmlk_report import (UsageError, failure_report, render_human,
                                      toolchain_error)
else:  # executed as scripts/htmlk_explain.py or dispatched from scripts/htmlk.py
    from htmlk_report import (UsageError, failure_report, render_human,
                              toolchain_error)

SCHEMA_VERSION = 1
EXPLAIN_ERROR = "HK005_EXPLAIN"
CATEGORIES = ("input", "language", "target", "tooling", "editor")
CHECK_COMMAND = "python3 scripts/htmlk_check.py"
HTMLK_COMMAND = "python3 scripts/htmlk.py"



def _module_chain(count: int) -> tuple[tuple[str, str], ...]:
    """Return ``count`` modules where each imports the next (the last none)."""
    files = []
    for index in range(count):
        body = (f'<import path="./m{index + 1}.html"/>\n'
                if index + 1 < count else "")
        body += (f'<function name="f{index}" params="x:u64" returns="u64">\n'
                 '  <return value="x"/>\n</function>\n')
        files.append((f"lib/m{index}.html", body))
    return tuple(files)

@dataclass(frozen=True)
class Observed:
    """What the failing example really produces, recorded from the compiler.

    `line`/`column` are 1-based source positions, or None when the diagnostic is
    document-level (the compiler supplied no position). `hint` is the hint the
    terminal shows for that exact source.
    """

    code: str
    line: int | None = None
    column: int | None = None
    hint: str | None = None


@dataclass(frozen=True)
class Example:
    """One reproducible example.

    kind:
      source      HTMLK text compiled by the canonical compiler for `target`
      module      an application plus the module files it imports, checked by
                  `htmlk check` on the saved file (the only way a relative
                  import can be resolved)
      bytes       raw file bytes (`bytes_hex`) read by `htmlk check`
      command     a `htmlk` command whose result is the evidence
      python      an in-process API call whose refusal is the evidence
      protocol    a bounded editor (LSP) exchange
    """

    kind: str
    description: str
    target: str | None = None
    source: str | None = None
    modules: tuple[tuple[str, str], ...] = ()  # (relative path, text) for kind=module
    bytes_hex: str | None = None
    command: str | None = None
    produces: Observed | None = None
    accepts: str | None = None  # what acceptance looks like for non-source kinds


@dataclass(frozen=True)
class Entry:
    code: str
    title: str
    category: str
    meaning: str
    causes: tuple[str, ...]
    fix: str
    failing: Example
    fixed: Example
    related: tuple[str, ...] = ()
    docs: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuntimeFailure:
    """One row of compiler.diagnostics.RUNTIME_FAILURES: a runtime stderr marker."""

    marker: str
    title: str
    exit_code: int
    kernel_exit: int | None
    kernel_evidence: str | None
    evidence: str
    causes: tuple[str, ...]
    fix: str
    related_hk: tuple[str, ...]
    docs: tuple[str, ...]
    variants: tuple[str, ...] = ()


EXPLAIN_DOC = "docs/LANGUAGE_HUMAN_AGENT.md#m2-ux18-error-catalog-htmlk-explain-issue-104"
SYNTAX_DOC = "docs/M2_SYNTAX_BOUNDARY.md"


CATALOG: tuple[Entry, ...] = (
    Entry(
        code="HK002_UTF8",
        title="The source file is not valid UTF-8",
        category="input",
        meaning=(
            "HTMLK source is read as UTF-8 and nothing is guessed. A file saved "
            "in another encoding is refused before parsing, so the compiler never "
            "silently builds different text than the one you see."),
        causes=("the editor saved the file as Latin-1, CP949 or EUC-KR",
                "text pasted from a document or attachment carried non-UTF-8 bytes",
                "a binary file was given a .html name"),
        fix=("Reopen the file and save it as UTF-8. Non-ASCII text belongs inside "
             "<print> text or a comment, and is written as UTF-8 bytes there too."),
        failing=Example(
            kind="bytes",
            description=("This program saved as Latin-1: the byte 0xE9 stands for "
                         "'e-acute' instead of the two UTF-8 bytes 0xC3 0xA9."),
            bytes_hex=(b'<program>\n  <main>\n    <print>caf\xe9</print>\n'
                       b'    <halt/>\n  </main>\n</program>\n').hex(),
            command=CHECK_COMMAND + " latin1.html",
            produces=Observed("HK002_UTF8")),
        fixed=Example(
            kind="bytes",
            description="The same program saved as UTF-8 ('e-acute' is 0xC3 0xA9).",
            bytes_hex=(b'<program>\n  <main>\n    <print>caf\xc3\xa9</print>\n'
                       b'    <halt/>\n  </main>\n</program>\n').hex(),
            command=CHECK_COMMAND + " utf8.html",
            accepts="the source is valid UTF-8 and compiles for the checked target"),
        related=("HK003_FILE",),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK003_FILE",
        title="The source file is missing, unreadable or a symlink",
        category="input",
        meaning=(
            "Every command that reads source requires an existing regular file "
            "that is not a symlink. A wrong path, a directory or a link is "
            "reported instead of being followed or treated as empty source."),
        causes=("a typo or wrong working directory in the path",
                "the file was moved, renamed or deleted",
                "a directory or a symlink was passed instead of the real file"),
        fix=("Pass the real file path. `htmlk new hello --out hello.html` writes "
             "a first file that already compiles; `htmlk check hello.html` then "
             "checks that same path."),
        failing=Example(
            kind="command",
            description="The path does not name an existing regular file.",
            command=CHECK_COMMAND + " helloo.html",
            produces=Observed("HK003_FILE")),
        fixed=Example(
            kind="command",
            description="Create the starter file and check that exact path.",
            command=HTMLK_COMMAND + " new hello --out hello.html",
            accepts="the file is created and the same path checks cleanly"),
        related=("HK002_UTF8", "HK004_TEMPLATE", "HK006_DEST"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK004_TEMPLATE",
        title="Unknown starter template",
        category="tooling",
        meaning=(
            "`htmlk new` only copies the templates shipped under "
            "examples/starters/. An unknown id, or a shipped template that no "
            "longer compiles for a target it declares, is refused; the template "
            "is never repaired by loosening compiler validation."),
        causes=("a misspelled template id such as 'prnit'",
                "a template was renamed or removed from examples/starters/",
                "a shipped template stopped compiling after a compiler change"),
        fix="Run `python3 scripts/htmlk.py starters` and use one of the listed ids.",
        failing=Example(
            kind="command",
            description="An unknown template id.",
            command=HTMLK_COMMAND + " new prnit --out first.html",
            produces=Observed("HK004_TEMPLATE")),
        fixed=Example(
            kind="command",
            description="A shipped template that is compiled before it is copied.",
            command=HTMLK_COMMAND + " new hello --out first.html",
            accepts="the file is created byte-for-byte from the checked template"),
        related=("HK006_DEST", "HK003_FILE", "HK005_EXPLAIN"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK005_EXPLAIN",
        title="Unknown diagnostic code",
        category="tooling",
        meaning=(
            "`htmlk explain` knows the compile-time codes in this catalog and "
            "the runtime failure markers in compiler.diagnostics.RUNTIME_FAILURES. "
            "An unknown token is refused with the closest known codes, so an "
            "agent does not receive an invented explanation."),
        causes=("a code that does not exist, such as HK999",
                "a truncated code such as HK1 or HK10",
                "a code misspelled without 'HK', and not a runtime marker such as "
                "HTMLK_ARRAY_BOUNDS"),
        fix=("Run `python3 scripts/htmlk.py explain --list` and pass one of those "
             "codes. A prefix such as HK101, hk102 or HK210 also resolves, and a "
             "runtime failure marker resolves when written as it appears on "
             "stderr: HTMLK_ARRAY_BOUNDS, HTMLK_ARRAY_BOUNDS/66 or "
             "HTMLK_INPUT_ERROR: EOF."),
        failing=Example(
            kind="command",
            description="A code that is not in the catalog.",
            command=HTMLK_COMMAND + " explain HK999",
            produces=Observed("HK005_EXPLAIN")),
        fixed=Example(
            kind="command",
            description="List the real codes, then explain one of them.",
            command=HTMLK_COMMAND + " explain --list",
            accepts="the catalog listing is printed and exits 0"),
        related=("HK100_COMPILE", "HK310_TOOLCHAIN"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK006_DEST",
        title="The destination is taken or its directory is missing",
        category="tooling",
        meaning=(
            "`htmlk new` never replaces an existing file or writes through a "
            "symlink, and never creates a missing parent directory. The output "
            "is only published after the whole build or copy succeeds."),
        causes=("the --out path already exists",
                "--out points at a symlink",
                "the parent directory of --out does not exist"),
        fix=("Choose a new --out path in an existing directory, or move the old "
             "file yourself and re-run the command."),
        failing=Example(
            kind="command",
            description="The destination already exists and is never overwritten.",
            command=HTMLK_COMMAND + " new hello --out existing.html",
            produces=Observed("HK006_DEST")),
        fixed=Example(
            kind="command",
            description="A destination that does not exist yet.",
            command=HTMLK_COMMAND + " new hello --out new-file.html",
            accepts="the new file is created and no existing file changes"),
        related=("HK004_TEMPLATE", "HK009_FMT_WRITE"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK007_FMT",
        title="`htmlk fmt` was asked for contradictory modes",
        category="tooling",
        meaning=(
            "The formatter has one meaning per invocation: one preview to "
            "standard output, `--check` over files, or `--write` over files. "
            "Combinations that would make the result ambiguous are refused "
            "before any file is read or written."),
        causes=("preview of several files without --json",
                "--fragment together with --target",
                "standard input with --check or --write"),
        fix=("Pick one mode for the files you mean. Use --write to format several "
             "files, --check to test them, and one file at a time for preview."),
        failing=Example(
            kind="command",
            description="--fragment and --target ask for opposite checks.",
            command=HTMLK_COMMAND + " fmt --fragment --target linux hello.html",
            produces=Observed("HK007_FMT")),
        fixed=Example(
            kind="command",
            description="One file, one mode: report whether it is already canonical.",
            command=HTMLK_COMMAND + " fmt --check hello.html",
            accepts="the file is already canonical, so nothing is written"),
        related=("HK008_FMT_EQUIV", "HK009_FMT_WRITE"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK008_FMT_EQUIV",
        title="The formatter refused because layout could change meaning",
        category="tooling",
        meaning=(
            "Before printing anything, `htmlk fmt` proves that its layout "
            "reparses to the identical typed tree, byte-identical generated C "
            "for every accepting target, and is idempotent. If that proof fails, "
            "the formatter refuses and calls it a formatter defect: the file is "
            "not changed and the source is not blamed."),
        causes=("a formatter regression in the canonical layout",
                "a source form the tokenizer can render but the parser reads differently",
                "output that is not stable when formatted a second time"),
        fix=("Nothing is wrong with your source. Keep it unformatted, and report "
             "the source in an Issue; the formatter must be fixed, not the "
             "language relaxed."),
        failing=Example(
            kind="python",
            description=("A layout that reparses with a changed value: the guard "
                         "refuses it as a formatter defect."),
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n',
            produces=Observed("HK008_FMT_EQUIV")),
        fixed=Example(
            kind="python",
            description="The real formatter on the same source is accepted.",
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n',
            accepts="the formatted text has the same tree, IR and generated C"),
        related=("HK007_FMT", "HK009_FMT_WRITE"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK009_FMT_WRITE",
        title="The formatter refused to write that file",
        category="tooling",
        meaning=(
            "`htmlk fmt --write` replaces one regular file atomically and only if "
            "it is still the exact file that was read. The final write step "
            "refuses a symlink, a directory, a missing file and a file edited in "
            "the meantime, so no other file is ever overwritten through a link. "
            "A symlink passed as the source file is already refused earlier, as "
            "HK003_FILE."),
        causes=("a link or directory appears between reading and writing the file",
                "the file was swapped for another file after it was read",
                "another process edited the file while it was being formatted"),
        fix=("Format the real file path instead of a link. If the file changed, "
             "read it again and re-run `htmlk fmt --write`; nothing was "
             "overwritten."),
        failing=Example(
            kind="python",
            description=("The write step is handed a symlink: it refuses and "
                         "leaves the link and its target untouched."),
            produces=Observed("HK009_FMT_WRITE")),
        fixed=Example(
            kind="python",
            description="The same content written to the regular file it was read from.",
            accepts="the file is replaced atomically with the canonical layout"),
        related=("HK006_DEST", "HK008_FMT_EQUIV"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK100_COMPILE",
        title="The source was rejected without a more specific code",
        category="language",
        meaning=(
            "The canonical compiler rejected this source, but the failure is not "
            "one of the classified categories, so the generic code is used. The "
            "message names the exact rule that failed and the line/column points "
            "at it, so read the message rather than the code."),
        causes=("a statement after <halt/>",
                "a <print> with neither a value nor printable text",
                "mixing direct statements with <main> or <function>",
                "an undefined variable or array",
                "mixing two integer types without an explicit conversion",
                "a decimal bound outside its range, such as times=\"65\""),
        fix=("Read the message and caret from `htmlk check`: they name the rule. "
             "Common shapes are shown below; the specific code for a classified "
             "problem (tag, attribute, expression, type, limit) is listed in "
             "`python3 scripts/htmlk.py explain --list`."),
        failing=Example(
            kind="source",
            description="A statement after <halt/> is unreachable and rejected.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '    <print value="7"/>\n  </main>\n</program>\n',
            produces=Observed("HK100_COMPILE", 5, 5,
                              None)),
        fixed=Example(
            kind="source",
            description="Print before the single final <halt/>.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n'),
        related=("HK101_TAG", "HK102_ATTRS", "HK201_EXPR", "HK202_TYPE",
                 "HK301_BOUNDS"),
        docs=(EXPLAIN_DOC, SYNTAX_DOC)),
    Entry(
        code="HK101_TAG",
        title="A tag is unknown or not allowed under its parent",
        category="language",
        meaning=(
            "The language is a strict subset of HTML-shaped tags. A tag must be "
            "spelled exactly as documented and must appear under one of its "
            "documented parents."),
        causes=("a misspelled tag such as <prnit> for <print>",
                "a real tag in a parent that does not allow it, such as <print> "
                "directly under <kernel>",
                "browser HTML such as <div>, <script> or <body>"),
        fix=("Use a documented tag under a documented parent. `htmlk describe` "
             "lists every tag, its parents and its attributes."),
        failing=Example(
            kind="source",
            description="<prnit> is not a tag; the typo hint names <print>.",
            target="linux",
            source='<program>\n  <main>\n    <prnit value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n',
            produces=Observed("HK101_TAG", 3, 5, "Did you mean <print>?")),
        fixed=Example(
            kind="source",
            description="The documented <print> tag.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n'),
        related=("HK102_ATTRS", "HK103_NESTING", "HK105_TEXT"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK102_ATTRS",
        title="An attribute is unknown, missing or has no value",
        category="language",
        meaning=(
            "Each tag accepts a fixed set of attributes. Unknown names, required "
            "names that are absent, and bare names with no value are all refused "
            "by the same code, and the message lists what is unknown and missing."),
        causes=("an invented attribute such as colour=\"red\" on <print>",
                "a required attribute left out, such as name on <let>",
                "a bare attribute written as <print value> with no value"),
        fix=("Write every attribute as name=\"value\" and use only the documented "
             "names for that tag; the hint lists them."),
        failing=Example(
            kind="source",
            description="<print> accepts value, length, newline and stream only; colour is unknown.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42" colour="red"/>\n'
                   '    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK102_ATTRS", 3, 5,
                              'Allowed attributes: length, newline, offset, stream, value. Use documented '
                              'names and quoted values; value semantics are target-specific.')),
        fixed=Example(
            kind="source",
            description="Only the documented attribute.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n'),
        related=("HK101_TAG", "HK201_EXPR"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK103_NESTING",
        title="A tag is closed out of order or left open",
        category="language",
        meaning=(
            "Elements nest and close in reverse order. A closing tag that does "
            "not match the open element, and a root or entry element left open, "
            "are refused with the position of the offending tag."),
        causes=("a missing </if>, </repeat> or </while>",
                "closing the outer element before the inner one",
                "a self-closing element written as an opening tag, such as "
                "<print value=\"42\">"),
        fix=("Close each element in reverse opening order, or write an empty "
             "element as <tag/>. `htmlk fmt` shows the canonical nesting."),
        failing=Example(
            kind="source",
            description="</main> arrives while <if> is still open.",
            target="linux",
            source='<program>\n  <main>\n    <if test="1 &lt; 2">\n'
                   '      <print value="42"/>\n  </main>\n</program>\n',
            produces=Observed("HK103_NESTING", 5, 3,
                              "Close each tag in reverse opening order; use <halt/> "
                              "for empty tags.")),
        fixed=Example(
            kind="source",
            description="The <if> is closed before </main>.",
            target="linux",
            source='<program>\n  <main>\n    <if test="1 &lt; 2">\n'
                   '      <print value="42"/>\n    </if>\n  </main>\n</program>\n'),
        related=("HK101_TAG", "HK105_TEXT"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK104_ARCH",
        title="The root declares an architecture other than x86_64",
        category="language",
        meaning=(
            "The only target architecture is x86-64. A root element that names "
            "another arch is refused at its own position, and the message says "
            "which arch was written."),
        causes=("arch=\"arm64\", arch=\"aarch64\" or arch=\"riscv64\"",
                "a copied root from another project",
                "a misspelled value such as arch=\"x86-64\" (the value is x86_64)"),
        fix=("Write <kernel arch=\"x86_64\"> or <program arch=\"x86_64\">, or leave "
             "arch out of <kernel> and <program>, where x86_64 is the default."),
        failing=Example(
            kind="source",
            description="The root names another architecture.",
            target="linux",
            source='<kernel arch="arm64">\n  <onboot>\n    <print value="42"/>\n'
                   '    <halt/>\n  </onboot>\n</kernel>\n',
            produces=Observed("HK104_ARCH", 1, 1,
                              'Start with <kernel arch="x86_64">.')),
        fixed=Example(
            kind="source",
            description="The supported architecture.",
            target="kernel",
            source='<kernel arch="x86_64">\n  <onboot>\n    <print value="42"/>\n'
                   '    <halt/>\n  </onboot>\n</kernel>\n'),
        related=("HK106_DOCUMENT", "HK211_TARGET"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK105_TEXT",
        title="Loose text outside <print>",
        category="language",
        meaning=(
            "This is not browser HTML: text has no meaning except as the payload "
            "of a <print>. Text between statements is refused instead of being "
            "dropped or rendered."),
        causes=("prose left between statements while editing",
                "text written directly in <main> or <onboot>",
                "a sentence placed outside a <print> element"),
        fix="Move the text inside <print>...</print>, or delete it.",
        failing=Example(
            kind="source",
            description="'hello' sits between statements.",
            target="linux",
            source='<program>\n  <main>\n    hello\n    <print value="42"/>\n'
                   '    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK105_TEXT", 2, 9,
                              "Place printable text inside <print>...</print>.")),
        fixed=Example(
            kind="source",
            description="The text is the body of a <print>.",
            target="linux",
            source='<program>\n  <main>\n    <print>hello</print>\n    <halt/>\n'
                   '  </main>\n</program>\n'),
        related=("HK101_TAG", "HK107_COMMENT"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK106_DOCUMENT",
        title="Browser document declarations are not HTMLK",
        category="language",
        meaning=(
            "A DOCTYPE or processing instruction asks for browser HTML "
            "semantics that this language does not have. Source starts directly "
            "with <kernel> or <program>."),
        causes=("<!DOCTYPE html> copied from a web page",
                ("a <?xml ... ?> or other processing instruction at the top of "
                 "the file")),
        fix=("Delete the declaration and start with <kernel arch=\"x86_64\"> or "
             "<program>."),
        failing=Example(
            kind="source",
            description="The file starts like browser HTML.",
            target="linux",
            source='<!DOCTYPE html>\n<program>\n  <main>\n    <print value="42"/>\n'
                   '    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK106_DOCUMENT", 1, 1,
                              "This is not browser HTML: remove the DOCTYPE or "
                              "processing instruction and start with <kernel> or "
                              "<program>.")),
        fixed=Example(
            kind="source",
            description="Source starts at the root element.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                   '  </main>\n</program>\n'),
        related=("HK104_ARCH", "HK101_TAG"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK107_COMMENT",
        title="A comment is unfinished or placed inside <print>",
        category="language",
        meaning=(
            "Comments are allowed between statements and must be complete. A "
            "comment may never sit inside <print>, because its bytes are part of "
            "the printed payload."),
        causes=("'<!--' without a closing '-->'",
                ("a comment inside a <print> element")),
        fix=("Close every comment with '-->' and move it between statements. "
             "`htmlk fmt` refuses to guess where an unfinished comment ends."),
        failing=Example(
            kind="source",
            description="The comment is never closed.",
            target="linux",
            source='<program>\n  <main>\n    <!-- unfinished\n'
                   '    <print value="42"/>\n    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK107_COMMENT", 3, 5,
                              "Close every comment with -->; comments may sit "
                              "between statements but never inside <print>.")),
        fixed=Example(
            kind="source",
            description="A complete comment between statements.",
            target="linux",
            source='<program>\n  <main>\n    <!-- finished -->\n'
                   '    <print value="42"/>\n    <halt/>\n  </main>\n</program>\n'),
        related=("HK105_TEXT", "HK103_NESTING"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK108_CHAIN",
        title="A flat <elseif> branch chain is placed wrong",
        category="language",
        meaning=(
            "A branch element is read from the nearest preceding branch in the "
            "same block. <elseif> takes two forms: the inner form writes it "
            "inside the <if> (or <elseif>) branch before </if> as a final clause "
            "matching <else>, and the sibling form continues a </if>, </elseif> "
            "or </elif> directly before it at the same level; an <else> closes "
            "either branch. Placement is checked before the chain is lowered "
            "into the same tree as nested <else><if>, so a branch can never "
            "attach itself to the wrong <if>. Mixing the inner and sibling forms "
            "in one chain is refused."),
        causes=("an <elseif> with no <if> or <elseif> directly before it",
                "a statement after an inner <elseif>/<else> inside its <if>",
                "an <elseif> after the <else> that closed that branch",
                "a second <else> for the same branch",
                "mixing inner <elseif>/<else> with a sibling <elseif>/<else> after </if>",
                "an <else> with no <if> or <elseif> directly before it"),
        fix=("Write every clause inside one <if>...</if> (preferred, matching "
             "<else>), or write <if test=\"...\">...</if> and <elseif "
             "test=\"...\">...</elseif> as siblings at the same level; at most one "
             "final <else>. Do not mix the two forms in one chain; `htmlk fmt` "
             "keeps the form you wrote."),
        failing=Example(
            kind="source",
            description="<elseif> is a sibling of <print>, not of an <if>.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n'
                   '    <elseif test="1 == 1">\n      <print value="7"/>\n'
                   '    </elseif>\n    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK108_CHAIN", 4, 5,
                              'Write <elseif test="..."> (or <elif>) either '
                              'inside its <if> as the final clauses matching '
                              '<else> (<if>...<elseif>...</elseif><else>'
                              '...</else></if>, preferred) or directly after the '
                              '</if> or </elseif> it continues at the same '
                              'level (<if>...</if><elseif>...</elseif><else>'
                              '...</else>), with at most one final <else>. Do not '
                              'mix the inner and sibling forms in one chain.')),
        fixed=Example(
            kind="source",
            description="The <elseif> directly follows the </if> it continues.",
            target="linux",
            source='<program>\n  <main>\n    <if test="1 == 2">\n'
                   '      <print value="42"/>\n    </if>\n'
                   '    <elseif test="1 == 1">\n      <print value="7"/>\n'
                   '    </elseif>\n    <halt/>\n  </main>\n</program>\n'),
        related=("HK101_TAG", "HK103_NESTING", "HK201_EXPR"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK110_SWITCH",
        title="A <switch> is malformed or placed wrongly",
        category="language",
        meaning=(
            "A <switch expr=\"...\"> reads one subject and runs the first <case "
            "whose literal value equals it, or the final <default>. The parser "
            "lowers the switch into the same <if>/<else> tree the language "
            "already had, and checks its shape before lowering: one value per "
            "case, at most one <default> and it last, and no more cases than "
            "that lowered branch tree can carry. A case value is an integer "
            "literal, never an expression, exactly as C requires a constant "
            "expression and Zig a comptime-known prong."),
        causes=("two <case> elements with the same value, such as 1 and 0x1",
                "a <case> written after the <default> that ends the switch",
                "a second <default> in the same <switch>",
                "a <switch> with no <case>, or a case value that is a name or "
                "another expression",
                f"more than {MAX_SWITCH_CASES} <case> elements in one <switch> "
                f"on kernel/Ring3, or more than {MAX_LINUX_SWITCH_CASES} <case> "
                "elements on Linux, because every case lowers to one nested "
                "<if> and the count bounds the branch depth"),
        fix=("Write <case value=\"1\">...</case> for every branch with a unique "
             "integer literal, then at most one final <default>...</default>. "
             "<switch> replaces a hand-written <if>/<elseif> chain on one value; "
             "`htmlk fmt` keeps the layout canonical. Over the case ceiling, "
             "split the dispatch across <function>s, each with its own "
             "<switch>, or merge cases that share a body."),
        failing=Example(
            kind="source",
            description="The second case repeats the first value in hex.",
            target="linux",
            source='<program>\n  <main>\n    <let name="x" value="2"/>\n'
                   '    <switch expr="x">\n      <case value="1">\n'
                   '        <print value="1"/>\n      </case>\n'
                   '      <case value="0x1">\n        <print value="2"/>\n'
                   '      </case>\n    </switch>\n    <halt/>\n'
                   '  </main>\n</program>\n',
            produces=Observed("HK110_SWITCH", 8, 7,
                              'Write <switch expr="..."> as one or more <case '
                              'value="N"> and at most one final <default>; every '
                              'case value is a unique integer literal and is '
                              'compared with the subject once.')),
        fixed=Example(
            kind="source",
            description="Unique case values and one final default.",
            target="linux",
            source='<program>\n  <main>\n    <let name="x" value="2"/>\n'
                   '    <switch expr="x">\n      <case value="1">\n'
                   '        <print value="1"/>\n      </case>\n'
                   '      <case value="2">\n        <print value="2"/>\n'
                   '      </case>\n      <default>\n        <print value="0"/>\n'
                   '      </default>\n    </switch>\n    <halt/>\n'
                   '  </main>\n</program>\n'),
        related=("HK108_CHAIN", "HK201_EXPR", "HK101_TAG", "HK301_BOUNDS"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK201_EXPR",
        title="An attribute holds an invalid expression",
        category="language",
        meaning=(
            "Values such as value, test and index are typed expressions, not "
            "free text. The expression parser refused the text, so nothing was "
            "guessed or repaired."),
        causes=("a dangling operator such as \"42 +\"",
                "Python-only syntax such as **, // or a lambda",
                "a function call this subset does not implement"),
        fix=("Write a complete expression the compiler documents, such as 42, "
             "42 + 1, count * 2 or a comparison in test. Raw < inside an "
             "attribute is allowed; &lt; means the same thing."),
        failing=Example(
            kind="source",
            description="The expression ends with an operator.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42 +"/>\n    <halt/>\n'
                   '  </main>\n</program>\n',
            produces=Observed("HK201_EXPR", 3, 5,
                              "Use a typed expression in quotes; raw < or HTML &lt; "
                              "are supported inside an attribute.")),
        fixed=Example(
            kind="source",
            description="A complete expression.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42 + 1"/>\n'
                   '    <halt/>\n  </main>\n</program>\n'),
        related=("HK202_TYPE", "HK102_ATTRS"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK202_TYPE",
        title="A name or a declared type is not supported",
        category="language",
        meaning=(
            "Names are ASCII letters, digits and underscores and may not be "
            "language keywords, and declared types are limited to u32, u64, i32, "
            "i64 and bool. A bool is a condition, not a number: printing it, "
            "arithmetic, ordering and numeric conversions are refused by name. "
            "Every refusal names the offending declaration."),
        causes=("type=\"float\" or type=\"string\"",
                "a name that starts with a digit, such as name=\"1st\"",
                "a bool used where a number belongs, such as <print value=\"flag\"/>"),
        fix=("Declare one of the four integer types or bool (type=\"bool\" for a "
             "condition), or omit type on <let> to infer a number from the "
             "initializer, and use a plain ASCII name."),
        failing=Example(
            kind="source",
            description="<let> declares a type the language does not have.",
            target="linux",
            source='<program>\n  <main>\n'
                   '    <let name="answer" type="float" value="42"/>\n'
                   '    <print value="answer"/>\n    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK202_TYPE", 3, 5,
                              "Built-in scalar types are bool, i32, i64, u32, u64 "
                              "(plus type=\"bytes\" for a Linux byte buffer). Omit "
                              "type= on <let> to infer it from the value: <let "
                              "name=\"x\" value=\"3\"/>; a struct type needs a declared "
                              "<struct name=\"...\">. Text is not a value: print it with "
                              "<print>Hello</print>.")),
        fixed=Example(
            kind="source",
            description="A supported integer type.",
            target="linux",
            source='<program>\n  <main>\n'
                   '    <let name="answer" type="u64" value="42"/>\n'
                   '    <print value="answer"/>\n    <halt/>\n  </main>\n</program>\n'),
        related=("HK201_EXPR", "HK100_COMPILE"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK203_ARRAY_SCALAR",
        title="An array name is used where one scalar value belongs",
        category="language",
        meaning=(
            "An <array> is fixed-size storage, not one number: its bare name "
            "stands for the whole array, so a scalar position (a scalar "
            "parameter, <print value=...>, <let>, arithmetic, test=... or "
            "<return>) refuses it by name. Read one element with a[index], "
            "write one with <store>, and pass a whole array only to a Linux "
            "array reference parameter (params=\"a:u64[]\")."),
        causes=("calling a scalar parameter with a bare array name, f(xs)",
                "printing or assigning the array itself: <print value=\"xs\"/> or <set name=\"xs\" value=\"1\"/>",
                "returning the array or using it as a test=... condition"),
        fix=("Index the element you mean: xs[i] reads one value and <store "
             "name=\"xs\" index=\"i\" value=\"...\"/> writes one. On Linux pass "
             "the whole array only to a function parameter spelled params=\"a:u64[]\"."),
        failing=Example(
            kind="source",
            description="A scalar parameter is called with the whole array name.",
            target="linux",
            source='<program>\n  <function name="scale" params="n:u64" returns="u64">\n'
                   '    <return value="n * 2"/>\n  </function>\n  <main>\n'
                   '    <array name="xs" values="3,4"/>\n'
                   '    <print value="scale(xs)"/>\n    <halt/>\n  </main>\n</program>\n',
            produces=Observed(
                "HK203_ARRAY_SCALAR", 7, 5,
                "An array is storage, not one number: 'xs' names the whole array. Read "
                "one element with xs[i] (write one with <store name=\"xs\" index=\"i\" "
                "value=\"...\"/>); a scalar parameter, <print value=...>, <let>, "
                "arithmetic, test=... and <return> each take one element, not the "
                "array. Pass the whole array only to a Linux reference parameter "
                "(params=\"a:u64[]\").")),
        fixed=Example(
            kind="source",
            description="One element is passed to the scalar parameter.",
            target="linux",
            source='<program>\n  <function name="scale" params="n:u64" returns="u64">\n'
                   '    <return value="n * 2"/>\n  </function>\n  <main>\n'
                   '    <array name="xs" values="3,4"/>\n'
                   '    <print value="scale(xs[0])"/>\n    <halt/>\n  </main>\n</program>\n'),
        related=("HK202_TYPE", "HK301_BOUNDS", "HK211_TARGET"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC, "docs/TARGET_PARITY.md")),
    Entry(
        code="HK210_USER_TARGET",
        title="A Ring3 program does not end with an unconditional print",
        category="target",
        meaning=(
            "A native Ring3 program must end with a report the kernel can see, so "
            "--target user requires the last two top-level statements to be a "
            "<print> and then <halt/>. Reports before it stream under the "
            "mandatory x2APIC CPU-time limit; the browser /live/ guest has no "
            "user timer and also allows at most eight reports."),
        causes=("an <if> or <repeat> after the final <print>",
                "a <halt/> without a final unconditional <print>",
                "in the browser /live/ guest: more than eight possible report events"),
        fix=("Print the final value unconditionally, directly before <halt/>; for "
             "the browser /live/ guest also keep the worst-case number of reports "
             "at eight or fewer."),
        failing=Example(
            kind="source",
            description="An <if> follows the final print, so the last report is "
                        "not unconditional.",
            target="user",
            source='<program>\n  <main>\n    <print value="42"/>\n'
                   '    <if test="1 &lt; 2">\n      <print value="7"/>\n    </if>\n'
                   '    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK210_USER_TARGET", None, None,
                              "Ring3 user programs need a final unconditional "
                              "<print> followed by <halt/>; the browser /live/ "
                              "guest (no user timer) also allows at most eight "
                              "reports.")),
        fixed=Example(
            kind="source",
            description="The final print is unconditional and directly before "
                        "<halt/>.",
            target="user",
            source='<program>\n  <main>\n    <print value="42"/>\n'
                   '    <if test="1 &lt; 2">\n      <print value="7"/>\n    </if>\n'
                   '    <print value="7"/>\n    <halt/>\n  </main>\n</program>\n'),
        related=("HK211_TARGET", "HK301_BOUNDS"),
        docs=(EXPLAIN_DOC, "docs/M5_HTML_USER_PROGRAM.md")),
    Entry(
        code="HK211_TARGET",
        title="<halt code> is supported on Linux and the Ring3 user target only",
        category="target",
        meaning=(
            "An exit status is supported on the Linux target (the process exit status "
            "after flushing stdout) and on the Ring3 user target (reported to the "
            "kernel by syscall 1). The kernel target has no such status, so <halt "
            "code=\"...\"> is refused there instead of being ignored."),
        causes=("copying <halt code=\"7\"/> into a kernel source",
                ("building a kernel image from a program that ends in <halt code=\"...\">")),
        fix=("Use <halt/> in kernel source, or build with --target linux or --target "
             "user when the exit status is the point."),
        failing=Example(
            kind="source",
            description="The kernel target refuses <halt code>.",
            target="kernel",
            source='<kernel arch="x86_64">\n  <onboot>\n    <print>42</print>\n'
                   '    <halt code="7"/>\n  </onboot>\n</kernel>\n',
            produces=Observed("HK211_TARGET", 4, 5,
                              'Use <halt/> on kernel, or <halt code="7"/> (0..255) on '
                              'Linux and --target user.')),
        fixed=Example(
            kind="source",
            description="A Linux program exits with status 7 after flushing stdout.",
            target="linux",
            source='<program>\n  <main>\n    <print value="42"/>\n'
                   '    <halt code="7"/>\n  </main>\n</program>\n'),
        related=("HK210_USER_TARGET", "HK104_ARCH"),
        docs=(EXPLAIN_DOC, "docs/M5_HTML_EXIT_STATUS.md")),
    Entry(
        code="HK212_NATIVE_SCOPE",
        title="The native Ring3 program exceeds its page budget",
        category="target",
        meaning=(
            "Ring3 has one 4096-byte stack page and a separate 4096-byte HKEX "
            "image page. The native backend reserves 768 stack bytes for calls "
            "and expressions. Frames include every field of each struct copy "
            "and array element. The image header uses 32 bytes."),
        causes=("large local arrays or several by-value struct parameters",
                "more than 4064 bytes of machine code and text"),
        fix=("Reduce array lengths for a stack error. For an image error, "
             "shorten text or use a bounded loop for repeated instructions. "
             "Check the resized program on the same target."),
        failing=Example(
            kind="command",
            description="An eight-field struct array of length 64 uses all 4096 stack bytes.",
            command=HTMLK_COMMAND + " check --native --target user wide.html",
            produces=Observed("HK212_NATIVE_SCOPE")),
        fixed=Example(
            kind="command",
            description="Reduce the array to 52 rows, leaving 768 bytes free.",
            command=HTMLK_COMMAND + " check --native --target user smaller.html",
            accepts="the Ring3 image fits both pages"),
        related=("HK210_USER_TARGET", "HK301_BOUNDS"),
        docs=("docs/N3_NATIVE_BACKEND.md", SYNTAX_DOC)),
    Entry(
        code="HK214_USER_TEXT",
        title="A Ring3 text report is not one short printable-ASCII line",
        category="target",
        meaning=(
            "The Ring3 user target and the browser /live/ backend send text to "
            "the kernel one line at a time: <print>text</print> holds 1..95 "
            "printable ASCII bytes (0x20..0x7E) and the compiler appends the "
            "final LF. Korean or other UTF-8 text, tabs, control characters "
            "and lines longer than 95 bytes are refused before an image is "
            "built, because the kernel validates every byte and the report "
            "channel has no terminal escape sequence."),
        causes=("Korean or other non-ASCII text in <print>...</print>",
                "a text line longer than 95 bytes",
                "a tab, newline or other control character inside the text"),
        fix=("Print one printable-ASCII line of at most 95 bytes. Split long text "
             "into several <print> lines (the final <print> stays unconditional "
             "just before <halt/>), or build with --target "
             "linux to print any UTF-8 text."),
        failing=Example(
            kind="source",
            description="Hangul in a Ring3 text report is not printable ASCII.",
            target="user",
            source='<program>\n  <main>\n    <print>Hello \uac00</print>\n'
                   '    <halt/>\n  </main>\n</program>\n',
            produces=Observed(
                "HK214_USER_TEXT", 3, 5,
                "A Ring3/browser text <print> is one line of printable ASCII, 95 bytes "
                "at most (the compiler adds the final LF): remove non-ASCII text such "
                "as Hangul, tabs and control characters, or split the message into "
                "several <print> lines (the last <print> sits just before "
                "<halt/>). Build with --target linux to print any UTF-8 "
                "text.")),
        fixed=Example(
            kind="source",
            description="One printable-ASCII line of at most 95 bytes.",
            target="user",
            source='<program>\n  <main>\n    <print>Hello user mode</print>\n'
                   '    <halt/>\n  </main>\n</program>\n'),
        related=("HK210_USER_TARGET", "HK211_TARGET", "HK301_BOUNDS"),
        docs=(EXPLAIN_DOC, "docs/M5_HTML_USER_TEXT.md", "docs/TARGET_PARITY.md")),
    Entry(
        code="HK230_IMPORT",
        title="An <import> declaration is malformed or out of place",
        category="input",
        meaning=(
            "An import is a resolution step before parsing, so the loader checks "
            "its own declaration: one path attribute, a .html suffix, a "
            "self-closing element on one line, directly under the <kernel> or "
            "<program> root. A module file written as a program, or one that "
            "declares something other than functions and imports, is refused the "
            "same way instead of being half-imported."),
        causes=("an attribute other than path, or a path with no value",
                'a closing </import> tag or an import inside <onboot>',
                "a module file that contains a root element or a statement"),
        fix=("Write the declaration as a self-closing direct child of the root, "
             "<import path=\"./lib/math.html\"/>, and keep a module file to "
             "<function> exports and its own imports."),
        failing=Example(
            kind="module",
            description="The import uses src instead of path.",
            source='<kernel arch="x86_64">\n'
                   '  <import src="./lib/math.html"/>\n'
                   '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/math.html",
                      '<function name="square" params="x:u64" returns="u64">\n'
                      '  <return value="x * x"/>\n</function>\n'),),
            produces=Observed("HK230_IMPORT", 2, 3,
                              "An import names exactly one module file.")),
        fixed=Example(
            kind="module",
            description="The same import written with path.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/math.html"/>\n'
                   '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/math.html",
                      '<function name="square" params="x:u64" returns="u64">\n'
                      '  <return value="x * x"/>\n</function>\n'),)),
        related=("HK232_PATH", "HK231_CYCLE"),
        docs=(EXPLAIN_DOC, "docs/M2_LANGUAGE_CONTRACT.md")),
    Entry(
        code="HK231_CYCLE",
        title="Imports form a cycle instead of a tree",
        category="language",
        meaning=(
            "A module is expanded once, in document order, and its functions "
            "become part of the one composed program. An import chain that "
            "returns to a file already being expanded cannot produce a finite "
            "resolved document, so it is refused with the actual chain rather "
            "than expanded until a depth limit trips."),
        causes=("two modules that import each other",
                "a file that imports itself",
                "a shared module that was copied into a cycle by mistake"),
        fix=("Move the functions both sides need into a third module that both "
             "import, or import only in one direction: the graph must be a tree."),
        failing=Example(
            kind="module",
            description="lib/b.html imports lib/a.html, which imports it back.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/a.html"/>\n'
                   '  <onboot><print value="fa(1)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/a.html",
                      '<import path="./b.html"/>\n'
                      '<function name="fa" params="x:u64" returns="u64">\n'
                      '  <return value="fb(x)"/>\n</function>\n'),
                     ("lib/b.html",
                      '<import path="./a.html"/>\n'
                      '<function name="fb" params="x:u64" returns="u64">\n'
                      '  <return value="fa(x)"/>\n</function>\n')),
            produces=Observed("HK231_CYCLE", 1, 1,
                              "Import order must be a tree: remove the import "
                              "that closes the cycle.")),
        fixed=Example(
            kind="module",
            description="One direction only: a imports the shared b.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/a.html"/>\n'
                   '  <onboot><print value="fa(1)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/a.html",
                      '<import path="./b.html"/>\n'
                      '<function name="fa" params="x:u64" returns="u64">\n'
                      '  <return value="fb(x)"/>\n</function>\n'),
                     ("lib/b.html",
                      '<function name="fb" params="x:u64" returns="u64">\n'
                      '  <return value="x + 1"/>\n</function>\n'))),
        related=("HK230_IMPORT", "HK234_LIMIT"),
        docs=(EXPLAIN_DOC, "docs/M2_LANGUAGE_CONTRACT.md")),
    Entry(
        code="HK232_PATH",
        title="A module path is refused: absolute, escaping, linked or missing",
        category="input",
        meaning=(
            "An import names a file, so the loader decides exactly which file "
            "before anything is read: relative to the importing file, inside the "
            "program's own directory, never through a symbolic link, always a "
            "regular UTF-8 .html file. A path outside that boundary is a "
            "compile error even when the target file exists."),
        causes=("a '..' path that leaves the program directory",
                "an absolute path or a home-relative path",
                "a symlink, a directory, a missing file or invalid UTF-8"),
        fix=("Keep the module under the importing program's directory and use "
             "the real file path, for example ./lib/math.html."),
        failing=Example(
            kind="module",
            description="The path climbs out of the program directory.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="../shared/math.html"/>\n'
                   '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                   '</kernel>\n',
            produces=Observed("HK232_PATH", 2, 3,
                              "Modules must live inside the importing "
                              "program's directory tree.")),
        fixed=Example(
            kind="module",
            description="The module lives inside the program directory.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/math.html"/>\n'
                   '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/math.html",
                      '<function name="square" params="x:u64" returns="u64">\n'
                      '  <return value="x * x"/>\n</function>\n'),)),
        related=("HK230_IMPORT", "HK003_FILE"),
        docs=(EXPLAIN_DOC, "docs/M2_LANGUAGE_CONTRACT.md")),
    Entry(
        code="HK233_SYMBOL",
        title="A function name is exported twice",
        category="language",
        meaning=(
            "Every module shares the one function namespace of the composed "
            "program. Importing two files that export the same function name, "
            "or importing a module whose name the application already defines, "
            "is refused instead of silently choosing one definition."),
        causes=("two modules that both declare the same function",
                "a module that reuses a name the application declares",
                "a copied module file kept under a second path"),
        fix=("Rename one of the functions, or split the shared name into a "
             "module both sides import; a name is defined exactly once."),
        failing=Example(
            kind="module",
            description="Two imported modules both export square.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/a.html"/>\n'
                   '  <import path="./lib/b.html"/>\n'
                   '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/a.html",
                      '<function name="square" params="x:u64" returns="u64">\n'
                      '  <return value="x * x"/>\n</function>\n'),
                     ("lib/b.html",
                      '<function name="square" params="x:u64" returns="u64">\n'
                      '  <return value="x + x"/>\n</function>\n')),
            produces=Observed("HK233_SYMBOL", 3, 3,
                              "All modules share one function namespace; "
                              "rename one of them.")),
        fixed=Example(
            kind="module",
            description="The second module exports a different name.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/a.html"/>\n'
                   '  <import path="./lib/b.html"/>\n'
                   '  <onboot><print value="square(2)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/a.html",
                      '<function name="square" params="x:u64" returns="u64">\n'
                      '  <return value="x * x"/>\n</function>\n'),
                     ("lib/b.html",
                      '<function name="double" params="x:u64" returns="u64">\n'
                      '  <return value="x + x"/>\n</function>\n'))),
        related=("HK100_COMPILE", "HK230_IMPORT"),
        docs=(EXPLAIN_DOC, "docs/M2_LANGUAGE_CONTRACT.md")),
    Entry(
        code="HK234_LIMIT",
        title="The module graph or the composed document is too large",
        category="language",
        meaning=(
            "Modules are bounded like every other construct: at most "
            f"{modules.MAX_MODULES} module files, imports at most "
            f"{modules.MAX_MODULE_DEPTH} levels deep, and the composed document "
            "stays inside the source byte limit. An in-memory source with no file "
            "path is refused as well, because a relative import cannot be "
            "resolved without a directory."),
        causes=(f"a chain of modules that nests deeper than "
                f"{modules.MAX_MODULE_DEPTH} imports",
                f"more than {modules.MAX_MODULES} distinct module files",
                "a composed document larger than the source byte limit",
                "checking an unsaved buffer that contains an import"),
        fix=("Import the shared module directly instead of through a chain, "
             "combine small modules, or save the file so its imports have a "
             "directory. `htmlk describe --json` lists the limits."),
        failing=Example(
            kind="module",
            description=("A chain of modules nests one import deeper than "
                         f"the {modules.MAX_MODULE_DEPTH}-level limit."),
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/m0.html"/>\n'
                   '  <onboot><print value="f0(1)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=_module_chain(modules.MAX_MODULE_DEPTH + 1),
            produces=Observed("HK234_LIMIT", 1, 1,
                              "Flatten the module graph or import a shared "
                              "module directly.")),
        fixed=Example(
            kind="module",
            description="The same functions reached with one import.",
            source='<kernel arch="x86_64">\n'
                   '  <import path="./lib/a.html"/>\n'
                   '  <onboot><print value="fa(1)"/><halt/></onboot>\n'
                   '</kernel>\n',
            modules=(("lib/a.html",
                      '<function name="fa" params="x:u64" returns="u64">\n'
                      '  <return value="x"/>\n</function>\n'),)),
        related=("HK231_CYCLE", "HK301_BOUNDS"),
        docs=(EXPLAIN_DOC, "docs/M2_LANGUAGE_CONTRACT.md")),
    Entry(
        code="HK301_BOUNDS",
        title="A documented size, work or output limit was exceeded",
        category="language",
        meaning=(
            "The compiler proves a worst-case bound before generating code: "
            "output bytes, estimated work, source bytes, node count and the "
            "literal loop/array/function limits. The bound is checked on the "
            "worst branch and adds up sequential work, so the message names the "
            "budget that ran out. The 16384-byte static output cap, the "
            "20000-step work budget and the 64-iteration loop cap hold only on "
            "the ring0 kernel target (no preemption or fault isolation yet) and "
            "in the browser /live/ guest (no user timer); Linux and Ring3 lift "
            "them (Ring3 runs under the mandatory x2APIC CPU-time limit)."),
        causes=("nested <repeat> bodies whose prints multiply past the output budget "
                "(kernel target and browser /live/ guest)",
                ("a source larger than the byte limit, or more than 1024 nodes "
                 "(1000000 on Linux)"),
                (f"an <elseif> chain longer than {MAX_ELSEIF_CLAUSES} clauses "
                 "(the same bound as the Linux <switch> case ceiling, whose own "
                 "over-limit error is HK110_SWITCH), refused while parsing "
                 "before its nested <if>/<else> tree is built; split that chain "
                 "with <switch> or functions")),
        fix=("Reduce the multiplied work: a smaller times value, fewer prints "
             "inside the loop, or precompute a value instead of printing each "
             "step. `htmlk describe --json` lists every limit."),
        failing=Example(
            kind="source",
            description="64 x 64 prints exceed the 16384-byte output budget kept by the kernel target.",
            target="kernel",
            source='<program>\n  <main>\n    <repeat times="64">\n'
                   '      <repeat times="64">\n        <print value="1"/>\n'
                   '      </repeat>\n    </repeat>\n    <halt/>\n  </main>\n</program>\n',
            produces=Observed("HK301_BOUNDS", 3, 5,
                              "Reduce input size, nesting, loop count, or static "
                              "output budget.")),
        fixed=Example(
            kind="source",
            description="The same shape within the budget.",
            target="linux",
            source='<program>\n  <main>\n    <repeat times="4">\n'
                   '      <repeat times="4">\n        <print value="1"/>\n'
                   '      </repeat>\n    </repeat>\n    <halt/>\n  </main>\n</program>\n'),
        related=("HK210_USER_TARGET", "HK100_COMPILE", "HK110_SWITCH"),
        docs=(SYNTAX_DOC, EXPLAIN_DOC)),
    Entry(
        code="HK310_TOOLCHAIN",
        title="A host tool the generated-C path needs is missing",
        category="tooling",
        meaning=(
            "Without `--native`, `run` and `build` go through generated C: a "
            "Linux executable is compiled by `gcc`, and a Ring3 HKEX image also "
            "runs `ld`, `readelf` and `objcopy` to link and pack its code page. "
            "The named tool is not on PATH, which is a host problem and not a "
            "source problem. `--native` encodes the same checked source as "
            "machine code inside this repository, so linux and user artifacts "
            "build and run with no host toolchain at all, and `check`, "
            "`describe`, `fmt` and `explain` never need one. A "
            "`--native --target kernel` object is written without a toolchain "
            "too, but the bootable ISO around it is still a "
            "`scripts/build_boot.py` build, which compiles `boot/` with gcc "
            "(driving ld), inspects it with readelf and packs the image with "
            "xorriso."),
        causes=("gcc is not installed or not on PATH",
                "ld, readelf or objcopy missing while linking a Ring3 HKEX image",
                "a restricted PATH in a container or CI step"),
        fix=("Install the x86-64 C toolchain with binutils and put it on PATH, or "
             "add `--native` to build and run linux and user artifacts without "
             "one. A kernel ISO still needs the toolchain in "
             "`scripts/build_boot.py`; keep working meanwhile with "
             "`python3 scripts/htmlk.py check`, "
             "`python3 scripts/htmlk.py describe`, "
             "`python3 scripts/htmlk.py fmt` and "
             "`python3 scripts/htmlk.py explain`."),
        failing=Example(
            kind="command",
            description="The same valid source, with no gcc on PATH.",
            command="PATH=/nonexistent " + HTMLK_COMMAND + " run hello.html",
            produces=Observed("HK310_TOOLCHAIN",
                              hint=toolchain_error("gcc").hint)),
        fixed=Example(
            kind="command",
            description="Same empty PATH: `--native` runs it as machine code.",
            command=("PATH=/nonexistent " + HTMLK_COMMAND +
                     " run hello.html --native"),
            accepts="the program runs and prints 42 with no host toolchain at "
                    "all"),
        related=("HK003_FILE", "HK006_DEST"),
        docs=(EXPLAIN_DOC,)),
    Entry(
        code="HK900_PROTOCOL",
        title="The editor connection sent a bounded-protocol error",
        category="editor",
        meaning=(
            "The LSP adapter holds at most 16 documents. Errors that have no "
            "request to answer, such as opening a seventeenth document, are "
            "reported to the editor as a document-level diagnostic with this "
            "code instead of being dropped silently."),
        causes=("more than 16 documents open in one editor session",
                "an incremental edit that does not match the held document"),
        fix=("Close a document before opening another, or reopen the file after "
             "an edit that could not be applied. The server keeps 16 documents."),
        failing=Example(
            kind="protocol",
            description="A seventeenth didOpen notification in one session.",
            produces=Observed("HK900_PROTOCOL")),
        fixed=Example(
            kind="protocol",
            description="A didOpen inside the 16-document bound.",
            accepts="the document is held and its diagnostics are empty"),
        related=("HK301_BOUNDS",),
        docs=(EXPLAIN_DOC, "docs/M2_LANGUAGE_LSP.md")),
)


def _codes() -> dict[str, Entry]:
    return {entry.code: entry for entry in CATALOG}


_RUNTIME_PREFIXES = ("HTMLK_", "HK_")
_INPUT_MARKER_PREFIX = "HTMLK_INPUT_ERROR"
RUNTIME_VERIFIED_BY = "tests/test_runtime_failures.py"


def _runtime_failures() -> list[RuntimeFailure]:
    """The runtime failure catalog from compiler.diagnostics.RUNTIME_FAILURES."""
    return [
        RuntimeFailure(
            marker=row["marker"], title=row["title"],
            exit_code=row["linux_exit"], kernel_exit=row["kernel_exit"],
            kernel_evidence=row["kernel_evidence"], evidence=row["evidence"],
            causes=tuple(row["causes"]), fix=row["fix"],
            related_hk=tuple(row["related_hk"]), docs=tuple(row["docs"]))
        for row in runtime_failures()
    ]


def _without_runtime_prefix(text: str) -> str:
    for prefix in _RUNTIME_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _input_family(rows: list[RuntimeFailure]) -> RuntimeFailure:
    """The umbrella HTMLK_INPUT_ERROR document covering its four stderr kinds."""
    parts = [row for row in rows
             if row.marker.startswith(_INPUT_MARKER_PREFIX + ":")]
    return RuntimeFailure(
        marker=_INPUT_MARKER_PREFIX,
        title="An <input> or <read> operation failed on Linux (four stderr kinds)",
        exit_code=parts[0].exit_code, kernel_exit=None, kernel_evidence=None,
        evidence=parts[0].evidence,
        causes=tuple(f"{part.marker.split(': ', 1)[1]}: {part.causes[0]}"
                     for part in parts),
        fix=("Pass the input the program reads (stdin tokens, or argv[k] with "
             "arg=\"k\", 1-based), add ok=\"flag\" to <input> or eof=\"done\" "
             "to <read> so a failed read stores 0 and sets the flag false instead "
             "of exiting 67, enlarge the bytes buffer when a <read> line, word "
             "or argument is longer than its capacity, or add truncated=\"cut\" "
             "to mode=\"line\" to cut over-capacity lines at capacity and keep "
             "reading the following lines; mode=\"bytes\" with want= reads an "
             "exact raw chunk and rejects want > capacity."),
        related_hk=parts[0].related_hk, docs=parts[0].docs,
        variants=tuple(part.marker for part in parts))


def _resolve_runtime(token: str) -> RuntimeFailure | None:
    """Resolve a runtime marker alias, or None when token is not one.

    Accepted spellings (case-insensitive): the exact stderr marker
    (HTMLK_ARRAY_BOUNDS, HTMLK_INPUT_ERROR: EOF), the same without the HTMLK_ or
    HK_ prefix (ARRAY_BOUNDS, INPUT_ERROR EOF), the umbrella HTMLK_INPUT_ERROR,
    and any of these with the Linux exit status after a slash
    (HTMLK_ARRAY_BOUNDS/66).
    """
    text = " ".join(token.strip().upper().split())
    if not text:
        return None
    text = text.replace("_ERROR ", "_ERROR: ").replace("_ERROR:", "_ERROR: ")
    text = " ".join(text.split())
    exit_code: int | None = None
    marker_text = text
    if "/" in text:
        marker_text, _, tail = text.partition("/")
        marker_text = marker_text.strip()
        if not tail.strip().isdigit():
            return None
        exit_code = int(tail.strip())
    rows = _runtime_failures()
    family = _input_family(rows)
    if (_without_runtime_prefix(marker_text)
            == _without_runtime_prefix(_INPUT_MARKER_PREFIX)):
        if exit_code is not None and exit_code != family.exit_code:
            raise UsageError(
                EXPLAIN_ERROR,
                f"runtime marker {_INPUT_MARKER_PREFIX} exits {family.exit_code} "
                f"on Linux, not {exit_code}",
                "Run `python3 scripts/htmlk.py explain HTMLK_INPUT_ERROR` for "
                "the four kinds it covers.")
        return family
    hit = next((row for row in rows if row.marker.upper() == marker_text), None)
    if hit is None:
        hit = next((row for row in rows if _without_runtime_prefix(row.marker.upper())
                    == _without_runtime_prefix(marker_text)), None)
    if hit is None:
        return None
    if exit_code is not None and exit_code != hit.exit_code:
        kernel = (f" (kernel QEMU test exit {hit.kernel_exit}, documented)"
                  if hit.kernel_exit is not None else "")
        raise UsageError(
            EXPLAIN_ERROR,
            f"runtime marker {hit.marker} exits {hit.exit_code} on Linux, "
            f"not {exit_code}",
            f"Run `python3 scripts/htmlk.py explain {hit.marker.split(': ', 1)[0]}` "
            f"without the /N suffix; {hit.marker} exits {hit.exit_code} on Linux{kernel}.")
    return hit


def resolve(token: str) -> Entry | RuntimeFailure:
    """Resolve an exact code, a lowercase code, a numeric prefix (HK101), or a
    runtime failure marker such as HTMLK_ARRAY_BOUNDS or HTMLK_ARRAY_BOUNDS/66."""
    text = token.strip().upper()
    known = _codes()
    if text in known:
        return known[text]
    if len(text) == 5 and text.startswith("HK") and text[2:].isdigit():
        matches = [entry for entry in CATALOG if entry.code.startswith(text + "_")]
        if len(matches) == 1:
            return matches[0]
    runtime = _resolve_runtime(token)
    if runtime is not None:
        return runtime
    runtime_names = [row.marker for row in _runtime_failures()] + [_INPUT_MARKER_PREFIX]
    candidates = get_close_matches(text, sorted(known) + runtime_names, n=3, cutoff=0.4)
    prefix = [entry.code for entry in CATALOG if entry.code.startswith(text[:4])]
    details = []
    if candidates:
        details.append("closest: " + ", ".join(candidates))
    if prefix:
        details.append("starting with " + text[:4] + ": " + ", ".join(prefix))
    hint = "Run `python3 scripts/htmlk.py explain --list` for every code"
    if details:
        hint += "; " + "; ".join(details)
    hint += (". A runtime failure marker also resolves: pass a stderr marker such as "
             "HTMLK_ARRAY_BOUNDS, HTMLK_ARRAY_BOUNDS/66 or HTMLK_INPUT_ERROR: EOF")
    raise UsageError(EXPLAIN_ERROR, f"unknown diagnostic code {token!r}", hint + ".")


def catalog_document() -> dict[str, Any]:
    """Deterministic version-1 listing for humans and coding agents."""
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "count": len(CATALOG),
        "codes": [{"code": entry.code, "title": entry.title,
                   "category": entry.category,
                   "has_source_example": entry.failing.kind == "source"}
                  for entry in CATALOG],
        "runtime_failures": [
            {"code": row.marker, "title": row.title, "exit_code": row.exit_code,
             "kernel_exit": row.kernel_exit, "evidence": row.evidence,
             "kernel_evidence": row.kernel_evidence}
            for row in _runtime_failures()
        ],
    }


def runtime_failure_document(failure: RuntimeFailure) -> dict[str, Any]:
    """The version-1 explanation document for one runtime stderr marker.

    Runtime failures are not compile-time diagnostic codes: a compiled program
    writes them to stderr and exits. `verified_by` names the test that executes
    a witness per row on generated C and --native instead of compiling a
    failing example.
    """
    meaning = (
        f"{failure.marker} is a runtime failure marker, not a compile-time HK "
        f"code: the compiled program writes it to stderr and exits "
        f"{failure.exit_code} on Linux. The generated C path and the --native "
        f"backend emit the same marker and exit status.")
    if failure.kernel_exit is not None:
        meaning += (
            f" On the kernel target the same marker is followed by a halt and "
            f"QEMU test exit {failure.kernel_exit} (documentation evidence only; "
            f"this catalog does not boot QEMU).")
    if failure.kernel_evidence is None and "INPUT" in failure.marker:
        meaning += " The kernel and Ring3 targets refuse <input> and <read> with HK211_TARGET instead."
    if failure.kernel_evidence is None and failure.marker == "HTMLK_STACK_OVERFLOW":
        meaning += " The kernel and Ring3 targets refuse recursion with HK211_TARGET instead."
    document = {
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "kind": "runtime_failure",
        "code": failure.marker,
        "title": failure.title,
        "exit_code": failure.exit_code,
        "kernel_exit": failure.kernel_exit,
        "kernel_evidence": failure.kernel_evidence,
        "evidence": failure.evidence,
        "meaning": meaning,
        "causes": list(failure.causes),
        "fix": failure.fix,
        "related": list(failure.related_hk),
        "docs": list(failure.docs),
        "verified_by": RUNTIME_VERIFIED_BY,
    }
    if failure.variants:
        document["variants"] = list(failure.variants)
    return document


def explain_document(entry: Entry | RuntimeFailure) -> dict[str, Any]:
    """The version-1 explanation document for one code or runtime marker."""
    if isinstance(entry, RuntimeFailure):
        return runtime_failure_document(entry)
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "code": entry.code,
        "title": entry.title,
        "category": entry.category,
        "severity": "error",
        "explain": {
            "meaning": entry.meaning,
            "causes": list(entry.causes),
            "fix": entry.fix,
            "related": list(entry.related),
            "docs": list(entry.docs),
        },
        "fix_example": {
            "failing": _example_document(entry.failing),
            "fixed": _example_document(entry.fixed),
            "verified_by": "tests/test_htmlk_explain.py",
        },
    }


def _example_document(example: Example) -> dict[str, Any]:
    """One example with a stable key set; a field that does not apply is null."""
    produces = None
    if example.produces is not None:
        produces = {
            "code": example.produces.code, "line": example.produces.line,
            "column": example.produces.column, "hint": example.produces.hint,
        }
    return {
        "kind": example.kind, "description": example.description,
        "target": example.target, "source": example.source,
        "bytes_hex": example.bytes_hex, "command": example.command,
        "produces": produces, "accepts": example.accepts,
    }


def render_catalog(document: dict[str, Any]) -> str:
    """Short human listing: code, category and one-line title."""
    width = max(len(item["code"]) for item in document["codes"])
    lines = [f"HTMLK diagnostic codes ({document['count']}):"]
    for item in document["codes"]:
        lines.append(f"  {item['code']:<{width}}  {item['category']:<8}  "
                     f"{item['title']}")
    lines.append("Explain one: " + HTMLK_COMMAND + " explain HK101")
    lines.append("Every example is checked against the real compiler by "
                 "tests/test_htmlk_explain.py; a passing explanation is not a "
                 "native boot or usability study.")
    runtime = document.get("runtime_failures", [])
    if runtime:
        runtime_width = max(len(item["code"]) for item in runtime)
        lines.extend(["", f"Runtime failures ({len(runtime)}) — stderr markers from "
                           "compiled Linux programs:"])
        for item in runtime:
            lines.append(f"  {item['code']:<{runtime_width}}  exit "
                         f"{item['exit_code']}  {item['title']}")
        lines.append("Explain one: " + HTMLK_COMMAND +
                     " explain HTMLK_ARRAY_BOUNDS (or HTMLK_ARRAY_BOUNDS/66)")
        lines.append("Every runtime row is checked by executing a witness on generated C "
                     "and --native in tests/test_runtime_failures.py; kernel exits "
                     "are documentation evidence only.")
    return "\n".join(lines)


def _indent(text: str, prefix: str = "    ") -> list[str]:
    return [prefix + line if line else line for line in text.splitlines()]


def _wrap_block(text: str, prefix: str = "", width: int = 76) -> list[str]:
    """Wrap one paragraph and indent its continuation lines under `prefix`."""
    wrapped = _wrap(text, width - len(prefix))
    first, *rest = wrapped.splitlines() or [""]
    return [prefix + first] + [" " * len(prefix) + line for line in rest]


def render_entry(entry: Entry) -> str:
    """Human explanation: meaning, causes, fix, failing and fixed examples."""
    lines = [f"{entry.code}  {entry.title}  [{entry.category}]", "",
             _wrap(entry.meaning), ""]
    lines.append("Why it happens:")
    for cause in entry.causes:
        lines.extend(_wrap_block("- " + cause, "  "))
    lines.append("")
    lines.extend(_wrap_block(entry.fix, "Fix: "))
    lines.append("")
    lines.extend(_render_example("Failing", entry.failing, entry))
    lines.append("")
    lines.extend(_render_example("Fixed", entry.fixed, entry))
    if entry.related:
        lines.extend(["", "Related codes: " + ", ".join(entry.related)])
    if entry.docs:
        lines.extend(["", "Docs: " + ", ".join(entry.docs)])
    lines.extend(["", "Both examples are verified against the real tool by "
                      "tests/test_htmlk_explain.py; an accepted example proves "
                      "acceptance, not a native boot."])
    return "\n".join(lines)


def render_runtime_failure(failure: RuntimeFailure) -> str:
    """Human explanation of one runtime stderr marker."""
    marker_line = failure.marker
    if failure.variants:
        marker_line += "  (kinds: " + ", ".join(failure.variants) + ")"
    lines = [f"{marker_line}  {failure.title}  [runtime failure]", "",
             f"Linux exit status: {failure.exit_code}  (stderr marker: {failure.marker})"]
    if failure.kernel_exit is not None:
        lines.append(f"Kernel QEMU test exit: {failure.kernel_exit}  "
                     f"(evidence: {failure.kernel_evidence})")
    lines.append("")
    lines.append(_wrap(runtime_failure_document(failure)["meaning"]))
    lines.extend(["", "Why it happens:"])
    for cause in failure.causes:
        lines.extend(_wrap_block("- " + cause, "  "))
    lines.append("")
    lines.extend(_wrap_block(failure.fix, "Fix: "))
    if failure.related_hk:
        lines.extend(["", "Related codes: " + ", ".join(failure.related_hk)])
    if failure.docs:
        lines.extend(["", "Docs: " + ", ".join(failure.docs)])
    lines.extend(["", "Verified by executing a witness program on generated C and "
                      "--native in " + RUNTIME_VERIFIED_BY + "; a kernel exit is "
                      "documentation evidence only."])
    return "\n".join(lines)


def _render_example(label: str, example: Example, entry: Entry) -> list[str]:
    lines: list[str] = []
    if example.kind == "source":
        lines.append(f"{label} ({example.target}) — {example.description}")
        lines.extend(_indent(example.source or ""))
        if example.produces is not None:
            where = (f"line {example.produces.line}, column {example.produces.column}"
                     if example.produces.line is not None else "document-level")
            lines.append(f"  produces {entry.code} at {where}")
            if example.produces.hint:
                lines.append(f"  hint: {example.produces.hint}")
        else:
            lines.append("  compiles cleanly for this target")
        return lines
    lines.append(f"{label} — {example.description}")
    if example.source:
        lines.extend(_indent(example.source))
    if example.bytes_hex:
        lines.append(f"  bytes: {len(example.bytes_hex) // 2} raw bytes, as described")
    if example.kind == "python":
        lines.append("  check: the guard in scripts/htmlk_fmt.py, called directly")
    if example.command:
        lines.append(f"  command: {example.command}")
    if example.produces is not None:
        lines.append(f"  produces {example.produces.code}")
        if example.produces.hint:
            lines.extend(_wrap_block(example.produces.hint, "  hint: "))
    if example.accepts:
        lines.append(f"  accepted when: {example.accepts}")
    return lines


def _wrap(text: str, width: int = 78) -> str:
    """Wrap prose to a terminal width without touching code blocks."""
    words, lines, current = text.split(), [], ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return "\n".join(lines)


def verify(entry: Entry) -> dict[str, Any]:
    """Run the entry's examples for real and return the observed evidence.

    Raises AssertionError when the catalog no longer matches the tools. Used by
    tests/test_htmlk_explain.py, which is what CI runs; `htmlk explain` itself
    stays a fast, side-effect-free lookup.
    """
    holder = tempfile.TemporaryDirectory(prefix="htmlk-explain-")
    root = Path(holder.name)
    try:
        failing_code = _verify_failing(entry, root)
        fixed_ok = _verify_fixed(entry, root)
    finally:
        holder.cleanup()
    assert failing_code == entry.code, (
        f"{entry.code}: failing example produced {failing_code}")
    assert fixed_ok, f"{entry.code}: fixed example was not accepted"
    return {"code": entry.code, "failing": failing_code, "fixed": fixed_ok}


def _module_example(example: Example, root: Path) -> Path:
    """Write an application and its module files, then name the application."""
    for relative, text in example.modules:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    app = root / "app.html"
    app.write_text(example.source or "", encoding="utf-8")
    return app


def _verify_failing(entry: Entry, root: Path) -> str:
    example = entry.failing
    if example.kind == "source":
        report = check(example.source or "", target=example.target or "linux",
                       file="<failing example>")
        assert not report["ok"], f"{entry.code}: failing example compiled"
        diagnostic = report["diagnostics"][0]
        expected = example.produces
        assert expected is not None
        assert (diagnostic["line"], diagnostic["column"]) == (
            expected.line, expected.column), (
            f"{entry.code}: position changed to "
            f"{diagnostic['line']}:{diagnostic['column']}")
        assert diagnostic["hint"] == expected.hint, (
            f"{entry.code}: hint changed to {diagnostic['hint']!r}")
        return diagnostic["code"]
    if example.kind == "module":
        report = _check_report(_module_example(example, root))
        assert not report["ok"], f"{entry.code}: failing example compiled"
        diagnostic = report["diagnostics"][0]
        expected = example.produces
        assert expected is not None
        assert (diagnostic["line"], diagnostic["column"]) == (
            expected.line, expected.column), (
            f"{entry.code}: position changed to "
            f"{diagnostic['line']}:{diagnostic['column']}")
        assert diagnostic["hint"] == expected.hint, (
            f"{entry.code}: hint changed to {diagnostic['hint']!r}")
        return diagnostic["code"]
    if example.kind == "bytes":
        path = root / "failing.html"
        path.write_bytes(bytes.fromhex(example.bytes_hex or ""))
        return _check_report(path)["diagnostics"][0]["code"]
    if example.kind == "python":
        return _python_refusal(entry, example, root)
    if example.kind == "protocol":
        return _protocol_refusal()
    if example.kind == "command":
        diagnostic = _command_code(entry, root)
        expected = example.produces
        if expected is not None and expected.hint is not None:
            assert diagnostic["hint"] == expected.hint, (
                f"{entry.code}: hint changed to {diagnostic['hint']!r}")
        return diagnostic["code"]
    raise AssertionError(f"{entry.code}: unknown example kind {example.kind!r}")


def _verify_fixed(entry: Entry, root: Path) -> bool:
    example = entry.fixed
    if example.kind == "source":
        report = check(example.source or "", target=example.target or "linux",
                       file="<fixed example>")
        return bool(report["ok"]) and len(report["generated_c_sha256"] or "") == 64
    if example.kind == "module":
        return bool(_check_report(_module_example(example, root))["ok"])
    if example.kind == "bytes":
        path = root / "fixed.html"
        path.write_bytes(bytes.fromhex(example.bytes_hex or ""))
        return bool(_check_report(path)["ok"])
    if example.kind == "python":
        return _python_accepts(entry, example, root)
    if example.kind == "protocol":
        return _protocol_accepts()
    if example.kind == "command":
        return _command_accepts(entry, root)
    raise AssertionError(f"{entry.code}: unknown example kind {example.kind!r}")


def _htmlk(argv: list[str], cwd: Path, env: dict[str, str] | None = None
           ) -> "subprocess.CompletedProcess[bytes]":
    """Run one `htmlk` command exactly as a user would, in isolation."""
    environment = dict(os.environ) if env is None else env
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "htmlk.py"), *argv],
        cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)


def _check_report(path: Path) -> dict[str, Any]:
    """The exact `check --json` document for one path."""
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "htmlk_check.py"),
         str(path), "--json"], cwd=ROOT, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
    return json.loads(done.stdout)


def _starter(root: Path) -> Path:
    """Write one checked starter file the way a beginner would."""
    path = root / "hello.html"
    if path.is_file():
        return path
    done = _htmlk(["new", "hello", "--out", "hello.html"], cwd=root)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return path


def _json(argv: list[str], root: Path, env: dict[str, str] | None = None
          ) -> dict[str, Any]:
    """Run one htmlk command that reports through the version-1 document."""
    return _json_diagnostic(_htmlk(argv, root, env))


def _rows_program(length: int) -> str:
    fields = "".join(f'<field name="v{i}" type="u64"/>' for i in range(8))
    return (f'<program><struct name="Row">{fields}</struct><main>'
            f'<array name="rows" type="Row" length="{length}"/>'
            '<print value="rows[0].v7"/><halt/></main></program>')


def _command_code(entry: Entry, root: Path) -> dict[str, Any]:
    """Drive the exact misuse in the entry and return the diagnostic it reports."""
    (root / "existing.html").write_text("KEEP_MY_EDIT\n", encoding="utf-8")
    if entry.code == "HK003_FILE":
        return _check_report(root / "helloo.html")["diagnostics"][0]
    if entry.code == "HK004_TEMPLATE":
        return _json(["new", "prnit", "--out", "first.html", "--json"], root)
    if entry.code == "HK005_EXPLAIN":
        return _json(["explain", "HK999", "--json"], root)
    if entry.code == "HK006_DEST":
        return _json(["new", "hello", "--out", "existing.html", "--json"], root)
    if entry.code == "HK007_FMT":
        _starter(root)
        return _json(["fmt", "--fragment", "--target", "linux", "hello.html",
                      "--json"], root)
    if entry.code == "HK009_FMT_WRITE":
        real = _starter(root)
        (root / "link.html").symlink_to(real)
        return _json(["fmt", "--write", "link.html", "--json"], root)
    if entry.code == "HK310_TOOLCHAIN":
        _starter(root)
        empty = root / "no-tools"
        empty.mkdir(exist_ok=True)
        environment = {"PATH": str(empty), "HOME": str(root), "LC_ALL": "C"}
        return _json(["run", "hello.html", "--json"], root, environment)
    if entry.code == "HK212_NATIVE_SCOPE":
        (root / "wide.html").write_text(_rows_program(64), encoding="utf-8")
        return _json(["check", "--native", "--target", "user", "wide.html", "--json"], root)
    raise AssertionError(f"{entry.code}: no failing command is implemented")


def _command_accepts(entry: Entry, root: Path) -> bool:
    """Prove the fixed command really is accepted."""
    if entry.code == "HK212_NATIVE_SCOPE":
        (root / "smaller.html").write_text(_rows_program(52), encoding="utf-8")
        done = _htmlk(["check", "--native", "--target", "user", "smaller.html", "--json"], root)
        return (done.returncode == 0
                and json.loads(done.stdout)["ok"] is True)
    if entry.code == "HK003_FILE":
        _starter(root)
        return _check_report(root / "hello.html")["ok"] is True
    if entry.code == "HK004_TEMPLATE":
        done = _htmlk(["new", "hello", "--out", "first.html"], root)
        return done.returncode == 0 and (root / "first.html").is_file()
    if entry.code == "HK005_EXPLAIN":
        done = _htmlk(["explain", "--list", "--json"], root)
        return done.returncode == 0 and json.loads(done.stdout)["count"] == len(CATALOG)
    if entry.code == "HK006_DEST":
        done = _htmlk(["new", "hello", "--out", "new-file.html"], root)
        return (done.returncode == 0 and (root / "new-file.html").is_file()
                and (root / "existing.html").read_text(encoding="utf-8")
                == "KEEP_MY_EDIT\n")
    if entry.code == "HK007_FMT":
        _starter(root)
        done = _htmlk(["fmt", "--check", "hello.html"], root)
        return done.returncode == 0
    if entry.code == "HK009_FMT_WRITE":
        source = ('<program>\n<main>\n<print value="42"/>\n<halt/>\n'
                  '</main>\n</program>\n')
        path = root / "real.html"
        path.write_text(source, encoding="utf-8")
        done = _htmlk(["fmt", "--write", "real.html"], root)
        return (done.returncode == 0
                and path.read_text(encoding="utf-8") ==
                '<program>\n  <main>\n    <print value="42"/>\n    <halt/>\n'
                '  </main>\n</program>\n')
    if entry.code == "HK310_TOOLCHAIN":
        # The fixed example is the escape the hint names: the same empty PATH
        # that broke the generated-C route must run the direct backend.
        _starter(root)
        empty = root / "no-tools"
        empty.mkdir(exist_ok=True)
        environment = {"PATH": str(empty), "HOME": str(root), "LC_ALL": "C"}
        done = _htmlk(["run", "hello.html", "--native"], root, environment)
        return done.returncode == 0 and done.stdout == b"42\n"
    raise AssertionError(f"{entry.code}: no fixed command is implemented")


def _json_diagnostic(done: "subprocess.CompletedProcess[bytes]") -> dict[str, Any]:
    """The first failing diagnostic of a version-1 failure document."""
    document = json.loads(done.stdout)
    assert document["ok"] is False, done.stdout
    if "diagnostics" in document:  # check/new/explain/run/build failure document
        return document["diagnostics"][0]
    for record in document.get("files", []):  # fmt per-file failure document
        if not record.get("ok"):
            return record["diagnostics"][0]
    raise AssertionError(done.stdout)


def _format_refusal(source: str) -> str:
    """Trigger the formatter's equivalence guard with a layout that lies."""
    from unittest.mock import patch

    from scripts import htmlk_fmt

    original = htmlk_fmt.canonical_layout

    def changed_layout(text: str) -> str:
        return original(text).replace('value="42"', 'value="7"')

    with patch.object(htmlk_fmt, "canonical_layout", changed_layout):
        try:
            htmlk_fmt.format_source(source)
        except UsageError as error:
            return error.code
    raise AssertionError("HK008_FMT_EQUIV: changed layout was accepted")


def _write_refusal(root: Path) -> str:
    """Trigger the atomic write guard by handing it a symlink path."""
    from scripts import htmlk_fmt

    target = root / "target.html"
    target.write_text("TARGET", encoding="utf-8")
    link = root / "link.html"
    link.symlink_to(target)
    try:
        htmlk_fmt.write_atomic(link, "NEW\n",
                               expected_sha256=sha256(b"TARGET").hexdigest())
    except UsageError as error:
        assert link.is_symlink() and target.read_text(encoding="utf-8") == "TARGET"
        return error.code
    raise AssertionError("HK009_FMT_WRITE: a symlink was written through")


def _python_refusal(entry: Entry, example: Example, root: Path) -> str:
    if entry.code == "HK008_FMT_EQUIV":
        return _format_refusal(example.source or "")
    if entry.code == "HK009_FMT_WRITE":
        return _write_refusal(root)
    raise AssertionError(f"{entry.code}: no in-process refusal is implemented")


def _python_accepts(entry: Entry, example: Example, root: Path) -> bool:
    from scripts import htmlk_fmt

    if entry.code == "HK008_FMT_EQUIV":
        source = example.source or ""
        return htmlk_fmt.format_source(source).text == htmlk_fmt.canonical_layout(source)
    if entry.code == "HK009_FMT_WRITE":
        path = root / "written.html"
        path.write_text("TARGET", encoding="utf-8")
        htmlk_fmt.write_atomic(path, "CANONICAL\n",
                               expected_sha256=sha256(b"TARGET").hexdigest())
        return path.read_text(encoding="utf-8") == "CANONICAL\n"
    raise AssertionError(f"{entry.code}: no in-process acceptance is implemented")


def _lsp_exchange(count: int) -> list[dict[str, Any]]:
    """Open `count` documents in one real bounded LSP subprocess."""
    import io

    from scripts.htmlk_lsp import recv_message, send_message

    incoming = io.BytesIO()
    good = (ROOT / "examples/human-agent-program.html").read_text(encoding="utf-8")
    send_message(incoming, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    for index in range(count):
        send_message(incoming, {
            "jsonrpc": "2.0", "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": f"file:///demo/doc-{index}.html",
                                        "version": 1, "languageId": "htmlk",
                                        "text": good}}})
    send_message(incoming, {"jsonrpc": "2.0", "id": 2, "method": "shutdown"})
    send_message(incoming, {"jsonrpc": "2.0", "method": "exit"})
    done = subprocess.run([sys.executable, str(ROOT / "scripts/htmlk_lsp.py")],
                          input=incoming.getvalue(), capture_output=True,
                          timeout=60, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    frames, output = [], io.BytesIO(done.stdout)
    while True:
        frame = recv_message(output)
        if frame is None:
            return frames
        frames.append(frame)


def _protocol_refusal() -> str:
    published = [frame["params"]["diagnostics"] for frame in _lsp_exchange(17)
                 if frame.get("method") == "textDocument/publishDiagnostics"]
    assert len(published) == 17, published
    return published[-1][0]["code"]


def _protocol_accepts() -> bool:
    published = [frame["params"]["diagnostics"] for frame in _lsp_exchange(16)
                 if frame.get("method") == "textDocument/publishDiagnostics"]
    return len(published) == 16 and all(not item for item in published)


def verify_all() -> list[dict[str, Any]]:
    """Verify every entry; returns one evidence record per code."""
    return [verify(entry) for entry in CATALOG]


def _fail(json_mode: bool, error: Exception) -> int:
    report = failure_report(None, target=None, file=None, error=error)
    if json_mode:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(render_human(report, None), file=sys.stderr)
    return 1


def run(args: argparse.Namespace) -> int:
    json_mode = bool(args.json)
    if args.list and args.code:
        return _fail(json_mode, UsageError(
            EXPLAIN_ERROR, "explain takes one code or --list, not both",
            "Run `python3 scripts/htmlk.py explain HK101`, or "
            "`python3 scripts/htmlk.py explain --list` to see them all."))
    if args.list:
        document = catalog_document()
        print(json.dumps(document, ensure_ascii=False, sort_keys=True)
              if json_mode else render_catalog(document))
        return 0
    if not args.code:
        return _fail(json_mode, UsageError(
            EXPLAIN_ERROR, "explain needs a diagnostic code or --list",
            "Run `python3 scripts/htmlk.py explain HK101`, or "
            "`python3 scripts/htmlk.py explain --list` to see them all."))
    try:
        entry = resolve(args.code)
    except UsageError as error:
        return _fail(json_mode, error)
    if isinstance(entry, RuntimeFailure):
        document = runtime_failure_document(entry)
        print(json.dumps(document, ensure_ascii=False, sort_keys=True)
              if json_mode else render_runtime_failure(entry))
        return 0
    document = explain_document(entry)
    print(json.dumps(document, ensure_ascii=False, sort_keys=True)
          if json_mode else render_entry(entry))
    return 0


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Arguments shared by `htmlk explain` and `scripts/htmlk_explain.py`."""
    parser.add_argument("code", nargs="?",
                        help="Diagnostic code (HK101_TAG or HK101) or runtime "
                             "marker (HTMLK_ARRAY_BOUNDS, HTMLK_ARRAY_BOUNDS/66)")
    parser.add_argument("--list", action="store_true",
                        help="List every documented code instead of one explanation")
    parser.add_argument("--json", action="store_true",
                        help="One version-1 document for agents")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
