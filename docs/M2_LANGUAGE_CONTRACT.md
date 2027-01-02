# M2 HTML Kernel language — implemented subset (2026-11-23)

**Status:** canonical typed frontend compiling to **generated C** (differential oracle) and **direct x86-64 backends** (Linux ELF `N2`, Ring 3 HKEX `N3`, kernel ELF64 `N4`), plus browser `/live/` (`Pyodide` + `x86.mjs`); see [TARGET_PARITY.md](TARGET_PARITY.md). Existing M1/M2 baseline verified by CI, pure user-defined function extension verified locally and in GitHub CI on x86-64 QEMU BIOS and Linux, plus one Chromium browser run. Overall M2 remains **IN PROGRESS**: typed u32/u64/i32/i64 variables and functions, a declared `bool` condition type (M2-UX27), safe fixed-width arithmetic, bitwise unsigned operations, scoped locals, if/else, bounded loops with break/continue, checked fixed-size local arrays and a bounded **static file module** system (`<import>`) work, and the same typed source also compiles to a separate Ring 3 user program with bounded numeric or printable-ASCII reports (M5-F1/F2/F3); recursion is limited to Linux's bounded `max_depth` calls (4 MiB stack budget, exit 68 `HTMLK_STACK_OVERFLOW`); elsewhere recursion, safe memory APIs, dynamic input and wider diagnostics remain unimplemented. See [STATUS.md](STATUS.md) for current CI evidence.

This is an **HTML-shaped programming language**, not general HTML. Build-time Python parses and validates a small grammar; it never evaluates source expressions as Python code.

## Runnable example

Ten runnable M2 examples are [math-kernel.html](../examples/math-kernel.html), [functions-kernel.html](../examples/functions-kernel.html), [scoped-functions-kernel.html](../examples/scoped-functions-kernel.html), [else-kernel.html](../examples/else-kernel.html), [u32-kernel.html](../examples/u32-kernel.html), [signed-bits-kernel.html](../examples/signed-bits-kernel.html) [while-kernel.html](../examples/while-kernel.html) [division-kernel.html](../examples/division-kernel.html) [array-kernel.html](../examples/array-kernel.html) and [m2-exercises-kernel.html](../examples/m2-exercises-kernel.html).

~~~html
<kernel arch="x86_64">
  <onboot>
    <let name="score" type="u64" value="2 + 3 * 4"/>
    <repeat times="3">
      <print value="score"/>
      <set name="score" value="score + 2"/>
    </repeat>
    <if test="score == 20"><print>condition PASS</print></if>
    <halt/>
  </onboot>
</kernel>
~~~

The example prints 14, 16, 18 and "condition PASS" in actual QEMU boot. The full fixture also prints unsigned wraparound 0 minus 1 as 18446744073709551615.

## Implemented contracts (first slice)

