# Validation and evidence classes

Prefer realistic negative tests and observable results over adding success-looking badges. Exact test outcomes must be tied to a concrete commit.

## Prototype checks (current)

```sh
python3 .agents/check_standards.py .
python3 scripts/check_docs.py
python3 scripts/roadmap.py --check
python3 scripts/agent_feature_map.py validate
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s scripts -p 'test_*.py' -v
python3 compiler/htmlk.py examples/kernel.html --out build/kernel.c
gcc -std=c11 -ffreestanding -fno-stack-protector -fno-pie -Wall -Wextra -Werror -c build/kernel.c -o build/kernel.o
```

CI (`.github/workflows/ci.yml`) classifies each PR into one lane: `docs` (Markdown-only), `site-verification`, `site-static` (`site/`-only), or `full-validation` (all other changes, including QEMU proofs). Passing the `docs` or `site-static` lane never validates compiler or kernel changes. A feature map's `impact` report only suggests regression files; it never runs them.

## Direct native backend (N2–N4), target parity, and M5 proofs

```sh
python3 -m unittest tests.test_target_parity tests.test_agent_docs_sync tests.test_m2_release_status -v
python3 scripts/test_native_linux.py    # N2 direct Linux ELF vs generated-C oracle
python3 scripts/test_native_ring3.py    # N3 direct Ring 3 HKEX in BIOS QEMU vs C/HKEX oracle
python3 scripts/test_native_kernel.py   # N4 direct kernel object linked & booted in BIOS QEMU
python3 scripts/test_native_fuzz.py     # differential fuzzing across generated C and N2; a mismatch is shrunk first
```

A `test_native_fuzz.py` mismatch is shrunk before it is printed: one element is
removed at a time (a top-level struct or function, or a statement inside
`<main>`, a function body or a nested block) while the direct and C builds
still disagree, for at most `--shrink-budget` predicate calls (default 200,
`0` disables). The shrunk program and its size change are printed with the two
outputs.

The CI `full-validation` lane runs the same fuzzer as its own step,
`python scripts/test_native_fuzz.py --cases 200 --seed 20261214`
(`timeout-minutes: 15`), right after the direct-vs-GCC comparison; the
default 1,200-case run stays a local check before an N2 slice merges.

The generator's scenes include control flow (`scene_control`): flat
`<elseif>` chains and `<break>`/`<continue>` inside nested bounded
`<repeat>`/`<while>` loops, so the differential run also compares loop control
and branch chains; `coverage()` counts the generated chains, links, breaks and
continues beside the typed-feature counters.

