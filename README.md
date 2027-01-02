# HTML Kernel OS

**Express native kernel behavior with HTML-like syntax.**

[Documentation map](docs/README.md) · [Current status](docs/STATUS.md) · [Roadmap](docs/ROADMAP.md) · [Language guide](docs/LANGUAGE_HUMAN_AGENT.md) · [Code map](CODEMAP.md) · [Agents](AGENTS.md) · [License](#scope-naming-and-license)

HTML Kernel OS (HTMLK) is an experiment to build a small systems programming
language whose source looks like HTML tags, and a compiler that turns it into
real x86-64 code: a Linux userspace ELF, a Ring 3 HKEX user program, or a tiny
bootable OS kernel. It is a research compiler and a verified demo kernel, not
a daily-use operating system.

> **Current status: VERIFIED BOOTABLE DEMO KERNEL (QEMU BIOS + browser), NOT A USABLE OS.**
> Real QEMU source-mutation and negative controls passed locally and in GitHub
> CI; the same boot ISO was independently booted in Chromium with a
> WebAssembly x86-64 emulator. UEFI, mobile browsers and physical PC hardware
> remain unverified. See [docs/STATUS.md](docs/STATUS.md) for the exact
> evidence and boundaries, and [docs/VALIDATION.md](docs/VALIDATION.md) for the
> evidence classes.

## New here? 60-second version

- **What it is:** you write a small program in HTML-like tags, and the real
  compiler turns it into native x86-64 code — as a Linux program, a Ring 3
  user program, or a tiny bootable kernel.
- **What it is not:** an OS you can use day to day. It is a verified demo
  kernel (QEMU + browser), not tested on real PC hardware.
- **Try it, nothing to install:** [open the browser Boot Lab](https://eun-si123.github.io/html-kernel-os/play.html) and click boot.
  Or open the [M5 Live page](https://eun-si123.github.io/html-kernel-os/live/) to edit HTML,
  compile it in the browser and boot the result on a virtual x86-64 CPU.
- **Try it locally (needs only Python 3 — no C compiler or linker):**

Run these two commands from the repository root. The first checks the source
with the real compiler; the second builds it with the direct x86-64 backend
and runs it as a native Linux ELF:

```sh
python3 scripts/htmlk_check.py examples/human-agent-hello.html --target linux
python3 scripts/htmlk.py run examples/human-agent-hello.html --native
```

```html
<kernel arch="x86_64">
  <onboot>
    <let name="count" type="u64" value="3"/>
    <repeat times="3"><print value="count"/></repeat>
    <print value="4294967296"/>
    <halt/>
  </onboot>
</kernel>
```

That program prints `3` three times, then `4294967296` (one value per line,
from the `run --native` command above). See the
[language guide](docs/LANGUAGE_HUMAN_AGENT.md) for the full CLI and syntax.

## At a glance

| Area | Current state | Where |
| --- | --- | --- |
| M0 — HTML-like source → freestanding C → x86-64 object | ✅ Prototype implemented | [STATUS](docs/STATUS.md), [ARCHITECTURE](docs/ARCHITECTURE.md) |
| M1 — real QEMU BIOS boot of the HTML-derived kernel | ✅ Verified locally and in CI (PR #13) | [ROADMAP](docs/ROADMAP.md), [STATUS](docs/STATUS.md) |
| M2 — typed language, functions, arrays, structs, modules, CLI, LSP, browser compiler | ✅ Verified bounded subset (generated C + direct backend where documented) | [LANGUAGE_HUMAN_AGENT](docs/LANGUAGE_HUMAN_AGENT.md), [TARGET_PARITY](docs/TARGET_PARITY.md) |
| M3 — memory map, paging, exceptions, bounded kernel heap | ✅ Bounded opt-in QEMU proofs | [M3 docs](docs/README.md) · [M3_EXCEPTION_IDT](docs/M3_EXCEPTION_IDT.md) |
| M4 — cooperative tasks, x2APIC preemption, CPL3 and fault isolation | ✅ Bounded single-vCPU QEMU proofs | [M4 docs](docs/README.md) · [M4_RING3_PREEMPT](docs/M4_RING3_PREEMPT.md) |
| M5 — ROMFS, COM1 console, Ring 3 `run`, guarded faults/timeouts, HTML user apps, dual-HKEX | 🟡 In progress — bounded runtime hardening, opt-in experiments | [M5 docs](docs/README.md) · [ROADMAP](docs/ROADMAP.md) |
| M6 — real-hardware compatibility | ⏳ NOT RUN | [ROADMAP](docs/ROADMAP.md) |
| Direct x86-64 backend N2 (Linux), N3 (Ring 3), N4 (kernel) | ✅ N2 local + CI; N3/N4 local QEMU PASS; optimizations through N2.83 (N2.66 was a correctness fix; #502 reverted N2.68's ENTER prologue; N2.70–N2.71 trade bytes for measured Linux speed; N2.72 is measured faster and 32 B smaller on `sieve`; N2.73 is measured faster and 20 B smaller on `sieve`; N2.74 is measured 1.14× faster and 6 B larger on `sieve`; N2.75 is measured 1.16× faster and 14 B smaller on `sieve`; N2.76 is measured ~1.09× faster and 14 B smaller on `tiny-cpu`; N2.77 is measured ~1.28× faster and 77 B smaller on `tiny-cpu`; N2.78 is measured ~1.12× faster and 19 B smaller on `tiny-cpu`; N2.79 is measured 1.12× faster and 119 B larger on `sieve`; N2.80 is measured ~1.04× faster and 45 B larger on `wordcount`; N2.81 is measured ~1.4% faster and 27 B smaller on `fizzbuzz`; N2.82 is measured ~4.7× faster on line reading and 267 B larger on the two `read_line` examples; N2.83 is measured ~3% faster and 13 B smaller on `sieve`) | [N2](docs/N2_NATIVE_BACKEND.md), [N3](docs/N3_NATIVE_BACKEND.md), [N4](docs/N4_NATIVE_BACKEND.md) |
| Public browser Boot Lab and M5 Live | ✅ Boot Lab has 8 demo images; M5 Live boots HTML-compiled Ring3 code (one Chromium/Playwright environment) | [M5_WEB_LIVE](docs/M5_WEB_LIVE.md), [BOOT_LAB_LIVE_TRACE](docs/BOOT_LAB_LIVE_TRACE.md) |
| Performance | 🎯 Goal + exploratory measurements only; no CPU-throughput or release claim | [PERFORMANCE](docs/PERFORMANCE.md) |

The public Boot Lab now has 8 demos and defaults to the M3 framebuffer `video`
image; the other seven are the earlier M1/M2 kernels. The exact milestone
gates and the single `— NEXT` marker live in [docs/ROADMAP.md](docs/ROADMAP.md);
observed progress lives only in [docs/STATUS.md](docs/STATUS.md).

## Quick start

### Check, run and build with the HTMLK CLI

```sh
python3 scripts/htmlk.py check examples/human-agent-hello.html --target user --json
python3 scripts/htmlk.py run examples/human-agent-hello.html --native
python3 scripts/htmlk.py build examples/human-agent-hello.html --target linux --out build/my-program
python3 scripts/htmlk.py starters          # six checked starter templates
python3 scripts/htmlk.py new hello --out hello.html
python3 scripts/htmlk.py fmt --check hello.html
python3 scripts/htmlk.py explain --list
```

Run these commands from the repository root. The `Next:` commands that `new`
prints (for example `python3 scripts/htmlk.py check hello.html --target linux`)
also use paths relative to the repository root: from another directory, call
that repository's `scripts/htmlk.py` or change to the repository root first.

`run` launches a generated native Linux binary, never a kernel or an imported
executable. Native QEMU boot needs the separate ISO builder
(`scripts/build_boot.py`). The `--native` path is the direct x86-64 backend
(N2/N3/N4); the generated-C path stays the differential oracle. See the
[language guide](docs/LANGUAGE_HUMAN_AGENT.md) for commands, proof rules and
security/overwrite boundaries, and [TARGET_PARITY.md](docs/TARGET_PARITY.md)
for which features work on Linux, Kernel, Ring3 and Browser.

### Build a bootable kernel image and test it

Requires Python 3.12+ (matching CI and `scripts/htmlk_check.py`), an x86-64 GCC cross/native compiler, `xorriso` and
`qemu-system-x86` for the native boot tests (the Python unit tests need only
Python):

```sh
python3 -m unittest discover -s tests -v
python3 compiler/htmlk.py examples/kernel.html --out build/kernel.c
gcc -std=c11 -ffreestanding -fno-stack-protector -fno-pie \
  -Wall -Wextra -Werror -c build/kernel.c -o build/kernel.o
python3 scripts/build_boot.py --out build/html-kernel.iso
```

QEMU boots the Limine image and captures its debugcon/COM1 output; source
mutation must change the actual guest CPU output. See [Try the working
prototype](docs/archive/README_HISTORY.md) in the archive for the original
step-by-step experiment notes, or the [M5 serial console guide](docs/M5_SERIAL_CONSOLE.md)
for the interactive native console.

## Documentation

Start with the [documentation map](docs/README.md); it groups every document by
role and topic. The short list:

| Need | Document |
| --- | --- |
| What works now, with evidence and limits | [docs/STATUS.md](docs/STATUS.md) |
| What to build next, with pass/fail gates | [docs/ROADMAP.md](docs/ROADMAP.md) |
| How to write and run HTMLK programs (humans and agents) | [docs/LANGUAGE_HUMAN_AGENT.md](docs/LANGUAGE_HUMAN_AGENT.md) |
| Feature × target (Linux / Kernel / Ring3 / Browser) | [docs/TARGET_PARITY.md](docs/TARGET_PARITY.md) |
| Language design and Python-ease comparison | [docs/LANGUAGE_DESIGN.md](docs/LANGUAGE_DESIGN.md) |
| Architecture, decisions and risks | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/DECISIONS.md](docs/DECISIONS.md) · [docs/PROJECT_RISKS.md](docs/PROJECT_RISKS.md) |
| Evidence rules | [docs/VALIDATION.md](docs/VALIDATION.md) |
| Performance goal and measurements | [docs/PERFORMANCE.md](docs/PERFORMANCE.md) |
| Where code lives | [CODEMAP.md](CODEMAP.md) |
| Agent contract and governance | [AGENTS.md](AGENTS.md) · [docs/AGENT_GOVERNANCE.md](docs/AGENT_GOVERNANCE.md) |
| Documentation rules and templates | [docs/DOCUMENTATION_GUIDE.md](docs/DOCUMENTATION_GUIDE.md) · [docs/templates/](docs/templates/STATUS_CHANGE.md) |
| Full historical snapshots | [docs/archive/README.md](docs/archive/README.md) |

The previous README kept a feature-by-feature walkthrough of every merged
PR; it is preserved verbatim, with rebased links, in
[docs/archive/README_HISTORY.md](docs/archive/README_HISTORY.md).

## Browser Boot Lab and GitHub Pages

The project-scoped static site is deployed at
<https://eun-si123.github.io/html-kernel-os/>. The Boot Lab (`play.html`)
boots generated ISOs in the pinned v64 WebAssembly x86-64 emulator in the
visitor's browser; the host only serves static files. GitHub Pages does **not** compile a new native ISO by itself. A separate opt-in WebAssembly Python step
generates real C from HTMLK, but x86-64 linking and ISO building still require
the local native toolchain (compile locally with `scripts/build_boot.py`, then
choose the ISO and its matching HTML on the page).

- [Boot Lab](https://eun-si123.github.io/html-kernel-os/play.html) — eight demo kernels with live BIOS/COM1 observation and source view.
- [M5 Live](https://eun-si123.github.io/html-kernel-os/live/) — edit HTML in the browser, compile it in WebAssembly and boot the Ring3 result on a virtual CPU.
- Local preview (no ISO is checked in; build the demo image you want to boot next to `play.html`):

```sh
mkdir -p build/preview
cp -a site/. build/preview/
python3 scripts/fetch_browser_assets.py --cache-dir site/vendor --dest build/preview/vendor
python3 scripts/build_boot.py --out build/preview/html-kernel.iso
python3 scripts/build_boot.py --source examples/framebuffer-kernel.html --video-console --out build/preview/html-kernel-video.iso
python3 -m http.server 8000 --directory build/preview
```

Pinned emulator assets and the dedicated CPU worker live in `site/vendor/`
with their SHA-256 pins and provenance records. Mobile browsers, Safari,
Firefox and physical hardware are not verified. See
[docs/WEBSITE_DESIGN.md](docs/WEBSITE_DESIGN.md) and
[docs/BOOT_LAB_LIVE_TRACE.md](docs/BOOT_LAB_LIVE_TRACE.md).

## Project layout

| Path | Role |
| --- | --- |
| `compiler/` | Shared HTML-like parser, typed IR, generated-C code generators and the direct x86-64 backend (`native_x86.py`) |
| `boot/` | Freestanding Limine boot runtime, memory, console and guarded user-task code |
| `examples/` | Kernel, Linux, Ring 3 and stdlib programs plus starter templates and user-program examples |
| `scripts/` | Human-runnable check/build/boot/benchmark scripts and proofs |
| `tests/` | Compiler, language, backend, site and policy tests |
| `site/` | Static project website, Boot Lab and M5 Live sources (built and deployed by GitHub Actions) |
| `docs/` | Current documentation ([docs/README.md](docs/README.md)), templates and the historical archive |
| `agent-evals/` | Advisory feature-to-regression mapping and language comparison fixtures |
| `.github/workflows/` | CI validation (`Validate prototype`), Pages build, CodeQL, Gitleaks and standards integrity |

## Scope, naming and license

"HTML kernel" is shorthand for a **new programming language with HTML-like
syntax** compiled to native code. It is not standard HTML, not a browser
engine, and not an existing production OS. A source language written in angle
brackets still needs a compiler and a CPU-executable entry point.

Licensed under the [Apache License, Version 2.0](LICENSE). Anyone may use,
modify, and redistribute the code, including for commercial purposes;
contributors grant an express license to their patents.

## Agents and contributors

AI agents and external contributors: start at [AGENTS.md](AGENTS.md), then
follow [CODEMAP.md](CODEMAP.md) and the [documentation map](docs/README.md).
Read [docs/STATUS.md](docs/STATUS.md) and [docs/VALIDATION.md](docs/VALIDATION.md)
before claiming native boot support; report source tests, object compilation,
CI, QEMU boot, browser boot and physical-hardware status separately. Issues use
the [roadmap task template](.github/ISSUE_TEMPLATE/roadmap-task.md); pull
requests use [.github/pull_request_template.md](.github/pull_request_template.md).
