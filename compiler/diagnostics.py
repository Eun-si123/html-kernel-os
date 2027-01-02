"""Stable, machine-readable diagnostics for the existing HTML Kernel compiler.

This is a presentation layer only: it never reparses or relaxes the
language grammar. compile_html remains the single authoritative validator.
Context-aware hint rules live in compiler/hint_rules.py and are re-exported
here unchanged.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import re
from typing import Any

from .htmlk import compile_html
from . import ir, modules, target_matrix
from . import language, parser_core
from .numeric_types import check_untimed_user
from .language import (
    ALLOWED, CHILDREN, REQUIRED, TAG_ALIASES, INT_TYPES, SCALAR_TYPES,
    CompileError,
    MAX_SOURCE_BYTES, MAX_LINUX_SOURCE_BYTES,
    MAX_NODES, MAX_RUNTIME_STEPS, MAX_LOOP_TIMES, MAX_ARRAY_LENGTH,
    MAX_LINUX_LOOP_TIMES, MAX_SWITCH_CASES, MAX_ELSEIF_CLAUSES, MAX_BYTES_LENGTH, MAX_BYTES_DECLS,
    MAX_ARRAY_DECLS, MAX_LINUX_ARRAY_LENGTH, MAX_LINUX_ARRAY_DECLS,
    MAX_FUNCTIONS, MAX_FUNCTION_ARGS, MAX_LINUX_FUNCTION_ARGS, MAX_FUNCTION_DEPTH,
    VOID_TYPE, VOID_VALUE_ERROR,
    MAX_STACK_BUDGET, MAX_DEFAULT_DEPTH,
    MAX_OUTPUT_BYTES, MAX_STRUCTS, MAX_STRUCT_FIELDS, MAX_STRUCT_DEPTH,
    BYTES_TYPE, BYTES_TEXT_ESCAPES, INPUT_KIND, READ_MODES,
    MAX_NESTING, MAX_LINUX_NODES, MAX_LINUX_NESTING, MAX_LINUX_STRUCTS,
    MAX_LINUX_STRUCT_FIELDS, MAX_LINUX_STRUCT_DEPTH, MAX_LINUX_SWITCH_CASES,
    MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_DEPTH, MAX_LINUX_PRINT_TEXT_BYTES,
    MAX_LINUX_STATIC_BYTES, MAX_LINUX_LOCAL_ARRAY_LENGTH,
    MAX_LINUX_CHAIN_STACK,
    source_size_error,
)
from .hint_rules import (
    CAP_REASON, BAD_TAG, BAD_ATTRS, MISSING_VALUE, CHAIN_ERRORS, SWITCH_ERRORS,
    ARRAY_LIMIT, ARRAY_LENGTH_LIMIT, ARRAY_LOCAL_LIMIT, FOR_LIMIT, REPEAT_LIMIT,
    INDEX_LIMIT, WORK_LIMIT,
    BOOLEAN_AS_NUMBER, NUMBER_AS_CONDITION, BOOL_AS_NUMBER, NUMBER_AS_BOOL,
    BOOL_ORDER, BOOL_NAME, BOOL_ARRAY, BOOL_CONVERSION,
    TYPE_LOOKALIKES, DECLARED_NAME, FUNCTION_NAMES, FUNCTION_PARAMS,
    UNKNOWN_ATTR, STRUCT_ARGUMENT, ATTR_VALUE, EXPRESSION_ALPHABET,
    _array_limit_hint, _scalar_type_phrase, _SourceContext, _operator_in_line,
    _looks_like_text, _operator_habit_hint, _declared_names, _function_names,
    _unknown_attr_suggestion, _user_missing_halt, _hint_for,
)

LOCATION = re.compile(r"^line (?P<line>[0-9]+), column (?P<column>[0-9]+): (?P<message>.*)$", re.S)

# Runtime failure contract: the stderr marker and Linux exit status a checked
# program produces when it traps at run time. The generated C path in
# compiler/htmlk.py and the direct x86-64 backend in compiler/native_x86.py
# write the same bytes and exits; 65/66 are inline literals in both backends
# and 67/68 have named constants there (INPUT_ERROR_EXIT, STACK_OVERFLOW_EXIT).
# This module is imported by the browser compiler bundle, which ships
# diagnostics.py without native_x86.py, so native_x86 is read lazily in
# runtime_failures() and these literals are the fallback.
# tests/test_runtime_failures.py runs a witness per RUNTIME_FAILURES row on the
# generated C path and --native and pins the generated C text to this table.
DIVIDE_BY_ZERO_EXIT = 65
ARRAY_BOUNDS_EXIT = 66
INPUT_ERROR_EXIT = 67
STACK_OVERFLOW_EXIT = 68

# Python AST node class names the compiler prints in "unsupported expression
# syntax: <Name>". Each is replaced by what the reader actually wrote; a class
# name that is not listed falls back to plain language too.
AST_SYNTAX_PLAIN = {
    "Constant": ("only integer literals and lowercase true/false are values; text "
                 "goes in <print>...</print> and there is no float or None literal"),
    "Compare": ("chained comparison is not supported; compare two values at a "
                "time and join them with and, e.g. a < b and b < c"),
    "IfExp": "conditional expression (a if c else b) is not supported; use <if>",
    "List": "list literal is not supported; use <array>",
    "Tuple": "tuple literal is not supported; use <array>",
    "Set": "set literal is not supported",
    "Dict": "dict literal is not supported",
    "Lambda": "lambda is not supported; declare a <function>",
    "NamedExpr": "assignment expression (:=) is not supported; use <let> or <set>",
    "Subscript": "this subscript form is not supported; read one element with a[i]",
    "Slice": "slice syntax a[0:1] is not supported; index one element with a[i]",
    "Attribute": "this attribute access is not supported",
    "Call": "this call syntax is not supported",
    "Starred": "starred expression (*x) is not supported",
    "JoinedStr": "f-string is not supported; use <print>text</print> and separate values",
    "FormattedValue": "f-string is not supported; use <print>text</print> and separate values",
    "Await": "await is not supported",
    "Yield": "yield is not supported",
    "YieldFrom": "yield is not supported",
    "GeneratorExp": "generator expression is not supported",
    "ListComp": "list comprehension is not supported",
    "SetComp": "set comprehension is not supported",
    "DictComp": "dict comprehension is not supported",
}


def _plain_message(message: str, ctx: _SourceContext) -> str:
    """Rewrite compiler-internal wording into plain user-facing language."""
    syntax = re.match(r"unsupported expression syntax: ([A-Za-z_][A-Za-z_0-9]*)", message)
    if syntax:
        return AST_SYNTAX_PLAIN.get(syntax.group(1), "this expression form is not supported")
    if message == "unsupported binary operator":
        operator = _operator_in_line(ctx.line_text())
        if operator == "**":
            return "operator '**' (power) is not supported: use * and a loop"
        if operator == "//":
            return ("operator '//' (floor division) is not supported: use / for "
                    "integer division")
        if operator == "@":
            return "operator '@' is not supported"
        return "unsupported operator: HTMLK has + - * / % & | ^ << >> only"
    unknown = re.match(r"unknown struct type '([^']+)'", message)
    if unknown and unknown.group(1).lower() in TYPE_LOOKALIKES:
        return (f"'{unknown.group(1)}' is not an HTMLK type; use a built-in scalar type "
                f"({_scalar_type_phrase()}) or a declared <struct>")
    if ("user target requires a final unconditional top-level <print> before <halt/>"
            in message and _user_missing_halt(ctx.source)):
        return "user target needs <halt/> after the final top-level <print>"
    return message


@dataclass(frozen=True)
class Diagnostic:
    severity: str
    code: str
    message: str
    line: int | None
    column: int | None
    hint: str | None


def hint_for(message: str) -> tuple[str, str | None]:
    """Code and hint for one compiler message without source context."""
    return _hint_for(message, _SourceContext())


def diagnostic_from(error: Exception, *, source: str | None = None,
                    target: str | None = None) -> Diagnostic:
    message = str(error)
    line = column = None
    matched = LOCATION.fullmatch(message)
    if matched:
        line = int(matched.group("line"))
        column = int(matched.group("column"))
        message = matched.group("message")
    ctx = _SourceContext(source, line, column, target)
    code, hint = _hint_for(message, ctx)
    message = _plain_message(message, ctx)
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


def check_with_c(source: str, *, target: str, file: str, anchor: bool = False,
                 untimed: bool = False) -> tuple[dict[str, Any], str | None]:
    """Return diagnostics and the exact validated C from one compiler invocation.

    Keep the existing check() schema unchanged for CLI and LSP clients.  Module
    imports are resolved first, so exactly one composed document is compiled and
    every diagnostic is translated back to the file it came from.

    `untimed` is for a Ring3 guest without the x2APIC user timer (the browser
    /live/ v86 guest): it re-applies the bounded profile, see
    numeric_types.check_untimed_user.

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
        size_limit = MAX_LINUX_SOURCE_BYTES if target == "linux" else MAX_SOURCE_BYTES
        if len(data) > size_limit:
            raise source_size_error(size_limit)
        document = modules.prepare(source, path=file, fragment_ok=True)
        c = compile_html(document.text, target=target)
        if untimed and target == "user":
            check_untimed_user(document.text)
    except (CompileError, UnicodeError, ValueError) as error:
        if document is not None:
            error = modules.translate(error, document)
            if anchor and getattr(error, "file", None) not in (None, file):
                error = _anchored(error, document, file)
        result["file"] = getattr(error, "file", None) or file
        # The source line locates the offending text for context-aware hints,
        # but only while line numbers still refer to this source (no imports
        # were expanded, and the error belongs to this file).
        context_source = None
        if (source is not None and not (document is not None and document.resolved)
                and getattr(error, "file", None) in (None, file)):
            context_source = source
        result["diagnostics"] = [asdict(diagnostic_from(
            error, source=context_source, target=target))]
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


