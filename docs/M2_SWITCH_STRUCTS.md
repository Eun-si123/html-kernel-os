# M2-UX21 — expression power: `<switch>` and struct members

**Development evidence, not external usability results.** This page describes
one addition to the M2-UX11 ergonomics work in
[M2_LANGUAGE_ERGONOMICS.md](M2_LANGUAGE_ERGONOMICS.md), next to the flat branch
chains of [M2_BRANCH_CHAINS.md](M2_BRANCH_CHAINS.md). It keeps the existing
safety contract exactly as it is — static types, fixed widths, deterministic
diagnostics, the 64-iteration, 16 KiB output and 16-array bounds — and it adds
no second parser, no interpreter and no conditional form below the front end.

## What is new

### 1. One subject, many branches: `<switch>`

```html
<let name="mode" value="2"/>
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
```

- `<switch expr="…">` holds one typed expression and only `<case>`/`<default>`
  children.
- `<case value="…">` holds a branch body and exactly one **integer literal**
  (decimal or `0x` hexadecimal, optionally signed). A case value is settled
  before the program runs, like C's `constant-expression` and Zig's
  comptime-known prong — a name or a second expression is refused.
- `<switch>` dispatches on integer literals only, so a `bool` is not a switch
  subject (`<switch expr="flag">` is refused as `HK202_TYPE`) and `true`/`false`
  are not case values (`HK110_SWITCH`). A flag has exactly two outcomes, and the
  exhaustive form for them is `<if test="flag">…<else>…</else></if>`: its
  `<else>` branch is the false case. A bare flag subject and a bool case value
  each carry a hint that names this repair (`tests/test_bool_type.py`); a
  computed bool subject is positioned at the `<switch>` tag (see the refusal
  table). There is no bool switch to make
  exhaustive; whether `true`/`false` case labels should exist is an open design
  question, not implemented here.
- `<default>` holds the branch that runs when no case matches. It has no
  attributes and must be the last child of the switch.
- A switch with no `<case>` is refused: use the statements directly, or an
  `<if>`. At most 64 cases are accepted on kernel/Ring3, and 4,096 on Linux
  (`MAX_SWITCH_CASES` / `MAX_LINUX_SWITCH_CASES`), which is also the depth
  bound of the lowered chain.

### 2. A struct as a parameter and as an array element

```html
<struct name="Point">
  <field name="x" type="i64"/>
  <field name="y" type="i64"/>
</struct>
<function name="area" params="p:Point, scale:i64" returns="i64">
  <set name="p.x" value="p.x * scale"/>
  <return value="p.x * p.y"/>
</function>
<array name="pts" type="Point" length="3"/>
<set name="pts[1].x" value="7"/>
<print value="pts[1].x"/>
<print value="area(p, 2)"/>
```

- `params="p:Point"` declares a **by-value** struct parameter. The callee owns a
  copy of every field slot, exactly as a C struct argument does: writing
  `p.x` inside the function never changes the caller's variable (verified on a
  real CPU in CI). A whole struct variable is passed; a field, an array element
  or a number is refused with a message naming the parameter and the type, so a
  copy is never implied silently.
- `<array name="pts" type="Point" length="3"/>` declares a fixed-length array of
  struct values. Every element starts as a zero-initialised struct value, the
  element type is a declared `<struct>` name, and `values=` is refused because
  its literals are integers.
- `pts[i].x` reads one field of one element and `<set name="pts[i].x"
  value="…"/>` writes it. Both go through the *same* index rule and the same
  runtime bound guard as a scalar array (`u32`/`u64`/`i32`/`i64`/literal index,
  `htmlk_checked_index`), so a struct element can never be less checked than a
  scalar one. A whole element (`pts[0]`) is not a value of this subset: read or
  write one field.

## Lowering: one tree, every backend

The parser lowers a switch while it reads it, into the statement tree the
language already had. `switch{case A; case B; default C}` becomes

```
if (subject == A) { … } else { if (subject == B) { … } else { …C… } }
```

so generated C for `kernel`, `linux` and `user` is **byte-identical** to the
hand-written nested `<if>/<else>` spelling, the typed IR lowers to the same
`IfIR` chain, and `compiler/native_x86.py` needs no new instruction. No
`<switch>` node exists below the parser; there is no second conditional form for
a backend to disagree about.

