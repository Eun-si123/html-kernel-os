# Cross-agent feature-to-regression map

A small, machine-readable review aid inspired by the TeamForge and BetterNet-App approach. This is useful to Codex, Claude Code, ChatGPT, Copilot and humans alike.

```sh
python3 scripts/agent_feature_map.py validate
python3 -m unittest discover -s scripts -p 'test_*.py' -v
python3 scripts/agent_feature_map.py impact --base origin/main --head HEAD
```

The feature contract points at **existing source and regression test files**. An `impact` result recommends the tests to review; it **does not execute them**, guarantee completeness, or prove a bootable OS. Files that are not mapped remain subject to code review and testing. Never synthesize a PASS from a feature-map count.

For changes to HTML parser semantics, use [tests/test_compiler.py](../tests/test_compiler.py). For the static site, use [tests/test_site.py](../tests/test_site.py). Status and evidence belong in [docs/STATUS.md](../docs/STATUS.md) and [docs/VALIDATION.md](../docs/VALIDATION.md). No model or agent quality leaderboard is implied.

## Language usability baseline

Run `python3 scripts/eval_language_usability.py` for the six fixed, trusted equivalent legacy/current HTMLK and Python examples. This is an executable baseline, not an LLM evaluation or arbitrary code sandbox. See [evaluation gates](../docs/M2_LANGUAGE_ERGONOMICS.md) for real model and novice trials.

## Input-dependent function evaluation (M2-UX12)

The five public tasks in `function-tasks.json` have an independent
multi-input oracle. `scripts/eval_function_candidate.py` emits model prompts
and grades bounded candidate functions in an opt-in Linux namespace.
`scripts/summarize_function_trials.py` retains missing trials and failure
counts against a frozen plan. See [contract, commands and limitations](../docs/M2_FUNCTION_EVAL.md).
Reference tests are not measured LLM outcomes.

## Five-language comparison pilot

`scripts/eval_language_comparison.py` runs the same six stdout-only tasks
(`comparison/tasks.json`) in HTMLK, Python, C, C++ and Rust through one model, one
prompt shape, one attempt budget and one extraction rule, and records first-attempt
compile and functional results, repairs, tokens and time per cell. `--verify-references`
compiles and runs the 30 reference programs (6 tasks x 5 languages) first, so a task
that no language can solve is caught before any model request. A language whose
toolchain is missing is reported `unavailable`, never as a failure.

The harness is not a benchmark: see [the pilot report](../docs/AGENT_LANGUAGE_COMPARISON.md)
for the recorded run with a 0.5B local model, its exact conditions and seven stated
limitations.

## Model trial execution (M2-UX13)

`scripts/run_function_trials.py` creates a dry-run plan or, only with
`--execute`, uses an explicitly selected model through a trusted loopback
chat-completions gateway. It integrates independent function grading and
failure-preserving summaries with bounded repairs and local evidence files.
See [runner contract](../docs/M2_MODEL_TRIALS.md). The HTTP fixture is not an
actual model benchmark.
