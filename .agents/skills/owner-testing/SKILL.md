---
name: owner-testing
description: Design and validate meaningful tests, including independent regression oracles, property tests, concurrency, recovery, fault injection, negative cases and coverage gaps.
---

# owner-testing

Start with the user-visible contract and independently derived expected behavior. Choose the cheapest evidence that can falsify the important claim; reuse existing test tools. Prefer a failing regression before a fix when practical. Check that the intended test was discovered, executed, and failed for the right reason; a copied implementation formula or mock that bypasses the changed path is weak evidence.
For input-rich functions or protocols, test domain-relevant invariants: encode/decode consistency, ordering, idempotence, conservation, isolation, reference implementation agreement or valid state transitions. Generate both valid and invalid cases with bounded data, reproducible seeds and minimized counterexamples. Use deterministic exhaustive cases when cheaper; do not add a property-testing framework without need.
For concurrent or distributed state, include relevant reorder, duplicate, disconnect, timeout, partial failure, retry, cancellation, resource exhaustion and recovery cases. Use synthetic/local authorized fixtures and controlled schedules; distinguish simulation from field results.
When stakes warrant, challenge the test with an intentionally wrong implementation or a known historical defect in an isolated scratch environment. Keep protected oracles unchanged, and never hide flaky failures by weakening checks. Report exact revision, commands, counts, seeds/conditions, skipped checks and claim limits. Use owner-review for integration and merge decisions.
