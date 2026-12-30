---
name: owner-architecture
description: Design or improve module interfaces and architecture when change locality, complexity, reliability or testability is at issue.
---

# owner-architecture

Inspect actual callers, ownership, dependencies, invariants, and change history where available. Find duplication of knowledge, leaky interfaces, circular dependencies, shallow forwarding abstractions and expensive test setup; don't assume all large modules are bad.
Compare viable options against the same caller requirements and invariants. Include no change and local simplification when feasible. Favor a small stable interface hiding real complexity, clear authority and recovery, and tests through behavior seams. Ask where complexity would go if a module disappeared. Test a proposed abstraction against a real difference between callers or a likely change. Share the invariant while keeping independent policies separate. Avoid adapters for hypothetical reuse or splitting modules solely by line count.
Compare who must configure, synchronize or repair each option and how often. Expose settings for meaningful choices. Derive values already determined by authoritative state to avoid manual synchronization. Consider migration, compatibility, resource costs, failure modes and rollback. Use a small prototype or comparative measurement for material uncertainty. Preserve security and data integrity. Select the smallest coherent change that improves actual callers or tests, or report no justified change.
Follow existing ADR conventions for consequential decisions. Where absent, use current task notes. At decision time, capture the choice, alternatives actually examined, evidence and tradeoff. Distinguish measured results from estimates and flag critical untested assumptions. If the choice changes, note what changed it. Label later proposals as such. Never invent comparisons. Routine reversible work needs no extra ADR.

Use owner-research for material external tradeoffs and owner-ux for changes to human interaction. For resource claims, use comparable measurements from the project, with owner-performance if available.

Trace public contract changes through existing consumers; for migrations, check preserved data and the project's recovery path. Use owner-interface or owner-migration for the respective task if available.

When auditing technical debt, distinguish demonstrated defects and measurable maintenance friction from aesthetic preferences. Consider test, dependency, documentation, operational and architectural debt; rank by user impact, failure risk, recurrence, dependencies and effort. Preserve working interfaces and choose no change when an expensive rewrite lacks evidence. Record candidates in the existing tracker only when authorized.