def target_privileges() -> dict[str, dict[str, Any]]:
    """Target privileges read from the typed IR's canonical PRIVILEGES table.

    The describe sheet, `--brief --json` and site/llms.txt publish the same
    ring, ABI, allowed I/O and report bounds the IR lowers against, so the
    machine-readable contract cannot drift from a hand-copied table.
    """
    return {
        target.value: {
            "ring": privilege.ring,
            "abi": privilege.abi,
            "io": list(privilege.io),
            "report_budget": privilege.report_budget,
            "text_byte_limit": privilege.text_byte_limit,
        }
        for target, privilege in ir.PRIVILEGES.items()
    }


RUNTIME_FAILURES: tuple[dict[str, Any], ...] = (
    {
        "marker": "HTMLK_DIVIDE_BY_ZERO",
        "title": "Integer division or remainder by zero at run time",
        "linux_exit": DIVIDE_BY_ZERO_EXIT,
        "kernel_exit": 35,
        "kernel_evidence": "docs",
        "evidence": "tested",
        "causes": (
            "a computed divisor or remainder operand evaluated to 0 (x / d or "
            "x % d with d == 0); a zero divisor written as a literal is refused "
            "at compile time with HK100_COMPILE",
        ),
        "fix": (
            "Guard the divisor before the division: wrap it in "
            "<if test=\"d != 0\"> ... </if> and give d == 0 a defined value "
            "(for example 0), or use a nonzero literal. HTMLK never defines "
            "x / 0 as 0: every backend stops with this marker and Linux exit 65."
        ),
        "related_hk": ("HK100_COMPILE",),
        "docs": ("docs/M2_LANGUAGE_CONTRACT.md", "docs/N2_NATIVE_BACKEND.md",
                 "docs/N4_NATIVE_BACKEND.md"),
    },
    {
        "marker": "HTMLK_ARRAY_BOUNDS",
        "title": "Array, bytes or reference-buffer index out of bounds at run time",
        "linux_exit": ARRAY_BOUNDS_EXIT,
        "kernel_exit": 37,
        "kernel_evidence": "docs",
        "evidence": "tested",
        "causes": (
            "a computed array, struct-array or bytes index is at or above the "
            "length, or a signed i32/i64 index is negative",
            "a bytes <print> length exceeded the buffer capacity, or a "
            "reference parameter was indexed past its capacity",
        ),
        "fix": (
            "Check the index before the access with a condition "
            "(<if test=\"i &lt; length\"> ... </if>), prefer an unsigned u64 "
            "index so a negative value cannot occur, and keep bytes lengths "
            "within 0..N. A literal out-of-range index is refused at compile "
            "time with HK301_BOUNDS."
        ),
        "related_hk": ("HK301_BOUNDS", "HK202_TYPE"),
        "docs": ("docs/M2_LANGUAGE_CONTRACT.md", "docs/M2_SYNTAX_BOUNDARY.md",
                 "docs/N2_NATIVE_BACKEND.md"),
    },
    {
        "marker": "HTMLK_STACK_OVERFLOW",
        "title": "Bounded Linux recursion exceeded its max_depth",
        "linux_exit": STACK_OVERFLOW_EXIT,
        "kernel_exit": None,
        "kernel_evidence": None,
        "evidence": "tested",
        "causes": (
            "direct or mutual recursion nested more active calls than "
            "max_depth=\"N\" (default min(16384, 4194304 // frame_size))",
            "a recursion group exceeded the shared 4194304-byte (4 MiB) stack "
            "budget; stdout buffered before the trap is flushed first",
        ),
        "fix": (
            "Add a base case that is always reached, raise max_depth=\"N\" only "
            "while max_depth * frame_size stays within 4194304 bytes, or rewrite "
            "the computation as a bounded loop. The kernel and Ring3 targets "
            "refuse recursion with HK211_TARGET."
        ),
        "related_hk": ("HK211_TARGET", "HK301_BOUNDS"),
        "docs": ("docs/M2_SYNTAX_BOUNDARY.md", "docs/M2_LANGUAGE_CONTRACT.md",
                 "docs/N2_NATIVE_BACKEND.md"),
    },
    {
        "marker": "HTMLK_INPUT_ERROR: EOF",
        "title": "No input token or line is left on stdin",
        "linux_exit": INPUT_ERROR_EXIT,
        "kernel_exit": None,
        "kernel_evidence": None,
        "evidence": "tested",
        "causes": (
            "<input .../> or <read .../> without ok= or eof= reached the end "
            "of stdin before a token or content byte (an empty "
            "pipe, /dev/null, or fewer tokens than reads)",
        ),
        "fix": (
            "Pass the tokens the program reads on stdin, add ok=\"flag\" to "
            "<input> (a failure stores 0 and sets flag false instead of exiting "
            "67), or add eof=\"done\" to <read>."
        ),
        "related_hk": ("HK211_TARGET",),
        "docs": ("docs/M2_LANGUAGE_CONTRACT.md", "docs/M2_SYNTAX_BOUNDARY.md",
                 "docs/N2_NATIVE_BACKEND.md"),
    },
    {
        "marker": "HTMLK_INPUT_ERROR: MISSING_ARG",
        "title": "A required argv[k] argument was not passed",
        "linux_exit": INPUT_ERROR_EXIT,
        "kernel_exit": None,
        "kernel_evidence": None,
        "evidence": "tested",
        "causes": (
            "<input arg=\"k\"/> or <read arg=\"k\"/> asked for argv[k] but the "
            "program was run with fewer than k arguments (k is 1-based; the "
            "program name is argv[0])",
        ),
        "fix": (
            "Pass the argument the program reads (argv[1] is the first argument "
            "after the program name), read from stdin instead, or add "
            "ok=\"flag\" to <input arg=\"k\"/> so a missing argument stores 0 "
            "and sets flag false."
        ),
        "related_hk": ("HK211_TARGET",),
        "docs": ("docs/M2_LANGUAGE_CONTRACT.md", "docs/M2_SYNTAX_BOUNDARY.md",
                 "docs/N2_NATIVE_BACKEND.md"),
    },
    {
        "marker": "HTMLK_INPUT_ERROR: INVALID_TOKEN",
        "title": "Input text is not a decimal integer token",
        "linux_exit": INPUT_ERROR_EXIT,
        "kernel_exit": None,
        "kernel_evidence": None,
        "evidence": "tested",
        "causes": (
            "the stdin token or argv[k] is not a decimal integer: it contains a "
            "non-digit character, has no digits, or is an empty argument",
        ),
        "fix": (
            "Pass a plain decimal token such as 42 or -7 (optional leading '-', "
            "then digits only), or add ok=\"flag\" to <input> so a bad token "
            "stores 0 and sets flag false instead of exiting 67."
        ),
        "related_hk": ("HK211_TARGET",),
        "docs": ("docs/M2_LANGUAGE_CONTRACT.md", "docs/M2_SYNTAX_BOUNDARY.md",
                 "docs/N2_NATIVE_BACKEND.md"),
    },
    {
        "marker": "HTMLK_INPUT_ERROR: OUT_OF_RANGE",
        "title": "Input value or line does not fit the declared size",
        "linux_exit": INPUT_ERROR_EXIT,
        "kernel_exit": None,
        "kernel_evidence": None,
        "evidence": "tested",
        "causes": (
            "the integer token is valid but does not fit the declared type "
            "(u32/u64 reject a sign, bool accepts only 0 or 1, i32 is "
            "-2147483648..2147483647, i64 is -9223372036854775808.."
            "9223372036854775807)",
            "a <read> line without truncated=, word, argv[k] or mode=\"bytes\" "
            "want= exceeds the bytes buffer capacity",
        ),
        "fix": (
            "Match the declared type to the value's range (for example "
            "type=\"u64\" instead of \"u32\"), add ok=\"flag\" to <input> so an "
            "out-of-range token stores 0 and sets flag false, or enlarge the "
            "bytes buffer capacity, add truncated=, or lower want= for <read>."
        ),
        "related_hk": ("HK211_TARGET",),
        "docs": ("docs/M2_LANGUAGE_CONTRACT.md", "docs/M2_SYNTAX_BOUNDARY.md",
                 "docs/N2_NATIVE_BACKEND.md"),
    },
)

