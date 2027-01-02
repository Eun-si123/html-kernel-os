#!/usr/bin/env python3
"""Canonical HTMLK formatter with a verified-equivalent, fail-closed contract.

`htmlk fmt` gives humans and coding agents one deterministic layout for HTMLK
source and refuses to emit a reformatted file unless the canonical compiler
proves the change cannot alter meaning:

  python3 scripts/htmlk.py fmt app.html                 # print canonical source
  python3 scripts/htmlk.py fmt --check app.html         # non-zero if it differs
  python3 scripts/htmlk.py fmt --write app.html app2.html
  python3 scripts/htmlk.py fmt --json --check app.html

Guarantees, each checked before anything is printed or written:

1. The source must be accepted by the one canonical front-end
   (`compiler.language.parse`) and by at least one real target
   (`compiler.htmlk.compile_html` for kernel/Linux/Ring3). Broken source is
   reported through the shared version-1 diagnostic document and is never
   reformatted, guessed at or repaired.
2. The formatted text must reparse to the identical typed statement/function
   tree (tag, source-tag alias, attributes, print bytes, children) and generate
   byte-identical C for every target that accepted the original.
3. Formatting is idempotent: formatting the result again changes nothing.

This module adds no grammar, parser, interpreter or relaxed validation. It
never reorders or rewrites attributes, never rewraps `<print>` content (those
bytes are program output), and preserves `<for>`/`<main>`/`<program>` spelling
so source aliases keep their exact meaning.

Limits: only layout is canonicalised (indentation, one element per line,
attribute quoting, minimal self-closing empty elements, LF line endings, one
final newline). It does not shorten long attribute expressions, sort
attributes, rename anything, or decide a semantic style.
"""
from __future__ import annotations

import argparse
import difflib
from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.htmlk import compile_html  # noqa: E402
from compiler import modules  # noqa: E402
from compiler.language import CompileError, Node, Program, parse  # noqa: E402

if __package__:  # imported as scripts.htmlk_fmt (tests, libraries)
    from scripts.htmlk_check import read_source
    from scripts.htmlk_report import (UsageError, diagnostic_for,
                                      display_source, failure_report,
                                      render_human)
else:  # executed as scripts/htmlk_fmt.py or dispatched from scripts/htmlk.py
    from htmlk_check import read_source
    from htmlk_report import (UsageError, diagnostic_for, display_source,
                              failure_report, render_human)

INDENT = "  "
TARGETS = ("kernel", "linux", "user")
REPORT_TARGET = "linux"
FMT_ERROR = "HK007_FMT"
EQUIVALENCE_ERROR = "HK008_FMT_EQUIV"
WRITE_ERROR = "HK009_FMT_WRITE"


class LayoutError(Exception):
    """Internal refusal: a canonical layout cannot be derived from this source."""


FMT_FRAGMENT_HINT = (
    "This source parses but does not compile for kernel, linux or user yet. "
    "Combine an application with `htmlk bundle --library ...` first, or "
    "format this partial source with --fragment.")


class IncompleteProgram(CompileError):
    """The source parses, but no target compiles it yet.

    An M2 library application is the normal case: it becomes a program only
    after `htmlk bundle` adds its function libraries. The message, position,
    code and hint are the canonical compiler's own diagnostic, kept in
    `error`; `run` must not replace them with generic bundle advice.
    """

    def __init__(self, error: CompileError) -> None:
        super().__init__(str(error))
        self.error = error
        for attribute in ("code", "hint", "file", "source_text"):
            if hasattr(error, attribute):
                setattr(self, attribute, getattr(error, attribute))


@dataclass(frozen=True)
class Formatted:
    """One verified formatting result plus the evidence it was verified with."""

    source: str
    text: str
    targets: tuple[str, ...]
    ast_sha256: str
    generated_c_sha256: dict[str, str]
    module_files: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return self.text != self.source


@dataclass
class _Token:
    """A source token that has not lost anything the compiler can observe."""

    kind: str  # "document", "element", "text" or "comment"
    tag: str = ""
    attrs: list[tuple[str, str | None]] = field(default_factory=list)
    text: str = ""
    children: list["_Token"] = field(default_factory=list)


