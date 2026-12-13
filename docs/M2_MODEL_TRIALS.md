# M2-UX13 — bounded model trial runner

This slice connects the existing independent function grader and trial
summarizer to an opt-in OpenAI-compatible **loopback** gateway. It does not
automatically select providers, obtain credentials, use remote shells or
relax the HTMLK language limits. Model outputs are data for the restricted
grader, not instructions to the host or repository agent.

## Plan, run, inspect

Dry run (no API calls, no output directory creation):

```sh
python3 scripts/run_function_trials.py --model YOUR_EXPLICIT_MODEL --trials 1 --attempts 2 --max-tokens 512
```

One model with those settings plans five tasks in both languages, with and
without documentation, and at most 40 requests. Each trial may stop after
its first success. Multiple models must be explicitly selected; no hidden
fallback or automatic model selection is implemented by the runner.

After choosing an authorized model and confirming the gateway's billing
and routing rules, supply an API key through the environment if needed
(`HTMLK_EVAL_API_KEY`; do not commit or paste it into the command line).
Example execution from a trusted local Linux host:

```sh
python3 scripts/run_function_trials.py --model YOUR_EXPLICIT_MODEL --trials 1 --attempts 2 --max-tokens 512 --endpoint http://127.0.0.1:20128/v1/chat/completions --out build/model-trial-001 --execute
```

The parent of the output directory must already exist. Execution requires
a new directory (mode 0700), successful bubblewrap/GCC/Python preflight,
an explicit model, and `--execute`. Only literal IPv4/IPv6 loopback HTTP
endpoints at the documented route are accepted; redirects, proxy environment
routing, user-info credentials, remote URLs and arbitrary URL paths are not
supported. The runner requests non-streaming text, temperature 0, and a
bounded max_tokens; rejects tool calls, invalid usage, malformed or large
responses; sends only public benchmark prompts and same-trial repair
messages. It never sends oracle inputs/answers or the local seed.

The global request budget is at most 120; each group has 1..3 trials and each
trial has 1..3 attempts. Socket timeout and response byte bounds are
enforced, with elapsed-time checks between response reads. These are not
a hard external provider deadline or a monetary spending limit. The
provider can ignore token parameters, internally retry, route aliases or
charge money; verify the gateway separately before running. No actual
model cost or token claim follows from a synthetic fixture.

## Evidence files

- plan.json: frozen groups and request/token cap.
- manifest.json: exact Git HEAD, compiler/evaluator/task file SHA-256,
  request parameters, seed base and transport label. The hashes identify
  working-tree bytes even if HEAD does not contain those bytes.
- attempt-NNNN.json: submitted messages and relevant provider response text,
  returned model ID, token usage if present, elapsed request time and
  finish reason, or sanitized provider failure. Kept locally; do not
  automatically publish raw responses.
- attempts.jsonl: per-attempt grade/status and measurement coverage; flushed
  after each attempt. An interrupted experiment is incomplete, not resumed
  by secretly repeating possibly billed requests.
- summary.json: the existing failure-preserving aggregate, including missing
  planned trials. On API/infra failure the run stops and retains the missing
  denominator. Repairs receive generic failure classes, not hidden answers.

Exact output format is part of the trial: Markdown-fenced output or prose
is not silently stripped. The public corpus is not held out, and these
conditions compare only the existing restricted function subsets.
Returned model IDs are retained but not cryptographic model identity
proof. Temperature 0 does not establish deterministic generations.

## Local validation (2026-11-29)

The local HTTP fixture returned known reference code, including one deliberate
wrong first answer. Full actual isolated grading: 19/20 first attempts
correct, 20/20 final, 21 requests, one repair. A separate HTTP 429 fixture
made exactly one request, recorded one provider failure and 19 missing
trials. These are **synthetic transport/runner regressions, not LLM scores**.
Additional cases cover loopback restrictions, dry-run no requests, response
size/JSON/tool/usage errors, redirects, auth failure and no overwrite.

Actual external model experiment remains blocked: the previously observed
OmniRoute endpoint required authentication; no evaluation key was supplied.
A clean, plugin-disabled OpenCode 1.19.5 free-model probe with empty
workspace/config/data/cache and denied tools timed out after 55 seconds
without response. The public catalog HTTP probe returned 403. No external
model scores, paid calls or claims of improved model coding ability.

Next: an explicitly authorized working model gateway and fixed provider
model identities, then actual matched trials with multiple seeds and a
separate private held-out corpus. Human studies are still separate.

## Actual local multi-input baseline (2026-12-14 KST)

The previously blocked external-provider experiment is not required for
this local baseline. Qwen2.5-Coder-1.5B-Instruct Q4_K_M ran through
llama.cpp b13171 on the Ryzen 5 5625U Linux x86-64 development host.
The model SHA-256 was
`cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046`
and the upstream revision was
`f86cb2c1fa58255f8052cc32aeede1b7482d4361`.
The CPU runtime archive SHA-256 was
`9dfd06783e12d2d03db426fa77497f380acea847b8b3ce1c24b9d6b11b401e9b`.
These are the previously verified local files described in
[the comparison report](AGENT_LANGUAGE_COMPARISON.md).
The server used four CPU threads, one slot, an 8192-token context,
temperature zero and an explicit loopback endpoint. No paid API was used.

The unmodified runner at `1a7a74b57ab307070b258e64a3baf9d65a861ded`
planned one trial per task and condition, one attempt per trial,
512 completion tokens and oracle seed base 627. All 20 requests
completed; the maximum reported completion length was 148 tokens.
The strict grader rejected all 20 responses, because every response
included a Markdown fence despite the source-only instruction.
No provider or infrastructure failure occurred.

To distinguish formatting from implementation errors, a post-hoc
offline audit removed exactly one enclosing Markdown fence when the
whole trimmed response matched a triple-backtick code block with an
optional alphanumeric/underscore/plus/hyphen language label.
It rejected nested fences and made no other source edits.
The exact original and unwrapped source hashes are recorded.
The unchanged grader evaluated the resulting source using the
original oracle seed and again at seed + 1000003. The fixed
sum_to inputs do not vary with seed. No additional model calls
or repair attempts were made.

| Language / condition | Strict pass | Compiled after fence removal | Passed both input sets |
| --- | ---: | ---: | ---: |
| HTMLK, plain | 0/5 | 0/5 | 0/5 |
| HTMLK, documented | 0/5 | 1/5 | 1/5 |
| Python, plain | 0/5 | 4/5 | 4/5 |
| Python, documented | 0/5 | 4/5 | 3/5 |

The documented HTMLK clamp implementation passed all 30 inputs at
both seeds using the existing generated-C/GCC grader, not the native
machine-code backend. Python passed seven of ten cells after fence
removal. The raw strict result remains 0/20, not 8/20.
The sensitivity result is exploratory, from one model and five
public tasks with unequal documentation lengths and restricted
language subsets; it does not establish a general language ranking.
The second seed checks the same candidate against additional inputs,
not an independent model generation.

Evidence: `agent-evals/function-results/2026-12-14-qwen2.5-coder-1.5b/`.
The frozen plan, original manifest, strict summary, sanitized per-attempt
grades and source hashes are published. Original prompts and raw model
responses remain local, as required by the evidence policy above.
The published records alone cannot reproduce the exact candidate code.

After launching the baseline, the shared loopback transport was also
hardened to reject reported completion usage above the requested cap.
The baseline used the previous revision, so its usage was independently
checked against the cap. Regression tests cover this change for both
function trials and the five-language comparison runner.
