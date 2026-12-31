# HTML Kernel language design — readable syntax, explicit systems semantics

**Status: design discussion, not a finished language specification.**
The **implemented subset** lives in [compiler/language.py](../compiler/language.py), [compiler/htmlk.py](../compiler/htmlk.py) and [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md). Other examples and general-purpose features remain proposals, not shipped behavior.

## 한국어 핵심

표준 HTML은 Python처럼 함수·변수·반복문을 실행하는 범용 프로그래밍 언어가 아니야. 이 프로젝트는 HTML **태그 문법을 빌린 새로운 네이티브 시스템 언어**를 만드는 실험이야.

- `<print>Hello!</print>`은 Python의 `print("Hello!")`처럼 쉽게 배울 수 있어.
- 하지만 매번 태그를 열고 닫아야 하므로 복잡한 코드에서 Python보다 **읽기 어렵고 길어질 위험**이 있어.
- 커널 구현은 메모리, 인터럽트, 동시성, 권한과 같은 어려운 개념을 필요로 해. **문법이 쉽다고 OS 개발도 쉬워지는 건 아니야.**
- 목표는 **"Python-like ergonomics for common tasks, with explicit safe/unsafe low-level controls"**이지 Python 호환성이나 Python 런타임 채택이 아니야.
- **추가 성능 목표:** 런타임에 브라우저·Python 인터프리터 없이 최적화된 네이티브 코드로 실행해 C++/Rust와 비슷한 속도를 지향해. **현재 비교 측정은 수행하지 않았어.** 검증 방식은 [PERFORMANCE.md](PERFORMANCE.md) 참조.

## The syntax trade-off

| Task | Python (already works) | HTML Kernel dialect |
| --- | --- | --- |
| Print | `print("Hello!")` | `<print>Hello!</print>` **implemented** (debugcon output in native C) |
| Variable | `count = 3` | **implemented, fixed-width:** `<let name="count" type="i32" value="-3"/>`, or u32/u64/i64; conversion must be explicit |
| Repeat | `for i in range(3): ...` | **implemented, bounded:** `<repeat times="3">...</repeat>` with optional `<break/>` / `<continue/>` |
| Condition | `if count > 0: ... else: ...` | **implemented:** `<if test="count &gt; 0">...<else>...</else></if>` (one final `<else>`) |
| Function | `def double(x): return x*2` | **implemented (typed u32/u64/i32/i64, scoped blocks):** `<function name="double" params="x:u64" returns="u64"><return value="x * 2"/></function>`; `let`, `set`, `if`, `repeat` inside functions also supported |

### Current working program

```html
<kernel arch="x86_64">
  <onboot>
    <print>Hello from HTML Kernel!</print>
    <halt/>
  </onboot>
</kernel>
```

This example compiles to a real Limine bootable image and runs under QEMU and a tested Chromium browser. An additional numeric expression/loop example is already runnable; see [M2 language contract](M2_LANGUAGE_CONTRACT.md).

### Executable M2 subset: beginner-friendly example

```html
<!-- Supported M2 subset: u64 variable and bounded repeat -->
<kernel arch="x86_64">
  <onboot>
    <let name="count" type="u64" value="3"/>
    <repeat times="3">
      <print>Hello!</print>
    </repeat>
    <halt/>
  </onboot>
</kernel>
```

The first M2 slice uses typed expressions in quoted attributes. This remains a deliberately small subset, not a final language standard. Expression strings inside attributes (e.g., `value="x + 1"`) create a **second embedded language** and introduce quoting/debugging tradeoffs. The implementation restricts the expression grammar and errors explicitly; future alternatives should be compared using real beginner tasks.

## Design principles to review before M2

1. **Strict syntax, no HTML auto-repair:** bad nesting, unknown tags, duplicate attributes, unsupported entities, resource exhaustion and malformed input must produce compiler errors, not browser-style repaired trees.
2. **No misleading HTML compatibility claim:** an angle-bracket grammar is not standard HTML semantics. Decide whether to be browser-parseable, strict XML-like, or a deliberately restricted HTML subset; record decision explicitly.
3. **One construct, one obvious meaning:** consistent evaluation order, integer widths, signedness, overflow policy, name resolution, encoding and error behavior.
4. **Good novice diagnostics:** filename + line/column + expected vs actual + actionable fix; no silent fallback to surprising behavior.
5. **Safe by default, unsafe explicit:** ordinary code cannot access arbitrary I/O ports, raw pointers or interrupt controls. Provide audited, typed APIs and require visible privilege boundaries for dangerous operations.
6. **Small native runtime:** no browser, Python, Node, JavaScript or garbage collector is needed **at kernel runtime** by default. Build-time Python/C toolchain is acceptable during prototyping and must be disclosed.
7. **Modules and reusable library:** avoid forcing long nested tags for everything. Favor readable APIs over merely reducing compiler implementation cost.
8. **Predictable compilation:** source order, typed AST, lowering, reproducible binary and target ABI; deterministic diagnostics on supported source.
9. **Portability is explicit:** first target x86-64 only. Endianness, alignment, MMIO, traps and ABI differ on future targets.
10. **Versioned language contract:** specify compatible syntax changes, breaking changes, fixture tests and migration examples rather than relying on HTML browser behavior.

