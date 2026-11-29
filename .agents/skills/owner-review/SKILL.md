---
name: owner-review
description: Review diffs, test evidence, CI and merge readiness according to actual risk.
---

# owner-review

Inspect latest head/base, diff, related PRs and exact CI results. Classify risk by correctness, security, data loss, compatibility, concurrency and recovery. Low-risk docs need focused checks; boundary changes need relevant negative/integration tests and independent review when feasible. A green badge is not field evidence. Report implemented, static review, executed tests, device/field evidence and missing checks separately. Never merge by this skill alone; follow local authority, privacy checks and publication rules. Read back post-mutation state.

Review feedback as a hypothesis, not an order: verify against current callers, contracts and tests, accept or reject with reasons. Before a strong completion claim, inspect exact-revision executed evidence; rerun stale or impacted checks. For risky diffs follow transitive callers, affected permissions and known historical regressions; do not trust diff size as a risk proxy.

Release readiness requires owner-release where artifact or publication behavior changes; for dependencies and CI trust changes use owner-supply-chain.

Inspect actual commit author, committer and trailers before publishing. Preserve project attribution and privacy rules and required higher-priority client metadata when compatible. A known vendor-generated no-reply co-author may be an additional trailer only if the local policy and checkers explicitly permit it; do not infer authenticated identity from a trailer or publish a private email/session URL. If these requirements conflict, report the blocker rather than silently discarding a required trailer or weakening a privacy gate.

For substantial high-risk decisions, request an independent review when a suitably scoped reviewer is available. Give the reviewer the contract and artifact without the implementer's preferred verdict; ask for falsifying evidence. Split review dimensions only where useful (security, data loss, performance, testing, UX), merge duplicate root causes, and calibrate severity from actual impact and likelihood rather than reviewer votes. Resolve disagreements with source/tests or explicitly report uncertainty. Use a bounded second look if no independent reviewer is available; do not claim independence or spawn teams for routine changes.

For substantial work, do one bounded adjacent-risk pass after the primary checks. Challenge the user's and your own framing: what must be true, what evidence could refute it, what failure or hidden requirement could a user, operator or maintainer encounter? Inspect only plausible affected surfaces, including correctness, data loss, security, UX, resource waste, CI cost and unnecessary complexity. Compare no change and simpler alternatives; rank findings by evidence, impact, likelihood, effort and reversibility. Fix verified issues within authorized scope; report material out-of-scope risks separately and do not silently expand the task. Skip broad scans for trivial changes. Confidence or another model's agreement is not independent evidence; a reviewer may share the same blind spot.
