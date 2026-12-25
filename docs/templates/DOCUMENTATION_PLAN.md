# Documentation plan

Use before a non-trivial documentation change. Keep it short enough to fit in
a PR description or working note; delete sections that do not apply.

## Change

What actually changed?

## Audience

Who needs this information: newcomer, contributor, coding agent, reviewer?

## Reader question

What one question should the document answer?

## Document type

Choose the closest type (see
[DOCUMENTATION_GUIDE.md](../DOCUMENTATION_GUIDE.md)):

- overview / orientation (README)
- current status (STATUS)
- roadmap / planning (ROADMAP)
- how-to / reference
- explanation / architecture or decision
- historical evidence (archive)

## Canonical owner

Which one document owns the changing fact? Is it already listed in
[docs/README.md](../README.md)?

## Evidence

What proves each claim?

- source / tests
- PR / commit SHA
- exact CI run ID and job result
- QEMU / browser / physical evidence class
- measured bytes, instructions or timings

## Change surface

### Must update

- 

### Review for links or short summaries

- 

### Must not update

- 

## Historical handling

Does older wording need to stay as historical evidence? If so, archive it in
`docs/archive/` with the snapshot banner and rebased links; do not delete it.
State whether the new text is a correction, a supersession or a new fact.

## Validation

- [ ] `python3 scripts/check_docs.py`
- [ ] `python3 scripts/roadmap.py --check` (when touching ROADMAP.md)
- [ ] `python3 scripts/agent_feature_map.py validate`
- [ ] `python3 .agents/check_standards.py .`
- [ ] affected contract tests (see DOCUMENTATION_GUIDE.md)
- [ ] repository-wide relative Markdown links resolve
