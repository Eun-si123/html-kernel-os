"""Static file modules resolved into one canonical document (M2-UX19).

An ``<import>`` is **a resolution step before parsing**, not a new statement in
the language grammar.  The loader locates import declarations, reads the
module files they name, and splices each module's function fragment into the
importing document at the exact place its declaration stood.  The canonical
front end then parses that *one* composed text exactly once, so there is one
deterministic AST, one set of limits and one generated artifact - the same
artifact the identical single-file program produces.

Every position the loader reports is translated back to the file the text came
from, so a diagnostic inside ``lib/math.html`` names that file and its own line
and column, never the composed document's numbering.

Bounds and the safety contract:

* An import is a direct child of the ``<kernel>``/``<program>`` root, or a
  top-level declaration of a function module.  Anywhere else is rejected.
* ``path`` is a relative ``.html`` path.  Absolute and home paths, ``..``
  escapes above the program's own directory, symlinked files or directories,
  non-regular files and missing modules are compile errors with stable codes.
* Imports may nest (a module imports another module) up to a small depth and a
  fixed module count; circular imports are rejected with the actual chain.
* The program and every module it reads share one byte budget
  (``MAX_SOURCE_BYTES``): each module is sized before it is read, so a hostile
  graph fails with ``HK234_LIMIT`` as soon as the cumulative total would pass
  the limit instead of buffering each file up to 8 MiB first.  These module
  limits are the same for every target (kernel, Ring3 and Linux).
* Every module is expanded at most once, in deterministic document order, so a
  diamond import is not a duplicate definition.
* All exported functions share the language's one function namespace;
  duplicate names are rejected instead of silently shadowing.

Module files are the same function fragments ``htmlk bundle --library``
accepts, so they are not a second language: ``<function>`` elements and
``<import>`` declarations, nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser
import os
from pathlib import Path
import re

if __package__:
    from .language import CompileError, MAX_LINUX_SOURCE_BYTES as MAX_SOURCE_BYTES
else:  # executed with compiler/ on sys.path
    from language import CompileError, MAX_LINUX_SOURCE_BYTES as MAX_SOURCE_BYTES

IMPORT_ERROR = "HK230_IMPORT"
CYCLE_ERROR = "HK231_CYCLE"
PATH_ERROR = "HK232_PATH"
SYMBOL_ERROR = "HK233_SYMBOL"
LIMIT_ERROR = "HK234_LIMIT"

#: Resolution ceilings (raised 2026-12-31 with the Linux general-purpose
#: limits): one composed document is still parsed once, so the target's own
#: node and size limits bound what the imported modules may add.
MAX_MODULES = 256
MAX_MODULE_DEPTH = 32
MAX_PATH_BYTES = 1024
MODULE_SUFFIX = ".html"
#: A shipped standard-library module is named ``@stdlib/<name>.html``: one
#: flat file name (letters, digits, ``_`` or ``-``) inside the single
#: ``examples/stdlib`` directory beside this compiler.  The root is derived
#: from this file's own location, so resolution is deterministic and never
#: reads the working directory, an environment variable or the network.
STDLIB_PREFIX = "@stdlib/"
STDLIB_ROOT = Path(__file__).resolve().parent.parent / "examples" / "stdlib"
#: Shipped @stdlib module stems (examples/stdlib/<name>.html); a test pins this
#: tuple to the directory so the missing-module hint cannot drift.
STDLIB_MODULES = ("array", "bits", "bits64", "fmt", "math", "numeric", "text")
_STDLIB_NAME = re.compile(r"[A-Za-z0-9_-]+\.html\Z")
ROOT_TAGS = ("kernel", "program")
DECLARATIONS = ("function", "import")
# A UTF-8 BOM (U+FEFF, the bytes EF BB BF) is valid UTF-8 but not HTMLK source:
# it is invisible, so the parser would only report stray text at 1:1. Refuse it
# with an honest message and the repair that removes it instead of guessing.
UTF8_BOM = "\ufeff"
UTF8_BOM_BYTES = b"\xef\xbb\xbf"
BOM_MESSAGE = ("the source starts with a UTF-8 BOM (byte order mark); save it "
               "as UTF-8 without BOM")
BOM_HINT = ("Remove the UTF-8 BOM (the bytes EF BB BF at the start of the file): "
            "save the file as plain UTF-8 without BOM (VS Code: 'UTF-8', not "
            "'UTF-8 with BOM'; Notepad: 'UTF-8'), then run the command again.")

_LOCATION = re.compile(r"^line (?P<line>[0-9]+), column (?P<column>[0-9]+): "
                       r"(?P<message>.*)$", re.S)
_DRIVE = re.compile(r"^[A-Za-z]:")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# The loaded bytes of every file this process resolved, by display path, so a
# diagnostic can quote the exact line that was compiled (never a re-read).
_SOURCES: dict[str, str] = {}


class ModuleError(CompileError):
    """A module diagnostic that knows which file and which bytes it is about."""

    def __init__(self, message: str, *, file: str | None = None,
                 code: str | None = None, hint: str | None = None,
                 source_text: str | None = None,
                 line: int | None = None, column: int | None = None) -> None:
        super().__init__(message)
        self.file = file
        self.code = code
        self.hint = hint
        self.source_text = source_text
        self.line = line
        self.column = column


@dataclass(frozen=True)
class ImportDecl:
    path: str | None
    start: int          # absolute offset of '<'
    end: int            # absolute offset just past the element
    line: int           # 1-based line of '<'
    column: int         # 1-based column of '<'
    self_closing: bool
    attributes: tuple[str, ...]
    depth: int          # open elements enclosing this declaration
    parent: str | None  # enclosing element name, None at a fragment's top level


@dataclass(frozen=True)
class Scan:
    imports: tuple[ImportDecl, ...]
    roots: tuple[str, ...]                        # top-level element names
    functions: tuple[tuple[str | None, int, int], ...]  # (name, line, column)
    others: tuple[str, ...]                       # other top-level elements

    @property
    def fragment(self) -> bool:
        """A function-module file: no root element, only declarations."""
        return not self.roots and bool(self.functions or self.imports)


@dataclass(frozen=True)
class Origin:
    """Where one composed line came from.

    ``delta`` is added to a composed column to get the original column, because
    a line holding an import is split into the text before and after it.
    """

    file: str
    line: int
    delta: int = 0


@dataclass(frozen=True)
class FileEntry:
    file: str            # display path (relative to the working directory when possible)
    absolute: str
    sha256: str
    bytes: int
    role: str            # "program" or "module"


@dataclass(frozen=True)
class Document:
    """One resolved document: the composed text, its line map and provenance."""

    text: str
    origins: tuple[Origin | None, ...]
    files: tuple[FileEntry, ...]
    modules: tuple[str, ...]
    fragment: bool
    imported_by: dict[str, tuple[str, int, int]] = field(default_factory=dict)

    @property
    def app(self) -> str:
        return self.files[0].file if self.files else ""

    @property
    def resolved(self) -> bool:
        return bool(self.modules)

    @property
    def digest(self) -> str:
        return sha256(self.text.encode("utf-8")).hexdigest()

    def anchor(self, file: str) -> tuple[int, int] | None:
        """Where in this program's own file an imported file was first reached.

        An editor can only place a marker in the document it shows, so a module
        error is anchored at the import that pulled the module in, walking up
        through any intermediate modules to the program file.
        """
        found = self.imported_by.get(file)
        seen: set[str] = set()
        while found is not None:
            importer, line, column = found
            if importer == self.app:
                return line, column
            if importer in seen:
                return None
            seen.add(importer)
            found = self.imported_by.get(importer)
        return None

    def manifest(self) -> list[dict]:
        """Public provenance record for a JSON result (no absolute paths)."""
        return [{"file": entry.file, "sha256": entry.sha256,
                 "bytes": entry.bytes, "role": entry.role}
                for entry in self.files if entry.role == "module"]

    def locate(self, line: int, column: int) -> tuple[str, int, int] | None:
        if not 1 <= line <= len(self.origins):
            return None
        origin = self.origins[line - 1]
        if origin is None:
            return None
        return origin.file, origin.line, column + origin.delta


@dataclass
class _Line:
    text: str
    origin: Origin | None


@dataclass
class _State:
    project_root: str                 # absolute directory of the program file
    seen: dict[str, bool]             # absolute module path -> loaded
    chain: list[str]                  # absolute paths, program first (for cycles)
    chain_names: list[str]            # display names for cycle messages
    files: list[FileEntry]
    modules: list[str]                # display paths, in expansion order
    symbols: dict[str, tuple[str, int, int]]
    imported_by: dict[str, tuple[str, int, int]]
    raw_bytes: int = 0                # UTF-8 bytes read so far: program + modules


class _Locator(HTMLParser):
    """Locate declarations; decide no grammar.

    The canonical parser remains the only grammar authority.  This records only
    what a resolver needs: where import elements are, which top-level elements
    exist, and the offset of each line in the raw source.
    """

    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.starts = [0]
        for index, character in enumerate(text):
            if character == "\n":
                self.starts.append(index + 1)
        self.stack: list[str] = []
        self.imports: list[ImportDecl] = []
        self.roots: list[str] = []
        self.functions: list[tuple[str | None, int, int]] = []
        self.others: list[str] = []

    def _position(self) -> tuple[int, int, int]:
        line, column = self.getpos()
        return self.starts[min(line, len(self.starts)) - 1] + column, line, column + 1

    def _record(self, tag: str, attrs: list[tuple[str, str | None]],
                raw: str, self_closing: bool) -> None:
        start, line, column = self._position()
        if tag == "import":
            pairs = dict(attrs)
            self.imports.append(ImportDecl(
                pairs.get("path"), start, start + len(raw), line, column,
                self_closing, tuple(name for name, _ in attrs),
                len(self.stack), self.stack[-1] if self.stack else None))
            return
        depth = len(self.stack)
        if depth == 0:
            if tag in ROOT_TAGS:
                self.roots.append(tag)
            elif tag == "function":
                self.functions.append((dict(attrs).get("name"), line, column))
            else:
                self.others.append(tag)
        if not self_closing:
            self.stack.append(tag)

    def handle_starttag(self, tag, attrs):  # noqa: D401 - HTMLParser callback
        self._record(tag, attrs, self.get_starttag_text() or "", False)

    def handle_startendtag(self, tag, attrs):
        self._record(tag, attrs, self.get_starttag_text() or "", True)

    def handle_endtag(self, tag):
        if tag == "import":
            return  # already reported as a malformed (non self-closing) import
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        elif tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_comment(self, data):
        pass

    def handle_data(self, data):
        pass


def scan(source: str) -> Scan:
    """Locate import declarations and top-level elements in one source text."""
    locator = _Locator(source)
    locator.feed(source)
    locator.close()
    return Scan(tuple(locator.imports), tuple(locator.roots),
                tuple(locator.functions), tuple(locator.others))


def _display(absolute: str) -> str:
    """A short, stable path: relative to the working directory when inside it."""
    try:
        relative = os.path.relpath(absolute)
    except ValueError:  # different drive (Windows)
        return absolute
    return absolute if relative.startswith("..") else relative


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for index, character in enumerate(text):
        if character == "\n":
            starts.append(index + 1)
    return starts


def _line_of(starts: list[int], offset: int) -> int:
    low, high = 0, len(starts) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if starts[middle] <= offset:
            low = middle
        else:
            high = middle - 1
    return low


def _fail(text: str, display: str, decl: ImportDecl, message: str,
          code: str, hint: str) -> None:
    raise ModuleError(f"line {decl.line}, column {decl.column}: {message}",
                      file=display, code=code, hint=hint, source_text=text,
                      line=decl.line, column=decl.column)


def _validate(scan_result: Scan, text: str, display: str,
              fragment: bool) -> None:
    """Check every import declaration's form and position in this file."""
    for decl in scan_result.imports:
        if not decl.self_closing:
            _fail(text, display, decl,
                  'an <import> element must be self-closing: <import path="./lib.html"/>',
                  IMPORT_ERROR,
                  "Write the element with no closing tag and no content.")
        if "\n" in text[decl.start:decl.end]:
            _fail(text, display, decl,
                  "an <import> element must be written on one line",
                  IMPORT_ERROR, "Keep the path attribute on the same line.")
        unknown = sorted(set(decl.attributes) - {"path"})
        if decl.attributes.count("path") > 1:
            _fail(text, display, decl,
                  "duplicate attributes on <import>", IMPORT_ERROR,
                  "Write the path once.")
        if not decl.attributes.count("path") or decl.path is None:
            _fail(text, display, decl,
                  "missing value for attribute 'path' on <import>; "
                  'write path="./lib/math.html"', IMPORT_ERROR,
                  "An import names exactly one module file.")
        if unknown:
            _fail(text, display, decl,
                  "invalid attributes on <import>; unknown=" + str(unknown),
                  IMPORT_ERROR, "The only attribute of <import> is path.")
        path = decl.path.strip()
        if not path:
            _fail(text, display, decl,
                  "an <import> path must not be empty", IMPORT_ERROR,
                  "Name a module file, for example ./lib/math.html.")
        if _CONTROL.search(decl.path):
            _fail(text, display, decl,
                  "an <import> path must not contain control characters",
                  IMPORT_ERROR, "Use a plain relative path.")
        if len(path.encode("utf-8")) > MAX_PATH_BYTES:
            _fail(text, display, decl,
                  f"an <import> path must be at most {MAX_PATH_BYTES} bytes",
                  IMPORT_ERROR, "Use a short relative path.")
        if path.startswith("@"):
            if (not path.startswith(STDLIB_PREFIX)
                    or not _STDLIB_NAME.fullmatch(path[len(STDLIB_PREFIX):])):
                _fail(text, display, decl,
                      f"module path {path!r} is refused: only "
                      "@stdlib/<name>.html (one plain file name) is supported",
                      PATH_ERROR,
                      "Import a shipped module as @stdlib/<name>.html (for "
                      "example @stdlib/math.html): no other @ prefix, no '..', "
                      "no subdirectory and no other extension.")
        else:
            if not path.endswith(MODULE_SUFFIX):
                _fail(text, display, decl,
                      f"module path {path!r} must end with {MODULE_SUFFIX}",
                      IMPORT_ERROR,
                      "A module is an HTML Kernel source file: .html")
            if os.path.isabs(path) or path.startswith(("/", "\\", "~")) or _DRIVE.match(path):
                _fail(text, display, decl,
                      f"module path {path!r} must be relative to the importing file",
                      PATH_ERROR,
                      'Write ./lib/math.html; absolute and home paths are refused.')
            if "\\" in path:
                _fail(text, display, decl,
                      f"module path {path!r} must use forward slashes",
                      PATH_ERROR, "Write ./lib/math.html.")
        if fragment:
            if decl.depth != 0:
                _fail(text, display, decl,
                      f"an <import> in a module must sit at the top level, not "
                      f"inside <{decl.parent}>", IMPORT_ERROR,
                      "Put every import directly in the module file.")
        elif decl.depth != 1 or decl.parent not in ROOT_TAGS:
            if decl.parent is None:
                # Outside every element: there is no enclosing tag to name, so
                # say where the declaration really sits instead of <None>.
                message = ("an <import> must be a direct child of the <kernel> "
                           "or <program> root, not outside it at the top level "
                           "of the file")
                hint = ("Put the import inside <kernel> or <program>, before "
                        "<onboot>/<main>.")
            else:
                message = ("an <import> must be a direct child of the <kernel> "
                           f"or <program> root, not inside <{decl.parent}>")
                hint = ("Move the import out of <onboot>/<main> and out of any "
                        "function.")
            _fail(text, display, decl, message, IMPORT_ERROR, hint)


