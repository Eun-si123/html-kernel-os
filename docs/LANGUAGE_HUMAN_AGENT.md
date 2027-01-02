# HTML Kernel Language — one syntax for humans and AI agents

**M2-UX1 merged in PR #103; M2-UX2 one-command CLI and reproducible Ring3 ABI merged in PR #106. M2-UX3 app-friendly root aliases passed actual native QEMU and PR #107 exact-head CI/Gitleaks and merged.**
The same CLI also drives the direct x86-64 backend (Issue #118) with `--native`,
so `check`, `build` and `run` can produce a Linux ELF, a Ring3 `HKEX` image or a
kernel object without generated C; the `--native` section below states the
exact commands, result shape and fail-closed rules.
A useful programming language should be understandable from its source,
provide actionable feedback to a beginner, and give an agent a **stable
machine-readable contract**. A browser-looking demo or a larger list of tags
is not enough. This phase adds only a thin development interface around the
existing checked compiler: no duplicated grammar, no relaxed validation, no
new unsafe runtime path and no invented "standard HTML execution".

## Reading map

This page is the how-to and reference ledger for people and coding agents;
verified state lives in [STATUS.md](STATUS.md), the target matrix in
[TARGET_PARITY.md](TARGET_PARITY.md), and the concise contract in
[M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md).

- **Start:** [A first program](#a-first-program) · [Human-first validation](#human-first-validation) · [Agent-first, versioned diagnostic format](#agent-first-versioned-diagnostic-format) · [Safety and honest boundaries](#safety-and-honest-boundaries) · [Complete tag/attribute surface](#complete-tagattribute-surface-and-rejection-boundary-issue-11)
- **CLI and tooling:** [One command for native programs (M2-UX2)](#m2-ux2-one-command-for-real-native-programs-merged-pr-106) · [Starters and one failure contract (M2-UX16)](#m2-ux16-first-run-starters-and-one-failure-contract-merged-pr-165) · [Formatter `htmlk fmt` (M2-UX17)](#m2-ux17-canonical-formatter-htmlk-fmt-merged-pr-170) · [Error catalog `htmlk explain` (M2-UX18)](#m2-ux18-error-catalog-htmlk-explain-issue-104) · [Direct native backend `htmlk --native`](#direct-native-backend-in-the-one-cli-htmlk---native-issues-104--118) · [Pre-flight brief and near-limit hints (M2-UX22)](#m2-ux22-pre-flight-brief-and-near-limit-hints-issue-104-209-210) · [Editor LSP (M2-UX5)](#m2-ux5-editor-lsp-integration-merged-pr-109-canonical-fmt-and-explain-wired-in-by-pr-186)
- **Language features:** [Modules `<import>` and stdlib (M2-UX19)](#m2-ux19-static-file-modules-import-issue-104) · [Flat branch chains (M2-UX20)](#m2-ux20-flat-branch-chains-merged-pr-207) · [`<switch>` and struct members (M2-UX21)](#m2-ux21-expression-power-switch-and-struct-members-merged-pr-216) · [Whole struct values (M2-UX23)](#m2-ux23-whole-struct-values-return-and-copy-merged-pr-252) · [Nested value structs (M2-UX24)](#m2-ux24-nested-value-structs-merged-pr-258) · [Whole nested member values (M2-UX25)](#m2-ux25-a-whole-nested-member-is-one-value-merged-pr-264) · [Real `bool` (M2-UX27)](#m2-ux27-a-real-bool-type-merged-pr-277)
- **Planned or optional:** [Proposed M2 usability work — not shipped](#future-m2-language-usability-work--proposed-not-shipped) · [Optional local type annotations (M2-UX8)](#m2-ux8-optional-local-integer-type-annotations-merged-pr-116) · [Entrypoint block locals (M2-UX9)](#m2-ux9-entrypoint-block-locals-and-hygienic-c-names-merged-pr-117)

## A first program

The same [example](../examples/human-agent-hello.html) is accepted by
**three** existing compiler targets: Linux process, x86-64 kernel, and a
read-only Ring3 HKEX program. Its numeric output is 3, 3, 3, 4294967296.

The targets share one syntax but not one set of limits. The kernel and Ring3
targets keep small fixed structural counts (64-element arrays, 16 arrays, 32
functions, 8 struct slots in up to 16 structs, 64 switch cases, 1,024 AST
nodes). The 64-iteration loop cap, 20,000-step work budget and 16 KiB static
output cap still apply on the ring0 kernel, the browser `/live/` guest and
explicit `build_boot.py --user-untimed-bounded` Ring3 images; since the owner
decision of 2026-12-31 default timed Ring3 (target `user`, bounded by the
kernel's mandatory x2APIC CPU-time limit) lifts them, just as **Linux** does.
Since that decision the **Linux** target behaves like an ordinary
general-purpose language: loops up to 2,147,483,647 iterations or an unbounded
`<while>`, unlimited static output, up to 1,000,000 AST nodes per program,
65,536 functions, arrays and structs, 4,096 struct slots, and real memory
checks (1 GiB of static array storage, a 2 MiB static frame path, a 4 MiB
recursion budget) instead of small counts. `python3 scripts/htmlk.py describe
--brief` prints both columns, and
[M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md#limits) has the full table.

```html
<kernel arch="x86_64">
  <onboot>
    <let name="count" type="u64" value="3"/>
    <repeat times="3">
      <print value="count"/>
    </repeat>
    <print value="4294967296"/>
    <halt/>
  </onboot>
</kernel>
```

This is **HTML-shaped language syntax**, NOT standard browser HTML. The
compiler interprets tags as typed instructions, lowers to freestanding C,
and uses GCC/native linking to obtain real CPU instructions. `<kernel><onboot>` works on all three native targets for grammar reuse, while
Linux and Ring3 programs can also use the `<program><main>` aliases shipped in
M2-UX3 below (the kernel target refuses `<program><main>`). Nor do tags alone remove
systems-programming complexity.

## M2-UX3: write a program, not a kernel (merged PR #107)

Newcomers should not need `<kernel><onboot>` to write a normal Linux
program or an unprivileged Ring3 user app. The same parser now accepts
**optional nonkernel-only aliases** `<program>` (root) and `<main>`
(entrypoint) with the same typed AST, statements and expression rules.

```html
<program>
  <main>
    <let name="count" type="u64" value="3"/>
    <repeat times="3"><print value="count"/></repeat>
    <print value="4294967296"/>
    <halt/>
  </main>
</program>
```

The full [real runnable example](../examples/human-agent-program.html)
also defines a typed `double(x:u64)` function sibling to `<main>`.
It prints `6` three times and `4294967296` once. The original
`<kernel arch="x86_64"><onboot>...</onboot></kernel>` remains accepted
on **all three** target backends, preserving all existing code. For Linux
and Ring3, replacing only the outer aliases yields **byte-for-byte
identical generated C** (same checked typed AST), proved by tests.
For the native kernel backend, `<program>` explicitly **fails before
code generation**, so a user program cannot silently become privileged
code. Mixed `<program><onboot>` / `<kernel><main>`, malformed closing
tags, extra attributes, bad types, oversized repeat bounds and root
architecture are rejected with the same existing diagnostics.

```sh
python3 scripts/htmlk.py check examples/human-agent-program.html --target user --json
python3 scripts/htmlk.py run examples/human-agent-program.html
python3 scripts/htmlk.py build examples/human-agent-program.html --target user --out build/my-app.hke
python3 scripts/test_htmlk_program_main_qemu.py
```

The native QEMU acceptance suite builds a **real** ROMFS HKEX from this
new alias-form HTML, runs it twice in actual CPL3 with six-frame reclamation,
then changes source `count=3` to `count=5`, builds a *different ISO* and
observes a true CPU UART change from three `6` reports to three `10`
reports. Passing grammar tests alone does not establish that real guest
execution happened. The `<program>` and `<main>` tags do **not** mean a
browser interprets ordinary HTML as executable machine code; they are
source-language forms compiled through the same native toolchain.

## M2-UX8: optional local integer type annotations (merged PR #116)

```html
<program>
  <main>
    <let name="count" value="3"/>
    <let name="small" value="u32(count)"/>
    <print value="small + 2"/>
    <halt/>
  </main>
</program>
```

Omit only the `type` attribute of `let`. The existing expression type checker
determines the initializer type: a variable, indexed array element, explicit
conversion or typed function result carries its existing integer type.
Literal-only expressions use the existing expression default (u64, or i64
when the expression contains a negative literal under the current rules).
For example, `-1` infers i64 but `0 - 1` uses u64 wrapping; write the
type or an explicit conversion when signedness or width matters.

The inferred type remains fixed for later assignments. Function parameters,
return types and array element types stay explicit. Boolean locals, string
locals, mixed-width coercion, new scoping rules and dynamic attribute names
are NOT added. Ring3 signed numeric reports are added by M5-F6 (see [proof](M5_HTML_I64_OUTPUT.md)). This is initializer
inference, not whole-program type inference or dynamic typing.

The design is informed by [Rust let inference](https://doc.rust-lang.org/reference/statements.html#let-statements)
and [Go short declarations and default constant types](https://go.dev/ref/spec#Short_variable_declarations),
but retains HTMLK's existing fixed-width literal semantics rather than
copying Rust/Go defaults or introducing a new parser. The existing compiler
metadata automatically marks `type` optional; old explicit declarations
generate the same C as equivalent inferred declarations.

Try [inferred-let.html](../examples/inferred-let.html):

```sh
python3 scripts/htmlk.py run examples/inferred-let.html
python3 -m unittest tests.test_inferred_let -v
python3 scripts/test_inferred_let_qemu.py
```

Local native Linux output is 6, 0. Two kernel boots and two Ring3 ISO boots
(with two app executions each) verify actual native output 6, 0 and edited
source 10, 0 with frame reclamation. Explicit/inferred C equivalence and
negative controls cover all three targets. CI, public browser deployment,
physical hardware and external usability measurements are separate gates.

## M2-UX9: entrypoint block locals and hygienic C names (merged PR #117)

```html
<program>
  <main>
    <let name="total" value="0"/>
    <repeat times="3">
      <let name="increment" value="2"/>
      <set name="total" value="total + increment"/>
    </repeat>
    <print value="total"/>
    <halt/>
  </main>
</program>
```

The snippet above prints 6; the full
[examples/block-locals.html](../examples/block-locals.html) example prints 26,
9 and 12 (one value per line on Linux, verified with `run --native`).
Variables and fixed-size arrays can now be declared
inside entrypoint if/else/repeat/while blocks, as in functions. Each branch
has a separate lexical scope; a loop body initializes its locals again on
each iteration. A new initializer sees existing outer bindings; same-scope
redeclaration and references to expired bindings are errors. `set` updates
the closest visible binding. Zero-trip loops are still statically checked.
See [Rust lexical scopes](https://doc.rust-lang.org/reference/names/scopes.html)
and [Go blocks and scopes](https://go.dev/ref/spec#Declarations_and_scope).
Same-scope shadowing is intentionally not adopted.

The previous C lowering could accidentally shadow compiler internals:
a legal variable named `loop_0` was printed as 10 instead of 12 after two
increment iterations. This was reproduced with the previous Linux compiler.
User variable/parameter C symbols now use a separate `htmlk_v_` namespace,
nested entrypoint locals use generated `htmlk_block_` identifiers, and
function internals retain their existing unique symbols. This intentionally
changes generated-C spelling and hashes; recompile source with the matching
compiler for source-attested HKEX use. Historical browser parity hashes are
not claims about new versions. No source-level name restrictions were added.

Local evidence: Linux GCC O0/O2 UBSan outputs 26/9/12 and modified 30/15/12,
with two kernel QEMU boots and two Ring3 ISO boots (four app runs and frame
reclamation), plus out-of-scope/mixed-type/duplicate-name/report-limit
rejections. Run:

```sh
python3 scripts/htmlk.py run examples/block-locals.html
python3 -m unittest tests.test_entry_block_locals -v
python3 scripts/test_entry_block_qemu.py
```

Existing work/array/output bounds and target privilege checks remain.
This is not dynamic memory allocation, arbitrary-code safety or a claim of
native stack capacity for every allowed program. CI and browser parity for
the new codegen are separate gates.

## Human-first validation

```sh
python3 scripts/htmlk_check.py examples/human-agent-hello.html
python3 scripts/htmlk_check.py examples/human-agent-hello.html --target user
python3 scripts/htmlk_check.py --describe
```

`htmlk_check.py` validates **using the existing real compiler and target
semantic rules**, keeping generated C in memory and writing **no artifact**.
It emits a successful concise status on stdout, or a nonzero status with
file, 1-based line/column where available, source line, caret, diagnostic
code and suggestion. Example: `<prnit>` suggests `<print>`.
No source position is invented for errors where the underlying compiler
does not supply one. Target choice matters: `--target user` has bounded
report and final-print constraints; `--target linux` is the default.

The native Linux compiler and the real Ring3 builder remain **independent
commands** (not simulated by the checker):

```sh
python3 compiler/htmlk.py examples/human-agent-hello.html --target linux --out build/first.c
gcc -std=c11 -O2 build/first.c -o build/first
./build/first
python3 scripts/build_html_user_image.py --source examples/human-agent-hello.html --out build/first.hke
python3 scripts/test_htmlk_human_agent_boot.py
```

The real native QEMU integration test uses a separately compiled HKEX in
ROMFS, sends two guest COM1 `run` requests, observes six `3` reports, two
4294967296 reports, bounded user frame reclamation, then independently
mutates the source from count=3 to count=5 and proves a changed ISO and
changed actual CPU output. **A passing checker is not a boot test.**

## Agent-first, versioned diagnostic format

```sh
python3 scripts/htmlk_check.py --describe --json
python3 scripts/htmlk_check.py examples/human-agent-hello.html --target user --json
python3 scripts/htmlk_check.py - --target linux --json < examples/human-agent-hello.html
```

The `--describe --json` response is generated from the actual grammar
tables `CHILDREN`, `ALLOWED` and `REQUIRED`: accepted tags, parent
contexts, required and allowed attributes, integer types, limits and
target names. `capabilities.privileges` is read from the typed IR's
`compiler/ir.py` `PRIVILEGES` table (per-target `ring`, `abi`, `io`,
`report_budget`, `text_byte_limit`), and `capabilities.print.inside_function_forms`
keeps the `<function>` rule exact: text and numeric `<print>` are refused
there, while Linux allows the raw-`bytes` `<print value="buf" length="n"/>` (and the optional `offset=` slice start).
Other semantic constraints **still require a real compile**;
this schema is discoverability, **not** an exhaustive language-server
definition or a promise that any tag arrangement is valid.

The checker emits **one JSON object on stdout**; failures exit 1 and have
`ok: false`, `schema_version: 1`, `file`, `target`,
`diagnostics: [{severity, code, message, line, column, hint}]`,
`source_sha256`, and `generated_c_sha256: null`. On success the
`diagnostics` array is empty and both SHA-256 fields identify the checked
source and in-memory generated C. `line` and `column` are **null** when
the original compiler does not report a position. The schema is intentionally
small, deterministic and free from prompts, injected code execution,
network calls and private environment values. It is not a language model
control protocol or a tool that edits or executes input by itself.

Agents should: **discover → generate a small file → check → read errors →
edit → check again → build/run in a separately chosen trusted environment**.
Do not generate hundreds of variants until one compiles; do not treat an
OK check as proof the guest booted or that arbitrary code is safe.

## Safety and honest boundaries

- One authoritative typed compiler: `compiler/language.py` and
  `compiler/htmlk.py`; the checker only calls `compile_html`.
- User source is bounded to 128 KiB on kernel/Ring3 and 8 MiB on Linux, input must be UTF-8; checker rejects
  symlink inputs and never writes executable files.
- Current syntax is not browser DOM/JavaScript/CSS, Python compatibility,
  or a mature general-purpose language. Error suggestions do not silently
  fix or execute code.
- QEMU, Chromium v86, compiler object, Linux process, and real hardware
  have **different acceptance gates**. No real-PC or arbitrary-input
  Ring3-sandbox assurance follows from these tests.
- The schema is stable **v1** for this CLI, but the project has not
  published cross-version language compatibility or external beginner
  usability results. Existing M2 grammar and native ABI remain unchanged.

## M2-UX2: one command for real native programs (merged PR #106)

The compiler can now be used from a single, explicit developer entrypoint.
This is **not** a second parser or an interpreter; all program semantics and
native output come from the existing typed language compiler.

```sh
python3 scripts/htmlk.py describe --json
python3 scripts/htmlk.py check examples/human-agent-hello.html --target user --json
python3 scripts/htmlk.py run examples/human-agent-hello.html
python3 scripts/htmlk.py run examples/human-agent-hello.html --json
python3 scripts/htmlk.py build examples/human-agent-hello.html --target linux --out build/first
python3 scripts/htmlk.py build examples/human-agent-hello.html --target user --out build/first.hke
```

The `run` command compiles the real source to native C → ELF via GCC in a
private temporary directory, runs that generated **Linux process** with
closed stdin, a bounded 10-second timeout and maximum 16-KiB captured output;
then removes the generated temporary files. Standard output is native CPU
output. `--json` reports code-generated SHA-256, actual stdout/stderr and
exit code, plus `stdout_b64` (the exact stdout bytes in base64) and the
child's own `elapsed_ms`, `cpu_ms` and `max_rss_kb`. This is **not an
operating-system sandbox**; do not use as an untrusted-code execution service.
`run` does not boot QEMU or execute privileged kernel code. The kernel target
remains handled separately by the real ISO builder. No root permission, host
system disk configuration or external network access is required for the CLI
itself.

The `build --target linux|user` command emits a real executable ELF or a
checked relocation-free HKEX binary, respectively. Existing destinations
are refused by default; `--force` allows explicit replacement, but a
symlink destination is never replaced. The output is committed only after
full successful compilation via a temporary staging file, using an atomic
**no-clobber hard link** for default creation; a concurrent agent writing the
same path gets a controlled error rather than losing its output. A real
concurrent-process test checks that only one writer succeeds. Invalid UTF-8,
large/symlink sources and invalid HTMLK syntax are rejected before output
creation. `check` and `describe` delegate to the earlier checker rather than
implementing a competing grammar. AI agents can use stable `--json` results.

**Important Ring3 ABI distinction:** the prior ROMFS `--user-app-image` path
retains the **legacy** numeric output limit and one-report contract. A new
opt-in ISO build argument `--user-app-html-proof SOURCE.html` works alongside
`--user-app-image image.hke` only: the builder **recompiles a stable snapshot
of SOURCE.html** via the original compiler and requires byte-for-byte
identity with the supplied HKEX before enabling the HTML-only bounded
u64/text/multi-report/exit-status ABI. A missing proof is NEVER interpreted
as permission; mismatched, tampered, symlink, oversized or unsupported proof
inputs fail before an ISO is published. This is a local reproducibility
assertion, **not cryptographic authentication** of third-party binaries or a
security boundary for untrusted programs.

```sh
python3 scripts/build_boot.py --exception-idt --tss-ist \
  --romfs-run-console --user-fault-recover \
  --user-app-image build/first.hke \
  --user-app-html-proof examples/human-agent-hello.html \
  --out build/first.iso
# Boot the ISO via QEMU or the existing browser emulator (not the Linux run command)
python3 scripts/test_htmlk_cli_qemu.py
```

The real QEMU regression boots the exact CLI-built HKEX twice, reclaims
six user frames after each independent run, mutates the HTML from `3` to
`5` and verifies a different HKEX/ISO and changed CPU UART output. A
**negative native boot** proves a prebuilt image WITHOUT proof still fails
under the old syscall limit with a recoverable task error. Additional
fail-closed tests reject wrong source, corrupt image, symlink proof and
mutually incompatible build options. Existing M2/M5 native regressions
remain mandatory; a successful Linux run is not a QEMU boot.

## M2-UX16 first-run starters and one failure contract (merged PR #165)

Merged in PR #165 with `Validate prototype` (full native QEMU suite), `CodeQL`,
`Gitleaks`, `Agent standards integrity` and dependency review green on the
exact PR head and again on newest `main`. The contract below is unchanged by
the merge; actual QEMU guest boots and measured human/agent usability remain
separate gates.

A beginner's first file should already compile, and the command they use most
should not hide where the mistake is. Two gaps are closed without adding a
grammar, parser, interpreter or relaxed check:

```sh
python3 scripts/htmlk.py starters
python3 scripts/htmlk.py starters --json
python3 scripts/htmlk.py new hello --out hello.html
python3 scripts/htmlk.py new --out hello.html        # 'hello' is the default
```

`starters` reports schema-version-1 JSON to agents and a short table to humans:
for each of the seven shipped templates it gives `id`, `title`, `summary`,
`targets`, `path`, `source_bytes`, `source_sha256` and the exact
`expected_values` it prints, so an agent can check a run's output instead of
guessing it. `new` writes the shipped bytes of `examples/starters/<id>.html`
unchanged **after** the canonical compiler accepts that template for every
target it declares; an existing file, an existing symlink and a missing parent
directory are never touched or created, and the written file is re-hashed
against the checked bytes. The human form also prints the exact `check`, `run`
and `build` commands for that file, and states for the kernel template that a
kernel ISO comes from `scripts/build_boot.py`, never from `htmlk.py`.

| template | targets | prints |
| --- | --- | --- |
| `hello` | linux, user | `42` |
| `count` | linux, user | `1 2 3 3` |
| `choose` | linux, user | `82` |
| `total` | linux, user | `12` |
| `helper` | linux, user | `6` |
| `kernel` | kernel, linux, user | `3 3 3 3` |
| `stdlib` | linux, user | `12` |

Every command now reports a failure through **one** version-1 document and
**one** human renderer (`scripts/htmlk_report.py`), so `run`, `build`, `bundle`
and `new` return exactly the `check --json` shape (`schema_version`, `ok`,
`file`, `target`, `source_sha256`, `generated_c_sha256`, `diagnostics`) and the
same `file:line:column` line, source line, caret and hint on a terminal. Before
this, a failing `run` printed `error HK101_TAG: …` with no position while
`check` showed line 3 with a caret for the same source, and its JSON omitted
`file` and the source hash.

Three misuse codes are distinguishable and actionable:

- `HK004_TEMPLATE` — unknown template id, or a shipped template that no longer
  compiles for a declared target. The hint lists the real choices; the
  template is never repaired by loosening compiler validation.
- `HK006_DEST` — the destination already exists (file or symlink) or its
  parent directory is missing. Nothing is replaced and no directory is made.
- `HK310_TOOLCHAIN` — a host tool the generated-C path needs is not
  installed: `gcc` for a Linux executable, plus `ld`, `readelf` and `objcopy`
  for a Ring3 HKEX image. Checking or describing source never needs them, and
  `--native` builds and runs Linux and Ring3 artifacts with no C toolchain at
  all, which the hint says explicitly.

```sh
python3 -m unittest tests.test_htmlk_starters -v
python3 -m unittest tests.test_htmlk_developer_cli -v
python3 scripts/htmlk.py starters --json | python3 -m json.tool
```

Tests compile every shipped template for every declared target, compare the
created file byte for byte with the shipped file, reject existing/symlink/
missing-directory destinations, and (with a host toolchain) run each created
file in real Linux userspace with exactly the declared values and build one
created app as a real Ring3 HKEX. A passing starter check is **not** a QEMU
boot, and none of this is a measured human/agent usability result; the
matched-task studies remain NOT RUN.

## M2-UX17 canonical formatter: `htmlk fmt` (merged PR #170)

Merged in PR #170 with `Validate prototype` (the full native QEMU suite, 464
Python tests), `CodeQL`, `Gitleaks`, `Agent standards integrity` and dependency
review green on the exact PR head and again on the merge commit in `main`.
`htmlk fmt` is one deterministic layout for HTMLK source that provably cannot
change what a program does. It is a layout tool, not a second parser and not a
repair tool: the canonical front-end still decides what is valid, and source
that does not parse is reported with its own position instead of being
rewritten.

```sh
python3 scripts/htmlk.py fmt app.html              # print the canonical source
python3 scripts/htmlk.py fmt --check app.html      # exit 1 if it would change
python3 scripts/htmlk.py fmt --write app.html other.html
python3 scripts/htmlk.py fmt --json --check app.html
python3 scripts/htmlk.py fmt --fragment library-app.html   # parses, not yet a program
```

### Verified before anything is printed or written

1. **Canonical syntax gate.** `compiler.language.parse` (the same front-end
   every target uses) must accept the source. A typo, a misplaced element, a
   DOCTYPE, malformed UTF-8 or oversize input fails closed through the shared
   version-1 diagnostic document, with the compiler's own line/column, source
   line, caret and hint. Nothing is reformatted, guessed at or repaired.
2. **Real program gate.** The source must compile for at least one target
   (`compiler.htmlk.compile_html` for `kernel`, `linux` or `user`); `--target`
   additionally requires the named target. `--fragment` is the single opt-out,
   for an application that only becomes a program after `htmlk bundle` adds its
   function libraries.
3. **Meaning is unchanged.** The formatted text must reparse to the identical
   typed tree - tag, source-tag alias, attribute order and values, `<print>`
   bytes, children - and generate **byte-identical C** for every target that
   accepted the original. The same tree comparison holds for the N0 typed IR.
4. **Idempotency.** Formatting the result again must produce the result.

A formatter that cannot prove all four refuses the file with
`HK008_FMT_EQUIV` and says so is a formatter defect, not a source problem. The
formatted text is computed in memory and compared before a single write, so a
bug can cost a rejected file, never a changed program.

### What the canonical layout is

- Two-space indentation, one element per line, nesting by depth.
- An element with only printed text stays on one line:
  `<print>Hello</print>`; an empty element is written `<tag/>`.
- Attribute order and every attribute value are preserved byte for byte except
  entity spelling: `&`, `<`, `>` and `"` are written `&amp;`, `&lt;`, `&gt;`
  and `&quot;` (the language accepts either spelling), and a literal newline,
  carriage return or tab inside a value becomes `&#10;`, `&#13;`, `&#9;` so an
  element cannot be split across lines.
- `<print>` content is program output and is never re-wrapped, re-indented or
  trimmed; only `&` and `<` are escaped there, so the printed bytes and the
  leading/trailing spaces a program emits stay exactly as written.
- Comments keep their text verbatim; line endings outside `<print>` become LF
  and the file ends with exactly one newline.

It deliberately does **not** sort or rename attributes, shorten long
attribute expressions, reorder statements, normalize expressions, add
comments or decide a semantic style. Aliases keep their spelling: `<program>`,
`<main>` and `<for>` are not rewritten into `<kernel>`, `<onboot>` or
`<repeat>`.

### Modes, contract and exit codes

| command | writes | exit 0 when |
| --- | --- | --- |
| `fmt FILE` | nothing, prints the canonical source | the file is valid |
| `fmt --check FILE...` | nothing, prints a unified diff per file that would change | every file is already canonical |
| `fmt --write FILE...` | each changed file, atomically | no file failed |
| `fmt --json ...` | as above, reports as JSON instead of text | same as the mode used |

A human preview needs exactly one file because standard output can hold one
source; `--json` may preview several, and carries each `formatted` text.

Exit status is `0` for success, `1` for a failing file, a `--check` diff or a
command misuse this tool detects (`HK007_FMT`, `HK008_FMT_EQUIV`,
`HK009_FMT_WRITE`), and `2` for an argument-parser conflict such as
`--check --write`.

`--json` returns one document: `schema_version`, `ok`, `command`, `mode`
(`preview`, `check` or `write`), `files` and `summary`
(`files`, `changed`, `unchanged`, `failed`). `ok` is true only when the command
succeeded, so with `--check` it is false when any file needs formatting. Each
successful entry gives `file`, `target`, `changed`, `targets`,
`source_sha256`, `formatted_sha256`, `source_bytes`, `formatted_bytes`,
`ast_sha256`, `generated_c_sha256_by_target`, `generated_c_verified`,
`fragment`, `semantics_verified`, `idempotent` and `written`, plus the
canonical `formatted` text in preview mode. A failing entry is **exactly** the
`check --json` document (`file`, `target`, `source_sha256`,
`generated_c_sha256`, `diagnostics`), so one parser handles both commands.

### Write safety

- `--write` formats in place through a temporary file and one atomic
  `os.replace`, preserving the file's mode; an unchanged file is not touched.
- A symlink, a directory, a missing file or a file edited after it was read is
  refused (`HK009_FMT_WRITE`): no link is followed, no directory is created, no
  concurrent edit is overwritten.
- All input files are validated before the first write, so one broken file in a
  batch leaves every file as it was. A write that fails after validation (for
  example a read-only file) is reported for that file and the remaining files
  still have their own atomic replacement, so no file is ever half-written.
- Only the files named are considered; `fmt` never walks a directory.

```sh
python3 -m unittest tests.test_htmlk_fmt -v
python3 scripts/htmlk.py fmt --check examples/human-agent-hello.html examples/kernel.html
```

The tests format every shipped example and starter, prove the tree, the typed
IR and the generated C of every accepting target are unchanged, check
idempotency, and exercise `--check`/`--write`/`--json`, the fail-closed paths,
symlink/directory refusal and the batch rule. `examples/libraries-app.html` is
a library application and is reported unless `--fragment` is used. This is
layout evidence only: it is not a QEMU boot, not a native execution proof and
not a measured usability study.

## M2-UX18 error catalog: `htmlk explain` (Issue #104)

A diagnostic code is only useful if the reader knows what to write instead.
`htmlk explain` answers that from one catalog that is checked against the real
tools, for a beginner at a terminal and for an agent reading JSON alike.

```sh
python3 scripts/htmlk.py explain --list            # every code, one line each
python3 scripts/htmlk.py explain HK101_TAG         # one explanation, two examples
python3 scripts/htmlk.py explain HK101             # the numeric prefix also resolves
python3 scripts/htmlk.py explain HK301 --json      # version-1 structured record
```

Each explanation gives the meaning in plain language, the situations that
produce it, the fix, the related codes and the documents, plus a **minimal
failing example and a minimal fixed example**. For a source error both are real
HTMLK programs compiled by the same typed compiler that `check`, `run` and
`build` use, and the entry records the exact `line`, `column` and `hint` the
failing program produces. The failing example is short on purpose: it isolates
one mistake, so the message can only be about that mistake.

| category | codes |
| --- | --- |
| input | `HK002_UTF8`, `HK003_FILE` |
| language | `HK100_COMPILE`, `HK101_TAG`, `HK102_ATTRS`, `HK103_NESTING`, `HK104_ARCH`, `HK105_TEXT`, `HK106_DOCUMENT`, `HK107_COMMENT`, `HK108_CHAIN`, `HK201_EXPR`, `HK202_TYPE`, `HK203_ARRAY_SCALAR`, `HK301_BOUNDS` |
| target | `HK210_USER_TARGET`, `HK211_TARGET`, `HK212_NATIVE_SCOPE`, `HK214_USER_TEXT` |
| tooling | `HK004_TEMPLATE`, `HK005_EXPLAIN`, `HK006_DEST`, `HK007_FMT`, `HK008_FMT_EQUIV`, `HK009_FMT_WRITE`, `HK310_TOOLCHAIN` |
| editor | `HK900_PROTOCOL` |

`HK100_COMPILE` is the deliberate generic code: the compiler rejected the
source but no more specific category matched, so the message and caret name the
rule (a statement after `<halt/>`, an undefined variable, two integer types
mixed without a conversion). A classified failure always uses its own code.

`--json` for one code returns `schema_version`, `ok`, `code`, `title`,
`category`, `severity`, `explain` (`meaning`, `causes`, `fix`, `related`,
`docs`) and `fix_example` (`failing`, `fixed`, `verified_by`). Each example has
a stable key set - `kind`, `description`, `target`, `source`, `bytes_hex`,
`command`, `produces` (`code`, `line`, `column`, `hint`) and `accepts` - with
`null` where a field does not apply. `--list --json` returns
`schema_version`, `ok`, `count` and `codes` (`code`, `title`, `category`,
`has_source_example`).

An unknown code is a tooling misuse, not a source error: it is reported as
`HK005_EXPLAIN` through the same version-1 failure document every other
command uses, with the closest codes in the hint. `explain` never compiles,
builds, runs or writes anything, so it is safe on a machine with no toolchain
and never changes a file.

### How the examples stay true

`tests/test_htmlk_explain.py` is the gate, and CI runs it on every change. For
every documented code it

1. reproduces the failing example and requires **that** code, line, column and
   hint (a raw-bytes, command or editor-protocol example is driven through the
   same CLI or LSP subprocess);
2. accepts the fixed example with the same tool, or requires the fixed example
   to compile cleanly for its declared target;
3. scans `compiler/` and `scripts/` for `HK###` literals and requires every one
   of them to be explained, so a new diagnostic cannot ship undocumented.

A code without an explanation, an example whose position drifts, or a hint that
no longer matches `compiler/diagnostics.py` fails the suite instead of teaching
a wrong fix. `HK104_ARCH` used to share one message with a duplicate-root
rejection and was therefore unreachable; the parser now names the unsupported
`arch` at the root element, so the diagnostic, its hint and this explanation
agree.

### The `HK310_TOOLCHAIN` explanation now matches `--native` (Issue #104)

PR #194 corrected the hint every failing `run`/`build` prints, but could not
touch the catalog entry, which is in `scripts/htmlk_explain.py`. That entry has
now caught up with the backend it describes: it says the **generated-C** path is
the one that needs `gcc` (and `ld`/`readelf`/`objcopy` for a Ring3 HKEX image),
that `--native` builds and runs `linux` and `user` artifacts with no host
toolchain at all, and that a `--native --target kernel` object still becomes an
ISO only through `scripts/build_boot.py`, whose `gcc`/`ld`/`readelf`/`xorriso`
step does need the toolchain.

Two gates keep that true. A command example can now record the hint it really
produces (`produces.hint`), and the verifier compares it with the live
diagnostic, so the explanation quotes the tool instead of paraphrasing it. The
fixed example is the escape the hint names: the same `PATH=/nonexistent` that
produces `HK310_TOOLCHAIN` must run `run hello.html --native` and print `42`,
which makes "no C toolchain needed" a checked claim rather than a sentence.
`explain` itself still compiles, builds and writes nothing.

```sh
python3 -m unittest tests.test_htmlk_explain -v
python3 scripts/htmlk.py explain --list --json | python3 -m json.tool
```

This is documentation and tooling evidence: it adds no grammar, executes no
program and is not a measured usability study.

## Direct native backend in the one CLI: `htmlk --native` (Issues #104 / #118)

The unified CLI can drive the **direct x86-64 backend**
(`compiler/native_x86.py`, Issue #118 N2/N3/N4) instead of the generated-C path.
`--native` is accepted by `check`, `build` and `run`; every other command
refuses it with the argument-parser misuse status `2` instead of ignoring it.

```sh
python3 scripts/htmlk.py check app.html --native --target user     # would the Ring3 packager accept it?
python3 scripts/htmlk.py run   app.html --native                   # real machine code, real Linux process
python3 scripts/htmlk.py build app.html --native --out app         # static ELF64 executable
python3 scripts/htmlk.py build app.html --native --target user  --out app.hke
python3 scripts/htmlk.py build app.html --native --target kernel --out app.o
python3 scripts/htmlk.py build app.html --native --target kernel --qemu-test-exit --out app-test.o
```

| `--target` | artifact | encoded by | executed by `htmlk` |
| --- | --- | --- | --- |
| `linux` (default) | static ELF64 executable: one R+X `PT_LOAD`, `PT_NOTE` attestation | this repository, byte by byte | `run --native` only |
| `user` | `HKEX` image: 32-byte header + one ≤4 KiB position-independent code page | this repository, byte by byte | never; the kernel's CPL3 loader loads it |
| `kernel` | relocatable ELF64 object defining `kernel_main` | this repository, byte by byte | never; a boot image needs `scripts/build_boot.py` |

No C source is produced and no C compiler, assembler or linker is invoked on
the HTMLK code for any of the three targets. `--qemu-test-exit` mirrors
`scripts/build_boot.py --test-exit` by additionally writing QEMU's
isa-debug-exit port (0x10 success, 0x11/0x12 fault), and is refused outside
`--native --target kernel`. A `kernel` build **without** `--native` keeps the
old refusal — `htmlk` never creates an ISO and never boots a privileged kernel
— while `--native --target kernel` writes only the object that
`scripts/build_boot.py --kernel-native` links, and the HKEX from
`--native --target user` is the exact byte image
`scripts/build_boot.py --user-app-native-proof` regenerates before it grants
the HTML user syscall ABI.

That link step is the boundary of the no-toolchain claim, and the CLI says so
in its `--native` help: `linux` and `user` artifacts are built and run with no
host toolchain, but a bootable ISO around a kernel object is still a
`scripts/build_boot.py` build, which compiles `boot/` with `gcc` (driving `ld`),
inspects the result with `readelf` and packs the image with `xorriso`. A
machine with no C toolchain therefore hits `HK310_TOOLCHAIN` when it asks
`build_boot.py` for an ISO, even though the kernel object itself was written
byte by byte here.

### One result shape, whichever code generator ran

`build` and `run` now report the same keys on both paths, so an agent does not
branch on the backend to read a result: `schema_version`, `ok`, `target` and,
on `build`, `artifact`, `bytes`, `sha256`; on `run`, `exit_code`, `stdout`,
`stderr`. `run` also reports the run itself: `stdout_b64` is standard base64
of the exact stdout bytes, so binary output survives the JSON round trip
(`stdout` stays the lossy UTF-8 decode, as `stderr` does); `elapsed_ms` is the
child's wall time from spawn to reap and `cpu_ms` its user+system CPU time
(both rounded to 0.001 ms); `max_rss_kb` is its own peak resident set in KiB,
sampled from `/proc/<pid>/status` `VmHWM` after it has exec'd — `null` when
the program finished before the first post-exec sample, because Linux counts
the forked parent's pages in a child's `ru_maxrss` and that number is not the
program's. Both add `codegen` (`native` or `generated-c`), `backend` (the
direct backend id, `null` on the C path) and `generated_c_sha256` (`null`
whenever no C was generated — an explicit `null`, not a missing key). `native`
carries what
identifies the exact image: `source_sha256`, `artifact_sha256`, `bytes`,
`backend`, plus `entry`/`text_bytes`/`data_bytes` for Linux,
`code_bytes`/`code_checksum` (FNV-1a) for HKEX, and
`text_bytes`/`rodata_bytes`/`relocations`/`entry_symbol`/`test_exit` for the
kernel object. `check --native` returns those same facts without writing
anything, and its `native` record is exactly the one the matching build
reports, so "checked" predicts the bytes.

### Fail-closed, never a quiet fallback

- A source the canonical front end accepts but the packager cannot encode is a
  normal version-1 failure (`ok: false`, the compiler's own message, no
  artifact). For example eight 64-element `u64` arrays fit the generated-C
  Ring3 image but need more than the single 4 KiB user stack page the native
  packager must respect, and the diagnostic names that limit.
- `--native` never retries through C: the direct path needs no `gcc`, `ld` or
  `readelf`, so a machine without a C toolchain can still check, build and run
  real programs. `HK310_TOOLCHAIN` belongs to the generated-C path only.
- Destination rules are unchanged: an existing file needs `--force`, a symlink
  is never replaced, and nothing is published unless the whole build succeeded.

```sh
python3 -m unittest tests.test_htmlk_developer_cli -v
```

The CLI tests run every `--native` case with a stand-in `PATH` whose `gcc`,
`ld`, `readelf`, `objdump` and `as` fail and record a marker, so a passing
native test also proves the C path was not used and the failing one proves no C
retry happened. They execute the built Linux ELF, compare the HKEX bytes with
`compiler/native_x86.py --target user`, and read the ELF header of the kernel
object instead of executing it. A native Linux run is **not** a QEMU boot, an
HKEX image is **not** a CPL3 execution and a kernel object is **not** a Limine
ISO: those remain the existing QEMU and `build_boot.py` gates, and physical
hardware is still NOT RUN.

## M2-UX19 static file modules: `<import>` (Issue #104)

A program can be composed from several files without a second parser, a build
file or a package manager. An import is resolved **before** parsing, so the one
canonical front end still sees one document, produces one typed tree and emits
the same artifact the single-file program would.

```html
<!-- examples/modules/app.html -->
<kernel arch="x86_64">
  <import path="./lib/math.html"/>
  <onboot>
    <print value="sum_squares(3, 4)"/>
    <print value="offset(9)"/>
    <halt/>
  </onboot>
</kernel>
```

```html
<!-- examples/modules/lib/math.html: a module is a function fragment -->
<import path="./consts.html"/>
<function name="square" params="x:u64" returns="u64">
  <return value="x * x"/>
</function>
<function name="sum_squares" params="x:u64,y:u64" returns="u64">
  <return value="square(x) + square(y)"/>
</function>
<function name="offset" params="x:u64" returns="u64">
  <return value="x + base(0)"/>
</function>
```

```sh
python3 scripts/htmlk.py check examples/modules/app.html --json   # ok + resolved module files
python3 scripts/htmlk.py run   examples/modules/app.html --native # prints 25 then 109
python3 scripts/htmlk.py build examples/modules/app.html --native --target user --out app.hke
python3 scripts/htmlk.py check examples/modules/lib/math.html      # a module alone is checked as a fragment
python3 scripts/htmlk.py fmt --check examples/modules/app.html     # imports stay where the author wrote them
python3 scripts/htmlk.py explain HK231_CYCLE                       # every module code has a fixed example
```

Rules an agent can rely on without reading the resolver:

- **One declaration shape.** `<import path="./lib/math.html"/>` is self-closing,
  on one line, and a direct child of the `<kernel>`/`<program>` root. `path` is
  the only attribute. Anywhere else is `HK230_IMPORT`.
- **One module shape.** A module file is a function fragment: `<function>`
  exports plus its own `<import>` declarations, and nothing else — no root, no
  entrypoint, no statement, no `<struct>` and no constant, so a module exports
  scalar functions only. That is the fragment shape `htmlk bundle --library`
  takes, except that a bundled library may not declare `<import>` (bundle
  answers `HK230_IMPORT`): a bundle is already the one file an import would
  compose. Kernel and Ring3 functions take scalars or structs only, never an
  array; on Linux a numeric array can be passed by reference (`params="a:u64[]"`,
  runtime capacity checks, large top-level `.bss` arrays in
  `examples/sort-input.html`), so array work (search, sort, a bitset's words)
  still stays in the program that declares the array or calls its own Linux
  functions, and a module wraps the per-element arithmetic.
- **Bounded, deterministic resolution.** Imports expand in document order, each
  module at most once (a diamond import is fine), nesting at most 32 levels, at
  most 256 module files, composed source within the target's source limit
  (128 KiB on kernel/Ring3, 8 MiB on Linux). A cycle is
  `HK231_CYCLE` and its message shows the actual chain.
- **Confined paths.** Relative to the importing file, `.html`, inside the
  program file's directory. Absolute and home paths, `..` escapes, symlinks,
  directories, missing files and non-UTF-8 bytes are `HK232_PATH`. The loader
  reads only what the declarations name; it never searches, globs or downloads.
  The one exception is a shipped module: `path="@stdlib/<name>.html"` resolves
  against the single `examples/stdlib/` directory beside the compiler, with a
  flat `[A-Za-z0-9_-]+\.html` file name only — no `..`, no subdirectory, no
  other `@` prefix, no symlink and no extension other than `.html` (all
  `HK232_PATH`). Results and diagnostics keep the display name
  `@stdlib/<name>.html` and never expose the absolute path; a source without a
  real file path still cannot import (`HK230_IMPORT`).
- **One namespace.** Module functions and application functions share the one
  function namespace, so a duplicate name is `HK233_SYMBOL` — not a silent
  shadow. Qualified names, versioning and visibility are not implemented.
- **Per-file diagnostics.** `check --json` puts the file that actually failed in
  `file` and reports that file's own line and column, so a caret points into the
  module. The same rule holds for `run`, `build`, `fmt` and every `--native`
  path: each names the failing file with that file's own line, caret and hint,
  and reports `source_sha256` for the application file exactly as `check` does.
  Results also carry `resolved_sha256` and a `modules` list (path,
  SHA-256, bytes, role) whenever imports were resolved; `check` on a module file
  alone reports `kind: "module"`.
- **No file, no import.** An editor buffer, stdin or the browser workbench has
  no directory to resolve against and is refused with `HK230_IMPORT` instead of
  silently compiling a program that ignores its imports.
- **Boot images too.** `scripts/build_boot.py` resolves imports for a module
  `<kernel>` on both kernel paths (`--kernel-native` and generated C) and for a
  module Ring3 `<program>` through `--user-app-html app.html`, so a module
  program goes straight into an ISO; only `--user-app-html-proof` needs one
  self-contained file (bundle it with `htmlk bundle --library ...`).

`python3 -m unittest tests.test_modules -q` is the contract as tests: nested,
repeated and diamond imports, generated C and native code identical to the
single-file program, a diagnostic inside a module, and every refusal above.

### Standard library: `examples/stdlib/`

`examples/stdlib/bits.html` (u64 word bit operations: `bit_word`, `bit_mask`,
`bit_test`, `bit_set`, `bit_clear`, `bit_flip`, `popcount`, `bitset_flags`,
`rotl`, `rotr`), `examples/stdlib/numeric.html` (`min_u`, `max_u`, `min_i`,
`max_i`, `abs_i`, `clamp_u`, `clamp_i`, `div_ceil`, `is_pow2`, `next_pow2`,
`log2_u`, `sat_add_u`, `sat_sub_u`) and `examples/stdlib/bits64.html` (pure
scalar u64/bool helpers on every target: `is_pow2_u64`, `popcount_u64`,
`ctz_u64`, `clz_u64`, `rotl_u64`, `rotr_u64`, `next_pow2_u64`) are ordinary
modules, not a second language. `examples/stdlib/math.html` is a third pure
scalar u64 module every target accepts: `gcd_u64` (Euclidean steps, two per
loop pass so the 64-pass cap covers the u64 worst case of 91 steps),
`lcm_u64` (0 when either operand is 0 or the true lcm exceeds u64, after
dividing by the gcd before multiplying), `isqrt_u64` (floor square root,
built one root bit at a time from a candidate at most 2^32 - 1) and
`mul_mod_u64` ((a * b) mod m by doubling, never forming the product, so
nothing wraps; m must not be 0). Modular exponentiation is not included: a
u64 exponent loop over a u64 multiply loop exceeds the 20,000-step static work
budget still enforced on ring0 `kernel`, the browser `/live/` guest and
explicit `--user-untimed-bounded` images; default Ring3 (bounded by the x2APIC
CPU-time limit) and Linux dropped it on 2026-12-31. `bits64.html` lives in its
own file because
`bits.html` is at the Ring3 4 KiB code-page cap (`prime-flags.html` uses 4038 of
4064 bytes), so extra exports there would push existing Ring3 programs over it.
They name once what the language forces on every caller instead of repeating it:
there is no `u8` and no bit-array type, so a bitset wider than 64 flags is an
array of u64 words and `bit_word(n)`/`bit_mask(n)` carry the `/ 64` and `% 64`
pair; there is no `min`, `max` or `~`-style clamp operator, so `clamp_u`,
`min_u` and `max_u` do; and `popcount` replaces a 64-step loop that every caller
would otherwise write. `examples/stdlib/prime-flags.html` uses both modules for a
128-flag sieve — two words instead of the one word that holds only 64 flags.

Two Linux-only modules take array slices as reference parameters (`a:u64[]`,
`a:i64[]`), so a length above the caller's capacity reaches the runtime bounds
check (exit 66, `HTMLK_ARRAY_BOUNDS`) and the module is refused on kernel/Ring3
with `HK211_TARGET`:

- `examples/stdlib/array.html`: `sum_u64`, `min_i64`, `max_i64`,
  `is_sorted_u64`, `reverse_u64_inplace`, `binary_search_u64`,
  `lower_bound_u64` and `sort_u64_inplace` (void insertion sort into
  non-decreasing order, in place) over `a[0..len)`; the two searches require a
  sorted slice (`is_sorted_u64` checks that precondition and `sort_u64_inplace`
  produces it).
- `examples/stdlib/text.html`: `bytes_eq`, `find_byte`, `find_last_byte`,
  `count_byte`, `is_ascii_digit`, `is_ascii_space`, `to_upper_inplace`,
  `parse_u64`, `find_byte_from` (first index in `buf[start..end)` or -1),
  `parse_u64_range` (strict decimal over a sub-slice into `out[0]`, false on
  empty, non-digit or overflow without touching `out[0]`) and `append_slice`
  (copy `src[sstart..sstart+slen)` to `dst[dpos..]`, returning the new
  position; a slice that would wrap u64 copies nothing and returns
  `18446744073709551615`) over `bytes` slices.
- `examples/stdlib/fmt.html`: `fmt_u64` (write a `u64` as decimal into
  `buf[pos..]`, returning the position after the last digit; `0` is "0", at
  most 20 digits) and `hex_decode` (decode `len` hex digits from
  `src[start..start+len)` into `out[0..len/2)`, returning the byte count or -1
  on odd length, a non-hex character or a wrapping slice).

Each module has a runnable stdin driver beside it (`array-app.html`,
`text-app.html`, `fmt-app.html`, `bits64-app.html`, `math-app.html`), and
`tests/test_stdlib_array.py`, `tests/test_stdlib_text.py`,
`tests/test_stdlib_bits.py` and `tests/test_stdlib_math.py` compare every export
and demo with an independent Python oracle and the direct Linux ELF against
host-gcc generated C. `tests/test_stdlib_fmt_app.py` runs the `fmt-app.html`
routine (key=value ids and hex bytes through `@stdlib/fmt.html` and
`@stdlib/text.html`) on the same two backends and the CLI `check`, `run` and
`run --native`. `tests/test_stdlib_import.py` covers `@stdlib/<name>.html`
resolution, `bundle --library @stdlib/<name>.html`, path-traversal refusals and
the `text.html`/`fmt.html` helpers from a program outside the repository.
`tests/test_stdlib_math.py` also runs its exports as
Ring3 HKEX under Unicorn and checks the generated C for Linux and Ring3 plus
the direct kernel object.

```sh
python3 scripts/htmlk.py run   examples/stdlib/prime-flags.html --native  # 31 1 2 10 15 128 "stdlib ok"
python3 scripts/htmlk.py check examples/stdlib/prime-flags.html --json     # ok + the two resolved modules
python3 scripts/htmlk.py bundle examples/stdlib/library-app.html \
  --library examples/stdlib/bits.html --target user --out build/library-app.html
python3 scripts/htmlk.py bundle app.html --library @stdlib/math.html \
  --target user --out build/app.html
python3 scripts/htmlk.py run   build/library-app.html --native             # 64 1 2 100 "library ok"
```

`examples/stdlib/library-app.html` is the same library with no import, because it
is the app a bundle needs; the bundle is 3368 bytes at this revision, under the
`/live/` editor's 4096-byte input, so that document also compiles in the browser
workbench.

Where a library can live follows from path confinement: a relative module path
must stay inside the program's own directory tree, so a program in
`examples/algorithms/` cannot import `examples/stdlib` by `..`. A saved program
anywhere instead names a shipped module as `@stdlib/<name>.html` (for example
`<import path="@stdlib/math.html"/>`), which resolves only against the one flat
`examples/stdlib/*.html` directory beside the compiler; `@stdlib/../x.html`,
`@stdlib/sub/x.html` and `@other/x.html` are `HK232_PATH`. Programs that bundle
rather than import, and the browser workbench (one in-memory document, no file
system), use `bundle --library` — a local path or `@stdlib/<name>.html` — see
the `library_bundle` row of [TARGET_PARITY.md](TARGET_PARITY.md). A program
bundle refuses `<import>` (`HK230_IMPORT`): bundle it with an import-free
application. `python3 -m unittest tests.test_stdlib -q`
runs every exported function on the direct Linux ELF and as a Ring3 HKEX on the
kernel's page layout, comparing each value with an independently derived one.

## M2-UX20 flat branch chains (merged PR #207)

A multi-way decision no longer needs one indentation level per branch. `<elseif
test="...">` (alias `<elif>`) continues the `<if>` directly before it at the
same level, and one statement-level `<else>` may close the chain:

```html
<if test="score &gt;= 90">
  <print value="4"/>
</if>
<elseif test="score &gt;= 80">
  <print value="3"/>
</elseif>
<else>
  <print value="1"/>
</else>
```

The parser lowers the chain into exactly the statement tree the language
already had (`<if>` … `<else><if>` …), so generated C is **byte-identical** to
the hand-nested spelling for kernel, Linux and Ring3, the typed IR lowers to
the same nested `IfIR`, and every native backend emits what it already emitted.
The nested `<else>` inside `<if>` keeps its old meaning, so existing sources do
not change.

`<elseif>` must directly follow an `</if>`, `</elseif>` or `</elif>` in the
same block, and a statement-level `<else>` closes the branch directly before
it (so `<if>…</if><else>…</else>` and the nested form are the same program).
Every placement mistake is one positioned code, `HK108_CHAIN`, with a fix hint:
`python3 scripts/htmlk.py explain HK108_CHAIN`. Each branch is one
`ast_nodes` element and one `open_elements` level (the nested spelling costs
two), the static work/output estimate still takes the largest branch, and the
target bounds are unchanged: the kernel/Ring3 array, function and node counts,
the 64-iteration, 20,000-step and 16 KiB output caps only on the kernel and
untimed Ring3, and the Linux ceilings. A chain is capped at 4,096 clauses (the
Linux `<switch>` case ceiling, `MAX_ELSEIF_CLAUSES`): the 4,097th clause is
refused while parsing with `HK301_BOUNDS`, before the lowered tree is built
(see [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md#nesting-and-scope-rules)).
`htmlk fmt` keeps both spellings and re-proves the tree, the typed
IR and per-target C before writing.

Local evidence: `tests/test_elseif.py` (22 tests) runs the generated C on a
real host CPU and the direct backend's ELF with identical bytes, compares
generated C against the nested form for all three targets, and covers the
placement/attribute/duplicate-`<else>` refusals, the depth saving of an
eleven-branch chain and the worst-branch output budget. `scripts/test_else.py`
also boots the chain example and a source-mutated copy in its existing real
BIOS QEMU guest, so the kernel target has the same guest evidence as the
nested spelling it lowers to.
[Implementation, lowering and limits](M2_BRANCH_CHAINS.md).
## M2-UX21 expression power: `<switch>` and struct members (merged PR #216)

A decision on one value can be written as one switch instead of a chain of
comparisons, and a declared `<struct>` can now be a function parameter and an
array element:

```html
<switch expr="mode">
  <case value="1">
    <print>one</print>
  </case>
  <case value="2">
    <print>two</print>
  </case>
  <default>
    <print>other</print>
  </default>
</switch>
<function name="area" params="p:Point, scale:i64" returns="i64">
  <set name="p.x" value="p.x * scale"/>
  <return value="p.x * p.y"/>
</function>
<array name="pts" type="Point" length="3"/>
<set name="pts[1].x" value="7"/>
<print value="pts[1].x"/>
```

The parser lowers a `<switch>` while it reads it into the `<if>/<else>` tree the
language already had, so generated C is **byte-identical** to the hand-nested
spelling for kernel, Linux and Ring3, the typed IR lowers to the same `IfIR`
chain, and the direct backend needs no new instruction. A case value is an
integer literal, values are unique after normalisation, at most one `<default>`
closes the switch, and a subject that is not a bare variable or literal is
evaluated once through one temporary `htmlk_switch_N`. Every shape mistake is
one positioned code, `HK110_SWITCH`; `<else>`/`<elseif>` after a switch is
`HK108_CHAIN`, and a case outside a switch is `HK101_TAG`. A `bool` is not a
switch subject (`HK202_TYPE`, with a hint to write the exhaustive
`<if test="flag">…<else>…</else></if>`) and `true`/`false` are not `<case>`
values (`HK110_SWITCH`): switch dispatches on integer literals only.

`params="p:Point"` is a **by-value** struct parameter: the callee owns a copy of
every field slot, exactly as a C struct argument does, so a write inside the
function never changes the caller's variable. `<array type="Point" length="3"/>`
is a fixed-length array of zero-initialised struct values; `pts[i].x` reads one
field and `<set name="pts[i].x">` writes it through the same index rule and
runtime bound guard as a scalar array. A whole element, a field or a number is
never copied into a struct parameter implicitly — each is refused with a message
naming the parameter and the type.

`python3 scripts/htmlk.py run examples/switch-structs-kernel.html --native`
executes the example as a Linux ELF. The call prints 24 and the caller's
`p.x` remains 3. For a Ring3 program, run `htmlk check --native --target user`
before packaging. Each field of every array row and parameter copy takes eight
bytes. `HK212_NATIVE_SCOPE` identifies a code or stack page overflow.
The browser exporter carries local structs, struct parameters, whole struct
values and struct arrays since M2-UX28 (see [TARGET_PARITY.md](TARGET_PARITY.md)).

[Implementation, lowering and limits](M2_SWITCH_STRUCTS.md).

## M2-UX23 whole struct values: return and copy (merged PR #252)

A function can build a struct and hand the value back, and a whole struct value
can be copied without touching its fields:

```html
<function name="make" params="x:i64,y:i64" returns="Point">
  <let name="p" type="Point"/>
  <set name="p.x" value="x"/>
  <set name="p.y" value="y"/>
  <return value="p"/>
</function>
<let name="a" type="Point" value="make(i64(3), i64(4))"/>
<let name="b" type="Point" value="a"/>
<let name="c" type="Point" value="b"/>
<array name="pts" type="Point" length="2"/>
<set name="pts[0]" value="a"/>
<let name="t" type="Point" value="pts[0]"/>
```

A copy source is a struct variable, a struct array element or a call that
returns that struct; the copy owns its own slots, so writing `b.x` afterwards
never changes `a`. A field or a number is never copied implicitly, and a struct
is still never a number: `p + 1`, `u64(p)`, `f(p)` for an integer parameter and
an ordering test (`p &lt; q`) are each one positioned refusal naming the rule.
Two values of one declared struct type compare with `==` and `!=` (M2-UX26), and
a struct-returning call is one value of that type, so `f(make(...))` passes it
straight into a struct parameter. The generated C
copies the canonical aggregate (`struct htmlk_struct_Point`), and since M2-UX28
the typed IR, the direct N2/N3/N4 backends and the browser backend carry the same
value as one block of 8-byte slots, so Linux, kernel, Ring3 and `/live/` all run
it: check the direct path with `htmlk check --native`. A runnable whole program is
[examples/user-programs/html-struct-values-report.html](../examples/user-programs/html-struct-values-report.html),
which prints `7`, `7`, `14`, `1`, `struct values`.

[Struct equality](M2_STRUCT_EQUALITY.md) ·
[Implementation, limits and the one gap](M2_LANGUAGE_CONTRACT.md).

## M2-UX24 nested value structs (merged PR #258)

A declared `<struct>` can be a `<field>` type, so a value type composes by value:

```html
<struct name="Rect">
  <field name="tl" type="Point"/>
  <field name="br" type="Point"/>
</struct>
<struct name="Point">
  <field name="x" type="i64"/>
  <field name="y" type="i64"/>
</struct>
<let name="r" type="Rect"/>
<set name="r.br.x" value="i64(8)"/>
<print value="r.br.x - r.tl.x"/>
<array name="rects" type="Rect" length="3"/>
<set name="rects[i].br.x" value="i64(20)"/>
```

- The member type is resolved after the whole document is read, so a struct may
  be declared after the one that nests it.
- Access writes the whole member path: `r.tl.x`, `pts[i].tl.x`,
  `<set name="r.tl.x" value="..."/>`. It always ends at **one integer field**.
- The nesting is flattened once to one 8-byte slot per integer field, named by
  its dotted path, and every backend reads that one table: generated C
  (`htmlk_f_tl__x`), the typed IR, the direct N2/N3/N4 machine code and the
  browser `/live/` backend. Limits: 8 slots after expansion, 4 levels
  deep, 16 structs on kernel/Ring3; 4,096 slots, 32 levels, 65,536 structs on
  Linux (since 2026-12-31).
- A member of an undeclared struct, a struct that contains itself, a path that
  walks through an integer field and two paths that flatten to one slot name are
  positioned compile errors. A whole **nested** member value (`r.tl`) is one
  more value form — see M2-UX25 below.

```sh
python3 scripts/htmlk.py run examples/nested-structs-kernel.html          # generated C
python3 scripts/htmlk.py run examples/nested-structs-kernel.html --native # direct ELF
```

[Implementation, refusals and evidence](M2_NESTED_STRUCTS.md).

## M2-UX25 a whole nested member is one value (merged PR #264)

A nested member named by its path is a value of its declared struct type, so a
part of a composed value can be read, passed, returned and written whole:

```html
<let name="p" type="Point" value="r.tl"/>   <!-- read one member as a value -->
<print value="sum(r.br)"/>                  <!-- pass one to a struct parameter -->
<set name="r.tl" value="r.br"/>             <!-- write one member whole -->
<set name="rects[i].br" value="p"/>         <!-- one checked index, one copy -->
<return value="r.tl"/>                      <!-- return one by value -->
```

- A source is a struct variable, a struct array element, a call that returns the
  struct, or another whole nested member, at any accepted depth (`bx.lo.tl`).
- Generated C carries it with one `static inline` gather helper (member slots →
  value) and one scatter helper (value → member slots) per nested member, built
  from the same flattened slot table every backend reads. A member is never a C
  sub-object, the copy names its parent lvalue once (so one bounds guard), and
  value semantics hold in both directions.
- The typed IR, the direct N2/N3/N4 machine code and the browser carry the same
  member as one run of slots under that member path since M2-UX28, so a nested
  value needs no C backend anywhere.

```sh
python3 -m unittest tests.test_nested_struct_values -v
```

[Forms, lowering, refusals and evidence](M2_NESTED_STRUCTS.md#m2-ux25--a-whole-nested-member-is-one-value).

## M2-UX27 a real `bool` type (merged PR #277)

A comparison already produced a condition; it can now be *stored*, passed,
returned and read as one value of its own declared type instead of being
rewritten as a 0/1 number by hand:

```html
<let name="n" value="7"/>
<let name="big" type="bool" value="n &gt; 3"/>   <!-- a comparison is one bool -->
<set name="big" value="false"/>                 <!-- assign a literal or a condition -->
<if test="big"><print value="1"/></if>          <!-- read it as a condition -->
<while test="not big" max="4">...</while>       <!-- and/or/not, == and != work too -->
```

- The declaration surfaces are the ones the integer types already use:
  `<let type="bool">`, `<set>`, `params="ok:bool"`, `returns="bool"` and
  `<field type="bool">` (read `p.ok`, write `<set name="p.ok" value="..."/>`, a
  struct array element included). The literals are `true` and `false`, and both
  are reserved words, so they can no longer name a binding.
- Two flags compare with `==` and `!=` only (a condition has no order), and a
  comparison result and a stored flag are the same kind of value, so
  `<let name="b" type="bool" value="a == c"/>` and `test="b"` agree.
- A bool is a condition, **not a number**, and every numeric use is refused by
  name with `HK202_TYPE` and a repair hint rather than converted quietly:
  `print value="flag"`, arithmetic/bitwise operators, ordering (`<`), a numeric
  conversion (`u64(flag)`), a number where a bool belongs, and a bool array
  element type. `<let name="flag" value="a == b"/>` (no declared type) still
  refuses, and its hint now names `type="bool"` before the 0/1 recipe.
- One representation on every backend: a bool is one canonical 8-byte slot
  holding 1 (true) or 0 (false) — the slot a struct field already uses — so the
  generated C prints `uint64_t`/`UINT64_C(1)`, the typed IR carries `Type.BOOL`,
  the direct x86-64 backend and the browser HKEX lower the very same IR. The
  same source prints the same bytes through generated C, the direct ELF and the
  browser-built HKEX, and `compiler/native_x86.py` needed no change.

```sh
python3 -m unittest tests.test_bool_type -v
```

## M2-UX22 pre-flight brief and near-limit hints (Issue #104, #209, #210)

The error catalog explains a code *after* a refusal. The recorded agent failures in
[AGENT_MEMORY.md](AGENT_MEMORY.md) were first-attempt failures: the writer had not been
told the array, loop, step and boolean boundaries, so the first refusal it saw was
`array length must be a decimal integer between 1 and 64` with no hint at all. Two
additions answer that, and neither changes the language:

```sh
python3 scripts/htmlk.py describe --brief        # one screen: limits, boundary, 4 patterns
python3 scripts/htmlk.py describe --brief --json # the same sheet as version-1 JSON
```

- The sheet states the compiler's own constants (64-element arrays, 16 arrays,
  64-iteration loops, 20 000 estimated steps, 16 384 output bytes, the Linux
  ceilings beside them, the four integer types plus `bool`); the loop, step and
  output caps are enforced only on the kernel and untimed Ring3 (the browser
  `/live/` guest and `--user-untimed-bounded` images) and lifted on default
  timed Ring3 and Linux. It also gives the condition/not-a-number boundary, the
  three entrypoints and four patterns that `tests/test_agent_diagnostics.py`
  compiles **and runs**: an array with a bounded `<for>`, a flag from a
  comparison, a two-word bitset for 128 flags, and a `<function>` helper called
  with an argument.
- Near-limit refusals now name the request against the limit
  (`array length must be a decimal integer between 1 and 64 (got '101')`,
  `for … at most 64 iterations (from=2 to=100 spans 99, 35 over the limit)`) and carry
  `HK301_BOUNDS` with the headroom and a concrete alternative (two u64 words for 128
  flags, two bounded loops for a longer range).
- A comparison stored or printed is `HK202_TYPE` whose hint offers both repairs:
  `<let name="flag" type="bool" value="x > 3"/>` (one stored condition, M2-UX27) and
  the `<let flag 0>` / `<if><set flag 1>` recipe — instead of `HK100_COMPILE` with no
  hint.

What it is **not**: the brief is a summary of constants the compiler already enforces,
not a relaxed grammar; it cannot prove a program correct, and the five-language pilot in
[AGENT_LANGUAGE_COMPARISON.md](AGENT_LANGUAGE_COMPARISON.md) shows that a small model
can ignore the sheet and the hints entirely.

## Future M2 language usability work — proposed, NOT shipped

**Packaged IDE extensions and richer diagnostics:** M2-UX5 already supplies
real compiler-backed LSP completion/hints, but syntax highlighting, tag-pair
navigation, workspace indexing and self-installing client extensions are still
not implemented. These should reuse the existing typed compiler rather than
introducing a permissive duplicate language parser.

**True browser-native executable compilation (tracked in Issue #112):** M2-UX7-A
locally implements an actual original-Python-compiler-to-C step inside a
Pyodide Web Worker, with byte-for-byte native CPython C SHA parity, while
M2-UX4's existing verified tools produce the executable ISO **locally**.
The site must NOT claim direct source execution until a browser-side x86
linker produces a NEW HKEX/ISO and real guest CPU output independently changes
with the edited source. JavaScript-computed demo output does not count.
[WebAssembly compiler's actual first-stage evidence](M2_BROWSER_COMPILER_C.md).

**Second native compiler backend — experimental:** M2-UX7-B1 now proves canonical
HTMLK source can generate source-matched TinyCC x86-64 HKEX images and execute
as guarded Ring3 in QEMU, including text, repeated values and full u64. It is
an optional Linux toolchain, **not** TCC running inside the browser. See
[exact provenance and limitations](M2_TCC_NATIVE_PROOF.md).

**Reusable libraries and safe APIs:** explicit `<import>` composition of
function modules now exists in a bounded static form
([M2-UX19](#m2-ux19-static-file-modules-import-issue-104)); versioned
libraries, a package registry, qualified names, separate compilation and
explicit permissions/unsafe boundaries remain OPEN, with positive and negative
conformance tests required before shipping.

**Measured human/agent usability:** the fixed-task, five-language model pilot
that records first-attempt compile success, functional correctness, repair rounds,
tokens and time now exists ([pilot report](AGENT_LANGUAGE_COMPARISON.md)), but it
ran one 0.5B local model on six tasks with one trial per cell: it cannot rank the
languages and is not a beginner study. Real user studies are **NOT RUN**. Do not
claim Python-level ease or C++/Rust performance parity without measurements.

Canonical language semantics: [M2 language contract](M2_LANGUAGE_CONTRACT.md);
design trade-offs: [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md);
observable milestone gates: [ROADMAP.md](ROADMAP.md).

## Complete tag/attribute surface and rejection boundary (Issue #11)

The full supported tag/attribute table, character-reference behavior, nesting
rules, limits and the diagnostic for every tested rejection category are in
[syntax surface and rejection boundary](M2_SYNTAX_BOUNDARY.md). That page is
derived from the compiler tables and is checked against
`python3 scripts/htmlk_check.py --describe --json` by
`tests/test_compiler_semantics.py`, so a new tag or attribute that is not
documented and exercised fails the test suite.

## M2-UX5 editor LSP integration (merged PR #109; canonical `fmt` and `explain` wired in by PR #186)

`scripts/htmlk_lsp.py` exposes bounded standard stdio LSP diagnostics using the existing typed compiler and real grammar tables. Editors receive UTF-16-safe positions, typo hints, attribute/tag completion, hover and the `htmlk.describe` schema for agents. Merged PR #186 adds the canonical tools without a second implementation: `textDocument/formatting` returns one full-document edit produced by `scripts.htmlk_fmt.format_source` (typed tree, per-target generated C and idempotence re-proved before the edit exists), a diagnostic's `textDocument/codeAction` and hover return the `htmlk explain` catalog's meaning and fix, and the `htmlk.explain` request returns the version-1 explanation document. The server still never builds or runs executable code and ships no packaged IDE plugin. [Protocol/setup/evidence](M2_LANGUAGE_LSP.md).