# The direct backend constants each RUNTIME_FAILURES row is read from when
# compiler/native_x86.py is importable (every CLI and test run; the browser
# bundle falls back to the frozen values above). 65/66 have no named constant
# in native_x86.py (inline literals in both backends), so those rows keep the
# published Linux exit and tests/test_runtime_failures.py executes them.
_NATIVE_RUNTIME_SOURCES = {
    "HTMLK_DIVIDE_BY_ZERO": ("DIVIDE_BY_ZERO_MESSAGE", None),
    "HTMLK_ARRAY_BOUNDS": ("ARRAY_BOUNDS_MESSAGE", None),
    "HTMLK_STACK_OVERFLOW": ("STACK_OVERFLOW_MESSAGE", "STACK_OVERFLOW_EXIT"),
    "HTMLK_INPUT_ERROR: EOF": ("INPUT_EOF_MESSAGE", "INPUT_ERROR_EXIT"),
    "HTMLK_INPUT_ERROR: MISSING_ARG": ("INPUT_MISSING_ARG_MESSAGE", "INPUT_ERROR_EXIT"),
    "HTMLK_INPUT_ERROR: INVALID_TOKEN": ("INPUT_INVALID_TOKEN_MESSAGE", "INPUT_ERROR_EXIT"),
    "HTMLK_INPUT_ERROR: OUT_OF_RANGE": ("INPUT_OUT_OF_RANGE_MESSAGE", "INPUT_ERROR_EXIT"),
}


def _native_runtime_module() -> Any | None:
    """compiler.native_x86 on demand, or None in the browser compiler bundle."""
    try:
        from . import native_x86
    except ImportError:
        return None
    return native_x86


def runtime_failures() -> list[dict[str, Any]]:
    """RUNTIME_FAILURES with markers and exits read from native_x86 constants.

    compiler/native_x86.py owns the direct backend's fault messages and exit
    constants; when that module is importable its values replace the frozen
    literals of RUNTIME_FAILURES, so the published catalog cannot disagree
    with the direct backend. The browser compiler bundle ships diagnostics.py
    without native_x86.py and keeps the frozen literals. Every row's Linux
    exit and stderr marker is executed on generated C and --native by
    tests/test_runtime_failures.py; kernel_exit rows carry "docs" evidence
    because this table does not boot QEMU.
    """
    native = _native_runtime_module()
    rows: list[dict[str, Any]] = []
    for row in RUNTIME_FAILURES:
        item = {key: (list(value) if isinstance(value, tuple) else value)
                for key, value in row.items()}
        source = _NATIVE_RUNTIME_SOURCES.get(row["marker"])
        if native is not None and source is not None:
            message_name, exit_name = source
            message = getattr(native, message_name, None)
            if isinstance(message, bytes):
                item["marker"] = message.decode("ascii").rstrip("\n")
            if exit_name is not None and hasattr(native, exit_name):
                item["linux_exit"] = getattr(native, exit_name)
        rows.append(item)
    return rows