## Comparative usability test (required before claiming Python-level ease)

Ask actual beginners to complete the same tasks with Python and the experimental dialect (without providing more help to one group). Tasks: print text; store/change a number; branch on an input; repeat a bounded operation; define/call a helper.

Measure:
- time to first correct result, number of errors and requested hints;
- clarity of error messages (beginner can point to exact fix);
- median lines/characters and **nested depth** for equivalent programs;
- whether unexpected unsafe behavior can be triggered without explicit permission.

Use matched environments and publish counts/methodology; avoid inventing percentages or superiority claims. **The M2 bounded language subset exists; the human-subject usability benchmark is still NOT RUN.**

## Open design decisions

- Standard-compatible HTML-like tags vs stricter dedicated grammar (browser parsing may silently normalize unexpected structures).
- Initializer-only local integer inference is implemented and merged (M2-UX8, PR #116); broader type inference, expression representation and ergonomics evaluation remain open.
- C as an intermediate representation vs direct LLVM/native codegen.
- Ownership/borrow/checking/unsafe semantics and trusted runtime size.
- Whether to separate kernel-mode and userspace syntax/libraries or have one language with capability-restricted APIs.
- Debugger/source maps, module import paths and sandbox policy.

Track decisions in [DECISIONS.md](DECISIONS.md); evaluation gates in [ROADMAP.md](ROADMAP.md); source truth in [STATUS.md](STATUS.md).

## Post-M2 ergonomics review (2026-11-23)

The criticism that deeply nested tags become verbose is materially correct. Real expressions such as `<while test="i &lt; 5" max="8"><set name="i" value="i + 1"/></while>` are safe and explicit, but they require excessive punctuation for a simple operation. **We will not declare Python-level ease or add a second parser based on intuition.**

Three potential improvements were proposed in this 2026-11-23 review; each item notes its current status:

1. A pretty-printer and editor language service (completion, cross-tag matching, precise diagnostics), preserving exactly one formal grammar and one lowering path. **Now shipped:** the canonical formatter `htmlk fmt` (M2-UX17, PR #170), the `check`/`describe`/`explain` diagnostics (M2-UX1, M2-UX18) and the editor LSP (M2-UX5, PR #109; `fmt`/`explain` wired in by PR #186).
2. **Still NOT implemented.** An optional *compact syntax* for expressions and statement blocks that lowers to the **same typed AST** as the existing HTML form; no new unsafe semantics or separate runtime. A brace/indentation DSL inside `<script>` is not automatically HTML-compatible, and would require independent parser, escaping and security testing.
3. A standard library/module layer to make reusable operations short, instead of forcing repeated markup; module boundaries, imports and deterministic builds must be specified first. **Now shipped in bounded static form:** `<import>` modules (M2-UX19, PR #206) and the `examples/stdlib/` modules; versioned libraries, a package registry, qualified names and separate compilation remain open.

Before choosing, compare the five already-verified [native learner exercises](../examples/m2-exercises-kernel.html) as equivalent programs in current HTML, a candidate compact syntax and Python: median visible characters, maximum nesting, typo diagnosis, novice time-to-completion, and generated-code/runtime equivalence. Prefer adding **one documented opt-in syntax surface** only if it improves these measurements without doubling language maintenance or weakening M2 safety checks. The C backend is a valid *build-time intermediate representation*; replacing it does not make the syntax more readable or the resulting kernel more complete. Module/struct/unsafe semantics remain unresolved.

## M2-UX1 development interface (merged PR #103)

A practical implementation of the existing *better diagnostics* goal is underway: the checked compiler remains **the single grammar**; a separate `scripts/htmlk_check.py` interface provides human caret/hint diagnostics and a versioned JSON result for agents, plus `--describe --json` metadata assembled directly from current tag/attribute/parent tables. A single tested beginner source compiles to the existing kernel/Linux/user C backends and runs as a native Linux process and QEMU Ring3 HKEX. This does **not** add a new general-purpose grammar or prove superiority to Python. See [Human/Agent UX scope and working example](LANGUAGE_HUMAN_AGENT.md).

## 2026-11-29 ergonomics decision

**Superseded for the Linux target on 2026-12-31** by the owner decision recorded
in [DECISIONS.md](DECISIONS.md): Linux programs now use general-purpose
ceilings with real memory checks instead of the small bounded-core counts
(see [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md#limits)). The text below
still describes the kernel ring0 and Ring3/browser targets, which keep their
bounded limits until the owner decides otherwise.

Keep the verified bounded core and explicit tag scopes; prioritize measured convenience rather than removing limits or immediately pursuing general-purpose coverage. Inclusive literal for, checked array values and optional simple app main now have a development implementation and fixed executable comparison corpus. See [M2-UX11](M2_LANGUAGE_ERGONOMICS.md) for exact semantics, evidence and real human/agent evaluation gates.

## 2026-12-12 research-backed direction — native, approachable, verifiable

**Status: owner-requested design proposal for review, not a new implemented
feature, adopted security guarantee, or replacement roadmap.** Keep the
founder's existing goals: HTML-shaped syntax, Python-like ergonomics for
people and coding agents, and native systems performance. Make verifiability
an enabling constraint rather than a competing feature or a claim of formal
verification. The working description is *an HTML-shaped native systems
language designed for reliable human and AI development, with explicit
resource and safety guarantees as design goals*. The language is not standard
HTML, and its usability, comparative speed and formal guarantees are unproven.

### Research and transferable lessons

Primary project documentation and research abstracts reviewed 2026-12-12.
Reported study results are not HTMLK measurements; domain differences,
experimental conditions, and trusted components matter.

| Source | What the evidence supports | HTMLK implication and limit |
| --- | --- | --- |
| Al Mazrouei, [Anka (2025 preprint)](https://arxiv.org/abs/2512.23214) | A constrained data-transformation DSL had encouraging model accuracy in a 100-problem study, including gains over Python on multistep pipelines. | Test whether clear, constrained HTMLK semantics help models given documentation. Data pipelines are not systems programs; neither this study nor familiar HTML tags establish superiority. |
| Mündler et al., [Type-Constrained Code Generation (PLDI 2025)](https://pldi25.sigplan.org/details/pldi-2025-papers/25/Type-Constrained-Code-Generation-with-Language-Models) ([paper](https://arxiv.org/abs/2504.09246)) | Type-aware decoding reduced compilation failures and improved correctness in the evaluated settings. | Consider compiler-backed legal completions and typed hints before a decoding adapter; grammar-only constraints cannot ensure algorithm correctness. |
| Biagiola et al., [When Constraints Backfire (2026 preprint)](https://arxiv.org/abs/2606.21619) | Incomplete syntax/type constrainers can worsen functional correctness and increase timeouts. | Treat hard decoding restrictions as an optional experiment, not a product requirement. Test acceptance of valid prefixes and complete programs, rejected valid cases, and functional success versus unrestricted generation. |
| Cassano et al., [MultiPL-E](https://arxiv.org/abs/2208.08227) | Shared programming tasks across 19 languages permit comparisons of language frequency and features. | Use matched task semantics and independent held-out inputs, not different open-ended demos or public benchmark scores alone. |
| [Wuffs](https://github.com/google/wuffs) | Its restricted file-format language checks specified memory/arithmetic hazards at compile time. | Prove bounded array access before removing checks. Wuffs is domain-specific; HTMLK has different defined wrapping semantics and must preserve them. |
| [SPARK proof manual](https://docs.adacore.com/sparkdocs-docs/Proof_Manual.htm), [Verus](https://verus-lang.github.io/verus/guide/), [Low* (2017)](https://arxiv.org/abs/1703.00053) | Specifications, static proofs and disciplined low-level memory models can coexist with native-oriented systems programming. Low* reports competitive C cryptography performance in its evaluated workloads. | Start with small function contracts and range analysis, not a new whole-language theorem prover. Keep proof assumptions and unverified external code explicit; Low* uses a C extraction path, so eliminating C is not a prerequisite for verification. |
| [Linux eBPF verifier](https://www.kernel.org/doc/html/latest/bpf/verifier.html), [Wasmtime interruption](https://docs.wasmtime.dev/examples-interrupting-wasm.html) | Abstract register/pointer state and runtime fuel or epoch mechanisms address different safety/resource problems. Fuel can provide deterministic interruption at additional execution cost. | Separate static resource bounds, deterministic work units, and actual runtime deadlines. eBPF and Wasm are restricted execution environments, not evidence of arbitrary native kernel isolation. |
| [CompCert semantic preservation](https://compcert.org/man/manual001.html), [seL4 proof assumptions](https://www.sel4.org/Verification/assumptions.html) | Compiler correctness and OS verification require precise properties and explicit assumptions about the trusted platform. | Use semantic preservation as a long-term direction; differential tests are evidence, not proofs. Do not claim the whole compiler/kernel is formally verified. |

### Three complementary design principles

1. **Native systems programming:** retain one typed frontend and canonical IR,
   explicit integer semantics and deterministic target artifacts. Finish the
   existing N4/N5 acceptance gates under [Issue #118](https://github.com/Eun-si123/html-kernel-os/issues/118)
   and the browser work under [Issue #112](https://github.com/Eun-si123/html-kernel-os/issues/112).
   Keep GCC/TinyCC as differential references, even when the direct backend
   can run without them. Compare optimized native code with equivalent C/Rust
   only after observable correctness, following [PERFORMANCE.md](PERFORMANCE.md).
   Small binaries or successful boot do not imply speed; direct emission is
   not intrinsically faster than mature optimizing compilers.
2. **Human and agent ergonomics:** reuse canonical grammar/semantics, JSON
   diagnostics, LSP and formatter. Prefer precise, applicable explanations
   and verified repair candidates over guessed automatic edits. Preserve
   explicitly correct programs; do not weaken type checking to make generated
   code compile. HTML markup can increase token use and nesting; measure this
   trade-off before introducing alternative syntax. Keep human usability
   separate from model capability. The M2-UX18 explain work is independently
   tracked by [Issue #104](https://github.com/Eun-si123/html-kernel-os/issues/104).
3. **Verifiability:** distinguish source validity, static analysis, runtime
   enforcement, independent functional checks, and formal proofs. Extend
   analysis of ranges and resource use only when the proof is sound under
   fixed-width wrapping, control flow and target semantics. A source claim or
   SHA-256 is not a proof of correctness or authorization. Fail closed or
   retain runtime guards where a fact cannot be proven. Document trusted
   compiler/runtime/boot/hardware components and any excluded properties.

### Proposed evolution, with acceptance gates

These are research slices within the existing M2/M3–M6 and N0–N5 tracks,
not new milestone IDs, mandatory parallel tasks, or permission to expand
scope. N4/N5 and current fixes remain independent of this proposal. Use
one small reviewable change at a time; select by evidence and dependencies.

| Order / scope | Proposed slice | Minimum observable gate |
| --- | --- | --- |
| Now, parallel to native work | Establish actual model baseline before changing grammar | Reuse the existing isolated function grader and runner; freeze tasks, compiler, prompts, model identity/settings, seeds and budget. Retain all failures; compare first-attempt functional correctness and repair effectiveness. Actual model run needs separately authorized working gateway. |
| Existing N4/N5 | Finish direct native target integration | Exact-source real ELF/object/HKEX, target ABI and changed-source CPU output; actual BIOS/browser guest evidence as appropriate. Preserve existing fault and privilege checks; no physical-machine claim from QEMU. |
| Next, M2 semantics | Independent executable reference for a small IR subset | Use existing Python arithmetic/array oracles and browser semantics-model work where applicable. Test width/sign/wrap, short-circuiting, function scope, dynamic bounds and fault order against real C and direct binaries; seed and retain minimized counterexamples. Shared frontend agreement alone is insufficient. |
| Next, M2 analysis | Conservative range and function-contract analysis | Begin with bounded induction variables and simple pre/postconditions (syntax undecided). Positive proof cases and overflow/branch/call counterexamples; unknown remains checked. Demonstrate equivalent stdout/fault behavior and no omitted necessary guards across targets before optimization. |
| After evidence | Explicit resource contracts and bounded execution profiles | Specify units for logical work, stack/memory, output and host limits separately. Exercise exactly-at-limit, over-limit, overflow, cancellation, fault and recovery. Preserve defaults and ceilings; no source-declared privilege escalation. |
| After memory/API design | Small reusable libraries and capability-scoped systems APIs | Reuse existing library work; define effects, lifetime/ownership, memory layout, ABI and permissions before general pointers/MMIO. Reject unauthorized operations and invalid imports; test failure/recovery as well as happy path. |
| Measurement-led | Native optimization | Benchmark same algorithm/inputs/semantics and output, with compiler/version/CPU and build/run costs reported separately. Prove each transformation retains trap ordering, wrapping and resource guarantees. Revert or defer if no measurable benefit. |
| Longer-term | Selective mechanized verification, then wider targets | Choose one property and small trusted base first (e.g., integer lowering or array-range checker). State theorem, assumptions and unsupported cases; only call the proved component verified. Additional architectures require their own ABI and real execution evidence. |

### Resource and privilege model: questions before syntax

Current numeric caps and runtime restrictions remain in force. They are
prototype policy, not an immutable language identity, and source step
estimates are not CPU cycles, wall time, or a bound on external I/O.
A future configurable budget must be capped by trusted target policy and
checked/charged by the compiler or runtime; changing a declaration must
never grant extra permissions. Default to no change until tests and actual
workload measurements justify a larger profile. Preserve exact overflow
semantics in budget arithmetic, include call expansion and memory/stack
cost, and account for external calls. Compare guard instrumentation cost
with static proofs and runtime supervision; no mandatory fuel mechanism
without evidence. Existing bounded Ring3 HKEX limits and x2APIC timeout
are separate from host Linux execution and from kernel mode.

One language and shared typed IR can support differing capabilities: a
bounded pure computation profile, ordinary application APIs, and narrowly
authorized privileged APIs. These are proposed policy distinctions, not
new syntax or current safety guarantees. Kernel schedulers/event loops may
need persistent execution; verify bounded per-event work, yield/progress,
interrupt safety and recovery rather than requiring the entire kernel to
terminate. Never allow a root tag or self-declared capability to confer
privilege. Keep checked APIs and unsafe/trusted boundaries visible and
separately reviewed. No general raw-pointer or concurrency model is chosen.

### Evaluation plan: measure, then change

Reuse [M2-UX12](M2_FUNCTION_EVAL.md), [M2-UX13](M2_MODEL_TRIALS.md), the
existing task corpus in [agent-evals](../agent-evals/README.md), and the
language ergonomics protocol in [M2_LANGUAGE_ERGONOMICS.md](M2_LANGUAGE_ERGONOMICS.md).
Do not create a second harness or add a model service for this proposal.
The current evaluator compares restricted pure-integer functions in HTMLK
and Python; adding C/Rust requires separate semantics-matched graders and
isolation review, not relabeling current scores. The current public tasks
are development fixtures, not a held-out dataset.

- First freeze a small matched baseline with the same input domains, output
  budgets and repair allowance. Record documented/undocumented and first-shot/
  feedback conditions separately. Use multiple model sizes and repeated
  trials where authorized, record actual provider/model/reasoning settings and
  unsupported metadata, and preserve incomplete runs. Balance task order and
  use independent hidden cases including boundaries and negative controls.
- Report pass@1 compile and functional success separately, final success after
  capped repairs, wrong-output/timeout/refusal/infra counts, source bytes,
  provider tokens and latency with coverage, and compiler/resource violations.
  Use paired task-level results and uncertainty, not a superiority claim from
  a handful of samples. Keep human studies separate and matched.
- The two owner-supplied Gemini examples and Pickle Fibonacci demonstration
  motivate exploratory regression work in [PR #172](https://github.com/Eun-si123/html-kernel-os/pull/172).
  Rule 30 had a type error; the PRNG compiled but used two incorrect decimal
  SplitMix64 constants. These illustrate compilation versus semantic accuracy,
  not controlled model comparisons. The original sources and repairs are
  proposed as fixtures in that PR, not assumed merged here.
- Before a new optimization or generation constraint, freeze a baseline and
  acceptance criteria, then compare the same cases. If legal code is rejected,
  functional accuracy drops, or safety becomes weaker, retain the old path.
  Never run untrusted model-produced binaries outside the approved isolated
  grader. No provider calls, credentials, spending, or model trials are
  authorized by this design document alone.

Non-goals for this proposal: wholesale language redesign; a second parser;
mandatory AI runtime; replacing the current roadmap; claiming a complete
formal verification framework, a general-purpose OS, a secure sandbox, or
C/Rust/Python superiority. Review these directions against measured progress
before adopting new syntax, budget profiles, compiler dependencies, or APIs.
