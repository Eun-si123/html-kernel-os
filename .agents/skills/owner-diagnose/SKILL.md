---
name: owner-diagnose
description: Investigate difficult or recurring bugs, build failures, intermittent incidents and unexpected behavior with reproducible evidence rather than speculative patches.
---

# owner-diagnose

1. Pin the affected user scenario, exact revision, environment, expected and actual behavior, and last known good state. Inspect existing issue ownership and minimize the reproducer. Stabilize or contain an active incident first if necessary; preserve evidence and rollback.
2. Trace the failing path across callers, state transitions, process and trust boundaries. Gather redacted observations at the point where reality diverges; compare a working case under matched conditions. For intermittent failure, record frequency and timing rather than declaring one pass a fix.
3. Test competing causes by varying one important factor at a time. Recreating a symptom shows a possible cause. Before attributing the original failure, match distinguishing evidence from that incident or leave the cause open. Revisit failed explanations. Do not pile on retries, delays, flags or catch-all handlers.
4. Create a regression that fails on the demonstrated defect when practical. Fix the supported cause, then rerun the original reproduction and relevant regression suite. For a temporary mitigation, name the underlying uncertainty and follow-up.
5. Report observations, hypothesis outcomes, causal confidence, exact commands/results, changed behavior and remaining risks. If no safe reproduction or necessary environment exists, mark diagnosis incomplete and identify the next useful test. Use owner-testing for stronger oracles.

During an active incident, follow the project's response procedure and authorization boundaries; preserve evidence, contain damage and verify recovery before extended investigation. Use owner-incident if available.
