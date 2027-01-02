"""Explicit, deterministic source bundling; no implicit filesystem imports."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Sequence

if __package__:
    from compiler import modules
    from compiler.htmlk import compile_html
    from compiler.language import CompileError, KernelParser, MAX_SOURCE_BYTES, parse
else:  # executed with scripts/ on sys.path
    from compiler import modules
    from compiler.htmlk import compile_html
    from compiler.language import CompileError, KernelParser, MAX_SOURCE_BYTES, parse

MAX_LIBRARIES = 8

# The one position prefix every compiler diagnostic uses.
_LOCATION = re.compile(r"^line (?P<line>[0-9]+), column (?P<column>[0-9]+): "
                       r"(?P<message>.*)$", re.S)


class BundleError(CompileError):
    """A bundled-file diagnostic that knows which file and bytes it is about.

    ``file`` and ``source_text`` are the attributes a module diagnostic also
    carries, so the CLI's shared failure report opens the failing file and
    draws its caret in that file's own text.
    """

    def __init__(self, message: str, *, file: str | None = None,
                 source_text: str | None = None, line: int | None = None,
                 column: int | None = None, hint: str | None = None) -> None:
        super().__init__(message)
        self.file = file
        self.source_text = source_text
        self.line = line
        self.column = column
        self.hint = hint


@dataclass(frozen=True)
class Origin:
    """Where one composed line came from.

    ``file`` indexes the application (0) and then each library (1..); ``delta``
    is added to a composed column to get that file's own column, for the one
    line split around the insertion point.
    """

    file: int
    line: int
    delta: int = 0


@dataclass(frozen=True)
class BundleLayout:
    """The composed bundle and the file every line of it came from."""

    files: tuple[str | None, ...]       # display paths: app, then libraries
    sources: tuple[str, ...]            # exact text of each file
    origins: tuple[Origin | None, ...]  # one entry per composed line

    def locate(self, line: int, column: int) -> tuple[int, int, int] | None:
        """The file index, own line and own column for a composed position."""
        if not 1 <= line <= len(self.origins):
            return None
        origin = self.origins[line - 1]
        if origin is None:
            return None
        return origin.file, origin.line, column + origin.delta

    def error(self, file: int, line: int | None, column: int | None,
              message: str, hint: str | None = None) -> CompileError:
        """One file's diagnostic in that file's own coordinates.

        With no display path the message still carries the original file's
        own line, and a library is named by its position on the command.
        """
        text = (f"line {line}, column {column}: {message}"
                if line is not None and column is not None else message)
        path = self.files[file]
        if path is None:
            prefix = "" if file == 0 else f"library {file}: "
            return CompileError(prefix + text)
        return BundleError(text, file=path, source_text=self.sources[file],
                           line=line, column=column, hint=hint)

    def translate(self, error: CompileError) -> CompileError:
        """Point a composed-document diagnostic at the file it came from."""
        if isinstance(error, BundleError):
            return error
        matched = _LOCATION.fullmatch(str(error))
        if not matched:
            return error
        located = self.locate(int(matched.group("line")),
                              int(matched.group("column")))
        if located is None:
            return error
        return self.error(*located, matched.group("message"))


class RootPosition(KernelParser):
    """The canonical HTMLK parser, recording only the root opening tag end."""
    root_end: int | None = None

    def __init__(self, source: str, target: str = "kernel") -> None:
        super().__init__(target=target)
        self.source_lines = source.split("\n")
        # HTMLParser positions advance on LF, not arbitrary Unicode separators.

    def handle_starttag(self, tag, attrs):
        at_root = not self.stack
        super().handle_starttag(tag, attrs)
        if at_root:
            line, column = self.getpos()
            self.root_end = sum(len(part) + 1 for part in self.source_lines[:line-1])
            self.root_end += column + len(self.get_starttag_text())


def _layout(source: str, libraries: list[str], root_end: int,
            paths: Sequence[str] | None) -> tuple[str, BundleLayout]:
    """Compose the bundle and record where each of its lines came from."""
    head, tail = source[:root_end], source[root_end:]
    result = head + "\n" + "\n".join(libraries) + "\n" + tail
    root_line = head.count("\n") + 1
    origins = [Origin(0, line) for line in range(1, root_line + 1)]
    for index, library in enumerate(libraries, 1):
        origins += [Origin(index, line)
                    for line in range(1, library.count("\n") + 2)]
    # The application line holding the root tag is split in two: its head
    # keeps the original columns, its tail resumes at the insertion offset.
    shift = root_end - (source.rfind("\n", 0, root_end) + 1)
    origins.append(Origin(0, root_line, shift))
    origins += [Origin(0, root_line + offset)
                for offset in range(1, len(tail.split("\n")))]
    sources = (source, *libraries)
    files: tuple[str | None, ...] = (
        (None,) * len(sources) if paths is None else tuple(paths))
    layout = BundleLayout(files, sources, tuple(origins))
    assert len(layout.origins) == result.count("\n") + 1
    return result, layout


def _library_check_error(layout: BundleLayout, index: int, library: str,
                         error: CompileError) -> CompileError:
    """A synthetic-entrypoint parse error in the library's own coordinates.

    The check parses ``<kernel>`` + a newline + the library + a closing
    entrypoint, so its line numbers count that added first line; a position
    inside the synthetic wrapper is reported without one instead of pointing
    at invented text.
    """
    matched = _LOCATION.fullmatch(str(error))
    if not matched:
        return layout.error(index, None, None, str(error))
    line = int(matched.group("line")) - 1
    column = int(matched.group("column"))
    if not 1 <= line <= library.count("\n") + 1:
        return layout.error(index, None, None, matched.group("message"))
    return layout.error(index, line, column, matched.group("message"))


def bundle(source: str, libraries: list[str], *, target: str,
           paths: Sequence[str] | None = None) -> str:
    """Compose explicit function fragments into one checked HTMLK source.

    ``paths`` optionally names the application and then each library, in the
    order the files were read, so a diagnostic is reported in the file it
    really came from: that file's path, its own line and column, and its own
    text for the caret. Without ``paths`` the message keeps the original
    file's line and names a library by its position.
    """
    if not 1 <= len(libraries) <= MAX_LIBRARIES:
        raise CompileError(f"bundle requires 1..{MAX_LIBRARIES} explicit libraries")
    if paths is not None and len(paths) != len(libraries) + 1:
        raise ValueError("bundle needs one display path for the application "
                         "and for each library")
    if sum(len(part.encode("utf-8")) for part in [source, *libraries]) > MAX_SOURCE_BYTES:
        raise CompileError("combined source exceeds maximum source size")
    # Check app syntax before insertion. Missing library function references
    # are checked by the final compiler, after the complete source is formed.
    if modules.scan(source).imports:
        raise CompileError(
            "bundle writes one self-contained file from explicit --library "
            "arguments; this application declares <import>, which htmlk check, "
            "build, run and fmt resolve directly from the saved file. For a "
            "shipped module, pass --library @stdlib/<name>.html with an "
            "import-free application.")
    app = RootPosition(source, target)
    app.feed(source)
    app.close()
    app.finish()
    if app.implicit_main:
        raise CompileError("library bundles require explicit <program><main> entrypoint")
    assert app.root_end is not None
    result, layout = _layout(source, libraries, app.root_end, paths)
    for index, library in enumerate(libraries, 1):
        declared = modules.scan(library).imports
        if declared:
            first = declared[0]
            raise layout.error(
                index, first.line, first.column,
                "a bundled library must not declare <import>; use the module "
                "system for dependencies",
                hint="Remove <import> from the library: pass each dependency "
                     "as its own --library file, or keep the module layout and "
                     "run htmlk check/build/run on the application instead.")
        # A synthetic entrypoint permits canonical parsing of pure function
        # fragments without adding a second grammar or accepting extra roots.
        try:
            parsed = parse("<kernel>\n" + library +
                           "\n<onboot><print>library check</print><halt/></onboot></kernel>",
                           target=target)
        except CompileError as exc:
            raise _library_check_error(layout, index, library, exc) from exc
        if not parsed.functions:
            raise layout.error(
                index, None, None,
                "library must contain at least one function",
                hint="A bundled library is a function fragment: declare at "
                     "least one <function>.")
    # Exactly the resulting bytes are passed through the existing compiler.
    # This enforces aggregate node, array, function, cost and target limits.
    try:
        compile_html(result, target=target)
    except CompileError as exc:
        raise layout.translate(exc) from exc
    return result
