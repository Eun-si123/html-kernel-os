---
name: owner-testing
description: Design and validate meaningful tests, including independent regression oracles, property tests, concurrency, recovery, fault injection, negative cases and coverage gaps.
---

# owner-testing

Start with the user-visible contract and independently derived expected behavior. Choose the cheapest evidence that can falsify the important claim; reuse existing test tools and verification paths. Confirm the intended test was discovered and ran. For fixes, prefer a regression that fails on the actual defect and passes after the fix under matched conditions. Check that a new guard still allows a nearby valid case. A copied implementation formula or mock that bypasses the changed path is weak evidence.

For material workflows, exercise the real entry point in an authorized test environment. Observe the resulting state and relevant side effects. Before adding parallel runs, verify a repeatable single run and isolate mutable state.
If verification is hard to find or stale, update the existing guide or map within scope. Link the affected feature to prerequisites, the command or user action, expected evidence and any outstanding device checks. Recheck changed steps when safe. Never document a product regression as expected behavior.

For consequential handoffs or recovery, use existing tests or an authorized walkthrough with representative prior state. Reproduce the limiting condition. Exercise the critical user step without completing it in test setup. Verify the next useful action and retained data. Automation alone cannot establish discoverability or reasonable effort.
For an expected non-event, show the path ran and processing finished. Use a completion signal or a later allowed effect on the same ordered path. Silence after a delay is inconclusive.
For input-rich functions or protocols, test domain-relevant invariants: encode/decode consistency, ordering, idempotence, conservation, isolation, reference implementation agreement or valid state transitions. Generate both valid and invalid cases with bounded data, reproducible seeds and minimized counterexamples. Use deterministic exhaustive cases when cheaper; do not add a property-testing framework without need.
For durable writes, reopen through the real reader. Include previously saved data when formats change. A timeout can follow a commit. Reconcile the outcome or use established idempotency guarantees before retrying. Check that late results preserve newer work.
For concurrent or distributed state, exercise relevant reorder, duplicate, disconnect, timeout, partial failure, retry, cancellation, resource exhaustion and recovery paths. Use authorized local fixtures and controlled schedules. Distinguish simulation from field results.
When stakes warrant, challenge the test with an intentionally wrong implementation or a known historical defect in an isolated scratch environment. Keep protected oracles unchanged, and never hide flaky failures by weakening checks. Report exact revision, commands, counts, seeds/conditions, skipped checks and claim limits. Use owner-review for integration and merge decisions.

For CI or repeated slow validation, inspect actual job timings, changed paths, dependencies and failure history before proposing savings. Select tests by verified change impact, not file extension alone; keep cheap checks for docs, retain relevant security/build/contract coverage for mixed changes, and run full affected checks on unknown or incomplete ranges. Keep required checks reporting on every applicable PR; distinguish intentionally inapplicable work from failed/skipped prerequisites. Use the existing classifier and gates; prove docs-only, mixed, rename/deletion, workflow/config and unknown-range cases, compare equivalent before/after CI evidence, and never disable a required check merely to save time. Consider full scheduled/release validation only if justified and authorized.
