# Delivery record template

Use this when a merged PR adds a verified capability and you need to sync
`docs/STATUS.md`, `docs/ROADMAP.md` or a dated delivery note. Keep the record
short; the merge PR body and CI runs already hold the full log.

## Short table row (preferred)

Add one row to the "Latest verified deliveries" table in `docs/STATUS.md`:

```markdown
| <YYYY-MM-DD> | <change, one line> | <squash SHA> | <evidence class + result: e.g. PR CI `<run>` test job SUCCESS; QEMU PASS> | [<owner doc>](<path>), [N2 §<n>](N2_NATIVE_BACKEND.md) |
```

## Narrative record (only when a table row cannot carry it)

```markdown
### <M?> — <title> (merged PR #<n>, `<squash SHA>`, <date>)

- **What landed:** <observable behavior; exact command, tag, attribute or
  error code names preserved>.
- **Evidence:** <PR-head and/or merged-main CI run IDs and job result>;
  <local tests that actually ran>; <QEMU/browser/physical status>.
- **Boundary:** <what was NOT run or remains unimplemented>.
- **Docs updated:** <owner documents>.
```

## Roadmap delivery line

When a milestone delivery replaces or extends a roadmap paragraph, keep the
one-line gate statement in `docs/ROADMAP.md` (the existing headings starting
`**M2-UX3`/`**M2-UX4`/`**M2-UX5`/`**M2-UX6`/`**M5 Web-D` are contract-pinned by
`tests/test_m2_release_status.py` and must contain `merged PR #<n>` without
the phrase `merge pending`). Put the longer narrative in
`docs/archive/ROADMAP_HISTORY.md` instead of expanding `ROADMAP.md`.

## Rules

- Never drop a PR number, SHA, CI run ID, COM1 byte sequence, measurement or
  limitation when shortening: move the full old paragraph to the archive first
  and link it.
- A cancelled or skipped CI job is neither a pass nor a failure — write it as
  written in the evidence.
- One record per fact. Do not duplicate the same CI log in `STATUS.md`,
  `ROADMAP.md` and the feature page; link to the owner.