def _stdlib_file(token: str, name: str) -> str:
    """Resolve one validated ``@stdlib/<name>.html`` token to its real file."""
    root = os.fspath(STDLIB_ROOT)
    root = os.path.abspath(root)
    if os.path.islink(root) or os.path.realpath(root) != root:
        raise ModuleError(
            "the standard library directory is (or passes through) a "
            "symbolic link", code=PATH_ERROR,
            hint="Use the real examples/stdlib directory; htmlk never follows "
                 "a link.")
    if not os.path.isdir(root):
        raise ModuleError(
            "the standard library directory is missing or not a directory",
            code=PATH_ERROR,
            hint="Run htmlk from a checkout that ships examples/stdlib.")
    target = os.path.normpath(os.path.join(root, name))
    try:
        common = os.path.commonpath([root, target])
    except ValueError:  # different drives
        common = ""
    if common != root or os.path.dirname(target) != root:
        raise ModuleError(
            f"module {token!r} is refused: @stdlib names one file directly "
            "under examples/stdlib", code=PATH_ERROR,
            hint="Write @stdlib/<name>.html with a plain file name.")
    if os.path.islink(target) or os.path.realpath(target) != target:
        raise ModuleError(
            f"standard-library module {token!r} is (or passes through) a "
            "symbolic link", code=PATH_ERROR,
            hint="Use the real file path; htmlk never follows a link.")
    if not os.path.exists(target):
        shipped = ", ".join(f"@stdlib/{module}.html" for module in STDLIB_MODULES)
        raise ModuleError(
            f"standard-library module {token!r} does not exist",
            code=PATH_ERROR,
            hint=f"Name a shipped module in examples/stdlib: {shipped}.")
    if not os.path.isfile(target):
        raise ModuleError(
            f"standard-library module {token!r} is not a regular file",
            code=PATH_ERROR,
            hint="An import names one readable .html source file.")
    return target


