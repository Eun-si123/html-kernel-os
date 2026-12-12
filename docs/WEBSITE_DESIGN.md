# HTML Kernel OS website — unified site system (2026-12-12)

## 2026-12-12 — home page: workbench, not a landing page

The 2026-12-09 system was one product, but the home page still read like a generic
generated landing page: `PAGE 01 · 프로젝트 / Overview`, `FIG. 01`, `01 / LANGUAGE`,
`01 / WRITE` … badges that numbered nothing, marketing headings (`마크업에서 머신
코드까지.`, `코드가 가장 정확한 설명이다.`), a four-column stat strip and three
feature cards. It also still described the build as `HTML SOURCE → C / GCC →
ELF / ISO → BOOT` and reported `M2 / Partial`, both of which were out of date:
direct native x86-64 emission (N2–N4) exists beside the generated-C path, and
M4's bounded gate has passed.

The home page is now a **systems workbench sheet**:

- **Bench header** — repository · target · toolchain line, the name, one paragraph
  of scope (including what the project is *not*), the two entry points (Boot Lab,
  M5 Live) and a four-row spec table (target / language / verified / not run).
- **Evidence panel** — the real COM1/debugcon output of `examples/kernel.html`
  from `scripts/test_boot.py`, with the exit status in the note. It is the only
  dark panel on the page.
- **빌드 경로** — a target × emitter × artifact × evidence table covering the
  direct machine-code paths (N4 kernel object, N3 Ring3 HKEX, N2 Linux ELF) and
  the generated C + GCC oracle they are differentially checked against, plus the
  three local commands that produce each artifact.
- **소스와 생성 C** — the same two-tab read-only preview (`#tab-html`, `#tab-c`,
  `#copy-code`) showing `examples/human-agent-hello.html` beside the **real**
  generated `kernel_main` excerpt from `compiler/htmlk.py`.
- **마일스톤** — M0–M6 as a status table with the evidence class for each row,
  followed by the explicit verification limits (QEMU and Chromium boot verified;
  physical PC, UEFI, SMP and writable disks not implemented or verified).
- **문서** — the document index as grouped path lists, now including the
  `NATIVE_BACKEND` / N2 / N3 / N4 pages.

Removed: every `PAGE 0N` / `FIG. 0N` / `0N /` badge, the stat strip, the
three-step feature cards, the closing marketing band, and the specimen figure
that duplicated the source preview. The Boot Lab and M5 Live heroes keep their
one-line route label but no longer carry a page number, since nothing numbers
pages any more.

## Why this revision exists

The 2026-11-23 redesign replaced gradients and floating terminals with an editorial
look, but it did it **page by page**. By December the three public routes had drifted
apart: `live/index.html` carried its own green palette, its own brand mark, its own
two-item English navigation and a footer with no links, while `index.html` and
`play.html` shared tokens but numbered their sections differently and each invented
its own small link lists. The eight boot images were only reachable through a
`<select>`, and documentation links were scattered through prose on every page.

This revision treats the site as **one product**: one design system, one navigation,
one footer, one numbering scheme, and visible lists for things that used to be
implicit (the image catalog, the document index).

## Information architecture

Three numbered routes, one primary navigation, one footer.

| # | Route | Owns |
| --- | --- | --- |
| 01 | `site/index.html` | What the project is, how it works, how far it gets (M0–M6), and the document index |
| 02 | `site/play.html` | Boot Lab: run one of the eight published kernel images and read BIOS/COM1 evidence |
| 03 | `site/live/index.html` | M5 Live: write HTMLK source, boot the Ring 3 ISO, send COM1 commands |

- **Masthead** — identical brand, five identical navigation labels in the same order
  (프로젝트 · 부팅 체험실 · M5 실행실 · 소스 코드 · 로드맵), and the GitHub link. The
  current route carries `aria-current="page"`. Below 860px the navigation becomes a
  second row that scrolls sideways, so **no destination is ever hidden** (the previous
  rule hid every link except the last on narrow screens).
- **Page identity** — the home hero opens on repository/target/evidence facts; the
  Boot Lab and M5 Live heroes open with a single route label. No page numbers.
- **Footer** — one footer with four groups (identity, 사이트, 문서, 저장소) on all three
  pages. Ad-hoc per-page clusters (`.lab-links`, page-local footers) were folded in.
- **Image catalog** — `play.html#catalog` lists all eight published ISOs with the
  milestone, the source file and a download link. The rows drive the existing
  `<select id="kernel-demo">`, so there is still exactly one demo table in `play.js`.
