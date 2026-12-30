# M2-UX4 (usability evidence) evaluation protocol — Issue #104

**Status: NOT RUN.** This document owns the protocol and the deterministic
verifier for the Issue #104 gate `M2-UX4 — real usability evidence (NOT RUN)`.
It is not evidence that the gate is met. No matched human or blinded coding-agent
sessions have been recorded yet; the gate stays **NOT RUN** until sessions that
follow this protocol are run and their inputs, methodology and results are
published.

## Naming: two different things called `M2-UX4`

| Usage | Meaning | Status |
| --- | --- | --- |
| Issue #104 (2026-11-23) `M2-UX4 — real usability evidence` | Matched beginner humans and coding agents implement five tasks in HTMLK and a Python baseline; time, errors, fix iterations, correctness, lines/nesting, context/token efficiency and error clarity are measured and published. | **NOT RUN** |
| Repository docs `M2-UX4` (PR #108) | Browser HTMLK source authoring in M5 Live: [M2_WEB_EDITOR.md](M2_WEB_EDITOR.md), [STATUS.md](STATUS.md) `## M2-UX4 GitHub Pages local source editor`, [ROADMAP.md](ROADMAP.md) `**M2-UX4 GitHub Pages source authoring (merged PR #108)`. | Merged, Chromium verified |

To keep the collision visible, this document writes **M2-UX4 (usability
evidence)** for the #104 gate and **M2-UX4 (browser editor, PR #108)** for the
shipped editor. The merged editor, the deterministic verifier in
[scripts/eval_ux_tasks.py](../scripts/eval_ux_tasks.py) and the 2026-12-30
first-timer audit (one non-blinded agent walking through the tools) do **not**
satisfy the #104 gate.

## The five canonical tasks

The prompt text, order and exact oracle stdout are identical for HTMLK and the
Python baseline. A candidate program reads no input, prints only the oracle
stdout (byte-for-byte, including the single trailing newline) and exits with
status 0.

| ID | Prompt shown to the participant | Oracle stdout |
| --- | --- | --- |
| `print` | Print exactly `Hello, HTMLK!` on one line and nothing else. | `Hello, HTMLK!\n` |
| `variables` | Declare x = 7 and y = 5, compute x * y + 3 in a third variable named total, and print total. | `38\n` |
| `branching` | Set n = 7. If n is at least 5 print `big`, otherwise print `small`. | `big\n` |
| `loops` | Use a loop to add the integers 1 through 10 inclusive and print the sum. | `55\n` |
| `helpers` | Define a function square(x) that returns x * x, and print square(9). | `81\n` |

These five strings are the `TASKS` constant of
[scripts/eval_ux_tasks.py](../scripts/eval_ux_tasks.py); the doc and the script
are checked against each other by a unit test.

## Identical rules for HTMLK and the Python baseline

- Same five prompts in the same order, with the prompt never containing the
  expected output, and the same time limit and attempt budget for both
  languages.
- Candidate files are named `<task>.html` (HTMLK) and `<task>.py` (Python),
  each in its own fresh, empty candidate directory.
- Same machine, OS and timeout (harness default 15 s per subprocess), stdin
  closed, no network required.
- **HTMLK grading:** `python3 scripts/htmlk.py check <file> --target linux
  --json` (diagnostic JSON), then `python3 scripts/htmlk.py run <file> --native
  --json` (no C compiler needed).
- **Python grading:** an isolated syntax check (`python3 -I -c "compile(...)"`),
  then `python3 -I <file>`.
- **Documentation is matched in kind:** each language group gets only that
  language's own standard reference — for HTMLK `htmlk.py describe --brief` and
  `htmlk.py explain`, for Python the evaluator's ordinary Python reference.
  Do not give HTMLK-only tips taken from this repository's audit to only one
  group. Record exactly what was provided.
- **Blinding:** a "blinded" participant does not see the oracle table in this
  document, the harness report, or repository audit notes about HTMLK
  beginner errors. Record whether the session was blinded.
- **Session record:** record participant type (human beginner with prior
  programming experience, or coding agent with model name/version, settings
  and tools), the order in which the two languages were attempted, and the
  date. The full #104 gate expects matched participants; a convenience sample
  must be labeled as such.
- **First attempt versus final:** save the first submitted draft before any
  repair (for example `first/`) and grade it to measure first-attempt check
  pass; grade the final candidate directory to measure final correctness.

## Metrics

| Metric | Definition | Recorded by |
| --- | --- | --- |
| first-attempt check pass | Candidate passes the language's check step on the first submitted draft with no edits: HTMLK `check --json` reports `ok: true` with zero error diagnostics; Python passes the syntax check. Rate = passing tasks / 5. | harness field `first_attempt_check_pass` (run it on the first-draft directory) |
| runtime oracle pass | Run finishes without timeout, exit code is 0, and stdout exactly equals the oracle stdout. | harness field `runtime_oracle_pass` |
| error count | Number of error diagnostics in the check step's JSON for the graded candidate. `diagnostics_with_hint` and `diagnostics_without_hint` report how many carry a non-empty hint (Python `SyntaxError` records carry no hint). | harness fields `error_count`, `diagnostics_with_hint`, `diagnostics_without_hint` |
| diagnostic hint helpfulness | Evaluator's rating of the hints a task's candidate received: `helpful`, `partly_helpful`, `unhelpful`, `misleading`, `missing` (no hint was shown) or `not_applicable` (no diagnostics). Supplied with `--ratings ratings.json`; unrated tasks remain `null` — the harness never derives this value. | evaluator, via `--ratings` |
| time, fix iterations, lines/nesting, context/token efficiency | Defined by Issue #104. Recorded in the session sheet, not measured by the harness: time from prompt shown to final passing run (or limit); fix iterations = check-result → edit rounds; tokens from the participant tool's own usage report with the tool named. | evaluator session sheet |

## Running the verifier

```sh
# Prove the five fixed oracles are achievable in each language at this revision
python3 scripts/eval_ux_tasks.py --language htmlk --reference
python3 scripts/eval_ux_tasks.py --language python --reference

# Grade session candidates (<task>.html or <task>.py); writes a JSON report
python3 scripts/eval_ux_tasks.py --language htmlk \
  --candidates sessions/<date>/<participant>/first/htmlk --out report-htmlk-first.json
python3 scripts/eval_ux_tasks.py --language python \
  --candidates sessions/<date>/<participant>/final/python \
  --ratings ratings.json --out report-python-final.json

python3 -m unittest tests.test_eval_ux_tasks -v
```

The JSON report has `schema_version: 1`, `language`, `mode` (`reference` or
`candidates`), `runner`, one row per task (prompt, `expected_stdout`,
candidate, `status` of `pass`, `oracle_mismatch`, `run_failed`,
`check_failed`, `check_error` or `missing`, the check/run outputs, parsed
diagnostics and counts, `hint_helpfulness`) and a `summary` with
`first_attempt_check_pass_rate`, `runtime_oracle_pass_rate`, `total_errors`,
hint counts and rating counts. Missing tasks are reported as `missing` and count
as not passed. The exit code is 0 only when all five tasks pass `runtime_oracle_pass`;
the report is written either way when `--out` is given.

`ratings.json` is a JSON object mapping task id to one rating, for example:

```json
{"print": "helpful", "branching": "misleading", "variables": "not_applicable"}
```

**Execution caution:** the verifier runs candidate programs on the host —
HTMLK `run --native` executes a generated Linux ELF and the Python baseline
runs the script with `-I`. It is a task oracle, not a sandbox. Grade only
candidates from a session you trust, or run the verifier inside a disposable
VM. `--reference` runs only the embedded reference solutions.

## Explicit non-claims

- **NOT RUN:** no human or blinded-agent session has been recorded, so
  M2-UX4 (usability evidence) is not met and no usability result exists yet.
- A passing `--reference` run proves only that the five oracles are achievable
  in this revision. Reference solutions are written by the repository, not by
  participants, and are not usability evidence.
- The harness measures deterministic pass/fail and diagnostic counts. It does
  not measure time, fix iterations, lines/nesting, token use or hint
  helpfulness by itself.
- Not a sandbox, not a model or agent leaderboard, and no statistical claim
  follows from any single run.
- Nothing here supports a claim of Python-level ease or C++/Rust-level
  performance (Issue #104's "no unsupported claims" rule applies).
- M2-UX4 (browser editor, PR #108) and the 2026-12-30 first-timer audit are
  not substitutes for this gate.

## Publishing results

Issue #104 requires inputs, methodology and results to be published. Publish
together: these prompts and oracle stdout (this document), participant setup
and blinding, model/settings for agent sessions, the documentation that was
provided, the per-language harness JSON reports, the `ratings.json` used, and
the session sheet for the metrics the harness does not measure.
