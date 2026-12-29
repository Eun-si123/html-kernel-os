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
- **Try it locally (needs only Python 3):**


```sh
python3 scripts/htmlk_check.py examples/human-agent-hello.html --target linux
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


That program prints `3` three times, then `4294967296`. See the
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
| Direct x86-64 backend N2 (Linux), N3 (Ring 3), N4 (kernel) | ✅ N2 local + CI; N3/N4 local QEMU PASS; optimizations through N2.45 | [N2](docs/N2_NATIVE_BACKEND.md), [N3](docs/N3_NATIVE_BACKEND.md), [N4](docs/N4_NATIVE_BACKEND.md) |