class _SourceTree(HTMLParser):
    """Token tree of the exact source, built with the compiler's own tokenizer.

    `compiler.language.KernelParser` subclasses this same `HTMLParser`, so this
    tree records precisely the callbacks the canonical parser sees. Only
    layout-bearing whitespace outside `<print>` is discarded, which the
    compiler also ignores.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.document = _Token("document")
        self.stack: list[_Token] = [self.document]

    def _append(self, token: _Token) -> _Token:
        self.stack[-1].children.append(token)
        return token

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = self._append(_Token("element", tag=tag, attrs=list(attrs)))
        self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Identical to start+end for the canonical parser, which is why an
        # empty element may be written as <tag/>.
        self._append(_Token("element", tag=tag, attrs=list(attrs)))

    def handle_endtag(self, tag: str) -> None:
        if len(self.stack) == 1 or self.stack[-1].tag != tag:
            raise LayoutError(f"unexpected closing tag </{tag}>")
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        if not data:
            return
        parent = self.stack[-1]
        if parent.tag == "print":
            if parent.children and parent.children[-1].kind == "text":
                parent.children[-1].text += data
            else:
                parent.children.append(_Token("text", text=data))
        elif data.strip():
            # The canonical parser rejects this; refuse rather than drop it.
            raise LayoutError("text outside <print>")

    def handle_comment(self, data: str) -> None:
        self._append(_Token("comment", text=data))

    def handle_decl(self, decl: str) -> None:
        raise LayoutError("declaration outside the language")

    def handle_pi(self, data: str) -> None:
        raise LayoutError("processing instruction outside the language")

    def unknown_decl(self, data: str) -> None:
        raise LayoutError("unknown declaration outside the language")


def _escape_text(text: str) -> str:
    """Escape exactly the two characters that would change the token tree.

    `<print>` bytes are program output, so `>` stays literal and the text keeps
    reading like the output it produces.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;")


# Attribute values hold typed expressions, never output. `<` and `>` are
# escaped in both directions because the documented language accepts either
# spelling and every shipped example writes `&lt;`/`&gt;`.
_ATTRIBUTE_ESCAPES = (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"),
                      ('"', "&quot;"), ("\n", "&#10;"), ("\r", "&#13;"),
                      ("\t", "&#9;"))


def _escape_attribute(value: str) -> str:
    for raw, escaped in _ATTRIBUTE_ESCAPES:
        value = value.replace(raw, escaped)
    return value


def _render(node: _Token, depth: int, lines: list[str]) -> None:
    pad = INDENT * depth
    if node.kind == "comment":
        lines.append(f"{pad}<!--{node.text}-->")
        return
    if node.kind == "text":
        raise LayoutError("print text must stay inline with its element")
    if node.kind != "element":
        raise LayoutError(f"unexpected token {node.kind!r}")
    attributes = []
    for name, value in node.attrs:
        if value is None:
            raise LayoutError(f"attribute {name!r} on <{node.tag}> has no value")
        attributes.append(f' {name}="{_escape_attribute(value)}"')
    head = f"<{node.tag}{''.join(attributes)}"
    if len(node.children) == 1 and node.children[0].kind == "text":
        if node.tag != "print":
            raise LayoutError(f"<{node.tag}> must not contain text")
        lines.append(f"{pad}{head}>{_escape_text(node.children[0].text)}</{node.tag}>")
    elif not node.children:
        lines.append(f"{pad}{head}/>")
    else:
        lines.append(f"{pad}{head}>")
        for child in node.children:
            _render(child, depth + 1, lines)
        lines.append(f"{pad}</{node.tag}>")


def canonical_layout(source: str) -> str:
    """The canonical layout of already valid source; raises on anything else."""
    tree = _SourceTree()
    tree.feed(source)
    tree.close()
    lines: list[str] = []
    for child in tree.document.children:
        _render(child, 0, lines)
    if not lines:
        raise LayoutError("source has no element")
    return "\n".join(lines) + "\n"


def _layout(source: str) -> str:
    """Layout, reported as a formatter defect rather than as a source error."""
    try:
        return canonical_layout(source)
    except LayoutError as error:
        raise UsageError(
            EQUIVALENCE_ERROR, f"cannot derive a canonical layout: {error}",
            "This is a formatter defect, not a problem with your source; the "
            "file was not changed.") from error


def _node_fingerprint(node: Node) -> dict[str, Any]:
    return {
        "tag": node.tag,
        "source_tag": node.source_tag,
        "attrs": sorted(node.attrs.items()),
        "text": "".join(node.text),
        "children": [_node_fingerprint(child) for child in node.children],
    }


