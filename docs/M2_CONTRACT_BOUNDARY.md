# M2 contract, bool-dispatch and alias boundary — Blood-inspired design notes

**Status: design boundary and proposal for owner review, not implemented
syntax.** This page records where HTMLK stands on the three Blood-inspired
items that were left open after the December 2026 alignment work (target
privileges in `describe`, named rejection codes, range-fact soundness tests).
Nothing in this document adds a tag, attribute, IR node, exit code or codegen
path; the compiler accepts and rejects exactly the sources it did before.

## Reference point: `anomalyco/blood`

The useful part of Blood's design for HTMLK is not its ownership checker or
effect system (both are pre-alpha and would duplicate what HTMLK already keeps
simple). It is the **function contract as a runtime guard with blame**:

- `requires cond` runs at function entry and `ensures { r => cond }` at exit.
  A failed `requires` blames the caller/call site; a failed `ensures` blames
  the callee.
- The compiler is **not** an SMT prover: contracts are runtime checks that also
  feed the range prover and optimiser, and a call to a non-total function inside
  a contract is refused (`totality_violation`) rather than assumed.
- The project states its own limits (pre-alpha, compatibility not promised).

Sources: <https://blood-lang.org/> and
<https://github.com/anomalyco/blood> (checked 2026-12-31). The earlier
comparison notes that fed this page are not part of the repository.

## What HTMLK already fixes today (verified in source)

