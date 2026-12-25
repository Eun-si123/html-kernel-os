# Status capability update template

Use this when adding or changing one capability in `docs/STATUS.md`. Copy only
the parts you need; keep the wording honest about the evidence class.

## 1. One-row dashboard entry

Add or replace one row in the "Current state at a glance" or "Capability
matrix" table. Keep each cell short; link to the detail instead of pasting a
CI log.

```markdown
| <M?> <capability> | <IMPLEMENTED / PASS (bounded) / LOCAL PASS / NOT RUN / NOT IMPLEMENTED / GOAL> | <what was actually verified, with the exact command, PR or CI run if short; state the boundary in the same cell> | [<owner doc>](<path>) · [full evidence](archive/STATUS_HISTORY.md) |
```

Rules for the row:

- State is one of the repository's evidence words: `IMPLEMENTED`,
  `LOCAL PASS`, `CI PASS`, `QEMU BOOT PASS`, `BROWSER BOOT PASS`,
  `NOT RUN`, `NOT TESTED`, `NOT IMPLEMENTED`, `GOAL`.
- Name the **strongest evidence actually observed**, not the strongest one
  that might follow.
- If nothing newer exists, reuse the archived row's exact PR/SHA/run ID.

## 2. Full capability record (when detail is needed)

### Capability

**Name:** `<capability>`  
**Milestone:** `M?` · **State:** `<state>`

### What exists

Only what is implemented in current source. Name files or commands.

### Evidence

Separate by class; delete classes that were not run (do not write "N/A" as a
substitute for honesty):

- Source / unit tests: `<command>` — `<result>`
- Native object compilation: `<result or NOT RUN>`
- Exact-head CI: `<workflow run ID + result>`
- QEMU boot: `<PASS / FAIL / NOT RUN>` — `<command>`
- Browser (Chromium/Playwright): `<PASS / FAIL / NOT TESTED>`
- Physical hardware: `<PASS / FAIL / NOT RUN>`

### Remaining boundary

What is still unverified, opt-in, unsupported or blocking a stronger claim.

### Links

PR/commit, owner document, issue, or archived evidence path.

## 3. Wording checks

Before writing:

- **implemented** — current source contains it;
- **tested / verified** — name the exact command, test run or CI run;
- **merged** — name the PR and, when shortening, keep the PR number;
- **supported** — the project intentionally makes that support claim;
- **fixed** — merged implementation is not the same as pending validation;
- **released** — name the exact artifact; there is no release process yet.

Never delete old evidence while editing a row: move the old wording to
`docs/archive/STATUS_HISTORY.md` (see the archive procedure in
[DOCUMENTATION_GUIDE.md](../DOCUMENTATION_GUIDE.md)).