def _stdlib_target(decl: ImportDecl, text: str, display: str,
                   path: str) -> tuple[str, str]:
    """Resolve one ``@stdlib/<name>.html`` import: (absolute, display)."""
    name = path[len(STDLIB_PREFIX):]
    token = STDLIB_PREFIX + name
    try:
        target = _stdlib_file(token, name)
    except ModuleError as error:
        _fail(text, display, decl, str(error), PATH_ERROR,
              error.hint or "Use @stdlib/<name>.html for a shipped module.")
    return target, token


def resolve_stdlib_token(token: str) -> tuple[str, str]:
    """Resolve a ``bundle --library @stdlib/<name>.html`` token.

    Returns ``(absolute path, display name)``; the display name stays
    ``@stdlib/<name>.html`` so an absolute path never reaches CLI output.
    """
    path = token.strip()
    if (not path.startswith(STDLIB_PREFIX)
            or not _STDLIB_NAME.fullmatch(path[len(STDLIB_PREFIX):])):
        raise ModuleError(
            f"module path {path!r} is refused: only @stdlib/<name>.html "
            "(one plain file name) is supported", code=PATH_ERROR,
            hint="Use @stdlib/<name>.html for a shipped module, for example "
                 "@stdlib/math.html.")
    target = _stdlib_file(path, path[len(STDLIB_PREFIX):])
    return target, path


