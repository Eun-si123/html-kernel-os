# M2-UX11 — bounded ergonomics and measured language design

**Development evidence, not external usability results.** Preserve the original
founder direction: native, HTML-shaped, human/agent-friendly systems language.
Do not make unrestricted general-purpose programming a prerequisite for the
kernel or remove static work and resource limits.

## Implemented syntax

```html
<program>
  <array name="items" values="3, 7, 2"/>
  <let name="total" value="0"/>
  <for name="i" from="0" to="2">
    <if test="items[i] < 10">
      <set name="total" value="total + items[i]"/>
    </if>
  </for>
  <print value="total"/>
  <halt/>
</program>
```

- `for name/from/to` uses **inclusive**, ascending, unsigned decimal u64
  literal endpoints, 1..64 iterations. Equal endpoints run once. Descending,
  negative, dynamic or overflowing bounds are rejected. The index is a local
  u64 copy initialized each iteration; changing that copy never affects the
  hidden bounded counter or subsequent iterations. It cannot escape its body;
  existing shadowing, break/continue and function checks apply. An endpoint of
  UINT64_MAX is safe because the hidden counter runs only 1..64 times.
- `array values` accepts 1..64 comma-separated decimal integer literals.
  Length is inferred; default u64, or i64 if any literal begins with minus.
  Explicit type is allowed; out-of-range values are rejected by the existing
  typed expression checker. Do not combine values with length. The older
  explicit type/length zero-initialized form remains unchanged. Initializers
  lower to ordinary checked stores, counted in node/work budgets.
- `program` may contain direct entrypoint statements instead of main,
  **only** for Linux/Ring3 apps. Do not mix direct statements with explicit
  main or function declarations; use explicit main for libraries/bundles.
  Kernel source still requires kernel/onboot. The implicit entry counts toward
  the existing node and nesting limits. Ring3 still requires final
  unconditional print then halt and at most eight report events.
- Raw angle operators and escaped equivalents are both accepted in quoted
  expressions, e.g. `test="i < 5"` and `test="i &lt; 5"`. This is a
  deliberate HTML-shaped grammar, not XML compatibility. Use character
  references when needed to disambiguate ampersands from entity references.
  No change to parser entity behavior, malformed-tag rejection or safety rules.

M2-UX20 adds a flat multi-way branch on the same contract: `<elseif test="...">`
(alias `<elif>`) continues the `<if>` before it, one statement-level `<else>`
closes the chain, and the parser lowers it into the tree above, so both code
paths and every bound are unchanged. It is documented separately in
[M2_BRANCH_CHAINS.md](M2_BRANCH_CHAINS.md).

All constructs share the original compiler and C backends; no second parser
or unchecked interpreter. Existing 64-iteration, 64-element, 20,000-step,
function count/depth, output and target-specific bounds remain unchanged.
The additional loop index binding is charged to the work budget. These are
static statement estimates, not a proof of CPU cycles or arbitrary kernel
safety.

## Evidence and reproduction

```sh
python3 -m unittest tests.test_ergonomic_language -v
python3 scripts/htmlk.py run examples/ergonomic-program.html
python3 scripts/test_ergonomic_qemu.py
python3 scripts/eval_language_usability.py
```

Local Linux GCC O0/O2 UBSan: exact outputs, inclusive endpoints including
UINT64_MAX, scoped loop index, nested function loops and break/continue,
array literal equivalence, raw/escaped C byte equivalence, resource and
malformed source rejections. Real BIOS QEMU kernel and two guarded CPL3
runs per fixture: 12 and source-mutated 13, correct COM1 and frame reclaim.
Actual Chromium Pyodide Worker: 16/16 fixtures matched native CPython C bytes or diagnostics, including the new valid example and two new invalid controls. The ordinary CI also runs this new QEMU regression. No physical hardware
or browser-native guest boot claim.

## Fixed baseline and next gates

The frozen six trusted fixtures in agent-evals/language-usability.json
compare equivalent programs in legacy HTMLK, current HTMLK and Python.
All 18 programs executed with matching expected output. Total UTF-8 bytes:
1074 / 731 / 245, a 31.9% decrease vs legacy HTMLK for this corpus only.
The optional --encoding flag uses installed tiktoken to count source tokens;
no tokenizer installed in the local baseline run, so token counts are null.
This measures **reference programs**, not human task time or LLM competence.

For a real human/agent evaluation:
1. Freeze tasks, varied test inputs, independent output oracles and permitted
   tools before trials; keep held-out and adversarial fixtures private to grader.
2. Use matched tasks in HTMLK/Python/C/Rust when semantic equivalence is
   possible; separate documentation-free and documented conditions.
3. For each model/version/condition, repeat with fixed budget and retain failures
   and timeouts. Measure first-attempt compile and correct execution, repair
   attempts, output tokens, time, false success, safety violations and edits.
   Execute generated code only in a separately approved isolated environment.
4. For human trials, recruit actual beginners, counterbalance language order,
   offer equal assistance and report task time, errors and correctness.
   Do not treat synthetic programs or a model's agreement as user evidence.

Priority: preserve strict verified subset; compare actual usability before
expanding syntax; improve static analysis with evidence, then expand data
types, modules and libraries; continue direct native backend independently.
A possible broader application profile is deferred pending explicit
semantics/resource proof, not a removal of existing safety bounds.
