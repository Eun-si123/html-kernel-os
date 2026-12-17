# M2-UX24 — value structs that nest by value

**Development evidence, not external usability results.** This page describes the
step after [M2-UX21](M2_SWITCH_STRUCTS.md) and M2-UX23 (whole struct values, PR
#252): a declared `<struct>` may now be a `<field>` type, so a value type
composes out of other value types. It keeps the existing safety contract — static
types, fixed widths, deterministic diagnostics, 64-iteration loops, 16 KiB output,
16 arrays and one 8-byte slot per field — and it adds no second parser, no
interpreter and no new backend shape.

## What is new

```html
<kernel arch="x86_64">
  <!-- The member type is resolved after the whole document is read, so a struct
       may be declared after the struct that nests it. -->
  <struct name="Rect">
    <field name="tl" type="Point"/>
    <field name="br" type="Point"/>
  </struct>
  <struct name="Point">
    <field name="x" type="i64"/>
    <field name="y" type="i64"/>
  </struct>
  <function name="width" params="r:Rect" returns="i64">
    <return value="r.br.x - r.tl.x"/>
  </function>
  <onboot>
    <let name="r" type="Rect"/>
    <set name="r.tl.x" value="i64(2)"/>
    <set name="r.br.x" value="i64(8)"/>
    <print value="width(r)"/>
    <array name="rects" type="Rect" length="3"/>
    <let name="i" type="u64" value="2"/>
    <set name="rects[i].br.x" value="i64(20)"/>
    <print value="rects[i].br.x - r.tl.x"/>
    <halt/>
  </onboot>
</kernel>
```

- **A member is one integer field or one declared struct.** `params="r:Rect"`,
  `returns="Rect"`, `<array type="Rect">`, `<let type="Rect">` and whole-struct
  copies keep working exactly as before; the parameter is still a copy of every
  slot, so writing `r.br.x` inside the callee never changes the caller.
- **One access path, written out.** `r.br.x`, `pts[i].br.x`,
  `<set name="r.br.x" value="…"/>` and `<set name="pts[i].br.x" value="…"/>` are
  the accepted spellings: the base, the optional index, then the member path.
  A path that ends at one integer field is a slot read or write; a path that ends
  at a declared struct (such as `r.tl`) is a whole value of that struct type and
  is copied as one (M2-UX25 below).
- **Limits are the slot limits.** A struct holds at most **8** slots after nested
  structs are expanded (so `Rect { tl: Point, br: Point }` with two-field
  `Point` uses 4), nests at most **4** levels deep, and there are still at most
  16 structs. No other limit moved.

## Lowering: one flattened slot table

The document pass (`language.flatten_structs`) is the only place nesting is
expanded. Every declared struct gets

- `members` — what the source declares, `(name, type text)`, where the type text
  is an integer type or another struct name;
- `leaves` — the **flattened** slot table, `(dotted path, integer type)` in
  declaration order;
- `paths` — every member path, intermediate or leaf, to its type text, so one
  lookup answers `r.tl` (a `Point`) and `r.tl.x` (an `i64`) the same way.

That table is what every consumer reads, which is why nesting costs no new code
below the front end:

| Consumer | What it sees |
| --- | --- |
| generated C (`kernel`, `linux`, `user`) | `struct htmlk_struct_Rect { uint64_t htmlk_f_tl__x; … }` — a dotted path becomes one slot name with `__` |
| typed IR (`compiler/ir.py`) | `StructType("Rect", (("tl.x", Type.I64), …))`; `FieldIR`/`SetFieldIR` carry the dotted path and its slot index |
| direct N2/N3/N4 machine code (`compiler/native_x86.py`) | unchanged: it always laid out one 8-byte slot per declared field and addressed field *index* |
| browser `/live/` (`site/live/x86.mjs`) | unchanged apart from accepting a dotted struct field name: same slot, same index, same stride |

A struct array keeps one guarded index; its row stride is the leaf count, so the
guard and the static literal check are exactly the scalar-array rules. A by-value
struct parameter copies the leaf count of slots, which is again what the existing
aggregate copy already did.

## Deterministic, positioned refusals

| Rule | Message (all paths agree) |
| --- | --- |
| a member of an undeclared struct | `unknown struct type 'Nope' in field 'tl' of struct 'Rect'; field type must be u32/u64/i32/i64 or a declared <struct name="Nope">` |
| a member type that is not a width | the same message with the malformed name quoted |
| a struct that contains itself | `a struct type cannot contain itself by value: A -> B -> A; …` — the chain names every step |
| nesting deeper than 4 | `field 'n.n.n.n.n' of struct 'L0' nests 5 structs deep; a value struct may nest at most 4 levels` |
| more than 8 slots after expansion | `struct 'Rect' has 10 field slots once nested structs are expanded; …` |
| two paths that flatten to one C slot | `fields 'a.b' and 'a__b' of struct 'Rect' would share the generated slot name 'htmlk_f_a__b'; …` |
| an unknown leaf | `struct Rect has no field 'br.z'; it declares tl.x, tl.y, br.x, br.y` |
| a path that walks through an integer field | `field 'tl.x' of struct Rect is i64, not a struct; r.tl.x has no fields` |
| a whole nested member value | accepted on every backend since M2-UX28 (§ below) |
| two nested members whose generated helper names would collide | `nested members A._b and A_.b would share the generated helper name 'htmlk_gather_A__b'; …` |

The C-slot collision rule exists because the flat layout joins a path with `__`:
`a.b` and a literal field called `a__b` would otherwise address one slot, so the
declaration is refused instead of silently aliasing.

## M2-UX25 — a whole nested member is one value

Nesting is only useful if a part is itself usable. `r.tl` is a `Point`, so it
now goes wherever a `Point` value belongs, and it is a copy target as well:

```html
<struct name="Rect">
  <field name="tl" type="Point"/>
  <field name="br" type="Point"/>
</struct>
<struct name="Point">
  <field name="x" type="i64"/>
  <field name="y" type="i64"/>
</struct>
<function name="sum" params="p:Point" returns="i64">
  <return value="p.x + p.y"/>
</function>
<function name="echo_tl" params="r:Rect" returns="Point">
  <return value="r.tl"/>          <!-- a nested member returned by value -->
</function>
<onboot>
  <let name="r" type="Rect"/>
  <set name="r.tl.x" value="i64(2)"/><set name="r.tl.y" value="i64(3)"/>
  <let name="p" type="Point" value="r.tl"/>   <!-- read one member as a value -->
  <print value="sum(r.br)"/>                  <!-- pass one to a parameter -->
  <set name="r.tl" value="r.br"/>             <!-- write one member whole -->
  <array name="rects" type="Rect" length="3"/>
  <set name="rects[i].br" value="p"/>         <!-- one checked index, one copy -->
</onboot>
```

- **Accepted forms.** A whole nested member is a copy *source* for `<let
  type="Point" value="r.tl"/>`, `<set name="q" value="r.tl"/>`, `<set
  name="pts[i]" value="r.tl"/>`, a `Point` parameter (`sum(r.tl)`) and
  `<return>`; it is a copy *target* for `<set name="r.tl" value="…"/>` and `<set
  name="rects[i].br" value="…"/>`. A source may be a struct variable, a struct
  array element, a call that returns the struct, or another whole nested member
  (`r.tl` from `r.br`), at any accepted nesting depth (`bx.lo.tl`).
- **Value semantics both ways.** The destination owns its slots: writing the
  copy never changes the origin, and writing the origin never changes the copy —
  the same rule a `Struct` variable copy already had, now for a member.
- **One checked index.** A `rects[i].br` copy names its parent lvalue once, so
  the bounds guard runs once per copy rather than once per slot.

### Lowering: two named helpers per nested member

A value struct is a flat record of 8-byte slots, so a member such as `r.tl` is
**not** a C sub-object and C's own aggregate assignment cannot move it. The
generated C therefore carries two `static inline` helpers per nested member,
built from the same flattened table every other consumer reads:

```c
/* M2-UX25: Rect.tl as one Point value. */
static inline struct htmlk_struct_Point htmlk_gather_Rect_tl(
    const struct htmlk_struct_Rect *source) {
  struct htmlk_struct_Point value;
  value.htmlk_f_x = source->htmlk_f_tl__x;
  value.htmlk_f_y = source->htmlk_f_tl__y;
  return value;
}
static inline void htmlk_scatter_Rect_tl(
    struct htmlk_struct_Rect *target, struct htmlk_struct_Point value) {
  target->htmlk_f_tl__x = value.htmlk_f_x;
  target->htmlk_f_tl__y = value.htmlk_f_y;
}
```

`htmlk_gather_<Struct>_<path>` reads the member's slots into the member's own
struct type and `htmlk_scatter_<Struct>_<path>` writes a value back into those
slots, so a copy is one call on the parent lvalue: no C sub-object, no guessed
layout, no `memcpy` of a presumed contiguous range and no second aggregate shape
in any backend. They are `static inline`, so a member nobody copies cannot break
`-Werror` with an unused function.

## Where the evidence is

```sh
python3 -m unittest tests.test_nested_structs -v
python3 -m unittest tests.test_nested_struct_values -v
python3 scripts/htmlk.py run examples/nested-structs-kernel.html          # generated C
python3 scripts/htmlk.py run examples/nested-structs-kernel.html --native # direct ELF
python3 scripts/htmlk.py fmt --check examples/nested-structs-kernel.html
python3 scripts/build_browser_hkex.py \
    --source examples/user-programs/html-nested-struct-report.html --out /tmp/nested.hke
```

`tests/test_nested_structs.py` (20 tests) checks:

- the declaration side: `members`/`leaves`/`paths`, slot order, the IR
  `StructType` and `SetFieldIR`/`ArrayFieldIR` slots, the generated C struct and
  its four zero stores, and the one-slot read/write spelling;
- the execution side: the same Linux program through **generated C** (`gcc
  -Werror`, recorded 7 bytes) and through the **direct x86-64 ELF**, both printing
  `6, 11, 5, 8, 15, 0, nested ok`; the **browser-built HKEX** executed on Unicorn
  (QEMU's CPU core, the kernel's exact two-page layout) reporting `10, 27, -2`
  and `nested struct`;
- eleven positioned refusals, each produced by both front halves with the same
  message, plus the whole-value cases where the C path carries the copy and the
  IR refuses by name;
- the shipped examples compile for kernel/Linux/Ring3, `fmt` keeps them
  canonical, and `describe()` states the nesting rules so an agent reads them
  before its first attempt.

`tests/test_nested_struct_values.py` (16 tests) is the M2-UX25 contract: the
gather/scatter helper shape, one checked index per nested copy, a member three
levels deep, a copy inside an `if` block, an unused helper that cannot break
`-Werror`, kernel and Ring3 C compiled as freestanding objects, eleven positioned
refusals (ten misuse cases plus the helper-name collision), the lowered slot
block on the IR side (M2-UX28 replaced the old refusals), and one host-`gcc`
program that prints the recorded bytes (including value semantics in both
directions).

**Not run here:** QEMU boot, CPL3 guest execution and physical hardware. Ring3 is
covered by the C path plus the browser image on a CPU core; booting the Ring3
example is the existing `scripts/build_boot.py --user-app-image` /
`scripts/test_native_ring3.py` harness.

## Honest boundary

- A whole **nested** struct value is one run of slots under its member path on
  every backend since M2-UX28: the generated C gathers and scatters it by name,
  and the typed IR, the direct N2/N3/N4 machine code and the browser `/live/`
  backend copy that run slot by slot (the IR node carries the member path and its
  first slot; see [NATIVE_BACKEND §2.1.1](NATIVE_BACKEND.md#211-aggregate-layout-and-calls)).
  The old `HK213_STRUCT_VALUE` refusal no longer exists.
- A whole struct value in general (M2-UX23) follows the same rule; see
  [target parity](TARGET_PARITY.md).
- `==` and `!=` compare two values of one declared struct type (M2-UX26); a
  value struct still has no field order, literal, pointer or by-reference
  parameter, and no `memcpy` of a member or measured human or model usability
  study exists. See [struct equality](M2_STRUCT_EQUALITY.md).
