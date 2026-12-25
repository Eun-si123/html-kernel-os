# Documentation archive

This folder holds **historical snapshots**, not current truth. Use it for
debugging, design archaeology and checking the exact evidence recorded when a
change landed. When an archived record disagrees with current source/tests or a
current canonical document, the current material wins.

| Snapshot | Preserves | Current document |
| --- | --- | --- |
| [STATUS_HISTORY.md](STATUS_HISTORY.md) | The pre-2026-12-25 `docs/STATUS.md`: full baseline capability table and every chronological milestone section with PR numbers, SHAs, CI run IDs, bytes and limitations, plus a 2026-12-25 post-snapshot addendum carrying the PR #328–#330 sections from PR #332 verbatim | [STATUS.md](../STATUS.md) |
| [ROADMAP_HISTORY.md](ROADMAP_HISTORY.md) | The pre-2026-12-25 `docs/ROADMAP.md`: full M2–M5 delivery narratives and dated milestone notes | [ROADMAP.md](../ROADMAP.md) |
| [README_HISTORY.md](README_HISTORY.md) | The pre-2026-12-25 root `README.md`: the complete feature-by-feature walkthrough and experiment instructions | [README.md](../../README.md) |

All three snapshots were taken from `main` at `c416230` (2026-12-24 UTC) during
the documentation-reorganization PR on 2026-12-25. Only relative link paths
were rebased so they resolve from `docs/archive/`; wording and evidence were
not edited.

## Archive rules

- **Never delete evidence.** Move verbose records here instead of rewriting or
  removing PR numbers, commit SHAs, CI run IDs, captured COM1 bytes, measured
  byte/instruction counts or NOT RUN limitations.
- **Snapshot, do not refresh.** An archive file is not updated when a feature
  changes. Corrections belong in the current canonical document; add a new
  dated note if a historical page is factually wrong.
- **Link back.** Every archived file starts with an archived-snapshot banner
  pointing to its current owner document, and the owner links here for detail.
- **Keep relative links valid.** Archive files live one directory deeper, so
  links to `../*.md`, `../../examples/...` must be rebased and checked with
  `python3 scripts/check_docs.py` plus a repository-wide relative-link check.

See [DOCUMENTATION_GUIDE.md](../DOCUMENTATION_GUIDE.md) for the full rules.
