# Documentation guide

How HTML Kernel OS documents are organized, which file owns a fact, and how to
update or archive them without losing evidence. This guide is adapted from the
same pattern used in `teamforge-unity-collab`, with HTML Kernel OS's evidence
classes and contract tests.

## Short version

1. **Find the one owner** of the fact you are changing in
   [docs/README.md](README.md) (documentation map).
2. **Edit the owner** with the matching template under [templates/](templates/).
3. **Move verbose history to [archive/](archive/README.md)** instead of deleting
   it. PR numbers, SHAs, CI run IDs, captured bytes, measurements and
   limitations are evidence and must stay in the repository.
4. **Run the documentation checks**:

   ```sh
   python3 scripts/check_docs.py
   python3 scripts/roadmap.py --check
   python3 scripts/agent_feature_map.py validate
   python3 .agents/check_standards.py .
   ```

   and the relevant tests when you touched a contract-checked document:

   ```sh
   python3 -m unittest tests.test_m2_release_status tests.test_target_parity \
     tests.test_agent_docs_sync tests.test_htmlk_explain scripts.test_check_docs -v
   ```

## Document types and where they live

The structure follows the Diátaxis distinction between action and knowledge,
trimmed to this repository's real documents:

| Type | Job | Examples in this repository |
| --- | --- | --- |
| Overview / orientation | What is this, how do I try it, where do I go next? | [README.md](../README.md) |
| Tutorial / how-to | Step-by-step commands for a task | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md), per-milestone experiment pages such as [M5_SERIAL_CONSOLE.md](M5_SERIAL_CONSOLE.md) |
| Reference | What the language, target matrix and components actually accept | [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md), [TARGET_PARITY.md](TARGET_PARITY.md), [N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md), [PERFORMANCE.md](PERFORMANCE.md) |
| Explanation | Why the design is this way and what it limits | [ARCHITECTURE.md](ARCHITECTURE.md), [DECISIONS.md](DECISIONS.md), [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md), [PROJECT_RISKS.md](PROJECT_RISKS.md) |
| Current status | What is implemented and what evidence exists now | [STATUS.md](STATUS.md) |
| Planning | What to build next, with pass/fail gates | [ROADMAP.md](ROADMAP.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) |
| Process / governance | How humans and agents change the repository | [AGENTS.md](../AGENTS.md), [AGENT_GOVERNANCE.md](AGENT_GOVERNANCE.md), [VALIDATION.md](VALIDATION.md), this guide |
| Historical evidence | Snapshots of what was recorded at a past revision | [archive/](archive/README.md), dated pages such as [RESEARCH_IMPROVEMENTS_20261213.md](RESEARCH_IMPROVEMENTS_20261213.md) |

## One authoritative owner per fact

| Fact | Owner | Other documents |
| --- | --- | --- |
| Implemented behavior, verified evidence, current limits | [STATUS.md](STATUS.md) | Summarize with a link; never keep a second full status table |
| Future gates, milestone definitions and `NEXT` marker | [ROADMAP.md](ROADMAP.md) | Link to the milestone; STATUS owns observed progress |
| Target × feature support matrix and rejection codes | [TARGET_PARITY.md](TARGET_PARITY.md) | `tests/test_target_parity.py` re-derives the table |
| Language surface, CLI and diagnostics for people/agents | [LANGUAGE_HUMAN_AGENT.md](LANGUAGE_HUMAN_AGENT.md) | `htmlk describe`/`explain` read compiler tables; tests pin anchors |
| Measured performance and benchmarking rules | [PERFORMANCE.md](PERFORMANCE.md) | Features state "no timing claim" when none was measured |
| Decisions and rejected proposals | [DECISIONS.md](DECISIONS.md), [INTERVIEW_DECISIONS.md](INTERVIEW_DECISIONS.md) | Proposals are marked proposed, never as approval |
| Evidence rules (source, object, QEMU, browser, physical) | [VALIDATION.md](VALIDATION.md) | STATUS uses the same evidence classes |
| Documentation map and archive policy | [README.md](README.md), this guide, [archive/README.md](archive/README.md) | — |
| Live work backlog and review discussion | GitHub Issues and PRs | Dated notes link to the issue/PR |

When a fact changes, update the one owner, then fix any contradictory
references that a contract test or the link checker would otherwise catch.

## Volatility and size budgets

Volatile exact values (CI run IDs, PR numbers, SHAs, byte counts, test counts)
do not belong in several current documents at once.

| Document | Role | Keep it scannable by |
| --- | --- | --- |
| `README.md` | Entry point only: what it is, one first command, at-a-glance state, links | Moving feature-by-feature narratives to the owning doc or archive |
| `docs/README.md` | Documentation map by role/topic | Listing each doc once with one-line purpose |
| `docs/STATUS.md` | Short current dashboard, capability matrix, evidence classes, contract-pinned release headings | Linking to `docs/archive/STATUS_HISTORY.md` for the full baseline table and chronological records |
| `docs/ROADMAP.md` | Milestone overview table (`roadmap.py` contract), gates, workstreams, risks | Linking to `docs/archive/ROADMAP_HISTORY.md` for delivered-slice narratives |

