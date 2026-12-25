# Change plan

Use this before substantial implementation work. Remove sections that are
genuinely irrelevant; do not fill them with boilerplate.

## Problem

What observed behavior, risk, missing capability or maintenance problem are we
addressing?

## Intended outcome

What should be true after the change?

## Scope

### In scope

- 

### Out of scope

- 

## Affected surfaces

- [ ] Compiler / language / IR (`compiler/`)
- [ ] Generated-C backends (Linux / kernel / Ring3)
- [ ] Direct x86-64 backend N2/N3/N4 (`compiler/native_x86.py`)
- [ ] Kernel runtime (`boot/`)
- [ ] Website / Boot Lab / M5 Live (`site/`)
- [ ] Scripts, tests, workflows
- [ ] Documentation / repository policy
- [ ] Other:

## Risk classification

- Risk: Low / Medium / High
- Why:

## Invariants that must remain true

- 

## Failure modes considered

Partial completion, stale state, malformed input, bounds/overflow, replayed or
wrong-owner frames, privilege escalation, refusal codes, source-mutation
provenance, rollback.

- 

## Evidence classes required

- [ ] Source unit tests
- [ ] Native object compilation (`gcc -Werror`)
- [ ] Exact-head CI
- [ ] QEMU boot (name the script and mode)
- [ ] Browser (Chromium/Playwright)
- [ ] Physical hardware (state if NOT RUN)

Specific checks:

- 

## Compatibility and support impact

- Language surface / accepted HTML change: Yes / No
- Target parity (`docs/TARGET_PARITY.md`) change: Yes / No
- Existing example or diagnostic contract change: Yes / No
- Migration required:

## Documentation plan

Follow [DOCUMENTATION_GUIDE.md](../DOCUMENTATION_GUIDE.md).

- Canonical owner(s):
- Must update:
- Review only:
- Archive needed:

## Recovery / rollback

If the change fails or partially completes, what state remains usable and how
is it reverted?

## Completion evidence

Fill this after implementation.

- Commit / PR:
- Tests actually run (command + result):
- Tests not run:
- QEMU / browser / physical status:
- Remaining uncertainty:
