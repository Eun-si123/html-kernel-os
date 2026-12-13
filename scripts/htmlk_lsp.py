#!/usr/bin/env python3
"""Bounded HTML Kernel Language Server Protocol 3.x stdio adapter.

One authoritative compiler: this server performs NO parsing/code execution of
its own. Diagnostics and metadata delegate to compiler.diagnostics.check and
describe, which delegate to the real typed native compiler. Formatting
(`textDocument/formatting`) delegates to the canonical `scripts.htmlk_fmt`
verified-equivalent formatter and fix guidance (`htmlk.explain`,
`textDocument/codeAction`, hover on a diagnostic) to the canonical
`scripts.htmlk_explain` catalog, so the editor cannot drift from the CLI tools.
Completion's *lexical cursor detection* is not a language/semantic parser.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.diagnostics import check, describe  # noqa: E402
from compiler.language import MAX_SOURCE_BYTES, CompileError  # noqa: E402
from scripts.htmlk_explain import catalog_document, explain_document, resolve  # noqa: E402
from scripts.htmlk_fmt import format_source  # noqa: E402

MAX_MESSAGE_BYTES = 512 * 1024
MAX_HEADER_BYTES = 4096
MAX_DOCUMENTS = 16
MAX_URI_LENGTH = 2048
MAX_EXPLAIN_CODE = 64
MAX_CODE_ACTIONS = 8
MAX_EXPLANATION_CHARS = 1600
TARGETS = {"linux", "user", "kernel"}


class ProtocolError(ValueError):
    pass


def recv_message(stream):
    """Read one bounded Content-Length frame; never attempt to process HTTP."""
    headers = {}
    total = 0
    while True:
        line = stream.readline(MAX_HEADER_BYTES + 1)
        if not line:
            if not headers:
                return None
            raise ProtocolError("truncated LSP header")
        total += len(line)
        if total > MAX_HEADER_BYTES or not line.endswith(b"\n"):
            raise ProtocolError("LSP headers exceed 4096 bytes")
        if line in (b"\r\n", b"\n"):
            break
        key, sep, value = line.partition(b":")
        if not sep:
            raise ProtocolError("malformed LSP header")
        name = key.strip().lower()
        if name in headers:
            raise ProtocolError("duplicate LSP header")
        headers[name] = value.strip()
    raw_length = headers.get(b"content-length")
    if not raw_length or not re.fullmatch(rb"[0-9]{1,7}", raw_length):
        raise ProtocolError("missing/invalid Content-Length")
    length = int(raw_length)
    if not 0 < length <= MAX_MESSAGE_BYTES:
        raise ProtocolError("oversize/empty LSP request")
    body = stream.read(length)
    if len(body) != length:
        raise ProtocolError("truncated LSP body")
    try:
        message = json.loads(body.decode("utf-8", errors="strict"))
    except (UnicodeError, ValueError) as exc:
        raise ProtocolError("invalid UTF-8 JSON LSP body") from exc
    if not isinstance(message, dict):
        raise ProtocolError("LSP body must be an object")
    return message


def send_message(stream, message):
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    stream.flush()


def utf16_index(text: str, character: int) -> int:
    """Convert LSP UTF-16 column to Python Unicode index, never splitting emoji."""
    if not isinstance(character, int) or character < 0:
        return 0
    length = 0
    for i, char in enumerate(text):
        units = 2 if ord(char) > 0xFFFF else 1
        if length + units > character:
            return i
        length += units
    return len(text)


def utf16_column(text: str, index: int) -> int:
    return len(text[:index].encode("utf-16-le")) // 2


def document_range(text: str) -> dict:
    """The full-document TextEdit range, in LSP UTF-16 units.

    `text.split("\n")` keeps a trailing empty line for a final newline, so the
    end position is a real LSP position whether or not the document ends with
    one. The column counts UTF-16 code units, never Python characters.
    """
    lines = text.split("\n")
    last = lines[-1]
    return {"start": {"line": 0, "character": 0},
            "end": {"line": len(lines) - 1,
                    "character": len(last.encode("utf-16-le")) // 2}}


def explanation_markdown(entry) -> str:
    """Bounded hover text for one catalog entry: meaning, fix, first causes."""
    meaning = " ".join(entry.meaning.split())[:600]
    fix = " ".join(entry.fix.split())[:400]
    causes = "; ".join(" ".join(cause.split())[:200] for cause in entry.causes[:3])
    value = (f"**HTML Kernel Language diagnostic `{entry.code}`**  \n"
             f"{entry.title}  \n\n{meaning}  \n\n**Fix:** {fix}  \n")
    if causes:
        value += f"\n**Causes:** {causes}  \n"
    value += (f"\n`python3 scripts/htmlk.py explain {entry.code}`"
              + (f" · {entry.docs[0]}" if entry.docs else ""))
    return value[:MAX_EXPLANATION_CHARS]


def document_path(uri: str) -> str:
    """The on-disk path of a file URI, so relative imports can resolve."""
    from urllib.parse import unquote
    if uri.startswith("file://"):
        path = unquote(uri[7:])
        if path.startswith("/") and len(path) > 2 and path[2] == ":":
            path = path[1:]  # file:///C:/... on Windows
        return path
    return uri


def compiler_diagnostics(source: str, target: str, uri: str) -> list[dict]:
    # anchor=True: this client can only show one document, so a module error is
    # reported at the import declaration and names the module file.
    result = check(source, target=target, file=document_path(uri), anchor=True)
    lines = source.splitlines()
    issues = []
    for problem in result["diagnostics"]:
        if problem["line"] is None or problem["column"] is None or not lines:
            row, col = 0, 0
            message = "Document-level error (precise source location unavailable): " + problem["message"]
        else:
            row = min(max(problem["line"] - 1, 0), len(lines) - 1)
            original_col = min(max(problem["column"] - 1, 0), len(lines[row]))
            col = utf16_column(lines[row], original_col)
            message = problem["message"]
        if problem["hint"]:
            message += "\nHint: " + problem["hint"]
        issues.append({
            "range": {"start": {"line": row, "character": col},
                      "end": {"line": row, "character": col + 1}},
            "severity": 1, "source": "htmlk", "code": problem["code"],
            "message": message,
        })
    return issues


class Server:
    def __init__(self, incoming, outgoing):
        self.incoming, self.outgoing = incoming, outgoing
        self.docs: dict[str, tuple[int, str | None]] = {}
        self.diagnostics: dict[str, list[dict]] = {}
        self.target = "linux"
        self.initialized = False
        self.shutdown_requested = False
        self.grammar = describe()["tags"]

    def send(self, msg):
        send_message(self.outgoing, msg)

    def publish(self, uri, version, diagnostics):
        # The server's own last publication is the only source of code actions
        # and diagnostic hover: a client-side stale copy is never explained.
        if diagnostics and uri in self.docs:
            self.diagnostics[uri] = diagnostics
        else:
            self.diagnostics.pop(uri, None)
        self.send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics",
                   "params": {"uri": uri, "version": version, "diagnostics": diagnostics}})

    def validate_doc(self, uri):
        version, content = self.docs[uri]
        if content is None:
            problems = [{"range": {"start": {"line": 0, "character": 0},
                                    "end": {"line": 0, "character": 1}},
                         "severity": 1, "source": "htmlk", "code": "HK301_BOUNDS",
                         "message": f"Document-level error: source exceeds {MAX_SOURCE_BYTES} UTF-8 bytes"}]
        else:
            problems = compiler_diagnostics(content, self.target, uri)
        self.publish(uri, version, problems)

    def upsert(self, uri, version, content):
        if not isinstance(uri, str) or not uri or len(uri) > MAX_URI_LENGTH:
            raise ValueError("document URI is missing or too long")
        if not isinstance(version, int) or not isinstance(content, str):
            raise ValueError("expected full-text content and integer document version")
        if uri in self.docs and version <= self.docs[uri][0]:
            return  # ignore stale edits, preserving the newest published state
        if uri not in self.docs and len(self.docs) >= MAX_DOCUMENTS:
            raise ValueError("open document limit reached (16)")
        value = content if len(content.encode("utf-8")) <= MAX_SOURCE_BYTES else None
        self.docs[uri] = (version, value)
        self.validate_doc(uri)

    def completion(self, params):
        doc = params.get("textDocument", {})
        uri = doc.get("uri")
        record = self.docs.get(uri)
        if record is None or record[1] is None:
            return []
        text = record[1]
        pos = params.get("position", {})
        row = pos.get("line", -1)
        if not isinstance(row, int) or row < 0:
            return []
        lines = text.splitlines()
        if row >= len(lines):
            return []
        col = pos.get("character", 0)
        line = lines[row]
        cursor = utf16_index(line, col)
        prefix = line[:cursor]
        lt = prefix.rfind("<")
        if lt < 0 or ">" in prefix[lt:]:
            return []
        tail = prefix[lt + 1:]
        if not tail or re.fullmatch(r"[a-z][a-z0-9_-]*", tail):
            start = utf16_column(line, lt + 1)
            replacement = {"start": {"line": row, "character": start},
                           "end": {"line": row, "character": utf16_column(line, cursor)}}
            return [{"label": tag, "kind": 14,
                     "detail": "Parent: " + ", ".join(self.grammar[tag]["parents"]),
                     "documentation": "Attributes: " + ", ".join(self.grammar[tag]["attributes"]),
                     "textEdit": {"range": replacement, "newText": tag}}
                    for tag in sorted(self.grammar) if tag.startswith(tail)]
        # Attribute name completions only; semantic values remain checked by
        # canonical compiler, never accepted by this lexical helper.
        match = re.match(r"^([a-z][a-z0-9_-]*)\s+", tail)
        if not match or tail.count('"') % 2 or tail.count("'") % 2:
            return []
        tag = match.group(1)
        if tag not in self.grammar:
            return []
        suffix = re.search(r"([a-z_-]*)$", tail)
        typed = suffix.group(1) if suffix else ""
        used = set(re.findall(r"([a-z][a-z0-9_-]*)\s*=", tail))
        start = utf16_column(line, cursor - len(typed))
        edit = {"start": {"line": row, "character": start},
                "end": {"line": row, "character": utf16_column(line, cursor)}}
        return [{"label": attribute, "kind": 10,
                 "detail": "<" + tag + "> attribute",
                 "textEdit": {"range": edit, "newText": attribute + '=\"\"'}}
                for attribute in self.grammar[tag]["attributes"]
                if attribute.startswith(typed) and attribute not in used]

    def diagnostic_at(self, uri, position):
        """The published diagnostic a hover/position refers to, if any.

        A diagnostic range is a single character, which is too small to aim at
        with a mouse; a position anywhere on the diagnostic's line explains it.
        """
        row = position.get("line")
        if not isinstance(row, int):
            return None
        for issue in self.diagnostics.get(uri, []):
            start = issue.get("range", {}).get("start", {})
            if start.get("line") == row:
                return issue
        return None

    def hover(self, params):
        uri = params.get("textDocument", {}).get("uri")
        pos = params.get("position", {})
        issue = self.diagnostic_at(uri, pos)
        if issue is not None and isinstance(issue.get("code"), str):
            try:
                entry = resolve(issue["code"])
            except ValueError:
                entry = None
            if entry is not None:
                return {"contents": {"kind": "markdown",
                                    "value": explanation_markdown(entry)}}
        record = self.docs.get(uri)
        if record is None or record[1] is None:
            return None
        lines = record[1].splitlines()
        row = pos.get("line", -1)
        if not isinstance(row, int) or not 0 <= row < len(lines):
            return None
        line = lines[row]
        col = utf16_index(line, pos.get("character", 0))
        for m in re.finditer(r"<(/?)([a-z][a-z0-9_-]*)\b", line):
            if m.start(2) <= col <= m.end(2) and m.group(2) in self.grammar:
                tag = m.group(2)
                fields = self.grammar[tag]
                return {"contents": {"kind": "markdown", "value": (
                    f"**HTML Kernel Language `<{tag}>`**  \n"
                    f"Allowed parents: {', '.join(fields['parents'])}  \n"
                    f"Required attributes: {', '.join(fields['required_attributes']) or '(none)'}  \n"
                    f"Allowed attributes: {', '.join(fields['attributes']) or '(none)'}  \n"
                    "Checked by the canonical compiler; not standard DOM HTML.")}}
        return None

    def formatting(self, params):
        """Fail-closed full-document formatting through the canonical formatter.

        `format_source` refuses anything the one canonical front-end does not
        parse and anything the active target does not compile, so an editor can
        never receive a layout for a broken or not-yet-valid document. The
        verification (identical typed tree, byte-identical C per accepting
        target, idempotence) happens inside the formatter, not here.
        """
        uri = params.get("textDocument", {}).get("uri")
        record = self.docs.get(uri)
        if record is None or record[1] is None:
            return None
        source = record[1]
        try:
            formatted = format_source(source, target=self.target,
                                      path=document_path(uri))
        except (CompileError, ValueError):
            return None
        if not formatted.changed:
            return []
        return [{"range": document_range(source), "newText": formatted.text}]

    def code_actions(self, params):
        """Explainable quick-fix actions for the diagnostics this server published.

        No action rewrites source: the catalog returns meaning and a fix the
        author (or agent) applies, keeping the fail-closed contract intact.
        """
        uri = params.get("textDocument", {}).get("uri")
        if uri not in self.docs:
            return []
        span = params.get("range") or {}
        first = (span.get("start") or {}).get("line")
        last = (span.get("end") or {}).get("line")
        if not isinstance(first, int) or not isinstance(last, int):
            return []
        actions = []
        for issue in self.diagnostics.get(uri, []):
            row = issue.get("range", {}).get("start", {}).get("line")
            code = issue.get("code")
            if not isinstance(row, int) or not isinstance(code, str):
                continue
            if not min(first, last) <= row <= max(first, last):
                continue
            try:
                entry = resolve(code)
            except ValueError:
                continue
            actions.append({
                "title": f"Explain {entry.code}: {entry.title}",
                "kind": "quickfix",
                "diagnostics": [issue],
                "isPreferred": False,
                "command": {"title": f"htmlk explain {entry.code}",
                            "command": "htmlk.explain",
                            "arguments": [entry.code]},
            })
            if len(actions) >= MAX_CODE_ACTIONS:
                break
        return actions

    def explain(self, params):
        """`htmlk.explain` custom request: the catalog document for one code."""
        if params.get("list") is True:
            return catalog_document()
        code = params.get("code")
        if not isinstance(code, str) or not code.strip() or len(code) > MAX_EXPLAIN_CODE:
            raise ValueError("htmlk.explain needs one diagnostic code (e.g. HK101) "
                             "or list:true")
        try:
            entry = resolve(code)
        except ValueError as error:
            hint = getattr(error, "hint", None)
            text = str(error)
            if hint:
                text += ("" if text.endswith((".", "?", "!")) else ". ") + hint
            raise ValueError(text) from None
        return explain_document(entry)

    def execute_command(self, params):
        """The only two commands an editor or agent may execute here."""
        command = params.get("command")
        arguments = params.get("arguments", [])
        if not isinstance(arguments, list):
            raise ValueError("executeCommand arguments must be a list")
        if command == "htmlk.describe":
            if arguments:
                raise ValueError("htmlk.describe takes no arguments")
            return describe()
        if command == "htmlk.explain":
            if len(arguments) != 1:
                raise ValueError("htmlk.explain takes one diagnostic code argument")
            return self.explain({"code": arguments[0]})
        raise ValueError("only htmlk.describe and htmlk.explain are supported")

    def on_message(self, message):
        method = message.get("method")
        request_id = message.get("id")
        is_request = "id" in message
        params = message.get("params") or {}
        try:
            if method == "initialize":
                opts = params.get("initializationOptions") or {}
                target = opts.get("target", "linux")
                if target not in TARGETS:
                    raise ValueError("initializationOptions.target must be linux/user/kernel")
                self.target = target
                self.initialized = True
                result = {"serverInfo": {"name": "htmlk-lsp", "version": "0.2.0"},
                          "capabilities": {"positionEncoding": "utf-16",
                                           "textDocumentSync": {"openClose": True, "change": 1},
                                           "completionProvider": {"triggerCharacters": ["<", " "]},
                                           "hoverProvider": True,
                                           "documentFormattingProvider": True,
                                           "codeActionProvider": {"codeActionKinds": ["quickfix"]},
                                           "executeCommandProvider": {
                                               "commands": ["htmlk.describe", "htmlk.explain"]}}}
            elif method == "shutdown":
                self.shutdown_requested = True
                result = None
            elif method == "exit":
                return False
            elif not self.initialized or self.shutdown_requested:
                if is_request:
                    self.send({"jsonrpc": "2.0", "id": request_id,
                               "error": {"code": -32002, "message": "server not initialized or shutting down"}})
                return True
            elif method == "textDocument/didOpen":
                doc = params["textDocument"]
                self.upsert(doc["uri"], doc["version"], doc["text"])
                result = None
            elif method == "textDocument/didChange":
                doc = params["textDocument"]
                changes = params["contentChanges"]
                if len(changes) != 1 or "range" in changes[0]:
                    raise ValueError("only one full-document text change is supported")
                self.upsert(doc["uri"], doc["version"], changes[0]["text"])
                result = None
            elif method == "textDocument/didSave":
                uri = params["textDocument"]["uri"]
                if uri in self.docs:
                    self.validate_doc(uri)
                result = None
            elif method == "textDocument/didClose":
                uri = params["textDocument"]["uri"]
                self.docs.pop(uri, None)
                self.publish(uri, None, [])
                result = None
            elif method == "workspace/didChangeConfiguration":
                settings = params.get("settings", {})
                candidate = settings.get("htmlk", {}).get("target", self.target)
                if candidate not in TARGETS:
                    raise ValueError("htmlk.target must be linux/user/kernel")
                self.target = candidate
                for uri in list(self.docs):
                    self.validate_doc(uri)
                result = None
            elif method == "textDocument/completion":
                result = self.completion(params)
            elif method == "textDocument/hover":
                result = self.hover(params)
            elif method == "textDocument/formatting":
                result = self.formatting(params)
            elif method == "textDocument/codeAction":
                result = self.code_actions(params)
            elif method == "htmlk.explain":
                result = self.explain(params)
            elif method == "workspace/executeCommand":
                result = self.execute_command(params)
            elif method in ("initialized", "$/cancelRequest", "$/setTrace"):
                result = None
            else:
                if is_request:
                    self.send({"jsonrpc": "2.0", "id": request_id,
                               "error": {"code": -32601, "message": "method not found"}})
                return True
            if is_request:
                self.send({"jsonrpc": "2.0", "id": request_id, "result": result})
        except (ValueError, TypeError, KeyError, IndexError, AttributeError,
                RecursionError) as exc:
            if is_request:
                self.send({"jsonrpc": "2.0", "id": request_id,
                           "error": {"code": -32602, "message": str(exc)[:400]}})
            elif method in ("textDocument/didOpen", "textDocument/didChange"):
                # LSP notifications have no response channel. Give the human
                # editor a bounded document-level diagnostic instead of
                # silently dropping a 17th document or unsupported edit.
                document = params.get("textDocument", {})
                uri = document.get("uri")
                if isinstance(uri, str) and 0 < len(uri) <= MAX_URI_LENGTH:
                    version = document.get("version")
                    self.publish(uri, version if isinstance(version, int) else None, [{
                        "range": {"start": {"line": 0, "character": 0},
                                  "end": {"line": 0, "character": 1}},
                        "severity": 1, "source": "htmlk-lsp", "code": "HK900_PROTOCOL",
                        "message": "Document-level editor protocol error: " + str(exc)[:250],
                    }])
        return True

    def serve(self):
        while True:
            try:
                message = recv_message(self.incoming)
            except ProtocolError:
                return 1  # invalid framing: fail closed, never misparse next bytes
            if message is None:
                return 0 if self.shutdown_requested else 1
            if not self.on_message(message):
                return 0 if self.shutdown_requested else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    return Server(sys.stdin.buffer, sys.stdout.buffer).serve()


if __name__ == "__main__":
    raise SystemExit(main())
