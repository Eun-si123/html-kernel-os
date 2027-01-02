# Agent-facing diagnostics and a five-language comparison pilot — 2026-12-13

**Scope.** This change does two things and claims nothing more:

1. It makes HTMLK's near-limit and boolean-boundary refusals say *how far over the
   limit* a program is and *what to write instead*, and adds
   `htmlk describe --brief` so an agent can read the limits **before** its first
   attempt. Both are presentation; no grammar, limit or check changed.
2. It adds a model-agnostic comparison harness (`scripts/eval_language_comparison.py`,
   `agent-evals/comparison/`) that measures HTMLK, Python, C, C++ and Rust on the same
   six tasks with the same prompt shape, attempt budget and extraction rule, and it
   records one real run of that harness with a small local model.

This is **not** a language benchmark, a usability study or a claim that HTMLK is
easier or harder than any language. Section 6 lists every limitation that the
recorded run has, including the ones that work against HTMLK as well as for it.

Base revision: `645726e` (`#221` on `main`). The run's manifest records the exact
harness and task-file hashes.

## Reading map

- **What changed for agents:** [§1 What was left open](#1-what-the-two-previous-notes-left-open) · [§2 Survey of agent-oriented languages](#2-what-other-agent-oriented-languages-do-surveyed-2026-12-13) · [§3 What was reused](#3-what-the-repository-already-had-and-what-was-reused) · [§4 Diagnostics: what changed](#4-diagnostics-what-changed)
- **The pilot and its limits:** [§5 The comparison pilot](#5-the-comparison-pilot) · [§6 Limitations and threats to validity](#6-limitations-and-threats-to-validity) · [§7 Reproduce](#7-reproduce) · [§8 Follow-up schema 2](#8-follow-up-safer-auditable-comparison-runs-schema-2) · [§9 Grammar-constrained decoding](#9-grammar-constrained-decoding-and-the-token-bug-fixed-at-the-source--2026-12-15)

This is a dated research record, not a language benchmark or usability claim.

## 1. What the two previous notes left open

[AGENT_MEMORY.md](AGENT_MEMORY.md) (PR #209) recorded one free-tier model's HTMLK
failure sequence and [RESEARCH_IMPROVEMENTS_20261213.md](RESEARCH_IMPROVEMENTS_20261213.md)
(PR #210) summarised the published evidence that compiler feedback is the lever for
model self-repair. Two gaps stayed open:

* **Before the first attempt**, the model was not told the array/loop/step limits or
  the boolean boundary. Both of #209's first-attempt failures were *limit* failures
  (`array length 101` against 64, `1 == 1` stored in a `u64` let), and the compiler
  answered both with `HK100_COMPILE` and **no hint at all** — the specific
  presentation gap this change closes.
* **After the failure**, a near-limit program got one error and no headroom: "array
  length must be a decimal integer between 1 and 64" does not tell a writer that 37
  elements are over, or that two u64 words hold 128 flags.

[M2_MODEL_TRIALS.md](M2_MODEL_TRIALS.md) recorded that the external model experiment
was blocked (no authorized gateway). That is still true for a *provider* model; see
section 5 for what was run instead and why.

## 2. What other agent-oriented languages do (surveyed 2026-12-13)

| Project | What it is | Transferable property | Source |
| --- | --- | --- | --- |
| **Zero** (Vercel Labs) | Experimental systems language; the semantic graph is the compiler input, `.0` files are projections | One JSON diagnostic schema for every subcommand, stable codes (`NAM003`), **typed repair metadata** and `zero fix --plan --json`; `zero skills` ships language rules, limits and stdlib docs **matched to the installed binary version**, so an agent never reads a stale reference | [zerolang.ai](https://zerolang.ai/), [docs](https://zerolang.app/docs/intro/), [InfoQ](https://www.infoq.com/news/2026/08/vercel-ships-zero-ai/) |
| **Maxon** | Statically typed compiled language written by agents for agents | **Constraints in the type system**: `typealias Port = int(0 to 65535)` makes an out-of-range constant a compile error and checks the rest at run time; stable error codes per stage (`error E3014: path:line:col: message`); an MCP server exposes `lookup_error_code` and `breaking_changes` next to `check`/`build` | [maxon.dev introduction](https://maxon.dev/docs/getting-started/introduction/), [error codes](https://maxon.dev/docs/cli/error-codes/), [MCP server](https://maxon.dev/docs/cli/mcp-server/) |
| **Jex** (Jexcmp) | Small self-hosting systems language with its own assembler and ELF writer; built on a phone | A plain `file:line:col:` diagnostic with the source line and a `^` caret is enough when the toolchain is small and the same compiler writes the error and the code; array literals and bounds checks are in the language, not a library | [C2k-studio/Jexcmp](https://github.com/C2k-studio/Jexcmp) |
| **toke** | Language designed for token-efficient generation | **One canonical form per construct**, 14 keywords, no implicit conversions, backtrack-free grammar — the model never chooses between equivalent spellings. Its own metrics page **withdrew** earlier "40–75% fewer tokens" claims that compared a toke-trained tokenizer with `cl100k_base` and now reports 1.34× Python under one shared tokenizer | [design principles](https://tokelang.dev/docs/about/design), [tokelang.dev](https://www.tokelang.dev/) |
| **Cairn** (found while surveying) | Agent-first x86-64 language, Windows PE output | `capabilities` prints every accepted form, limit, exit code and diagnostic **built from the same constants the parser uses**, and a test fails when a code is unregistered or undocumented; every diagnostic carries a stable code and a fix string | [AegeanWorks/Cairn](https://github.com/AegeanWorks/Cairn) |

Three ideas were worth adopting and one was not:

* **Adopted:** a pre-flight surface built from the compiler's own constants (Zero's
  `skills`, Cairn's `capabilities`) → `htmlk describe --brief`.
* **Adopted:** stable codes plus an actionable repair string (all four) → the hints in
  `compiler/diagnostics.py` now carry the offending count, the headroom and a concrete
  alternative, and `tests/test_agent_diagnostics.py` compiles and **runs** the
  alternative.
* **Adopted:** bounds as a first-class statement (Maxon's ranged types) → HTMLK keeps
  its separate limits, but the *messages* now name the request against the limit.
* **Not adopted:** a single canonical token-lean surface (toke). HTMLK's surface is
  fixed by prior decisions, and toke's own measured result shows that token counts
  depend on the tokenizer; changing the surface would invalidate the existing 48
  feature contracts for no measured gain.

## 3. What the repository already had, and what was reused

* `agent-evals/` already held a feature-to-regression map, a six-example usability
  baseline and a function-task grader, but **no cross-language comparator**;
  `function-tasks.json` targets HTMLK and Python only.
* `scripts/run_function_trials.py` already spoke to a loopback chat-completions
  gateway with a frozen plan, bounded repairs and failure-preserving summaries. The
  new comparison harness keeps that shape (plan → new directory → `attempts.jsonl`
  flushed per cell → `summary.json`) and adds the per-cell build/run/grade step for
  five languages.
* `compiler/diagnostics.py` already produced stable codes and hints for tag,
  attribute, nesting, module and target errors; the near-limit and boolean cases were
  the ones without advice.

## 4. Diagnostics: what changed

`compiler/language.py` — the messages now carry the request:

| Refusal | Before | After |
| --- | --- | --- |
| array literal | `array values require 1..64 decimal integer literals` | `… (this list has 101)` |
| array length | `array length must be a decimal integer between 1 and 64` | `… (got '101')` |
| `for` range | `for requires ascending inclusive u64 bounds and at most 64 iterations` | `… (from=2 to=100 spans 99, 35 over the limit)` |
| `while`/`repeat` | `while max must be between 0 and 64` | `… (got 100)` |
| literal index | `array index 9 out of bounds for length 4` | `… (valid indexes are 0..3)` |
| static work | `estimated work exceeds 20000 steps` | `… (worst case 24000: 4000 over)` |
| static output | `estimated output exceeds 16384 bytes` | `… (worst case 16385: 1 over)` |

`compiler/diagnostics.py` — the codes and hints:

| Case | Code | Hint now says |
| --- | --- | --- |
| array literal or length over 64 | `HK301_BOUNDS` (was `HK100_COMPILE`, no hint) | how far over, then `(flags[b / 64] >> (b % 64)) & 1` over two u64 words, or two arrays and two bounded loops |
| `for` over 64 iterations | `HK301_BOUNDS` (was `HK100_COMPILE`) | the span, then splitting into `0..63` / `64..99` into one accumulator |
| `while`/`repeat` over 64 | `HK301_BOUNDS` | the refused count and nested loops or an accumulator |
| literal index outside the array | `HK301_BOUNDS` | the valid range and `a[length-1]` |
| static work over budget | `HK301_BOUNDS` | the worst case, the budget and what to hoist out of the loop |
| comparison stored or printed | `HK202_TYPE` (was `HK100_COMPILE`) | "a comparison is a condition, not a number", with `<let name="flag" type="bool" value="x > 3"/>` (M2-UX27) and the `<let flag 0>` / `<if><set flag 1>` recipe |
| a bool used as a number | `HK202_TYPE` (M2-UX27, was accepted as nothing) | which context needs a number, and that a flag belongs in `test=...`/`and`/`or`/`not` or a two-flag `==` |
| bare number in `test=` | `HK202_TYPE` (was `HK100_COMPILE`) | `test="n != 0"` |
| `<set name="a[i]">` | `HK102_ATTRS` (was a wrong generic name hint) | `<store name="a" index="i" value="…"/>` |
| `<print value="0">0</print>` | `HK105_TEXT` (was `HK100_COMPILE`, no hint) | drop the child text; one `<print>` per value |
| `<print value="1 1 2 3 5"/>` | `HK201_EXPR` | one `<print>` prints one number; split the values |

`htmlk describe --brief` (also `--json`) prints a one-screen sheet from the compiler's
own constants: 64-element arrays, 16 arrays, 64 iteration loops, 20 000 steps, 16 384
output bytes, the four integer types plus `bool`, the condition/not-a-number boundary, the three
entrypoints, and **four patterns that the test suite compiles and runs** (array with a
bounded `for` → `12`; a flag from a comparison → `1`; two-word bitset for 128 flags →
`1`; a `<function>` helper → `6`).

Tests: `tests/test_agent_diagnostics.py` (18 tests) compiles every refusal above,
asserts the code, the count in the message and a fragment of the hint, runs the
brief's four patterns on the direct x86-64 backend, and pins two hints that other
catalog entries record so the generic advice cannot drift silently.

## 5. The comparison pilot

### 5.1 Protocol

| Condition | Value |
| --- | --- |
| Model | `Qwen2.5-Coder-0.5B-Instruct` Q4_K_M (491 MB GGUF), llama.cpp `b13171` prebuilt `llama-completion`, temperature 0, seed 20261213, greedy |
| Tasks | 6, stdout-only, no input: `print-1-2-3`, `sum-1-to-10`, `sum-1-to-42`, `fib-16`, `primes-under-50`, `sort-8` (`agent-evals/comparison/tasks.json`) |
| Languages | HTMLK (`htmlk check` + `--native` build), Python 3.12 (interpreter syntax check), C11 (`gcc-14`), C++20 (`g++-14`), Rust 2021 (`rustc 1.100.1`) |
| Attempts per cell | 2 (one first attempt, one repair) |
| max_new_tokens | 300 |
| Prompt | Identical system message, identical task text, identical output contract; only the language reference differs |
| Repair feedback | The language's own toolchain output, truncated to 1 200 characters; Python gets the traceback, compiled languages the compiler, HTMLK its `HKnnn` codes and hints |
| Extraction | One fenced block if present, otherwise the whole reply — the same rule for every language |
| Grading | Exact stdout after trailing-whitespace normalisation, against values computed independently in Python |

**Fairness work that is worth naming.** Every task is solvable in every language
inside HTMLK's limits: `agent-evals/comparison/reference/` holds 30 programs (6 tasks ×
5 languages) and `--verify-references` compiled and ran all 30 with the expected output
on this host before any model request was made. The language references are 117–196
words (C++ 117, Python 119, C 129, Rust 152, HTMLK 196); they are not equalised —
HTMLK needs more lines because the model has never seen it, and that asymmetry is
recorded rather than hidden.

### 5.2 Results (one trial per cell)

Host: 4 vCPU x86-64 container, 2 GB data limit, 512 MiB per-file limit. Model and
harness signatures are in `results.json`.

| Language | First attempt compiled | First attempt correct | Solved after ≤2 attempts | Repair rounds | Prompt tokens | Completion tokens | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Python | 6/6 | 1/6 | 1/6 | 5 | 4 543 | 484 | 82.9 |
| C | 5/6 | 3/6 | 3/6 | 3 | 5 285 | 6 332 | 98.5 |
| C++ | 3/6 | 0/6 | 0/6 | 6 | 7 649 | 8 881 | 139.3 |
| Rust | 5/6 | 1/6 | 1/6 | 5 | 5 822 | 1 202 | 139.8 |
| HTMLK | 1/6 | 1/6 | 1/6 | 5 | 7 906 | 1 427 | 104.2 |

Per task (`1` = solved, `*` = compiled on the first attempt, `-` = did not compile):

| Task | Python | C | C++ | Rust | HTMLK |
| --- | --- | --- | --- | --- | --- |
| print-1-2-3 | `1*` | `1*` | `0*` | `1*` | `1*` |
| sum-1-to-10 | `0*` | `1*` | `0-` | `0*` | `0-` |
| sum-1-to-42 | `0*` | `1*` | `0-` | `0*` | `0-` |
| fib-16 | `0*` | `0*` | `0*` | `0*` | `0-` |
| primes-under-50 | `0*` | `0-` | `0-` | `0*` | `0-` |
| sort-8 | `0*` | `0*` | `0*` | `0-` | `0-` |

### 5.3 Reading it honestly

* **This run cannot rank the languages.** The model solved 3/6 in C and 1/6 in four
  others; six tasks, one trial and one seed cannot separate those rates. The table
  reports what happened, not a verdict. C++ at 0/6 is a model result (it emitted
  `"\n"` inside `std::cout <<` as a literal newline, and its repair repeated the same
  file), not a C++ verdict.
* **The single most useful number for HTMLK is the first-attempt compile rate: 1/6.**
  The five failures were all *syntax* failures, not limit failures: the model wrote
  `let x = 1; for i in 0..7 { … }` (a C-like sketch inside `<program>`), `<print
  value="1 1 2 3 5"/>` (five numbers in one attribute) and `<print value="0">0</print>`,
  and bare `7 3 9 …` text in `<main>`. The brief and the hints exist for exactly these
  shapes, but a 0.5B model does not use them — see the next point.
* **The hints reached the model and did not change its repair.** After adding the
  `<print>`-with-text and multi-value hints, the HTMLK cells were re-run with the same
  model, seed and tasks (`results/htmlk-after-hints.json`): the recorded feedback now
  contains `HK105_TEXT … write <print value="x"/> …` and `HK201_EXPR … split the
  values …`, and **every failing cell's second attempt was byte-identical to its
  first**. Compile rate stayed 1/6. The diagnostics are visible in the transcript;
  whether a stronger model converts that into a repair is the open question this run
  cannot answer.
* **Historical token counts are not reliable.** A subsequent audit found 22 of the
  54 recorded attempts reporting more than the configured 300 completion tokens
  (up to 1,482). The old CLI adapter attempted to strip the echoed prompt by exact
  string matching, then retokenized the remaining text. Some recorded replies
  include prompt/role text. The numbers in section 5.2 are retained as historical
  evidence, not valid generated-token measurements. Do not draw token-efficiency
  or model-quality rankings from this run. A controlled rerun is required.
* **The one solved HTMLK cell is the trivial one** (`print-1-2-3`), and it was solved
  on the first attempt. The historical token count is unverified. That is the only cell where the
  language reference was sufficient on its own.

### 5.4 Why a 0.5B model

This host refuses any single file larger than 512 MiB and any process above 2 GB, so
the weight files that fit are small: a 1.5B Q4_K_M GGUF is ~1 GB and a 3B/7B is
larger still; no API key or local gateway was available (`models.github.ai` and the
local ports answered nothing, `api.openai.com` returned 401). A 0.5B coder model was
the largest that could run, and it is the binding constraint on this pilot's
usefulness. Two model paths were tried and both limits are recorded:
`agent-evals/adapters/local_onnx_qwen.py` (int8 ONNX) dequantises `lm_head` to 544 MB
per forward pass, answered a 43-token smoke prompt correctly at 1.8 GB RSS and then
failed with `std::bad_alloc` on every real prompt; the GGUF adapter used for the
recorded run needs no such buffer. The harness itself is model-agnostic: the same six tasks, references and
graders run unchanged against any OpenAI-compatible loopback gateway.

## 6. Limitations and threats to validity

1. **One model, one seed, one trial per cell, six tasks.** No confidence interval is
   claimed; the differences in the table are within what a 0.5B model's variance could
   produce.
2. **Language references are not token-equalised** (117–196 words). HTMLK's is the
   longest.
3. **HTMLK's feedback is richer by design** (stable codes + hints); the control
   languages give their compilers' own text. That is the treatment, and it did not
   produce a measurable advantage here.
4. **The repair turn is a single-user-message transcript** (the CLI is single-turn):
   the model sees the earlier program and the feedback inside one prompt, not a native
   multi-turn conversation. Identical for all five languages.
5. **Candidates ran as ordinary local processes** with a 10 s timeout in a temporary
   directory. This host has no `unshare` and no `bwrap`, so **no sandbox or isolation
   claim** is made; the repository's isolated grader (`eval_function_candidate.py`)
   was not used for the comparison cells because it exists only for the five
   function tasks.
6. **Toolchain versions are fixed to this host**: gcc/g++ 14.2.0, rustc 1.100.1,
   Python 3.12.16, llama.cpp b13171. A different compiler changes the error text and
   therefore the repair input.
7. **Nothing here is a boot, performance or memory result**, and no milestone or
   acceptance gate changes.

## 7. Reproduce

```sh
# 1. The diagnostics and the brief
python3 -m unittest tests.test_agent_diagnostics -v
python3 scripts/htmlk.py describe --brief
python3 scripts/htmlk.py describe --brief --json

# 2. Every task is solvable in every compared language (no model involved)
python3 scripts/eval_language_comparison.py --verify-references

# 3. The frozen plan, then a real run through any loopback gateway
python3 scripts/eval_language_comparison.py --plan
python3 scripts/eval_language_comparison.py --endpoint http://127.0.0.1:PORT/v1/chat/completions \
  --model YOUR_MODEL --attempts 2 --max-tokens 300 --out build/language-comparison-001

# 4. Or a local ChatML model through the revised text-only adapter (no token usage)
export HTMLK_EVAL_LLAMA_CLI=/path/to/llama-completion
export HTMLK_EVAL_GGUF=/path/to/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf
python3 scripts/eval_language_comparison.py --adapter agent-evals/adapters/local_llama_gguf.py \
  --attempts 2 --max-tokens 300 --out build/language-comparison-local
```

Recorded evidence: `agent-evals/comparison/results/2026-12-13-qwen2.5-coder-0.5b/results.json`
(every attempt's source, compiler output, stdout, token counts and seconds) and
`…/htmlk-after-hints.json` (the re-run described in 5.3).

## 8. Follow-up: safer, auditable comparison runs (schema 2)

The original artifacts are preserved unchanged. Their scoring was also too
permissive: a program printing the expected answer and exiting nonzero could
pass. All six previously reported correct attempts actually exited zero with
empty stderr, so this particular check does not itself change those recorded
successes. However, the old prompt handling and token accounting mean the pilot
must not be treated as a controlled language comparison.

New runs require Linux bubblewrap isolation. A missing or unusable sandbox
refuses execution; there is no direct-host fallback. Both compilation and
execution are isolated with no inherited environment, host home or host network
namespace. Only the system toolchain tree and dedicated disposable inputs are
mounted; HTMLK compiler source is mounted read-only for its build. CPU, address
space, file size, descriptor count, process count, wall time and captured output
are bounded. This is defense in depth, not a VM or a proof of containment against
kernel/toolchain vulnerabilities. System toolchains and local model adapters
are trusted dependencies. Use the system Python, C/C++ compiler and Rust
toolchain under /usr, not a home-directory toolchain.

The revised ChatML CLI adapter requests no prompt display, no conversation
wrapping and no escape expansion (see the upstream [llama-completion
options](https://github.com/ggml-org/llama.cpp/tree/master/tools/completion)).
Its text-only output deliberately reports unknown token counts. For measured
usage use a compatible loopback chat-completions server that returns usage
counts; invalid or over-budget counts are rejected. Unknown usage stays null,
not zero. Infrastructure failures are recorded separately, and summaries
include the observed/complete cell denominators. A passing candidate must exit
zero, produce the expected stdout and have empty stderr.

Validation on a Linux x86-64 development host: all 30 reference programs
compiled and executed in the new isolation, and the comparison tests exercise
sandbox refusal, network namespace separation, host-file/environment
visibility, read-only inputs, nonzero exit handling, invalid usage and mocked
CLI echo handling. Real sandbox tests skip explicitly on hosts where the
required namespaces are unavailable. No new model inference was used for this
validation. The six fixed-output tasks still measure output reproduction;
they cannot establish algorithmic correctness or general language usability.

### 8.1 Real-model integration smoke

A separate, deliberately small integration run on 2026-12-13 used
Qwen2.5-Coder-1.5B-Instruct Q4_K_M via llama.cpp b13171 on a Ryzen 5 5625U
Linux x86-64 host. The official CPU release archive and model file were checked
against their published SHA-256 digests:

- llama.cpp b13171 Ubuntu x64 archive:
  `9dfd06783e12d2d03db426fa77497f380acea847b8b3ce1c24b9d6b11b401e9b`.
- Qwen model revision `f86cb2c1fa58255f8052cc32aeede1b7482d4361`,
  Q4_K_M file: `cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046`.

Sources: [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases/tag/b13171),
[Qwen model revision](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/tree/f86cb2c1fa58255f8052cc32aeede1b7482d4361).

The server bound only to loopback, used four CPU threads, context 4096,
one slot, temperature zero, and no explicit request seed. Two of the six
existing tasks (`print-1-2-3` and `sum-1-to-42`) were evaluated in all five
languages with at most two attempts, maximum 300 completion tokens per
attempt. This tests integration, not a controlled replication of schema 1.
All ten first attempts compiled. Seven first attempts and eight final cells
passed. All 13 server-reported completion counts were within budget (maximum
88); no provider or sandbox errors occurred. The server was stopped after
the run. A separate real llama-completion invocation (C, print-1-2-3, one
attempt, 128-token budget) passed and correctly reported token usage as null.

| Language | First compile | First correct | Final correct |
| --- | ---: | ---: | ---: |
| HTMLK | 2/2 | 2/2 | 2/2 |
| Python | 2/2 | 1/2 | 1/2 |
| C | 2/2 | 1/2 | 1/2 |
| C++ | 2/2 | 1/2 | 2/2 |
| Rust | 2/2 | 2/2 | 2/2 |

The HTMLK sum program used an accumulator in a bounded loop and printed 903.
Python printed the integers instead of summing them; C repeatedly generated
an unrelated loop. C++ corrected its off-by-one output on the second try.
These are observations of this model on these two prompts, not evidence that
one language is easier than another. The different model size, host,
protocol and task subset prevent attributing the change from the old pilot
to the new hints or adapter alone. The usage counts are reported by the
server, not independently reconstructed from token IDs.

Manifests and attempt summaries are preserved under
`agent-evals/comparison/results/2026-12-13-qwen2.5-coder-1.5b-smoke/`.

### 8.2 Full six-task 1.5B rerun

A fresh server with the same model, runtime, host, runner and settings as
section 8.1 evaluated all six tasks (30 cells, 43 attempts). All completion
counts were reported by the server and stayed within the 300-token budget
(maximum 159). No provider or sandbox failure occurred. The measured
outcomes were:

| Language | First compile | First correct | Final correct | Prompt tokens | Completion tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| HTMLK | 3/6 | 3/6 | 3/6 | 6056 | 838 |
| Python | 6/6 | 4/6 | 5/6 | 2801 | 307 |
| C | 6/6 | 3/6 | 3/6 | 3543 | 917 |
| C++ | 6/6 | 3/6 | 4/6 | 3307 | 849 |
| Rust | 6/6 | 4/6 | 4/6 | 3458 | 611 |

HTMLK solved the print and two sum tasks. Fibonacci and sorting used
`<let values="..."/>` instead of `<array>`; the Fibonacci candidate also
used `<set index="..."/>` instead of `<store>`. The prime candidate called
an undefined `is_prime` helper. None of the three repairs passed. These
are candidates for more specific diagnostic hints, not grounds to expand
the grammar automatically. The six fixed-output tasks and one run per
cell remain too small for a general ranking or inference about algorithmic
correctness. The original two-task smoke is preserved separately and is
not added to the six-task totals.

Evidence: `agent-evals/comparison/results/2026-12-13-qwen2.5-coder-1.5b-full/`.

### 8.3 Matched 0.5B / 1.5B comparison

The 0.5B Qwen2.5-Coder-Instruct Q4_K_M model was rerun on the same host
with the same llama.cpp b13171 server, thread count, context, task order,
references, runner and attempt/token budgets as section 8.2. The official
GGUF was verified against SHA-256
`1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32`
([model revision](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/tree/ebb2015119c907b064c512bf053e945850b5875f)).
Both run manifests match on the harness/sandbox/task hashes, toolchains,
reference word counts and evaluation settings. Temperature was zero,
with no explicit server request seed. The runs were sequential, not
interleaved, so elapsed times are not a controlled performance comparison.

| Language | 0.5B first compile | 1.5B first compile | 0.5B final correct | 1.5B final correct |
| --- | ---: | ---: | ---: | ---: |
| HTMLK | 1/6 | 3/6 | 1/6 | 3/6 |
| Python | 6/6 | 6/6 | 2/6 | 5/6 |
| C | 4/6 | 6/6 | 3/6 | 3/6 |
| C++ | 5/6 | 6/6 | 4/6 | 4/6 |
| Rust | 5/6 | 6/6 | 3/6 | 4/6 |
| Total | 21/30 | 27/30 | 13/30 | 19/30 |

The 0.5B rerun completed 47 attempts and had no infrastructure errors.
Across both full runs, all 90 server-reported completion counts were
within the configured budget. The larger checkpoint solved more of
these tasks, but six tasks and one trial per cell do not establish
a scaling law, a statistically general language ranking, or a benefit
caused specifically by diagnostics. Fixed expected outputs also do not
prove general algorithms. These runs supersede the old pilot for
comparative interpretation, not its preserved historical artifacts.

Evidence:
`agent-evals/comparison/results/2026-12-13-qwen2.5-coder-0.5b-isolated-full/`.

### 8.4 Optional syntax-repair treatment (negative functional result)

The 1.5B model's three initially unsolved HTMLK tasks were replayed in a
fresh loopback server with the same model/runtime/context/temperature,
two attempts and 300 completion tokens per attempt. The control used
unmodified compiler feedback. The optional `--targeted-repair` condition
appends bounded syntax advice only for specific HTMLK compiler errors:
array declarations, indexed assignments and undefined functions. It does
not change first-attempt prompts, source programs, the compiler, or
grading. Other languages and unrelated diagnostic codes are unaffected.
The new run records the condition, finish reason and actual compile
repair prompt. This is experimental and off by default.

The two manifests match except condition and timestamp. All three
first-attempt sources and compiler reports matched byte-for-byte between
conditions, and all twelve responses stayed within the token budget.
Results:

| Task | Control second compile | Targeted second compile | Control correct | Targeted correct |
| --- | --- | --- | --- | --- |
| Fibonacci | No | Yes | No | No |
| Primes under 50 | No | No | No | No |
| Sort eight | No | No | No | No |

The Fibonacci repair replaced the invalid array declaration and writes
with valid `<array>` / `<store>` statements, but copied the hint's example
values (4, 5) instead of preserving its initial values and used an
incorrect update order. The sorting repair also copied the example
values and omitted output. The prime repair added a helper but placed
it inside `<main>`, an invalid parent, and retained an invalid numeric
condition. Compilation improved from 0/3 to 1/3, but correctness stayed
0/3. The extra advice therefore did not establish an improvement in
functional correctness. The example copying is a reason not to enable
this treatment by default; future variants should test value-preserving
syntax guidance separately. This targeted replay uses the same three
known failures that motivated the hints; it is not a held-out evaluation.

Evidence:
`agent-evals/comparison/results/2026-12-13-qwen2.5-coder-1.5b-repair-ab/`.

### 8.5 3B HTMLK-only exploratory baseline

The official Qwen2.5-Coder-3B-Instruct Q4_K_M GGUF (2,104,932,800 bytes)
was verified against SHA-256
`724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7`
([model revision](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF/tree/f74adce6aa16316c625447af059dbebe4983757c)).
The same llama.cpp b13171 CPU runtime, host, four threads, 4096 context,
temperature zero, original prompt and feedback, two attempts and
300-token limit were used. Only HTMLK was evaluated in this exploratory
run; the other four languages have no 3B result yet. The runner revision
adds evidence fields, but targeted repair was disabled.

| HTMLK task | 0.5B | 1.5B | 3B |
| --- | --- | --- | --- |
| Print 1, 2, 3 | Pass | Pass | Fail |
| Sum 1 to 10 | Fail | Pass | Pass |
| Sum 1 to 42 | Fail | Pass | Pass |
| Fibonacci | Fail | Fail | Fail |
| Primes under 50 | Fail | Fail | Fail |
| Sort eight | Fail | Fail | Fail |
| Total | 1/6 | 3/6 | 2/6 |

The 3B run made ten requests, reported at most 295 completion tokens,
and had no infrastructure errors. It failed four tasks at compilation:
a halt outside explicit main, invalid array declaration attributes,
and nonliteral for-loop bounds. All four failed repairs repeated the
first diagnostic category. These observations do not support a monotonic
relationship between parameter count and HTMLK success. They also do not
establish a ranking between model checkpoints or languages; the task set
is small and the 3B controls are absent.

Evidence:
`agent-evals/comparison/results/2026-12-13-qwen2.5-coder-3b-htmlk/`.

### 8.6 Value-preserving syntax guidance (follow-up, not a correctness gain)

The optional `--preserve-values-repair` condition changes only the
compile-repair feedback for the same three diagnostic categories in
section 8.4. It explicitly asks the model to retain initial values,
expressions, bounds and output statements rather than presenting
unrelated numeric examples. The undefined-helper hint specifies the
function's position as a sibling of main, rather than inside main.
This is a separate, mutually exclusive opt-in condition; the default
and the original example-based treatment remain unchanged.

A fresh 1.5B run on the same host/runtime/model, same three tasks and
two-attempt/300-token budget produced byte-identical first-attempt
source and compiler output to the previous control and treatment for
all three cells. The evaluation settings and non-harness signature
fields match; the harness hash differs because this option was added.
This is a sequential follow-up against recorded runs, not a randomized
or held-out experiment.

| Task | Original second compile | Example-based second compile | Value-preserving second compile | Correct in any condition |
| --- | --- | --- | --- | --- |
| Fibonacci | No | Yes | Yes | No |
| Primes under 50 | No | No | No | No |
| Sort eight | No | No | Yes | No |

The Fibonacci repair retained the original 1, 1 initial values rather
than copying 4, 5, but sequential assignments still computed powers of
two. The prime repair placed its helper at the correct nesting level,
but selected an unsupported boolean return type and retained other
invalid constructs. The sorting repair retained its original three
values, but that original candidate was already incomplete and its
eight-iteration loop exceeded the array length. It did not sort.

Thus second compilation improved from 0/3 (control) and 1/3
(example-based) to 2/3, but functional correctness stayed 0/3.
Preserving erroneous initial data is not a substitute for understanding
the task. All six new responses were within the token budget and there
were no provider or sandbox failures. This experiment is not evidence
of a general repair success-rate improvement. Do not enable the
experimental condition by default or infer an algorithmic capability
gain; use independent multi-input tasks for subsequent functional
evaluation.

Evidence:
`agent-evals/comparison/results/2026-12-13-qwen2.5-coder-1.5b-value-preserving/`.

## 9. Grammar-constrained decoding, and the token bug fixed at the source — 2026-12-15

Scope: three things, and no more.

1. The token measurement error recorded in section 5.3 is fixed where it was
   created. The adapter no longer retokenizes printed text; it reports the
   counters the runtime itself prints.
2. A GBNF grammar for HTMLK is generated from the compiler's own tables, and is
   validated against real programs and against the failures this document
   recorded.
3. The six tasks are measured once more, unconstrained versus grammar
   constrained, on the same model, host, prompt, seed, attempt budget and token
   budget — but **only as a static compile check**. This host has no
   bubblewrap and unprivileged user namespaces are disabled
   (`/proc/sys/user/max_user_namespaces` is `0`), so section 8's isolation
   requirement cannot be met for a candidate build or run. **Functional
   correctness is not measured here at all**, and the grammar is therefore not
   enabled by default.

Base revision: `fca8054`.

### 9.1 The token measurement error

**What 5.3 recorded.** 22 of 54 attempts reported more than the configured 300
completion tokens (up to 1,482), and some recorded replies visibly contained
prompt and role text.

**Cause.** The adapter from #223 (`agent-evals/adapters/local_llama_gguf.py`)
recovered the reply by splitting `llama-cli` stdout on the *exact* rendering of
the prompt it had sent, then measured the remainder with `llama-tokenize`. Three
independent faults:

* `llama-cli` re-renders a ChatML transcript (special tokens dropped,
  whitespace normalised), so the exact-match split missed whenever the render
  differed; whatever was left included the prompt and its role lines.
* The count was taken from *text*, so it could never equal the number of
  generated tokens anyway: special tokens, byte-fallback pieces and the final
  sampled token are not recoverable from printed text.
* An empty tail tokenized to `0`, which made a failed split look like a cheap
  reply instead of an error. The `> budget` values are the sum of these.

**Fix.** The adapter asks `llama-completion` for its own statistics and reads
them: `prompt eval time … / N tokens` for the prompt, `samplers time … / S
tokens` for sampling calls, and reports `completion = S − N`. Those numbers are
produced by the tokenizer and the sampler, so prompt text cannot enter them, and
nothing is inferred from the reply.

The relation was measured on this binary and model rather than assumed: for
prompt lengths of 1, 2 and 13 tokens and budgets of 1–80 tokens, `S` equalled
`prompt + generated` in every case (`S = 105` for 25 prompt + 80 generated,
`S = 29` for 13 prompt + 16 generated). `eval time … / R runs` is the decode
count and is recorded next to it (`R = 79` for those 80 generated tokens); it is
not used for the completion count because the last sampled token is never
decoded.

**Guards kept.** `validate_reply()` still refuses a completion count above
`max_tokens`, and a missing counter stays `null` — never `0`. The echo refusal
("unexpected prompt echo") is unchanged, so a contaminated reply is an
infrastructure error, not a measurement.

**Re-verification (this section's run).** 20 attempts, every one with a reported
count: prompt 557–1,070 tokens, completion 36–300 tokens, maximum exactly the
300-token budget, no count above it. The numbers in 9.3 are the first in this
document produced by the fixed accounting.

### 9.2 The grammar

| File | What it is |
| --- | --- |
| `scripts/build_htmlk_gbnf.py` | Generator. Reads `compiler.diagnostics.describe()` — the same tables `htmlk describe --brief` prints — and emits the grammar. `--check` fails when the committed file has drifted. |
| `agent-evals/comparison/htmlk.gbnf` | The generated grammar (9 417 bytes, 129 rules). Hand-editing it is a test failure. |
| `scripts/gbnf_match.py` | Independent membership oracle: a GBNF parser and an Earley recogniser, used to prove what the grammar accepts and refuses. No model, no decoding. |
| `tests/test_htmlk_grammar.py` | Generator drift, the oracle's own regression cases, six reference programs, the example corpus, and the recorded failure shapes. |
| `tests/test_comparison_accounting.py` | 9.1's accounting and the static-check-only mode. |

**What it constrains.** One fenced block and nothing outside it; a `<program>`
or `<kernel>` root; only compiler tags, each only inside a parent the compiler
accepts, with matched open and close names (GBNF has no back-references, so
every tag gets its own rule pair and carries the parent table); only declared
attributes; and attribute values from a small value grammar — integer
expression, condition (a comparison, never a bare number), literal number,
identifier/member path, type, parameter list, literal list, module path.
`<print>` is either a value print or a console text print, never both
(`HK105_TEXT`). Tags with no children are self-closing only. A tag whose one
attribute is required by the compiler must carry it exactly once (`<if test>`,
`<elseif test>`, `<repeat times>`, `<case value>`, `<switch expr>`,
`<return value>`).

Two shapes come from the compiler rather than from the parent table, both
recorded in the generator: `<elseif>`, `<elif>`, `<case>` and `<default>` bodies
are ordinary statement blocks of their parent block
(`compiler/language.py`: `parent = {"elseif": "if", "case": "if", …}`), and
`<import>`/`<elif>` are added because `describe()` omits them (one is resolved
before parsing, the other is a `TAG_ALIASES` spelling).

**What it cannot constrain.** Types, names, array lengths, loop iteration
counts, the 20 000-step and 16 384-byte budgets, nesting depth, or whether the
program computes the right answer. A program inside the grammar can still be
refused by `htmlk check`, and a program that passes can still print the wrong
numbers — section 9.3 contains an example of exactly that.

**Validation (no model involved).**

| Check | Result |
| --- | --- |
| All six comparison reference programs, fenced | 6/6 accepted |
| Every full-document program under `examples/` (51 files, complete `<!-- -->` comments removed first) | 51/51 accepted |
| Function-fragment files (`examples/libraries/math.html`, `examples/modules/lib/math.html`) against the `fragment` root | accepted |
| Recorded failure shapes: C-like body, `<print value="1 1 2 3 5"/>`, `<print value="0">0</print>`, `<let values=…>`, `<set index=…>`, `<if test="1">`, unknown tag, mismatched close tag, prose around the block, unfenced program | all refused |
| Control: a plain valid program | accepted |

**Two limitations found while validating, both measured, neither hidden.**

* *Comments are outside the grammar.* With a comment alternative in the
  whitespace rule, `llama.cpp` b13171 stopped filtering tokens for this model:
  a probe grammar whose comment body allowed only `[a-z]` was silently violated,
  and the model wrote a full HTML page outside the grammar
  (`<!---->` followed by `<html lang="en">`). The same construct spelled with an
  explicit character set instead produced nothing but `<!---->` filler. Removing
  the alternative restored filtering on every probe. Complete comments are
  therefore stripped before the corpus check, and a comment inside a generated
  program is refused by the grammar.
* *Whitespace inside a tag is unbounded.* `ws` before `/>` is `[ \t\n]*`, so a
  confident model can pad. `fib-16` attempt 1 spent 307 of its 337 characters on
  spaces after `value="1` and hit the token budget doing it. Tightening this
  would help weak models pad less and has not been tried; it would also make the
  grammar stricter than the language in indentation.

### 9.3 The A/B (static check only)

**Why not a full run.** `scripts/comparison_sandbox.py` requires bubblewrap;
this host has no `/usr/bin/bwrap`, `unshare -Ur` returns `Operation not
permitted`, `max_user_namespaces` is `0` and the container has no capabilities.
The harness therefore refuses to build or run any candidate, exactly as section
8 says it must. `--static-check-only` was added for this host: it runs
`htmlk.py check --json` on the generated source and **nothing else**. No
candidate binary is produced, no candidate process is started, no stdout, exit
status or sandbox is observed. The manifest records
`execution_isolation: none-static-check-only` and `mode: static-check-only`, and
the summary has no correctness field at all, and an attempt's `compiled` is
`null` because nothing was built — the static verdict is `static_ok`.

| Condition | Value |
| --- | --- |
| Model | `Qwen2.5-Coder-0.5B-Instruct` Q4_K_M, `/workspace/work/models/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf` |
| Runtime | llama.cpp b13171 `llama-completion`, 4 threads, `--temp 0 --seed 20261213` |
| Tasks | the same six, same prompts, same output contract (`agent-evals/comparison/tasks.json`, unchanged) |
| Conditions | unconstrained (no `--grammar-file`) versus `--grammar-file agent-evals/comparison/htmlk.gbnf` |
| Attempts / budget | 2 per cell, `max_tokens` 300 (unchanged from section 5) |
| Outcome measured | `htmlk check --json` `ok` for `--target linux` |
| Isolation | none (static check only); no correctness result exists |
| Invocations | one runner invocation per task, summed by `results/2026-12-15-gbnf-static/aggregate.py` |

| Condition | First attempt static pass | Final static pass | Attempts | Prompt tokens | Completion tokens | Attempt seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unconstrained | 1/6 | 1/6 | 11 | 7 761 | 791 | 315.1 |
| GBNF | 3/6 | 3/6 | 9 | 6 162 | 1 518 | 181.7 |

Per task (`1` = static check passed):

| Task | Unconstrained first | Unconstrained final | GBNF first | GBNF final | Unconstrained completion tokens | GBNF completion tokens |
| --- | --- | --- | --- | --- | ---: | ---: |
| print-1-2-3 | `1` | `1` | `1` | `1` | 40 | 40 |
| sum-1-to-10 | `0` | `0` | `1` | `1` | 103 | 54 |
| sum-1-to-42 | `0` | `0` | `0` | `0` | 103 | 600 |
| fib-16 | `0` | `0` | `0` | `0` | 73 | 600 |
| primes-under-50 | `0` | `0` | `1` | `1` | 279 | 36 |
| sort-8 | `0` | `0` | `0` | `0` | 193 | 188 |

**Do the outputs belong to the language at all?** Every attempt's source was
tested against the grammar itself (`scripts/gbnf_match.py`; a truncated answer is
a *prefix* of a sentence, which is what a decoder cut off by a budget leaves):

| Condition | Attempts | Complete grammar-conformant documents | Extendable prefixes |
| --- | ---: | ---: | ---: |
| Unconstrained | 11 | 3 | 3 |
| GBNF | 9 | 5 | 9 |

So the constraint did what a constraint can do — no attempt in the second
condition is syntactically outside the language — and did nothing for the four
cells where the answer itself was wrong or too long.

**What changed, cell by cell (from the recorded sources and diagnostics).**

* `print-1-2-3`: identical in both conditions; solved on the first attempt.
* `sum-1-to-10`: unconstrained wrote a C-shaped body
  (`let x = 1; for i in 0..7 { print x; }`) and repeated it after the repair
  (`HK105_TEXT`). Constrained wrote
  `<print value="1 + 2 + 3 + 4 + 5 + 6 + 7 + 8 + 9 + 10"/>`, which compiles and
  would print 55. Whether it prints 55 is not measured here.
* `primes-under-50`: unconstrained wrote `<print value="0">Prime numbers below
  50:</print>` — a value plus a text body, refused as `HK105_TEXT`, and the
  repair repeated it. Constrained wrote `<print value="0" /><print value="50" />`:
  it compiles, and it is **wrong** — the answers are 15 and 47. This is the
  clearest single fact in 9.3: a static pass is not an answer.
* `sum-1-to-42` and `fib-16`: in the constrained condition the model started
  enumerating one `<print>` per number (or padding after `value="1`) and ran
  into the 300-token budget; both answers are truncated prefixes. The constraint
  removed the syntax error and replaced it with a length failure.
* `sort-8`: identical failure in both conditions — `<store … value="EXPR">`,
  an undefined placeholder variable (`HK100_COMPILE`). The grammar has no way to
  say "write a real expression here".

**Cost.** The constrained condition used 1 518 completion tokens against 791,
because a valid-but-wasteful answer no longer fails early; it also used fewer
attempts (9 against 11) and fewer prompt tokens (6 162 against 7 761) for the
same reason. Wall-clock seconds are not comparable: one unconstrained cell
(`sum-1-to-10`, 188.8 s) ran while this container was shared, and the cells are
sequential.

### 9.4 What this does not establish

1. **No functional correctness, at all.** The six static passes above include at
   least one program that prints the wrong numbers.
2. **No isolation claim.** Nothing beyond `htmlk check --json` ran.
3. **No statistics.** Six tasks, one run per condition, one seed, one 0.5B
   model. 1/6 versus 3/6 is one or two cells, well inside what this model's
   variance produces; section 5.2 already showed the same model solving 1/6 and
   the C baseline solving 3/6 with no language conclusion attached.
4. **No general grammar claim.** The grammar refuses comments and cannot express
   types or limits; it is not "the HTMLK language", it is a decoder-side profile
   of it.
5. **No cost claim.** The token counts are exact (9.1) but a 0.5B model's
   token habits say nothing about a larger one.

### 9.5 Decision

The grammar is **not adopted as a default** and is wired to nothing: it is an
opt-in `--grammar-file` on an adapter, off unless passed, and the prompt is
unchanged. Section 8's rule stands — the treatment needs a functional result
before adoption, and this host cannot produce one.

What would change the verdict, in order of value:

1. Run the schema-2 comparison (`--endpoint` to a loopback `llama-server`, which
   also reports usage) with and without `--grammar-file` on a host with working
   bubblewrap, at 1.5B and at least three seeds, and compare *correct answers*
   rather than static passes.
2. Try the tighter whitespace rule from 9.2 and see whether the budget failures
   in `fib-16` and `sum-1-to-42` become answers.
3. Only if (1) shows a correctness gain: consider a `--grammar` field for the
   gateway path, where `llama-server` accepts a grammar inline.

### 9.6 Reproduce

```sh
# the grammar is generated, never edited
python3 scripts/build_htmlk_gbnf.py --check
python3 -m unittest tests.test_htmlk_grammar -v
HTMLK_GBNF_FULL_CORPUS=1 python3 -m unittest tests.test_htmlk_grammar -v

# the accounting fix and the static mode
python3 -m unittest tests.test_comparison_accounting -v

# the A/B (needs the local GGUF and llama-completion from section 5.4)
export HTMLK_EVAL_LLAMA_CLI=/path/to/llama-completion
export HTMLK_EVAL_GGUF=/path/to/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf
python3 scripts/eval_language_comparison.py --adapter agent-evals/adapters/local_llama_gguf.py \
  --language htmlk --attempts 2 --max-tokens 300 --static-check-only \
  --out /tmp/gbnf-unconstrained
python3 scripts/eval_language_comparison.py --adapter agent-evals/adapters/local_llama_gguf.py \
  --language htmlk --attempts 2 --max-tokens 300 --static-check-only \
  --grammar-file agent-evals/comparison/htmlk.gbnf --out /tmp/gbnf-constrained

# the full, isolated comparison this section could not run, on a bwrap host
python3 scripts/eval_language_comparison.py --endpoint http://127.0.0.1:8080/v1/chat/completions \
  --model qwen2.5-coder-0.5b-instruct --attempts 2 --max-tokens 300 \
  --out /tmp/comparison-unconstrained
```

Evidence: `agent-evals/comparison/results/2026-12-15-gbnf-static/`
(`unconstrained/<task>/`, `gbnf/<task>/`, each with `manifest.json`,
`attempts.jsonl`, `summary.json`; `aggregate.py` → `combined.json`).