- **Root:** one kernel element with optional arch=x86_64 attribute and exactly one onboot.
- **Text:** print literal UTF-8 content emits a newline to QEMU debugcon and COM1.
- **Numeric output:** `<print value="..."/>` prints unsigned u32/u64 and signed i32/i64 in decimal with a newline, including the full i64 minimum `-9223372036854775808`; literals default to unsigned u64 unless negative, which defaults to signed i64. Combining a value attribute with text is invalid.
- **Variables and scopes:** onboot/main and functions support typed `let` and `set` for all four fixed-width integer types. M2-UX9 extends entrypoint declarations to nested blocks. Each `if`/ `else` branch or `repeat`/ `while` body opens a separate lexical scope; locals disappear when that scope ends. Inner scopes may shadow outer names; `set` updates the nearest visible binding. Redeclaring a name in the same scope, accessing an out-of-scope name, or reading an undeclared variable fails at compile time. Parameters start in function scope.
- **Optional local type annotation (M2-UX8 development):** `<let name="count" value="3"/>` uses the existing expression type result. The type is fixed at declaration; explicit types and conversions remain supported. See [initializer inference rules](LANGUAGE_HUMAN_AGENT.md#m2-ux8-optional-local-integer-type-annotations-merged-pr-116).
- **Integer expressions:** supported exact-width types are unsigned `u32`, `u64` and signed `i32`, `i64` with normal two's-complement signed ranges. Addition, subtraction, multiplication and unary signed minus **wrap modulo 2^width**, then interpret the resulting bit pattern using the declared signedness. The compiler emits **unsigned intermediate operations plus range-safe signed conversion helpers**, avoiding C signed-overflow undefined behavior. Literal-only expressions adopt an expected declared/parameter/return type; a standalone positive numeric print defaults to u64, a standalone negative one to i64. Out-of-range typed literals fail compilation.
- **Conversions:** different integer widths and signedness cannot mix implicitly, even for comparison/assignment/function calls. Explicit `u32(x)`, `u64(x)`, `i32(x)`, `i64(x)` conversions accept one integer expression and keep the low target-width bits; signed targets interpret that bit pattern in two's complement. Converting negative signed values to unsigned follows modulo-2^width, and same-width unsigned-to-signed conversion uses defined arithmetic rather than out-of-range C casts.
- **Bitwise operations:** `&`, `|`, `^`, unary `~`, `<<`, `>>` are supported **only for u32/u64**; signed operands must explicitly convert. In quoted attributes, raw angle operators and their escaped equivalents are accepted; use `&amp;` to disambiguate ampersands from character references. Shifts are logical; shift counts at least the operand width return zero rather than invoking undefined C shift behavior. Boolean `and`/`or`/`not` remain separate from bitwise operations.
- **Division and remainder (M2 extension):** Integer `/` and `%` work with explicitly matching u32/u64/i32/i64 operands and the established literal-inference rules. Division of signed operands truncates toward zero (not Python floor division), and the remainder has the dividend's sign. `INT_MIN / -1` wraps to `INT_MIN` and its remainder is zero without C signed-overflow UB. An explicitly written zero divisor is a compile error; a computed zero divisor **aborts** deterministically: Linux writes `HTMLK_DIVIDE_BY_ZERO` to stderr and exits 65, while QEMU kernel debugcon/COM1 emits that marker, halts and uses the non-success test-exit code 35. Unbounded source-level error recovery is not provided. `//` remains unsupported to avoid ambiguity with Python floor division. CI/native QEMU/Linux evidence for the extension is tracked separately in [STATUS.md](STATUS.md).
- **Checked local arrays:** fixed-size integer arrays with checked index reads and writes are implemented; see [checked fixed-size arrays](#checked-fixed-size-arrays-m2-extension) below for the exact bounds.
- **Still unsupported:** shifts on signed operands, arbitrary C/Python expressions, unbounded loops outside Linux and unrestricted calls. Slices, pointers and arrays as scalar values remain unsupported. Signed `i32`/`i64` indexes and Linux numeric-array/`bytes` reference parameters are accepted (a negative or out-of-range signed runtime index exits 66 with `HTMLK_ARRAY_BOUNDS`). Passing the same array or `bytes` buffer to two reference parameters, or twice to one call, is accepted and defined: arguments are evaluated left to right and each parameter names the caller's one storage, so a write through one is visible through the other immediately (deterministic parity tests: `tests/test_large_arrays_ref.py`, `tests/test_bytes_ref_params.py`). Only the validated typed function and numeric conversion call forms are accepted.
- **Conditional / else:** `<if test="score &gt; 10">...<else>...</else></if>` tests a comparison. `else` is optional, must be the **final direct child** of `if`, may occur only once and cannot have attributes. When the condition is false, only the else branch executes. Nested `if/else` is supported in onboot and typed functions. Comparisons `==`, `!=`, `<`, `<=`, `>`, `>=` and boolean `and`/`or`/`not` are accepted; in quoted attributes raw angle operators or `&lt;`/`&gt;` are equivalent. Each branch creates its own lexical scope; declarations do not leak between branches. A `return` can be the final statement of either branch, but a final unconditional function return is still required.
- **Repeat/break/continue:** a literal decimal times count from 0 to 64 (Linux: up to 2,147,483,647). Nesting is bounded. `<break/>` exits the nearest enclosing loop and `<continue/>` skips the remainder of the current iteration; both are legal inside nested if/else when an enclosing repeat or bounded while surrounds them. They reject orphan placement and statements unreachable after them in the same function block. Within `onboot`, repeats can print, set and use nested control flow. Functions additionally support lexical locals and early returns. The static work/output budget stays conservative even for early exits.
- **Bounded conditional while (M2 extension):** `<while test="n &lt; 3" max="5">...</while>` evaluates a boolean condition before each iteration and performs at most the integer literal `max` iterations (0..64), regardless of whether the condition remains true. The guard is checked only while iteration capacity remains. The condition may read variables and call typed pure functions; guard checks and function calls count toward worst-case work budgets. `break` and `continue` target the nearest enclosing `repeat` or `while`. Loop bodies create lexical scopes, so inner bindings do not escape. On kernel/Ring3 no unbounded `while` syntax is allowed; on Linux `max=` is optional and a literal loop count may reach 2,147,483,647. Native Linux/QEMU evidence for this extension must come from CI, not from this document.
- **Typed functions:** `<function name="double" params="x:u64" returns="u64"><return value="x * 2"/></function>` remains valid as a sibling of `<onboot>`. A function body may now contain typed local declarations, assignment, nested bounded repetition and conditional branches plus numeric returns. A final unconditional top-level `<return value="..."/>` is **mandatory** (except for `returns="void"`, which ends without one or with a bare `<return/>`); additional early returns may appear as final statements in nested `if`, `else`, `repeat` or bounded `while` blocks. A `returns="void"` function may write the bare `<return/>` (no `value=`) to return early, in generated C, the direct backends and the browser backend; `<return value="..."/>` in a void function and a bare `<return/>` in a value-returning function are refused. Statements following a return in the same block are rejected as unreachable. This conservative rule avoids missing returns on a false branch or zero-trip loop. Functions remain externally side-effect-free: text and numeric `<print>`, hardware access, mutable global state and arbitrary runtime calls are refused inside them; the one output form allowed in a `<function>` is the Linux-only raw-`bytes` `<print value="buf" length="n"/>` (with or without `offset=`).
- **Function limits:** at most 32 functions on kernel/Ring3, 4 typed u32/u64/i32/i64/`bool` positional parameters on kernel/Ring3 and up to 6 on Linux (System V `rdi, rsi, rdx, rcx, r8, r9`), all four integer return types plus `bool` and `returns="void"` (called with `<call value="fn(a, b)"/>`, which may also discard a scalar return, while a struct-returning call stays bound with `<let>`; a void function may return early with a bare `<return/>`), acyclic call-chain depth 8 (Linux: at most 65,536 functions and acyclic depth 4,096, with every frame on the deepest non-recursive path from `<main>` inside a 2 MiB static stack check); direct and mutual recursion are accepted on the Linux target only, bounded in recursion groups (functions that can be active together on one stack) by `max_depth="N"` (default `min(16384, 4194304 // weight)` where `weight` is the group's largest `frame_size`, shared 4 MiB stack budget, overflow flushes stdout and exits 68 with `HTMLK_STACK_OVERFLOW`); kernel and Ring3 keep refusing cycles. Expanded function work counts toward the 20,000-step program limit on kernel/Ring3; Linux lifts that budget. Invalid signatures, arities, unknown functions and non-number arguments are rejected.
- **Bool (M2-UX27):** `bool` is a declared condition type beside the four integer types. `type="bool"`, `params="ok:bool"`, `returns="bool"` and `<field type="bool">` are accepted, the literals are `true` and `false` (both reserved words), a comparison is one `bool` value, and a stored flag is read in `test=...`, combined with `and`/`or`/`not` and compared with another flag using `==`/`!=` only. One canonical 8-byte slot holds 1 or 0 — the slot a struct field already uses — so generated C, the typed IR, the direct x86-64 backend and the browser print the same bytes from the same source. A bool is **not a number**: `<print value="flag"/>`, arithmetic/bitwise operators, ordering, `u64(flag)`-style conversions, a numeric literal where a bool belongs and `type="bool"` on `<array>` are refused as `HK202_TYPE` with a repair hint. `tests/test_bool_type.py` pins the four-backend parity and every refusal. A bool is not a `<switch>` subject and `true`/`false` are not `<case>` values: switch dispatches on integer literals only, so a two-outcome flag branch is the exhaustive `<if test="flag">...<else>...</else></if>` (`HK202_TYPE` / `HK110_SWITCH`, each with a hint naming that form).
- **Halt:** optional final top-level halt; no statements may follow a top-level halt. On Linux a final top-level `<halt code="N"/>` with a decimal integer literal `N` in 0..255 flushes buffered stdout first and exits with `N` (or `1` when that stdout write fails). Linux also accepts `<halt/>`/`<halt code="..."/>` inside `<if>`/`<else>`, `<while>`, `<repeat>`, `<for>`, `<switch>` cases and `<function>` bodies for early exit; a non-literal `code="expr"` is a canonical `u64` expression (cast `u32` with `u64(x)`) whose evaluated value exits with its low 8 bits (`v mod 256`), while a constant literal expression outside 0..255 is rejected at compile time. The Ring3 `user` target keeps its top-level final literal `<halt code="N"/>` that reports `N` to the kernel, and the kernel target refuses `code=` with `HK211_TARGET`.
- **Linux output and input:** `<print>` accepts `stream="stdout|stderr"` (default `"stdout"`) on text, numeric and raw `bytes` prints; `stream="stderr"` flushes buffered stdout first so interleaved stdout/stderr bytes match between generated C and the direct x86-64 backend, and kernel/Ring3 refuse `stream="stderr"` with `HK211_TARGET`. On Linux the raw `bytes` print takes an optional slice start: `<print value="s" offset="k" length="n"/>` writes `s[k .. k+n)` (`k` is a `u32`/`u64` value or non-negative literal like `n`, and `k + n <= N` — a constant slice out of range is `HK301_BOUNDS`, a runtime one exits 66 with `HTMLK_ARRAY_BOUNDS`). `offset=` without `length=`, or on a text/numeric `<print>`, is refused with `HK102_ATTRS`; omitting `offset=` keeps the old output byte for byte. On Linux only, `<read into="buf" count="n" arg="k"/>` copies the raw bytes of `argv[k]` (a 1-based positive decimal literal 1..2147483647, the same rule as `<input arg="k"/>`) into a declared `bytes` buffer or `bytes` reference parameter without its trailing NUL and stores the byte count in `count=`; a missing argument writes `HTMLK_INPUT_ERROR: MISSING_ARG` to stderr and exits 67, an over-capacity argument writes `HTMLK_INPUT_ERROR: OUT_OF_RANGE` and exits 67, and `arg=` cannot be combined with `mode=`/`eof=`; `mode="bytes"` reads up to `want=` (declared `u64`, default capacity) raw stdin bytes unchanged and `mode="line"` accepts an opt-in `truncated=` (declared `bool`) flag that cuts over-capacity lines at capacity and discards the rest of the line (see [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md) and [TARGET_PARITY.md](TARGET_PARITY.md)).
- **Runtime failure catalog:** the runtime failure markers and exit codes quoted in this contract are catalogued in [compiler/diagnostics.py](../compiler/diagnostics.py) (`RUNTIME_FAILURES`), published by `describe --json` as `capabilities.runtime_failures`, and explained by `python3 scripts/htmlk.py explain HTMLK_ARRAY_BOUNDS` (`HTMLK_*` markers resolve there).
- **Identifiers:** ASCII letters or underscore followed by letters, digits or underscores; Python keywords are disallowed.
- **Limits:** on kernel/Ring3, source at most 128 KiB, 1024 elements, 16 nesting levels; text prints at most 4096 bytes; estimated output at most 16 KiB and execution at most 20,000 statement steps. On Linux (owner decision 2026-12-31, [DECISIONS.md](DECISIONS.md)) the target behaves like an ordinary general-purpose process: source at most 8 MiB, 1,000,000 elements, 64 nesting levels, text prints at most 1 MiB, no static output or step budget, loops up to 2,147,483,647 iterations, with real memory checks instead (1 GiB static array storage, 2 MiB static frame path, 4 MiB recursion budget). Expressions stay at most 256 UTF-8 bytes and 64 AST nodes on every target. The full table per target is in [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md#limits).
- **Diagnostics:** unsupported syntax, bad nesting or attributes (including invalid else position/duplication), duplicate/undefined variables and unbounded constructs cause compilation to fail. Most semantic errors include source line and column; the CLI also prints the input filename for compilation errors.

## Reproducible verification

~~~sh
python3 -m unittest discover -s tests -q
python3 scripts/test_boot.py
python3 scripts/test_language_boot.py
python3 scripts/test_functions.py
python3 scripts/test_scoped_functions.py
python3 scripts/test_else.py
python3 scripts/test_u32.py
python3 scripts/test_signed_bits.py
python3 scripts/test_while.py
python3 scripts/test_division.py
python3 scripts/test_division_oracle.py
python3 scripts/test_arrays.py
python3 scripts/test_m2_gate.py
python3 scripts/test_integer_oracle.py
python3 scripts/build_boot.py --source examples/math-kernel.html --out build/html-kernel-math.iso
~~~

The arithmetic test runs QEMU for original/changed expressions; `test_functions.py` covers typed pure functions; `test_scoped_functions.py` compiles the same scoped program for native Linux and QEMU and verifies both altered and baseline outputs, missing return/scope errors, and wrong output rejection. At the 2026-11-22 M2 checkpoint, GitHub PR #23 and merged main CI passed and public Pages deployed seven bootable ISOs (the Boot Lab now offers 8 demos; see [STATUS.md](STATUS.md)); the signed/bitwise/loop-control demo was also booted in connected Chromium and verified through actual COM1; scoped functions, if/else branches and u32/u64 arithmetic have been booted in connected Chromium and verified through actual COM1. The if/else PR #25 CI run `45039571823`, main CI `45039645315` and Pages run `45039645280` all passed. The u32/u64 feature PR #27 CI runs `45041369875` and `45041410553`, merged main CI `45041538665`, and Pages deploy `45041538640` all passed; the u32 ISO booted in connected Chromium with exact expected COM1 output. Signed/bitwise/loop-control PR #29 CI `45043311224` and `45043344382`, merged main CI `45043441128`, Pages build/deploy `45043441311` all succeeded. Chromium successfully booted the seventh ISO and received exact signed, bitwise and bounded-loop COM1 output. Other browsers/mobile/physical hardware remain unverified.

## Shared Linux process proof (P2)

The same compiler emits a Linux userspace C program using a different output adapter, reusing the exact AST and expression semantics without root access or direct hardware ports:

~~~sh
python3 compiler/htmlk.py examples/math-kernel.html --target linux --out build/math-linux.c
gcc -std=c11 -O2 -Wall -Wextra -Werror build/math-linux.c -o build/math-linux
./build/math-linux
python3 scripts/test_linux.py
~~~

Outputs and branch results match the native QEMU kernel. On Linux the halt statement means *normal process exit*, not a CPU halt. Linux distribution or broad POSIX API support is not claimed.

## Limitations

This is not a full language or operating system. Function-local mutable variables, [checked fixed-size local arrays](#checked-fixed-size-arrays-m2-extension) and [value structs](#value-structs-m2-extension) are implemented, and the same typed source compiles to a separate unprivileged Ring 3 user program that reports at most eight bounded numeric or printable-ASCII results ([M5-F1](M5_HTML_USER_PROGRAM.md), [M5-F2](M5_HTML_USER_TEXT.md), [M5-F3](M5_HTML_MULTI_REPORT.md)). Static file [modules](#static-file-modules-m2-ux19) compose one program from several files. Still **not implemented/verified** on every target: recursion outside Linux bounded `max_depth` calls, unbounded loops outside Linux, struct pointers, slices/pointers, text/numeric I/O inside typed functions, namespaced or separately compiled modules, a package registry, memory management, dynamic input outside Linux, a general or writable filesystem, physical hardware support and comprehensive performance comparisons. Struct parameters and returns, whole-value struct copies, Linux numeric-array/`bytes` reference parameters and Linux bounded recursion are implemented on the targets recorded in [TARGET_PARITY.md](TARGET_PARITY.md). Browser execution is an independent compatibility test, not automatically proven by QEMU.

## Checked fixed-size arrays (M2 extension)

`<array name="items" type="u64" length="4"/>` declares a local array of 1..64 typed integers on kernel/Ring3, initialized to zero; at most 16 array declarations are allowed per program there. On Linux a top-level numeric array in `<main>` holds up to 134,217,728 elements in static storage (all top-level arrays together at most 1 GiB), a function/nested-block array up to 65,536 elements on the stack, and up to 65,536 array declarations. `<store name="items" index="i" value="i * 3"/>` writes a typed element; `items[i]` reads an element in any numeric expression. Indexes are `u32`/`u64`/`i32`/`i64` (or integer literals); slices, pointers and arrays as scalar values are not supported. On Linux a numeric array or `bytes` buffer may also be passed by reference (`params="a:u64[]"`, `params="b:bytes"`); kernel and Ring3 refuse those parameters. Signed runtime indexes that are negative or out of range fault with the same marker and exit as unsigned ones. An index outside the array length written as a literal is rejected during compilation. Computed indexes are checked **before every read and write**, with Linux stderr marker `HTMLK_ARRAY_BOUNDS` and exit 66, or kernel COM1/debugcon marker, halt and QEMU non-success exit 37. These are stack-resident, fixed-size, zero-initialized arrays, **not a physical-memory allocator or virtual memory safety proof**. All local arrays obey lexical scopes; scalars and array elements pass by value, and on Linux a numeric array name passes by reference to a `params="a:u64[]"` parameter.

Browser/UEFI/physical runs for this example are not claimed. Native evidence and incomplete M2 acceptance parts are in [STATUS.md](STATUS.md).

## Value structs (M2 extension)

A value struct is a named, fixed-size aggregate of up to eight integer fields.
It is declared once at the document root, as a sibling of the entrypoint:

~~~html
<kernel arch="x86_64">
  <struct name="Point">
    <field name="x" type="i64"/>
    <field name="y" type="i64"/>
  </struct>
  <onboot>
    <let name="p" type="Point"/>
    <set name="p.x" value="3"/>
    <set name="p.y" value="-4"/>
    <print value="p.x * p.y"/>
    <halt/>
  </onboot>
</kernel>
~~~

`<let name="p" type="Point"/>` declares a **zero-initialised** struct value; a
struct declaration never takes `value=`. `p.x` reads a field in any numeric
expression and `<set name="p.x" value="..."/>` writes one. Field expressions
use exactly the scalar rules above: field types are `u32`, `u64`, `i32` or
`i64`, mixing widths needs an explicit conversion, and arithmetic wraps at the
field's own width. Structs work in `onboot`/`main`, in nested blocks and inside
typed functions.

Limits and layout: at most 16 `<struct>` declarations per program, 1..8 fields
per struct, duplicate struct or field names rejected, and every field occupies
one 8-byte stack slot holding its canonical value form (unsigned zero-extended,
signed sign-extended). The generated C declares the matching C struct, and the
direct x86-64 backend uses the same slot layout, so both paths address `p.x`
identically.

A field type may also name **another declared struct** (M2-UX24), so a value
struct nests by value: `<struct name="Rect"><field name="tl" type="Point"/>…`
and `r.tl.x` reads or writes one integer field of the nested member. The nesting
is flattened once, in the document pass, to one 8-byte slot per integer field in
declaration order, named by its dotted path (`tl.x`); generated C, the typed IR,
the direct machine code and the browser backend all read that one table, so a
nested field costs exactly what a flat field costs. A struct holds at most 8
slots after expansion and nests at most 4 levels deep on kernel/Ring3 (Linux: 4,096
slots, 32 levels, 65,536 struct definitions); a member of an undeclared
struct, a struct that contains itself, a path that walks through an integer field
and two paths that flatten to one slot name are positioned compile errors. In the initial M2-UX24 slice access ended at one scalar field, and M2-UX25/M2-UX28
subsequently enabled whole *nested* member values (`r.tl`) as described in the next
paragraph and [M2 nested structs](M2_NESTED_STRUCTS.md).

Structs are **values, not references**: there is no struct literal, ordering
comparison, pointer, alias or heap allocation; `==` and `!=` compare two values
of one declared struct type (M2-UX26). A struct crosses a function boundary by
value — `params="p:Point"` copies one in, `returns="Point"` copies one out — and
a whole value is copied with `<let name="q" type="Point" value="p"/>`,
`<set name="q" value="p"/>` or `<set name="pts[i]" value="p"/>`, where the source
is a struct variable, a struct array element, a call that returns that struct or
a whole nested member of any of those (`r.tl`, `bx.lo.tl`). A struct-returning
call is one value of that type wherever the generated C takes one, so
`sum(make(...))` passes it straight into a struct parameter. A declared struct
member is itself one value of its declared type: `r.tl` is copied out with
`<let type="Point" value="r.tl"/>`, passed to a `Point` parameter or returned,
and copied in with `<set name="r.tl" value="p"/>` or `<set name="pts[i].br"
value="p"/>`. A field or a number is never copied into a struct parameter or a
whole-struct assignment implicitly. Struct locals are stack storage; an
out-of-scope struct name fails at compile time like any other local. The
`kernel`, `linux` and `user` targets accept all of this on the generated-C path,
and since M2-UX28 the typed IR, the direct N2/N3/N4 machine-code backends and the
browser x86-64 backend carry the same values: one whole struct value is one block
of 8-byte slots, copied slot by slot, returned through a caller-provided block and
passed as the address of the caller's slots. There is still no struct literal and
no pointer, so a whole struct value remains illegal everywhere a number is
required (one positioned refusal both front halves word identically).
[M2-UX25](M2_NESTED_STRUCTS.md#m2-ux25--a-whole-nested-member-is-one-value) documents the
nested-member copy shape.

## Five representative constant-input learner exercises

The versioned fixture [`examples/m2-exercises-kernel.html`](../examples/m2-exercises-kernel.html) performs **(1)** expression precedence, **(2)** bounded-loop summation, **(3)** factorial via a typed function, **(4)** signed branch selection, and **(5)** maximum over a checked array. `scripts/test_m2_gate.py` asserts exact outputs in a Linux process and an actual BIOS QEMU boot, changes an array element and proves the output changes, and rejects an out-of-bounds source. These are five *programming exercises*, **not** a five-person novice usability study or a C++/Rust performance benchmark. Compile-time diagnostics remain based on source line/column and CLI input filename; ergonomics and external user trials are open.

## M2-UX11 bounded syntax conveniences

See [bounded ergonomics](M2_LANGUAGE_ERGONOMICS.md) for inclusive literal `for` ranges, literal array initializers, and optional app main. Existing bounds and target ABI remain in force.

## M2-UX14 static bound precision

Mutually exclusive branches use separate worst-case maxima for work and output; sequential work remains additive, loops remain bounded, all branches are validated and all call-graph edges are retained. Literal array-index conversions use their actual modulo-width values; every generated array access still has a runtime guard. See [static bound contract](M2_STATIC_BOUNDS.md).

M2-UX15 extends static array-index validation to literal-only arithmetic
using the actual integer width and signedness rules. Computed zero
divisors still fault at runtime; unknown/dynamic indices and every
generated access retain runtime guards. See [static bounds](M2_STATIC_BOUNDS.md#m2-ux15--literal-only-arithmetic-index-checks).

## Static file modules (M2-UX19)

`<import path="./lib/math.html"/>` composes a program from several files. An
import is a **resolution step before parsing**, not a new statement: the loader
splices each module's functions into the importing document at the declaration,
and the one canonical parser then parses that single composed text exactly once.
The composed program is byte-identical, in generated C and in native machine
code, to the same program written in one file.

```html
<kernel arch="x86_64">
  <import path="./lib/math.html"/>
  <onboot>
    <print value="sum_squares(3, 4)"/>
    <print value="offset(9)"/>
    <halt/>
  </onboot>
</kernel>
```

~~~sh
python3 scripts/htmlk.py run examples/modules/app.html --native   # prints 25 and 109
python3 scripts/htmlk.py check examples/modules/app.html --json   # lists the resolved module files
python3 scripts/htmlk.py fmt --check examples/modules/app.html    # imports are preserved, never expanded
~~~

- **A module is a function fragment**: `<function>` exports plus its own
  `<import>` declarations, no root element and no entrypoint. It is the same
  fragment shape `htmlk bundle --library` takes, with one difference that the
  CLI enforces by name: a *bundled library* may not declare `<import>` (bundle
  answers `HK230_IMPORT` — "a bundled library must not declare `<import>`; use
  the module system for dependencies"), because a bundle is already the one
  self-contained file an import would otherwise compose. Every export is a plain
  typed function; the language has no constants or type declarations to export
  yet, so a `<struct>`, a top-level `<let>` or a root element inside a module is
  refused with `HK230_IMPORT`.
- **Placement:** `<import>` is a self-closing, single-line direct child of the
  `<kernel>`/`<program>` root (or a top-level declaration of a module file). It
  cannot appear inside `<onboot>`, `<main>`, a function or a loop.
- **Paths:** relative to the importing file, ending in `.html`, and confined to
  the directory of the program file. Absolute paths, `~`, `..` escapes above
  that directory, symlinked files or directories, non-regular files, missing
  files and invalid UTF-8 are compile errors — never a silently skipped import.
- **Order and identity:** imports expand in document order, each module at most
  once, so a diamond import is not a duplicate definition. Imports may nest up
  to 32 levels and 256 distinct module files (module paths up to 1024 bytes); a
  composed document stays within the target's source limit (128 KiB on
  kernel/Ring3, 8 MiB on Linux).
- **One namespace:** every module shares the program's single function
  namespace. Duplicate names between modules, or between a module and the
  application, are rejected instead of shadowing. Qualified names, versioning,
  visibility control, conditional imports and separate compilation are **not**
  implemented.
- **Fail-closed:** an in-memory source with no file path (an editor buffer, the
  browser workbench, standard input) is refused with `HK230_IMPORT` rather than
  guessing a directory, and a resolver that cannot load a module never compiles
  a partial program.

Diagnostics carry their own file: an error inside `lib/math.html` reports that
path with the module's own line and column, not the composed document's
numbering.

| code | meaning |
| --- | --- |
| `HK230_IMPORT` | the declaration is malformed, misplaced, or has no base path |
| `HK231_CYCLE` | circular imports; the message names the chain |
| `HK232_PATH` | unsafe or unusable path: absolute, escape, symlink, missing, not a file, not UTF-8 |
| `HK233_SYMBOL` | a function name is exported twice |
| `HK234_LIMIT` | module count, nesting depth, module size or composed size exceeded |

`python3 -m unittest tests.test_modules -q` covers the positive path (nested,
diamond and duplicated imports; generated C and native sections identical to the
single-file form; `htmlk run/build/check/fmt` on module files) and every negative
path above. Executing the resolved kernel object or Ring3 image in QEMU is the
existing `scripts/build_boot.py` / `scripts/test_native_*.py` path and is not
re-proven here; the emitted machine code and data were compared byte for byte
with the single-file program whose boot those harnesses already prove.

**Boundary:** `scripts/build_boot.py` and `scripts/build_html_user_image.py`
resolve imports themselves: a module `<kernel>` program is packed straight into
an ISO on both kernel paths (`--kernel-native` and generated C), a module Ring3
`<program>` boots through `build_boot.py --user-app-html app.html`, and an
error inside a module reports that module's own file, line and column. The one
input that must already be one self-contained file is the source-attested proof
source (`--user-app-html-proof`): it recompiles that single snapshot byte for
byte, so it is refused with a message to bundle it first
(`htmlk bundle --library ...`) or pass `--user-app-image app.hke`. Conditional
imports, URL imports, glob discovery, package registries, qualified names,
versioning, visibility control, separate compilation and incremental module
caches are not implemented, and a module is never executed or evaluated during
resolution — it is read as UTF-8 text and spliced.
