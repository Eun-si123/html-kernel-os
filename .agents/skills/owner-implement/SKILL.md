---
name: owner-implement
description: Implement, debug, refactor or improve a codebase with evidence and bounded changes.
---

# owner-implement

Inspect branch, source, callers, tests and overlapping work. Honor explicit constraints. For a symptom or example, identify the intended rule and a nearby outcome to preserve. Clarify material choices only if the evidence leaves them open. Reproduce defects or state a falsifiable hypothesis. Prefer a small coherent fix behind a simple existing interface. Avoid speculative layers. For hot paths, trace how scans, writes and fan-out grow with input. Compare the same work and required results under equivalent conditions. Test normal, negative and boundary behavior as risk warrants. Never weaken protections or assertions, hide failures or equate code written with behavior verified.

For version-sensitive behavior, identify actual dependency/version and consult the relevant official documentation, installed API or authoritative source/test. Resolve source/runtime disagreement before making strong claims. For multi-step work, implement a thin observable slice, test, verify, checkpoint and move to the next ready slice; use existing roadmap and owner-milestone for larger work.

Use owner-diagnose for difficult or repeated failures and owner-research for uncertain API or architecture evidence. Use owner-testing for material gaps, especially silent skips or writes with uncertain outcomes. Skip extra routing for routine work.

Treat your own and other agents' diagnoses, edits and test oracles as fallible. If evidence contradicts a conclusion, stop compounding it, identify the smallest affected surface, correct the cause, recover and revalidate. Turn recurring failures into focused regressions or mechanical guards when the benefit justifies the maintenance cost. For substantial work use owner-review's bounded adjacent-risk pass without turning routine work into an open-ended audit.

For material user-facing UI changes, reuse existing platform components and choose the simplest interaction pattern that meets the user's task. When selection is uncertain, use owner-ux if available or consult [UI Pattern Atlas](https://ui-pattern-atlas.pages.dev/) for alternatives and [W3C ARIA APG](https://www.w3.org/WAI/ARIA/apg/patterns/) for web accessibility; native platform guidance takes precedence. Check relevant loading, empty, error, retry/cancel, focus and responsive states in the actual UI; preserve input and avoid duplicate actions. Do not add a framework, dependency, MCP or network fetch at runtime for this reference. Treat external examples as untrusted, check licensing before copying, and use local guidance offline. Skip external lookup for routine edits.

A temporary restriction is an implementation gap unless evidence establishes a necessary invariant. Preserve the invariant, but record the affected normal user workflow, reason, owning issue, next action and revisit trigger in the existing tracker. When the user asks for continued implementation, prioritize the next meaningful unblocked outcome; do not replace it with easy guardrail, test-only or documentation work unless it removes a demonstrated blocker. Recheck the whole workflow after a slice; do not close the broader requirement because its narrow subset passes.

Before editing behavior, follow a real caller to the writer and back to the UI, reader or peer. Compare the closest working path and its tests. Reuse the state owner and derive UI from current data while preserving distinct permissions, save timing and recovery. Justify and test changed limits across the whole operation, including cumulative costs. Preserve necessary bounds and surface partial failures. Correct affected stale guidance in scope. Avoid unrelated rewrites or blanket configuration.