def capabilities() -> dict[str, Any]:
    """Compiler-table-derived summary of the value, text and input features.

    Every tag spelling, attribute list, mode, type option and bound below is
    read from the language.py tables and constants (ALLOWED, REQUIRED,
    SCALAR_TYPES, INPUT_KIND, READ_MODES, BYTES_TEXT_ESCAPES, MAX_*), and
    `privileges` is read from compiler.ir.PRIVILEGES, so the describe sheet,
    the brief and site/llms.txt follow the compiler instead of hand-copied
    prose. The Linux-only target list is the compiler's own rule (the
    *_LINUX_ONLY diagnostics refuse these features on kernel/Ring3), and
    `runtime_failures` is the RUNTIME_FAILURES table with markers and Linux
    exits read from compiler.native_x86 when that module is importable.
    `target_support` is the one target x feature matrix in
    compiler.target_matrix (FEATURE_SUPPORT and its refusal/bounded catalogs),
    published as-is so describe, brief, htmlk-language.json and site/llms.txt
    render the same table docs/TARGET_PARITY.md documents.
    """
    return {
        "privileges": target_privileges(),
        "runtime_failures": runtime_failures(),
        "target_support": target_matrix.target_support(),
        "scalar_types": sorted(SCALAR_TYPES),
        "storage_types": [BYTES_TYPE],
        "bytes": {
            "targets": ["linux"],
            "type": BYTES_TYPE,
            "let_attributes": sorted(ALLOWED["let"] & {"length", "text", "count"}),
            "max_length": MAX_BYTES_LENGTH,
            "max_declarations": MAX_BYTES_DECLS,
            "text_escapes": sorted(BYTES_TEXT_ESCAPES),
            "count_variable_type": "u64",
        },
        "read": {
            "targets": ["linux"],
            "modes": list(READ_MODES),
            "attributes": sorted(ALLOWED["read"]),
            "required_attributes": sorted(REQUIRED["read"]),
        },
        "input": {
            "targets": ["linux"],
            "types": sorted(INPUT_KIND),
            "attributes": sorted(ALLOWED["input"]),
            "required_attributes": sorted(REQUIRED["input"]),
        },
        "print": {
            "attributes": sorted(ALLOWED["print"]),
            "forms": ["number", "text", BYTES_TYPE],
            "inside_function_forms": [BYTES_TYPE],
            "newline_default": "true",
            "newline_values": ["true", "false"],
            "newline_false_targets": ["linux", "kernel"],
            "stream_default": "stdout",
            "stream_values": ["stdout", "stderr"],
            "stderr_targets": ["linux"],
            "stderr_flushes_stdout": True,
        },
        "halt_code": {
            "targets": ["linux", "user"],
            "range": "0..255",
            "literal": "decimal integer literal",
            "linux_exit_on_stdout_error": 1,
            "linux_flushes_stdout": True,
            "linux_early_in": ["if", "else", "while", "repeat", "for",
                               "switch", "function"],
            "linux_expression_type": "u64",
            "linux_expression_exit": "low 8 bits (v & 0xFF)",
            "linux_constant_out_of_range": "compile error",
            "literals_only_targets": ["user", "browser"],
            "literals_only_position": "final top-level <halt code=\"N\"/>",
        },
        "branch_chains": {
            "tag": "elseif",
            "aliases": sorted(alias for alias, target in TAG_ALIASES.items()
                              if target == "elseif"),
            "inner": "inside <if> before </if>, preferred and matching <else>",
            "sibling": "after </if> or </elseif> at the same level",
            "mixing_code": "HK108_CHAIN",
            "max_clauses": MAX_ELSEIF_CLAUSES,
            "max_clauses_code": "HK301_BOUNDS",
        },
        "linux_unbounded": {
            "targets": ["linux"],
            "loop_iterations": MAX_LINUX_LOOP_TIMES,
            "while_max_required": False,
            "static_steps_and_output_capped": False,
            "bounded_targets": ["kernel", "user"],
        },
        "arrays": {
            "targets": ["linux"],
            "max_length": MAX_LINUX_ARRAY_LENGTH,
            "max_declarations": MAX_LINUX_ARRAY_DECLS,
            "static_bytes": MAX_LINUX_STATIC_BYTES,
            "static_rule": "top-level numeric <array> in <main> above stack_length",
            "stack_length": MAX_ARRAY_LENGTH,
            "local_length": MAX_LINUX_LOCAL_ARRAY_LENGTH,
            "chain_stack_budget": MAX_LINUX_CHAIN_STACK,
            "ref_parameter": "name:u64[]",
            "element_types": ["u32", "u64", "i32", "i64"],
        },
        "indexes": {
            "types": ["u32", "u64", "i32", "i64"],
            "literal": "integer literal (a constant out-of-range index is a compile error)",
            "runtime_signed": "negative or >= length exits 66 with HTMLK_ARRAY_BOUNDS",
        },
        "functions": {
            "parameters": MAX_FUNCTION_ARGS,
            "linux_parameters": MAX_LINUX_FUNCTION_ARGS,
            "void_return": VOID_TYPE,
            "void_return_statement": '<return/>',
            "call_statement": '<call value="fn(a, b)"/>',
            "call_statement_returns": "scalar return values are discarded; struct returns need <let>",
        },
        "recursion": {
            "targets": ["linux"],
            "bounded_targets": ["kernel", "user"],
            "direct_and_mutual": True,
            "attribute": "max_depth",
            "default_max_depth": MAX_DEFAULT_DEPTH,
            "default_rule": "min(default_max_depth, stack_budget // frame_size)",
            "stack_budget": MAX_STACK_BUDGET,
            "overflow_marker": "HTMLK_STACK_OVERFLOW",
            "overflow_exit_code": STACK_OVERFLOW_EXIT,
            "bounded_code": "HK211_TARGET",
        },
    }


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
        # The declarations that are resolved before the canonical parser runs,
        # so they are not parser tags: the composed document never contains one.
        # `compiler/modules.py` owns this rule, and the values here are read from
        # that module so the sheet cannot disagree with the resolver.
        "declarations": {
            "import": {
                "resolved_before_parsing": True,
                "parents": ["(document)", *sorted(modules.ROOT_TAGS)],
                "attributes": ["path"],
                "required_attributes": ["path"],
                "self_closing": True,
                "module_file_is": "a function fragment: <function> exports "
                                  "plus its own <import> declarations",
                "max_files": modules.MAX_MODULES,
                "max_depth": modules.MAX_MODULE_DEPTH,
                "path_bytes": modules.MAX_PATH_BYTES,
                "no_file_path": modules.IMPORT_ERROR,
            },
        },
        # The surface spellings the parser rewrites to a canonical tag with
        # the same attributes; <elif> is the only alias with no entry of its
        # own in `tags`. <for> shares the <repeat> parser path but has its own
        # name/from/to attributes, so it is a real tag, not a spelling of
        # <repeat>: list only aliases whose attribute row matches the canonical
        # tag's (compiler-table-derived, so it cannot drift).
        "tag_aliases": dict(sorted(
            (alias, canonical) for alias, canonical in TAG_ALIASES.items()
            if ALLOWED.get(alias, ALLOWED.get(canonical)) == ALLOWED.get(canonical))),
        "types": sorted(SCALAR_TYPES),
        # Derived from the same tables as `tags` and the compiler constants;
        # brief() and scripts/build_llms_txt.py read this block instead of
        # restating the language in prose.
        "capabilities": capabilities(),
        "limits": {
            "source_bytes": MAX_SOURCE_BYTES, "ast_nodes": MAX_NODES,
            "estimated_steps": MAX_RUNTIME_STEPS,
            "estimated_output_bytes": MAX_OUTPUT_BYTES,
            "loop_max": MAX_LOOP_TIMES, "switch_cases": MAX_SWITCH_CASES,
            "linux_loop_max": MAX_LINUX_LOOP_TIMES,
            "array_length": MAX_ARRAY_LENGTH,
            "array_declarations": MAX_ARRAY_DECLS,
            "linux_array_length": MAX_LINUX_ARRAY_LENGTH,
            "linux_array_declarations": MAX_LINUX_ARRAY_DECLS,
            "bytes_length": MAX_BYTES_LENGTH,
            "bytes_declarations": MAX_BYTES_DECLS,
            "functions": MAX_FUNCTIONS, "function_parameters": MAX_FUNCTION_ARGS,
            "linux_function_parameters": MAX_LINUX_FUNCTION_ARGS,
            "function_depth": MAX_FUNCTION_DEPTH,
            "stack_budget": MAX_STACK_BUDGET,
            "default_recursion_depth": MAX_DEFAULT_DEPTH,
            "structs": MAX_STRUCTS, "struct_slots": MAX_STRUCT_FIELDS,
            "struct_nesting": MAX_STRUCT_DEPTH,
            "module_files": modules.MAX_MODULES,
            "module_depth": modules.MAX_MODULE_DEPTH,
            "module_path_bytes": modules.MAX_PATH_BYTES,
            "nesting": MAX_NESTING,
            "expression_bytes": language.MAX_EXPRESSION_BYTES,
            "expression_ast_nodes": language.MAX_EXPRESSION_AST_NODES,
            "print_text_bytes": parser_core.MAX_PRINT_TEXT_BYTES,
            # Linux is an ordinary process: these replace the counts above
            # there (owner decision 2026-12-31); real memory limits remain.
            "linux_source_bytes": MAX_LINUX_SOURCE_BYTES,
            "linux_ast_nodes": MAX_LINUX_NODES,
            "linux_nesting": MAX_LINUX_NESTING,
            "linux_switch_cases": MAX_LINUX_SWITCH_CASES,
            "linux_local_array_length": MAX_LINUX_LOCAL_ARRAY_LENGTH,
            "linux_static_array_bytes": MAX_LINUX_STATIC_BYTES,
            "linux_functions": MAX_LINUX_FUNCTIONS,
            "linux_function_depth": MAX_LINUX_FUNCTION_DEPTH,
            "linux_chain_stack_budget": MAX_LINUX_CHAIN_STACK,
            "linux_structs": MAX_LINUX_STRUCTS,
            "linux_struct_slots": MAX_LINUX_STRUCT_FIELDS,
            "linux_struct_nesting": MAX_LINUX_STRUCT_DEPTH,
            "linux_print_text_bytes": MAX_LINUX_PRINT_TEXT_BYTES,
        },
        "notes": [
            "Use quoted attribute expressions; raw < and > or &lt; and &gt; are equivalent. Escape literal ampersands when needed.",
            f"Every expression stays within {language.MAX_EXPRESSION_BYTES} UTF-8 bytes and {language.MAX_EXPRESSION_AST_NODES} AST nodes on every target.",
            "A let type is optional: infer from the initializer; literal-only expressions default to u64 or i64 when a negative literal is present. Assignments do not change the inferred type.",
            "In main/onboot and functions, if/else/repeat/while bodies have separate local scopes; initializers see earlier bindings and local names do not escape.",
            "for name/from/to is an inclusive ascending literal u64 range of 1..64 iterations on Kernel and in the browser (up to 2147483647 on Linux and Ring3); its local index is reset each iteration.",
            "array values is a comma-separated list of 1..64 decimal integer literals, with optional type; otherwise explicit type and length are required.",
            "A value struct is declared once at the document root: <struct name=\"Point\"><field name=\"x\" type=\"i64\"/></struct> (1..8 fields and at most 16 structs on Kernel/Ring3; up to 4096 field slots and 65536 structs on Linux). <let name=\"p\" type=\"Point\"/> zero-initialises it; read p.x and write <set name=\"p.x\" value=\"...\"/>. Structs are values: a struct is passed by value (params=\"p:Point\", the argument is a struct variable, a whole nested member or a call that returns the struct), returned by value (returns=\"Point\") and copied whole (<let name=\"q\" type=\"Point\" value=\"p\"/>, <set name=\"q\" value=\"p\"/>, <set name=\"pts[i]\" value=\"p\"/>); there is no struct literal, pointer or struct field order yet, and == and != compare two values of one declared struct type.",
            "Struct equality compares two values of one declared struct type with == and != (test=\"a == b\", and the and/or/not forms): every field keeps one canonical 64-bit slot (unsigned zero-extended, signed sign-extended), so two values are equal exactly when every slot is bit-identical, and a value struct has no field order, so < is refused. Generated C compares any two comparable struct values with one static helper per struct. The typed IR lowers it to one per-slot comparison per field.",
            "A value struct nests by value: a <field type=\"Point\"> may name another declared <struct>, and the compiler flattens the nesting to one 8-byte slot per integer field, in declaration order. Read and write the whole member path - r.tl.x, pts[i].tl.x, <set name=\"r.tl.x\" value=\"...\"/> - so a nested field costs exactly what a flat field costs, and a whole nested member is one value: read it with <let name=\"q\" type=\"Point\" value=\"r.tl\"/>, write it with <set name=\"r.tl\" value=\"p\"/>, or pass, return and copy it wherever a Point value belongs. A struct holds at most 8 slots after expansion and nests at most 4 levels deep on Kernel/Ring3 (4096 slots and 32 levels on Linux), and a struct that contains itself (a cycle) is refused because it has no finite slot table.",
            "A program may omit main for direct statements only; do not mix this short form with main or function definitions.",
            "Inside <function>, only bytes <print value=\"buf\" length=\"n\"/> is allowed; text and numeric <print> belong in <main>/<onboot> (or a <program> body with no explicit <main>).",
            # Read from the compiler's own scalar table, so a new scalar type
            # cannot leave this sheet stale (bool arrived in M2-UX27).
            "A function parameter is " + "/".join(sorted(SCALAR_TYPES)) +
            " or a declared struct; on Linux only, a numeric array (a:u64[]) or"
            " bytes buffer (b:bytes) is passed by reference with runtime capacity"
            f" checks (top-level Linux numeric arrays: up to {MAX_LINUX_ARRAY_LENGTH}"
            f" elements, {MAX_LINUX_ARRAY_DECLS} declarations, above {MAX_ARRAY_LENGTH}"
            " in static .bss). Kernel/Ring3 refuse them:"
            " an array is never a function parameter there; xs[index] reads one,"
            " so array work stays in the program that declares the array.",
            f"A branch chain writes <elseif test=\"...\"> (alias <elif>) in two forms: inside its <if> as the final clauses matching <else> (<if>...<elseif>...</elseif><else>...</else></if>, preferred), or as siblings directly after </if> or </elseif> at the same level (<if>...</if><elseif>...</elseif><else>...</else>); at most one final <else>. Both lower to the same nested <if>/<else> tree as <else><if>, so chains cost no nesting depth. Mixing the inner and sibling forms is refused with HK108_CHAIN. A chain holds at most {MAX_ELSEIF_CLAUSES} clauses (the Linux <switch> case ceiling); a longer chain is refused while parsing with HK301_BOUNDS.",
            "A <switch expr=\"...\"> holds one typed subject and only <case value=\"N\"> children plus at most one final <default>; a case value is an integer literal, values must differ, and at most 64 cases are accepted (4096 on Linux). It lowers to the same <if>/<else> tree, and a subject that is not a bare variable or literal is evaluated once through a temporary <let> named htmlk_switch_N.",
            "A <struct> name is a function parameter type (params=\"p:Point\", passed by value: the callee owns a copy), a function return type (returns=\"Point\", the caller owns the copy) and an <array> element type (fixed length, zero-initialised). Read p.x or pts[i].x, write <set name=\"p.x\"> or <set name=\"pts[i].x\">, and copy a whole value with <let type=\"Point\" value=\"source\"/> or <set name=\"target\" value=\"source\"/>, where source is a Point variable, a Point array element, a call that returns Point or a whole nested Point member such as r.tl. A field or a number is never copied into a struct parameter or a whole-struct assignment implicitly.",
            (f"On the Linux target only, <function> may call itself directly or mutually: each "
             f"recursive function accepts optional max_depth=\"N\" (a positive decimal literal; "
             f"default min({MAX_DEFAULT_DEPTH}, {MAX_STACK_BUDGET} // frame_size)), and the shared "
             f"{MAX_STACK_BUDGET}-byte (4 MiB) stack budget requires max_depth * frame_size <= "
             f"{MAX_STACK_BUDGET}. Exceeding the depth flushes stdout first, writes "
             f"HTMLK_STACK_OVERFLOW to stderr and exits {STACK_OVERFLOW_EXIT} identically in "
             "generated C and the direct x86-64 backend. The kernel and Ring3 targets keep "
             "refusing recursive cycles and max_depth= with HK211_TARGET."),
            "Static work and output bounds take the worst if/else branch; both branches are checked, sequential work adds, and loops stay bounded.",
            "On the Linux target only, <input name=\"n\" type=\"u32|u64|i32|i64|bool\"/> reads one whitespace-separated integer token from stdin, and <input name=\"n\" type=\"...\" arg=\"k\"/> reads argv[k] (a literal positive index >= 1). bool reads 0 or 1. An optional ok=\"flag\" names a pre-declared bool variable: a valid token stores the value and sets it true, while EOF, MISSING_ARG, INVALID_TOKEN or OUT_OF_RANGE stores 0 (false for bool), sets it false and continues without stderr or exit 67. Without ok=, input failures write HTMLK_INPUT_ERROR: EOF/MISSING_ARG/INVALID_TOKEN/OUT_OF_RANGE to stderr and exit 67 identically in generated C and the direct x86-64 backend. The kernel and Ring3 targets refuse <input> by name.",
            "On the Linux and Ring3 user targets, <while test=\"...\"> needs no max= (with max= it remains an iteration cap), and the flat 64-iteration loop cap, 20000-step static work budget and 16384-byte static output cap are lifted: <repeat>, <for> and <while max> accept up to 2147483647 iterations, and <print> inside loops or an unbounded <while> compiles. Ring3 reports stream with no count cap; the kernel's mandatory x2APIC CPU-time limit ends a runaway Ring3 run. The ring0 kernel target (no preemption or fault isolation yet) and the browser /live/ guest (no user timer) keep 64 iterations, 20000 steps, the 16384-byte output cap and, in the browser, at most 8 reports.",
            "The Linux target is an ordinary process, so the small Kernel/Ring3 counts do not apply there: up to 1000000 nodes, 64 element nesting levels, 65536 functions with non-recursive call chains up to 4096 deep, 65536 structs of up to 4096 slots nested 32 deep, 4096 switch cases, 65536 arrays and bytes buffers, and 1 MiB of <print> text. Real memory limits remain: top-level numeric arrays in <main> share 1 GiB of static storage (up to 134217728 elements each), stack arrays (in a function, a nested block or of structs) hold up to 65536 elements, every frame on the deepest non-recursive call path from <main> must fit 2 MiB together, and recursion keeps its own 4 MiB budget. Over-limit counts and memory ceilings are located HK301_BOUNDS errors, except the Linux <switch> 4096-case ceiling (HK110_SWITCH), a struct nested past 32 levels (HK202_TYPE), and <print> text over 1 MiB or <repeat>/<for>/<while max> over 2147483647 iterations (HK100_COMPILE).",
            "On the Linux target only, <let name=\"s\" type=\"bytes\" length=\"N\"/> declares a fixed-length stack byte buffer (N a decimal literal 1..65536, at most 65536 buffers within the stack budget; zero-initialised, or initialised by text=\"...\" with the escapes \\n, \\t, \\\\ and \\\" only; encoded UTF-8 bytes must fit in N, tail bytes stay zero). s[i] reads one unsigned byte 0..255 as u64, <store name=\"s\" index=\"i\" value=\"v\"/> writes the low 8 bits of a u64 value or expression (v mod 256), and <print value=\"s\" length=\"n\"/> writes n raw bytes (n u32/u64 or literal, 0..N) plus a newline unless newline=\"false\", and the optional offset=\"k\" (same u32/u64-or-literal rule, k + n <= N) writes the slice s[k .. k+n) instead (a constant out-of-range slice is HK301_BOUNDS, a runtime one exits 66 with HTMLK_ARRAY_BOUNDS; offset= needs length= and a bytes buffer or it is HK102_ATTRS). A literal value= stored into a bytes buffer must be 0..255: 256 or -1 is a compile error, while a runtime value keeps its low 8 bits. An index at or above N or a length above N writes HTMLK_ARRAY_BOUNDS to stderr and exits 66 (a literal out-of-range index or length is refused at compile time). An optional count=\"n\" on a text literal names a pre-declared u64 variable that receives the literal's encoded UTF-8 byte count (\"\" gives 0, \"합계: \" gives 8): <let name=\"n\" type=\"u64\" value=\"0\"/><let name=\"s\" type=\"bytes\" length=\"16\" text=\"hello\" count=\"n\"/> stores 5 in n. count= needs text= and type=\"bytes\", and its target must be a declared u64 variable other than the buffer. Kernel and Ring3 refuse bytes with HK211_TARGET.",
            "On the Linux target only, <print> accepts optional stream=\"stdout|stderr\" (default \"stdout\"): stream=\"stderr\" flushes buffered stdout first, then writes that print's text, number or bytes to stderr, so interleaved stdout/stderr bytes match between generated C and the direct x86-64 backend. Kernel and Ring3 refuse stream=\"stderr\" with HK211_TARGET. Every <print> appends a trailing LF by default (newline=\"true\"): numeric <print value=\"x\"/>, text <print>hello</print> and raw bytes <print value=\"s\" length=\"n\"/> alike. newline=\"false\" omits the LF on Linux and kernel (<print newline=\"false\">words: </print><print value=\"n\"/>); any other newline value is a compile error, and the Ring3 user target refuses newline=\"false\" with HK211_TARGET because its reports are line-oriented. <print> has no text= attribute: write <print>hello</print>. On Linux and kernel, UTF-8 text in a <print> body is emitted verbatim as UTF-8 bytes; the Ring3/browser target keeps its printable-ASCII restriction.",
            "On the Linux target only, <read into=\"buf\" count=\"n\" mode=\"line|word|bytes\" eof=\"done\"/> reads stdin into a declared bytes buffer: into= is the buffer, count= a declared u64 takes the byte count, mode= is required ('line' strips trailing LF/CRLF, 'word' skips ASCII whitespace, 'bytes' copies up to want= raw bytes keeping 0x00/LF/CR/0x80..0xFF); eof= (optional declared bool) is true on EOF before any content byte (count=0), else immediate EOF fails with EOF. Failures write HTMLK_INPUT_ERROR: <REASON> to stderr and exit 67: OUT_OF_RANGE when input exceeds capacity (a line without truncated=, a word, argv[k], or want>capacity, checked before reading stdin). want= (declared u64, default capacity; mode=\"bytes\" only, refused with arg=) caps bytes per read; want=0 reads nothing (count=0, eof=false); a short read gives count<want, eof=false, then EOF. truncated= (declared bool; mode=\"line\" only, refused with arg=) fills capacity, sets it true and drains to LF/CRLF/EOF so the next read starts on the next line; exact capacity is not cut. want/count and eof/truncated cannot alias. Instead of mode=, <read into=\"buf\" count=\"n\" arg=\"k\"/> copies argv[k] raw bytes (1-based 1..2147483647, as <input arg=\"k\"/>) into buf, length into count=; missing argv[k] is error MISSING_ARG. arg= cannot be combined with mode=, eof=, want= or truncated=. Generated C and direct x86-64 match. Kernel and Ring3 refuse <read> with HK211_TARGET.",
            "Calls are written <call value=\"fn(a, b)\"/>; a function with returns=\"void\" produces no value and is only called this way, while a scalar-returning function's result may also be discarded by <call>. Struct-returning calls stay bound with <let>. A returns=\"void\" function may write a bare <return/> (no value=) to return early; <return value=\"...\"/> is refused there and a bare <return/> is refused in a value-returning function.",
            "On Linux, <halt/> and <halt code=\"N\"/> work at the final top level or early inside <if>/<else>, <while>, <repeat>, <for>/<switch> cases and <function>: buffered stdout flushes first, then the process exits with N (0 if omitted), or 1 if that fails. Linux code= is a decimal literal 0..255 or any canonical u64 expression, exiting with its low 8 bits (v & 0xFF); u32 needs an explicit u64(x) cast, and a constant outside 0..255 is a compile error. Ring3 user and browser accept only a final top-level literal <halt code=\"N\"/> (Ring3 reports N to the kernel) and refuse nested <halt> (HK101_TAG); kernel refuses code= with HK211_TARGET.",
            "Linux functions accept up to 6 parameters (System V registers rdi, rsi, rdx, rcx, r8, r9); kernel and Ring3 keep the 4-parameter limit.",
            "Array and bytes indexes accept u32/u64/i32/i64 and integer literals: a constant out-of-range index is a compile-time error, while a signed runtime value that is negative or at or above the length exits 66 with HTMLK_ARRAY_BOUNDS on both generated C and the direct x86-64 backend.",
            "Literal-only integer array indices are checked using native wrapping arithmetic; all generated accesses retain runtime guards.",
            "Native Ring3 user output is bounded and requires a final print then halt.",
            "Only supported tags and attributes compile; no DOM scripting, JS, or browser HTML semantics.",
            "For native Linux/Ring3 apps, <program><main> aliases <kernel><onboot> with identical typed semantics; kernel target requires <kernel>.",
            "Modules: an import is resolved before parsing, not a new statement. Write <import path=\"./lib/math.html\"/> as a direct child of the <kernel> or <program> root. A module file is a function fragment: <function> exports and its own <import> declarations, no root and no entrypoint.",
            f"An import path is relative to the importing file, ends with .html and stays inside the program's own directory: absolute paths, '..' escapes, symlinks and non-regular files are compile errors (HK230-HK234). Circular imports, duplicate function names across files, more than {modules.MAX_MODULES} modules or nesting deeper than {modules.MAX_MODULE_DEPTH} are rejected.",
            "Each module is expanded once in document order, then exactly one composed document is parsed and compiled, so <import> never guesses, never downloads and never resolves a package name.",
            "Check source with scripts/htmlk_check.py before building a native artifact.",
        ],
        "example": "examples/human-agent-hello.html",
    }