def ast_fingerprint(program: Program) -> str:
    """Stable digest of everything the compiler observes about a parse.

    Source positions are excluded on purpose: formatting moves elements, and
    every diagnostic and generated-C decision is taken from tags, attributes,
    print bytes and the tree shape.
    """
    document = {
        "root_form": program.root_form,
        "statements": [_node_fingerprint(node) for node in program.statements],
        "functions": {
            name: {
                "params": list(function.params),
                "param_types": sorted(function.param_types.items()),
                "return_type": function.return_type,
                "body": [_node_fingerprint(node) for node in function.body],
            }
            for name, function in program.functions.items()
        },
    }
    return sha256(json.dumps(document, sort_keys=True, ensure_ascii=False)
                 .encode("utf-8")).hexdigest()


def format_source(source: str, *, target: str | None = None,
                  require_program: bool = True,
                  path: str | None = None) -> Formatted:
    """Format valid source and prove the result cannot change meaning.

    `target` requires that one real target compiles the source. Without it the
    source must compile for at least one of kernel/Linux/Ring3 unless
    `require_program` is false (`--fragment`); every accepting target is
    verified either way, and the formatted text must always reparse to the
    identical tree.

    `path` is the file the source came from, so module imports resolve exactly
    as they do for `htmlk check` and `htmlk build`.  Formatting never expands an
    import: the canonical layout keeps the declaration where the author put it
    and only the *resolved* document is compared before and after.
    """
    # One resolution for the source and one for the formatted text: a module
    # fragment is checked inside the same synthetic entrypoint `check` uses.
    document = modules.prepare(source, path=path, fragment_ok=True)
    # The Linux target is the most permissive parse (it accepts <input> and
    # lifts the loop/step caps), so it is the syntax gate for layout; the
    # per-target compile_html loop below still settles which targets accept it.
    # A syntax error in the resolved document is reported in the file and line
    # it came from, exactly as `htmlk check` reports it.
    try:
        before = parse(document.text, target="linux")
    except CompileError as error:
        raise modules.translate(error, document) from error
    formatted = _layout(source)
    reformat = modules.prepare(formatted, path=path, fragment_ok=True)
    after = parse(reformat.text, target="linux")
    before_ast, after_ast = ast_fingerprint(before), ast_fingerprint(after)
    if before_ast != after_ast:
        raise UsageError(
            EQUIVALENCE_ERROR, "formatter would change the checked program tree",
            "This is a formatter defect, not a problem with your source; the "
            "file was not changed. Please report the source in an Issue.")

    digests: dict[str, str] = {}
    errors: dict[str, CompileError] = {}
    for name in TARGETS:
        try:
            digests[name] = sha256(
                compile_html(document.text, target=name).encode("utf-8")).hexdigest()
        except CompileError as error:
            # The composed document is what compiled; the diagnostic belongs to
            # the file the offending line really came from (the application or
            # an imported module), so `file`, line, caret and hint all match
            # `htmlk check` for the same source.
            errors[name] = modules.translate(error, document)
    if not digests:
        chosen = target if target in errors else (
            REPORT_TARGET if REPORT_TARGET in errors else TARGETS[0])
        if require_program:
            raise IncompleteProgram(errors[chosen])
    if target is not None and target not in digests:
        raise errors[target]

    for name in list(digests):
        try:
            reformatted = compile_html(reformat.text, target=name)
        except CompileError as error:
            raise UsageError(
                EQUIVALENCE_ERROR,
                f"formatted source no longer compiles for {name}: {error}",
                "This is a formatter defect, not a problem with your source; "
                "the file was not changed.") from error
        if sha256(reformatted.encode("utf-8")).hexdigest() != digests[name]:
            raise UsageError(
                EQUIVALENCE_ERROR,
                f"formatting would change generated C for the {name} target",
                "This is a formatter defect, not a problem with your source; "
                "the file was not changed.")

    if _layout(formatted) != formatted:
        raise UsageError(
            EQUIVALENCE_ERROR, "formatter output is not idempotent",
            "This is a formatter defect, not a problem with your source; the "
            "file was not changed.")

    return Formatted(source=source, text=formatted,
                     targets=tuple(name for name in TARGETS if name in digests),
                     ast_sha256=before_ast, generated_c_sha256=digests,
                     module_files=document.modules)


