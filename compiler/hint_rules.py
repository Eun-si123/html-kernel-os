"""Context-aware diagnostic hints: the stable code and repair advice per message.

Extracted unchanged from compiler/diagnostics.py so every published module of
the browser compiler bundle stays inside the 128 KiB MAX_COMPILER_FILE bound.
The wording, ordering and fallbacks are identical; diagnostics.py re-exports
these names and keeps the public check/describe surface.
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import get_close_matches
from html.parser import HTMLParser
import ast
import re

from . import modules
from .language import (
    ALLOWED, CHILDREN, SCALAR_TYPES, TAG_ALIASES, UINT64_MAX,
    ARRAY_INDEX_TYPE_ERROR, CALL_STATEMENT_ERROR,
    STRUCT_CALL_STATEMENT_ERROR, VOID_RETURN_ERROR,
    MAX_ARRAY_DECLS, MAX_ARRAY_LENGTH, MAX_BYTES_DECLS, MAX_BYTES_LENGTH,
    MAX_FUNCTIONS, MAX_FUNCTION_ARGS, MAX_LINUX_ARRAY_DECLS, MAX_LINUX_ARRAY_LENGTH,
    MAX_LINUX_CHAIN_STACK, MAX_LINUX_FUNCTIONS, MAX_LINUX_FUNCTION_ARGS,
    MAX_LINUX_LOCAL_ARRAY_LENGTH, MAX_LINUX_STATIC_BYTES,
    MAX_LINUX_STRUCTS, MAX_LINUX_STRUCT_DEPTH, MAX_LINUX_STRUCT_FIELDS,
    MAX_LINUX_SWITCH_CASES, MAX_STACK_BUDGET, MAX_STRUCTS, MAX_STRUCT_DEPTH,
    MAX_STRUCT_FIELDS, MAX_SWITCH_CASES,
)


#: Why only some targets keep the 64-iteration / 20000-step caps.
CAP_REASON = (" These caps apply only to --target kernel (ring 0: no preemption or "
              "fault isolation yet) and the browser /live/ guest (no user timer); "
              "Linux and Ring3 run loops under real runtime limits.")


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


def _array_limit_hint(over: str) -> str:
    """The array limit, the headroom, and the two shapes that stay inside it."""
    return (f'One <array> holds at most 64 elements and a program declares at most 16 '
            f'arrays{over}. For 65-128 flags keep two u64 words and read bit b as '
            '"(flags[b / 64] >> (b % 64)) & 1"; for longer data split it into two arrays '
            'read by two bounded <for> loops. Run `htmlk describe --brief` before the '
            'first attempt: it prints this limit and the four patterns that stay '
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


# Raw-source patterns kept for the compiler.diagnostics re-export; hint candidates
# are collected from parsed tag attributes by _SourceScan below.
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


def _line_without_comments(source: str, number: int) -> str:
    """The 1-based source line ``number`` with HTML comments removed.

    Scans from the top of the source with the same comment rules as
    ``html.parser.HTMLParser``: ``<!--`` outside a tag opens a comment that
    ends at the next ``-->`` or ``--!>``, newlines included, while ``<!--``
    inside a quoted attribute value stays attribute text. The abruptly closed
    empty comments ``<!-->`` and ``<!--->`` close right where they begin. A tag
    opened on an earlier line contributes nothing on the target line, so
    tag-like text inside a multi-line attribute value is not read as an
    element. This is a character walk rather than a tag-filter regex, so a
    comment opened on an earlier line is still skipped on the target line (and
    no regex has to match a multi-line comment).
    """
    if number < 1:
        return ""
    out: list[str] = []
    index, size = 0, len(source)
    line = 1
    in_tag = in_comment = False
    tag_line = 0
    quote = ""
    while index < size:
        char = source[index]
        if in_comment:
            if source.startswith("--!>", index):
                index += 4
                in_comment = False
                continue
            if source.startswith("-->", index):
                index += 3
                in_comment = False
                continue
            index += 1
            if char == "\n":
                line += 1
                if line > number:
                    break
            continue
        if in_tag:
            if quote:
                if char == quote:
                    quote = ""
            elif char in "\"'":
                quote = char
            elif char == ">":
                in_tag = False
            if line == number and char != "\n" and tag_line == number:
                out.append(char)
            index += 1
            if char == "\n":
                line += 1
                if line > number:
                    break
            continue
        if source.startswith("<!--", index):
            # HTMLParser also ends an empty comment at the opening dashes:
            # the -- of <!-- is the -- of the closing --> (<!--> and <!--->).
            if source.startswith("<!-->", index):
                index += 5
                continue
            if source.startswith("<!--->", index):
                index += 6
                continue
            in_comment = True
            index += 4
            continue
        if char == "<" and index + 1 < size and (
                source[index + 1].isalpha() or source[index + 1] in "/!?"):
            in_tag = True
            tag_line = line
        if line == number and char != "\n":
            out.append(char)
        index += 1
        if char == "\n":
            line += 1
            if line > number:
                break
    return "".join(out).rstrip("\r")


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
        # HTMLParser lowercases tag names, so match the raw source the same way.
        # Drop HTML comments first so `<!-- <set> --> <case ...>` and the tail
        # of a comment opened on an earlier line name the real element, not a
        # tag spelled inside the comment.
        if not self.source or not self.line or self.line < 1:
            return None
        line = _line_without_comments(self.source, self.line)
        match = re.search(r"<([a-z][a-z0-9_-]*)", line, re.IGNORECASE)
        return match.group(1).lower() if match else None


def _at_case_tag(ctx: _SourceContext) -> bool:
    """True when the positioned diagnostic sits on a <case> element.

    A <switch> is lowered into <if> nodes positioned at their <case> line and
    column, so a type error on the lowered comparison points at that <case>.
    """
    line = ctx.line_text()
    if not line:
        return False
    if ctx.column is not None and 1 <= ctx.column <= len(line):
        return line[ctx.column - 1:].lower().startswith("<case")
    return ctx.line_tag() == "case"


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
    scan = _scan_source(source)
    return sorted(scan.declared_names) if scan is not None else []


def _function_names(source: str | None) -> list[str]:
    """Function names declared in the source, for undefined-call typo matches."""
    scan = _scan_source(source)
    return sorted(scan.function_names) if scan is not None else []


def _canonical_tag(tag: str) -> str:
    """Resolve a documented spelling alias (<elif>, <main>, <program>)."""
    return TAG_ALIASES.get(tag, tag)


def _unknown_attr_suggestion(tag: str, message: str) -> str:
    """'Did you mean ...? ' for a misspelled attribute, or empty when far."""
    listed = UNKNOWN_ATTR.search(message)
    if not listed:
        return ""
    allowed = sorted(ALLOWED.get(_canonical_tag(tag), set()))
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


#: Elements whose children open a nested variable scope: a declaration inside
#: one of them is not visible after its closing tag.
_SCOPE_TAGS = frozenset({
    "if", "elseif", "elif", "else", "repeat", "for", "while", "switch",
    "case", "default", "function", "main", "onboot",
})
_BRANCH_TAGS = frozenset({"if", "elseif", "elif", "else"})
_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


class _SourceScan(HTMLParser):
    """Limited source scan: the element at a position, arrays, and block scope.

    The HTML parser skips comments, accepts single- or double-quoted attribute
    values and spacing around '=', and reports each tag's line/offset. The scan
    keeps only what one hint needs: the element at ``target`` and the declarations
    before it (a large source is not duplicated in memory).
    Each source block gets a scope id; an inner <elseif>/<else> clause is a
    sibling branch of the <if> body that encloses it, not a block nested in it.
    """

    def __init__(self, target: tuple[int, int] | None = None) -> None:
        super().__init__(convert_charrefs=True)
        self.target = target
        self.element: tuple[str, dict[str, str | None]] | None = None
        # (array name, block path open at the declaration)
        self.arrays: list[tuple[str, tuple[int, ...]]] = []
        # Variable/parameter and function names declared in parsed tags.
        self.declared_names: set[str] = set()
        self.function_names: set[str] = set()
        self.active_at_target: tuple[int, ...] = ()
        self._snapshot_done = target is None
        # Open scope elements: (tag, block id, parent block path).
        self._frames: list[tuple[str, int, tuple[int, ...]]] = []
        self._block = 0

    def _active_path(self) -> tuple[int, ...]:
        if not self._frames:
            return ()
        _tag, block, parent = self._frames[-1]
        return parent + (block,)

    def _before_target(self, position: tuple[int, int]) -> bool:
        """True while the tag is before the target, else record the target path."""
        if self.target is None:
            return True
        if position < self.target:
            return True
        if not self._snapshot_done:
            self.active_at_target = self._active_path()
            self._snapshot_done = True
        return False

    def _start(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        position = self.getpos()
        if not self._before_target(position):
            if position == self.target:
                self.element = (tag, dict(attrs))
            return
        values = dict(attrs)
        if tag in _SCOPE_TAGS:
            parent = self._active_path()
            if (tag in {"elseif", "elif", "else"} and self._frames
                    and self._frames[-1][0] in _BRANCH_TAGS):
                # Inner branch clause: sibling of the enclosing if body.
                parent = self._frames[-1][2]
            self._block += 1
            self._frames.append((tag, self._block, parent))
        if tag == "array":
            name = values.get("name") or ""
            if _NAME.fullmatch(name):
                self.arrays.append((name, self._active_path()))
        if tag in {"let", "array", "input", "for"}:
            name = values.get("name") or ""
            if _NAME.fullmatch(name):
                self.declared_names.add(name)
        if tag == "function":
            name = values.get("name") or ""
            if _NAME.fullmatch(name):
                self.function_names.add(name)
            for param in (values.get("params") or "").split(","):
                param = param.split(":", 1)[0].strip()
                if _NAME.fullmatch(param):
                    self.declared_names.add(param)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs)
        self._end(tag)

    def _end(self, tag: str) -> None:
        tag = tag.lower()
        if not self._before_target(self.getpos()):
            return
        if tag in _SCOPE_TAGS and self._frames and self._frames[-1][0] == tag:
            self._frames.pop()

    def handle_endtag(self, tag: str) -> None:
        self._end(tag)


def _scan_source(source: str | None,
                 target: tuple[int, int] | None = None) -> _SourceScan | None:
    """Scan only up to target: its element, prior arrays and block scope."""
    if not source:
        return None
    scan = _SourceScan(target)
    scan.feed(source)
    scan.close()
    return scan


def _diagnostic_position(ctx: _SourceContext) -> tuple[int, int] | None:
    """The diagnostic's source position as (line, 0-based offset)."""
    if not ctx.line:
        return None
    return (ctx.line, max((ctx.column or 1) - 1, 0))


