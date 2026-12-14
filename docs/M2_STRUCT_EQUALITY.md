# M2-UX26 — struct equality, and a struct value wherever the language takes one

**Development evidence, not external usability results.** This page describes the
step after [M2-UX25](M2_NESTED_STRUCTS.md#m2-ux25--a-whole-nested-member-is-one-value):
two values of one declared `<struct>` type now compare with `==` and `!=`, and a
struct-returning call is one struct value in every position the generated C can
build one — including straight into a struct parameter (`sum(make(...))`). It
keeps the existing safety contract (static types, fixed widths, deterministic
diagnostics, 64-iteration loops, 16 KiB output, 16 arrays, 8 slots per struct,
one 8-byte slot per field), adds no second parser, no interpreter, no new IR
node and no machine-code change.

## What is new

```html
<program>
  <struct name="Point"><field name="x" type="i64"/><field name="y" type="i64"/></struct>
  <function name="same" params="a:Point,b:Point" returns="u64">
    <if test="a == b"><return value="1"/></if><return value="0"/>
  </function>
  <function name="make" params="x:i64,y:i64" returns="Point">
    <let name="p" type="Point"/><set name="p.x" value="x"/><set name="p.y" value="y"/>
    <return value="p"/>
  </function>
  <main>
    <let name="p" type="Point"/><let name="q" type="Point"/>
    <let name="flag" type="u64" value="0"/>
    <if test="p == q"><set name="flag" value="1"/></if>   <!-- zero values are equal -->
    <set name="p.x" value="i64(-7)"/>
    <if test="p != q"><set name="flag" value="2"/></if>
    <print value="flag"/>                                  <!-- 2 -->
    <print value="same(p, make(i64(-7), i64(0)))"/>        <!-- 0: y differs -->
    <if test="make(i64(-7), i64(0)) == p"><print value="7"/></if>  <!-- 7 -->
    <halt/>
  </main>
</program>
```

- **One comparison, one declared type.** `==` and `!=` compare two values of
  **the same** declared struct type. A struct is still never a number: it is not
  an operand of arithmetic, a conversion, an ordering comparison or a print.
- **Where it is accepted.** Anywhere the language tests a condition: `<if
  test="…">`, `<while test="…">`, `<elseif test="…">`, `<switch expr>`'s
  neighbours through those forms, and the `and` / `or` / `not` combinations. The
  result is a boolean, so it is a condition, never a stored value (a `<let>`
  still stores an integer; write `<if>` and set a flag instead).
- **Which values it compares.** Generated C compares a struct variable, one
  struct array element (one checked index), a whole nested member (`r.tl`) or a
  struct-returning call. The typed IR, the direct N2/N3/N4 machine code and the
  browser compare struct **variables**; the other shapes keep the named
  `HK213_STRUCT_VALUE` gap (§ *Honest boundary*).
- **A call result is a struct value.** `same(p, make(i64(-7), i64(0)))` passes
  the returned value straight into a struct parameter, as `<let name="p"
  value="make(…)"/>` already did. No named copy is required first.

## Lowering: canonical slot equality, once per operand

Every field write stores one canonical 64-bit slot form — unsigned values
zero-extended, signed values sign-extended — so **two values are equal exactly
when every slot is bit-identical**. Both paths use that one fact.

### Generated C: one helper per struct, one call per comparison

```c
/* M2-UX26: equality of one Point value, slot by slot. */
static inline int htmlk_struct_eq_Point(struct htmlk_struct_Point left,
                                       struct htmlk_struct_Point right) {
  return (left.htmlk_f_x == right.htmlk_f_x)
         && (left.htmlk_f_y == right.htmlk_f_y);
}
```

A comparison is one call, `htmlk_struct_eq_Point(<left>, <right>)` (`!=` is the
same call negated). Both arguments are passed **by value**, exactly as a struct
parameter already is, so:

- each operand is built exactly once — a struct-returning call is not called
  twice, and a whole nested member is gathered once;
- one struct array element keeps its **one** bounds guard per operand;
- a nested struct needs no C sub-object: the four slots of `Rect`'s `tl`/`br`
  are compared by their flattened names (`tl.x`, `tl.y`, `br.x`, `br.y`) in
  declaration order, and `r.tl` is the gathered value M2-UX25 already defines;
- no aggregate ABI, `memcpy` or guessed layout appears anywhere.

The helper is `static inline`, so a struct nobody compares cannot break
`-Werror`. Kernel, Linux and Ring3 generated C all emit it.

### Typed IR: a conjunction of slot comparisons

The IR carries one flattened slot table per struct, so equality is expressed in
the nodes every backend already lowers:

```
a == b   ->   and( a.x == b.x , a.y == b.y )      (BoolOpIR of CompareIR)
a != b   ->   or ( a.x != b.x , a.y != b.y )
```

A one-field struct is exactly one `CompareIR`. There is **no `StructEqualIR`**
and no change to `compiler/native_x86.py` or `site/live/x86.mjs`: a backend that
compares integers compares structs. That is why the direct Linux ELF and the
browser-built HKEX print the same bytes as the generated C for the same source.

## Deterministic, positioned refusals

| Rule | Message (both front halves agree) |
| --- | --- |
| an ordering comparison on structs | `struct Point values are compared with == and != only: a value struct has no field order, so < is undefined; compare one field (p.x) instead` |
| two different struct types | `cannot compare struct Point with struct Mix: struct equality compares two values of one declared struct type, so read one field (p.x) or compare another Point value` |
| a struct compared with a number | the same message, reading `cannot compare struct Point with a number` |
| one field compared with a whole struct | the same message, reading `cannot compare i64 with struct Point` |
| the result stored or printed | `expected number expression, got boolean` — the rule every comparison already had |
| a struct array element, a call result or a whole nested member compared on the IR path | `HK213_STRUCT_VALUE`: *whole struct values (…) are generated-C only* |

## Honest boundary

- **Generated C** (kernel, Linux, Ring3) carries every accepted operand shape:
  variable, one struct array element, a whole nested member and a
  struct-returning call.
- **Typed IR, direct N2/N3/N4 machine code and the browser `/live/` backend**
  carry the comparison for two struct **variables** — a conjunction of scalar
  comparisons over the slots those backends already address. A struct array
  element, a call result or a whole nested member is a whole struct value those
  paths do not carry, so they refuse it by name with `HK213_STRUCT_VALUE`
  instead of lowering a different comparison. Build such a program without
  `--native`, or compare the fields one at a time.
- No struct literal, pointer, by-reference parameter, ordering comparison or
  `memcpy` of a member; no measured human or model usability study.
- **Not run here:** QEMU boot, CPL3 guest execution and physical hardware. The
  browser evidence is the Unicorn CPU oracle with the kernel's exact two-page
  layout, and CI's `test_browser_hkex_qemu.py` covers the real CPL3 guest for
  the shipped struct program.

## Where the evidence is

```sh
python3 -m unittest tests.test_struct_equality -v
python3 -m unittest tests.test_target_parity -v
python3 scripts/test_browser_hkex_cpu.py           # Unicorn, if installed
```

`tests/test_struct_equality.py` (21 tests) checks:

- **the emission side:** one `static inline` helper per struct comparing one
  slot per integer field in declaration order (including a nested struct's four
  dotted slots), one helper call per comparison, one evaluation of each operand
  (a struct-returning call and a nested member appear exactly once), one bounds
  guard per array-element operand, the helper on all three C targets, an
  uncompared struct under `-Werror`, and kernel/Ring3 freestanding objects;
- **the execution side:** one host `gcc -Werror` program printing recorded bytes
  for variables, a struct-returning call compared directly and passed straight
  to a struct parameter, one checked array element, a whole nested member, a
  mixed `u32`/`i64` struct, and value semantics in both directions (14 outputs);
  the same source through generated C and the direct Linux ELF (identical
  bytes); and the browser-built HKEX reporting the same six values on Unicorn,
  including the eight-slot maximum (eight slot comparisons, the browser IR's
  bound on boolean operands);
- **the IR side:** `and` of `==` per slot, `or` of `!=` per slot, a one-field
  struct as one comparison, and that the lowering introduces no node kind beyond
  `FieldIR` / `CompareIR` / `BoolOpIR`;
- **the refusals:** four positioned misuses with byte-identical messages from
  both front halves, the three `HK213_STRUCT_VALUE` operand shapes (with the
  `htmlk check --native` code and a successful `htmlk build` of the same
  source), and the `describe()` notes that state the rule.

`docs/TARGET_PARITY.md` adds the `struct_equality` row (`full` on Linux, Kernel,
Ring3 and Browser) and `tests/test_target_parity.py` re-derives it by compiling
the same fixture for every target, including a valid browser HKEX.

**Not claimed:** a general-purpose language, a struct order, an aggregate ABI on
the direct backends, or any measured performance improvement — a comparison
costs the same as the field comparisons it expands into.