def _duplicate_argument(files: list[str]) -> tuple[str, str] | None:
    """Return the first two arguments that resolve to one existing file.

    Every file is read before anything is written, so the same path given
    twice (directly, as another spelling, through a symlink or hard link)
    would format once and then fail its own stale-hash check, leaving a
    partial write. Identify files by (device, inode) when they exist and by
    their resolved path otherwise, and refuse before any read or write.
    """
    seen: dict[object, str] = {}
    for path in files:
        if path == "-":
            continue
        try:
            info = os.stat(path)
            key: object = (info.st_dev, info.st_ino)
        except OSError:
            key = os.path.normcase(os.path.realpath(path))
        if key in seen:
            return seen[key], path
        seen[key] = path
    return None


def write_atomic(path: Path, text: str, *, expected_sha256: str) -> None:
    """Replace one regular file atomically, and only if it is still the file read.

    A symlink, a directory, a missing file or a file edited after it was read
    is refused: the formatter must never write through a link, create a
    directory or overwrite someone else's concurrent edit.
    """
    if path.is_symlink():
        raise UsageError(WRITE_ERROR, f"refusing to write through symlink {path}",
                         "Format the real file path instead of a link.")
    if not path.is_file():
        raise UsageError(WRITE_ERROR, f"{path} is not an existing regular file",
                         "htmlk fmt never creates files or directories.")
    if sha256(path.read_bytes()).hexdigest() != expected_sha256:
        raise UsageError(WRITE_ERROR, f"{path} changed while it was being formatted",
                         "Read the file again and re-run fmt; nothing was overwritten.")
    fd, staging = tempfile.mkstemp(prefix=".htmlk-fmt-", dir=path.parent)
    stage = Path(staging)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(stage, path.stat().st_mode & 0o777)
        os.replace(stage, path)
    finally:
        stage.unlink(missing_ok=True)


def _usage_error(message: str, hint: str) -> UsageError:
    return UsageError(FMT_ERROR, message, hint)


def _incomplete_hint(error: IncompleteProgram, hint: str | None) -> str | None:
    """Keep the compiler's own hint; add bundle advice only when it applies.

    The bundle/--fragment advice is true for a library application, whose only
    failure is an `undefined function` call that `htmlk bundle --library`
    supplies. Any other compile failure (a bad expression, a typo, a boolean
    where a number belongs) keeps its canonical code, position and hint —
    sending that author to `bundle` would prescribe the wrong repair.
    """
    message = diagnostic_for(error.error).message
    if not message.startswith("undefined function "):
        return hint
    return f"{hint} {FMT_FRAGMENT_HINT}" if hint else FMT_FRAGMENT_HINT


def _diff(source: str, formatted: str, path: str) -> str:
    name = path.lstrip("/")
    return "".join(difflib.unified_diff(
        source.splitlines(keepends=True), formatted.splitlines(keepends=True),
        fromfile=f"a/{name}", tofile=f"b/{name}", n=2))


def _entry(path: str, result: Formatted, target: str | None,
           *, include_text: bool,
           module_files: tuple[str, ...] = ()) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "schema_version": 1, "ok": True, "file": path, "target": target,
        "changed": result.changed, "targets": list(result.targets),
        "source_sha256": sha256(result.source.encode("utf-8")).hexdigest(),
        "formatted_sha256": sha256(result.text.encode("utf-8")).hexdigest(),
        "source_bytes": len(result.source.encode("utf-8")),
        "formatted_bytes": len(result.text.encode("utf-8")),
        "ast_sha256": result.ast_sha256,
        "generated_c_sha256_by_target": dict(result.generated_c_sha256),
        "generated_c_verified": bool(result.targets),
        "fragment": not result.targets,
        "semantics_verified": True, "idempotent": True, "written": False,
    }
    if include_text:
        entry["formatted"] = result.text
    if module_files:
        entry["modules"] = list(module_files)
    return entry