- **Document index** — `index.html#docs` groups the canonical documents into 검증 /
  언어 / 네이티브 백엔드 / 구조·계획 / 웹·실행, replacing documentation links that were
  spread across three pages and two footers.

`tests/test_site.py::test_every_page_shares_one_navigation_and_one_footer` compares
the resolved targets of the masthead and the footer of all three pages, so the pages
cannot drift apart again.

## Site system

One stylesheet, `site/styles.css`, owns every token and every shared component.
`play.css` and `live/live.css` are page layers that may only reference the tokens —
no page stylesheet hard-codes a light or dark surface any more.

- **Surfaces** — warm paper, `--surface` panels, `--sunken` inset strips, and
  `--code-*` surfaces that stay dark in both themes.
- **One accent** (terracotta, `--accent` / `--accent-dark`), used only for labels,
  status and the current navigation item.
- **Type** — system sans for prose, one monospace family for every label, index,
  path, badge and piece of evidence. The decorative serif display face was removed;
  hierarchy now comes from scale, weight and mono/sans contrast.
- **Layout** — a single `--page-width`/`--page-gutter` frame and one `--section-gap`
  rhythm. Section headings share one pattern: hairline, mono index line, title, lede.
- **Components** — `.topbar`/`.nav`, `.section-head` (Boot Lab, M5 Live),
  `.sec-head`/`.matrix`/`.evidence`/`.spec`/`.cmd`/`.docs` (home), `.badge`, `.note`,
  `.lab-status-bar` (shared by Boot Lab and M5 Live), `.footer`.
- **Data tables** — `.matrix` rows become stacked, labelled records below 700px
  (`data-label` + `::before`), so a four-column evidence table stays readable on a
  phone instead of scrolling sideways.
- Plain borders, no radius, no gradients, no remote font, no tracking pixel.

### Light and dark

Both themes are token sets under `@media (prefers-color-scheme: dark)`. Because page
layers no longer hard-code light surfaces, the 2026-11-23 late-loading dark override
in `play.css` is gone: the cascade problem it worked around cannot occur when only
tokens carry colour.

### CSS deployment cache

Every stylesheet URL is pinned with the same release stamp
(`?v=20261212-workbench1`) so a cached pre-redesign file cannot style newly deployed
HTML. Update the stamp in all three pages and in `tests/test_site.py` on the next
release.

## Preserved contracts

- Every JavaScript hook: `app.js` tabs/copy, all `play.js` ids and listeners, and the
  `live/` modules (`live.js`, `editor.mjs`, `grammar.mjs`, `compile.mjs`,
  `journal.mjs`, `compiler-worker.mjs`) keep their ids, `data-command` buttons and
  behaviour.
- All eight boot choices, `video` selected by default, ISO/COM1 replay, fullscreen,
  pace and pause controls.
- `AGENTS.md` honesty rules: no simulated compiler, no JS-computed boot output, no
  replayed log presented as live CPU execution, real-vs-claimed status kept distinct.

## Validation gates

- `python3 -m unittest discover -s tests` — the site tests pass; the remaining
  failures in this sandbox are the pre-existing `gcc`/`node`/`qemu`-dependent tests,
  identical to `main`.
- `python3 -m unittest discover -s scripts -p 'test_*.py'`, `agent_feature_map.py
  validate`, `roadmap.py --check`, `check_docs.py` — pass.
- Desktop (1440px) and mobile (390px), light and dark, rendered in headless Chromium:
  no horizontal overflow, no console errors other than the CI-only ISO/manifest that
  is not built locally.
- Home tabs and copy button, all eight boot values, and the catalog selection behave
  as before.

Do not confuse a visual preview with execution evidence. A browser boot of a
deployed ISO is still the only web evidence of native execution, and physical PC,
memory management and interrupts remain unverified / unimplemented.

## History

- 2026-11-23 — editorial redesign, automatic device light/dark theme, page-pinned CSS
  versions, Boot Lab cascade follow-up.
- 2026-12-09 — one design system and one information architecture across all three
  routes: shared masthead/footer/tokens, page + section numbering, visible image
  catalog, document index, page layers reduced to token-only rules.
- 2026-12-12 — home page rebuilt as a workbench sheet: real build-path table
  (N2–N4 beside the C/GCC oracle), real generated-C excerpt, M0–M6 status table with
  evidence per row, grouped document paths; every decorative page/figure/section
  badge and the stat/feature/closing bands removed; CSS stamp bumped.