def _target(decl: ImportDecl, text: str, display: str, state: _State) -> str:
    """Resolve one import to a safe absolute path inside the project root."""
    path = (decl.path or "").strip()
    importer = state.chain[-1]
    target = os.path.normpath(os.path.join(os.path.dirname(importer), path))
    root = state.project_root
    try:
        common = os.path.commonpath([root, target])
    except ValueError:  # different drives
        common = ""
    if common != root:
        _fail(text, display, decl,
              f"module path {path!r} escapes the program directory "
              f"{_display(root)}", PATH_ERROR,
              "Modules must live inside the importing program's directory tree.")
    if os.path.islink(target) or os.path.realpath(target) != target:
        _fail(text, display, decl,
              f"module path {path!r} is (or passes through) a symbolic link",
              PATH_ERROR, "Use the real file path; htmlk never follows a link.")
    if not os.path.exists(target):
        _fail(text, display, decl,
              f"module {path!r} does not exist (looked for {_display(target)})",
              PATH_ERROR, "Check the relative path and the file name.")
    if not os.path.isfile(target):
        _fail(text, display, decl,
              f"module path {path!r} is not a regular file", PATH_ERROR,
              "An import names one readable .html source file.")
    return target


def _over_budget(text: str, display: str, decl: ImportDecl, size: int,
                 loaded: int) -> None:
    _fail(text, display, decl,
          f"module {decl.path!r} ({size} bytes) would exceed the "
          f"{MAX_SOURCE_BYTES}-byte limit shared by the program and its "
          f"modules: {loaded} bytes are already loaded",
          LIMIT_ERROR,
          "Reduce the combined source of the program and its imported modules.")


