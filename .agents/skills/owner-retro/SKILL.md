---
name: owner-retro
description: Improve the agent environment after repeated mistakes, stalled work, costly context use or a substantial task; prioritize durable, evidence-backed fixes.
---

# owner-retro

Use the task's available checkpoints, diffs, actual test logs and user feedback, not private transcript mining. Identify repeated or severe failure mechanisms: missing navigation, stale docs, weak tests, overlapping work, incomplete acceptance, tool friction, context overload or ineffective instructions.
Distinguish one-off mistakes from repeatable patterns. Prefer deterministic checks or safer defaults for mechanically detectable errors; put the check at the earliest existing step with the information and authority to act. Verify that the real entry point catches the defect, explains the next action and permits a nearby valid case. Clarify an instruction only for genuine judgment gaps; reuse existing tooling instead of inventing new loops, databases or policy layers. Compare effort, expected benefit, and added failure modes.
Recommend or implement only authorized changes; keep the evaluator, permissions and publication boundaries independent of any self-improving agent. Test the prevention against a known failing case and a normal case when practical. Record evidence, decision, limits and rollback; no claim of improved model behavior without a comparable evaluation. Skip ceremony for a trivial successful task.

For a proposed skill or instruction change, choose representative failure and non-trigger cases; compare against baseline using owner-agent-eval when possible. Do not assert a prevention improved model behavior from a static check.

When auditing instructions, first inventory references and check paths, command availability, contradictions, duplicate policy owners and obsolete claims with deterministic inspection where practical. Distinguish the reviewed revision, installed bytes, guidance actually loaded by this client/session, and observed behavior. Prefer supported inspection or explicitly read the pinned task-relevant file; mark loading unverified otherwise. Behavior and usefulness need matched runs; do not cut safety rules based on reviewer votes or one favorable example.

For reusable lessons, check the existing owner-approved private feedback thread when accessible. Deduplicate by root cause, add only new evidence, keep project-only issues in the project tracker, and record accepted/deferred/rejected/needs-evidence decisions. Periodically revisit the relevant, authorized lessons when correcting a recurring failure: retain source, scope and conditions; mark contradicted or superseded assumptions as such, remove redundant operative wording, and preserve historical evidence. Never promote an old assertion into an instruction or overwrite a current user decision. Link accepted improvements to a small PR and its validation; follow existing authorization and versioned rollout. If private feedback access is absent, keep a redacted task-level note for an authorized reviewer to relay. Feedback volume or model votes are not outcome measurements.
