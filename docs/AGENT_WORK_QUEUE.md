# Agent work coordination — lightweight GitHub-native policy

This small repository uses GitHub Issues, PRs, and branches as its **live** work queue. This document does not implement a scheduler, agent runner, automatic PR claim, database or exclusive distributed lock.

## Selection and priority

1. Read current Issues, open PRs, **all remote branches (`git branch -r`)**, CI, [STATUS.md](STATUS.md), and [ROADMAP.md](ROADMAP.md) before opening a new task. Active work by another agent may exist on a pushed branch before a PR is opened. Use one stable M-ID (or N-track ID) and a pass/fail gate from the roadmap.
2. Prefer verified release/boot blockers, then tested correctness/security defects, then bounded feature improvements, then speculative refactoring.
3. Classify a proposed Issue using optional `priority:p0..p3` and `agent:agent-ready | needs-decision | needs-field-test | blocked | triage` labels when they exist. **Missing labels are untriaged**, not authorization to work.
4. If an Issue has an active PR, a pushed work branch touching the same files, or another agent's visible claim, coordinate or pick an independent surface rather than duplicating it.
5. Prefer a dedicated task branch. When several agents work concurrently, partition file ownership cleanly (for example, keeping documentation/governance edits separate from active compiler backend optimization branches) and recheck overlapping changed paths again before PR submission.

## Continue without a new task description

For an authorized “continue” request, resume the nearest unmet actionable roadmap gate, first reconciling existing implementation, open PRs, pushed branches, and exact-head CI. Complete successive related acceptance steps in the available session; a patch or PR is a checkpoint, not automatically the end of the requested milestone. Update the existing status/roadmap only when the evidence changes. If an external dependency or field test blocks a gate, record the exact unblock condition, keep its status pending, and select independent work that does not assume it passed. Stop on achieved scope, actual limits or lack of justified safe work, not a quota of commits. Existing publication/merge and concurrency boundaries remain in force.

## Evidence and claim convention

- A descriptive claim comment may record `agent name`, `branch`, `issue number`, `intended files` and bounded expiry, with no private data. It is **advisory**, not an atomic lease.
- Two claims can race. Failure to observe another claim does **not** guarantee exclusive ownership.
- PR body should capture exact source SHA, goal, regression tests, CI lane/status, unrun QEMU/browser/hardware checks, and rollback.
- Follow-up after interruption must inspect the live checkout; a saved checkpoint is not proof work has stopped.
- No commit or Issue churn for scheduling quotas alone. A correct **no change** decision is valid if no justified task is ready.

## Readiness vocabulary

- `agent-ready`: bounded, approved implementation with relevant failure tests; not self-authorization.
- `needs-decision`: meaningful conflicting semantics requiring owner choice.
- `needs-field-test`: code may exist but real QEMU/physical validation remains.
- `blocked`: specific missing prerequisite, pending CI or dependency.
- `triage`: scope/evidence incomplete.

Queue state cannot weaken CI, source review, identity privacy, branch protections or release/deployment controls.