def run(args: argparse.Namespace) -> int:
    json_mode = bool(args.json)
    mode = "check" if args.check else "write" if args.write else "preview"
    files = list(args.files)

    if mode == "preview" and len(files) > 1 and not json_mode:
        return _fail(args, _usage_error(
            "preview prints one formatted source to standard output",
            "Use --write to format several files, --check to test them, or "
            "preview one file at a time. --json can report several previews."))
    if args.fragment and args.target:
        return _fail(args, _usage_error(
            "--fragment and --target ask for opposite checks",
            "--target requires that target to compile; --fragment exists for a "
            "source that is not a whole program yet. Use one or the other."))
    if "-" in files and (len(files) != 1 or mode != "preview"):
        return _fail(args, _usage_error(
            "standard input is available only for a single preview",
            "Use a real file path with --check or --write; stdin cannot be "
            "verified against a file or replaced."))
    duplicate = _duplicate_argument(files)
    if duplicate is not None:
        first, second = duplicate
        return _fail(args, _usage_error(
            f"duplicate file argument: {first} and {second} are the same file",
            "Pass each file once. fmt checks every file before writing, so a "
            "repeated path would collide with its own first write; nothing "
            "was formatted or written."))

    records: list[dict[str, Any]] = []
    plans: list[Formatted | None] = []
    sources: dict[str, str | None] = {}
    failures = 0
    for path in files:
        source: str | None = None
        try:
            source = sys.stdin.read() if path == "-" else read_source(path)
            if not source:
                raise ValueError("source is empty")
            result = format_source(source, target=args.target,
                                   require_program=not args.fragment,
                                   path=None if path == "-" else path)
        except (OSError, UnicodeError, ValueError, LayoutError) as error:
            # Draw the caret in the bytes the diagnostic is about: an imported
            # module's own source when the error came from there, else this one.
            sources[path] = display_source(error, source)
            record = failure_report(source, target=args.target,
                                    file=path, error=error)
            if isinstance(error, IncompleteProgram):
                record["diagnostics"][0]["hint"] = _incomplete_hint(
                    error, record["diagnostics"][0]["hint"])
            records.append(record)
            plans.append(None)
            failures += 1
            continue
        sources[path] = source
        records.append(_entry(path, result, args.target,
                              include_text=mode == "preview" and json_mode,
                              module_files=result.module_files))
        plans.append(result)

    if mode == "write" and not failures:
        for index, (path, result) in enumerate(zip(files, plans)):
            if result is None or not result.changed:
                continue
            try:
                write_atomic(Path(path), result.text,
                             expected_sha256=sha256(
                                 result.source.encode("utf-8")).hexdigest())
            except (OSError, ValueError) as error:
                records[index] = failure_report(result.source, target=args.target,
                                                file=path, error=error)
                failures += 1
                continue
            records[index]["written"] = True

    changed = sum(1 for record in records
                  if record.get("ok") and record.get("changed"))
    needs_formatting = mode == "check" and changed > 0
    document = {
        "schema_version": 1, "ok": failures == 0 and not needs_formatting,
        "command": "fmt", "mode": mode,
        "files": records,
        "summary": {
            "files": len(records), "changed": changed,
            "unchanged": sum(1 for record in records
                             if record.get("ok") and not record.get("changed")),
            "failed": failures,
        },
    }

    if json_mode:
        print(json.dumps(document, ensure_ascii=False, sort_keys=True))
    else:
        for record, path in zip(records, files):
            if not record.get("ok"):
                print(render_human(record, sources[path]), file=sys.stderr)
        if mode == "preview":
            if plans[0] is not None:
                sys.stdout.write(plans[0].text)
        elif mode == "check":
            for path, result in zip(files, plans):
                if result is not None and result.changed:
                    print(_diff(result.source, result.text, path), end="")
            if changed:
                print(f"{changed} of {len(records)} files need formatting")
            elif not failures:
                print(f"all {len(records)} files already formatted")
        else:
            for record in records:
                if record.get("ok"):
                    print(f"{record['file']}: "
                          f"{'formatted' if record['written'] else 'unchanged'}")
            print(f"{changed} of {len(records)} files rewritten")

    if failures:
        return 1
    if mode == "check" and changed:
        return 1
    return 0


def _fail(args: argparse.Namespace, error: Exception) -> int:
    report = failure_report(None, target=args.target, file=None, error=error)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(render_human(report, None), file=sys.stderr)
    return 1


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Arguments shared by `htmlk fmt` and `scripts/htmlk_fmt.py`."""
    parser.add_argument("files", nargs="+", metavar="FILE",
                        help="HTML Kernel source files; '-' previews standard input")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true",
                       help="Write nothing; exit non-zero if any file is not canonical")
    group.add_argument("--write", action="store_true",
                       help="Rewrite each changed file in place (atomic, regular files only)")
    parser.add_argument("--target", choices=TARGETS, default=None,
                        help="Require this target to compile (default: every accepting target)")
    parser.add_argument("--fragment", action="store_true",
                        help="Allow a source that only parses, such as a library application "
                             "awaiting `htmlk bundle` (no target has to compile)")
    parser.add_argument("--json", action="store_true",
                        help="One version-1 document for agents")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
