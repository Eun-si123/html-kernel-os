# Agent memory — public-safe durable notes

This is a small repository-level handoff store for future agents. It is not a substitute for current source, [STATUS.md](STATUS.md), CI, GitHub PRs, architecture, decisions, or the live Issue queue.

## What belongs here

- A recurring technical pitfall with independently verified evidence and a canonical source/test link.
- A durable architecture or governance lesson that other contributors would otherwise rediscover.
- A rejected design approach with a concrete reason (not speculation).
- A pointer to an existing decision/status record rather than reprinting the fact.

Keep ephemeral work logs, command output and active tasks in task branch/PR checkpoints, not this document. After an interruption, check live HEAD and working status before trusting a checkpoint.

## Privacy

**Public repository rule:** Never record tokens, keys, private emails/names, private conversations, personal-machine paths, network topology, private repo code, raw sensitive logs, credentials or other identifying context. Use repository-relative paths and links to public, sanitized evidence. If a memory note repeats the only source of truth, replace it with a link.

## Durable notes

### 2026-11-22 — bootability is a separate evidence class

- The initial experiment compiles HTML-like syntax to freestanding C and an x86-64 object. This is not independently bootable. Keep assertions about QEMU/real hardware behind observed boot evidence.
- Current truth: [STATUS.md](STATUS.md), [ARCHITECTURE.md](ARCHITECTURE.md), [VALIDATION.md](VALIDATION.md).
- The static `site/` cannot be treated as a browser-based compiler or proof of a native OS. Preserve separate site-deployment authorization.

### 2026-11-22 — reusable cross-agent governance

- `AGENTS.md` is the common entry point; code navigation, status, decisions, governance, work selection and memory each have distinct owners.
- The feature map directs agents to tests but cannot claim those tests passed, and Issue comments cannot guarantee exclusive locks.

### 2026-12-13 — exploratory agent-generated sieve: resource limits and expression domains (#104)

A single informal code-generation case using a user-reported free-tier Grok
session (exact model revision, decoding settings and initial context not
verified). The task was a standalone Linux HTMLK program: sieve 0..100,
count/sum primes, list the first 16, compute modular exponentiation, and
print spot checks and a combined checksum. This is **not** a controlled model
trial or a comparative language benchmark.

- Initial candidate, checked against `a78e268d819d2edb4fd3d6112e8eb2fcf71de500`:
  rejected by the actual compiler with `HK100_COMPILE` (array length 101
  exceeds 64). Its two 2..100 loops and a while cap of 100 also violate
  the 64-iteration rule; its comment expected 81 for 3^20 mod 97, not 91.
- After receiving a human-readable summary of compiler-derived limits and
  feedback on the earlier attempt, the second candidate used a two-word
  u64 bitset (128 flags, 16 bytes of array element storage instead of the
  original proposed 808 bytes), split traversal into bounded loops, and
  gave the correct expected numerical results. It still **failed first
  compilation** against `d9795529a0ae9af6ff8f10bef0b8b2d84d3e3d73`.
- Actual diagnostics on that revision: storing a comparison in a u64 let
  and printing comparisons caused `HK100_COMPILE` / "expected number
  expression, got boolean"; the separately isolated backslash before the
  bitwise complement operator caused `HK201_EXPR`. The backslash's origin
  (model output versus copying) is unknown.
- Reviewer-only minimal repairs: put the comparison directly in the if
  test, remove the stray backslash, and extract the two spot-check bits
  numerically using right shift and AND 1. Original loop caps and bitset
  algorithm were retained. The repaired source passed the Linux checker
  and actual `htmlk.py run --native` (exit 0); all 22 numeric outputs
  matched an independent Python trial-division and `pow(3, 20, 97)` oracle:
  25 primes, sum 1060, first 16 = 2, 3, 5, 7, 11, 13, 17, 19, 23, 29,
  31, 37, 41, 43, 47, 53; modular result 91; spot checks 1 (97) and 0
  (91); checksum 25154. Both source candidates were transcribed without
  comments for local checks. This is reviewer repair evidence, not model
  self-repair success, guest boot, or whole-program memory/performance
  evidence. The full external responses and private conversation are not
  archived here.

Reusable lesson: [compiler-derived grammar](M2_PUBLIC_LANGUAGE_GRAMMAR.md)
and [language semantics](M2_LANGUAGE_CONTRACT.md) must be supplied together.
Tag/attribute discovery alone does not teach the numeric/boolean expression
boundary. The summary given to the model did not explicitly document that
boundary, so the failures are also a documentation-quality signal. Candidate
improvements for #104 (not approved or implemented by this note):

- Explicitly document comparison/boolean expressions as conditions, not
  integer values for let/set/return/print; provide checked numeric 0/1
  alternatives and a bounded bitset example.
- Evaluate a dedicated expression-domain diagnostic with actionable repair
  guidance. Consider explicit boolean-to-integer conversion only after
  defining its semantics and checking cross-backend compatibility; do not
  silently coerce values or relax current checks.
- For a follow-up, give the model compiler diagnostics without a repaired
  solution; record whether it independently fixes them. Then use the existing
  [trial runner](M2_MODEL_TRIALS.md) and held-out multi-input oracles for
  matched documentation/no-documentation trials with fixed model identities,
  budgets, repeated trials, failures and token usage. This public example is
  unsuitable as a held-out problem. Review generated code and use a separately
  approved isolated grader for arbitrary candidate execution.

Do not infer causality or superiority from these two attempts: documentation,
prior feedback and a repeated task changed together. The model's actual
self-repair, token efficiency, and generalization remain unmeasured.