The 2027-01-02 round-5 extension (#556, commit `92c9a34`) adds early
`<return>` inside loops and `<elseif>` arms, `<switch>` inside loops with
`<break>`/`<continue>` in `<case>` arms, side-effecting array helpers under
short-circuit `and`/`or` guards, and typed narrowing across loop-carried
`continue`/`break` merges; `coverage()` adds nine counters (`loop_returns`,
`elseif_return_arms`, `switch_in_loops`, `case_break_arms`, `case_continue_arms`,
`guard_call_tests`, `guard_short_circuit_tests`, `guard_struct_temps`,
`narrowing_control_merges`). Six new seeds `20270301`–`20270306` × 1,000
programs passed (6,000/6,000, 0 refused, 0 mismatch/crash/hang, 1,285 agreed
runtime faults) and every new counter was non-zero.

For M5 interactive shell, ROMFS, dual-HKEX, HTML user programs, and Ring 3 fault/timeout proofs, run the per-slice `scripts/test_m5_*.py` harnesses indexed in [docs/README.md](README.md) and [CODEMAP.md](../CODEMAP.md).

**M5 N-1 (#530, commit `a851782`) — CPL3 `#SS(0)` (vector 12) containment:** on real x86-64 hardware and KVM a CPL3 non-canonical `RSP`/`RBP` implied stack reference raises `#SS(0)` (vector 12; Intel SDM Vol. 1 §3.3.7.1), not the `#GP(0)` that QEMU TCG raises (QEMU issues #928/#4205). Both the single recovery shell and the dual-HKEX runtime now admit only a CPL3 `#SS` frame with **error word 0** and the exact `TSS.RSP0-48` error word / `TSS.RSP0-40` five-word frame layout and owner proofs; any nonzero `#SS` error word (including the `#GP` selector/IDT words) and any CPL0 origin still fail-stop `panic(12, ...)`. The vector-12 error-code matrix is verified by host policy tests under GCC UBSan — `python3 -m unittest tests.test_user_fault_policy tests.test_m5_dual_fault_policy -v` (`tests/native/test_user_fault_policy.c` and `tests/native/test_m5_dual_policy.c`: error 0 admitted; every other low word, all 256 `#GP` IDT words and high-bit words rejected; CPL0/forged frames rejected; exhaustive 16-bit matrices for both `#SS` owner gates). QEMU TCG cannot raise `#SS(0)` here, so the QEMU probes are regression-only and still exercise the `#GP(0)` path; KVM/physical-hardware `#SS(0)` reproduction is **NOT RUN** (no `/dev/kvm`). See [M5_DUAL_HKEX.md](M5_DUAL_HKEX.md) and [M5_USER_POISONED_SP.md](M5_USER_POISONED_SP.md).

**M5 N-2 (#533, commit `7a17e68`) — single-shell `EFER.SCE` guard without CPU NX:** the single recovery shell's `boot/user_probe.c` `user_enable_nx()` used to return early when CPUID lacked the extended leaf or the NX bit, skipping the `EFER.SCE` clear/read-back; it now always reads `EFER` via `rdmsr`, clears `EFER.SCE` (bit 0) unconditionally, sets `EFER.NXE` (bit 11) only when CPUID `0x80000001:EDX[20]` advertises NX (`guarded = (lo & ~1U) | (have_nx ? (1U << 11) : 0U)`), writes only when the value differs, reads the full 64-bit value back and fails closed with `M5_C_EFER_NOT_ACTIVE` on mismatch; it returns `have_nx`, so an NX-less CPU keeps its executable private-stack behaviour, and `user_restore_nx()` still restores the exact previous `EFER`. `scripts/test_m5_user_nx_stack.py` builds its own minimal ROMFS root (`examples/romfs` + `fault-syscall.hke`, because the shared root is at the 16-file cap) and boots it on `qemu64,-nx`: `run /fault-syscall.hke` → `M5_E_USER_UD` → `M5_E_FAULT_FRAMES_RECLAIMED` → `M5_ERR_USER_FAULT`, then healthy `run /apps/hello.hke` → `M5_C_USER_VALUE=2026` with no `M3_EXCEPTION` and a clean `exit` (PASS in the PR's local QEMU 10.0.13 TCG run; **not re-run** in the docs-sync pass, which has no QEMU in this environment). Limine (protocol rev 6) hands off with `EFER.SCE = 0`, so the boot exercises the NX-less entry branch and proves a CPL3 SYSCALL is contained (`#UD`, shell survives) but cannot distinguish the SCE clear write from its absence; a handoff with `SCE=1`, KVM and physical hardware are **NOT RUN**. See [M5_USER_FAULT_RECOVERY.md](M5_USER_FAULT_RECOVERY.md).

## Native boot evidence (new M1 pipeline)

```sh
python3 scripts/test_boot.py       # really boots original + changed HTML ISOs in headless QEMU
python3 scripts/build_boot.py --out build/html-kernel.iso  # normal, non-test image
```

Requires QEMU x86-64, GCC, make, xorriso, Python 3.12+; pinned Limine dependencies are SHA-256 checked. A QEMU test image exits with status 33 after verified serial/debugcon output; a normal boot image halts. Browser emulation and physical-machine tests are separate evidence classes. See [STATUS.md](STATUS.md) for observed current results and the exact CI run.

## M4-C1 Ring3 and syscall evidence (2026-11-23 local)

`python3 scripts/test_m4_user.py` builds an independent opt-in ISO using `--exception-idt --tss-ist --user-probe`; a real BIOS QEMU CPU must execute code and stack stores at CPL3, enter CPL0 through INT0x80/TSS.RSP0, return to CPL3, then exit back to the original kernel CR3 and run changed-source HTML output. The test asserts two clean normal boots and source-mutation image provenance. Negative isolates are CPU-observed: unknown syscall exits 53; attempted CPL3 OUTB emits #GP (vector13, exit45); supervisor kernel read #PF has error 0x5, CR2 0xFFFFFFFF80001000; user RO-code write #PF has error 0x7, CR2 0x0000400000000000. Both #PF events must use the M3 IST2 emergency stack. Invalid builder combinations are rejected. `tests/test_user_pages.py` runs the pure page permission helper and invalid-frame cases under GCC -O0/-O3 UBSan. These observations **do not prove safe user fault cleanup, concurrent isolated tasks, UEFI or hardware**, and no combination with M4-B2 preemption is asserted. See [M4_RING3_C1.md](M4_RING3_C1.md).

## M4-C2 bounded Ring3 task fault survival (2026-11-23 local)

Run python3 scripts/test_m4_isolation.py. Real BIOS QEMU must show two private task CR3s and original CPU exception delivery: offender A user-to-kernel memory read causes #PF error 5 with IST2, but kernel restores trusted CR3, reclaims only A frames, executes B user syscall and exit and reclaims B frames without leak, followed by exact original/modified HTML output (QEMU success 33). Alternate genuine A exceptions #GP error 0 and RO-code #PF error 7 must also preserve B. Forged CPL0 context is rejected with non-success 55; B unexpected #GP must fail-stop with non-success 45 and no success HTML output; invalid builder flag combinations fail. Host-native tests/test_isolation_policy.py must pass GCC -O0/-O3 UBSan fault-validation boundaries. This does not validate concurrent CPL3 preemption, SMP, arbitrary user loader, UEFI or physical PC. [M4-C2 details](M4_FAULT_ISOLATION.md).

## Observed QEMU and browser boot results (2026-11-22)

- Real x86-64 BIOS QEMU, source alteration and negative controls **PASS**, PR #13 CI run `45027891902`, main run `45029073618`.
- Public GitHub Pages run `45029073658` **SUCCESS**. Connected Chromium/Playwright navigated to the published `/play.html`, clicked **브라우저에서 부팅하기**, then read exact COM1 text `Hello from HTML Kernel!\nNative code, not a browser.\n` and 0 console errors. This is one browser/runtime observation; other browsers/mobile devices and physical machines remain unverified.

## M2 numeric source code acceptance (partial language implementation)

Use scripts/test_language_boot.py with QEMU to verify the committed arithmetic example and a changed expression in a *second* independently built boot image. Assert exact decimal output, the conditional changing from true to false, and invalid-source rejection. See [M2_LANGUAGE_CONTRACT.md](M2_LANGUAGE_CONTRACT.md) for currently implemented syntax and unsigned 64-bit semantics.

## M2 user-defined functions — observed local proof

Run `python3 scripts/test_functions.py` to compile one HTML source into both a Linux executable and a real Limine/QEMU kernel. It checks original and modified function return expressions, exact output, conditional changes and rejects incorrect expected output and recursive calls. Run `python3 -m unittest discover -s tests -q` for malformed typed signatures, call arity, undefined functions, recursion, depth and work budgets. General function bodies and other data types remain unsupported.

## M2 browser function demo (observed on public Pages, 2026-11-22)

GitHub PR #20: [CI run 45035455198](https://github.com/Eun-si123/html-kernel-os/actions/runs/45035455198) PASS; main [CI run 45035522696](https://github.com/Eun-si123/html-kernel-os/actions/runs/45035522696) PASS. Public [Pages run 45035522693](https://github.com/Eun-si123/html-kernel-os/actions/runs/45035522693) completed build/deploy successfully. In connected Chromium/Playwright, navigated to `https://eun-si123.github.io/html-kernel-os/play.html?demo=functions-40756f`, selected `functions`, clicked `브라우저에서 부팅하기`, and observed status `선택한 HTML 커널의 실제 시리얼 출력 검증 성공!` and actual COM1 output `Functions in HTML Kernel!\n13\n17\nfunction PASS\n10\n12\n` with browser console 0 errors. One runtime proof is not proof of mobile browser, UEFI or physical machine support.

## M2 scoped function bodies (new local proof)

`python3 scripts/test_scoped_functions.py` builds and runs both an unprivileged Linux executable and a real Limine/QEMU kernel using `examples/scoped-functions-kernel.html`. It checks exact expected output (`25`, `10`, `scoped function PASS`), mutates the function condition and confirms new output (`22`, `10`), then rejects wrong-output, missing-return and out-of-scope-source negative cases. `tests/test_scoped_functions.py` checks shadowing, nearest-variable writes, lexical escapes, typed return values and runaway-work budgets. Current result: **local + CI + Chromium browser PASS**. PR #23 run `45037302129` and merged main run `45037413551` succeeded; Pages run `45037413559` built+deployed four ISOs successfully. Connected Playwright navigated to `https://eun-si123.github.io/html-kernel-os/play.html?verify=scoped-5bf56c`, selected `scoped`, clicked Boot, and captured exactly `Scoped functions in HTML Kernel!\n25\n10\nscoped function PASS\n` from COM1; console error count 0. This does not establish Android/browser-engine/physical-hardware compatibility.

## M2 if/else control-flow verification (new local proof)

Run `python3 scripts/test_else.py`: it compiles one HTML fixture into a real Limine x86-64 kernel image and a normal Linux binary, executes both, checks exactly the same serial/stdout bytes (baseline includes else branch, true/false function branches, nested if/else and bounded repetition), then mutates the else-side value (`8` to `9`) and confirms changed native output plus ISO provenance. Wrong-output expectations and orphan/duplicate else and leaked variable references are rejected in both targets. `tests/test_else.py` covers parser nesting, lexical scopes, output/work budgets, early returns and compiler CLI file+line diagnostics. Current result: **local + GitHub CI + public Chromium boot PASS**. PR #25 CI `45039571823`, merged main CI `45039645315`, and Pages build/deploy `45039645280` all succeeded. Connected Chromium/Playwright navigated to `https://eun-si123.github.io/html-kernel-os/play.html?verify=else-46e8d5`, selected `branches`, clicked Boot and read the actual COM1 bytes `HTML if/else native!\nelse branch PASS\n8\n17\n222\nnested PASS\nnested PASS\n`; the UI displayed `선택한 HTML 커널의 실제 시리얼 출력 검증 성공!` and the browser console showed 0 errors. Other browsers, Android, UEFI, real hardware, OS memory and drivers are unverified.

## M2 unsigned u32 / u64 typed execution proof (new local)

`python3 scripts/test_u32.py` compiles the same source [examples/u32-kernel.html](../examples/u32-kernel.html) to a **native Linux process** and a **real Limine/QEMU BIOS boot ISO**. Exact output tests u32 `4294967295 + 1` wrapping to `0`, explicit `u64(...)` widening yielding `4294967296`, typed function parameters and returns, and the `typed PASS` branch. A changed u32 input yields different expected numeric results and `typed FAIL`, with a wrong-output negative control. Both targets reject u32 literal overflow, mixed-width arithmetic and implicit conversions with filename/line diagnostics. `tests/test_u32.py` also checks unsupported i16 types remain forbidden, u32 operator codegen, scope shadows and legacy u64 compatibility. **Status: LOCAL + GitHub CI + Chromium browser PASS.** Exact-head PR #27 test runs `45041369875` and `45041410553`, merged main CI `45041538665`, and Pages build/deploy `45041538640` succeeded. Connected Chromium/Playwright visited `https://eun-si123.github.io/html-kernel-os/play.html?verify=u32-d2ced5`, selected `u32`, clicked `브라우저에서 부팅하기` and observed actual COM1 text `Native u32 types in HTML Kernel!\n4294967295\n0\n1\n4294967295\n4294967296\ntyped PASS\n` with success status and 0 console errors. Real hardware, UEFI, Android/mobile and other browser engines remain unverified.

## M2 signed integers, bitwise operations, bounded loop exits (local + CI + browser verified)

- Source: [examples/signed-bits-kernel.html](../examples/signed-bits-kernel.html). `python3 scripts/test_signed_bits.py` compiles the **same HTML** into a freestanding x86-64 Limine/QEMU BIOS kernel and a normal Linux executable. Original exact decimal outputs include `-2147483648`, signed i32 wrap to `2147483647`, `-9223372036854775808`, signed i64 wrap to `9223372036854775807`, bitwise value `43`, zero result for a 32-bit overshift and the nearest-loop `break/continue` outputs `1\n3`. Both targets **LOCAL PASS**; QEMU's test exit is 33, while Linux exits 0.
- HTML source mutation changes the minimum i32 literal and the success predicate, generating a **different real ISO** and exact changed Linux/QEMU output (`-2147483647`, `-2147483648`, `typed signed and loop FAIL`). A wrong-output negative control rejects the altered ISO. Invalid signed literal ranges, mixed-width arithmetic, bitwise-on-signed, orphan break and implicit signed/unsigned mixtures fail compilation on **both** targets with filename and line.
- `scripts/test_signed_bits.py` additionally compiles the source at GCC `-O0` and `-O3` with `-Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all` and compares exact stdout and exit code. Both optimizations **LOCAL PASS** with no sanitizer reports.
- Independent `python3 scripts/test_integer_oracle.py` derives **464 deterministic signed/unsigned arithmetic and bitwise expected outputs** from Python's integer arithmetic, then runs the generated Linux C under GCC `-O0` and `-O3` with UBSan. **464/464 match in both builds** locally. This is an arithmetic correctness test, **not a CPU performance benchmark**.
- `tests/test_signed.py`, `tests/test_bitwise.py`, `tests/test_loop_control.py` cover signed extremes, modulo overflows, all four explicit conversions, strict mixed-width rejection, unsigned logical shift bounds, nested loop exits, unreachable statements and escaping lexical scopes. Source parsing/unit tests are separate from native execution.
- **GitHub and public browser PASS:** source implementation PR #29 CI runs `45043311224`, `45043344382` **SUCCESS**; merged main CI `45043441128` **SUCCESS**; GitHub Pages build+deploy `45043441311` **SUCCESS**. The public seventh ISO `https://eun-si123.github.io/html-kernel-os/html-kernel-signed.iso` returned HTTP 200 (4,364,288 bytes). Connected Chromium/Playwright opened `https://eun-si123.github.io/html-kernel-os/play.html?verification=signed-4a60738`, selected `signed` and clicked the boot button. The status was `선택한 HTML 커널의 실제 시리얼 출력 검증 성공!` with actual COM1 output `Typed signed integers and bitwise kernel!\n-2147483648\n2147483647\n1\n2\n-9223372036854775808\n9223372036854775807\n-1\n18446744073709551615\n43\n0\n4294967295\n1\n3\ntyped signed and loop PASS\n`; browser console 0 errors. **NOT VERIFIED:** mobile/other browser engines, UEFI or physical hardware. None of this implements memory allocation, interrupts, disk I/O, drivers or a general-purpose OS.

## P2 Linux userspace target — independent proof

The same compiler front-end accepts the original kernel source and M2 arithmetic source with a Linux output backend. Run the following as an unprivileged x86-64 Linux user:

~~~sh
python3 scripts/test_linux.py
~~~

The test compiles generated C with GCC and executes native Linux binaries. It checks exact stdout and clean exit, reruns a mutated HTML expression with changed branch output, and rejects an unsafe expression. It also checks that Linux output contains **no privileged port or CPU-halt assembly**. This is separate from the QEMU kernel test and does not constitute Linux distribution support.

## What counts as proof

| Claim | Required independently inspectable evidence |
| --- | --- |
| Grammar/parser correctness | Positive and malformed-input tests for exact compiler revision |
| Native compilation | Exact command, compiler, architecture and artifact type |
| Site rendering | Static checks and representative desktop/mobile browser inspection; not simulated kernel proof |
| QEMU boot | Bootable image, pinned bootloader version, exact QEMU invocation, captured console/debugcon bytes and automated pass/fail |
| Real hardware boot | Hardware/firmware details, reproducible local steps, on-device observations, recovery strategy |
| Driver/memory/scheduling support | Implementation, negative-path and regression tests, observed effect under appropriate execution environment |

## Milestone acceptance and language usability

The [ROADMAP.md](ROADMAP.md) IDs M0–M6 define feature gates; actual status lives in [STATUS.md](STATUS.md). [PROJECT_RISKS.md](PROJECT_RISKS.md) distinguishes observed limits from hypotheses. The [LANGUAGE_DESIGN.md](LANGUAGE_DESIGN.md) Python-comparison protocol is **NOT RUN** until a sufficiently complete, runnable language core exists.

## Native performance evidence

Follow [PERFORMANCE.md](PERFORMANCE.md): compare equivalent checked-output native programs against C++ and Rust on the same CPU and compiler optimization level, recording toolchain versions, code size and repeated timing distributions. A `-O2` compiler object passing is **not** speed evidence. QEMU output proves boot functionality only, not native-machine speed. Current performance evidence: **exploratory build/launch, fixed-kernel, and 14-program measurements exist in [PERFORMANCE.md](PERFORMANCE.md) (through N2.79: the #502 ENTER revert, #510's hot-path trims, #513's register-resident `<read mode="word">` table scanner and #516's one-index memory-operand read-modify-write for static `.bss` word arrays — `sieve` 373.387 → 302.179 ms and −32 B `.text` — each with a single-VM, non-certified timing signal and a recorded size cost or saving; the whole-process Linux harness also carries the #503 `sieve` fixture; of the two following merges, #518 is a Linux codegen correctness fix only — a slot-homed in-place scalar update now excludes the destination's own slot, with the Linux corpus (`.text` 35,765 B / `.data` 9,432 B) and Ring3/kernel 164/164 example hashes unchanged and **no timing claim**, covered by `tests/test_native_slot_alias.py` (C ↔ `--native` parity against the generated-C oracle; 4 structural tests OK locally without gcc) — and #519 is a diagnostics crash hotfix for the #515 `has no field` regex over-match, covered by the new `StructFieldMessageNotATypo` cases in `tests/test_repair_hint_gaps.py`, with no runtime or performance claim; of the next two merges, #521 is a Linux-only correctness fix — the `_proven_array_bounds` pass now keeps a nested array-load index's own bounds check (`a[b[i]]`, `<store index="b[i]">` and the composite `MOD`/`AND`/`SHR`/overshift index forms keep their guard and fault with exit 66 `HTMLK_ARRAY_BOUNDS` where `--native` on `5a8b7fb` silently exited 0), with Ring3/kernel 164/164 example hashes unchanged and **no timing or size claim**, covered by `tests/test_native_nested_index_bounds.py` (16 tests, all OK locally on `2df173e` without gcc; the gcc C-oracle comparison runs in CI) — and #522 is a pure structural split of `compiler/diagnostics.py` into `diagnostics.py` (62,079 B) plus new `compiler/hint_rules.py` (70,765 B), re-exporting every moved name, publishing 10 compiler modules in the browser bundle and leaving `describe()` compact JSON byte-identical at 30,612 B, with no runtime, codegen or performance claim — and #523 is N2.73, a Linux-only measured speedup that also shrinks `sieve`: for a bounded 64-bit `u64` shift whose count is `x % 64` or `x & 63` (count proven below 64, unsigned count, non-forwarded leaf), the redundant `AND RCX, 0x3F` is dropped so `SHL/SHR RAX, CL` reads `x`'s low six bits directly, with `sieve` 292.280 → 285.560 ms (ratio 0.9770, paired 0.9829; single-VM signal, no GCC ratio), `.text` 1,271 → 1,251 B (−20), 14 algorithm programs `.text` 9,400 → 9,392 B and the 64-program Linux corpus 35,765 → 35,757 B, Ring3/kernel 164/164 example hashes unchanged, covered by `tests/test_native_shift_mask_n273.py` (16 tests OK on `0511564`, full `test_native*.py` 970 tests OK with 7 skipped) — and #527 is a pure structural split of `compiler/language.py` into `language.py` (64,364 B) plus new `compiler/parser_core.py` (73,270 B), re-exporting all 95 moved names and publishing 11 compiler modules in the browser bundle (manifest lists `parser_core.py` at 73,270 B immediately before `language.py`) with `describe()` compact JSON byte-identical at 30,612 B (SHA-256 `79a473f5…8595b9`), no runtime, codegen or performance claim) — and #528 is N2.74, a Linux-only measured speedup that costs 6 B of `.text` on `sieve`: the sieve counting loop's bit-tested counter/accumulator `<if>` (`count = count + 1`, `sum = sum + k`) is lowered branchless (`AND RAX, 1` / `DEC RAX` or `NEG RAX` / `SUB A, RAX` / `AND RAX, V` / `ADD B, RAX`) for a single-bit test on two distinct 64-bit register-homed bindings with a fault-free leaf delta, evaluating the tested value once first (faults preserved, exit 66 `HTMLK_ARRAY_BOUNDS`), with `sieve` 294.342 → 257.704 ms (ratio 0.8755, paired 0.8796, −36.6 ms / −12.4 %; second session ratio 0.8748; base-vs-base self control 1.0043; single-VM signal, no GCC ratio), `sieve` `.text` 1,251 → 1,257 B (+6) while the 4 controls, 14 algorithm programs (9,392 B), 64-program Linux corpus (35,757 B) and 14 compute kernels (1,183 B) are unchanged and Ring3/kernel 164/164 example hashes stay identical to `0511564`, covered by `tests/test_native_bit_count_n274.py` (16 tests OK on `94d840e`, full `test_native*.py` 986 tests OK with 7 skipped); #532 is a Linux-only correctness fix with no size or timing claim: dead-store elimination's select-shaped `<if>` branch now includes `reads(node.test)` so the condition reads the updated binding (`a = a + 1; if a == 2 then a = 10 else a = 20` printed native `20` vs C `10` on input `1`; regression from `6f531d2`, N2.53 / PR #422), covered by `tests/test_native_dead_store_if_test.py` (11 tests; 46 subtest assertions fail on unpatched `94d840e`), fuzz seeds `20270104`–`20270106` 3,200/3,200 PASS, `test_native*.py` 997 tests OK (skipped=7), PR #532 CI Full validation PASS (10m47s); #533 is M5 N-2, the single-shell Ring3 entry now clearing and reading back `EFER.SCE` on every CPU including NX-less ones (fail-closed `M5_C_EFER_NOT_ACTIVE`), verified by a `qemu64,-nx` `fault-syscall.hke` boot that proves SYSCALL containment (`#UD`, shell survives) while Limine's `SCE=0` handoff cannot distinguish the clear write itself; #535 is an IR correctness fix that records struct-valued and hoisted calls in `self._calls` (kernel/user recursion rejection, call depth and the untimed 20,000-step budget now agree with generated C and native) and parses `<store index>` directly (`compiler/ir.py` 107,927 → 108,448 B; `tests/test_ir_struct_call_tracking.py` 12 tests); #538 is an IR correctness fix preserving struct-temporary evaluation order, `and`/`or` short-circuiting and per-iteration `<while>` guard re-evaluation, with collision-free hidden names and a struct-array equality index evaluated once (`compiler/ir.py` 108,448 → 122,284 B with 8,788 B headroom; `tests/test_ir_struct_temp_correctness.py` 32 tests); #537 is N2.75, a Linux-only measured speedup that also shrinks `sieve`: static `.bss` word-array elements are addressed absolutely as `[index*8 + abs32]` (fixed-base non-PIE Linux only, resolved address < 2**31; Ring3/kernel raise `NativeBackendError`) with a one-uop shift-base `MOV r32, imm32`, `sieve` 268.142 → 230.744 ms (ratio 0.8605, paired 0.8572, −37.4 ms / −13.9 %; second session ratio 0.8529; base-vs-base self control 1.0026; single-VM signal, no GCC ratio), `sieve` `.text` 1,257 → 1,243 B (−14), 14 algorithm programs 9,392 → 9,394 B, 64-program Linux corpus 35,757 → 35,747 B and 14 compute kernels 4,814 B, Ring3/kernel 164/164 hashes identical, covered by `tests/test_native_bss_abs_index_n275.py` (15 tests) and `tests/test_native_rw_index_n272.py` (12 tests), `test_native*.py` 1,012 tests OK (skipped=7), fuzz seeds `20270107`–`20270109` 3,000/3,000 PASS; #539 is a pure structural split of `compiler/ir.py` (122,284 B) into `compiler/ir.py` (62,592 B) plus new `compiler/ir_expr.py` (64,341 B), re-exporting all 67 moved top-level names and publishing `ir_expr.py` immediately before `ir.py` in both browser manifests (11 modules + 7 supplemental files), with lowered-IR `repr` hashes identical (328/328) and no runtime, codegen or performance claim; the N2.70–N2.75 cumulative measurement (`a041e14` → `073c723`) in [PERFORMANCE.md](PERFORMANCE.md) is a single-VM descriptive signal only (child-CPU ratios fizzbuzz 0.8799, bytes-upper-loop 0.9827, wordcount 0.4164, sieve 0.7443, identical-binary compute control 1.0019, A/A 1.0000; no GCC reference, absolute values not comparable across hosts); #553 is N2.76, a Linux-only measured speedup that also shrinks `tiny-cpu` and the Linux corpus: `_nested_let_homes(..., counter_homes=...)` records each loop counter's busy interval `[positions[loop], subtree_end[loop]]` and lets a nested `<let>` whose interval is disjoint from every counter loop reuse a counter register (a counter whose loop node cannot be located stays busy over the whole body; Ring3/kernel never call the pass), putting `tiny-cpu`'s per-step `word` scalar in RBX, `tiny-cpu` 56.175 → 51.702 ms (ratio 0.9204, paired 0.9197, −4.47 ms / −8.0 %; second session ratio 0.9124; base-vs-base self control 1.0148; single-VM signal, no GCC ratio), `tiny-cpu` `.text` 1,607 → 1,593 B (−14), 14 algorithm programs 9,394 → 9,356 B, 64-program Linux corpus 35,747 → 35,709 B and 14 compute kernels 4,814 B, Ring3/kernel 164/164 hashes identical, peak RSS and compile time unchanged (#544 harness), covered by `tests/test_native_counter_register_reuse_n276.py` (11 tests), `test_native*.py` 1,034 passed (skipped=7; unittest 1,041 OK), `scripts/test_native_linux.py` 48 PASS lines, fuzz seeds `20270110`–`20270112` 3,000/3,000 PASS; #560 is N2.77, a Linux-only measured speedup that also shrinks `tiny-cpu` and the Linux corpus: inside `_proven_array_bounds`, `_test_truth(test, facts)` decides an unsigned comparison test only when both operands have total, fault-free intervals (plus `not` and source-order short-circuit `and`/`or`; signed tests, unproven array loads and calls stay open, and an unknown operand before a constant-deciding operand keeps the whole test open so runtime faults are preserved), so a test settled false keeps only its fallthrough and negated facts (`alt_start = merge(current, _negated_test_facts(test))`) and a test settled true flattens its body with the test's range facts; in `tiny-cpu` the literal `code` hull (max 25,092) removes `word > 65535`, the `op = word >> 12` range `0..6` removes `op > 7`, the unreachable `op == 7` switch case and the last `op == 6` test, `tiny-cpu` 50.062 → 39.071 ms (ratio 0.7805, paired 0.7785, −11.0 ms / −21.9 %; second session 50.519 → 39.262 ms, ratio 0.7772, paired 0.7743; base-vs-base self control 0.9967, paired 0.9953; single-VM signal, no GCC ratio), `tiny-cpu` `.text` 1,593 → 1,516 B (−77), 14 algorithm programs 9,356 → 9,281 B (−75), 64-program Linux corpus 35,709 → 35,497 B (−212) and `.data` 9,432 → 9,397 B (−35), the other five Linux workloads byte-identical ELF, Ring3/kernel 164/164 hashes identical, peak RSS identical (24 KiB) and compile time no worse (single reading 13.889 → 13.303 ms; five alternating 30-compile sessions 12.04–12.18 → 11.46–11.89 ms), covered by `tests/test_native_range_branch_pruning_n277.py` (10 tests), `test_native*.py` 1,044 passed (skipped=7; 2,185 subtests passed), `scripts/test_native_linux.py` PASS, fresh fuzz seeds `20270121`–`20270123` 3,000/3,000 PASS; #572 is N2.78, a Linux-only measured speedup that also shrinks `tiny-cpu`, three algorithm programs and three compute kernels: `_emit_leaf_binary` now computes a nested leaf-binary left chain straight into its destination home through the new `_emit_destination_left` (`MOV dst, leaf` then one in-place operation per level; a zero-result form such as an overshift or multiply-by-zero still requires a leaf left operand so a nested division's fault keeps happening, and a destination already holding the right operand keeps the general path), and `_emit_indexed_element_update` extends the N2.38 literal-only in-place element update to any call-free non-literal value through the new `_Assembler.mem_alu_rr_indexed` (`ADD/SUB/AND/OR/XOR [rbp + index*8 + disp], reg`) when the index is a stable register home (the index's bounds guard is emitted before the value is evaluated so an out-of-range index still exits 66 before a division inside the value exits 65; subtraction keeps the load on the left, calling values and non-variable/non-home indexes keep the general path, only u64/i64 word arrays qualify), in `tiny-cpu` the ADD/SUB steps drop from 46/48 to 43/45 instructions (JNZ 51 → 50), `tiny-cpu` 43.682 → 38.876 ms (ratio 0.8900, paired 0.8925, −4.8 ms / −11.0 %; second session 41.879 → 37.317 ms, ratio 0.8911, paired 0.8948; base-vs-base self control 0.9852, paired 0.9929; single-VM signal, no GCC ratio), `tiny-cpu` `.text` 1,516 → 1,497 B (−19), 14 algorithm programs 9,281 → 9,250 B (−31), 64-program Linux corpus 35,497 → 35,466 B (−31), 14 compute kernels 4,814 → 4,799 B (−15), the other five Linux workloads byte-identical ELF, Ring3/kernel 164/164 hashes identical, peak RSS identical (24 KiB) and compile time no worse (single reading 16.41 → 16.65 ms; five alternating 30-compile sessions 12.76–14.04 → 12.60–13.48 ms), covered by `tests/test_native_frame_rmw_destination_tree_n278.py` (20 tests), `test_native*.py` 1,073 passed (skipped=1; 2,328 subtests passed), `scripts/test_native_linux.py` PASS (48 PASS lines), fresh fuzz seeds `20270131`–`20270133` 3,000/3,000 PASS; #582 is N2.79, a Linux-only measured speedup that grows only `sieve` by 119 B of `.text`: `_version_bounded_loops` (pre-pass at entry to `_proven_array_bounds`) wraps a qualifying bounded leaf loop whose runtime-checked array access becomes provable under a narrower stable bound in one entry guard `if bound < D * length` (`D * length + 1` for an exclusive test) with a cloned fast loop (guard dropped) and the original slow loop as the fallback (same fault at the same iteration), accepting only a leaf body (`<set>`, `<store>`, `<if>`, `<break>`, `<continue>`), a written loop variable `v` capped by an unsigned `v <= B` / `v < B` test against a never-written `B`, an access indexing with `v`, `v / D` or `v >> s` before the first write to `v`, and only when `_test_range_facts` + `_index_range` predict the fast copy's proof, `sieve` (n = 100,000,000) 243.783 → 216.752 ms (ratio 0.8891, paired 0.8891, −27.0 ms / −11.1 %; second session ratio 0.8852, paired 0.8832; base-vs-base self control 1.0052; layout sensitivity 16/16 placements faster, median 0.8873; single-VM signal, no GCC ratio), `sieve` `.text` 1,243 → 1,362 B (+119) `.data` 139 B unchanged, the other five Linux workloads byte-identical ELF, 14 algorithm programs 9,250 B / 4,294 B, 64-program Linux corpus 35,466 B / 9,397 B and 14 compute kernels 4,799 B / 131 B unchanged, Ring3/kernel 164/164 hashes identical, peak RSS identical (12,228 KiB) and compile time ~+1.2 ms on `sieve` (7.1–7.6 → 8.5–8.9 ms across five alternating sessions), follow-ups: nested `CallIR` in expressions and unreachable code after `<break/>`/`<continue/>` still trigger versioning (code duplication only; no mutable globals), covered by `tests/test_native_loop_bound_versioning_n279.py` (14 tests), `test_native*.py` 1,086 passed (skipped=7; 2,285 subtests passed), `scripts/test_native_linux.py` PASS (48 PASS lines), fresh fuzz seeds `20270201`–`20270203` 3,000/3,000 PASS; steady-state CPU throughput parity and kernel performance remain NOT BENCHMARKED**.

## Critical failure cases

- Invalid nesting, duplicate attributes, unsupported tags, missing required blocks or missing output should fail cleanly.
- Treat input as untrusted; add bounded parsing/resource tests before accepting arbitrary uploaded HTML.
- Do not confuse writing to port `0xE9` with actual hardware display or serial driver support.
- Do not execute a native kernel or firmware flashing on the developer's host just to pass a CI gate.
- A new GitHub Actions workflow passing is not evidence of real kernel execution unless it **actually** boots and verifies the generated artifact.

## Agent/reporting checklist

Report (a) changed files, (b) tests run with outputs, (c) exact commit/PR CI, (d) missing QEMU/physical test, (e) known regressions or safety risks. If a test is unavailable, write NOT RUN rather than PASS.

## M3 native framebuffer verification (opt-in experiment)

```sh
python3 scripts/test_video_console.py # actual Limine RAM, original/mutated source and QEMU pixel readback
python3 scripts/test_video_screen.py # independent QEMU monitor VGA screendump and PNG proof
```

A serial debugcon success is **not** a framebuffer success. `FB_PIXELS_OK` verifies a guest read of a pixel written through the Limine mapped framebuffer; a **separate** QEMU monitor screenshot test verifies actual VGA output RGB at the known header, background and source-generated glyph coordinates. They are distinct evidence classes. CI also runs GCC UBSan host rasterizer/mode/canary tests. Both QEMU checks passed in PR Actions `45096047162` at `9df6e93` (actual PNG packaged in artifacts); the public v86 site and physical PC are still NOT tested with the new ISO. The HTML compiler's hosted GCC flags must explicitly select x86-64 baseline ISA because a native BMI2 `SHLX` caused a real QEMU illegal-instruction exception before this was fixed. The PNG artifact is a verifiable visual reference, not an emulated browser screenshot.

## M3 authentic CPU faults under BIOS QEMU

```sh
python3 -m unittest tests.test_exception_idt -v # host C 16-byte IDT layout and rejects, GCC UBSan -O0/-O3
python3 scripts/test_exception_idt.py       # genuine #DE/#UD/#GP/#PF and normal HTML, map+video composition
```

CI actually boots six source-generated ISOs or more (normal, changed HTML, four distinct CPU fault images, and a combined IDT+memory+framebuffer image). Each intentional fault must emit a deterministic `M3_EXCEPTION V=..` vector, 16-digit saved RIP and error-code field (plus CR2 for #PF), then exit QEMU with **non-success code 45** rather than silently resetting or reaching `kernel_main`. A simulated call to the output function would not meet this evidence gate. The IDT can only **detect and halt**, not recover or resume. No real UEFI/physical machine or v86 browser execution was checked for this opt-in image. The specific evidence baseline is branch GitHub Actions `45096792405` (SUCCESS, before final documentation changes).

## M3 private CR3 map/unmap, fault and restoration gate

```sh
python3 -m unittest tests.test_paging_tables -v # pure GCC UBSan -O0/-O3 table layout and invalid-frame controls
python3 scripts/test_paging_probe.py      # real BIOS QEMU independent normal/modified/invalid alias boots
```

A positive mapping proof requires a genuine CPU virtual-address load/store after writing a private CR3, equality with the Limine HHDM physical address, PTE clearing, TLB invalidation and **successful return to the original CR3** before executing an HTML source-derived kernel. An invalid-mapping proof requires actual CPU #PF after unmap, reported CR2 `FFFFA00000000000` and non-success exit 45, never a fake diagnostic call. The combined source boot must keep the existing physical pool + IDT + native RGB framebuffer working. Branch real QEMU CI `45097571139` and merged-main run `45097936323` passed, but this isolated test is **not** an arbitrary map/unmap, concurrency, recovery, browser or physical-hardware proof.

## M3 controlled CPU page-fault recovery (not general paging)

```sh
python3 -m unittest tests.test_frame_owner -v   # owner allocation/reclaim and exhaustion, GCC UBSan -O0/-O3
python3 scripts/test_paging_recovery.py        # actual CPU #PF, one-shot mapping and iretq retry
```

The positive gate is an **actual page fault followed by reexecution of the original memory load**, verified as zero-fill, then cross-checked through the HHDM physical alias. QEMU must also show deterministic owner reclaim/exhaustion, 16-pages limit and valid source-derived HTML after original CR3 restoration. Negative gate: unarmed wrong-address #PF still prints vector/RIP/CR2 and exits **non-success 45**; wrong CLI flag combos must fail before building. The CPU may set Accessed/Dirty PTE bits after replay: compare address/required flags, not exact raw 64-bit PTE value. The mini-PC Linux/QEMU test passed against branch code at `1b790d2` (before docs). UEFI, browser and real PC NOT RUN for M3 recovery.

## M3 genuine double fault and emergency IST stack gate

```sh
python3 -m unittest tests.test_tss_ist -v  # TSS size and descriptor, GCC UBSan -O0/-O3
python3 scripts/test_tss_ist.py         # genuine #PF on IST2, #DF on IST1, combined boot
```

QEMU builds must actually execute `lgdt`, `lretq`, and `ltr`, confirm original/changed-source HTML, and trigger a **real #DF** by poisoning test-only IST2 and causing a CPU #PF that cannot be delivered. It must observe `M3_IST_DF_STACK_OK`, vector8, and QEMU non-success status 45. A normal page fault independently checks IST2, while a positive integration boot performs one-shot CPU #PF repair on IST2 and finishes real framebuffer rendering. Unrecognized flag combinations are compile-time rejections; no synthetic direct handler invocation qualifies. BIOS QEMU only; **UEFI, browser for this ISO, IRQ hardware, and physical PC NOT RUN**.

## M3 bounded multi-page QEMU acceptance evidence

```sh
python3 -m unittest tests.test_paging_tables -v  # GCC UBSan -O0/-O3 map/unmap constraints
python3 scripts/test_multimap.py                # actual 3x3 CPU aliases, physical frame reuse, revoked #PF
```

The positive path must exercise three additional 4KiB leaf PTEs under a private CR3 for *three rounds*, each read/write confirmed via distinct Limine HHDM physical aliases; safely unmap/invlpg before returning owner-tagged frames and verify deterministic reuse and unchanged first-page mapping. The negative path triggers **real CPU #PF** at `0xFFFFA00000002000` after unmap and requires CR2 match plus fail-stop exit 45. The combined real kernel must prove physical pool, TSS/IST, approved first-page `iretq` fault repair, frame ownership and framebuffer pixel writes. CLI flag rejection and modified HTML source are independent controls. Only bounded BIOS QEMU acceptance is implied: no generic heap, ring3 or external IRQ/hardware claim. Independent mini-PC QEMU test PASS; exact branch push Actions `45105414876`, PR Actions `45105421245`, and PR security `45105418201` all SUCCESS at commit `7bfa7a1`. Post-merge main CI remains separately subject to verification.

## Boot Lab live evidence — browser observation, not synthetic boot animation

```sh
node --check site/play.js
python3 -m unittest tests.test_site -v
```

The UI must receive actual `screen-put-char` VGA BIOS text events, record v86 lifecycle events with measured wall-clock timestamps, and render raw `serial0-output-byte` characters **as they arrive**, regardless of eventual exact-match verification. Selected example HTML comes from a file copied in the same Pages build that compiled its ISO (no inserted fake source). Literal print-line highlighting can be claimed only for matched COM1 text, never for execution of arbitrary expressions, Limine or BIOS. Optional slow mode must use actual v86 `stop/run`; it pauses CPU progress, not changes CPU frequency. Verify the controls separately with a live browser emulator after Pages deployment. See [BOOT_LAB_LIVE_TRACE.md](BOOT_LAB_LIVE_TRACE.md).

## 2026-11-23 Boot Lab live-browser verification result

The deployed build at main `ce833cc9` was checked independently in Chromium after Pages Actions `45110667679` SUCCESS. **Slow actual v86 CPU pacing:** BIOS VGA text 1.99s, first COM1 5.55s, complete source-generated native output 5.56s, glyph RGB `(224,240,228)`, canvas panel 337px, matching source HTML line highlighted, v86 manual pause and resume events, verified replay PASS. **Normal actual v86 run:** M1 `basic` ISO, real SeaBIOS VGA then exact source-generated COM1 by 1.05s PASS; matching HTML source line highlighted. Console errors zero. These are observed wall-clock timestamps from one browser session, not a performance benchmark. The ISO contains *no HTML source*; the HTML shown in the site is copied separately by the Pages workflow. See [BOOT_LAB_LIVE_TRACE.md](BOOT_LAB_LIVE_TRACE.md).

## M4-D post-merge hardening (2026-11-23, GitHub Actions verified)

After preserving the #68 GP/RO-fault-survivor additions, exact PR #69 head 73b55f4 passed full GitHub Actions run 45125073080 and squash-merged at main 6515bbd. This validates the combined native QEMU oracles; it does not turn fixed trusted user tasks into an arbitrary process loader.

The existing native `scripts/test_m4_user_preempt.py` now additionally checks 15 task-specific GPR sentinels from actual ring3 code on every loop, verified by a corrupt-R15 CPU #UD negative (45). It tests wrong active CR3 owner during IRQ (57) and revokes a page-table executable mapping **after B has executed it**, then verifies genuine post-CR3-reload CPL3 instruction #PF error 0x14 with CR2 equal RIP (45). The formerly shared copied-image-outside UD2 target was moved inside each independent image. `tests/test_user_preempt_frame.py` verifies IOPL3, NT and VM bit denial at GCC UBSan -O0/-O3. No real hardware, kernel capability expansion or general user ELF loader follows from these proof gates. [QEMU evidence contract](M4_RING3_PREEMPT.md).

## M4-D1/D2 real CPU user timer preemption and crash survival (2026-11-23 local)

Run scripts/test_m4_user_preempt.py and scripts/test_m4_user_fault_preempt.py with the normal pinned Limine cache and native QEMU q35 CPU qemu64,+x2apic, one vCPU. D1 requires three repeated correct A0 B0 A1 B1 A2 B2 CPL3 IRQ-preempted runs, different HTML source -> different ISO -> different guest debugcon bytes, failure exit 57 for unsupported CPU and forged user CS, and finite timeout proving that masked timer cannot preempt the non-yielding user loop. D2 requires three repeated A #PF (real IST2, error 5) -> reclaim A's six frames -> original B's continued B2 B3 B4 progress -> total frame owner live=0, exact HTML output and QEMU exit 33. Genuine unexpected B #GP must fail-stop exit45 without any successful completion marker. Invalid flag combinations reject. Host tests/test_user_preempt_frame.py uses the runtime-shared frame validator in GCC UBSan -O0/-O3 and rejects malformed saved CPU frames. The verified scope is two trusted fixed user programs on one QEMU CPU only; no proof of general untrusted syscall, loader, SMP, UEFI or physical hardware. [Full evidence](M4_RING3_PREEMPT.md).