| Area | Current boundary | Owner in source/tests |
| --- | --- | --- |
| Function effects | A `<function>` is externally side-effect-free: text and numeric `<print>`, hardware access, mutable global state and arbitrary calls are refused. The one output form allowed inside a function is the Linux-only raw-`bytes` `<print value="buf" length="n"/>` (with optional `offset=` slice start). The per-target privilege table is published by `describe --json` as `capabilities.privileges` (derived from `compiler/ir.py`'s `PRIVILEGES`) and `capabilities.print.inside_function_forms`. | `docs/M2_LANGUAGE_CONTRACT.md`, `compiler/ir.py`, `tests/test_agent_docs_sync.py` |
| `bool` dispatch | `<switch>` lowers to the existing `<if>/<else>` tree and dispatches only on integer literals. A `bool` subject is refused as `HK202_TYPE` and `<case value="true">`/`"false"` as `HK110_SWITCH`; both hints name the exhaustive two-outcome form `<if test="flag">...<else>...</else></if>`. There is no bool switch, so there is no non-exhaustive bool switch to warn about. | `compiler/parser_core.py` (`_lower_switch`), `compiler/hint_rules.py`, `docs/M2_SWITCH_STRUCTS.md`, `tests/test_bool_type.py` |
| Reference aliasing | Linux numeric arrays and `bytes` can be passed by reference (`a:u64[]`, `b:bytes`); the caller's capacity travels with the parameter and every access is runtime-checked (exit 66). Arguments are evaluated left to right in both generated C and N2, and the same buffer may be passed to two reference parameters — both name the caller's one storage, so a write through one is immediately visible through the other. | `docs/M2_SYNTAX_BOUNDARY.md`, `scripts/test_native_fuzz.py` (`alias` scenes), `tests/test_large_arrays_ref.py`, `tests/test_bytes_ref_params.py` |
| Range facts | N2 removes an array-bound guard only when its interval facts prove it, under the fixed `_PROVEN_LIMIT`; anything unknown keeps the runtime check. PR #478 fixed a case that invented a missing upper bound. Generated C stays the differential oracle. | `compiler/native_x86.py`, `tests/test_native_*` |

### Small alignment landed with this page (no grammar or codegen change)

- Bool dispatch diagnostics: comparing a flag with a number, using a flag as a
  `<switch>` subject and writing `true`/`false` as a `<case>` value now each
  carry a hint that names the `<if test="flag">...<else>...</else></if>` form.
  The generic arithmetic hint no longer appears for a comparison error, and the
  `expected number expression, got boolean` hint no longer claims a comparison
  belongs in "a `<case>` subject" (it does not; cases are integers).
- Deterministic alias parity tests for a numeric array and a `bytes` buffer
  passed twice to one call, matching the fuzzer's random alias scene.

## Proposed minimal `requires` / `ensures` contract (NOT implemented)

This is the boundary a future PR would start from; it is not accepted syntax
and no compiler change is implied. It follows `LANGUAGE_DESIGN.md`'s existing
"simple pre/postconditions (syntax undecided)" direction.

1. **Surface.** Function-level clauses only (no inline assertions). v1 clauses
   may read the declared **scalar** parameters, literals and the integer/bool
   operators the language already accepts in `test=` (including the total
   `u32(x)`/`u64(x)`/`i32(x)`/`i64(x)` conversions). Array, `bytes` and struct
   parameters, I/O and function calls in a clause stay refused until a total
   function notion exists — the same conservative line as Blood's
   `totality_violation`.
2. **Entry and exit guards.** `requires` runs once at function entry after the
   arguments are bound and before the first body statement. `ensures` runs on
   every exit, including early `<return/>`, after the return value is computed;
   the returned value is available to the clause through one reserved binding
   (final spelling undecided, e.g. `result`). `returns="void"` functions allow
   `requires`; whether they may write `ensures` without a result binding is an
   open choice.
3. **Blame markers.** A failed `requires` blames the caller/call site and a
   failed `ensures` blames the callee. Proposed shape (numbers are proposals,
   not reserved): `HTMLK_CONTRACT_REQUIRES` with a new exit code 69 and
   `HTMLK_CONTRACT_ENSURES` with 70, both on stderr and byte-identical between
   generated C and N2. Existing runtime traps keep exit codes 65–68.
4. **Order.** Argument evaluation (left to right) → `requires` → function body
   (existing fault rules unchanged) → return value evaluation → `ensures` →
   return epilogue. A trap inside a clause uses the ordinary trap code at that
   point.
5. **Range-proof input.** Runtime guard first. Feeding a proven precondition
   into N2's range facts (to drop internal guards) is a separate second step,
   allowed only for facts proven at a direct call site and only after the
   interval soundness tests cover the new source; unknown stays checked and no
   bound may be invented (the #478 rule). No `requires` fact may remove a guard
   in the first version.
6. **Targets and byte stability.** Linux first; kernel, Ring3 and browser refuse
   clause syntax with `HK211_TARGET` in v1 (the precedent is Linux-only array
   reference parameters and recursion). Sources without clauses must compile to
   byte-identical C and native artifacts.
7. **Non-goals.** No SMT solver, refinement type inference, effect rows or
   algebraic-effect handlers, ownership/borrow checker, `provide`, comptime or
   implicit allocators. The three directions stay open: ① a language people
   read and write, ② an agent-friendly language, ③ a restricted native
   execution environment for AI-generated code.
8. **Acceptance gates if approved.** C↔N2 parity for pass, each blame marker
   and exit code, clause trap order and early returns; byte-identical output for
   unchanged sources; `HK211_TARGET` refusal on the other targets; a named
   diagnostic and `htmlk explain` entry for every clause mistake; `--json`
   diagnostics and `describe`/docs sync; a fuzz scene with clauses; measurements
   before any guard-removal optimisation.

## Open decisions (owner)

- **Clause spelling:** function attributes (`requires="x &gt; 0"`) versus child
  elements (`<requires test="..."/>`); both lower through the existing
  expression parser, with different escaping and nesting costs.
- **Exit codes and marker strings** for the two violations.
- **Bool dispatch:** keep `<if test>`/`<else>` as the only bool branch, or add
  `true`/`false` case labels with a mandatory two-case exhaustiveness check.
- **Aliasing:** keep the defined left-to-right aliasing documented here, or
  move toward Blood's "one writer, many readers" rule for reference parameters.
  Rejecting `f(a, a)` today would break accepted programs and the existing
  fuzzer scene, so it would be a separate owner decision with its own parity
  and migration gates.

## What is not claimed

This page is design reasoning, not verification. Passing tests and identical
C/N2 output are evidence for the tested sources only; no whole-language proof
or general memory-safety claim follows from them.
