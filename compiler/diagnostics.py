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
from . import ir, modules, target_matrix
from .numeric_types import check_untimed_user
from .language import (
    ALLOWED, CHILDREN, REQUIRED, TAG_ALIASES, INT_TYPES, SCALAR_TYPES,
    CompileError,
    MAX_SOURCE_BYTES, MAX_LINUX_SOURCE_BYTES,
    MAX_NODES, MAX_RUNTIME_STEPS, MAX_LOOP_TIMES, MAX_ARRAY_LENGTH,
    MAX_LINUX_LOOP_TIMES, MAX_SWITCH_CASES, MAX_BYTES_LENGTH, MAX_BYTES_DECLS,
    MAX_ARRAY_DECLS, MAX_LINUX_ARRAY_LENGTH, MAX_LINUX_ARRAY_DECLS,
    MAX_FUNCTIONS, MAX_FUNCTION_ARGS, MAX_LINUX_FUNCTION_ARGS, MAX_FUNCTION_DEPTH,
    VOID_TYPE, ARRAY_INDEX_TYPE_ERROR, CALL_STATEMENT_ERROR, VOID_VALUE_ERROR,
    STRUCT_CALL_STATEMENT_ERROR, VOID_RETURN_ERROR,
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

#: Why only some targets keep the 64-iteration / 20000-step caps.
CAP_REASON = (" These caps apply only to --target kernel (ring 0: no preemption or "
              "fault isolation yet) and the browser /live/ guest (no user timer); "
              "Linux and Ring3 run loops under real runtime limits.")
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
    "a <switch> supports at most",
)
# Name the refused request so an agent can plan the split (AGENT_LANGUAGE_COMPARISON.md).
ARRAY_LIMIT = re.compile(
    r"array values require 1\.\.(?P<limit>[0-9]+) decimal integer literals \(this list has (?P<count>[0-9]+)\)")
ARRAY_LENGTH_LIMIT = re.compile(
    r"array length must be a decimal integer between 1 and (?P<limit>[0-9]+) \(got '(?P<size>[0-9]+)'\)")
ARRAY_LOCAL_LIMIT = re.compile(
    r"array length inside a function, a nested block or of struct elements must be "
    r"between 1 and (?P<limit>[0-9]+) \(got '(?P<size>[0-9]+)'\)")
FOR_LIMIT = re.compile(
    r"at most 64 iterations \(from=(?P<first>[0-9]+) to=(?P<last>[0-9]+) "
    r"spans (?P<span>[0-9]+), (?P<over>[0-9]+) over the limit\)")
REPEAT_LIMIT = re.compile(r"(?P<tag>while|repeat) (?P<attr>max|times) must be between 0 and 64 "
                          r"\(got (?P<count>[0-9]+)\)")
INDEX_LIMIT = re.compile(r"array index (?P<index>[0-9]+) out of bounds for length "
                         r"(?P<length>[0-9]+)")
WORK_LIMIT = re.compile(r"estimated work exceeds 20000 steps \(worst case (?P<steps>[0-9]+): "
                        r"(?P<over>[0-9]+) over\)")
BOOLEAN_AS_NUMBER = "expected number expression, got boolean"
NUMBER_AS_CONDITION = "expected boolean expression, got number"
BOOL_AS_NUMBER = "expected number expression, got bool"
NUMBER_AS_BOOL = "expected bool expression, got number"
BOOL_ORDER = "bool values are compared with == and != only"
BOOL_NAME = "is a bool literal, not a name"
BOOL_ARRAY = "is not an array element type"
BOOL_CONVERSION = "conversion requires an integer; a bool is a condition"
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
def _array_limit_hint(over: str) -> str:
    """The array limit, the headroom, and the two shapes that stay inside it."""
    return (f'One <array> holds at most 64 elements and a program declares at most 16 '
            f'arrays{over}. For 65-128 flags keep two u64 words and read bit b as '
            '"(flags[b / 64] >> (b % 64)) & 1"; for longer data split it into two arrays '
            'read by two bounded <for> loops. Run `htmlk describe --brief` before the '
            'first attempt: it prints this limit and the three patterns that stay '
            'inside it.')


# Type words beginners write in type="..." that are not HTMLK types. Used to
# say "'int' is not a type; use a built-in type" instead of asking them to
# declare <struct name="int">. The real list of types stays SCALAR_TYPES.
TYPE_LOOKALIKES = frozenset({
    "int", "integer", "uint", "float", "double", "real", "decimal",
    "number", "string", "str", "text", "char", "character", "byte",
    "u8", "i8", "u16", "i16", "u128", "i128", "long", "short",
    "boolean", "void",
})
# Python AST node class names the compiler prints in "unsupported expression
# syntax: <Name>". Each is replaced by what the reader actually wrote; a class
# name that is not listed falls back to plain language too.
AST_SYNTAX_PLAIN = {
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
DECLARED_NAME = re.compile(r"<(?:let|array|input|for)\b[^>]*?\bname=\"([A-Za-z_][A-Za-z_0-9]*)\"")
FUNCTION_NAMES = re.compile(r"<function\b[^>]*?\bname=\"([A-Za-z_][A-Za-z_0-9]*)\"")
FUNCTION_PARAMS = re.compile(r"params=\"([^\"]*)\"")
UNKNOWN_ATTR = re.compile(r"unknown=\[([^\]]*)\]")
STRUCT_ARGUMENT = re.compile(
    r"function '[^']*' parameter '[^']*' (?:requires struct|takes a struct) "
    r"([A-Za-z_][A-Za-z_0-9]*)")
ATTR_VALUE = re.compile(r'="([^"]*)"')
EXPRESSION_ALPHABET = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_ "
    "+-*/%&|^~<>!=()[],.")


def _scalar_type_phrase() -> str:
    """The compiler's own scalar type list (bool, i32, i64, u32, u64)."""
    return ", ".join(sorted(SCALAR_TYPES))


@dataclass(frozen=True)
class _SourceContext:
    """Where a diagnostic sits in the source, for context-aware hints.

    The presentation layer never reparses or relaxes the grammar: the source
    text is only read to name what the reader wrote (an operator, the tag on
    the line, declared variables) and to phrase the advice in plain language.
    """
    source: str | None = None
    line: int | None = None
    column: int | None = None
    target: str | None = None

    def line_text(self) -> str:
        if not self.source or not self.line or self.line < 1:
            return ""
        lines = self.source.splitlines()
        return lines[self.line - 1] if self.line <= len(lines) else ""

    def line_tag(self) -> str | None:
        match = re.search(r"<([a-z][a-z0-9_-]*)", self.line_text())
        return match.group(1) if match else None


def _operator_in_line(line: str) -> str | None:
    """The unsupported binary operator written on the diagnostic's line."""
    if not line:
        return None
    values = ATTR_VALUE.findall(line)
    texts = values or [line]
    for text in texts:
        for symbol in ("**", "//"):
            if symbol in text:
                return symbol
        if "@" in text:
            return "@"
    return None


def _looks_like_text(expr: str) -> bool:
    """True when an attribute value reads as literal text, not an expression."""
    stripped = expr.strip()
    if not stripped:
        return False
    if any(ord(char) > 127 for char in stripped):
        return True
    if any(char not in EXPRESSION_ALPHABET for char in stripped):
        return True
    if "," in stripped:
        return True
    if re.search(r"[A-Za-z_][A-Za-z_0-9]*\s+[A-Za-z_]", stripped):
        return True
    if re.search(r"[A-Za-z!?][!?]", stripped):
        return True
    return False


def _operator_habit_hint(expr: str) -> str | None:
    """Plain-language repair for a C/JS/Python operator habit in one expression."""
    if "===" in expr:
        return ('Use == for equality, not ===: write test="x == 3". HTMLK has no '
                '=== operator; != is inequality.')
    if "&&" in expr or "||" in expr:
        symbols = " and ".join(symbol for symbol, word in
                               (("&&", "and"), ("||", "or")) if symbol in expr)
        words = " / ".join(word for symbol, word in
                           (("&&", "and"), ("||", "or")) if symbol in expr)
        example = ('test="x &gt; 0 and x &lt; 10"' if "&&" in expr
                   else 'test="x &lt; 0 or x &gt; 3"')
        return (f"Write conditions with {words}, not C-style {symbols}: {example}. "
                "In an HTML attribute &amp;&amp; is only the same symbol; HTMLK spells "
                "the operator and or or.")
    if re.search(r"!(?!=)\s*[A-Za-z_(]", expr):
        return ('Write not instead of !: test="not ok". Inequality is !=, which is '
                'supported: test="x != 3".')
    if re.search(r"(?<![=!<>])=(?!=)", expr):
        return ('A single = is not a comparison: write == for equality, test="x == 3". '
                'To store a value in a variable use <set name="x" value="3"/>.')
    if "**" in expr:
        return ('HTMLK has no ** (power) operator: use * and a small loop, or repeated '
                'multiplication.')
    if "//" in expr:
        return ("HTMLK has no // operator: / is integer division, so write 7 / 2 instead "
                "of 7 // 2.")
    return None


