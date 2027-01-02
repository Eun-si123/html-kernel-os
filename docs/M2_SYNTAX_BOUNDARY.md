# M2 compiler syntax surface and rejection boundary

**Status:** descriptive contract for the current shared compiler, pinned by
[`tests/test_compiler_semantics.py`](../tests/test_compiler_semantics.py)
(Issue #11). Everything below is taken from actual `compiler/language.py` /
`compiler/htmlk.py` behavior, not from ambition or from standard HTML. The
machine-readable form of the tag/attribute tables is
`python3 scripts/htmlk_check.py --describe --json`; when this page and that
JSON differ, the compiler wins and this page is wrong.

This page documents **what source forms compile and which inputs are rejected,
with which diagnostic**. Language *semantics* (arithmetic width rules,
inferred `let` types, static bounds, user-target ABI) stay owned by
[M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md); this page does not restate
or extend them.

## What this page does not claim

These are build-time source checks that produce x86-64 **C**. Passing them, and
the tests that back them, says nothing about a QEMU boot, a Linux run, a
physical machine, or a security sandbox. See [VALIDATION.md](VALIDATION.md) for
which evidence class answers which claim.

## Document shape

| Entrypoint form | Root | Entrypoint | Accepted target |
| --- | --- | --- | --- |
| Kernel form | `<kernel arch="x86_64">` | `<onboot>` | `kernel`, `linux`, `user` |
| Application aliases (M2-UX3) | `<program>` | `<main>` | `linux`, `user` (**rejected for `kernel`**) |
| Short alias form (M2-UX11) | `<program>` | direct statements, no `<main>` | `linux`, `user` |

- Exactly one root element and exactly one entrypoint. `arch` may be omitted
  and defaults to `x86_64`; any other value is rejected.
- `<function>` elements are siblings of the root's entrypoint, never inside
  `<onboot>`/`<main>`.
- Short alias form statements are an implicit entrypoint. Mixing them with an
  explicit `<main>` or a `<function>` is rejected instead of guessing.
- `<program>` on the `kernel` target fails **before code generation**, so an
  application source cannot silently become privileged kernel code.

## Supported tags and attributes

Attributes are decoded like HTML attributes, so a character reference such as
`&lt;` may stand for `<` inside a quoted expression.

| Tag | Allowed attributes | Required attributes | Allowed parents |
| --- | --- | --- | --- |
| `<array>` | `length`, `name`, `type`, `values` | `name` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<break>` | — | — | `else`, `for`, `if`, `repeat`, `while` |
| `<call>` | `value` | `value` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<case>` | `value` | `value` | `switch` |
| `<continue>` | — | — | `else`, `for`, `if`, `repeat`, `while` |
| `<default>` | — | — | `switch` |
| `<else>` | — | — | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<elseif>` | `test` | `test` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<field>` | `name`, `type` | `name`, `type` | `struct` |
| `<for>` | `from`, `name`, `to` | `from`, `name`, `to` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<function>` | `max_depth`, `name`, `params`, `returns` | `name`, `params`, `returns` | `kernel`, `program` |
| `<halt>` | `code` | — | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<if>` | `test` | `test` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<input>` | `arg`, `name`, `ok`, `type` | `name`, `type` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<kernel>` | `arch` | — | document root |
| `<let>` | `count`, `length`, `name`, `text`, `type`, `value` | `name` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<main>` | — | — | `program` |
| `<onboot>` | — | — | `kernel` |
| `<print>` | `length`, `newline`, `offset`, `stream`, `value` | — | `else`, `for`, `if`, `onboot`, `repeat`, `while`; `function` only for bytes <print value="buf" length="n"/> (text/numeric <print> belong in <main>/<onboot>) |
| `<program>` | `arch` | — | document root |
| `<read>` | `arg`, `count`, `eof`, `into`, `mode`, `truncated`, `want` | `count`, `into` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<repeat>` | `times` | `times` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<return>` | `value` | — | `else`, `for`, `function`, `if`, `repeat`, `while` |
| `<set>` | `name`, `value` | `name`, `value` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<store>` | `index`, `name`, `value` | `index`, `name`, `value` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<struct>` | `name` | `name` | `kernel`, `program` |
| `<switch>` | `expr` | `expr` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |
| `<while>` | `max`, `test` | `max`, `test` | `else`, `for`, `function`, `if`, `onboot`, `repeat`, `while` |

On the Linux and Ring3 (`user`) targets, `<while max>` is optional and the
64-iteration, 20,000-step and 16,384-byte static output limits below are
lifted (a single loop may run up to 2,147,483,647 iterations; `<while>`
without `max=` runs until its guard is false). Ring3 reports also stream with
no fixed count: since the owner decision of 2026-12-31 a Ring3 run is bounded
by the kernel's mandatory x2APIC CPU-time limit instead of static counts
([M5_USER_TIMEOUT.md](M5_USER_TIMEOUT.md)). The ring0 `kernel` target (no
preemption or fault isolation yet) and the browser `/live/` v86 guest (no
x2APIC user timer) keep the bounded profile: `max=` required, 64 iterations,
20,000 steps, 16,384 output bytes and, for Ring3 in the browser or an explicit
`build_boot.py --user-untimed-bounded` image, at most 8 reports. Ring3 keeps
its small structural counts (arrays, structs, functions, 4 KiB code/stack).

Since the owner decision of 2026-12-31 ([DECISIONS.md](DECISIONS.md)) the
Linux target is treated as an ordinary general-purpose process: the small
Kernel/Ring3 counts (1024 nodes, 16 arrays, 8 struct slots, 32 functions, call
depth 8, 4096-byte prints, 128 KiB source) do **not** apply to it. Linux keeps
generous compiler-resource ceilings (listed in the Linux column of the limits
table below) so the Python frontend and both backends stay bounded on hostile
input, and it keeps **real memory checks**: all top-level arrays share a 1 GiB
static budget, every frame on the deepest non-recursive call path from `<main>`
must fit in 2 MiB of stack, and recursion keeps its 4 MiB `max_depth` budget.
Each ceiling fails with a located `HK301_BOUNDS` (or the construct's own code)
naming the limit: the Linux `<switch>` 4,096-case cap is `HK110_SWITCH`, a struct
nested past 32 levels is `HK202_TYPE`, and `<print>` text over 1 MiB or
`<repeat>`/`<for>`/`<while max>` over 2,147,483,647 iterations is
`HK100_COMPILE`.

On the Linux target only, a **top-level numeric `<array>`** (a direct child of
`<main>`/`<onboot>`) may hold **1..134,217,728 elements**, with up to
**65,536** array declarations per program, as long as all top-level arrays
together fit in the **1 GiB static budget** (8 bytes per element). An array
above 64 elements is placed in **static memory (`static` in generated C, a
zero-file-size RW `.bss` `PT_LOAD` in the direct x86-64 image)** so the stack
and executable file stay small. Arrays declared inside a function, a nested
`if`/loop block or as struct elements stay on the stack and accept
**1..65,536 elements**, subject to the 2 MiB static frame-path check (a
recursive function whose single frame exceeds the 4 MiB recursion budget is
refused); kernel and Ring3 keep **64 elements and 16 declarations** everywhere.
On Linux, a numeric array
(`u32[]`, `u64[]`, `i32[]`, `i64[]`) can also be passed to a function **by
reference** with `params="a:u64[]"`: the caller's array name is passed with its
capacity, mutations are visible in the caller (zero copy), forwarding
`outer(a) -> inner(a)` works, and every read or `<store>` inside the function
is bounds-checked against the caller's capacity (exit `66` with
`HTMLK_ARRAY_BOUNDS` when out of range). Kernel, Ring3 and the browser refuse
array reference parameters with `HK211_TARGET`. `examples/sort-input.html`
reads N and N integers from stdin, calls a heapsort function taking the array by
reference, and prints the sorted numbers (verified byte-identical in generated
C and the direct backend at N=50000 by `tests/test_large_arrays_ref.py`).

On the Linux target only, `<function>` may call itself directly or mutually:
Linux functions accept up to 6 parameters (System V argument registers `rdi`,
`rsi`, `rdx`, `rcx`, `r8`, `r9`); kernel and Ring3 keep the 4-parameter limit.
`returns="void"` declares a function with no return value and calls are written
as `<call value="fn(a, b)"/>` (a scalar return value may also be discarded
this way; a struct-returning call needs `<let>`). Inside a void function a bare
`<return/>` (no `value=`) returns early, while `<return value="..."/>` is
refused; in a value-returning function the bare `<return/>` is refused and
`<return value="..."/>` stays required.
any function that lies on a call-graph cycle is **bounded recursion**. Kernel,
Ring3 and browser keep rejecting cycles with `recursive function calls` and
refuse `max_depth=` with `HK211_TARGET`. Linux budgets recursion against a
shared **4 MiB stack budget (`4,194,304` bytes)** using one conservative
`frame_size` estimate that generated C and the direct N2 backend both enforce
exactly: 64 bytes of call overhead, plus 8 bytes per scalar/bool/input
parameter or local, 16 per `bytes`/array reference parameter, 8 bytes per
struct field slot for a struct parameter/local, `8 * ceil(length / 8)` for a
local `bytes` buffer, `8 * slots * length` for a local array, 8 bytes per
bounded loop, 16 bytes per `<for>` (index binding plus counter), 8 bytes for a
struct-returning function's destination slot, and one `8 * slots` scratch block
per struct-returning call site (twice that for a nested struct call bound to a
hidden local), rounded up to a multiple of 16. Recursive functions that can be
active on one call stack together (mutually reachable or calling one another
through helpers) form one recursion group and use its largest `frame_size` as
the group weight. With no explicit attribute the limit is
`max_depth = min(16384, 4194304 // weight)` (so an ordinary recursive sum
supports depth 16384, well above 5000). An explicit `max_depth="N"` must be a
positive decimal integer literal (leading zeros are accepted) and must satisfy
`N * weight <= 4194304`; an over-budget request is a compile error naming the
4 MiB budget, the frame size, the requested `max_depth` and the maximum allowed
depth. At runtime both backends keep one shared call-depth counter (a `static
uint64_t` in generated C and a `.bss` qword in N2): each recursive function
increments it on entry, compares it with its own `max_depth` (N allows N nested
active calls), and decrements it on return. On overflow both first flush
buffered stdout, write `HTMLK_STACK_OVERFLOW\n` to stderr and exit with code
**68**, byte-identical (`examples/recursion-fib.html`, `tests/test_recursion.py`).
Because every recursive function in a group runs the same counter, nested
chains such as `a -> b -> c` share one budget and never crash the host stack.

Function arguments, operands, array indexes and store index/value pairs are
evaluated left to right in both backends. When an expression calls a function
with a `bytes` or numeric-array reference parameter (which can mutate the
caller's buffer), generated C materialises the ordered operands into
statement-expression temporaries so the observable order matches N2. Before
`<input>` or `<read>` waits on stdin, generated C flushes stdout just like N2;
when a stdout write fails (for example to `/dev/full`) both backends exit with
status 1.

`<for>` is an inclusive ascending literal range that reuses the `<repeat>`
analysis. `<main>`/`<program>` are aliases of `<onboot>`/`<kernel>`; both
spellings share one typed AST, so equivalent sources generate identical C.

`<input name="n" type="u32|u64|i32|i64|bool"/>` reads one whitespace-separated
integer token from stdin; with `arg="k"` (a literal positive decimal index,
`1..2147483647`) it reads `argv[k]` instead. It is accepted only on the Linux
target: the kernel and Ring3 targets refuse it with
`<input> is only supported on the Linux target`. Without `ok=`, a grammar or
range failure writes `HTMLK_INPUT_ERROR: <reason>` (one of `EOF`, `MISSING_ARG`,
`INVALID_TOKEN`, `OUT_OF_RANGE`) to stderr and exits 67 on both generated C and
the direct x86-64 backend. `bool` reads `0` or `1`.

An optional `ok="flag"` names a pre-declared `bool` variable. On a valid token
`n` receives the parsed value and `flag` becomes `true`; on any of the four
failures above the program does not exit or write stderr, `n` becomes `0`
(`false` for `bool`) and `flag` becomes `false`, and execution continues. An
undeclared or non-`bool` `ok=` target is refused like `<read eof="...">`
(`HK202_TYPE`).

On the Linux target only, `<let name="s" type="bytes" length="N"/>` declares a
fixed-length stack byte buffer: `N` is a decimal literal in `1..65536`, at most
65536 buffers are allowed per program, and `value=` is refused. The buffer is
zero-initialised, or initialised from a literal with
`<let name="s" type="bytes" length="N" text="..."/>`: `text=` is UTF-8 text
encoded verbatim as bytes, with exactly four backslash escapes — `\n`, `\t`,
`\\` and `\"` — and any other escape or a trailing lone `\` is a compile
error. The capacity check counts encoded **UTF-8 bytes**, not characters (for
example `"가"` is 3 bytes and `"합계: "` is 8 bytes): a literal that encodes to
more than `N` bytes is refused with `HK301_BOUNDS`, and the unfilled tail bytes
stay zero. `value=` and `text=` cannot be used together, and `text=` on a
non-`bytes` `<let>` is refused with `HK102_ATTRS`. An optional `count="n"` on a
`text="..."` literal names a pre-declared `u64` variable that receives the
literal's **encoded UTF-8 byte count** (`""` → 0, `"a\nb"` → 3, `"합계: "` → 8),
the same target rule as `<read count="n"/>`: `count=` without `text=`, `count=`
on a non-`bytes` `<let>`, a bad identifier, an undeclared or non-`u64`
variable, and naming the buffer itself are refused (`HK102_ATTRS`/`HK202_TYPE`),
and non-Linux targets refuse `count=` with `HK211_TARGET` (`bytes count= is
only supported on the Linux target`). `s[i]` reads one unsigned
byte (`0..255`, typed `u64`); `<store name="s" index="i" value="v"/>` writes
the low 8 bits of a runtime `u64` value or expression (`v mod 256`), while a
literal integer constant outside `0..255` (for example `256`, `300`, `-1` or the
folded sign chain `-(-256)`) is refused at compile time; and
`<print value="s" length="n"/>` writes `n` raw
bytes (`n` is `u32`/`u64` or a non-negative literal, `0..N`) followed by a
newline unless `newline="false"` is written, and the optional
`offset="k"` writes the slice `s[k .. k+n)` (`k` follows the same
`u32`/`u64`-or-literal rule; `k + n <= N`, so a constant slice is
`HK301_BOUNDS` and a runtime one exits 66 with `HTMLK_ARRAY_BOUNDS`). `offset=`
only pairs with `length=` on a bytes buffer: `offset=` without `length=`, or on
a text/numeric `<print>`, is refused with `HK102_ATTRS`. Omitting `offset=`
keeps offset 0 and the unchanged output. An index at or above `N` or a
length above `N` writes `HTMLK_ARRAY_BOUNDS\n` to stderr and exits 66 on both
generated C and the direct x86-64 backend; a literal out-of-range index or
length is refused at compile time. The kernel and Ring3 targets refuse bytes
buffers, bytes `text=` literals and bytes prints with `HK211_TARGET` (`bytes is
only supported on the Linux target`).

Every `<print>` form appends a trailing LF by default (`newline="true"`): the
numeric `<print value="expr"/>`, the text body `<print>hello</print>` and the
raw bytes `<print value="s" length="n"/>` (and its slice
`<print value="s" offset="k" length="n"/>`). `newline="false"` omits that LF on
the Linux and kernel targets, for example
`<print newline="false">words: </print><print value="words"/>` or
`<print value="buf" length="n" newline="false"/>`. `newline=` accepts exactly
`"true"` or `"false"`; any other value is a compile error (`HK102_ATTRS`). The
Ring3 user target (and the browser backend) refuses `newline="false"` with
`HK211_TARGET` because its report syscalls are line-oriented. `<print>` has no
`text=` attribute: writing `<print text="..."/>` is refused with a hint to use
`<print>...</print>` (or `<print newline="false">...</print>`). On Linux and
kernel, UTF-8 text in a `<print>` body is emitted verbatim as its UTF-8 bytes;
the Ring3/browser target keeps its printable-ASCII (`<=95` bytes) restriction
unchanged and refuses a text report outside it with `HK214_USER_TEXT`. Inside `<function>`, only the raw-bytes form
`<print value="buf" length="n"/>` is accepted: numeric `<print value="expr"/>`
and text `<print>hello</print>` there are refused (`HK100_COMPILE`) with a hint
to move them into `<main>`/`<onboot>` (or print a bytes buffer), because a
function returns a value.

On the Linux target only, `<print>` also accepts `stream="stdout|stderr"`
(default `"stdout"`). `stream="stderr"` flushes buffered stdout first and then
writes that print's text, number or raw bytes to stderr; kernel and Ring3 refuse
`stream="stderr"` with `HK211_TARGET`, while `stream="stdout"` is accepted
everywhere as the default. On the Linux and Ring3 user targets, a final
top-level `<halt code="N"/>` (decimal literal 0..255) sets the exit status:
Linux flushes stdout first and exits with N (or 1 when that stdout write fails);
kernel refuses `code=` with `HK211_TARGET`.

On the Linux target only, `<read into="buf" count="n" mode="line|word|bytes" eof="done"/>`
reads from stdin into a declared `bytes` buffer. `into=` is a declared
`bytes` buffer, `count=` a declared `u64` variable that receives the number of
stored bytes, `mode=` (`"line"` reads one line, dropping the
trailing LF or CRLF; `"word"` skips ASCII whitespace `0x20`/`0x09..0x0D` and
reads one word; `"bytes"` copies up to `want=` raw stdin bytes unchanged,
NUL/LF/CR and `0x80..0xFF` included, with the buffer capacity as the default
limit) and `eof=` is an optional declared `bool` variable set `true`
when stdin ends before any content byte (`count=0`) and `false` after any line,
word or byte chunk. Without `eof=` that EOF writes `HTMLK_INPUT_ERROR: EOF\n` to
stderr and exits 67; input that exceeds the buffer capacity writes
`HTMLK_INPUT_ERROR: OUT_OF_RANGE\n` and exits 67, identically on generated C and
the direct x86-64 backend. `mode="bytes"` alone accepts the optional `want=`
(declared `u64`; `want > capacity` fails with `OUT_OF_RANGE` before consuming
stdin, `want=0` reads nothing with `eof=false`, and a partial read returns with
`eof=false` before the next read reports the EOF). `mode="line"` alone accepts
the optional `truncated=` (declared `bool`): an over-capacity line fills the
buffer to capacity, sets it `true` and discards the rest of the line through
its LF/CRLF/EOF so the next read starts on the next line; a line of exactly the
capacity is not truncated, and without `truncated=` an over-capacity line still
exits 67. `want=`, `truncated=` and `eof=` name distinct declared variables
(`want` and `count` cannot alias, nor `eof` and `truncated`).
Instead of `mode=`, `<read into="buf" count="n" arg="k"/>` copies the raw
bytes of the 1-based command-line argument `argv[k]` (a positive decimal
literal 1..2147483647, the same rule as `<input arg="k"/>`) into the buffer
and stores its byte count in `count=`; a missing `argv[k]` writes
`HTMLK_INPUT_ERROR: MISSING_ARG\n` and exits 67, and an argument longer than the
buffer capacity writes `HTMLK_INPUT_ERROR: OUT_OF_RANGE\n` and exits 67.
`arg=` cannot be combined with `mode=`, `eof=`, `want=` or `truncated=`.
The kernel and Ring3 targets
refuse `<read>` with `HK211_TARGET` (`<read> is only supported on the Linux target`).
`<struct>` declarations are siblings of the entrypoint, exactly like
`<function>`: each holds 1..8 `<field name="f" type="..."/>` children whose
`type` is `u32`, `u64`, `i32`, `i64`, `bool`, or the name of a declared
`<struct>` (a by-value nested field), and a `<let>` naming that type declares
a zero-initialised struct value. `<let>` therefore requires either `value=` or
a declared struct `type=`; the value forms are unchanged.

## Character references (entities)

Text nodes and quoted attribute values are decoded by Python's
`html.parser`, so the dialect accepts what HTML accepts there and nothing more:

| Input | Result | Note |
| --- | --- | --- |
| `&amp;` `&lt;` `&gt;` `&quot;` `&apos;` | `&` `<` `>` `"` `'` | Named references, case-insensitive (`&AMP;` works) |
| `&#65;` `&#x42;` | `A` `B` | Decimal and hexadecimal numeric references |
| `&nbsp;` `&#233;` | U+00A0, `é` | Encoded as UTF-8 in the emitted byte array |
| `&bogus;` | literal `&bogus;` | Unknown references are not rejected; they stay text |
| `&amp` (no `;`) | `&` | Missing semicolons are tolerated by the HTML parser |
| raw `&` | `&` | Raw ampersands are literal text |

Two consequences matter for safety: a reference can never *create* structure
(`&lt;script&gt;` prints the six characters, it does not open a `<script>`
element), and entity decoding is not a validation or escaping layer for
arithmetic — quoted expressions are parsed by the compiler's own expression
parser after decoding. A bytes `text="..."` attribute is entity-decoded by the
same HTML parser first, and the compiler then applies the four supported
backslash escapes (`\n`, `\t`, `\\`, `\"`) to that decoded text.

## Nesting and scope rules

- Text is allowed only inside `<print>`, and `<print>` has no child elements.
  Whitespace-only text between elements is ignored; any other stray text is
  rejected.
- `<if>` may contain at most one `<else>`, and `<else>` must be its final child.
- `<elseif>` (alias `<elif>`, M2-UX19) is a flat branch chain: it may only
  directly follow an `</if>`, `</elseif>` or `</elif>` at the same level, and
  the parser lowers it into the existing `<if>`/`<else>` tree, so the C backend,
  the typed IR and every native backend see one shape. A statement-level
  `<else>` must directly follow an `</if>`, `</elseif>` or `</elif>` at the same
  level and is the last element of that branch, so `<if>…</if><else>…</else>`
  and the nested `<if>…<else>…</else></if>` are the same program. Every branch
  of a chain is one `ast_nodes` element and one `open_elements` level, so a long
  chain does not consume nesting depth. A chain is capped at 4,096 clauses (the
  Linux `<switch>` case ceiling, `MAX_ELSEIF_CLAUSES`): the 4,097th clause is
  refused while parsing, before the lowered tree is built.
- `<break>`/`<continue>` require an enclosing `<repeat>`, `<for>` or `<while>`.
- `<return>` requires an enclosing `<function>`; a function must end with a
  top-level `<return value="..."/>`.
- `<halt>` is final: no statement may follow it anywhere in the entrypoint.
- Every element must be closed with the same tag name it was opened with, in
  the right order; `<x/>` self-closing form is accepted for any element, so an
  empty `<repeat times="2"/>` is legal and simply does nothing.
- Comments `<!-- ... -->` are allowed between statements, never inside
  `<print>` and never unterminated.
- Each `if`/`else` branch and each loop body opens a lexical scope; inner
  declarations shadow outer names and do not escape. Redeclaring a name in the
  same scope is rejected.

## Limits

| Limit | Kernel / Ring3 | Linux (since 2026-12-31) |
| --- | --- | --- |
| `source_bytes` | 131072 | 8388608 (`linux_source_bytes`, 8 MiB) |
| `ast_nodes` | 1024 | 1000000 (`linux_ast_nodes`) |
| `open_elements` / `nesting` | 16 | 64 (`linux_nesting`) |
| `print_text_bytes` | 4096 | 1048576 (`linux_print_text_bytes`, 1 MiB) |
| `expression_bytes` | 256 | 256 |
| `expression_ast_nodes` | 64 | 64 |
| `estimated_output_bytes` | 16384 | lifted |
| `estimated_steps` | 20000 | lifted |
| `loop_max` | 64 | 2147483647 (`linux_loop_max`) |
| `array_declarations` | 16 | 65536 (`linux_array_declarations`) |
| `array_length` | 64 | top-level numeric: 134217728 (`linux_array_length`); function/nested/struct-element: 65536 (`linux_local_array_length`) |
| `linux_static_array_bytes` | — | 1073741824 (1 GiB for all top-level arrays together) |
| `linux_chain_stack_budget` | — | 2097152 (2 MiB for the deepest non-recursive frame path) |
| `stack_budget` (recursion) | — (recursion refused) | 4194304 (4 MiB per recursion group) |
| `bytes_length` | — (Linux only) | 65536 |
| `bytes_declarations` | — (Linux only) | 65536 |
| `structs` | 16 | 65536 (`linux_structs`) |
| `struct_slots` | 8 | 4096 (`linux_struct_slots`) |
| `struct_nesting` | 4 | 32 (`linux_struct_nesting`) |
| `switch_cases` | 64 | 4096 (`linux_switch_cases`) |
| `functions` | 32 | 65536 (`linux_functions`) |
| `function_parameters` | 4 | 6 (`linux_function_parameters`, System V registers) |
| `function_depth` (acyclic call chain) | 8 | 4096 (`linux_function_depth`) |
| `module_files` / `module_depth` / `module_path_bytes` | 256 / 32 / 1024 (all targets) | 256 / 32 / 1024 |

`python3 scripts/htmlk_check.py --describe --json` is the canonical source of
these numbers; the table mirrors its `limits` object.

On default (timed) Ring3, `estimated_output_bytes`, `estimated_steps` and
`loop_max` take the Linux values (lifted, lifted, 2147483647) and reports are
not counted; the Kernel / Ring3 column applies to Ring3 only in the browser
`/live/` guest and in `--user-untimed-bounded` images (see the paragraph above
the tag table).

`open_elements` (16 simultaneously open elements on Kernel/Ring3, 64 on Linux)
is a structural limit of the parser, reported as `nesting` / `linux_nesting`
in the JSON limit table: under `<kernel><onboot>` this allows 13 nested
loop/branch levels around a statement. `ast_nodes` counts parsed
elements, including the implicit entrypoint and each element produced by an
`<array values="...">` initializer. Values exactly at a limit are accepted; one
byte, element or step beyond it is rejected. `estimated_output_bytes` (16384)
is enforced on the `kernel` target and on untimed Ring3 (the browser `/live/`
guest and `--user-untimed-bounded` images); Linux and default (timed) Ring3
lift the static output cap together with the 64-iteration loop cap and
`estimated_steps`, so a program may print inside loops or an unbounded
`<while>`. On timed Ring3 the x2APIC CPU-time limit ends a runaway run
(`scripts/test_m5_ring3_timed_runtime.py`).

## Rejection boundary

Every row below is a real, tested rejection. "Positioned" means the message
starts with `line N, column M:` (1-based) and `scripts/htmlk_check.py --json`
reports the same `line`/`column`. A structural failure points at a real place:
a declaration, processing instruction or comment at its own first character,
an unclosed element at the element whose closing tag is missing, and a
document-wide rule with no element of its own (source size, a missing root) at
line 1, column 1. Only target-level rules raised after a successful parse
(`<program>` on the `kernel` target, the Ring3 user output contract) and
`at least one <print> is required` are still reported for the document as a
whole. No invalid input is accepted silently — each case raises
`CompileError` and the CLI exits non-zero without writing C.

| Category | Example input | Actual diagnostic |
| --- | --- | --- |
| Mismatched / stray closing tag | `<repeat ...></onboot>` | positioned `unexpected closing tag </onboot>` |
| Unclosed element or root | `<kernel><onboot><print>x</print>` | positioned at the still-open element `line 1, column 9:` `expected closed <kernel><onboot>...</onboot></kernel>; <onboot> is not closed` (or `<program><main>...` for the alias form) |
| Missing root | empty document | positioned at `line 1, column 1:` `expected a <kernel> or <program> root element with <onboot> or <main>` |
| No output statement | `<kernel><onboot><halt/></onboot></kernel>` | `at least one <print> is required` |
| Entry point without root | `<onboot>...</onboot>` | positioned `<onboot> is not allowed under <None>` |
| Two roots / two entrypoints | two `<kernel>` elements | positioned `only one x86_64 <kernel> or <program> root is supported` / `only one <onboot> is allowed` |
| Unsupported architecture | `<kernel arch="arm64">` | positioned at the root `unsupported <kernel> arch 'arm64'; only x86_64 is supported` |
| Element inside `<print>` | `<print>x<if ...>` | positioned `<if> is not allowed under <print>` |
| Loose text | `loose text` inside `<onboot>` | positioned `text is only allowed inside <print>` |
| Statement after `<halt/>` | `<halt/><print>y</print>` | positioned `no statements are allowed after <halt/>` |
| Misplaced `<else>` | `<else>` with no branch before it at the same level, two `<else>` for one branch, `<else>` before a sibling | positioned `a top-level <else> must directly follow an </if>, </elseif> or </elif> in the same block` / `the branch before this <else> already ends with <else>; remove the duplicate <else>` / `<if> may contain at most one <else>` / `<else> must be the final child of <if>` |
| Misplaced `<elseif>` chain element | `<elseif>` with no preceding `<if>` or `</elseif>` at the same level, `<elseif>` after a final `<else>` | positioned `an <elseif> must directly follow an </if>, </elseif> or </elif> in the same block` / `an <elseif> cannot follow a final <else>; put every <elseif> before the <else> that closes the branch` / `<elseif> may contain at most one <else>` |
| `<elseif>` chain over the clause cap | 4,097 clauses on one chain (4,096 still parse) | positioned at the clause over the limit: `an <elseif> chain supports at most 4096 clauses: every clause lowers to a nested <if>/<else>, so a longer chain nests too deeply for the compiler; split it with <switch> or functions`; `HK301_BOUNDS` |
| Loop control outside a loop | `<break/>` under `<onboot>` | positioned `<break> is not allowed under <onboot>` |
| `<return>` outside a function | `<return value="1"/>` under `<onboot>` | positioned `<return> is not allowed under <onboot>` |
| Function without final return | body not ending in `<return>` (except `returns="void"`) | positioned `<function> must end with a top-level <return value="..."/>` |
| Duplicate attribute | `<let name="x" name="y" .../>` | positioned `duplicate attributes on <let>` |
| Unknown or missing attribute | `extra="1"`, `<repeat>` | positioned `invalid attributes on <print>; unknown=['extra'], missing=[]` |
| Attribute without a value | `<print value>`, `<repeat times>`, `<while test max>` | positioned `missing value for attribute 'value' on <print>; write value="..."` / `missing values for attributes 'max', 'test' on <while>` |
| Empty expression | `value=""` | positioned `expression must contain 1..256 UTF-8 bytes` |
| Text and `value` together | `<print value="1">text</print>` | positioned `<print value="..."/> cannot contain text` |
| Unsupported scalar type | `type="i16"` | positioned `only type=u32/u64/i32/i64/bool is implemented` |
| Undeclared struct type | `<let type="Missing"/>` | positioned `unknown struct type 'Missing'; declare <struct name="Missing"> first` |
| Struct declaration whose value is not a whole struct | `<let name="p" type="Point" value="1"/>`, `<let name="p" type="Point" value="p.x"/>` | positioned `expected a whole Point value but got literal; copy a Point variable, a call that returns Point, or a Point array element` / `expected a whole Point value but got i64; …` |
| Scalar declaration without a value | `<let name="x" type="u64"/>` | positioned `<let> of scalar type 'u64' requires value=; only a declared struct type is zero-initialised` |
| Empty, oversized or duplicated struct | `<struct name="P"/>`, nine fields, two `Point` declarations | positioned `<struct> requires at least one <field>` / `<struct> supports at most 8 fields` / `struct 'Point' is already defined` |
| Duplicate or unsupported field | two `x` fields, `type="f32"` | positioned `field 'x' is already defined in struct 'Point'` / `field type must be u32/u64/i32/i64, bool or a declared <struct> name` |
| Unknown or missing field | `p.z`, `<set name="p.z">` | positioned `struct Point has no field 'z'` |
| Field access on a non-struct | `n.real`, `<set name="n.x">` for an integer `n` | positioned `variable 'n' is not a struct; field access needs <let name="n" type="StructName"/>` |
| Whole struct value used where a number is required | `p + 1`, `<print value="p"/>`, `u64(p)`, `twice(p)` | positioned `a whole struct Point value is not a number: read one field (p.field or p[index].field), or use it where a Point value belongs: <let type="Point" value="...">, <set name="name" value="...">, …` / `u64(...) conversion requires an integer; a whole struct Point value is not a number, so read one field (p.field)` |
| Return, parameter or element type that is not a declared struct | `returns="u16"`, `returns="Ghost"`, `params="p:Missing"`, `type="Missing"`, `params="p:i16"` | positioned `only returns=u32/u64/i32/i64/bool is implemented; other widths need an explicit conversion` / `unknown struct type 'Ghost' in returns=; only returns=u32/u64/i32/i64 or a declared <struct> name is implemented` / `unknown struct type 'Missing' in parameter 'p:Missing'` / `unknown array element type 'Missing'` / `bad typed parameter 'p:i16'` |
| Struct parameter called with a value that is not a whole struct variable | `f(1)`, `f(q.x)`, `f(pts[0])`, `f(otherStruct)` | positioned `function 'f' parameter 'p' takes a struct Point value; pass a Point variable` / `function 'f' parameter 'p' requires struct Point; pass a Point variable`; `f(make(...))` and `f(r.tl)` are whole values and are accepted |
| Struct compared with anything but another value of the same struct type | `p < q`, `p == 1`, `p == m` (a `Mix`), `p.x == p` | positioned `struct Point values are compared with == and != only: a value struct has no field order, so < is undefined; compare one field (p.x) instead` / `cannot compare struct Point with a number: struct equality compares two values of one declared struct type, …` / `cannot compare struct Point with struct Mix: …` / `cannot compare i64 with struct Point: …` |
| Struct array element read as a number or stored with `<store>` | `<print value="pts[0]"/>`, `<store name="pts">` | positioned `a whole struct Point value is not a number: …` / `array 'pts' holds struct Point elements; write one field with <set name="pts[index].field">`. `<set name="pts[0]" value="p"/>` and `<let name="t" type="Point" value="pts[0]"/>` copy the whole element instead |
| Field access on a scalar array element | `a[0].x`, `<set name="a[0].x">` | positioned `array 'a' holds u64 elements and no struct fields; read a[index]` / `array 'a' holds u64 elements and no struct fields; store a value with <store>` |
| Struct array initialiser literals | `<array type="Point" values="1,2">` | positioned `a struct array (Point) needs length= and no values=; every element is a zero-initialised struct value` |
| `<switch>` shape | no `<case>`, a duplicate case value, a `<case>` after `<default>`, a second `<default>`, a case value that is not an integer literal, more than 64 cases (4096 on Linux) | positioned `a <switch> needs at least one <case>` / `duplicate <case> value 0x1 in one <switch>` / `<case> cannot follow the final <default>` / `a <switch> may contain at most one <default>` / `<case> value 'x' must be an integer literal` / `a <switch> supports at most 64 <case> elements` (Linux: 4096) |
| `<case>`/`<default>`/`<else>`/`<elseif>` placed wrongly around a switch | `<case>` under `<onboot>`, `<else>` after `</switch>` | positioned `<case> is not allowed under <onboot>` / `an <else> cannot continue a <switch>; put at most one final <default> inside that switch` |
| Array attribute conflict | `values` with `length` | positioned `array values and length are mutually exclusive` |
| Array values empty or gapped | `values=""`, `values="1,,2"` | positioned `array values is empty; list 1..64 decimal integer literals separated by commas, e.g. values="1,2,3"` / `array values has an empty item; separate decimal integer literals by single commas without gaps (got '1,,2')` |
| Declared scalar/struct indexed or stored as an array | `x[0]` for an integer or struct `x`, `<store name="x" index="0" value="1"/>` | positioned `variable 'x' is not an array; only an <array> element or a bytes byte can be read with [index]` / `variable 'x' is not an array; <store> writes one element of an <array> or one byte of a bytes buffer`; an undeclared name still reports `undefined array 'x'; declare <array> first` |
| Array literal / length problems | `values="1, 2.5"`, `values` with 101 entries, `length="65"` on kernel/user, `length="65537"` inside a Linux function/nested block, `length="134217729"` or more than 1 GiB of top-level arrays on Linux | positioned `array values require 1..64 decimal integer literals (this list has 101)` / `array length must be a decimal integer between 1 and 64 (got '65')` / `array length must be a decimal integer between 1 and 134217728 (got '134217729')` / `array length inside a function, a nested block or of struct elements must be between 1 and 65536 (got '65537') because it lives on the stack; …` / `top-level Linux arrays need 1600000000 bytes of static storage in total, over the 1073741824-byte (1 GiB) static budget; …`; code `HK301_BOUNDS` with the headroom and a split or two-word-bitset alternative |
| Array reference parameter mistakes | `params="a:u64[]"` on kernel/user, calling `f(x)` with a scalar or a different element type, passing a bare array to a scalar parameter | positioned `array reference parameters are only supported on the Linux target` (`HK211_TARGET`) / `function 'f' parameter 'a' requires a u64 array; 'x' is u64, not a u64 array` / `... holds u32 elements, not u64` / `array 'xs' requires an indexed element; use xs[index]` (`HK203_ARRAY_SCALAR`) |
| Bad literal range | `from="3" to="1"`, `from="2" to="100"`, `max="65"`, `times="65"` | positioned `for requires ascending inclusive u64 bounds and at most 64 iterations (from=2 to=100 spans 99, 35 over the limit)` / `while max must be between 0 and 64 (got 65)` / `repeat times must be between 0 and 64 (got 65)`; `HK301_BOUNDS` names the remaining headroom |
| Bad `halt code` | `code="256"`, or `code` on `kernel` | positioned `halt code must be a decimal integer between 0 and 255` / `halt code is only valid on the Linux and native Ring3 user targets` |
| Bad `<print stream=>` | `stream="err"`, or `stream="stderr"` on `kernel`/`user` | positioned `stream must be "stdout" or "stderr" (got 'err')` (`HK102_ATTRS`) / `stream="stderr" is only supported on the Linux target` (`HK211_TARGET`) |
| Output limit | 16,385 estimated bytes on `kernel`/`user` (Linux lifts the cap) | positioned `estimated output exceeds 16384 bytes (worst case 16385: 1 over)` |
| Work limit | a `kernel`/`user` program whose worst case passes 20,000 steps (Linux lifts the budget) | positioned `estimated work exceeds 20000 steps (worst case N: M over)` with `HK301_BOUNDS` |
| Literal array index | `a[9]` on `length="4"` | positioned `array index 9 out of bounds for length 4 (valid indexes are 0..3)` |
| bytes declaration / limit | `<let type="bytes"/>` (no `length`), `length="0"`, `length="65537"`, `value="65"`, `type="byte" length="8"`, `type="bytes"` on `kernel`/`user` | positioned `bytes buffer requires length=: write <let name="s" type="bytes" length="64"/>` / `bytes length must be a decimal integer between 1 and 65536 (got '0')` / `a bytes buffer is zero-initialised and takes no value=; …` / `length= is only valid with type="bytes"; …` / `bytes is only supported on the Linux target` (`HK211_TARGET`) |
| bytes text literal mistakes | `text="가나다"` on `length="8"`, `text="a\rb"`, `text="a\0"`, `text="abc\"`, `value="65" text="a"`, `text="a"` on a non-`bytes` `<let>` | positioned `bytes text encodes to 9 UTF-8 bytes, which exceeds length 8; …` (`HK301_BOUNDS`) / `bytes text has unsupported escape '\r'; supported escapes are \n, \t, \\ and \"` / `bytes text has unsupported escape '\0'; …` / `bytes text ends with a lone backslash; …` / `a bytes buffer cannot take both value= and text=; …` / `text= is only valid with type="bytes"; …` (each `HK102_ATTRS`) |
| bytes text `count=` mistakes | `<let type="bytes" text="hi" count="n"/>` without `text` or on a scalar, `count="1n"`, `count="n"` undeclared / a `u32` / the buffer itself, `count=` on `kernel`/`user` | positioned `bytes count= needs a text="..." literal to count; …` / `count= is only valid with type="bytes" and text="..."; …` / `<let> count= must be the plain name of a declared u64 variable (got '1n'); …` / `<let> count= names 'n', which is not declared here; …` / `<let> count= must name a declared u64 variable; 'n' is u32, not u64` / `<let> count= cannot name the bytes buffer 's' itself; …` (each `HK102_ATTRS`/`HK202_TYPE`) / `bytes count= is only supported on the Linux target` (`HK211_TARGET`) |
| `<print>` newline / `text=` mistakes | `newline="yes"`, `<print newline="false">x</print>` on `user`, `<print text="hi"/>` | positioned `newline must be "true" or "false" (got 'yes')` (`HK102_ATTRS`) / `<print newline="false"> is not supported on the Ring3 user target; …` (`HK211_TARGET`) / `<print> has no text= attribute: write <print>text</print>, or <print newline="false">text</print> to omit the trailing newline` (`HK102_ATTRS`) |
| bytes read/write/print mistakes | `<print value="s"/>`, `<print value="12" length="4"/>`, `<set name="s[0]" value="1"/>`, `s[5]` on `length="4"`, `<print value="s" length="5"/>` on `length="4"`, `<print value="s" offset="1" length="4"/>` on `length="4"`, `<print value="s" offset="9" length="1"/>`, `<print offset="1">hi</print>` | positioned `bytes buffer 's' requires an indexed byte; use s[index] or <print value="s" length="n"/>` / `<print length=...> needs the name of a declared bytes buffer in value= (got '12'); …` / `bytes buffer 's' holds raw bytes, not a scalar or struct: …` / `bytes index 5 out of bounds for length 4 (valid indexes are 0..3)` / `bytes length 5 out of bounds for length 4 (valid lengths are 0..4)` / `bytes print offset 1 with length 4 out of bounds for length 4 (offset + length must be at most 4)` / `bytes print offset 9 out of bounds for length 4 (valid offsets are 0..4)` / `<print offset=...> needs length=: write <print value="s" offset="k" length="n"/>` |
| bytes literal store out of range | `<store name="s" index="0" value="300"/>`, `value="256"`, `value="-1"`, `value="-(-256)"` on a bytes buffer | positioned `bytes store literal value must be in 0..255 (got 300); …` (`HK301_BOUNDS`); a runtime `u64` value keeps the low 8 bits instead |
| `<read>` declaration or target mistakes | `<read into="buf" count="n" mode="line"/>` without the buffer/count declarations, `count=` naming a `u32`, `mode="token"`, `want=` outside `mode="bytes"`, `truncated=` outside `mode="line"`, `want`/`count` or `eof`/`truncated` alias, `<read .../>` on `kernel`/`user` | positioned `<read> into= names 'buf', which is not declared here; declare <let name="buf" type="bytes" length="64"/> before it` / `<read> count= must name a declared u64 variable; 'n' is u32, not u64` / `<read> mode must be "line", "word" or "bytes" (got 'token')` / `<read> want= is only valid with mode="bytes"` / `<read> truncated= is only valid with mode="line"` / `<read> want= and count= cannot name the same variable 'n'` / `<read> is only supported on the Linux target` (`HK211_TARGET`) |
| Text limit | `<print>` with 4097 bytes on `kernel`/`user`, 1,048,577 bytes on Linux | positioned `<print> must contain 1..4096 UTF-8 bytes` (Linux: `1..1048576`) |
| Ring3 text report bound | `<print>가나다</print>` on `user`, or a 96-byte ASCII text line | positioned `user text output allows only printable ASCII <=95 bytes` (`HK214_USER_TEXT`); Linux and kernel accept the same UTF-8 text |
| Expression size / complexity | 401-byte expression, 83-node expression, or a 257-byte whitespace-padded `<switch expr>` | positioned `expression must contain 1..256 UTF-8 bytes` / `expression too complex (over 64 AST nodes)`; the whole attribute text counts, spaces included, for every attribute expression including `<switch expr>` |
| Structural size | 14 nested repeats or 1030 elements on `kernel`/`user`; 64 open elements or 1,000,001 elements on Linux | positioned `source contains too many nodes or deeply nested elements` (nesting failures name the target's level limit) |
| Source size | 131,073 bytes on `kernel`/`user`, 8,388,609 bytes on Linux | positioned at `line 1, column 1:` `source exceeds 131072 bytes` (Linux: `8388608`) |
| DOCTYPE / processing instruction | `<!DOCTYPE html>`, `<?php ... ?>` | positioned at the declaration's first character: `declarations / DOCTYPE are not valid kernel source` / `processing instructions are not valid kernel source` |
| Unterminated or misplaced comment | `<!-- oops`, `<!--x-->` inside `<print>` | positioned at the comment start `only complete <!-- ... --> comments are supported` / positioned `comments within <print> are not supported` |
| Unknown tag | `<div/>`, `<script>` | positioned `<div> is not allowed under <onboot>` |
| Unsupported expression syntax | `'a'`, `[1, 2]`, `1.5`, `2 ** 3`, `1 if 2 else 3`, `1 < 2 < 3` | positioned `unsupported expression syntax: <node>` or `invalid expression ...` |
| Nested attribute chain | `p.x.y` | positioned `only a struct variable field (name.field) can be accessed` |
| Unsafe / unknown call | `__import__('os')`, `nope(1)` | positioned `undefined function '__import__'` / `undefined function 'nope'` |
| Literal division by zero | `1 / 0` | positioned `division or remainder by zero literal` |
| Array index | `a[5]` on `length="2"`, negative literal `a[-1]`, bool index | positioned `array index 5 out of bounds for length 2` / `array index -1 out of bounds for length 2` / `array index must be u32/u64/i32/i64 or an integer literal`; a signed i32/i64 runtime value that is negative or at/above the length exits 66 with `HTMLK_ARRAY_BOUNDS` |
| Non-boolean condition | `<if test="42">` | positioned `expected boolean expression, got number` |
| A bool used as a number (M2-UX27) | `<print value="flag"/>`, `0 + flag`, `u64(flag)`, `<if test="a < b">` for two flags | positioned `expected number expression, got bool: a stored bool is a condition, not a number` / `arithmetic operands must be integers, not boolean` / `u64(...) conversion requires an integer; a bool is a condition, not a number` / `bool values are compared with == and != only: < and > have no meaning for a condition` — each `HK202_TYPE` with a repair hint |
| A number or a literal where a bool belongs | `<let type="bool" value="3"/>`, `<set name="p.ok" value="1"/>`, `f(3)` for `a:bool` | positioned `expected bool expression, got number: a bool needs a condition, not a number` (`HK202_TYPE`) |
| A bool declaration this language does not have | `<array type="bool">`, `<let name="true">`, `<let type="bool"/>` | positioned `bool is not an array element type; keep one <let type="bool"> per flag` / `'true' is a bool literal, not a name` / `<let> of scalar type 'bool' requires value=` |
| Names | `hello-world`, `for`, redeclaration, duplicate function/parameter | positioned `invalid variable name ...` / `variable 'x' is already declared in this scope` / `function 'f' already defined` / `duplicate parameter 'a'` |
| Argument arity | `f(1, 2)` for `params="a:u64"` | positioned `function 'f' expects 1 arguments; got 2` |

### Known diagnostic limitations

- Target-level rules raised after a successful parse (`<program>` on the
  `kernel` target, the Ring3 user output contract) and
  `at least one <print> is required` carry no line/column: they are decisions
  about the whole document, not about one element. They still fail closed and
  name the rule, and the editor layer labels them as document-level instead of
  inventing a position.
- A position is the 1-based line and column of the opening `<` of the element,
  declaration, comment or processing instruction. It does not descend into an
  attribute value, so a bad expression is reported at its element, not at the
  offending token inside the quoted string.
- One attribute problem is reported per element. A source with several bad
  attributes needs several compile passes to reveal them all.
- `<repeat times="0"/>` and zero-length loop bodies are accepted; an empty loop
  is legal source that does nothing, not a diagnostic.
- The compiler rejects unknown attribute names, so future HTML-like attributes
  cannot be passed through unnoticed.

`python3 scripts/htmlk_check.py --json` reports the same `line`, `column`,
`code`, `message` and `hint` for every case above; the text view prints
`file:line:column` with the source line and a caret.

## Deterministic C generation

`compile_html(source, target=...)` is a pure function of the source string and
target name: it has no timestamps, no random values, no absolute paths and no
hash-order-dependent output. The same source therefore yields byte-identical C
across repeated calls, separate processes and different `PYTHONHASHSEED`
values, and the `compiler/htmlk.py` CLI writes exactly those bytes. The M0
example `examples/kernel.html` still compiles with the documented flags to a
real x86-64 relocatable object; that object build is a source-to-object check,
**not** a boot.

## Reproducing this boundary

~~~sh
python3 -m unittest tests.test_compiler_semantics -v
python3 scripts/htmlk_check.py --describe --json
python3 compiler/htmlk.py examples/kernel.html --out build/kernel.c
gcc -std=c11 -ffreestanding -fno-stack-protector -fno-pie -Wall -Wextra -Werror -c build/kernel.c -o build/kernel.o
~~~