BRIEF_PATTERNS: tuple[dict[str, str], ...] = (
    {
        "name": "array-and-bounded-for",
        "why": "An array holds at most 64 numbers; for from/to is an inclusive literal range of at most 64 steps.",
        "source": ('<program>\n'
                   '  <main>\n'
                   '    <array name="items" values="3, 7, 2"/>\n'
                   '    <let name="total" value="0"/>\n'
                   '    <for name="i" from="0" to="2">\n'
                   '      <set name="total" value="total + items[i]"/>\n'
                   '    </for>\n'
                   '    <print value="total"/>\n'
                   '    <halt/>\n'
                   '  </main>\n'
                   '</program>\n'),
        "expected_stdout": "12\n",
    },
    {
        "name": "flag-from-a-comparison",
        "why": "A comparison is a condition, not a number: keep it in test=... and store 1/0 in the branches.",
        "source": ('<program>\n'
                   '  <main>\n'
                   '    <let name="n" value="7"/>\n'
                   '    <let name="big" value="0"/>\n'
                   '    <if test="n &gt; 3">\n'
                   '      <set name="big" value="1"/>\n'
                   '    </if>\n'
                   '    <print value="big"/>\n'
                   '    <halt/>\n'
                   '  </main>\n'
                   '</program>\n'),
        "expected_stdout": "1\n",
    },
    {
        "name": "two-word-bitset-for-128-flags",
        "why": "One two-element u64 array covers 128 flags without breaking the 64-element limit.",
        "source": ('<program>\n'
                   '  <main>\n'
                   '    <array name="flags" type="u64" length="2"/>\n'
                   '    <store name="flags" index="1" value="1 &lt;&lt; (100 % 64)"/>\n'
                   '    <print value="(flags[100 / 64] &gt;&gt; (100 % 64)) &amp; 1"/>\n'
                   '    <halt/>\n'
                   '  </main>\n'
                   '</program>\n'),
        "expected_stdout": "1\n",
    },
    {
        "name": "function-helper",
        "why": "A <function> sits beside <main>, takes a typed parameter and returns one value; call it in an expression.",
        "source": ('<program>\n'
                   '  <function name="double" params="x:u64" returns="u64"><return value="x * 2"/></function>\n'
                   '  <main>\n'
                   '    <print value="double(3)"/>\n'
                   '    <halt/>\n'
                   '  </main>\n'
                   '</program>\n'),
        "expected_stdout": "6\n",
    },
)


