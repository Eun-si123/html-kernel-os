# M2-UX5 — HTML Kernel Language Server Protocol

**Status:** PR #109 exact-head CI/Gitleaks PASS and merged. Canonical `htmlk fmt`
formatting and `htmlk explain` guidance are wired into the same server (this
document's "Formatting and fix guidance" section). Generic editor clients still
require user setup; a prepackaged VS Code extension is not shipped.

HTML Kernel Language can now expose its **existing typed compiler** to editors and AI coding agents via a bounded LSP stdio server. This is the same compiler that produces native Linux, kernel and Ring3 code. The language server never compiles an executable, never runs an HTML program and never writes a file.

## Start the server

From the repository root, configure an LSP-capable editor or client to launch:

```sh
python3 scripts/htmlk_lsp.py
```

Use the editor's standard LSP **stdio** transport and associate the relevant `.html` / `.htmlk` files with that client. To select the native Ring3 target, send `initialize` with:

```json
{"initializationOptions":{"target":"user"}}
```

Other targets are `linux` (default) and `kernel`. This project does **not** yet ship a self-installing VS Code extension, so ordinary VS Code requires an LSP client extension or custom integration. Do not paste JSON directly into the process: LSP messages are framed with `Content-Length` headers.

For one-shot agent checks without an editor:

```sh
python3 scripts/htmlk_check.py examples/human-agent-program.html --target user --json
python3 scripts/htmlk_check.py --describe --json
python3 scripts/htmlk.py fmt --check examples/human-agent-program.html
python3 scripts/htmlk.py explain HK101 --json
```

## Supported features

- **Text synchronization:** `didOpen`, `didChange` (full-document only), `didSave`, `didClose`. Each update publishes real compiler diagnostics; closing a document clears them. Obsolete versions are ignored.
- **Accurate errors:** existing `compiler.diagnostics.check` and `compile_html` provide target-specific error codes, messages and hints. Compiler positions are converted from 1-based Unicode columns to zero-based LSP **UTF-16** columns, including emoji preceding errors. Unknown locations are clearly marked document-level instead of pretending to be precise.
- **Completion:** real grammar table names (`CHILDREN`, `ALLOWED`, `REQUIRED`) supply supported tag and attribute names. Cursor prefix matching is lexical only; it does not reimplement syntax validation, promise valid expressions or automatically edit source.
- **Hover:** canonical tag attributes, required attributes and allowed parent tags, without a separate documentation grammar. On a line that carries a published diagnostic, hover instead returns that diagnostic's catalog entry: meaning, the documented fix, its causes, and the `htmlk explain` command and document that carry the verified failing/fixed example.
- **Formatting:** `textDocument/formatting` (see below).
- **Fix guidance:** `textDocument/codeAction` and the `htmlk.explain` request (see below).
- **Agent schema:** `workspace/executeCommand` with `htmlk.describe` returns the exact `--describe --json` schema, and with `htmlk.explain` returns the same version-1 explanation document as `htmlk.py explain --json`. Neither command can execute arbitrary shell commands.

The LSP server currently emits at most **one authoritative compiler error per edit**, without multi-error parser recovery, rename, semantic indexing, code refactoring or a packaged IDE plugin. Editors must explicitly connect an LSP client. LSP success is not proof a program booted.

## Formatting and fix guidance

`textDocument/formatting` is the canonical formatter, not a second layout engine. The handler calls `scripts.htmlk_fmt.format_source`, which is the code behind `htmlk fmt`, and returns its result unchanged:

- **Fail closed.** The document must be accepted by the one canonical front-end and compile for the **active target** (`initializationOptions.target` or `htmlk.target`). A misspelled tag, a bound that no target can satisfy, or an M2 library application that only becomes a program after `htmlk bundle` returns `null`: no edit, no guessed layout, no partial source. That is the same refusal `htmlk fmt` makes without `--fragment`, so editor and terminal cannot disagree.
- **Verified before it is offered.** `format_source` proves the formatted text reparses to the identical typed tree, generates byte-identical C for every accepting target, and is idempotent, before the server builds an edit. A formatter defect is a refusal, not a reformat.
- **Exact full-document edit.** One `TextEdit` with `range` `{start:{line:0,character:0}}` to the document's real UTF-16 end and `newText` the complete canonical source. The end position counts UTF-16 code units, so a document containing an astral character (emoji) is replaced exactly, not one column short.
- **No-op is explicit.** An already canonical document returns `[]`, not a rewrite of identical text.
- **Stale documents are not formatted.** The server formats the newest text it holds; a late lower-version `didChange` is still ignored, so an edit can never describe a document the editor has already replaced.
- **It never writes.** No file, directory or permission is touched; applying the edit is the editor's action, and `options` (`tabSize`/`insertSpaces`) is intentionally ignored because the canonical layout is fixed and verified, not a style preference.

`textDocument/codeAction` returns one `quickfix` action per **published** diagnostic overlapping the requested range whose code exists in the canonical catalog. The action carries the diagnostic, a title naming the code, and a `htmlk.explain` command with that code as its only argument; it never contains an `edit`, so nothing rewrites source on the user's behalf. Actions are derived from the server's own last `publishDiagnostics` (a client's stale copy is not explained), are capped at 8 per request, and are empty for a document the server does not hold.

The custom request `htmlk.explain` returns the full version-1 explanation document for one code:

```json
{"jsonrpc":"2.0","id":1,"method":"htmlk.explain","params":{"code":"HK101"}}
```

`{"list":true}` returns the catalog listing (`count` plus code, title and category per entry). An unknown code is an `-32602` error with the catalog's own "closest" hint. `workspace/executeCommand` accepts the same thing as `{"command":"htmlk.explain","arguments":["HK101"]}`, which is exactly how an editor runs the code action's command. Every explanation is verified by `tests/test_htmlk_explain.py` against the canonical compiler, so hover text and code actions cannot teach a fix the compiler rejects.

## Boundaries and proof

The server holds at most **16 documents** with **128 KiB UTF-8 bytes** of source each. Incoming LSP frames are limited to **512 KiB**, headers to **4 KiB**, a diagnostic code to 64 characters, hover text to 1600 characters and code actions to 8 per request. Oversized document text yields a document-level `HK301_BOUNDS` diagnostic without retaining the source (formatting then returns `null`, while the code action can still explain that bound); bad/truncated protocol frames terminate the server rather than silently accepting untrusted bytes. Diagnostics are recorded only for documents the server holds, so the recorded set cannot grow past the 16-document bound.

No user-file reads, file creation, compiler invocation via GCC, network access, native code execution, guest boot or second permissive parser occur inside this LSP service. All error semantics come from the original typed compiler, grammar metadata from its canonical tables, layout from the verified formatter and fix text from the verified catalog.

Run the **real subprocess protocol tests**:

```sh
python3 -m unittest tests.test_htmlk_lsp -v
python3 -m unittest discover -s tests -q
```

The tests send genuine Content-Length-framed JSON-RPC to a separate Python LSP process, verifying initialization/shutdown, document lifecycle, error hints, missing exact location, stale edit ordering, target change, completion/hover, emoji UTF-16 positions, malformed frames and input bounds. For the canonical tools they also verify: a full-document edit that reproduces exactly the formatter's bytes when applied with UTF-16 columns; an explicit `[]` no-op; `null` on unparseable source, on source no target compiles and on source the active target rejects while another accepts it; `htmlk.explain` and code actions against the catalog and range; hover on a diagnostic line; that formatting follows the newest document after a stale edit; and that an oversize document is refused without being formatted. This is different from testing a mock handler.

**Not implemented:** standard HTML/DOM execution, browser-hosted native compiler, arbitrary untrusted program sandbox, physical hardware certification, or demonstrated Python-level beginner usability. Actual native execution continues to require the existing Linux/QEMU test paths; M6 physical trials remain separate.
