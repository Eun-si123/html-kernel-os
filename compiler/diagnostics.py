"""Stable, machine-readable diagnostics for the existing HTML Kernel compiler.

This is a presentation layer only: it never reparses or relaxes the
language grammar. compile_html remains the single authoritative validator.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from difflib import get_close_matches
from hashlib import sha256
import re
from typing import Any

from .htmlk import compile_html
from . import modules
from .language import (
    ALLOWED, CHILDREN, REQUIRED, INT_TYPES, CompileError, MAX_SOURCE_BYTES,
    MAX_NODES, MAX_RUNTIME_STEPS, MAX_LOOP_TIMES, MAX_ARRAY_LENGTH,
    MAX_SWITCH_CASES,
    MAX_ARRAY_DECLS, MAX_FUNCTIONS, MAX_FUNCTION_ARGS, MAX_FUNCTION_DEPTH,
    MAX_OUTPUT_BYTES, source_size_error,
)

LOCATION = re.compile(r"^line (?P<line>[0-9]+), column (?P<column>[0-9]+): (?P<message>.*)$", re.S)
BAD_TAG = re.compile(r"<([a-z][a-z0-9_-]*)> is not allowed under ")
BAD_ATTRS = re.compile(r"invalid attributes on <([a-z][a-z0-9_-]*)>")
MISSING_VALUE = re.compile(r"missing values? for attributes? .*on <([a-z][a-z0-9_-]*)>")
# A flat <elseif> chain is placed, not nested; its rejections keep one code.
CHAIN_ERRORS = (
    "must directly follow an </if>, </elseif> or </elif>",
    "the branch before this <else> already ends with <else>",
    "cannot follow a final <else>",
    "cannot continue a <switch>",
)
# A <switch> is placed and read as it is lowered; its rejections keep one code.
SWITCH_ERRORS = (
    "needs at least one <case>",
    "may contain at most one <default>",
    "cannot follow the final <default>",
    "duplicate <case> value",
    "must be an integer literal",
    "supports at most",
)


@dataclass(frozen=True)
class Diagnostic:
    severity: str
    code: str
    message: str
    line: int | None
    column: int | None
    hint: str | None


def hint_for(message: str) -> tuple[str, str | None]:
    chain = next((fragment for fragment in CHAIN_ERRORS if fragment in message), None)
    if chain:
        return "HK108_CHAIN", (
            'Place each <elseif test="..."> (or <elif>) directly after the </if> '
            'or </elseif> it continues, at the same level, and at most one <else> '
            'after it; <else> is also accepted as the final child of <if>.')
    switch = next((fragment for fragment in SWITCH_ERRORS if fragment in message), None)
    if switch:
        return "HK110_SWITCH", (
            'Write <switch expr="..."> as one or more <case value="N"> and at '
            'most one final <default>; every case value is a unique integer '
            'literal and is compared with the subject once.')
    if "direct x86-64 backend" in message:
        return "HK212_NATIVE_SCOPE", (
            'The direct machine-code backend has no struct parameters or struct '
            'arrays. Build the generated-C target (kernel, linux or user) '
            'without --native, or pass scalars and one <let> per struct value.')
    tag = BAD_TAG.search(message)
    if tag:
        name = tag.group(1)
        close = get_close_matches(name, sorted(CHILDREN), n=1, cutoff=0.65)
        hint = (f"Did you mean <{close[0]}>?" if close else
                "Use only documented HTML Kernel tags and valid parent elements.")
        return "HK101_TAG", hint
    attrs = MISSING_VALUE.search(message)
    if attrs:
        allowed = ", ".join(sorted(ALLOWED.get(attrs.group(1), set())))
        return "HK102_ATTRS", (f"Allowed attributes: {allowed or '(none)'}. "
                              'Write every attribute as name="value"; a bare name has no value.')
    attrs = BAD_ATTRS.search(message)
    if attrs:
        allowed = ", ".join(sorted(ALLOWED.get(attrs.group(1), set())))
        return "HK102_ATTRS", (f"Allowed attributes: {allowed or '(none)'}. "
                              "Use documented names and quoted values; value semantics are target-specific.")
    if "<let> requires value= or a struct type=" in message or "requires value=; only a declared" in message:
        allowed = ", ".join(sorted(ALLOWED.get("let", set())))
        return "HK102_ATTRS", (f"Allowed attributes: {allowed}. "
                              'Write <let name="x" value="1"/> for a scalar, or '
                              '<let name="p" type="Point"/> for a declared struct.')
    if "unexpected closing tag" in message or "expected closed" in message:
        return "HK103_NESTING", "Close each tag in reverse opening order; use <halt/> for empty tags."
    if ("declarations / DOCTYPE" in message or "processing instructions" in message
            or "unknown declarations" in message):
        return "HK106_DOCUMENT", ("This is not browser HTML: remove the DOCTYPE or processing "
                                  "instruction and start with <kernel> or <program>.")
    if "only complete <!--" in message or "comments within <print>" in message:
        return "HK107_COMMENT", ("Close every comment with -->; comments may sit between "
                                 "statements but never inside <print>.")
    if "arch" in message and "x86_64" in message:
        return "HK104_ARCH", 'Start with <kernel arch="x86_64">.'
    if "user target requires" in message or "user output" in message:
        return "HK210_USER_TARGET", (
            "Ring3 user programs need a final unconditional <print> followed by <halt/>; "
            "at most eight report syscalls.")
    if "halt code is only valid" in message:
        return "HK211_TARGET", 'Use <halt/> on kernel/Linux or --target user for <halt code="7"/>.'
    if "cannot be a symlink" in message:
        return "HK003_FILE", "Pass the real file path; htmlk never follows a symlink."
    if "is already exported by" in message or "already defined" in message:
        return "HK233_SYMBOL", (
            "All modules share one function namespace; rename one of the "
            "duplicate functions so every name is defined once.")
    if "circular module import" in message:
        return "HK231_CYCLE", (
            "Imports must form a tree: remove the import that closes the cycle.")
    if any(part in message for part in (
            "escapes the program directory", "symbolic link", "does not exist",
            "is not a regular file", "cannot be read", "must be relative",
            "not valid UTF-8", "must use forward slashes")):
        return "HK232_PATH", (
            "An import is a relative .html path inside the program's own "
            "directory: no absolute path, no '..' escape and no symlink.")
    if any(part in message for part in (
            "nest at most", "module files are supported",
            "resolved document exceeds", "module imports need a real file path")):
        return "HK234_LIMIT", (
            "Modules are bounded: import fewer files, nest less deeply, or "
            "compile a source that was read from a real file path.")
    if "<import>" in message or ("module" in message and "exports no" in message):
        return "HK230_IMPORT", (
            'Declare an import as a self-closing direct child of the root: '
            '<import path="./lib/math.html"/>.')
    if "source exceeds" in message or "too many" in message or "exceeds" in message:
        return "HK301_BOUNDS", "Reduce input size, nesting, loop count, or static output budget."
    if "outside" in message and "range" in message:
        return "HK202_TYPE", (
            "Use a literal that fits the declared type, or an explicit "
            "u32(...)/u64(...)/i32(...)/i64(...) conversion.")
    if "invalid expression" in message:
        return "HK201_EXPR", ('Use a typed expression in quotes; raw < or HTML &lt; are supported '
                              'inside an attribute.')
    if "name" in message or "type" in message:
        return "HK202_TYPE", "Use declared ASCII names with explicit u32/u64/i32/i64 types."
    if "text is only allowed" in message:
        return "HK105_TEXT", 'Place printable text inside <print>...</print>.'
    return "HK100_COMPILE", None


def diagnostic_from(error: Exception) -> Diagnostic:
    message = str(error)
    line = column = None
    matched = LOCATION.fullmatch(message)
    if matched:
        line = int(matched.group("line"))
        column = int(matched.group("column"))
        message = matched.group("message")
    code, hint = hint_for(message)
    # A module diagnostic already knows its stable code and its own advice.
    code = getattr(error, "code", None) or code
    hint = getattr(error, "hint", None) or hint
    if isinstance(error, UnicodeError):
        code, hint = "HK002_UTF8", "Save the file as valid UTF-8 without replacing invalid bytes."
    elif isinstance(error, OSError):
        code, hint = "HK003_FILE", "Confirm the input file exists and is readable."
    return Diagnostic("error", code, message, line, column, hint)


def check(source: str, *, target: str, file: str, anchor: bool = False) -> dict[str, Any]:
    result, _ = check_with_c(source, target=target, file=file, anchor=anchor)
    return result


def check_with_c(source: str, *, target: str, file: str,
                 anchor: bool = False) -> tuple[dict[str, Any], str | None]:
    """Return diagnostics and the exact validated C from one compiler invocation.

    Keep the existing check() schema unchanged for CLI and LSP clients.  Module
    imports are resolved first, so exactly one composed document is compiled and
    every diagnostic is translated back to the file it came from.

    `anchor` is for a client that can only show one document (the editor): a
    diagnostic from an imported module is then reported at the import
    declaration in the checked file, and the message names the module. The CLI
    keeps the precise file, so a terminal can point at the real line.
    """
    data = source.encode("utf-8")
    result: dict[str, Any] = {
        "schema_version": 1, "ok": False, "file": file,
        "target": target, "source_sha256": sha256(data).hexdigest(),
        "diagnostics": [], "generated_c_sha256": None,
    }
    document = None
    try:
        if len(data) > MAX_SOURCE_BYTES:
            raise source_size_error()
        document = modules.prepare(source, path=file, fragment_ok=True)
        c = compile_html(document.text, target=target)
    except (CompileError, UnicodeError, ValueError) as error:
        if document is not None:
            error = modules.translate(error, document)
            if anchor and getattr(error, "file", None) not in (None, file):
                error = _anchored(error, document, file)
        result["file"] = getattr(error, "file", None) or file
        result["diagnostics"] = [asdict(diagnostic_from(error))]
        return result, None
    result["ok"] = True
    result["generated_c_sha256"] = sha256(c.encode("utf-8")).hexdigest()
    if document.fragment:
        result["kind"] = "module"
    if document.resolved:
        result["resolved_sha256"] = document.digest
        result["modules"] = document.manifest()
    return result, c


def _anchored(error: CompileError, document, file: str) -> CompileError:
    """Re-report a module error at the import declaration inside *file*."""
    anchor = document.anchor(getattr(error, "file", ""))
    if anchor is None:
        return error
    line, column = anchor
    matched = LOCATION.fullmatch(str(error))
    message = matched.group("message") if matched else str(error)
    return modules.ModuleError(
        f"line {line}, column {column}: in {getattr(error, 'file', '')}: {message}",
        file=file, code=getattr(error, "code", None),
        hint=getattr(error, "hint", None), line=line, column=column)


def describe() -> dict[str, Any]:
    """Agent-readable supported grammar assembled from canonical tables.

    This is a discoverable SUBSET declaration, not a general HTML or LSP
    language-server specification; semantic constraints remain in compiler.
    """
    return {
        "schema_version": 1, "dialect": "HTML Kernel Language",
        "syntax": "strict HTML-shaped, not browser/DOM HTML",
        "supported_targets": ["kernel", "linux", "user"],
        "entrypoint": '<kernel arch="x86_64"><onboot>...</onboot></kernel>',
        "tags": {
            tag: {
                "parents": sorted(
                    {"(document)" if parent is None else parent for parent in parents}
                    | ({"main", "program"} if "onboot" in parents else set())
                ),  # actual validated <main> alias uses the same onboot AST
                "attributes": sorted(ALLOWED[tag]),
                "required_attributes": sorted(REQUIRED.get(tag, set())),
            }
            for tag, parents in sorted(CHILDREN.items())
        },
        "types": sorted(INT_TYPES),
        "limits": {
            "source_bytes": MAX_SOURCE_BYTES, "ast_nodes": MAX_NODES,
            "estimated_steps": MAX_RUNTIME_STEPS,
            "estimated_output_bytes": MAX_OUTPUT_BYTES,
            "loop_max": MAX_LOOP_TIMES, "switch_cases": MAX_SWITCH_CASES,
            "array_length": MAX_ARRAY_LENGTH,
            "array_declarations": MAX_ARRAY_DECLS,
            "functions": MAX_FUNCTIONS, "function_parameters": MAX_FUNCTION_ARGS,
            "function_depth": MAX_FUNCTION_DEPTH,
            "module_files": modules.MAX_MODULES,
            "module_depth": modules.MAX_MODULE_DEPTH,
            "module_path_bytes": modules.MAX_PATH_BYTES,
        },
        "notes": [
            "Use quoted attribute expressions; raw < and > or &lt; and &gt; are equivalent. Escape literal ampersands when needed.",
            "A let type is optional: infer from the initializer; literal-only expressions default to u64 or i64 when a negative literal is present. Assignments do not change the inferred type.",
            "In main/onboot and functions, if/else/repeat/while bodies have separate local scopes; initializers see earlier bindings and local names do not escape.",
            "for name/from/to is an inclusive ascending literal u64 range of 1..64 iterations; its local index is reset each iteration.",
            "array values is a comma-separated list of 1..64 decimal integer literals, with optional type; otherwise explicit type and length are required.",
            "A value struct is declared once at the document root: <struct name=\"Point\"><field name=\"x\" type=\"i64\"/></struct> (1..8 fields, at most 16 structs). <let name=\"p\" type=\"Point\"/> zero-initialises it; read p.x and write <set name=\"p.x\" value=\"...\"/>. Structs are values: no literal, pointer, comparison, parameter or return yet.",
            "A program may omit main for direct statements only; do not mix this short form with main or function definitions.",
            "A flat branch chain writes <if>...</if> then <elseif test=\"...\">...</elseif> (alias <elif>) at the same level and at most one final <else>; it lowers to the same nested tree as <else><if>, so chains cost no nesting depth.",
            "A <switch expr=\"...\"> holds one typed subject and only <case value=\"N\"> children plus at most one final <default>; a case value is an integer literal, values must differ, and at most 64 cases are accepted. It lowers to the same <if>/<else> tree, and a subject that is not a bare variable or literal is evaluated once through a temporary <let> named htmlk_switch_N.",
            "A <struct> name is a function parameter type (params=\"p:Point\", passed by value: the callee owns a copy) and an <array> element type (fixed length, zero-initialised). Read p.x or pts[i].x, write <set name=\"p.x\"> or <set name=\"pts[i].x\">; a whole element, a field or a number is never copied into a struct parameter implicitly.",
            "Static work and output bounds take the worst if/else branch; both branches are checked, sequential work adds, and loops stay bounded.",
            "Literal-only integer array indices are checked using native wrapping arithmetic; all generated accesses retain runtime guards.",
            "Native Ring3 user output is bounded and requires a final print then halt.",
            "Only supported tags and attributes compile; no DOM scripting, JS, or browser HTML semantics.",
            "For native Linux/Ring3 apps, <program><main> aliases <kernel><onboot> with identical typed semantics; kernel target requires <kernel>.",
            "Modules: an import is resolved before parsing, not a new statement. Write <import path=\"./lib/math.html\"/> as a direct child of the <kernel> or <program> root. A module file is a function fragment: <function> exports and its own <import> declarations, no root and no entrypoint.",
            "An import path is relative to the importing file, ends with .html and stays inside the program's own directory: absolute paths, '..' escapes, symlinks and non-regular files are compile errors (HK230-HK234). Circular imports, duplicate function names across files, more than 16 modules or nesting deeper than 4 are rejected.",
            "Each module is expanded once in document order, then exactly one composed document is parsed and compiled, so <import> never guesses, never downloads and never resolves a package name.",
            "Check source with scripts/htmlk_check.py before building a native artifact.",
        ],
        "example": "examples/human-agent-hello.html",
    }