def _escape_grammar(escapes: list[str]) -> str:
    """Render BYTES_TEXT_ESCAPES keys the way source text spells them."""
    return " ".join("\\\\" + escape if escape == "\\" else "\\" + escape
                    for escape in escapes)


def brief() -> dict[str, Any]:
    """A compact, compiler-true sheet to read *before* the first attempt.

    Issue #104 / docs/AGENT_MEMORY.md records the failure this answers: an
    agent that has not been told the array, loop, step and boolean boundaries
    spends its first attempt on `HK301_BOUNDS` or `HK202_TYPE` and repairs
    without knowing the remaining headroom. The sheet states the limits, the
    number/condition boundary, the Linux text/bytes/input capabilities and
    four patterns inside them; every list is read from describe() and the
    compiler tables, and every pattern is compiled and run by
    tests/test_agent_diagnostics.py, so neither can drift from the compiler.
    It adds no grammar and relaxes no check.
    """
    schema = describe()
    limits = schema["limits"]
    caps = schema["capabilities"]
    bytes_caps = caps["bytes"]
    read_caps = caps["read"]
    input_caps = caps["input"]
    print_caps = caps["print"]
    scalars = "/".join(caps["scalar_types"])
    read_order = ("into", "count", "mode", "want", "truncated", "eof", "arg")
    read_names = ([name for name in read_order if name in read_caps["attributes"]]
                  + [name for name in read_caps["attributes"] if name not in read_order])
    read_signature = " ".join(f'{name}="..."' for name in read_names)
    required_read = ", ".join(read_caps["required_attributes"])
    input_types = "|".join(input_caps["types"])
    recursion = caps["recursion"]
    return {
        "schema_version": 1,
        "dialect": schema["dialect"],
        "read_before": "before the first attempt: these bounds are checked before code is generated",
        "limits": {
            "array_elements": limits["array_length"],
            "arrays_per_program": limits["array_declarations"],
            "linux_array_elements": limits["linux_array_length"],
            "linux_array_declarations": limits["linux_array_declarations"],
            "loop_iterations": limits["loop_max"],
            "linux_loop_iterations": limits["linux_loop_max"],
            "estimated_steps": limits["estimated_steps"],
            "output_bytes": limits["estimated_output_bytes"],
            "bytes_length": limits["bytes_length"],
            "bytes_declarations": limits["bytes_declarations"],
            "ast_nodes": limits["ast_nodes"],
            "source_bytes": limits["source_bytes"],
            "functions": limits["functions"],
            "function_parameters": limits["function_parameters"],
            "linux_function_parameters": limits["linux_function_parameters"],
            "function_depth": limits["function_depth"],
            "structs": limits["structs"],
            "struct_fields": limits["struct_slots"],
            "switch_cases": limits["switch_cases"],
            "linux_ast_nodes": limits["linux_ast_nodes"],
            "linux_source_bytes": limits["linux_source_bytes"],
            "linux_functions": limits["linux_functions"],
            "linux_function_depth": limits["linux_function_depth"],
            "linux_structs": limits["linux_structs"],
            "linux_struct_fields": limits["linux_struct_slots"],
            "linux_switch_cases": limits["linux_switch_cases"],
        },
        "numbers": [
            (f"Scalar value types are {scalars}: no float or pointer value. An <array> "
             f"and a fixed-length {bytes_caps['type']} buffer are separate storage, "
             "not scalar values."),
            "A comparison is a condition, not a number: it is accepted in test=... only.",
            'Keep it in one value with <let name="flag" type="bool" value="a == b"/> (true/false, <set>, params, returns and struct fields too), or as a number by starting at 0 and setting 1 inside an <if> (pattern 2).',
            f"A branch chain writes <elseif test=\"...\"> (alias <elif>) either inside its <if> as the final clauses before </if> (matching <else>, preferred) or as siblings after </if>; at most one final <else>, mixing the two forms is HK108_CHAIN, and a chain holds at most {MAX_ELSEIF_CLAUSES} clauses (a longer chain is HK301_BOUNDS, the Linux <switch> case ceiling).",
            (f"<print> prints a number (<print value=\"x\"/>), text (<print>hello</print>) "
             f"or {bytes_caps['type']} (<print value=\"s\" length=\"n\"/>); attributes: "
             f"{', '.join(print_caps['attributes'])}. Every <print> appends a newline by "
             "default; newline=\"false\" omits it on "
             f"{'/'.join(print_caps['newline_false_targets'])} (Ring3 refuses it). "
             "On Linux only, stream=\"stderr\" writes to stderr after flushing stdout "
             "(default stream=\"stdout\"); Kernel and Ring3 refuse stream=\"stderr\". "
             "Inside <function>, only bytes <print value=\"s\" length=\"n\"/> is allowed; "
             "move text and numeric <print> into <main>/<onboot>."),
            ("A returns=\"void\" function may write a bare <return/> (no value=) to "
             "return early (<return value=\"...\"/> is refused there and a bare "
             "<return/> is refused in a value-returning function). On Linux, "
             "<halt/> and <halt code=\"...\"/> work at the final top level and early "
             "inside <if>/<else>, <while>, <repeat>, <for>/<switch> and "
             "<function>; stdout flushes first, then the process exits (1 if that "
             "fails). Linux code= is a decimal literal 0..255 or any canonical u64 "
             "expression exiting with its low 8 bits (v & 0xFF) (u32 needs u64(x); "
             "a constant outside 0..255 is a compile error). Ring3 user and browser "
             "accept only a final top-level literal <halt code=\"N\"/> (Ring3 "
             "reports N to the kernel); kernel refuses code= with HK211_TARGET."),
            (f"Linux only: <let name=\"s\" type=\"{bytes_caps['type']}\" length=\"N\" "
             f"text=\"...\" count=\"n\"/> declares a byte buffer (attributes: "
             f"{', '.join(bytes_caps['let_attributes'])}; length 1..{bytes_caps['max_length']}, "
             f"{bytes_caps['max_declarations']} buffers). text=\"...\" takes the escapes "
             f"{_escape_grammar(bytes_caps['text_escapes'])}; count=\"n\" stores its encoded "
             f"UTF-8 byte length in a declared {bytes_caps['count_variable_type']}. Read s[i] "
             "(0..255) and write <store name=\"s\" index=\"i\" value=\"v\"/>."),
            (f"Linux only: <read {read_signature}/> reads stdin into a bytes buffer "
             f"(required: {required_read}; mode is {'|'.join(read_caps['modes'])}; "
             "count= receives the byte count; optional eof= names a declared bool set "
             "true on EOF before any content byte). mode=\"bytes\" copies up to want= "
             "raw bytes unchanged (0x00/LF/CR/0x80..0xFF; want= is an optional declared "
             "u64, default the buffer capacity; want>capacity writes HTMLK_INPUT_ERROR: "
             "OUT_OF_RANGE and exits 67 before reading stdin; want=0 reads nothing with "
             "count=0, eof=false; a partial read returns count<want, eof=false and the "
             "next read reports EOF). mode=\"line\" takes optional truncated= (a "
             "declared bool): an over-capacity line fills capacity, sets it true and "
             "drains to LF/CRLF/EOF so the next read starts on the next line (exact "
             "capacity is not cut); without truncated= an over-capacity line writes "
             "HTMLK_INPUT_ERROR: OUT_OF_RANGE and exits 67. want= is refused outside "
             "mode=\"bytes\", truncated= outside mode=\"line\", and both with arg= or "
             "mode=\"word\"; want/count and eof/truncated cannot alias. arg=\"k\" "
             "copies argv[k] instead and cannot be combined with mode=/eof=/want=/truncated=)."),
            (f"Linux only: <input name=\"n\" type=\"{input_types}\" arg=\"k\"/> reads one "
             "integer token from stdin, or argv[k] with arg= (attributes: "
             f"{', '.join(input_caps['attributes'])})."),
            ("Linux and default timed Ring3 (target user) lift the loop, step and "
             "static-output caps: <while test=\"...\"> needs no max=, loops accept up to "
             f"{limits['linux_loop_max']} iterations and <print> inside them compiles; "
             "kernel and untimed bounded Ring3 (browser /live/ guest and "
             f"build_boot.py --user-untimed-bounded images) keep {limits['loop_max']} "
             f"iterations, {limits['estimated_steps']} steps and "
             f"{limits['estimated_output_bytes']} output bytes."),
            (f"Linux only: <function> may call itself directly or mutually; max_depth=\"N\" "
             f"caps the shared call depth (default min({recursion['default_max_depth']}, "
             f"{recursion['stack_budget']} // frame_size)), and the "
             f"{recursion['stack_budget']}-byte stack budget requires max_depth * frame_size "
             f"<= {recursion['stack_budget']}. Exceeding it flushes stdout, writes "
             f"HTMLK_STACK_OVERFLOW to stderr and exits {recursion['overflow_exit_code']} "
             "identically in generated C and direct x86-64. Kernel/user refuse recursive "
             f"cycles and max_depth= with {recursion['bounded_code']}."),
            "Unsigned arithmetic wraps modulo 2**width; indexes are u32/u64/i32/i64 or integer literals (runtime signed/negative or out-of-range indexes exit 66 HTMLK_ARRAY_BOUNDS).",
        ],
        # The same structured, compiler-derived block describe() publishes, so
        # `describe --brief --json` carries tag attributes and target rules too.
        "capabilities": caps,
        "entry": {
            "linux-native": (f'<program><main>...</main></program>, ending with <print> then <halt/>; '
                             f'on Linux <while> needs no max= and loops accept up to {limits["linux_loop_max"]}, '
                             'static output is uncapped, <input name="n" type="u64" arg="1"/> reads argv[1], '
                             '<read into="buf" count="n" mode="line|word|bytes"/> reads stdin '
                             'into bytes (mode="bytes" optional want= raw chunk; mode="line" optional '
                             'truncated= cut flag), or <read into="buf" count="n" arg="1"/> copies '
                             'argv[1], <print> '
                             'prints text or bytes with a trailing newline by default, <print '
                             'stream="stderr">... uses stderr, and <halt/> or '
                             '<halt code="N|u64 expr"/> exits at any point (low 8 bits)'),
            "kernel": ('<kernel arch="x86_64"><onboot>...</onboot></kernel> (<print> text and '
                       'newline="false" allowed; bytes, <read> and <input> refused)'),
            "user": 'target user, a final <print> then <halt code="N"/> (newline="false" refused)',
        },
        "patterns": [dict(pattern) for pattern in BRIEF_PATTERNS],
        "commands": [
            "python3 scripts/htmlk.py describe --json",
            "python3 scripts/htmlk.py check FILE --target linux",
            "python3 scripts/htmlk.py explain CODE",
        ],
    }