The subject is evaluated **exactly once**. When it is a bare variable or an
integer literal it is compared directly; anything else (a call, arithmetic, a
field) is bound to one temporary `<let>` named `htmlk_switch_N` in front of the
chain, so `switch expr="f(3) + 1"` costs one call, as in C and Zig. The whole
`expr` attribute text is measured against the shared 256 UTF-8 byte expression
bound (`MAX_EXPRESSION_BYTES`), spaces included, before that fast path, so a
padded subject over the bound is refused with
`expression must contain 1..256 UTF-8 bytes` (`HK100_COMPILE`) like every other
attribute expression. The
temporary is an ordinary statement in the same block: it is counted against
`ast_nodes`, appears in the typed IR, and no user name in that block is shadowed
(the compiler picks the first free `htmlk_switch_N`).

Because a switch *is* an `if`/`else` tree, `<break/>` and `<continue/>` written
inside a case body belong to the enclosing loop, exactly as they would inside an
`<if>`: a case has no fall-through, so there is nothing in the switch itself to
break out of. A `<return>` inside a case body returns from the function, and a
case body is one normal block with its own local scope.

Case values are compared after normalisation (`0x10` and `16` are the same
value), which is what makes the duplicate rule meaningful. A case value outside
the subject's declared type is refused with the ordinary literal-range
diagnostic (`HK202_TYPE`), and a negative case needs a signed subject.

## Deterministic, positioned refusals

| Rule | Code | Message |
| --- | --- | --- |
| a switch with no `<case>` | `HK110_SWITCH` | `a <switch> needs at least one <case>; write <case value="..."> or use <if>/<elseif>` |
| two cases with the same value | `HK110_SWITCH` | `duplicate <case> value 0x1 in one <switch>; every case value must be different, as in C and Zig` |
| `<case>` after the `<default>` | `HK110_SWITCH` | `<case> cannot follow the final <default>; put every <case> before the <default> that ends the switch` |
| a second `<default>` | `HK110_SWITCH` | `a <switch> may contain at most one <default>` |
| a case value that is not a literal | `HK110_SWITCH` | `<case> value 'x' must be an integer literal (decimal or 0x hexadecimal)` |
| a `true`/`false` case value | `HK110_SWITCH` | the same message for `true`/`false`; the hint names `true`/`false` as bool literals and the exhaustive `<if test="flag">…<else>…</else></if>` form |
| a bare `bool` switch subject (`<switch expr="flag">`) | `HK202_TYPE` | positioned at the first `<case>` of the lowered comparison: `comparison operands must be integers, not boolean`; the hint says `<switch>` matches integer `<case value="N">` literals and names the same `<if>/<else>` form |
| a computed `bool` switch subject (`<switch expr="flag == true">`) | `HK202_TYPE` | the subject is stored in a synthetic `<let>` positioned at the `<switch>` tag, so `expected number expression, got boolean` reports there with the general comparison-as-condition hint, not at the first `<case>` |
| more than 64 cases on kernel/Ring3, or more than 4,096 on Linux | `HK110_SWITCH` | `a <switch> supports at most 64 <case> elements, which also bounds the lowered branch depth` (Linux: `a <switch> supports at most 4096 <case> elements, which also bounds the lowered branch depth`) |
| a `<switch expr>` over 256 UTF-8 bytes | `HK100_COMPILE` | positioned at the `<switch>` tag: `expression must contain 1..256 UTF-8 bytes`; the whole attribute text counts, spaces included, so a padded bare literal or name is refused like any other attribute expression |
| `<case>`/`<default>` outside a switch | `HK101_TAG` | `<case> is not allowed under <onboot>` |
| `<else>`/`<elseif>` after a switch | `HK108_CHAIN` | `an <else> cannot continue a <switch>; put at most one final <default> inside that switch` |
| native Ring3 frame or code page overflow | `HK212_NATIVE_SCOPE` | The diagnostic gives the requested bytes and page limit. |

`htmlk explain HK110_SWITCH` and `htmlk explain HK212_NATIVE_SCOPE` carry a
minimal failing example next to a minimal fixed one, and
`tests/test_htmlk_explain.py` re-derives both from the real tools, so the
catalog cannot drift from the compiler.

## Bounds stay the same shape

- A switch costs one `ast_nodes` entry per branch (the `<case>` element becomes
  one `<if>`), and its `if` nesting is bounded by the case limit (64 on
  kernel/Ring3, 4,096 on Linux); a
  statement-level switch adds one open-element level exactly like `<if>`.
- The static work and output estimate takes the **largest** branch, not the sum,
  exactly as for exclusive `<if>/<else>`. Ring3's eight-report budget counts one
  worst path through a switch.
- A struct array is one `<array>` declaration: on kernel/Ring3 at most 16
  arrays of at most 64 elements each; on Linux at most 65,536 arrays of at most
  65,536 elements each (a struct array lives on the stack, so the 134,217,728
  element top-level numeric limit does not apply), and every element field is
  one 8-byte slot.
