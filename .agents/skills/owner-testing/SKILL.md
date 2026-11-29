---
name: owner-testing
description: Design and validate meaningful tests, including independent regression oracles, property tests, concurrency, recovery, fault injection, negative cases and coverage gaps.
---

# owner-testing

Start with the user-visible contract and independently derived expected behavior. Choose the cheapest evidence that can falsify the important claim; reuse existing test tools. Prefer a failing regression before a fix when practical. Check that the intended test was discovered, executed, and failed for the right reason; a copied implementation formula or mock that bypasses the changed path is weak evidence.
For input-rich functions or protocols, test domain-relevant invariants: encode/decode consistency, ordering, idempotence, conservation, isolation, reference implementation agreement or valid state transitions. Generate both valid and invalid cases with bounded data, reproducible seeds and minimized counterexamples. Use deterministic exhaustive cases when cheaper; do not add a property-testing framework without need.
For concurrent or distributed state, include relevant reorder, duplicate, disconnect, timeout, partial failure, retry, cancellation, resource exhaustion and recovery cases. Use synthetic/local authorized fixtures and controlled schedules; distinguish simulation from field results.
When stakes warrant, challenge the test with an intentionally wrong implementation or a known historical defect in an isolated scratch environment. Keep protected oracles unchanged, and never hide flaky failures by weakening checks. Report exact revision, commands, counts, seeds/conditions, skipped checks and claim limits. Use owner-review for integration and merge decisions.

For CI or repeated slow validation, inspect actual job timings, changed paths, dependencies and failure history before proposing savings. Select tests by verified change impact, not file extension alone; keep cheap checks for docs, retain relevant security/build/contract coverage for mixed changes, and run full affected checks on unknown or incomplete ranges. Keep required checks reporting on every applicable PR; distinguish intentionally inapplicable work from failed/skipped prerequisites. Use the existing classifier and gates; prove docs-only, mixed, rename/deletion, workflow/config and unknown-range cases, compare equivalent before/after CI evidence, and never disable a required check merely to save time. Consider full scheduled/release validation only if justified and authorized.