def render_brief(document: dict[str, Any]) -> str:
    """Human-readable form of brief(): one screen, no prose padding."""
    limits = document["limits"]
    lines = [
        "HTMLK brief - " + document["read_before"],
        "",
        "limits (every one is a compile-time check, not advice)",
        (f"  arrays {limits['array_elements']} elements, "
         f"{limits['arrays_per_program']} arrays; literal index 0..length-1 "
         f"(Linux top-level numeric arrays {limits['linux_array_elements']} elements, "
         f"{limits['linux_array_declarations']} declarations, >64 in static .bss; "
         "ref params a:u64[])"),
        (f"  loops {limits['loop_iterations']} iterations (<for> from/to, <while> max, "
         f"<repeat> times) on Kernel and untimed bounded Ring3; Linux and default "
         f"timed Ring3 accept up to {limits['linux_loop_iterations']} and <while> "
         "without max"),
        (f"  bytes {limits['bytes_length']} length, {limits['bytes_declarations']} "
         "buffers (<let type=\"bytes\" length=\"N\" text=\"...\" count=\"n\"/>, Linux only)"),
        (f"  program {limits['estimated_steps']} estimated steps, "
         f"{limits['output_bytes']} output bytes (steps and output capped on "
         f"Kernel and untimed bounded Ring3 only, lifted on Linux and default "
         f"timed Ring3), {limits['ast_nodes']} nodes, "
         f"{limits['source_bytes']} source bytes (Linux {limits['linux_ast_nodes']} "
         f"nodes, {limits['linux_source_bytes']} source bytes)"),
        (f"  functions {limits['functions']} ({limits['function_parameters']} parameters, "
         f"{limits['linux_function_parameters']} on Linux; depth {limits['function_depth']}), "
         f"structs {limits['structs']} "
         f"({limits['struct_fields']} fields), switch {limits['switch_cases']} cases "
         f"(Linux: functions {limits['linux_functions']}, depth "
         f"{limits['linux_function_depth']}, structs {limits['linux_structs']} "
         f"({limits['linux_struct_fields']} fields), switch "
         f"{limits['linux_switch_cases']} cases)"),
        "",
        "numbers, conditions and Linux text/input",
    ]
    lines += [f"  {note}" for note in document["numbers"]]
    lines += ["", "entry"]
    lines += [f"  {name}: {text}" for name, text in document["entry"].items()]
    lines += ["", "patterns that stay inside the limits (each is compiled and run by the tests)"]
    for index, pattern in enumerate(document["patterns"], 1):
        lines.append(f"  {index}. {pattern['name']}: {pattern['why']}")
        lines += [f"     {line}" for line in pattern["source"].rstrip("\n").split("\n")]
        lines.append(f"     -> prints {pattern['expected_stdout'].strip()}")
    lines += ["", "commands"]
    lines += [f"  {note}" for note in document["commands"]]
    return "\n".join(lines)