New status rows use [templates/STATUS_CHANGE.md](templates/STATUS_CHANGE.md);
new roadmap delivery notes use
[templates/DELIVERY_RECORD.md](templates/DELIVERY_RECORD.md); non-trivial
documentation changes start with
[templates/DOCUMENTATION_PLAN.md](templates/DOCUMENTATION_PLAN.md); substantial
code changes use [templates/CHANGE_PLAN.md](templates/CHANGE_PLAN.md).

## Evidence and wording rules

Adapted from the repository's `owner-content-writing` and `owner-spec-drift`
skills:

- **Separate evidence classes.** Source test, native object compilation, exact
  CI, QEMU boot, browser boot and physical hardware are not interchangeable.
  Name the class you actually ran; write `NOT RUN` for the rest.
- **Implemented is not verified, and verified is not supported.** Use
  `implemented` only after checking source; name the test or CI run before
  writing `tested`/`verified`; do not invent a broader support claim from a
  bounded experiment.
- **Bounded stays bounded.** An opt-in QEMU experiment does not become a
  general-purpose memory manager, scheduler, sandbox or OS.
- **Keep exact identifiers.** Commands, error codes (`HK202_TYPE`),
  attributes, PR numbers, SHAs, CI runs, counts and captured COM1 bytes are
  preserved verbatim.
- **Preserve limitations next to the claim they limit.** Do not drop a
  "NOT TESTED" or "NOT RUN" sentence while shortening prose.
- **No fabricated proof.** Passing Python tests, GCC object compilation, a
  website preview, a CI badge, QEMU boot and physical hardware are distinct.

## Contract checks you must not break

Several documents are read by tests or scripts:

- `scripts/roadmap.py --check` parses the seven-row milestone table in
  `docs/ROADMAP.md`: sequential IDs `M0`–`M6`, four columns per row, one
  `— NEXT` marker (`M5`), valid backward dependencies.
- `tests/test_m2_release_status.py` requires `docs/ROADMAP.md` and
  `docs/STATUS.md` to keep headings starting with `**M2-UX3`, `**M2-UX4`,
  `**M2-UX5`, `**M2-UX6`, `**M5 Web-D` (and `## M2-UX3/4/5/6`, `## M5 Web-D`)
  stating the merged PR and not "pending".
- `scripts/check_docs.py` validates relative links, images and section anchors
  in every Markdown document in the repository (excluding `.agents/`, `build/`
  and `node_modules/`), requires every core document in its `REQUIRED_DOCS`
  list to exist, and checks that the Boot Lab demo count in `README.md` and
  `docs/STATUS.md` matches the `#kernel-demo` options in `site/play.html`
  (currently 8).
- `tests/test_agent_docs_sync.py` and `tests/test_htmlk_explain.py` pin
  headings/anchors and stdlib module names in `docs/LANGUAGE_HUMAN_AGENT.md`.
- `tests/test_target_parity.py` parses `docs/TARGET_PARITY.md`.
- `scripts/agent_feature_map.py validate` requires every path listed in
  `agent-evals/feature-contracts.json` to exist.

Run the checks above before opening a PR that changes documentation. A
Markdown-only PR enters the cheap "Markdown-only documentation validation" CI
lane, which runs these exact checks; touching a script or source file triggers
the full validation suite. A PR that only touches regular files under `site/`
enters the "Static site validation" lane (these checks plus the site and
browser-compiler unit tests and `node --test` site contracts); a change that
mixes `site/` with any other path still runs the full suite.

## Historical handling and archive procedure

1. Before replacing a long document, copy its full current text to
   `docs/archive/<NAME>_HISTORY.md`.
2. Prepend the archived-snapshot banner (see any file in
   [archive/](archive/README.md)) pointing to the current owner document and
   the archive index.
3. Rebase relative links for the `docs/archive/` depth (`../...`,
   `../../...`) and verify them; do not edit wording or evidence.
4. Replace the live document with the concise current version and link to the
   archive for detail.
5. Add the snapshot to the table in [archive/README.md](archive/README.md).

If a historical record was factually wrong when written, do not silently
rewrite it: correct the current document and note the correction, or add a new
dated note. Never rewrite an accepted decision record; add a new decision.

## Templates

- [STATUS_CHANGE.md](templates/STATUS_CHANGE.md) — one-row status dashboard
  entry plus the full capability-update shape.
- [DELIVERY_RECORD.md](templates/DELIVERY_RECORD.md) — short shipped-change
  record for STATUS/ROADMAP sync and the archive ledger.
- [DOCUMENTATION_PLAN.md](templates/DOCUMENTATION_PLAN.md) — plan a non-trivial
  documentation change before editing prose.
- [CHANGE_PLAN.md](templates/CHANGE_PLAN.md) — plan a substantial code or
  system change with evidence classes.