- No limit was relaxed: array length, loop count, output bytes, function count,
  parameter count and call depth are unchanged.

## Direct x86-64

Linux ELF, Ring3 HKEX and kernel objects use [the same field layout and
parameter copies](NATIVE_BACKEND.md#211-aggregate-layout-and-calls). A dynamic
row index is checked once before converting it to a word offset. Stores preserve
that offset while evaluating the value, including nested calls. Scalar arrays
read through computed indices in a store destination must stay in memory too.

Since M2-UX28 the browser IR exporter and the `/live/` x86 lowering carry
struct parameters, whole struct values and struct arrays as well as ordinary
local structs and their fields (see [target parity](TARGET_PARITY.md)).

## Evidence and reproduction

```sh
python3 -m unittest tests.test_switch_structs -v
python3 scripts/htmlk.py fmt --check examples/switch-structs-kernel.html
python3 scripts/htmlk_check.py examples/switch-structs-kernel.html --target linux
python3 scripts/htmlk.py explain HK110_SWITCH
python3 scripts/htmlk.py explain HK212_NATIVE_SCOPE
python3 scripts/htmlk.py check --native examples/switch-structs-kernel.html
```

`tests/test_switch_structs.py` checks the following properties.

- generated C is byte-identical to the hand-nested `<if>/<else>` spelling for
  `kernel`, `linux` and `user`;
- the typed IR lowers a switch to the same `IfIR` chain, and a struct parameter
  to a `StructType` binding, and a struct array to `ArrayDeclIR` +
  `ArraySetFieldIR` + `ArrayFieldIR`;
- a complex subject is evaluated once through one temporary, and a bare
  variable subject needs no temporary;
- switches work inside functions, loops and other switches, and the Ring3
  report budget counts one branch;
- `describe()`/grammar JSON expose `<switch>`, `<case>` and `<default>` with the
  attributes and parents the parser enforces, and `htmlk fmt` keeps a switch
  canonical and idempotent (the shipped example is already canonical);
- every rejection above, with its exact code, and byte-identical messages from
  the generated-C path and the typed IR;
- the generated C of the example and of a differential corpus runs on a real
  host CPU under GCC `-fsanitize=undefined` and prints the recorded bytes,
  including a struct-array bounds fault (`HTMLK_ARRAY_BOUNDS`, exit 66);
- the typed-IR reference evaluator produces exactly the recorded example output;
- the Linux direct ELF agrees with the expected results, GCC and the typed IR
  evaluator, including the last field of row 63 and two independent copies
  of a single argument.

Merged as PR #216 (squash `f9b2c5b`): PR head `a445909` passed
`Validate prototype` `49090654634` (10m31s, including the QEMU steps), `CodeQL`,
`Agent standards integrity`, `Gitleaks` and dependency review; the merge commit's
own `Validate prototype` run was cancelled as superseded when `main` advanced,
and `Validate prototype` `49092545755` succeeded on `b3c4fd7`, a `main` commit
that contains the merge. The branch was rebased onto `main` `f14a7f4`.

Run `python3 scripts/test_native_linux.py` for Linux ELF execution and
`python3 scripts/test_native_kernel.py` for BIOS QEMU, including
`examples/switch-structs-kernel.html`. The full example exceeds the user
report budget. `python3 scripts/test_native_ring3.py` uses a smaller
three-field program for ordered CPL3 report comparisons and a separate
out-of-range read to check repeatable fault recovery.

## Design context

- C requires every `case` value to be a unique integer constant expression and
  allows at most one `default`; Zig additionally rejects overlapping prongs and
  has no fall-through, so a case never depends on the previous branch running.
  This subset takes the no-fall-through, unique-value shape and adds the
  `<default>`-last rule that belongs to an if/else lowering, which is why a
  duplicate or a misplaced default is a compile error rather than a silent
  first-match.
- C passes struct arguments by value (a copy of every field) and arrays of
  structs by pointer; this subset has no pointers, so it takes the value half:
  a parameter is a copy and a struct array element is reached with one guarded
  index and one explicit field. A field or an element is never copied
  implicitly, so the reader always sees which value moves.

## What this does not claim

- No UEFI, physical-hardware, Ring3 execution of this example or
  browser-native guest claim.
- No measured human or model usability result.
- No struct pointer, reference or ordering comparison; those keep their existing
  refusals. A whole struct value (a struct return or a whole-struct copy) was
  added later as M2-UX23 and reaches every backend since M2-UX28, one block of
  slots copied slot by slot (see [target parity](TARGET_PARITY.md)).