def _declared_names(source: str | None) -> list[str]:
    """Variable and parameter names declared in the source, for typo matches."""
    if not source:
        return []
    names = set(DECLARED_NAME.findall(source))
    for params in FUNCTION_PARAMS.findall(source):
        for part in params.replace(" ", "").split(","):
            name = part.split(":", 1)[0]
            if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
                names.add(name)
    return sorted(names)


def _function_names(source: str | None) -> list[str]:
    """Function names declared in the source, for undefined-call typo matches."""
    if not source:
        return []
    return sorted(set(FUNCTION_NAMES.findall(source)))


def _unknown_attr_suggestion(tag: str, message: str) -> str:
    """'Did you mean ...? ' for a misspelled attribute, or empty when far."""
    listed = UNKNOWN_ATTR.search(message)
    if not listed:
        return ""
    allowed = sorted(ALLOWED.get(tag, set()))
    for unknown in re.findall(r"'([^']*)'", listed.group(1)):
        close = get_close_matches(unknown, allowed, n=1, cutoff=0.6)
        if close:
            return f"Did you mean '{close[0]}'? "
    return ""


def _user_missing_halt(source: str | None) -> bool:
    """True when a user-target program ends with <print> but has no <halt/>."""
    if not source:
        return False
    text = re.sub(r"<!--.*?-->", "", source, flags=re.S).rstrip()
    for pattern in (r"</main>\s*</program>$", r"</onboot>\s*</kernel>$",
                    r"</main>$", r"</onboot>$", r"</program>$", r"</kernel>$"):
        closing = re.search(pattern, text)
        if closing:
            text = text[:closing.start()].rstrip()
            break
    if re.search(r"<halt\b", text):
        return False
    return bool(re.search(r"(?:<print\b[^>]*/>|<print\b[^>]*>.*?</print>)\Z",
                          text, re.S))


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


