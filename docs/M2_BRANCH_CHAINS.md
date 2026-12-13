# M2-UX20 — flat branch chains (`<elseif>` / `<elif>`)

**Development evidence, not external usability results.** This page describes one
addition to the M2-UX11 ergonomics work in
[M2_LANGUAGE_ERGONOMICS.md](M2_LANGUAGE_ERGONOMICS.md): a flat multi-way branch.
It keeps the existing safety contract exactly as it is — static types, fixed
widths, short-circuit `and`/`or`/`not`, deterministic diagnostics, 64-iteration
and 16 KiB output bounds — and it adds no second parser, interpreter or
conditional form below the front end.

## What is new

```html
<program>
  <let name="score" value="85"/>
  <if test="score &gt;= 90">
    <print value="4"/>
  </if>
  <elseif test="score &gt;= 80">
    <print value="3"/>
  </elseif>
  <elif test="score &gt;= 70">
    <print value="2"/>
  </elif>
  <else>
    <print value="1"/>
  </else>
  <halt/>
</program>
```

Before this change the same decision had to be written as growing
`<else><if>` nesting, one level deeper per branch:

```html
<if test="score &gt;= 90">
  <print value="4"/>
  <else>
    <if test="score &gt;= 80">
      <print value="3"/>
      <else>
        <if test="score &gt;= 70">
          <print value="2"/>
          <else>
            <print value="1"/>
          </else>
        </if>
      </else>
    </if>
  </else>
</if>
```

- `<elseif test="…">` (alias `<elif>`) is a **statement-level sibling** of the
  `<if>` it continues. It is a new tag with one attribute, `test`, which is
  required and is checked as a boolean expression exactly like `<if test>`.
- A statement-level `<else>` **closes** the branch directly before it. It has
  no attributes, like the existing `<else>`, and it also makes the two-branch
  case legal as a flat pair (`<if>…</if><else>…</else>`).
- The existing nested form is unchanged: `<else>` as the final child of `<if>`
  still means that `<if>`'s alternative, and `<else>` inside an `<elseif>` is
  that branch's alternative. Sources written before this change parse, compile
  and generate identical C; the only new behaviour applies to sources that use
  the new tags.

## Placement rules (deterministic, positioned)

A chain element belongs to the nearest preceding branch in the same block:

- `<elseif>` must directly follow an `</if>`, `</elseif>` or `</elif>` at the
  same level. Anything else — a `<print>` before it, no branch before it, a
  different parent — is rejected at the `<elseif>` element.
- `<elseif>` cannot come after the `<else>` that closed the branch.
- A statement-level `<else>` must directly follow an `</if>`, `</elseif>` or
  `</elif>` at the same level and is that branch's last element. It closes a
  chain, and it also lets a plain two-way branch be written flat:
  `<if>…</if><else>…</else>` means exactly `<if>…<else>…</else></if>`. A second
  `<else>` for the same branch is rejected.
- Inside an `<if>` body, `<else>` keeps its original meaning *unless* an
  `<elseif>` chain was opened there; then it closes that chain, which is the
  nearest-preceding-`<if>` reading C and Python readers expect.
- Each of these refusals is one positioned diagnostic code, `HK108_CHAIN`,
  with a fix hint (`htmlk explain HK108_CHAIN`).

## Lowering: one tree, every backend

The parser rewrites a chain into the statement tree the language already had:
`<if>A</if><elseif>B</elseif><else>C</else>` becomes `if(A){…} else { if(B){…}
else {C} }`, with synthetic `<else>` nodes marked as chain nodes. Everything
below the front end sees ordinary `<if>`/`<else>` statements, so:

- generated C (`compiler/htmlk.py` + `compiler/function_codegen.py`) is
  **byte-identical** to the hand-nested spelling for the kernel, Linux and
  Ring3 targets;
- the typed IR (`compiler/ir.py`) lowers the chain to the same nested `IfIR`
  and the browser/HKEX and other IR consumers need no change;
- the direct machine-code backend (`compiler/native_x86.py`) emits the same
  branches it already emitted for nesting.

## Bounds stay the same shape

- The static work and output estimate takes the **largest** branch of a chain,
  not the sum, exactly as for nested else-if. Five exclusive branches of 4096
  bytes each are one 4096-byte worst path; five sequential prints are not.
- Every branch element is one `ast_nodes` entry and one `open_elements` level,
  where the nested spelling costs two levels per branch. An eleven-branch flat
  chain compiles where the equivalent nesting exceeds the 16-open-element
  limit — that is a real ergonomic gain, not a relaxed limit.
- The Ring3 report budget, expression limits, loop bounds, array bounds and
  function limits are untouched.

## Evidence and reproduction

```sh
python3 -m unittest tests.test_elseif -v
python3 scripts/htmlk.py run examples/elseif-kernel.html
python3 scripts/htmlk.py run --native examples/elseif-kernel.html
python3 scripts/htmlk.py fmt --check examples/elseif-kernel.html
python3 scripts/htmlk_check.py examples/elseif-kernel.html --target linux
python3 scripts/htmlk_explain.py HK108_CHAIN
python3 scripts/test_else.py        # needs gcc, xorriso and qemu-system-x86
```

`tests/test_elseif.py` proves, locally and in CI:

- generated C is byte-identical between the flat chain and the hand-nested form
  for `kernel`, `linux` and `user`, inside a function and inside a loop;
- `<elif>` lowers exactly like `<elseif>`;
- the generated C runs on a real host CPU (GCC `-O0`) and prints the recorded
  bytes; the direct native backend's ELF does too, with identical output;
- the typed-IR reference evaluator agrees with the nested program;
- the placement, attribute, text and duplicate-`<else>` refusals above;
- an eleven-branch chain compiles while the equivalent nesting is refused;
- the output budget still counts one worst branch;
- `describe()`/grammar JSON expose `<elseif>` with `<if>`'s parents and `test`
  as the only attribute, and `<elif>` as an alias rather than a second tag;
- `htmlk fmt` keeps both spellings, is idempotent, and the shipped example is
  already canonical;
- `htmlk_check --json` returns `HK108_CHAIN` with the exact line and column.

The kernel-target example is also part of the native kernel object corpus in
`tests/test_native_kernel.py` and the typed-IR/recorded-output corpus in
`tests/test_typed_ir.py`, and `scripts/test_else.py` now runs it a second time
through its existing Linux and real BIOS QEMU path: the guest's COM1 transcript
must be the chain's own output, and a source-mutated copy (score 85 → 95) must
print the other branch and change the ISO bytes. That QEMU run is the CI job's,
not this sandbox's — no QEMU is installed here.

## What this does not claim

- No UEFI, physical-hardware, Ring3 execution of this example or
  browser-native guest claim is made. The BIOS QEMU evidence is the existing
  `scripts/test_else.py` guest running this example and its source mutation;
  the image is the same generated-C path the nested spelling produces, byte for
  byte.
- No measured human or model usability result. The example is a reference
  program, not a study.
- No new runtime safety: a chain branch runs the same checked statements with
  the same bounds as the nesting it replaces.
