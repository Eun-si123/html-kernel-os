# Boot Lab — live BIOS/COM1 observation and ISO-matched HTML source

## What is real

- **BIOS VGA text:** the pinned v86 build emits `screen-put-char` events containing actual CPU-emulated VGA text cell writes `[row, col, char]`. The web page buffers cells and displays only completed, observed SeaBIOS/boot-medium messages. This is real BIOS VGA text, **not serial COM1 or a fabricated Limine progress report**.
- **VM status:** `emulator-ready` and `emulator-started` are v86 lifecycle events. They indicate initialization/CPU running, not that the kernel reached a particular C function. The timeline shows actual elapsed wall time from the user's Boot click.
- **Live COM1:** `serial0-output-byte` updates the raw, visible console **for every received byte**, including the first. It does **not** buffer the entire expected output and hide it until verification as the old Boot Lab did. Expected-output equality is checked separately when the final exact string is observed; mismatches retain raw output and disable the `기록 재생` button.
- **Actual HTML source:** Pages copies the eight kernel source files used in the same workflow to compile the eight Boot Lab ISOs, plus `examples/user-programs/html-u64-report.html` for the M5 live page (nine HTML files under `public/examples/`). The page fetches the selected demo's source read-only from `examples/` and renders it with `textContent`. A matching literal `<print>text</print>` line is highlighted only after the real COM1 completes that same text line. Numeric expression results, branches and function evaluations are **not instrumented** as exact source instructions. When a source loads, the source note reads `부팅 후 출력과 일치하는 문자열을 강조합니다.`; on the first COM1 byte it changes to `커널에서 첫 바이트를 받았습니다.`, and a COM1 line with no matching `<print>` literal changes it to `계산 결과는 소스의 문자열과 직접 대조할 수 없습니다.`
- **Actual virtual CPU observation mode:** the `부팅 속도` select offers `관찰 모드` (selected by default) and `기본 속도`, and it is locked once boot starts. With `관찰 모드`, the page uses supported v86 `stop()` and `run()` calls, alternating approximately 65 ms CPU execution with 450 ms of paused CPU time. This changes actual guest CPU progress in *wall-clock time* but **does not lower the CPU clock frequency or create a hardware debugger**. Browsers schedule timers imprecisely, so these numbers are nominal. `기본 속도` runs without paced stops.
- **Manual CPU pause/resume:** real v86 stop/run calls through the `일시 정지` / `계속 실행` button. '**기록 재생**' is separate: it plays back already-verified COM1 text at the delay chosen by `재생 속도`, without rebooting or changing CPU state.

## ISO files are not HTML documents

The native `scripts/build_boot.py` process compiles `examples/kernel.html` into generated C, then produces freestanding x86-64 machine code and an ELF kernel. `xorriso` packages `/boot/kernel`, `/boot/limine/limine.conf`, the pinned Limine BIOS/UEFI boot components and `/EFI/BOOT/BOOTX64.EFI` into a hybrid boot image. The **original `.html` file is not included in the ISO**. The website's extra `public/examples/*.html` files are an educational, source-matched read-only view outside the ISO.

## Validate separately

```sh
node --check site/play.js
python3 -m unittest tests.test_site -v
python3 -m unittest discover -s tests -v
```

The Pages workflow builds the eight ISOs, copies the same exact eight source files plus `examples/user-programs/html-u64-report.html` into `public/examples/`, and runs the published-artifact credential scanner before deployment. The CI static tests enforce the source/ISO mapping, actual v86 API paths and controls. These static tests alone **do not prove a browser boot**.

Real browser validation must separately confirm that BIOS `screen-put-char` produces observed SeaBIOS/VGA entries **before COM1**, COM1 bytes become visible immediately rather than after exact match, the source loads and highlights a proven literal print line, actual CPU time slicing proceeds to successful exact output, manual pause/resume works, replay works without replacing live bytes, and mobile layout has no overflow. Chrome/v86 is not proof of UEFI or physical hardware support.

## Verified live deployment (2026-11-23)

PR [#48](https://github.com/Eun-si123/html-kernel-os/pull/48) squash-merged to `main` commit `ce833cc9170e5c2442810da0a651d18ad0aa9e1b`. Native CI [45110667686](https://github.com/Eun-si123/html-kernel-os/actions/runs/45110667686), Gitleaks [45110667703](https://github.com/Eun-si123/html-kernel-os/actions/runs/45110667703), and Pages [45110667679](https://github.com/Eun-si123/html-kernel-os/actions/runs/45110667679) all succeeded.

Live Chromium using published [play.html](https://eun-si123.github.io/html-kernel-os/play.html) independently confirmed real *slow-mode* browser boot (390px viewport): `SeaBIOS` and `Booting from DVD/CD...` at wall-clock 1.99s, first actual COM1 byte at 5.55s and exact `VIDEO PASS` at 5.56s. The real pixel at `(24,84)` was RGBA `(224,240,228,255)`; visible canvas matched its 337px panel. The shipped `examples/framebuffer-kernel.html` rendered 10 HTML source lines and only the observed `<print>VIDEO PASS</print>` was highlighted. Manual v86 CPU pause/resume and verified COM1 replay both worked; no horizontal overflow at 390px and 0 browser-console errors.

A separate *normal-speed* run selected `basic` and independently booted `html-kernel.iso`, received exact `Hello from HTML Kernel!\nNative code, not a browser.\n`, observed genuine SeaBIOS VGA messages **before** COM1, and highlighted the matching literal `<print>Native code, not a browser.</print>`. Browser success proves this UI interaction only in the tested Chromium/v86 environment, not timing accuracy of hardware, other browser engines, EFI/UEFI or real PCs. 