def _hint_for(message: str, ctx: _SourceContext) -> tuple[str, str | None]:
    if "UTF-8 BOM" in message:
        # A BOM is valid UTF-8 but not HTMLK source; name the encoding marker
        # and the save option that removes it (HK002 is the input-encoding code).
        return "HK002_UTF8", modules.BOM_HINT
    if message.startswith("<print> text and numeric output is not allowed inside a <function>"):
        return "HK100_COMPILE", (
            'A <function> returns a value: move <print> into <main>/<onboot>, or print a '
            'bytes buffer with <print value="buf" length="n"/>.')
    if message == "implicit program statements cannot mix with <main> or <function>":
        return "HK100_COMPILE", (
            'Wrap the statements in <main>...</main> (keep <function> as a sibling at the '
            'top), or move them into the <function>.')
    if message.startswith("bad typed parameter"):
        quoted = re.search(r"bad typed parameter '([^']*)'", message)
        declared = quoted.group(1).rsplit(":", 1)[-1].strip() if quoted else ""
        if declared.endswith("[]") and declared[:-2] not in SCALAR_TYPES:
            return "HK202_TYPE", (
                'A struct array cannot be passed by reference: pass a numeric array '
                '(params="pts:u64[]") on Linux, or pass one struct value at a time '
                '(params="p:Point").')
        return "HK202_TYPE", (
            'Write each parameter as name:type, for example params="x:u64" or '
            'params="a:u64,b:u64". Types are u32, u64, i32, i64, bool, a declared '
            'struct (p:Point), or on Linux a numeric array (a:u64[]) or bytes (b:bytes).')
    if ("recursive function calls" in message
            or "max_depth is only supported on the Linux target" in message):
        return "HK211_TARGET", (
            'Recursive function calls and max_depth="N" are supported on the Linux '
            'target only; kernel, Ring3 and browser functions stay acyclic. Build '
            'with --target linux.')
    if "max_depth" in message and "stack budget" in message:
        return "HK301_BOUNDS", (
            'Linux recursion uses a 4 MiB (4194304-byte) stack budget: max_depth '
            'times frame size must fit inside it. Lower max_depth or shrink the '
            'function frame (fewer or smaller local buffers/arrays).')
    if "max_depth must be a positive decimal integer literal" in message:
        return "HK102_ATTRS", (
            'Write max_depth as a positive decimal integer literal on a Linux '
            '<function>, for example max_depth="1000".')
    if "<print> has no text= attribute" in message:
        return "HK102_ATTRS", (
            'Put literal text in the element body: <print>...</print> prints the text '
            'and a trailing newline. Write <print newline="false">...</print> to omit '
            'the newline, or <print value="x"/> for one number.')
    if "newline must be" in message:
        return "HK102_ATTRS", (
            'newline= accepts exactly "true" (the default: append a trailing LF) or '
            '"false" (omit it): <print newline="false">words: </print>. Any other '
            'value is refused at compile time.')
    if '<print newline="false"> is not supported on the' in message:
        return "HK211_TARGET", (
            'Ring3 and browser reports are line-oriented syscalls that require a final '
            'newline and printable ASCII. Build with --target linux (or the kernel '
            'target) to use <print newline="false">.')
    if "bytes text has unsupported escape" in message:
        return "HK102_ATTRS", (
            'A bytes text="..." literal supports only four backslash escapes: \\n '
            '(newline), \\t (tab), \\\\ (backslash) and \\" (double quote). Write \\n '
            'for a newline instead of \\r or \\0; store any other byte with <store>.')
    if "bytes text ends with a lone backslash" in message:
        return "HK102_ATTRS", (
            'Every backslash in a bytes text="..." literal starts an escape: write '
            '\\\\ for one literal backslash, or end the text before the backslash.')
    if "bytes text encodes to" in message:
        return "HK301_BOUNDS", (
            'length= is the buffer capacity in bytes, not characters: UTF-8 text such '
            'as Korean takes 3 bytes per Hangul syllable ("가" is 3 bytes). Raise '
            'length= to at least the encoded byte count, or shorten the text.')
    if "bytes count= is only supported on the Linux target" in message:
        return "HK211_TARGET", (
            'A bytes count="n" attribute counts a text="..." literal into a '
            'pre-declared u64 variable on the Linux target only: build with '
            '--target linux. The kernel and Ring3 targets refuse bytes count= by name.')
    if "bytes count= needs a text=" in message:
        return "HK102_ATTRS", (
            'count="n" stores the encoded UTF-8 byte length of the text="..." literal, '
            'so it needs one: write <let name="s" type="bytes" length="16" '
            'text="hello" count="n"/> after <let name="n" type="u64" value="0"/>.')
    if 'count= is only valid with type="bytes" and text=' in message:
        return "HK102_ATTRS", (
            'count="n" belongs to a bytes text literal only: write <let name="n" '
            'type="u64" value="0"/><let name="s" type="bytes" length="16" '
            'text="hello" count="n"/>. Numeric <let> takes no count=.')
    if "<let> count= must be the plain name" in message:
        return "HK202_TYPE", (
            'count= takes one bare declared variable name (no expression or brackets): '
            '<let name="n" type="u64" value="0"/> then <let name="s" type="bytes" '
            'length="16" text="hello" count="n"/>.')
    if "<let> count= cannot name the bytes buffer" in message:
        return "HK202_TYPE", (
            'count= receives the literal byte length into a different u64 variable: '
            'declare <let name="n" type="u64" value="0"/> before <let name="s" '
            'type="bytes" length="16" text="hello" count="n"/>; the buffer itself '
            'is not a number.')
    if "<let> count= names" in message:
        return "HK202_TYPE", (
            'Declare the u64 variable before the bytes <let> that fills it: '
            '<let name="n" type="u64" value="0"/> then <let name="s" type="bytes" '
            'length="16" text="hello" count="n"/>.')
    if "<let> count= must name a declared u64" in message:
        return "HK202_TYPE", (
            'count= must name a u64 variable declared earlier; u32, i64, bool, struct, '
            'array and bytes variables are refused. Declare <let name="n" type="u64" '
            'value="0"/> before the bytes <let>.')
    if "a bytes buffer cannot take both value= and text=" in message:
        return "HK102_ATTRS", (
            'Choose one bytes initializer: text="..." for a literal (UTF-8 bytes, '
            'with \\n, \\t, \\\\ and \\" escapes), or no initializer plus <store> for '
            'runtime bytes. value= is not accepted on a bytes buffer.')
    if 'text= is only valid with type="bytes"' in message:
        return "HK102_ATTRS", (
            'text= initialises a bytes buffer only: write <let name="s" type="bytes" '
            'length="16" text="hello"/>. Numeric scalars keep <let name="n" '
            'value="1"/> and print text with <print>text</print>.')
    if "<read> is only supported on the Linux target" in message:
        return "HK211_TARGET", (
            'HTMLK <read> fills a bytes buffer from the Linux process stdin or '
            'argv[k]: build with --target linux. Declare the buffer first '
            '(<let name="buf" type="bytes" length="64"/>), a u64 count variable '
            'and optionally a bool eof flag, then write <read into="buf" '
            'count="n" mode="line|word" eof="done"/> or <read into="buf" '
            'count="n" arg="1"/>. The kernel and Ring3 targets have no stdin or '
            'argv channel and refuse <read> by name.')
    if "<read> mode must be" in message:
        return "HK202_TYPE", (
            'mode= chooses how many bytes one <read> takes: mode="line" reads one '
            'line (strips the trailing LF or CRLF) and mode="word" skips ASCII '
            'whitespace and reads one word. Any other spelling is refused at compile '
            'time; write mode="line" or mode="word", or arg="k" to copy argv[k].')
    if "<read> arg must be" in message:
        return "HK102_ATTRS", (
            'arg= is a literal command-line argument position starting at 1: '
            'arg="1" copies argv[1] into the bytes buffer. Write positive decimal '
            'digits only (no 0, sign, name or expression); omit arg= to read from '
            'stdin with mode="line" or mode="word".')
    if "<read> arg= reads argv[k] directly and cannot be combined" in message:
        return "HK102_ATTRS", (
            'arg= copies one argv[k] directly into the buffer and takes no mode= or '
            'eof=: write <read into="buf" count="n" arg="1"/> alone, or read stdin '
            'with <read into="buf" count="n" mode="line|word" eof="done"/> '
            'without arg=.')
    if "<read> needs mode=" in message:
        return "HK102_ATTRS", (
            'Write mode="line" or mode="word" to read stdin into the bytes buffer, '
            'or arg="1" to copy argv[1]: <read into="buf" count="n" mode="line"/> '
            'or <read into="buf" count="n" arg="1"/>. into= and count= are always '
            'required.')
    if "<read>" in message and "must be the plain name of a declared variable" in message:
        return "HK202_TYPE", (
            'into=, count= and eof= take bare declared variable names (no brackets, '
            'expressions or quotes): <read into="buf" count="n" mode="line" '
            'eof="done"/>. Declare the bytes buffer, a u64 count and a bool eof flag '
            'before the element.')
    if "<read> into=" in message:
        return "HK202_TYPE", (
            'into= names a bytes buffer declared earlier in the same or an enclosing '
            'scope: <let name="buf" type="bytes" length="64"/>. A numeric, bool, '
            'struct or array variable is not a byte buffer.')
    if "<read> count=" in message:
        return "HK202_TYPE", (
            'count= names a u64 variable declared earlier, which receives the number '
            'of bytes <read> stored: <let name="n" type="u64" value="0"/> before '
            '<read into="buf" count="n" mode="line"/>. u32, i64 or bool variables '
            'are refused.')
    if "<read> eof=" in message:
        return "HK202_TYPE", (
            'eof= names a bool variable declared earlier, set true when stdin ends '
            'before any content byte and false otherwise: <let name="done" '
            'type="bool" value="false"/> then <read into="buf" count="n" '
            'mode="line" eof="done"/>. Without eof= an immediate EOF ends the '
            'process with exit 67 and HTMLK_INPUT_ERROR: EOF.')
    if "<input> ok=" in message:
        return "HK202_TYPE", (
            'ok= names a pre-declared bool variable that reports whether the token '
            'was read: <let name="flag" type="bool" value="false"/> then <input '
            'name="n" type="u64" ok="flag"/> on the Linux target only. A valid '
            'token stores the value and sets flag true; EOF, MISSING_ARG, '
            'INVALID_TOKEN or OUT_OF_RANGE stores 0 (false for bool), sets flag '
            'false and continues without stderr or exit 67. Write one bare '
            'declared bool variable name, never an expression or brackets; without '
            'ok= a failed read exits 67 with HTMLK_INPUT_ERROR.')
    if "invalid attributes on <read>" in message:
        return "HK102_ATTRS", (
            '<read> takes into= (a declared bytes buffer), count= (a declared u64 '
            'variable), plus either mode="line" or mode="word" (with optional eof=, '
            'a declared bool variable) or arg="k" (copy argv[k]): <read '
            'into="buf" count="n" mode="line" eof="done"/> or <read '
            'into="buf" count="n" arg="1"/>. into= and count= are always required, '
            'and arg= cannot be combined with mode= or eof=.')
    if "<read> arg= needs a positive decimal integer literal" in message:
        return "HK102_ATTRS", (
            'Write <read into="buf" count="n" arg="1"/> with a positive decimal '
            'argv index and no mode= or eof=.')
    if "bytes store literal value must be in 0..255" in message:
        return "HK301_BOUNDS", (
            'One byte holds 0..255. A literal value= stored into a bytes buffer is '
            'checked at compile time and refused outside that range (for example '
            '256 or -1). Store a u64 variable or computed expression instead when '
            'you want the low 8 bits kept (v mod 256, so a runtime 256 stores 0).')
    if "<input> reads one numeric token and cannot read a bytes buffer" in message:
        return "HK202_TYPE", (
            '<input> reads one number token, not text. For a bytes buffer declare '
            '<let name="buf" type="bytes" length="64"/> and a count variable '
            '<let name="n" type="u64" value="0"/> first, then read one line or word '
            'with <read into="buf" count="n" mode="line|word"/>.')
    if "bytes is only supported on the Linux target" in message:
        return "HK211_TARGET", (
            'A bytes buffer is fixed-length stack byte storage for Linux processes: '
            f'declare <let name="s" type="bytes" length="64"/> (optionally with '
            'text="literal") and build with --target linux. The kernel and Ring3 '
            'targets have no Linux byte-output channel and refuse bytes buffers, '
            'bytes text literals and bytes prints by name (exit 66 on Linux for an '
            'out-of-bounds index).')
    if "bytes buffer requires length=" in message:
        return "HK102_ATTRS", (
            'A bytes buffer needs an explicit literal capacity: write '
            '<let name="s" type="bytes" length="64"/>. length= is a positive decimal '
            f'literal from 1 to {MAX_BYTES_LENGTH}; it is not a formula, a variable or a '
            'missing default. The buffer starts zeroed and stores bytes with '
            '<store name="s" index="0" value="65"/>.')
    if "a bytes buffer is zero-initialised and takes no value=" in message:
        return "HK102_ATTRS", (
            'Like a struct, a bytes buffer is declared empty and zero-initialised: '
            'omit value=, then either initialise it with a literal '
            '<let name="s" type="bytes" length="16" text="hello"/> or write bytes one '
            'at a time with <store name="s" index="i" value="65"/> and read them '
            'with s[i] or print the whole range with <print value="s" length="n"/>.')
    if "bytes length must be a decimal integer between 1 and" in message:
        return "HK301_BOUNDS", (
            f'A bytes buffer holds 1..{MAX_BYTES_LENGTH} bytes and up to {MAX_BYTES_DECLS} '
            'buffers may be declared per program. Write length= as one positive '
            'decimal integer literal (for example length="256"); 0, negative numbers, '
            'expressions and variables are refused. Print a range with '
            '<print value="s" length="n"/> where 0..length is accepted.')
    if "bytes buffers are supported (this program declares" in message:
        return "HK301_BOUNDS", (
            f'A program may declare at most {MAX_BYTES_DECLS} bytes buffers '
            f'(each up to {MAX_BYTES_LENGTH} bytes). Reuse one buffer or move '
            'unrelated byte work into a separate program.')
    if 'length= is only valid with type="bytes"' in message:
        return "HK102_ATTRS", (
            'length= belongs only to a bytes buffer, and its type spelling is exactly '
            '<let name="s" type="bytes" length="64"/> — not type="byte", '
            'type="string" or type="u8". Numeric scalars keep <let name="n" '
            'value="0"/> and structs keep <let name="p" type="Point"/>.')
    if "bytes is not an array element type" in message:
        return "HK202_TYPE", (
            'Declare a fixed byte buffer with <let name="s" type="bytes" length="64"/> '
            'instead of <array>: read one byte as s[i] (unsigned 0..255) and write '
            'one with <store name="s" index="i" value="..."/>. A numeric <array> '
            'still holds u32/u64/i32/i64 or struct elements.')
    if ("bytes is not a function return type" in message
            or "a bytes buffer cannot be a struct field" in message):
        return "HK202_TYPE", (
            'A bytes buffer is a local fixed-length block: declare <let name="s" '
            'type="bytes" length="N"/> inside the entrypoint or function that uses '
            'it. On Linux a function may take the buffer by reference with '
            'params="buf:bytes"; bytes is not a return, field or scalar value.')
    if "bytes print requires value= naming the buffer" in message:
        return "HK102_ATTRS", (
            'Raw byte output names the buffer in value= and gives the count in '
            'length=: <print value="s" length="n"/>. Use a plain <print value="x"/> '
            'for one number and <print value="s" length="s_len"/> for n raw bytes.')
    if "<print length=...> needs the name of a declared bytes buffer" in message:
        return "HK202_TYPE", (
            'The value= of a bytes print must be the bare name of a declared bytes '
            'buffer (not a number, string or expression): keep the buffer in a variable '
            'such as s and write <print value="s" length="n"/>.')
    if "bytes index must be u32/u64/i32/i64 or an integer literal" in message:
        return "HK202_TYPE", (
            'A bytes index is a u32/u64/i32/i64 value or an integer literal, exactly '
            'like an array index: write s[i] with i declared as an integer type. A '
            'signed value (the index < 0) or an index at or above the buffer capacity '
            'faults at run time with exit 66 and HTMLK_ARRAY_BOUNDS on both generated C '
            'and the direct x86-64 backend.')
    if ARRAY_INDEX_TYPE_ERROR in message:
        return "HK202_TYPE", (
            'An array index is a u32/u64/i32/i64 value or an integer literal: declare '
            'the index with one of those types (a signed index such as i64 is allowed '
            'and checked at run time). A bool is a condition, not an index. A negative '
            'or too-large runtime index exits 66 with HTMLK_ARRAY_BOUNDS on both '
            'generated C and the direct x86-64 backend.')
    if "returns void and has no value" in message:
        return "HK202_TYPE", (
            'A returns="void" function produces no value: call it as a statement with '
            '<call value="name(a, b)"/> instead of using it in <let>, <set>, <print>, '
            '<return> or another expression.')
    if "has no value to return" in message or message == VOID_RETURN_ERROR:
        return "HK202_TYPE", (
            'A returns="void" function produces no value: write a bare <return/> to '
            'return early, or omit it at the end. A <return value="..."/> there is '
            'refused at compile time; if the function must produce a value, declare '
            'returns="u64" (or i64/i32/u32/bool/a struct) and end every path with '
            '<return value="..."/>.')
    if "must return one" in message:
        return "HK202_TYPE", (
            'A function that returns a value needs <return value="..."/>; a bare '
            '<return/> (no value=) is only accepted in a returns="void" function '
            'to return early.')
    if "stream must be" in message:
        return "HK102_ATTRS", (
            'stream= accepts exactly "stdout" (the default) or "stderr": '
            '<print stream="stderr">error</print>. Any other value is refused at '
            'compile time.')
    if 'stream="stderr" is only supported on the Linux target' in message:
        return "HK211_TARGET", (
            'stream="stderr" is Linux-only: build with --target linux. Kernel and '
            'Ring3 user programs refuse it by name; stream="stdout" is the default '
            'everywhere.')
    if CALL_STATEMENT_ERROR in message:
        return "HK201_EXPR", (
            'The <call> statement names exactly one function call: '
            '<call value="fn(a, b)"/>. Conversions such as u64(x) and expressions '
            'such as fn(x) + 1 are not call statements; bind a value with <let> instead.')
    if STRUCT_CALL_STATEMENT_ERROR in message:
        return "HK202_TYPE", (
            'A struct-returning call produces a whole struct value, not a bare '
            'statement: bind it with <let name="p" type="StructName" '
            'value="make(...)"/> or pass it directly where that struct type is '
            'required.')
    if "function parameters exceed limit of" in message:
        return "HK301_BOUNDS", (
            f'Functions take at most {MAX_LINUX_FUNCTION_ARGS} parameters on Linux '
            f'(six System V argument registers: rdi, rsi, rdx, rcx, r8, r9) and at most '
            f'{MAX_FUNCTION_ARGS} on kernel and Ring3. Group related values into a '
            '<struct> parameter to pass more than that in one argument.')
    if "bytes length must be u32/u64 or a non-negative integer literal" in message:
        return "HK202_TYPE", (
            'The length= of <print value="s" length="n"/> is a u32/u64 value or a '
            'non-negative integer literal from 0 to the buffer capacity: pass a '
            'u64 variable n or a literal such as length="5"; negative numbers, '
            'booleans and signed values are refused.')
    if "bytes index" in message and "out of bounds for length" in message:
        return "HK301_BOUNDS", (
            'A bytes buffer of length N has valid indexes 0..N-1: read s[0] for the '
            'first byte and s[N - 1] for the last. A literal index is checked before '
            'code generation, and a runtime index at or above N exits 66 with '
            'HTMLK_ARRAY_BOUNDS on both generated C and the direct x86-64 backend.')
    if "bytes length" in message and "out of bounds for length" in message:
        return "HK301_BOUNDS", (
            'A bytes print length must be 0..N for a buffer of capacity N: 0 writes '
            'nothing and N writes the whole buffer. The same out-of-range count '
            'exits 66 with HTMLK_ARRAY_BOUNDS at run time when it is not a literal.')
    if "requires an indexed element" in message:
        quoted = re.search(r"array '([^']*)'", message)
        name = quoted.group(1) if quoted else "a"
        if "use <store>" in message:
            return "HK203_ARRAY_SCALAR", (
                f"An array is storage, not one number: '{name}' names the whole array, "
                f"so <set> cannot assign it. Write one element with <store "
                f'name="{name}" index="i" value="..."/>; read one element as '
                f"{name}[i].")
        return "HK203_ARRAY_SCALAR", (
            f"An array is storage, not one number: '{name}' names the whole array. Read "
            f"one element with {name}[i] (write one with <store name=\"{name}\" "
            f'index="i" value="..."/>); a scalar parameter, <print value=...>, <let>, '
            f"arithmetic, test=... and <return> each take one element, not the array. "
            f'Pass the whole array only to a Linux reference parameter '
            f'(params="a:u64[]").')
    if "requires an indexed byte; use" in message:
        return "HK202_TYPE", (
            'A bytes buffer is not a number: read one unsigned byte (0..255, typed u64) '
            'with s[i], or write raw bytes with <print value="s" length="n"/>. '
            'Store a byte with <store name="s" index="i" value="65"/>; a literal '
            'value must be 0..255, while a runtime value keeps its low 8 bits '
            '(256 stores as 0).')
    if "holds raw bytes, not a scalar or struct" in message:
        return "HK102_ATTRS", (
            'Write one byte with <store name="s" index="i" value="..."/>; <set> '
            'assigns whole scalar variables and struct fields, never a bytes buffer '
            'or its indexed byte. Read a byte as s[i].')
    if "<input> is only supported on the Linux target" in message:
        return "HK211_TARGET", (
            'HTMLK <input> reads one token from the Linux process stdin or argv: '
            'check/build it with --target linux. The kernel and Ring3 targets have '
            'no input channel and refuse the element by name.')
    if "<input> type must be one of" in message:
        return "HK202_TYPE", (
            'HTML form types such as type="number" or type="text" are not HTMLK '
            'types. Write <input name="n" type="u64"/> (or u32, i32, i64, bool); '
            'it reads one whitespace-separated integer token, not a form field. '
            'bool reads 0 or 1.')
    if "<input> arg must be" in message:
        return "HK102_ATTRS", (
            'arg= is a literal command-line argument position starting at 1: '
            'arg="1" reads argv[1]. Write positive decimal digits only (no 0, '
            'sign, name or expression); omit arg= to read from stdin instead.')
    if ("invalid attributes on <input>" in message
            or "attribute" in message and "<input>" in message
            or "attributes" in message and "<input>" in message):
        return "HK102_ATTRS", (
            'HTMLK <input> is not an HTML form input: there is no placeholder, '
            'value, min or name=... form field. Allowed attributes are name, type '
            'and the optional arg (argv index) and ok (a declared bool variable for '
            'a non-fatal read). type must be one of u32, u64, i32, '
            'i64, bool. Example: <input name="n" type="u64"/> reads one token from '
            'stdin; <input name="n" type="u64" arg="1"/> reads argv[1].')
    chain = next((fragment for fragment in CHAIN_ERRORS if fragment in message), None)
    if chain:
        return "HK108_CHAIN", (
            'Write <elseif test="..."> (or <elif>) either inside its <if> as the '
            'final clauses matching <else> (<if>...<elseif>...</elseif><else>'
            '...</else></if>, preferred) or directly after the </if> or </elseif> '
            'it continues at the same level (<if>...</if><elseif>...'
            '</elseif><else>...</else>), with at most one final <else>. Do not mix '
            'the inner and sibling forms in one chain.')
    switch = next((fragment for fragment in SWITCH_ERRORS if fragment in message), None)
    if switch:
        return "HK110_SWITCH", (
            'Write <switch expr="..."> as one or more <case value="N"> and at '
            'most one final <default>; every case value is a unique integer '
            'literal and is compared with the subject once.')
    if message.startswith("native backend: Ring3 stack frames need "):
        return "HK212_NATIVE_SCOPE", (
            'Reduce local array lengths or the number of struct fields. Each field '
            'uses 8 bytes per element or parameter copy. Recheck with '
            'htmlk check --native --target user.')
    if message.startswith("native backend: Ring3 program needs "):
        return "HK212_NATIVE_SCOPE", (
            'Reduce generated instructions or printed text to fit the HKEX code '
            'page. Recheck with htmlk check --native --target user.')
    if "cannot contain itself by value" in message:
        return "HK202_TYPE", (
            'Write the inner members as integer fields (type="i64") instead of the '
            'struct itself; a value struct nests as its fields\' 8-byte slots, so a '
            'cycle would have no finite size.')
    if ("structs deep; a value struct may nest at most" in message
            or ("nests deeper than" in message and "struct levels" in message)):
        return "HK202_TYPE", (
            f'Flatten one level: declare the deepest value with integer fields, or '
            f'read the leaf you actually need. Nesting is limited to {MAX_STRUCT_DEPTH} '
            f'levels on Kernel/Ring3 and {MAX_LINUX_STRUCT_DEPTH} on Linux.')
    if "<struct> supports at most" in message or "<struct> definitions are supported" in message:
        return "HK301_BOUNDS", (
            f'Kernel and Ring3 allow {MAX_STRUCT_FIELDS} fields per struct and '
            f'{MAX_STRUCTS} structs; the Linux target allows {MAX_LINUX_STRUCT_FIELDS} '
            f'field slots and {MAX_LINUX_STRUCTS} structs. Split the value into nested '
            'structs or build with --target linux.')
    if "field slots once nested structs are expanded" in message:
        return "HK202_TYPE", (
            'Count the leaves, not the members: every integer field of every nested '
            f'struct is one slot, so keep the expanded struct at {MAX_STRUCT_FIELDS} '
            f'fields or fewer on Kernel/Ring3 ({MAX_LINUX_STRUCT_FIELDS} on Linux).')
    if "would share the generated slot name" in message:
        return "HK202_TYPE", (
            'Rename one of the fields: the flattened layout joins a nested path with '
            '"__", so a literal field named like a nested path would address the same slot.')
    if "would share the generated helper name" in message:
        return "HK202_TYPE", (
            'Rename one struct or field: a whole nested member is copied by a helper '
            'named after its struct and dotted path, so a struct name ending in "_" and '
            'a field starting with "_" can name one helper twice.')
    if (m := re.search(r"has no field '([^']*)'; it declares (.*)", message)):
        p, r = m.groups()
        a, d, b = p.rpartition(".")
        s = [x.strip()[len(a) + 1:] if d else x.strip() for x in r.split(",") if x.strip() and (not d or x.strip().startswith(a + "."))]
        c = get_close_matches(b, s, n=1, cutoff=0.6)
        n = f"Did you mean '{a + '.' if d else ''}{c[0]}'? " if c else ""
        return "HK202_TYPE", n + 'Read or write one member path that ends at an integer field (p.x, p.inner.x, p[index].inner.x).'
    if "has no field order" in message:
        return "HK202_TYPE", 'Compare one field (a.x < b.x); a whole struct allows only == and !=.'
    if "not a struct;" in message and "has no fields" in message:
        return "HK202_TYPE", (
            'Stop the path at the integer field: only a member whose type is another '
            'declared <struct> has fields of its own.')
    near = ARRAY_LIMIT.search(message) or ARRAY_LENGTH_LIMIT.search(message)
    if near:
        count = near.groupdict().get("count") or near.groupdict().get("size")
        limit = int(near.groupdict().get("limit") or MAX_ARRAY_LENGTH)
        over = (f" ({count} requested, {int(count) - limit} over the "
                f"{limit} limit)") if count and int(count) > limit else ""
        if limit > MAX_LINUX_LOCAL_ARRAY_LENGTH:
            return "HK301_BOUNDS", (
                f"Linux top-level numeric arrays hold at most {limit} elements in "
                f"static .bss{over} (1 GiB for all of them together). Declare the "
                "<array> directly inside <main>; function and nested-block arrays "
                f"stay on the stack and are 1..{MAX_LINUX_LOCAL_ARRAY_LENGTH}.")
        if limit > MAX_ARRAY_LENGTH:
            return "HK301_BOUNDS", (
                f"A Linux array value list or stack array holds at most {limit} "
                f"elements{over}. For more data declare a top-level numeric <array> "
                "in <main> with length= (static storage) and fill it in a loop.")
        return "HK301_BOUNDS", _array_limit_hint(over)
    near = ARRAY_LOCAL_LIMIT.search(message)
    if near:
        return "HK301_BOUNDS", (
            f"Only a top-level numeric Linux <array> inside <main> uses static .bss "
            f"(up to {MAX_LINUX_ARRAY_LENGTH} elements); arrays inside a function, a "
            f"nested block or of structs live on the stack and are capped at "
            f"{near.group('limit')} elements. Move the declaration to <main> and pass "
            "it to the function by reference (params=\"a:u64[]\").")
    if "static frame budget" in message or "recursion stack budget" in message:
        return "HK301_BOUNDS", (
            "Linux checks stack use at compile time: every frame on the deepest "
            f"non-recursive call path from <main> must fit in {MAX_LINUX_CHAIN_STACK} "
            f"bytes together, and recursion has its own {MAX_STACK_BUDGET}-byte budget. "
            "Large arrays belong in a top-level numeric <array> in <main> (static "
            "storage, passed by reference with params=\"a:u64[]\").")
    if "(1 GiB) static budget" in message:
        return "HK301_BOUNDS", (
            f"All top-level Linux arrays share {MAX_LINUX_STATIC_BYTES} bytes of static "
            "storage (8 bytes per element). Shrink an array, reuse one buffer, or "
            "process the data in chunks.")
    if "nests too deeply for the compiler" in message:
        return "HK301_BOUNDS", (
            "A very long <elseif>/<switch> chain or call chain lowers to nesting the "
            "compiler walks recursively. Split it: dispatch through a few functions, "
            "or look values up in an <array> instead of one branch per value.")
    if "bounded arrays are supported" in message:
        return "HK301_BOUNDS", (
            f"Kernel and Ring3 allow at most {MAX_ARRAY_DECLS} arrays; Linux allows up to "
            f"{MAX_LINUX_ARRAY_DECLS}. Consolidate the declarations or reduce the array count.")
    if "array reference parameters are only supported on the Linux target" in message:
        return "HK211_TARGET", (
            "Numeric arrays are passed by reference only on the Linux target "
            "(params=\"a:u64[]\", with runtime capacity checks); kernel and Ring3 "
            "functions take scalar or struct values only. Build with --target linux.")
    if ("array variable; pass an array name" in message
            or (" requires a " in message and " array; " in message)
            or "not array '" in message):
        return "HK202_TYPE", (
            "A numeric array reference parameter is spelled name:u64[] (or u32[], "
            "i32[], i64[]) on Linux; pass a declared array variable of the same "
            "element type with a bare name, not an element or expression.")
    near = FOR_LIMIT.search(message)
    if near:
        return "HK301_BOUNDS", (
            'A <for> runs at most 64 times and its bounds are literal, ascending u64 '
            f'values: from={near.group("first")} to={near.group("last")} spans '
            f'{near.group("span")} steps. Split it into two loops that add into the '
            'same accumulator, e.g. from="0" to="63" then from="64" to="99", or '
            'keep at most 64 items in one array and read it in two passes.' + CAP_REASON)
    near = REPEAT_LIMIT.search(message)
    if near:
        return "HK301_BOUNDS", (
            f'A <{near.group("tag")}> stops after 64 iterations ({near.group("attr")}=), and '
            f'{near.group("count")} was refused. Use nested loops of at most 64 each, move '
            'work that does not depend on the loop variable before the loop, or keep a '
            'running value in an accumulator instead of repeating the whole body.' + CAP_REASON)
    near = INDEX_LIMIT.search(message)
    if near:
        length = int(near.group("length"))
        return "HK301_BOUNDS", (
            f'Indexes are 0..{length - 1} for length={length}: read the first element as '
            f'a[0] and the last as a[{length - 1}]. A literal index is checked before the '
            'program is generated, so write the offset the data really needs or declare a '
            'longer array (up to 64).')
    near = WORK_LIMIT.search(message)
    if near:
        return "HK301_BOUNDS", (
            f'The compiler adds the worst-case work of every statement and needs '
            f'{near.group("steps")} of the 20000-step budget '
            f'({near.group("over")} over). Reduce iterations, move work out of a loop '
            'body, or compute a value once before the loop instead of inside it.' + CAP_REASON)
    if BOOLEAN_AS_NUMBER in message:
        return "HK202_TYPE", (
            'A comparison is a condition, not a number: it belongs in test=..., a <case> '
            'subject, a boolean operator, or one bool value. To keep the result as a '
            'bool write <let name="flag" type="bool" value="x > 3"/> and use '
            'test="flag"; to keep it as a number start it at 0 and set 1 inside a '
            'branch: <let name="flag" value="0"/><if test="x &gt; 3"><set name="flag" '
            'value="1"/></if>, then print flag. To print a comparison, print inside '
            'each branch.')
    if BOOL_AS_NUMBER in message:
        return "HK202_TYPE", (
            'A bool is a condition, not a number: use it in test=..., with and/or/not, '
            'or compare two flags with == / !=. <print value="flag"/> is refused on '
            'purpose (1/0 would read as a number), so print the decision inside the '
            'branch: <if test="flag"><print value="1"/></if> and '
            '<if test="not flag"><print value="0"/></if>.')
    if NUMBER_AS_BOOL in message:
        return "HK202_TYPE", (
            'A bool <let>, <set>, <return> or argument needs a condition: true, false, '
            'a comparison such as n > 3, a stored flag, or an and/or/not form of '
            'those. A number keeps its numeric type (declare type="u64", u32, i32 or '
            'i64) and becomes a condition through test="n != 0".')
    if BOOL_ORDER in message:
        return "HK202_TYPE", (
            'A condition has two values: compare two flags with == or !=, negate one '
            'with not, or combine them with and/or. Ordering (<, >, <=, >=) needs a '
            'number, so compare the numbers the flags were computed from.')
    if BOOL_CONVERSION in message:
        return "HK202_TYPE", (
            'A bool has no numeric value and no conversion: act on it with '
            '<if test="flag"> (or not/and/or), or compare inside test=... . '
            'u64(...)/i32(...) convert between integer widths only.')
    if BOOL_ARRAY in message:
        return "HK202_TYPE", (
            'An <array> element is a number: keep 0/1 in <array type="u64"> and read '
            'a[i] (or set a bool from "a[i] == 1"), or declare one <let type="bool"> '
            'per flag. A bool has no element width, so no bool array is declared.')
    if BOOL_NAME in message:
        return "HK202_TYPE", (
            'true and false are the two bool literals, so neither can name a binding. '
            'Rename it (for example is_true) and keep using <let type="bool" '
            'value="true"/> for the literal.')
    if NUMBER_AS_CONDITION in message:
        return "HK202_TYPE", (
            'test=... needs a comparison, not a bare value: write test="n != 0" (or '
            'test="1 == 1" for an always-true loop). Comparisons produce a condition, not '
            'a number, so there is nothing to print directly.')
    if "operands must be integers, not boolean" in message:
        return "HK202_TYPE", (
            'Arithmetic and bitwise operators take numbers. Keep the comparison (or '
            'the bool variable) in its own test=... and move the arithmetic outside it: '
            'a flag has no numeric value to add, multiply or shift.')
    if "use explicit" in message and "conversion" in message:
        return "HK202_TYPE", (
            'One value has one type: wrap it once, as u64(x), i32(x), u32(x) or i64(x). A '
            'comparison is not a value and cannot be converted; use it in test=... instead.')
    if "store a value with <store>" in message:
        return "HK102_ATTRS", (
            'Write an array element with <store name="a" index="i" value="..."/>; <set> '
            'assigns a whole variable or one struct field (p.x), never an indexed element.')
    tag = BAD_TAG.search(message)
    if tag:
        name = tag.group(1)
        if name in CHILDREN:
            # The tag exists but not under this parent. Never suggest the tag
            # the reader already wrote; point at the unclosed parent instead.
            parent = message.rsplit(" under ", 1)[-1].strip().strip("<>")
            return "HK101_TAG", (
                f"<{name}> is a real HTMLK tag, but it cannot sit inside <{parent}>. "
                f"If you wrote <{parent} ...> and meant it to be empty, close it with "
                f"'/>' (<{parent} .../>) — not '>' alone — or add </{parent}> before "
                f"<{name}>; otherwise use only tags allowed under <{parent}>.")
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
        if (attrs.group(1) == "while" and "missing=['max']" in message
                and "unknown=[]" in message):
            return "HK102_ATTRS", (
                'The kernel target and the browser /live/ guest need max="N" on <while> '
                '(1..64 iterations): <while test="x &lt; 3" max="64">. On Linux and '
                'Ring3 max= is optional, so the same loop compiles there without it.')
        allowed = ", ".join(sorted(ALLOWED.get(attrs.group(1), set())))
        suggestion = _unknown_attr_suggestion(attrs.group(1), message)
        return "HK102_ATTRS", (f"{suggestion}Allowed attributes: {allowed or '(none)'}. "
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
    if ("user text output allows only printable ASCII" in message
            or message.startswith("native backend: Ring3 text report")):
        return "HK214_USER_TEXT", (
            'A Ring3/browser text <print> is one line of printable ASCII, 95 bytes at '
            'most (the compiler adds the final LF): remove non-ASCII text such as '
            'Hangul, tabs and control characters, or split the message into several '
            '<print> lines (the last <print> sits just before '
            '<halt/>). Build with --target linux to print any UTF-8 text.')
    if "user target requires" in message or "user output" in message:
        if "final unconditional" in message and _user_missing_halt(ctx.source):
            return "HK210_USER_TARGET", (
                'The user target needs a top-level <print> and then <halt/> as its last '
                'two statements. Your program already ends with <print>, so add <halt/> '
                'right after it: <print value="x"/><halt/>.')
        return "HK210_USER_TARGET", (
            "Ring3 user programs need a final unconditional <print> followed by <halt/>; "
            "the browser /live/ guest (no user timer) also allows at most eight reports.")
    if "halt code is only valid" in message:
        return "HK211_TARGET", (
            'Use <halt/> on kernel, or <halt code="7"/> (0..255) on Linux and '
            '--target user.')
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
    if "functions are supported" in message:
        return "HK301_BOUNDS", (
            f"Kernel and Ring3 programs declare at most {MAX_FUNCTIONS} functions; the "
            f"Linux target allows {MAX_LINUX_FUNCTIONS}. Merge small helpers or build "
            "with --target linux.")
    if "source exceeds" in message or "too many" in message or "exceeds" in message:
        return "HK301_BOUNDS", "Reduce input size, nesting, loop count, or static output budget."
    if "outside" in message and "range" in message:
        return "HK202_TYPE", (
            "Use a literal that fits the declared type, or an explicit "
            "u32(...)/u64(...)/i32(...)/i64(...) conversion.")
    if "cannot contain text" in message:
        return "HK105_TEXT", (
            'A <print> with value= takes no child text: write <print value="x"/> to print '
            'one number, or <print>literal text</print> to print that text. Use one <print> '
            'per value.')
    if "invalid expression" in message:
        # A list of values inside one attribute is a different repair from a
        # broken operator: the expression grammar takes one value per <print>.
        quoted = re.search(r"invalid expression '(.*)': ", message)
        expr = quoted.group(1) if quoted else ""
        tokens = expr.split()
        if len(tokens) > 1 and all(re.fullmatch(r"-?[0-9]+", token) for token in tokens):
            return "HK201_EXPR", (
                'One <print> prints one number. Split the values into separate elements, '
                'e.g. <print value="1"/><print value="2"/>, or build the number you want '
                'with an operator such as 1 + 2 in a single value=.')
        if expr.rstrip().endswith(";"):
            example = expr.rstrip()[:-1].rstrip()
            return "HK201_EXPR", (
                'Remove the ; — HTMLK expressions and attributes do not end with a '
                f'semicolon: write value="{example}" instead of value="{expr}".')
        if _looks_like_text(expr):
            if any(char in expr for char in "<>&"):
                return "HK201_EXPR", (
                    'To print text, put it between <print> and </print> — not in '
                    'value="...": <print>your text</print>. value= takes one number '
                    'expression.')
            return "HK201_EXPR", (
                f'To print text, write <print>{expr}</print> — text goes between the '
                'tags, not in value="...". value= takes one number expression such as '
                '<print value="x"/>.')
        habit = _operator_habit_hint(expr)
        if habit:
            return "HK201_EXPR", habit
        return "HK201_EXPR", ('Use a typed expression in quotes; raw < or HTML &lt; are supported '
                              'inside an attribute.')
    if message.startswith("unsupported expression syntax:"):
        name = message.split(":", 1)[1].strip()
        if name == "Compare":
            return "HK100_COMPILE", (
                'HTMLK compares two values at a time: write test="a &lt; b and '
                'b &lt; c" instead of a < b < c. Use and / or / not for conditions '
                '(& is bitwise AND).')
        if name == "Slice":
            return "HK100_COMPILE", (
                'Read one element with a[i]; slice syntax a[0:1] is not supported. '
                'Copy a range with <for name="i" from="0" to="..."> and <store>.')
        if name == "IfExp":
            return "HK100_COMPILE", (
                'Use <if test="..."> with separate branches and <set> instead of '
                'a if c else b.')
        if name == "Lambda":
            return "HK100_COMPILE", (
                'Declare a named <function name="..." params="..." returns="..."> '
                'at the document root instead of lambda.')
        return "HK100_COMPILE", (
            'Write one of the documented expression forms: integers, variables, '
            'a[i], p.field, arithmetic + - * / % & | ^ << >>, comparisons == != < <= '
            '> >=, and and/or/not conditions.')
    if message == "unsupported binary operator":
        operator = _operator_in_line(ctx.line_text())
        if operator == "**":
            return "HK100_COMPILE", (
                'HTMLK has no ** power operator. Use * in a loop: <let name="p" '
                'value="1"/><repeat times="3"><set name="p" value="p * 2"/></repeat> '
                'computes 2**3.')
        if operator == "//":
            return "HK100_COMPILE", (
                'HTMLK has no // operator: / is integer division, so write 7 / 2 '
                'instead of 7 // 2.')
        return "HK100_COMPILE", (
            'HTMLK supports + - * / % and the bitwise operators & | ^ << >> only; '
            '** (power), // (floor division) and @ are not operators.')
    if "<print> must contain 1.." in message and "UTF-8 bytes" in message:
        return "HK100_COMPILE", (
            '<print/> is empty. Give it a number with value= — <print value="x"/> — '
            'or put text between the tags: <print>Hello</print>. There is no text= '
            'attribute.')
    if re.match(r"(?:repeat|while) (?:times|max) must be a decimal integer between", message):
        loop_tag = message.split()[0]
        attr = "times" if loop_tag == "repeat" else "max"
        return "HK100_COMPILE", (
            f'{attr}= must be a literal decimal number, not a variable or expression: '
            f'<{loop_tag} {attr}="3">. For a bound held in a variable use '
            '<while test="i &lt; n" max="64"> (Linux may omit max=).')
    if "for from/to must be unsigned decimal integer literals" in message:
        return "HK100_COMPILE", (
            '<for> bounds must be literal numbers, not variables: '
            '<for name="i" from="0" to="2">. For bounds held in variables use '
            '<while test="i &lt; hi" max="64"> on kernel/user (Linux may omit max=), '
            'or stop inside the loop body.')
    if "only one x86_64 <kernel> or <program> root is supported" in message:
        return "HK100_COMPILE", (
            'A file holds one program: merge both roots into a single '
            '<program>…</program> (or <kernel>…</kernel>) with one <main> or <onboot>.')
    if "expected a <kernel> or <program> root element" in message:
        if (ctx.source and re.search(r"<program\b", ctx.source)
                and not re.search(r"<main\b", ctx.source)):
            return "HK100_COMPILE", (
                '<program> is present but has no <main>. Add <main>...</main> inside '
                '<program> and move the statements to run (and the final <halt/>) into '
                'it; <function> declarations stay outside <main>.')
        return "HK100_COMPILE", (
            'Wrap the program in <program><main>...</main></program> (or <kernel '
            'arch="x86_64"><onboot>...</onboot></kernel>); <function> definitions alone '
            'are not a program.')
    if "undefined variable" in message:
        quoted = re.search(r"undefined variable '([^']*)'", message)
        name = quoted.group(1) if quoted else ""
        close = get_close_matches(name, _declared_names(ctx.source), n=1, cutoff=0.6)
        in_write = ctx.line_tag() in ("set", "store")
        declare = (f'Declare it first with <let name="{name}" value="..."/>; an array is '
                   '<array name="..." .../>.' if in_write else
                   f'Declare it with <let name="{name}" value="..."/> before use and check '
                   'the spelling.')
        if close:
            return "HK100_COMPILE", f"Did you mean '{close[0]}'? {declare}"
        if name[:1].isupper():
            return "HK100_COMPILE", (
                f'{declare} To print text instead of a variable, write <print>{name}</print> '
                '— text goes between the tags.')
        if in_write:
            return "HK100_COMPILE", declare
        return "HK100_COMPILE", (
            f'{declare} To print text instead of a variable, write <print>text</print>.')
    undefined_fn = re.match(r"undefined function '([^']*)'", message)
    if undefined_fn:
        name = undefined_fn.group(1)
        close = get_close_matches(name, _function_names(ctx.source), n=1, cutoff=0.6)
        if close:
            return "HK100_COMPILE", (
                f"Did you mean '{close[0]}'? Declare it with "
                f'<function name="{close[0]}" params="x:u64" returns="u64"> at the '
                "document root.")
        return "HK100_COMPILE", (
            f'Declare it with <function name="{name}" params="x:u64" returns="u64"> '
            "at the document root outside <main>, or import the file that defines it "
            'with <import path="./lib.html"/> before use.')
    struct_arg = STRUCT_ARGUMENT.search(message)
    if struct_arg:
        required = struct_arg.group(1)
        if "takes a struct" in message:
            return "HK100_COMPILE", (
                f"Pass a {required} variable, not a number or expression: "
                f'<let name="p" type="{required}"/> declares one (or copy a whole struct '
                f'value with <let name="q" type="{required}" value="p"/>), then call '
                f"the function with it.")
        return "HK100_COMPILE", (
            f"Pass a {required} variable, or copy a whole struct value with "
            f'<let name="q" type="{required}" value="p"/>.')
    ar = re.match(r"function '([^']*)' expects (\d+) arguments; got (\d+)", message)
    if ar:
        n, w, g = ar.group(1), int(ar.group(2)), int(ar.group(3))
        t = re.search(r'<function\b(?=[^>]*\bname="' + re.escape(n) + r'")[^>]*>', ctx.source or "")
        p = re.search(r'\bparams="([^"]*)"', t.group()) if t else None
        s = f" ({p.group(1)})" if p and p.group(1) else ""
        return "HK100_COMPILE", f"'{n}' expects {w} parameter{'' if w == 1 else 's'}{s}; got {g}. " + ("Pass one argument per parameter." if g < w else "Remove the extra argument(s).")
    if message == '<function> must end with a top-level <return value="..."/>':
        t = re.search(r"<function\b[^>]*>", ctx.line_text())
        a = dict(re.findall(r'([a-z_]+)="([^"]*)"', t.group())) if t else {}
        r = a.get("returns", "")
        x = '<return value="true"/>' if r == "bool" else '<return value="0"/>' if r in SCALAR_TYPES else f'<return value="p"/> ({r} p)' if r else '<return value="..."/>'
        return "HK100_COMPILE", f"'{a.get('name', 'function')}' returns {r or 'a value'}: add {x} as the last top-level statement."
    arg = re.match(r"function arguments must be (\w+)", message)
    if arg:
        g = arg.group(1)
        return "HK100_COMPILE", f"A bool or comparison is a condition, not a number, but this parameter is {g}. Pass a {g} value, or declare it params=\"b:bool\"."
    mx = re.match(r"cannot mix (\w+) and (\w+) without an explicit conversion", message)
    if mx:
        a, b = mx.groups()
        return "HK100_COMPILE", f"Use one type: convert one operand ({a}(y) or {b}(x)), or declare both the same type."
    unknown_type = re.search(r"unknown struct type '([^']+)'", message)
    if unknown_type:
        name = unknown_type.group(1)
        if name.lower() in TYPE_LOOKALIKES:
            return "HK202_TYPE", (
                'Built-in scalar types are '
                f"{_scalar_type_phrase()} (plus type=\"bytes\" for a Linux byte buffer). "
                'Omit type= on <let> to infer it from the value: <let name="x" value="3"/>; '
                'a struct type needs a declared <struct name="...">. Text is not a value: '
                'print it with <print>Hello</print>.')
        return "HK202_TYPE", (
            'Use declared ASCII names with explicit types. '
            f"'{name}' is not a declared struct: declare <struct name=\"{name}\"> at the "
            'document root before using it as a type.')
    if "invalid variable name" in message:
        return "HK202_TYPE", (
            'Names use ASCII letters, digits and underscore only, and may not start with a '
            'digit or be a keyword: write name="score" instead of name="점수". Korean '
            'text belongs inside <print>점수</print>.')
    if "negative literal requires signed" in message:
        return "HK202_TYPE", (
            'u32 and u64 are unsigned and cannot hold a negative number. Declare the '
            'variable type="i64" (or i32), or drop the minus sign for a u64 value.')
    if "name" in message or "type" in message:
        return "HK202_TYPE", "Use declared ASCII names with explicit u32/u64/i32/i64 types."
    if "text is only allowed" in message:
        return "HK105_TEXT", 'Place printable text inside <print>...</print>.'
    if "at least one <print> is required" in message:
        return "HK105_TEXT", (
            'Every program prints at least one number: add <print value="x"/> (one '
            '<print> per number) before <halt/>.')
    return "HK100_COMPILE", None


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
            "a bytes <print> length or <read> content exceeded the buffer "
            "capacity, or a reference parameter was indexed past its capacity",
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
            "<input .../> or <read ... mode=\"line|word\"/> without ok= or eof= "
            "reached the end of stdin before a token or content byte (an empty "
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
            "a <read> line, word or argv[k] is longer than the bytes buffer "
            "capacity",
        ),
        "fix": (
            "Match the declared type to the value's range (for example "
            "type=\"u64\" instead of \"u32\"), add ok=\"flag\" to <input> so an "
            "out-of-range token stores 0 and sets flag false, or enlarge the "
            "bytes buffer capacity for <read>."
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
        },
        "branch_chains": {
            "tag": "elseif",
            "aliases": sorted(alias for alias, target in TAG_ALIASES.items()
                              if target == "elseif"),
            "inner": "inside <if> before </if>, preferred and matching <else>",
            "sibling": "after </if> or </elseif> at the same level",
            "mixing_code": "HK108_CHAIN",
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
            "print_text_bytes": 4096,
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
            " checks (top-level Linux numeric arrays: up to 65536 elements, 64"
            " declarations, above 64 in static .bss). Kernel/Ring3 refuse them:"
            " an array is never a function parameter there; xs[index] reads one,"
            " so array work stays in the program that declares the array.",
            "A branch chain writes <elseif test=\"...\"> (alias <elif>) in two forms: inside its <if> as the final clauses matching <else> (<if>...<elseif>...</elseif><else>...</else></if>, preferred), or as siblings directly after </if> or </elseif> at the same level (<if>...</if><elseif>...</elseif><else>...</else>); at most one final <else>. Both lower to the same nested <if>/<else> tree as <else><if>, so chains cost no nesting depth. Mixing the inner and sibling forms is refused with HK108_CHAIN.",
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
            "The Linux target is an ordinary process, so the small Kernel/Ring3 counts do not apply there: up to 1000000 nodes, 64 element nesting levels, 65536 functions with non-recursive call chains up to 4096 deep, 65536 structs of up to 4096 slots nested 32 deep, 4096 switch cases, 65536 arrays and bytes buffers, and 1 MiB of <print> text. Real memory limits remain: top-level numeric arrays in <main> share 1 GiB of static storage (up to 134217728 elements each), stack arrays (in a function, a nested block or of structs) hold up to 65536 elements, every frame on the deepest non-recursive call path from <main> must fit 2 MiB together, and recursion keeps its own 4 MiB budget. Each overflow is a located HK301_BOUNDS compile error.",
            "On the Linux target only, <let name=\"s\" type=\"bytes\" length=\"N\"/> declares a fixed-length stack byte buffer (N a decimal literal 1..65536, at most 65536 buffers within the stack budget; zero-initialised, or initialised by text=\"...\" with the escapes \\n, \\t, \\\\ and \\\" only; encoded UTF-8 bytes must fit in N, tail bytes stay zero). s[i] reads one unsigned byte 0..255 as u64, <store name=\"s\" index=\"i\" value=\"v\"/> writes the low 8 bits of a u64 value or expression (v mod 256), and <print value=\"s\" length=\"n\"/> writes n raw bytes (n u32/u64 or literal, 0..N) plus a newline unless newline=\"false\". A literal value= stored into a bytes buffer must be 0..255: 256 or -1 is a compile error, while a runtime value keeps its low 8 bits. An index at or above N or a length above N writes HTMLK_ARRAY_BOUNDS to stderr and exits 66 (a literal out-of-range index or length is refused at compile time). An optional count=\"n\" on a text literal names a pre-declared u64 variable that receives the literal's encoded UTF-8 byte count (\"\" gives 0, \"합계: \" gives 8): <let name=\"n\" type=\"u64\" value=\"0\"/><let name=\"s\" type=\"bytes\" length=\"16\" text=\"hello\" count=\"n\"/> stores 5 in n. count= needs text= and type=\"bytes\", and its target must be a declared u64 variable other than the buffer. Kernel and Ring3 refuse bytes with HK211_TARGET.",
            "On the Linux target only, <print> accepts optional stream=\"stdout|stderr\" (default \"stdout\"): stream=\"stderr\" flushes buffered stdout first, then writes that print's text, number or bytes to stderr, so interleaved stdout/stderr bytes match between generated C and the direct x86-64 backend. Kernel and Ring3 refuse stream=\"stderr\" with HK211_TARGET. Every <print> appends a trailing LF by default (newline=\"true\"): numeric <print value=\"x\"/>, text <print>hello</print> and raw bytes <print value=\"s\" length=\"n\"/> alike. newline=\"false\" omits the LF on Linux and kernel (<print newline=\"false\">words: </print><print value=\"n\"/>); any other newline value is a compile error, and the Ring3 user target refuses newline=\"false\" with HK211_TARGET because its reports are line-oriented. <print> has no text= attribute: write <print>hello</print>. On Linux and kernel, UTF-8 text in a <print> body is emitted verbatim as UTF-8 bytes; the Ring3/browser target keeps its printable-ASCII restriction.",
            "On the Linux target only, <read into=\"buf\" count=\"n\" mode=\"line|word\" eof=\"done\"/> fills a declared bytes buffer from stdin: into= is the buffer, count= a declared u64 variable receiving the stored byte count, mode= is required ('line' strips the trailing LF or CRLF, 'word' skips ASCII whitespace and reads one word), and eof= is an optional declared bool variable set true on EOF before any content byte (count=0) or false after a line/word. Without eof= an immediate EOF writes HTMLK_INPUT_ERROR: EOF to stderr and exits 67; input exceeding the buffer capacity writes HTMLK_INPUT_ERROR: OUT_OF_RANGE and exits 67. Instead of mode=, <read into=\"buf\" count=\"n\" arg=\"k\"/> copies the raw bytes of argv[k] (a 1-based decimal literal 1..2147483647, matching <input arg=\"k\"/>) into the buffer and stores its byte count in count=; a missing argv[k] writes HTMLK_INPUT_ERROR: MISSING_ARG to stderr and exits 67, and argv[k] longer than the buffer capacity writes HTMLK_INPUT_ERROR: OUT_OF_RANGE and exits 67. arg= cannot be combined with mode= or eof=. Every outcome is identical in generated C and the direct x86-64 backend. Kernel and Ring3 refuse <read> with HK211_TARGET.",
            "Calls are written <call value=\"fn(a, b)\"/>; a function with returns=\"void\" produces no value and is only called this way, while a scalar-returning function's result may also be discarded by <call>. Struct-returning calls stay bound with <let>. A returns=\"void\" function may write a bare <return/> (no value=) to return early; <return value=\"...\"/> is refused there and a bare <return/> is refused in a value-returning function.",
            "On the Linux and Ring3 user targets, a final top-level <halt code=\"N\"/> (decimal integer literal 0..255) sets the process exit status: Linux flushes buffered stdout first and exits 1 if that write fails, otherwise N; Ring3 reports N to the kernel. The kernel target refuses code= with HK211_TARGET.",
            "Linux functions accept up to 6 parameters (System V registers rdi, rsi, rdx, rcx, r8, r9); kernel and Ring3 keep the 4-parameter limit.",
            "Array and bytes indexes accept u32/u64/i32/i64 and integer literals: a constant out-of-range index is a compile-time error, while a signed runtime value that is negative or at or above the length exits 66 with HTMLK_ARRAY_BOUNDS on both generated C and the direct x86-64 backend.",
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
    read_order = ("into", "count", "arg", "mode", "eof")
    read_names = ([name for name in read_order if name in read_caps["attributes"]]
                  + [name for name in read_caps["attributes"] if name not in read_order])
    read_signature = " ".join(f'{name}="..."' for name in read_names)
    required_read = ", ".join(read_caps["required_attributes"])
    input_types = "|".join(input_caps["types"])
    bounded = "/".join(caps["linux_unbounded"]["bounded_targets"])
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
            "A branch chain writes <elseif test=\"...\"> (alias <elif>) either inside its <if> as the final clauses before </if> (matching <else>, preferred) or as siblings after </if>; at most one final <else>, and mixing the two forms is HK108_CHAIN.",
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
             "<return/> is refused in a value-returning function). On Linux and Ring3 "
             "user, a final <halt code=\"N\"/> (decimal literal 0..255) sets the exit "
             "code; Linux flushes stdout first and exits 1 if that write fails. Kernel "
             "refuses code= with HK211_TARGET."),
            (f"Linux only: <let name=\"s\" type=\"{bytes_caps['type']}\" length=\"N\" "
             f"text=\"...\" count=\"n\"/> declares a byte buffer (attributes: "
             f"{', '.join(bytes_caps['let_attributes'])}; length 1..{bytes_caps['max_length']}, "
             f"{bytes_caps['max_declarations']} buffers). text=\"...\" takes the escapes "
             f"{_escape_grammar(bytes_caps['text_escapes'])}; count=\"n\" stores its encoded "
             f"UTF-8 byte length in a declared {bytes_caps['count_variable_type']}. Read s[i] "
             "(0..255) and write <store name=\"s\" index=\"i\" value=\"v\"/>."),
            (f"Linux only: <read {read_signature}/> fills a bytes buffer from stdin "
             f"(required: {required_read}; mode is {'|'.join(read_caps['modes'])}; "
             "count= receives the byte count; optional eof= names a bool set true on EOF; "
             "arg=\"k\" copies argv[k] instead and cannot be combined with mode=/eof=)."),
            (f"Linux only: <input name=\"n\" type=\"{input_types}\" arg=\"k\"/> reads one "
             "integer token from stdin, or argv[k] with arg= (attributes: "
             f"{', '.join(input_caps['attributes'])})."),
            ("Linux lifts the loop, step and static-output caps: <while test=\"...\"> needs no "
             f"max=, loops accept up to {limits['linux_loop_max']} iterations and <print> "
             f"inside them compiles; {bounded} keep {limits['loop_max']} iterations, "
             f"{limits['estimated_steps']} steps and {limits['estimated_output_bytes']} "
             "output bytes."),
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
                             '<read into="buf" count="n" mode="line"/> reads stdin into bytes '
                             'or <read into="buf" count="n" arg="1"/> copies argv[1], <print> '
                             'prints text or bytes with a trailing newline by default, <print '
                             'stream="stderr">... uses stderr, and <halt code="N"/> sets the exit code'),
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
         f"<repeat> times); Linux accepts up to {limits['linux_loop_iterations']} and "
         "<while> without max"),
        (f"  bytes {limits['bytes_length']} length, {limits['bytes_declarations']} "
         "buffers (<let type=\"bytes\" length=\"N\" text=\"...\" count=\"n\"/>, Linux only)"),
        (f"  program {limits['estimated_steps']} estimated steps, "
         f"{limits['output_bytes']} output bytes (steps and output capped on "
         f"Kernel/Ring3 only, lifted on Linux), {limits['ast_nodes']} nodes, "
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