def _indexed_field(target: str) -> str | None:
    """The field path of a <set> target after its index: p[0].inner.x -> inner.x."""
    depth = 0
    for index, char in enumerate(target):
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif char == "." and depth == 0:
            return target[index + 1:]
    return None


def _visible_array_names(scan: _SourceScan | None,
                         exclude: str = "") -> list[str]:
    """<array> names declared before the diagnostic and still in scope."""
    if scan is None:
        return []
    if scan.target is None:
        return sorted({name for name, _path in scan.arrays} - {exclude})
    active = scan.active_at_target
    names = {name for name, path in scan.arrays
             if active[:len(path)] == path}
    return sorted(names - {exclude})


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
            'count="n" mode="line|word|bytes" eof="done"/> or <read into="buf" '
            'count="n" arg="1"/>. The kernel and Ring3 targets have no stdin or '
            'argv channel and refuse <read> by name.')
    if "<read> mode must be" in message:
        return "HK202_TYPE", (
            'mode= chooses how many bytes one <read> takes: mode="line" reads one '
            'line (strips the trailing LF or CRLF, optional truncated= bool flag '
            'cuts an over-capacity line), mode="word" skips ASCII whitespace and '
            'reads one word, and mode="bytes" reads up to want= raw bytes with LF '
            'and CR kept. Any other spelling is refused at compile time; write '
            'mode="line", mode="word" or mode="bytes", or arg="k" to copy argv[k].')
    if "<read> want= is only valid with mode=\"bytes\"" in message:
        return "HK102_ATTRS", (
            'want= limits how many raw bytes mode="bytes" reads: write <read '
            'into="buf" count="n" mode="bytes" want="limit"/> with a declared u64 '
            'variable, or omit want= to read up to the buffer capacity.')
    if "<read> truncated= is only valid with mode=\"line\"" in message:
        return "HK102_ATTRS", (
            'truncated= flags an over-capacity line on mode="line": write <read '
            'into="buf" count="n" mode="line" truncated="cut"/> with a declared '
            'bool variable; the rest of the line is discarded instead of exit 67.')
    if "<read> want= and count= cannot name the same variable" in message:
        return "HK102_ATTRS", (
            'want= and count= need two different declared u64 variables: one holds '
            'the requested length and the other receives the stored byte count. '
            'Write <let name="want" type="u64" value="8"/> and <let name="n" '
            'type="u64" value="0"/> before <read into="buf" count="n" '
            'mode="bytes" want="want"/>.')
    if "<read> eof= and truncated= cannot name the same variable" in message:
        return "HK102_ATTRS", (
            'eof= and truncated= need two different declared bool variables: eof= '
            'reports end of input and truncated= reports a cut line. Declare both '
            '<let type="bool" value="false"/> before <read into="buf" count="n" '
            'mode="line" eof="done" truncated="cut"/>.')
    if "<read> want= names" in message:
        return "HK202_TYPE", (
            'want= names a u64 variable declared earlier in the same or an enclosing '
            'scope, which holds the maximum number of raw bytes to read: <let '
            'name="want" type="u64" value="8"/> before <read into="buf" count="n" '
            'mode="bytes" want="want"/>.')
    if "<read> want= must name a declared u64" in message:
        return "HK202_TYPE", (
            'want= must name a declared u64 variable (u32, i64, bool or bytes are '
            'refused): <let name="want" type="u64" value="8"/> then <read '
            'into="buf" count="n" mode="bytes" want="want"/>.')
    if "<read> truncated= names" in message:
        return "HK202_TYPE", (
            'truncated= names a bool variable declared earlier in the same or an '
            'enclosing scope, set true when an over-capacity line was cut: <let '
            'name="cut" type="bool" value="false"/> before <read into="buf" '
            'count="n" mode="line" truncated="cut"/>.')
    if "<read> truncated= must name a declared bool" in message:
        return "HK202_TYPE", (
            'truncated= must name a declared bool variable (u64 and other types '
            'are refused): <let name="cut" type="bool" value="false"/> then '
            '<read into="buf" count="n" mode="line" truncated="cut"/>.')
    if "<read> arg must be" in message:
        return "HK102_ATTRS", (
            'arg= is a literal command-line argument position starting at 1: '
            'arg="1" copies argv[1] into the bytes buffer. Write positive decimal '
            'digits only (no 0, sign, name or expression); omit arg= to read from '
            'stdin with mode="line", mode="word" or mode="bytes".')
    if "<read> arg= reads argv[k] directly and cannot be combined" in message:
        return "HK102_ATTRS", (
            'arg= copies one argv[k] directly into the buffer and takes no mode=, '
            'eof=, want= or truncated=: write <read into="buf" count="n" arg="1"/> '
            'alone, or read stdin with <read into="buf" count="n" '
            'mode="line|word|bytes" eof="done"/> without arg=.')
    if "<read> needs mode=" in message:
        return "HK102_ATTRS", (
            'Write mode="line", mode="word" or mode="bytes" to read stdin into '
            'the bytes buffer, or arg="1" to copy argv[1]: <read into="buf" '
            'count="n" mode="line"/> or <read into="buf" count="n" arg="1"/>. '
            'into= and count= are always required.')
    if "<read>" in message and "must be the plain name of a declared variable" in message:
        return "HK202_TYPE", (
            'into=, count=, eof=, want= and truncated= take bare declared variable '
            'names (no brackets, expressions or quotes): <read into="buf" '
            'count="n" mode="line" eof="done"/>. Declare the bytes buffer, a u64 '
            'count and any bool eof or truncated flag before the element.')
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
        suggestion = _unknown_attr_suggestion("read", message)
        unknown = UNKNOWN_ATTR.search(message)
        words = re.findall(r"'([^']*)'", unknown.group(1)) if unknown else []
        cap = ""
        if any(w in ("limit", "max_bytes", "max", "size", "length", "len", "n")
               for w in words):
            cap = ('To cap the raw bytes mode="bytes" reads, use want="w" with a '
                   'declared u64 variable: <read into="buf" count="n" mode="bytes" '
                   'want="w"/>. ')
        elif any(w in ("truncate", "truncated_flag", "cut") for w in words):
            cap = ('To flag a cut line use truncated="cut" with a declared bool '
                   'variable on mode="line": <read into="buf" count="n" mode="line" '
                   'truncated="cut"/>. ')
        return "HK102_ATTRS", (
            f"{suggestion}{cap}"
            '<read> takes into= (a declared bytes buffer), count= (a declared u64 '
            'variable), plus either mode="line|word|bytes" (line adds optional '
            'truncated= bool, bytes adds optional want= u64; both accept optional '
            'eof= bool) or arg="k" (copy argv[k]): <read into="buf" count="n" '
            'mode="line" eof="done"/>, <read into="buf" count="n" mode="bytes" '
            'want="w"/> or <read into="buf" count="n" arg="1"/>. into= and '
            'count= are always required, and arg= cannot be combined with mode=, '
            'eof=, want= or truncated=.')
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
            '<let name="n" type="u64" value="0"/> first, then read one line, word or '
            'raw bytes with <read into="buf" count="n" mode="line|word|bytes"/> '
            'or copy argv[k] with arg="k".')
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
    if "<print offset=...> needs length=" in message:
        return "HK102_ATTRS", (
            'offset= is the start byte of a bytes slice and only pairs with length=: '
            'write <print value="s" offset="k" length="n"/> to print the n bytes '
            'starting at byte k of the buffer s. A text print takes no offset=, and '
            'offset= without length= is refused.')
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
    # #557 F3: a declared scalar/struct indexed or <store>-ed like an array.
    not_array = re.search(r"variable '([^']*)' is not an array; (.*)", message)
    if not_array:
        name, rest = not_array.groups()
        if rest.startswith("<store>"):
            return "HK202_TYPE", (
                f"'{name}' is not an <array>: it is one declared variable or struct, so "
                f'<store> cannot write it. Assign a variable with <set name="{name}" '
                'value="..."/>; <store name="a" index="i" value="..."/> writes one '
                'element of a declared <array> or one byte of a bytes buffer.')
        # #562 follow-up: <set name="x[0]"> names an indexed target; the index
        # is only valid on an <array>, so give the write repair, not a read one.
        # The hint is for the LHS only when the failing name is its base, so a
        # value="x[0].f" read error on a valid indexed target keeps the read hint.
        scan = _scan_source(ctx.source, _diagnostic_position(ctx))
        element = scan.element if scan is not None and ctx.line else None
        if element is not None and element[0] == "set":
            target = (element[1].get("name") or "").strip()
            base = target.split("[", 1)[0].strip() if "[" in target else ""
            if base == name:
                field = _indexed_field(target)
                if field:
                    return "HK202_TYPE", (
                        f"'{name}' is not an <array>: it is one declared variable or "
                        f"struct, so <set> cannot assign the indexed target {target}. "
                        f'Drop the index: for a struct field write <set name="{name}.'
                        f'{field}" value="..."/>; to index it, replace the declaration '
                        'with an <array .../> (or declare an array under a new name) '
                        'and write one element with <store name="..." index="i" '
                        'value="..."/>.')
                return "HK202_TYPE", (
                    f"'{name}' is not an <array>: it is one declared variable or struct, "
                    f"so <set> cannot assign {name}[i]. Assign the variable itself with "
                    f'<set name="{name}" value="..."/>; to index it, replace its '
                    f'declaration with <array name="{name}" values="1,2,3"/> (or '
                    f'type="u64" length="4") and write one element with <store '
                    f'name="{name}" index="i" value="..."/>; a new array under '
                    'another name works too.')
        return "HK202_TYPE", (
            f"'{name}' is not an <array>: it is one declared variable or struct, so "
            f"{name}[i] cannot be read. Read {name} itself, or declare storage with "
            f'<array name="{name}" values="1,2,3"/> (or type="u64" length="4") and '
            f"read {name}[i].")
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
    if "bytes print offset must be u32/u64 or a non-negative integer literal" in message:
        return "HK202_TYPE", (
            'The offset= of <print value="s" offset="k" length="n"/> is the start '
            'byte of the slice: pass a u32/u64 value or a non-negative integer '
            'literal from 0 to the buffer capacity; negative numbers, booleans and '
            'signed values are refused.')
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
    if "bytes print offset" in message and "out of bounds for length" in message:
        return "HK301_BOUNDS", (
            'A bytes print slice must stay inside the buffer: for a buffer of '
            'capacity N, <print value="s" offset="k" length="n"/> needs '
            'k + n <= N. The same out-of-range offset or length exits 66 with '
            'HTMLK_ARRAY_BOUNDS at run time when it is not a literal.')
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
        if "a <switch> supports at most" in message:
            return "HK110_SWITCH", (
                f"One <switch> takes at most {MAX_SWITCH_CASES} <case> elements on "
                f"kernel/Ring3 and {MAX_LINUX_SWITCH_CASES} on Linux, because each "
                f"<case> lowers to one nested <if>. Split the dispatch across "
                f"<function>s (each <switch> counts its own cases), or merge "
                f"cases whose bodies are the same.")
        # CASE_VALUE_ERROR quotes the attribute with repr(); decode that quoted
        # literal instead of matching escape spellings so any surrounding
        # whitespace (\xa0, \u2003, \x1c, tab, newline) is recognised while
        # literal backslash text such as \\ttrue is not.
        literal = r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\""
        quoted = re.search(r"<case> value (" + literal + ")", message)
        case_value = None
        if quoted:
            try:
                case_value = ast.literal_eval(quoted.group(1))
            except (ValueError, SyntaxError):
                case_value = None
        if isinstance(case_value, str) and case_value.strip() in ("true", "false"):
            return "HK110_SWITCH", (
                '<case> accepts only an integer literal (decimal or 0x hexadecimal); '
                'true and false are bool literals, not case values. Branch on a flag '
                'with <if test="flag">...<else>...</else></if>, which covers the true '
                'and false outcomes directly.')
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
    # #557 F5: an empty or gapped <array values="..."> literal list.
    if message.startswith("array values is empty"):
        return "HK301_BOUNDS", (
            'A <array values="..."/> needs at least one element: write '
            '<array name="a" values="1,2,3"/> with decimal integer literals separated '
            'by commas. For an all-zero array omit values= and give '
            '<array name="a" type="u64" length="3"/>.')
    if message.startswith("array values has an empty item"):
        return "HK301_BOUNDS", (
            'Remove the extra comma or blank gap: values= is a comma-separated list of '
            'decimal integer literals with no leading, trailing or doubled commas — '
            'write values="1,2,3", not values="1,,2" or values="1,2,".')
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
            'A comparison is a condition, not a number: use it in test=..., with '
            'and/or/not, or as one bool value. To keep the result as a '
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
    if message.startswith("comparison operands must be integers, not boolean"):
        if _at_case_tag(ctx):
            return "HK202_TYPE", (
                '<switch> matches its subject against integer <case value="N"> '
                'literals, and a bool is not an integer, so no case can match a '
                'flag. A bool has exactly two outcomes: write <if test="flag">...'
                '<else>...</else></if> — the <else> branch is the false case, so '
                'both values are covered.')
        return "HK202_TYPE", (
            'A bool is compared only with another bool (== or !=): a flag never '
            'equals a number. Use <if test="flag">...<else>...</else></if> for '
            'the two outcomes, or compare the numbers the flag came from inside '
            'test=... (for example test="n != 0").')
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
    if (" is not allowed under <print>" in message and message.startswith("<")
            and message.count("<") > 2):
        return "HK100_COMPILE", (
            "Raw '<' followed by a letter inside <print> starts a tag. Write &lt; "
            "instead (<print>a &lt;b</print>) or put a space after '<' "
            "(<print>a < b</print>).")
    tag = BAD_TAG.search(message)
    if tag:
        name = tag.group(1)
        parent = message.rsplit(" under ", 1)[-1].strip().strip("<>")
        unquoted = None
        if parent in CHILDREN and ctx.source:
            lines = ctx.source.splitlines()
            segment = ""
            for number in (ctx.line, ctx.line - 1 if ctx.line else None):
                if number and 1 <= number <= len(lines):
                    opening = re.search(
                        rf"<{re.escape(parent)}\b[^>]*>", lines[number - 1])
                    if opening:
                        segment += opening.group(0)
            if segment:
                # Blank quoted values first so an expression such as a == b
                # inside value="..." is never mistaken for an unquoted attribute.
                bare = re.sub(r'"[^"]*"', '""', segment)
                unquoted = re.search(
                    r"(?<![\w-])[A-Za-z_][\w-]*=\s*[^\"'\s/>]", bare)
        if unquoted:
            return "HK101_TAG", (
                f"An attribute value on this line is unquoted "
                f"(`{unquoted.group(0).strip()}`): HTMLK needs double quotes "
                'around every value, as in <let name="n" value="3"/>. Without '
                'them a value runs to the next > and the following tag is read '
                f'inside <{parent}>.')
        if name in CHILDREN:
            if name == "halt" and parent in (
                    "if", "else", "elseif", "elif", "while", "repeat", "for",
                    "switch", "function"):
                if ctx.target == "kernel":
                    return "HK101_TAG", (
                        'The kernel target has no early <halt>: keep one <halt/> at '
                        'the end of <onboot>. Early exit inside blocks is Linux only '
                        '(--target linux).')
                return "HK101_TAG", (
                    'On the Ring3 user and browser targets <halt> is allowed only '
                    'once at the end of <main>, after the last top-level <print>: '
                    '<print .../> then <halt/> (or <halt code="N"/>). For early exit '
                    'inside blocks or functions build with --target linux.')
            if name == "return" and parent in ("main", "onboot"):
                return "HK101_TAG", (
                    '<return> belongs only inside <function>. In <main>/<onboot> end '
                    'with <halt/>; on Linux <halt/> also exits early inside blocks.')
            if name == "function" and parent in ("main", "onboot"):
                return "HK101_TAG", (
                    f'Declare <function> at the document root beside (not inside) '
                    f'<{parent}>: move it before or after the whole '
                    f'<{parent}>...</{parent}> block.')
            return "HK101_TAG", (
                f'<{name}> cannot sit inside <{parent}>: move it under a parent tag '
                f'allowed for <{name}> (htmlk describe lists parents), or add '
                f'</{parent}> before <{name}> — or write <{parent} .../> with ' "/'>' if "
                f'<{parent}> was meant to be empty.')
        close = get_close_matches(name, sorted(CHILDREN), n=1, cutoff=0.65)
        hint = (f"Did you mean <{close[0]}>?" if close else
                "Use only documented HTML Kernel tags and valid parent elements.")
        return "HK101_TAG", hint
    attrs = MISSING_VALUE.search(message)
    if attrs:
        tag_name = _canonical_tag(attrs.group(1))
        allowed = ", ".join(sorted(ALLOWED.get(tag_name, set())))
        if tag_name == "elseif":
            return "HK102_ATTRS", (
                'Write <elseif test="..."> (alias <elif>): one quoted test= '
                'condition is required, and <else> is the only branch tag with no '
                'attributes.')
        return "HK102_ATTRS", (f"Allowed attributes: {allowed or '(none)'}. "
                              'Write every attribute as name="value"; a bare name has no value.')
    attrs = BAD_ATTRS.search(message)
    if attrs:
        tag = attrs.group(1)
        tag_name = _canonical_tag(tag)
        if tag == "else" and "unknown=['if'" in message:
            return "HK102_ATTRS", (
                'HTMLK has no <else if>: continue the chain with <elseif test="..."> '
                '(alias <elif>), inside the <if> before </if> or after </if> at the '
                'same level. <else> takes no attributes and closes the chain.')
        if tag_name == "elseif" and "missing=['test']" in message:
            suggestion = _unknown_attr_suggestion(tag_name, message)
            return "HK102_ATTRS", (
                f'{suggestion}Each <elseif test="..."> (alias <elif>) needs one '
                'quoted test= condition, for example <elseif test="x == 2">. '
                'Allowed attributes: test.')
        if tag_name == "for" and ("'(" in message or ";'" in message
                                   or "missing=['from', 'name', 'to']" in message):
            return "HK102_ATTRS", (
                'Write <for name="i" from="0" to="9"> with inclusive unsigned '
                'decimal literal bounds: name= is the loop variable and from=/to= '
                'are literals, for example <for name="i" from="0" to="2"> runs '
                'i = 0, 1, 2. C-style "for (i = 0; ...)" headers are not HTMLK.')
        if (tag == "while" and "missing=['max']" in message
                and "unknown=[]" in message):
            return "HK102_ATTRS", (
                'The kernel target and the browser /live/ guest need max="N" on <while> '
                '(1..64 iterations): <while test="x &lt; 3" max="64">. On Linux and '
                'Ring3 max= is optional, so the same loop compiles there without it.')
        allowed = ", ".join(sorted(ALLOWED.get(tag_name, set())))
        suggestion = _unknown_attr_suggestion(tag, message)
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
    if "halt code must be a decimal integer" in message:
        if ctx.target == "kernel":
            return "HK211_TARGET", (
                'The kernel target has no exit status and refuses <halt code=...>: '
                'write bare <halt/> at the end of <onboot>.')
        if ctx.target == "user":
            return "HK100_COMPILE", (
                'The Ring3 user target takes only a literal <halt code="7"/> '
                '(0..255) as its final top-level statement, with no variable or '
                'expression. For a u64 expression such as <halt code="errors"/> '
                'build with --target linux (exits with the low 8 bits).')
        return "HK100_COMPILE", (
            'Write <halt code="7"/> with an ASCII decimal literal 0..255. On Linux '
            'you can also pass a u64 expression such as <halt code="errors"/>; its '
            'low 8 bits (v mod 256) become the exit status (cast a u32 with u64(x)).')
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
    if message == "integer literal outside u64 range":
        return "HK202_TYPE", (
            f'A literal fits the declared type when it is 0..{UINT64_MAX} for u64 '
            '(2^64 - 1); i64 tops out at 9223372036854775807. Write a value at or '
            'below that maximum — an explicit u64(...)/i64(...) conversion cannot '
            'widen an out-of-range literal; for a negative number declare i64/i32.')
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
        if name == "Constant":
            return "HK100_COMPILE", (
                'Only integer literals and lowercase true/false are values: write '
                '<let name="done" type="bool" value="false"/> (not False/True), '
                'put text inside <print>...</print>, and note HTMLK has no float or '
                'None literal.')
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
    undefined_array = re.match(r"undefined array '([^']*)'", message)
    if undefined_array:
        name = undefined_array.group(1)
        scan = _scan_source(ctx.source, _diagnostic_position(ctx))
        declared = _visible_array_names(scan, exclude=name)
        close = get_close_matches(name, declared, n=1, cutoff=0.6)
        if close:
            return "HK100_COMPILE", (
                f"Did you mean '{close[0]}'? Replace '{name}' with the declared array "
                f"'{close[0]}' (for example {close[0]}[0]) — declaring "
                f"'{close[0]}' again is an error.")
        return "HK100_COMPILE", (
            f'Declare it before use with <array name="{name}" values="1,2,3"/> '
            f'(or <array name="{name}" type="u64" length="4"/>), in the same or '
            'an enclosing block.')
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
