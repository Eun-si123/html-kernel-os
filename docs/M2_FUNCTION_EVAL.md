# M2-UX12 — executable human/agent comparison foundation

Development slice for Issue #104. This is an evaluator, **not an actual model
or human trial**, nor a language-performance comparison. No API requests,
credentials, provider integrations, paid dependencies or production site changes
are required. M2-UX11's earlier reference-program size comparison remains
independent.

## Why function problems?

A constant-output task can be passed by printing a memorized answer.
The five tasks in `agent-evals/function-tasks.json` specify pure functions
with bounded integer inputs: clamp, inclusive summation, digit sum, GCD,
and scaled array lookup. The evaluator, not the candidate, supplies the
entrypoint. An independent Python math oracle derives expected results.
Tests combine edge cases and seeded additional inputs; summation exhausts
its whole stated domain. The seed is retained by the evaluator, not included
in prompts. This public corpus is a development benchmark, not a secret
held-out dataset or proof of correctness on every possible input.

## Reproduce

```sh
python3 scripts/eval_function_candidate.py prompt --task sum_to --language htmlk
python3 scripts/eval_function_candidate.py prompt --task sum_to --language htmlk --documented
python3 scripts/eval_function_candidate.py prompt --task sum_to --language python --documented
python3 scripts/eval_function_candidate.py grade --task sum_to --language htmlk --candidate answer.html --seed 627
python3 -m unittest tests.test_function_candidate_eval tests.test_function_trial_summary -v
```

The documented prompt uses the canonical compiler's machine-readable grammar
for HTMLK and a short Python reference for Python. The plain prompt still
states the required output form, types, and evaluation restrictions;
it does not include reference solutions or oracle outputs.

Candidate source is a function fragment (HTMLK) or plain function definitions
(Python), not a full program. HTMLK uses its existing typed compiler and
native GCC Linux backend. Python is restricted to a declared pure-integer
subset (no imports, attributes, decorators, annotations, external state or
unlisted calls); this is not a comparison with unrestricted Python. Both
use the same task domains, exact integer outputs, and OS resource limits.
No compiler or kernel safety limit is relaxed.

The grader reports source digest, byte count, compiler result, correct case
count, execution result and wall time. Incorrect output, compile/contract
failure, runtime error, timeout and infrastructure failure remain distinct.
Candidate output is not sent anywhere. The shell command is fixed, with no
candidate text interpolated into it.

## Isolation boundary

Linux bubblewrap and host GCC/Python are prerequisites for execution. Candidate
code runs in new user, PID, network and mount namespaces, with dropped
capabilities, cleared environment, a minimal /dev, read-only system tools
and candidate directory, temporary work directories, and CPU/address-space/
output/file-descriptor/time limits. No home or host working directory mount;
the reference oracle remains outside the namespace. Missing/failed bubblewrap
does not fall back to direct host execution. The Python syntax/contract check
and bounded HTMLK compilation happen in the evaluator process, not candidate
execution. System toolchains remain trusted.

This is a bounded local research grader, **not** an independently audited
arbitrary-code sandbox or public multi-tenant service. Host kernel and
read-only system files remain in the trust boundary; do not place secrets in
system tool directories or expose this grader to arbitrary remote submissions.
Run only in a separately approved isolated environment for external model
output. Namespace availability is tested explicitly; on unsupported CI hosts
the field test may skip, which is not a successful isolation test.

## Trial protocol and metrics

Freeze the exact compiler revision, task and oracle hashes, seed set, model
provider/version, task/condition ordering, output budget and retry cap before
a trial. Use the same seed/task per comparison. Do not let candidates edit
the evaluator or see oracle outputs; use additional private held-out tasks
for a genuine generalization test. For repairs, return bounded compiler
diagnostics or a generic failure, not hidden expected answers. Do not
discard provider errors, timeouts or failures.

The manual runner can collect a real model's source separately, grade it
and record a JSONL row. No provider adapter or model authentication is built
into the grader. For each attempt retain model/version, language, condition,
task, 1-based trial and attempt, grade status, compile_ok, and optional
provider-reported output_tokens and generation_ms. Also preserve the exact
raw prompt/response, source digest, grader revision and seed in the experiment
record outside model-writable scope. Do not substitute bytes for tokens or
evaluator runtime for model generation latency.

Example trial plan (illustrative model identity, not measured):

```json
{"groups":[{"model":"provider/model@revision","language":"htmlk","condition":"plain","trials":3}]}
```

Summarize observed records against a predeclared plan:

```sh
python3 scripts/summarize_function_trials.py --plan plan.json --records attempts.jsonl
```

Every planned group contains all five tasks. Missing trials stay in the
denominator, provider/infra failures are counted separately, and duplicates,
gaps and attempts after success are rejected. Token/latency sums include
measurement coverage counts, with null when no measurement exists. These
are recorded observations, not independently authenticated model responses.

## Local evidence (2026-11-29)

Ten manually written reference functions (five HTMLK, five Python) passed
all 328 oracle cases (164 per language) in the actual isolated environment.
Two deliberately constant-zero implementations each passed only 1 of 33
summation inputs and were rejected. Tested malformed code, injected
entrypoint, wrong types/signatures, missing sandbox, symlink/oversize source,
CPU-bound infinite loop, no host home or shadow file, cleared HOME, and
distinct network namespace. Summary tests demonstrate missing trials,
retry counting and missing-token behavior. No real model leaderboard,
human study, generated-token count or physical-machine boot is claimed.

Next: conduct matched real model trials with explicitly authorized provider
access and resource budgets, then prioritize changes using failures; recruit
beginner users separately. Static analysis and the direct native backend
continue as separate engineering gates.
