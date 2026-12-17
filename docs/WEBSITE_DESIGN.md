# HTMLK website

The public site is static. It uses relative URLs so the same files work at
the Pages project path and at the root of a local server. The build copies
`site/` and adds the ISO images, original examples, grammar, Python compiler
and manifests. See the assembly steps in [pages.yml](../.github/workflows/pages.yml).

## Three routes

- [Overview](../site/index.html) introduces HTML Kernel Language. The cover
  contains selectable text from [the hello starter](../examples/starters/hello.html).
  The QEMU block quotes the [basic kernel](../examples/kernel.html) verified by
  [test_boot.py](../scripts/test_boot.py). This is a recorded result.
  Build targets, the HTMLK/generated C comparison, [N2.14 measurements](PERFORMANCE.md),
  [milestones](ROADMAP.md) and the documentation index follow. Keep the date,
  baseline, byte counts and timing limitations together when updating results.
- [Boot Lab](../site/play.html) boots eight prebuilt images in v86. The catalog
  drives the same selection as the session controls. VGA events and COM1 bytes
  have separate displays. Replay uses captured serial output. VM pacing and
  pause/resume operate on the running emulator.
- [M5 Live](../site/live/index.html) combines the editor, searchable grammar,
  [browser compiler](M2_BROWSER_HKEX.md), machine listing, local ISO import,
  boot journal and COM1 shell. Opening the compiler panel does not load Pyodide.
  Compilation and formatting load the pinned CDN runtime on request.
  The guest action replaces the executable in a memory copy of the ISO.
  The embedded source file still describes the original build.

## Layout and assets

All pages share the masthead, footer, skip link, keyboard focus styles and
[CSS tokens](../site/styles.css). The dark photographic covers and terminals
stay dark. Reading surfaces and tool panels follow the device colour scheme.
At narrow widths the menu expands into two columns and data tables become
labelled rows. [Navigation](../site/navigation.js) handles Escape, keyboard
focus and deep links to collapsible panels. Without scripting, the links
remain visible. Reduced motion disables the entrance animation, transitions
and smooth scrolling.

The architectural scene, ribbon, chip, glass and mesh are generated WebP
assets. The scene has a smaller mobile source. Code, actions and status
remain HTML. Local Latin fonts use Newsreader for display and DM Sans for
prose, with system fonts for Korean and monospace. [Assets](../site/assets/)
include the font and Phosphor icon licenses. There is no remote font request.
Keep stylesheet cache versions aligned across the three pages and
[site tests](../tests/test_site.py).

## Korean copy and tool states

- Use **HTMLK** for the language, **HTML Kernel OS** for the project, and
  **Boot Lab** and **M5 Live** for the tools. Keep `.html` in filenames.
  An HTMLK source file, a generated C file, a Ring 3 HKEX executable and
  a bootable ISO are distinct artifacts. Name the artifact on its action.
- Use 합니다체 for explanations and short actions such as **컴파일** or
  **기록 재생** on controls. Use a short state while work is pending.
  Errors should identify the failed step and give a recovery action.
  Keep command names, compiler codes, English catalog text and guest bytes
  verbatim. Put the Korean guidance alongside them.
- Share control sizing, keyboard focus, status typography and responsive
  breakpoints through the base stylesheet. Keep input feedback near its
  field and put the most useful output first. Reserve dark surfaces for
  code, recorded output and consoles. Leave empty output areas collapsed.
- Distinguish emulator startup, first COM1 byte, complete output match,
  program exit and frame reclamation. Replaying captured events changes
  only the view. The Boot Lab observation mode pauses the virtual CPU.
  For M5 Live, a file hash alone cannot establish a ROMFS match.
- Check support against the [target matrix](TARGET_PARITY.md) and compiler
  tests. Nested calls are supported. Direct and indirect recursion are
  rejected by [the function checker](../compiler/language.py).
  Keep QEMU, v86, physical hardware and benchmark evidence separate.

## Verification

Run the static contracts and Node tests from the repository root.

```sh
python3 -m unittest tests.test_site tests.test_live_pages tests.test_site_live_hkex
node --test scripts/test_*.mjs
```

For a complete local Pages artifact at `build/public`, install Python
Playwright and Chromium, then run the following checks. Use
`--chromium /path/to/chromium` for a system browser. Omit `--compiler` to
skip the external CDN and compiler-to-guest test.

```sh
python3 scripts/verify_pages_delivery.py --artifact-dir build/public
python3 scripts/check_site_browser.py build/public --compiler
```

The browser check serves only the supplied artifact on a temporary loopback
port. It exercises both themes, responsive navigation, code copy, grammar,
request failures, invalid files, eight successive boots with COM1 comparisons,
replay and a Ring 3 guest. The recovery checks intercept failed requests only.
All execution checks use the assembled files. With the compiler enabled, it also
checks formatting, undo, changed guest output and an invalid tag diagnostic.
This covers a local Chromium instance. Record QEMU, deployed-site and physical
machine evidence separately in line with [validation guidance](VALIDATION.md).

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
- 2026-12-16 — architectural covers, shared responsive navigation, native
  compiler entry points, dated performance results and Playwright coverage.