def _read(target: str, decl: ImportDecl, text: str, display: str, *,
          remaining: int, loaded: int) -> tuple[str, int]:
    """Read one module without buffering past the cumulative byte budget."""
    try:
        size = os.path.getsize(target)
    except OSError as error:
        _fail(text, display, decl,
              f"module {decl.path!r} cannot be read: {error.strerror or error}",
              PATH_ERROR, "Confirm the file exists and is readable.")
    if size > MAX_SOURCE_BYTES:
        _fail(text, display, decl,
              f"module {decl.path!r} exceeds {MAX_SOURCE_BYTES} bytes",
              LIMIT_ERROR, "Split the module or reduce its source.")
    if size > remaining:
        _over_budget(text, display, decl, size, loaded)
    cap = min(remaining, MAX_SOURCE_BYTES)
    try:
        with open(target, "rb") as handle:
            data = handle.read(cap + 1)
    except OSError as error:
        _fail(text, display, decl,
              f"module {decl.path!r} cannot be read: {error.strerror or error}",
              PATH_ERROR, "Confirm the file exists and is readable.")
    if len(data) > MAX_SOURCE_BYTES:
        _fail(text, display, decl,
              f"module {decl.path!r} exceeds {MAX_SOURCE_BYTES} bytes",
              LIMIT_ERROR, "Split the module or reduce its source.")
    if len(data) > remaining:
        # The file grew after the size check: refuse without keeping the bytes.
        _over_budget(text, display, decl, len(data), loaded)
    if data.startswith(UTF8_BOM_BYTES):
        _fail(text, display, decl,
              f"module {decl.path!r} starts with a UTF-8 BOM (byte order mark); "
              "save the module as UTF-8 without BOM", PATH_ERROR, BOM_HINT)
    try:
        return data.decode("utf-8"), len(data)
    except UnicodeDecodeError:
        _fail(text, display, decl,
              f"module {decl.path!r} is not valid UTF-8", PATH_ERROR,
              "Save the module as UTF-8 without replacing invalid bytes.")


