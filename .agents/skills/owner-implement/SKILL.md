---
name: owner-implement
description: Implement, debug, refactor or improve a codebase with evidence and bounded changes.
---

# owner-implement

Inspect actual branch, source, callers and tests; check overlapping work. Reproduce defects or identify a falsifiable hypothesis. Prefer existing capabilities, deep modules with simple interfaces and the smallest coherent solution; avoid speculative abstractions. Test normal, negative and boundary behavior as risk warrants, preserving existing protections. Compare performance under equivalent conditions. Never weaken assertions or hide failures to pass a gate. Distinguish code written from behavior verified.

For version-sensitive behavior, identify actual dependency/version and consult the relevant official documentation, installed API or authoritative source/test. Resolve source/runtime disagreement before making strong claims. For multi-step work, implement a thin observable slice, test, verify, checkpoint and move to the next ready slice; use existing roadmap and owner-milestone for larger work.

For a difficult or repeated failure route to owner-diagnose; for a material testing gap route to owner-testing; for uncertain external API or architecture evidence route to owner-research. Do not require these for routine changes.

Treat your own and other agents' diagnoses, edits and test oracles as fallible. If evidence contradicts a conclusion, stop compounding it, identify the smallest affected surface, correct the cause, recover and revalidate. Turn recurring failures into focused regressions or mechanical guards when the benefit justifies the maintenance cost. For substantial work use owner-review's bounded adjacent-risk pass without turning routine work into an open-ended audit.
