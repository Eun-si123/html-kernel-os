## What this changes

**M2-UX24 — a value struct may nest another value struct by value.**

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

This is the step after #252 (whole struct values): until now a value type could
only be a flat record of integers, so realistic data (`Rect { tl, br }`,
`Task { regs, id }`) had to be spelled out field by field at every call site.

- A `<field type="…">` may name **another declared `<struct>`**. The member type
  is resolved after the whole document is read, so a struct may be declared
  after the struct that nests it.
- Access writes the whole member path: `r.tl.x`, `pts[i].tl.x`,
  `<set name="r.tl.x" value="…"/>`, `<set name="pts[i].tl.x" value="…"/>`. It
  always ends at **one integer field**, so every existing safety rule (fixed
  widths, one guarded index, one positioned diagnostic) is unchanged.
- `params="r:Rect"` (by-value copy), `returns="Rect"`, `<array type="Rect">` and
  the whole-value copies from #252 keep working, including for nested types.

## One flattened slot table, every backend

The document pass (`language.flatten_structs`) is the **only** place nesting is
expanded: each struct gets `leaves` (one 8-byte slot per integer field, in
declaration order, named by its dotted path) and `paths` (every member path,
intermediate or leaf, to its type). Everything below reads that one table, so no
backend grew a second aggregate shape:

| Consumer | Change |
| --- | --- |
| generated C (`kernel`/`linux`/`user`) | dotted path becomes one slot name: `uint64_t htmlk_f_tl__x;` |
| typed IR (`compiler/ir.py`) | `StructType` lists `tl.x`…; `FieldIR`/`SetFieldIR` carry the dotted path and its slot index |
| direct N2/N3/N4 (`compiler/native_x86.py`) | **not touched** — it already laid out one slot per field and addressed the *index* |
| browser `/live/` (`site/live/x86.mjs`) | accepts a dotted struct field name; same slot, index and stride |

Limits did not move: **8 slots after expansion, 4 nesting levels, 16 structs**, 64
loop iterations, 16 KiB output, 16 arrays.

## Refusals (same positioned message in both front halves)

- a member of an undeclared struct (forward references are fine; only a missing
  declaration fails);
- a struct that contains itself — the chain is in the message: `A -> B -> A`;
- a path that walks through an integer field: `field 'tl.x' of struct Rect is
  i64, not a struct; r.tl.x has no fields`;
- more than eight slots after expansion, or deeper than four levels;
- two member paths that flatten to one slot name (`a.b` and a literal `a__b`);
- an unknown leaf, with every declared path listed in the message.

A whole **nested** member value (`r.tl` as a value, `<set name="r.tl" value="p"/>`)
keeps the documented gap: the generated-C path refuses it with the repair in the
message and the typed IR refuses it with `HK213_STRUCT_VALUE`. Supporting it would
need a second copy shape (per-leaf stores or a compound literal) that the other
backends do not have, so the split stays honest rather than silently different.

`describe()` gains one note stating the nesting rules and the two limits, and
`hint_for` answers each new message with its repair, so an agent reads the rule
before its first attempt and gets a fix after a refusal.

## Evidence (local, this revision `4f79240`)

| Check | Result |
| --- | --- |
| `tests/test_nested_structs.py` (new) | **19 tests OK** — layout, IR slots, generated-C struct/zero-stores, four levels, whole-value copy/return, 11 refusals byte-identical in both front halves, 3 `HK213` gap cases |
| `examples/nested-structs-kernel.html` via host `gcc -Werror` | prints `6, 11, 5, 8, 15, 0, nested ok` |
| the same example through the direct Linux ELF (`--native`) | **same 7 lines** |
| `examples/user-programs/html-nested-struct-report.html` | Ring3 C path compiles; browser-built HKEX executed on Unicorn reports `10, 27, -2` and `nested struct` |
| `tests.test_structs`, `test_struct_values`, `test_switch_structs`, `test_target_parity`, `test_htmlk_explain`, `test_agent_diagnostics`, `test_public_language_grammar`, `test_live_pages`, `test_htmlk_fmt`, `test_native_kernel`, `test_native_ring3` | OK |
| full `unittest discover -s tests` | failure set **byte-identical to `origin/main` `0e1a0c8`** in this container (QEMU/linker/libubsan environment gaps only) |
| `htmlk fmt --check` on both new examples | already canonical |

**NOT RUN here:** BIOS QEMU boot of the new kernel example, CPL3 guest execution of
the new Ring3 example and physical hardware. The kernel example is added to
`tests/test_native_kernel.py`'s corpus (the same list the QEMU proof boots), so CI
covers it in the existing QEMU job.

## Docs

- new [docs/M2_NESTED_STRUCTS.md](https://github.com/Eun-si123/html-kernel-os/blob/feat/nested-value-structs/docs/M2_NESTED_STRUCTS.md) (contract, lowering table, every refusal, evidence, honest boundary);
- `M2_LANGUAGE_CONTRACT.md`, `LANGUAGE_HUMAN_AGENT.md`, `NATIVE_BACKEND.md`, `TARGET_PARITY.md`, `ROADMAP.md`, `STATUS.md` updated.

## Review notes

- Two existing tests changed on purpose: `tests/test_structs.py` renames the
  "nested field access" case to "field access through an integer field" (that
  shape is now legal syntax with a precise refusal), and `tests/test_struct_values.py`
  narrows its single value-struct-note filter because the grammar now has a
  second, nesting note. No assertion was weakened — both new expectations are
  stricter about wording than the old generic message.
- `compiler/native_x86.py` is untouched, as the parallel N2-11 work requires.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