def _compose(text: str, display: str, *, fragment: bool, depth: int,
             state: _State) -> list[_Line]:
    """Splice module fragments into one text, keeping an exact line map."""
    found = scan(text)
    _validate(found, text, display, fragment)
    starts = _line_starts(text)
    by_line: dict[int, list[ImportDecl]] = {}
    for decl in found.imports:
        by_line.setdefault(_line_of(starts, decl.start), []).append(decl)
    lines = text.split("\n")
    out: list[_Line] = []
    for index, line in enumerate(lines):
        declarations = by_line.get(index)
        if not declarations:
            out.append(_Line(line, Origin(display, index + 1, 0)))
            continue
        base = starts[index]
        cursor = 0
        for decl in declarations:
            start = decl.start - base
            end = decl.end - base
            if start > cursor:
                out.append(_Line(line[cursor:start],
                                 Origin(display, index + 1, cursor)))
            out.extend(_expand(decl, text, display, depth, state))
            cursor = end
        if cursor < len(line):
            out.append(_Line(line[cursor:], Origin(display, index + 1, cursor)))
    return out


def _expand(decl: ImportDecl, text: str, display: str, depth: int,
            state: _State) -> list[_Line]:
    """Load one module once, in document order, with every bound enforced."""
    path = (decl.path or "").strip()
    if path.startswith("@"):
        target, module_display = _stdlib_target(decl, text, display, path)
    else:
        target = _target(decl, text, display, state)
        module_display = _display(target)
    chain = state.chain_names + [module_display]
    if target in state.chain:
        cycle = " -> ".join(chain)
        _fail(text, display, decl, f"circular module import: {cycle}",
              CYCLE_ERROR,
              "Import order must be a tree: remove the import that closes the cycle.")
    if state.seen.get(target):
        return []  # already expanded once; a diamond import is not a duplicate
    if depth + 1 > MAX_MODULE_DEPTH:
        _fail(text, display, decl,
              f"module imports nest at most {MAX_MODULE_DEPTH} levels deep",
              LIMIT_ERROR, "Flatten the module graph or import a shared module directly.")
    if len(state.modules) >= MAX_MODULES:
        _fail(text, display, decl,
              f"at most {MAX_MODULES} module files are supported",
              LIMIT_ERROR, "Combine modules or import fewer files.")
    module_text, module_bytes = _read(
        target, decl, text, display,
        remaining=MAX_SOURCE_BYTES - state.raw_bytes,
        loaded=state.raw_bytes)
    state.raw_bytes += module_bytes
    checked = scan(module_text)
    if checked.roots:
        _fail(text, display, decl,
              f"module {decl.path!r} is a program: it contains <{checked.roots[0]}>",
              IMPORT_ERROR,
              "A module is a function fragment with <function> and <import> only.")
    if checked.others:
        _fail(text, display, decl,
              f"module {decl.path!r} declares <{checked.others[0]}>, "
              "which a module cannot export", IMPORT_ERROR,
              "A module exports <function> elements and may import other modules.")
    if not checked.functions and not checked.imports:
        _fail(text, display, decl,
              f"module {decl.path!r} exports no <function>", IMPORT_ERROR,
              "A module must declare at least one function.")
    state.seen[target] = True
    state.imported_by[module_display] = (display, decl.line, decl.column)
    state.files.append(FileEntry(module_display, target,
                                 sha256(module_text.encode("utf-8")).hexdigest(),
                                 len(module_text.encode("utf-8")), "module"))
    state.modules.append(module_display)
    _SOURCES[module_display] = module_text
    state.chain.append(target)
    state.chain_names.append(module_display)
    try:
        body = _compose(module_text, module_display, fragment=True,
                        depth=depth + 1, state=state)
    finally:
        state.chain.pop()
        state.chain_names.pop()
    for name, line, column in checked.functions:
        if not name:
            continue  # the canonical parser reports the invalid name itself
        previous = state.symbols.get(name)
        if previous is not None:
            other_file, other_line, _ = previous
            _fail(text, display, decl,
                  f"function {name!r} is already exported by "
                  f"{other_file} (line {other_line})", SYMBOL_ERROR,
                  "All modules share one function namespace; rename one of them.")
        state.symbols[name] = (module_display, line, column)
    return body


