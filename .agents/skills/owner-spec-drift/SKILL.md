---
name: owner-spec-drift
description: Compare a specification or roadmap acceptance gate to current source, tests and runtime evidence; identify missing behavior and unsupported claims.
---

# owner-spec-drift

Read the existing spec, decisions and current revision; distinguish planned behavior from claimed implementation. Extract material observable claims, each with its owning spec section and acceptance condition. Inspect exact source, callers, tests and available executed evidence, including counterexamples and alternate paths.
For each claim classify supported, partial, contradicted, not found, or unverified; distinguish code existence from executed and field evidence. Cite file paths/lines or commit, actual commands and results; absence of a text match alone is not absence of behavior. Record changes since the spec baseline if available, but verify current state even when the diff is empty.
Report the highest-impact mismatch first and propose whether to fix code, correct stale docs, or ask for an owner decision. No silent scope changes or acceptance of drift, no automatic cache or issue writes. Use the project's canonical status and test records; only update them when authorized. This is a read-first audit, not a substitute for testing.

For substantial or recurring work, reconcile intended scope against actual supported, partially supported, refused, local-only and unverified workflows. Include ordinary paths and combinations not covered by agent-authored tests; check both caller and receiver, not only a guard or helper. A refusal can be correct safety behavior but cannot count as delivering the refused feature. Preserve acceptance criteria unless the owner explicitly approves a scope change; link unresolved gaps to the existing tracker with priority, dependency, next action and revisit trigger. Distinguish a necessary invariant from a temporary implementation limit; avoid blindly removing safeguards.
