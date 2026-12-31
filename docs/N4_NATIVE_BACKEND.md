# N4 — a native relocatable kernel object, linked and booted for real

Status: **implemented for the `kernel` (ring 0) target**. `compiler/native_x86.py`
now lowers the N0 typed IR to a complete relocatable ELF64 object (`ET_REL`)
that defines `kernel_main`, and `scripts/build_boot.py --kernel-native` links it
with the unchanged `boot/` runtime into the same Limine ISO the C path builds
and boots it in real BIOS QEMU. No C compiler and no assembler ever see the
HTMLK program: the object is written byte by byte in this repository, and GCC
compiles only the unrelated `boot/` runtime before the system linker joins the
two. N5 (browser-hosted backend) remains open. The generated-C path (GCC/TinyCC)
is unchanged and remains the differential oracle for this target.

Tracking: [Issue #118](https://github.com/Eun-si123/html-kernel-os/issues/118).
Research and the decision record are in
[NATIVE_BACKEND.md](NATIVE_BACKEND.md); the earlier milestones are
[N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md) (Linux ELF) and
[N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md) (Ring3 HKEX).

> N4: relocatable ELF64 object with `R_X86_64_PC32` `.rodata` relocations, the
> `kernel_main(void)` symbol, the C kernel's ring-0 port I/O, both fault paths,
> an attestation record that survives into the ISO, and a real BIOS QEMU boot
> that must match the C kernel's serial trace and exit status byte for byte.

## 1. What was delivered

| Path | Role |
| --- | --- |
| [../compiler/native_x86.py](../compiler/native_x86.py) | `build_kernel_object` / `compile_kernel_source` / `compile_kernel_program`, the `--target kernel` CLI and `--qemu-test-exit`, the ring-0 emission profile, and the ELF64 `ET_REL` packager (`_encode_kernel_object`) |
| [../scripts/build_boot.py](../scripts/build_boot.py) | `--kernel-native`: emit `html_kernel.o` with the native backend instead of `compiler/htmlk.py` + `gcc`, then link and package the ISO exactly as before |
| [../tests/test_native_kernel.py](../tests/test_native_kernel.py) | 31 host tests: container shape, symbol table, relocations, code shape, port I/O, fault markers, determinism, attestation, fail-closed refusals, external `readelf`/`objdump`/`ld` read-back, and the CLI |
| [../scripts/test_native_kernel.py](../scripts/test_native_kernel.py) | The real QEMU proof: 17 kernel examples + a changed source + three fault cases, native vs C, including a check that the booted `kernel.elf` contains the emitted `.text` |

```sh
# Direct machine code -> relocatable kernel object, no C anywhere in the path:
python3 compiler/native_x86.py examples/kernel.html \
        --target kernel --qemu-test-exit --out build/kernel.o
# -> Generated build/kernel.o (kernel x86-64 ELF relocatable object, 1256 bytes,
#    .text 151 bytes, .rodata 191 bytes, 2 PC32 relocations, symbol kernel_main,
#    source sha256 ...)

# Real BIOS QEMU boot of that object, differential against the C kernel:
python3 scripts/test_native_kernel.py
python3 -m unittest tests.test_native_kernel -v
```

Building an ISO by hand:

```sh
python3 scripts/build_boot.py --source examples/kernel.html --out build/native.iso \
  --kernel-native --test-exit
```

## 2. The object contract, and how each part is met

The boot runtime is `boot/kernel_entry.c`: `kmain` installs whatever opt-in
probes the build selected, then calls `extern void kernel_main(void);`. The C
path gets that symbol from `compiler/htmlk.py` + `gcc`. N4 gets it from this
backend, so the contract is "be a normal linkable object that behaves exactly
like the C one".

| Contract | How this backend meets it |
| --- | --- |
| ELF64 `ET_REL`, x86-64, no program headers | written by `_encode_kernel_object`: `e_type=1`, `e_machine=62`, `e_phoff=0`, `e_phnum=0`, `e_shstrndx` → `.shstrtab` |
| `.text` allocatable + executable, 16-byte aligned | `SHT_PROGBITS`, flags `SHF_ALLOC|SHF_EXECINSTR`, `sh_addralign=16`; the linker script places it in the higher-half `text` segment |
| `.rodata` allocatable, never writable or executable | `SHT_PROGBITS`, flags `SHF_ALLOC` only; every `<print>` literal and the fault markers live here, never in `.text` |
| `.rela.text` with `link` → `.symtab`, `info` → `.text` | one `R_X86_64_PC32` per literal reference, addend `-4` (RIP-relative: the next IP is the field end), symbol = that literal's local `STT_OBJECT` |
| `.symtab` with locals first, `sh_info` = first global | `STN_UNDEF`, two `STT_SECTION` symbols and one local `STT_OBJECT` per `.rodata` blob precede the single global `kernel_main` (`STT_FUNC`, value 0, size = `.text` length) |
| `.note.GNU-stack` present and empty | emitted so the link does not ask for an executable stack |
| entry symbol `kernel_main(void)` | global, at `.text` offset 0, prologue `PUSH RBP; MOV RBP,RSP;` then the frame |
| the C kernel's `serial_init()` first | the same seven UART writes (0x3f9←0x00, 0x3fb←0x80, 0x3f8←0x03, 0x3f9←0x00, 0x3fb←0x03, 0x3fa←0xc7, 0x3fc←0x0b) before any source statement |
| `<print>` bytes to debugcon 0xe9 and COM1 0x3f8 | every literal is copied byte by byte through one `out_byte` helper: `OUT 0xe9, AL` then `MOV DX,0x3f8; OUT DX,AL` — the C `outb()` exactly |
| numeric output is decimal + newline | `print_u64` divides by 10 into a stack buffer and emits it; `print_i64` adds `-` then the magnitude; same bytes as the C helpers, including `UINT64_MAX` and `INT64_MIN` |
| zero divisor / array bound faults keep their markers | `HTMLK_DIVIDE_BY_ZERO` (QEMU exit 0x11) and `HTMLK_ARRAY_BOUNDS` (0x12), then `CLI; HLT` — identical to `compiler/htmlk.py`'s kernel helpers; the marker and exit catalogue is `RUNTIME_FAILURES` in [../compiler/diagnostics.py](../compiler/diagnostics.py) (`python3 scripts/htmlk.py explain HTMLK_DIVIDE_BY_ZERO`) |
| a completed program reports success | with `--qemu-test-exit`: `OUT 0xf4, 0x10` then `CLI; HLT` forever (QEMU exit 33); without it, no port write at all and the CPU simply parks |
| no privileged privilege escape | a kernel object is ring 0 by definition; the point is the other direction — `tests/test_native_kernel.py` asserts there is no `syscall` (0F 05) and no `int 0x80` (CD 80) in a kernel `.text` |
| provenance | a `.rodata` attestation line records `backend=htmlk-native-x86-64-n4.0 target=kernel source-sha256=…`, and because it is plain data it survives the link into `kernel.elf` and the ISO |

### Why relocations, unlike N3

HKEX has no linker: one page, position independent, every address resolved at
build time. A kernel object is the opposite situation — the linker script fixes
`.text` at `0xffffffff80000000+` and `.rodata` on its own page, and neither
address is known here. So each literal reference is emitted as `LEA rsi,[rip+0]`
with a `R_X86_64_PC32` entry of addend `-4`, and the link leaves the only trace
of it in the finished image. That relocation mechanism is the milestone's own
subject, so the tests inspect it directly: the relocation offset must sit three
bytes into a `48 8D 35` instruction, the addend must be `-4`, the symbol must be
a local `.rodata` object, and the blob's bytes must equal the source line.

## 3. Evidence obtained, and its class

| Claim | Evidence | Class |
| --- | --- | --- |
| The artifact is a real relocatable ELF64 object, not an executable or a blob | `readelf -h` reports `REL (Relocatable file)` / x86-64 with no program headers; `readelf -S` shows `.text/.rela.text/.rodata/.note.GNU-stack/.symtab/.strtab/.shstrtab`; the test suite re-parses all of it independently | source + host tests + external tool |
| The link actually happens and resolves the relocations | `ld -r` accepts the object together with a stub that calls `kernel_main`; `readelf -s` shows it defined and global | external tool |
| A real CPU boots the kernel this object defines | `scripts/test_native_kernel.py`: 17 `examples/*.html` kernel programs built twice (native object vs generated C), each in a real Limine BIOS ISO, booted in QEMU with the debugcon trace and isa-debug-exit; **identical** text and status (exit 33) every time | real CPU, QEMU, differential |
| The booted kernel runs *these* bytes | the linked `kernel.elf`'s `.text` (extracted with `objcopy`) contains the emitted code, with only the four relocated bytes per literal allowed to differ | real artifact read-back |
| The program drives the output, the build does not | changing `Hello from HTML Kernel!` changes the object bytes and the ISO's serial trace (`Changed source, native object boot!`) on both backends | real CPU, QEMU, source mutation |
| Faults are the language's, not silent values | a runtime zero divisor and a dynamic out-of-range index each produce the C kernel's marker and status (exit 35 / 37) on both backends | real CPU, QEMU, differential |
| Every kernel example's literal text, values, `while`/`if`/functions/arrays match C | the same 17 programs above, byte-identical traces (`m2-exercises-kernel.html` 39 bytes … `signed-bits-kernel.html` 181 bytes) | real CPU, QEMU, differential |
| Determinism and provenance | two builds of one source are byte-identical; `source_sha256` is the exact source digest and is embedded in `.rodata` | host tests |
| Fail-closed boundaries | a Linux/Ring3 program, a `<program>` root, a `<halt code>`, an over-long literal and an unknown IR node are refused with a diagnostic; `--kernel-native --video-console` is refused before a build starts | host tests + build-time denial |

**Not obtained, and not claimed:** UEFI or SMP boot, physical hardware, the
mapped RGB framebuffer channel on the native path (`--kernel-native
--video-console` is refused, not silently degraded), a runtime ratio against
`gcc -O2`, and any security claim about a kernel that is already ring 0. The
kernel's own paging/TSS/x2APIC/fault machinery is untouched by this milestone
and keeps its separate evidence.

## 4. Measured artifacts (local, x86-64 Linux; QEMU BIOS)

| Example | `.text` bytes | `.rodata` bytes | `R_X86_64_PC32` | object bytes |
| --- | --- | --- | --- | --- |
| `kernel.html` | 151 | 191 | 2 | 1256 |
| `human-agent-hello.html` | 275 | 139 | 0 | 1216 |
| `framebuffer-kernel.html` | 325 | 211 | 3 | 1520 |
| `math-kernel.html` | 446 | 181 | 2 | 1544 |
| `scoped-functions-kernel.html` | 572 | 193 | 2 | 1688 |
| `functions-kernel.html` | 665 | 179 | 2 | 1768 |
| `u32-kernel.html` | 747 | 194 | 3 | 1928 |
| `array-kernel.html` | 776 | 191 | 3 | 1944 |
| `while-kernel.html` | 820 | 180 | 2 | 1920 |
| `else-kernel.html` | 883 | 222 | 5 | 2208 |
| `division-kernel.html` | 1128 | 206 | 3 | 2312 |
| `m2-exercises-kernel.html` | 1229 | 193 | 5 | 2528 |
| `signed-bits-kernel.html` | 1308 | 235 | 3 | 2528 |

The kernel image has no page budget to defend (unlike the 4 KiB HKEX page), so
the interesting number is the ratio between the native `.text` and what the
compiler produces: no size claim is made in either direction here. Compile time
is in-process Python and is not reported as a runtime benchmark.

## 5. Command reference

```sh
python3 compiler/native_x86.py examples/kernel.html --target kernel --out build/kernel.o
python3 compiler/native_x86.py examples/kernel.html --target kernel --qemu-test-exit --out build/kernel.o
python3 -m unittest tests.test_native_kernel -v        # 31 host tests
python3 scripts/test_native_kernel.py                  # real QEMU differential (needs QEMU, gcc, xorriso)
python3 scripts/build_boot.py --kernel-native --test-exit --out build/native.iso
readelf -h -S -r -s build/kernel.o                     # what a linker sees
```

## 6. Limits

* Same language surface and the same deliberate scope as N2/N3: no optimizer,
  no register allocation beyond stack slots, no constant folding; frame slots
  are 8 bytes each even for `u32`.
* The framebuffer console is not wired on this path. `--kernel-native` with
  `--video-console`/`--video-test` is refused with a diagnostic rather than
  producing a kernel that silently writes to only one of the C path's channels.
* `serial_init()` is emitted unconditionally, as the C path does, so a boot that
  never reaches `<print>` still reprograms COM1.
* `-DHTMLK_QEMU_TEST_EXIT` is a build switch here too: without
  `--qemu-test-exit` the object parks with interrupts masked, which is the
  production behaviour and cannot be observed by an exit status.
* CI wiring: `tests/test_native_kernel.py` runs in the existing
  `python -m unittest discover -s tests` step. `scripts/test_native_kernel.py` is
  a normal QEMU script like the other `scripts/test_*.py` proofs, but
  `.github/workflows/` is outside this change's scope, so no new workflow step
  invokes it; CI therefore carries the host contracts and the local QEMU
  differential is reproduced by running the script.
* An object is not an ISO: `--kernel-native` still requires the pinned Limine
  download, `xorriso` and a host linker, exactly like the C path.