def prepare(source: str, *, path: str | Path | None = None,
            fragment_ok: bool = False) -> Document:
    """Resolve every import of one file into the document that is compiled.

    ``path`` is the file the source was read from.  Without a real file path -
    an editor buffer, standard input or the in-memory browser compiler - an
    import cannot be resolved and is refused instead of silently ignored.
    """
    if source.startswith(UTF8_BOM):
        # The file's own encoding, not a module graph problem: refuse it before
        # parsing, when the stray U+FEFF would otherwise read as loose text.
        raise ModuleError("line 1, column 1: " + BOM_MESSAGE,
                          code="HK002_UTF8", hint=BOM_HINT,
                          source_text=source, line=1, column=1)
    found = scan(source)
    fragment = found.fragment
    if fragment and not fragment_ok:
        raise ModuleError(
            "a function module has no <kernel> or <program> root; import it "
            "from a program, or check it on its own",
            code=IMPORT_ERROR,
            hint="A module is imported by a program: <import path=\"./lib/math.html\"/>.")
    usable = bool(path) and str(path) != "-" and os.path.isfile(str(path))
    app_absolute = os.path.abspath(str(path)) if usable else ""
    display = _display(app_absolute) if usable else (str(path) if path else "source")
    project_root = os.path.dirname(app_absolute) if usable else ""
    if found.imports and not usable:
        first = found.imports[0]
        raise ModuleError(
            f"line {first.line}, column {first.column}: module imports need a "
            "real file path; this source was compiled without one",
            file=None, code=IMPORT_ERROR,
            hint="Run htmlk on a saved file, so a relative import has a directory.",
            source_text=source, line=first.line, column=first.column)
    data = source.encode("utf-8")
    state = _State(project_root, {}, [app_absolute] if usable else [],
                   [display] if usable else [], [], [], {}, {},
                   len(data) if usable else 0)
    if usable:
        state.files.append(FileEntry(display, app_absolute,
                                     sha256(data).hexdigest(), len(data),
                                     "module" if fragment else "program"))
        _SOURCES[display] = source
    composed = _compose(source, display, fragment=fragment, depth=0, state=state)
    origins: tuple[Origin | None, ...]
    if fragment:
        lines = ["<kernel>", *[item.text for item in composed],
                 "<onboot><print>module</print><halt/></onboot></kernel>"]
        origins = (None, *[item.origin for item in composed], None)
    else:
        lines = [item.text for item in composed]
        origins = tuple(item.origin for item in composed)
    text = "\n".join(lines)
    if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ModuleError(
            f"the resolved document exceeds {MAX_SOURCE_BYTES} bytes "
            f"({len(state.modules)} modules)",
            code=LIMIT_ERROR,
            hint="Reduce the source or split the program.")
    return Document(text=text, origins=origins, files=tuple(state.files),
                    modules=tuple(state.modules), fragment=fragment,
                    imported_by=dict(state.imported_by))


def translate(error: CompileError, document: Document) -> CompileError:
    """Point a composed-document diagnostic at the file it really came from."""
    if isinstance(error, ModuleError):
        return error
    matched = _LOCATION.fullmatch(str(error))
    if not matched:
        return error
    located = document.locate(int(matched.group("line")),
                              int(matched.group("column")))
    if located is None:
        return error
    file, line, column = located
    message = f"line {line}, column {column}: {matched.group('message')}"
    if not document.files or file == document.app:
        return CompileError(message)
    return ModuleError(message, file=file, source_text=_SOURCES.get(file),
                       line=line, column=column)


def source_text(file: str) -> str | None:
    """The exact bytes that were resolved for one display path, if known."""
    return _SOURCES.get(file)
