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
  Access always ends at **one integer field**; `r.tl` on its own is a whole
  struct value, which stays the documented generated-C-only form (§ *Honest
  boundary*).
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
| a whole nested member value | generated C: `r.tl is a whole struct Point member, not one field: …`; typed IR: `HK213_STRUCT_VALUE` |

The C-slot collision rule exists because the flat layout joins a path with `__`:
`a.b` and a literal field called `a__b` would otherwise address one slot, so the
declaration is refused instead of silently aliasing.

## Where the evidence is

```sh
python3 -m unittest tests.test_nested_structs -v
python3 scripts/htmlk.py run examples/nested-structs-kernel.html          # generated C
python3 scripts/htmlk.py run examples/nested-structs-kernel.html --native # direct ELF
python3 scripts/htmlk.py fmt --check examples/nested-structs-kernel.html
python3 scripts/build_browser_hkex.py \
    --source examples/user-programs/html-nested-struct-report.html --out /tmp/nested.hke
```

`tests/test_nested_structs.py` (19 tests) checks:

- the declaration side: `members`/`leaves`/`paths`, slot order, the IR
  `StructType` and `SetFieldIR`/`ArrayFieldIR` slots, the generated C struct and
  its four zero stores, and the one-slot read/write spelling;
- the execution side: the same Linux program through **generated C** (`gcc
  -Werror`, recorded 7 bytes) and through the **direct x86-64 ELF**, both printing
  `6, 11, 5, 8, 15, 0, nested ok`; the **browser-built HKEX** executed on Unicorn
  (QEMU's CPU core, the kernel's exact two-page layout) reporting `10, 27, -2`
  and `nested struct`;
- eleven positioned refusals, each produced by both front halves with the same
  message, plus the three whole-value cases where the IR refuses by name;
- the shipped examples compile for kernel/Linux/Ring3, `fmt` keeps them
  canonical, and `describe()` states the nesting rules so an agent reads them
  before its first attempt.

**Not run here:** QEMU boot, CPL3 guest execution and physical hardware. Ring3 is
covered by the C path plus the browser image on a CPU core; booting the Ring3
example is the existing `scripts/build_boot.py --user-app-image` /
`scripts/test_native_ring3.py` harness.

## Honest boundary

- A whole **nested** struct value (`r.tl` read as a value, `<set name="r.tl"
  value="…"/>`, `<let type="Point" value="r.tl"/>`) is refused in every path.
  Unlike a whole `Point` variable it has no flat C object of its own; supporting
  it would need either per-leaf copy statements or a compound literal, which is a
  different shape from the one M2-UX23 emits for variables, array elements and
  calls. The message names the repair (write the leaf fields) instead of
  inventing a second copy shape.
- A whole struct value in general (M2-UX23) is still generated-C only: the typed
  IR and the direct machine-code backends refuse it with `HK213_STRUCT_VALUE`, and
  so does the browser. Nesting does not change that gap; see
  [target parity](TARGET_PARITY.md).
- No struct literal, pointer, comparison or by-reference parameter; no measured
  human or model usability study.
