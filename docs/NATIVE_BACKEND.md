# Native backend research (Issue #118 N1), the N0 typed IR and the N2/N3/N4 backends

Status: **N0 typed IR and N1 research (this document), plus N2 — a working direct
x86-64 backend for the `linux` target**: [N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md),
**N3 — the same emitter packaging the Ring3 `user`/HKEX target**:
[N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md), **and N4 — the same emitter
producing a relocatable kernel object that a real BIOS QEMU boot runs at ring
0**: [N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md). N2 emits real Linux ELF
machine code, N3 a relocation-free one-page HKEX image executed at CPL3, and N4
a relocatable ELF64 object linked with the existing `boot/` runtime; no C
compiler, assembler or linker is in the HTMLK part of any path. N5
(browser-hosted backend) remains open. The generated-C path (GCC/TinyCC) remains
the semantic oracle for all three targets and is not replaced by anything here.

Tracking: [Issue #118](https://github.com/Eun-si123/html-kernel-os/issues/118)
(`[Native backend] Compile HTMLK directly to native object/machine code without
C transpilation`). Milestone definitions quoted in [§1](#1-what-n1-has-to-decide).

Evidence classes used below are the same as [VALIDATION.md](VALIDATION.md):
a cited upstream document, an in-repository fact, or an *unverified expectation
for our own spike*. No timing number in this document was measured on this
repository, and none may be quoted as an HTMLK benchmark.

---

## 1. What N1 has to decide

From the issue:

| Milestone | Required result |
| --- | --- |
| N0 | Separate semantic checking from C emission into a canonical typed IR (types, scopes, conversions, integer wrap, evaluation order, array guards, budgets, target privileges). Keep C as differential oracle. No duplicate parser. |
| N1 | Compare a direct x86-64 emitter, LLVM IR/object emission and Cranelift on target support, artifact size, compilation time, performance, licensing and browser portability. **No commitment to a backend before evidence.** |
| N2 | Experimental direct backend for small integer programs; native Linux ELF without invoking a C compiler, verified machine code, ABI, source mutation, negative inputs, reproducibility. Never fake native output with an interpreter. |
| N3 | Full subset and Ring3 HKEX: source/backend attestation, relocations, memory checks, bounded output, x2APIC timeout, reclaim; differential tests at width/sign/overflow/control flow/functions/arrays/faults. |
| N4 | Direct kernel object and real BIOS QEMU boot with source mutation. |
| N5 | Browser-hosted direct backend with real x86 guest execution (#112), benchmarks, optional self-hosting. |

So the question is not "which compiler is best" but "which way of producing
x86-64 machine code satisfies HTMLK's very small language, its one-page Ring3
image, its byte-identical source attestation, and a phone-first browser path,
for the least risk and the least new supply chain".

---

## 2. The constraints that actually bind

These are facts of this repository today (paths are the source of record), not
aspirations.

### 2.1 Language surface a backend must implement

`compiler/language.py` defines a deliberately small typed subset:

* Four integer widths `u32`, `u64`, `i32`, `i64` plus `bool`; declared value
  structs of those four field types (one 8-byte slot per field); no floats and
  no pointers. The Linux target also has fixed-length `bytes` buffers
  (`<let type="bytes" length="N"/>`), UTF-8 string literals (`text="..."`
  with `count="n"`), `<read>` (stdin modes or `arg="k"` copying `argv[k]`,
  PR #319) and `<input>` (stdin or `arg="k"`), and the direct N2 x86-64 backend
  buffers Linux stdin and stdout in two 64 KiB `.bss` buffers (PR #305). Linux
  also accepts a final `<halt code="N"/>` (0..255, flushes stdout then exits N,
  or 1 if that stdout write fails) and `<print stream="stdout|stderr">`
  (default `stdout`; `stderr` flushes buffered stdout before writing, PR #318).
  The `kernel` and `user` targets stay bounded: they refuse `bytes`, `<read>`
  and `<input>` by name and keep the bounded `<print>` text, loop, step and
  output caps; `kernel` refuses `halt code=` and both `kernel` and `user`
  refuse `stream="stderr"` with `HK211_TARGET` (the Ring3 `user` target keeps
  its own `<halt code="N"/>`).
* Signed arithmetic wraps on the two's-complement bit pattern without C
  undefined behaviour; `INT_MIN / -1` is defined (`INT_MIN` for division, `0`
  for remainder); division/remainder by zero faults.
* Bitwise and shift operators are unsigned-only; a shift count `>= width`
  yields `0` instead of x86's masked shift count.
* Bounded arrays: 1..64 elements and ≤16 declarations on kernel/user. On Linux
  (since 2026-12-31) arrays inside functions or nested blocks accept up to
  65,536 elements on the stack (inside the 2 MiB static frame-path check), and
  top-level numeric arrays (direct children of `<main>`) accept up to
  134,217,728 elements and 65,536 declarations, all top-level arrays together
  within 1 GiB (every element stays reachable with a RIP-relative disp32); an
  array above 64 elements lives in the zero-file-size RW `.bss`
  `PT_LOAD` after the 64 KiB I/O buffers (static in generated C), so the stack
  and ELF file size do not grow. Literal out-of-range index rejected at compile
  time, dynamic index guarded at runtime. Array, struct-array and `bytes`
  indexes may be `u32`/`u64`/`i32`/`i64` or an integer literal; a signed runtime
  index that is negative or `>= length` faults with exit 66 and
  `HTMLK_ARRAY_BOUNDS` exactly like an unsigned one (PR #314). An element is a
  scalar, or — M2-UX21 — a declared struct value whose fields are read/written
  one at a time (`pts[i].x`).
* Pure functions: ≤32 functions, ≤4 parameters on kernel/Ring3 and up to 6 on
  Linux (System V integer argument registers `rdi, rsi, rdx, rcx, r8, r9`),
  acyclic call depth ≤8, no
  recursion except Linux bounded recursion (`max_depth`, shared 4 MiB stack
  budget, overflow exits 68 with `HTMLK_STACK_OVERFLOW`), no
  global state, no I/O inside a function. A parameter is a scalar, or — M2-UX21
  — a **by-value struct** (`params="p:Point"`), which the callee receives as a
  copy. On Linux only, a numeric array (`params="a:u64[]"`) or `bytes` buffer
  (`params="b:bytes"`) is passed **by reference** as a `{data pointer,
  capacity}` view pair; mutations affect the caller, forwarding passes the same
  view, and every indexed read/`<store>` checks the runtime caller capacity
  (exit 66 `HTMLK_ARRAY_BOUNDS`). Kernel and Ring3 refuse both parameters.
  A function may declare `returns="void"` (no final `<return>`) and is then
  called as a statement with `<call value="fn(a, b)"/>`; a bare `<return/>`
  (no `value=`) returns early from a void function and is refused in a
  value-returning one, while `<return value="..."/>` is refused in a void
  function (`HK202_TYPE`, PR #318). Generated C, the direct backends and the
  browser `site/live/x86.mjs` all implement it. `<call>` may also discard a
  scalar return value, while a struct-returning call must stay bound with
  `<let>` (`HK202_TYPE`). The typed IR carries this as a call statement with
  `Type.VOID` (PR #314).
* Bounded control flow: `repeat times`, `while max`, `for from/to`, each ≤64
  iterations; `break`/`continue`; `if`/single final `else`; and — M2-UX21 — a
  `<switch expr>` with up to 64 `<case value>` branches on kernel/Ring3
  (4,096 on Linux; `MAX_SWITCH_CASES` / `MAX_LINUX_SWITCH_CASES`) and one
  final `<default>`, lowered while parsing into the same `if`/`else` tree (no
  new IR node, so no new instruction).

### 2.1.1 Aggregate layout and calls

N2, N3 and N4 allocate one 8-byte word per field. An array of 64 eight-field
records therefore needs 4096 bytes before any other locals. The backend checks
a dynamic row index before multiplying by the field count. It then adds the
field displacement. The same rule applies to reads and writes.

A value struct that nests another value struct changes nothing here. The front
end flattens the nesting to one slot per integer field and hands this backend a
field list of those leaves, so `r.tl.x` is slot 2 of a four-slot `Rect` and the
row stride of `Rect[]` is four. [M2-UX24](M2_NESTED_STRUCTS.md) records the
refusals the declaration pass owns (unknown member type, a cycle, more than four
levels, more than eight slots).

A private HTMLK call passes each struct variable's address in one integer
argument register. Before executing the body the callee copies every field
into its own frame. Passing one variable twice produces independent values.
This convention is internal to HTMLK. The public entry points stay unchanged.

M2-UX28 completes that convention; there is still no C aggregate ABI and no
second memory shape:

* A **whole struct value** is one run of 8-byte slots. `lower()` names it with an
  expression whose type is the declared `StructType`: a struct variable, one
  struct array element, a whole nested member (`r.tl`) or a struct-returning
  call. Nothing lowers a struct to a scalar.
* A **struct argument** is the address of the caller's slot block in the same
  argument register a pointer would use; a struct array element passes its
  bounds-checked row address and a whole nested member its first slot.
* A **struct return** writes through `R11`: the caller passes the address of a
  scratch block in its own frame (one per call site, reserved by
  `_make_frame`), the callee saves it at entry and copies its result there. A
  call therefore never returns an aggregate in registers.
* A **whole copy** (`<let>`, `<set>`, a struct array element or a nested member
  target) is one load and one store per slot. The destination address is parked
  on the stack while the source is evaluated, because the source may itself
  call.

The browser backend (`site/live/x86.mjs`) implements the same four rules on the
same exported IR with the same registers, so `site/live/` and the direct images
agree byte for byte on values (`tests/test_struct_value_backends.py`).

Two evaluation rules are shared by generated C and the direct backends (PR
#312): call arguments, binary operands, array/bytes indexes and `<store>`/`<set>`
index-before-value order evaluate left to right (generated C uses sequenced
temporaries when an expression calls a function with a `bytes` or numeric-array
reference parameter that can mutate a caller buffer, preserving short-circuit
`&&`/`||`), and generated C flushes stdout before `<input>`/`<read>` so a prompt
printed with `newline="false"` is visible before the read blocks.

Output and input on Linux share the same byte order in generated C and N2 (PR
#318, #319): a `<print stream="stderr">` flushes the buffered stdout first and
then writes its text, number or raw bytes to stderr; `<read into="buf"
count="n" arg="k"/>` copies `argv[k]` (without its trailing NUL) into a local
`bytes` buffer or `bytes` reference parameter and stores the byte count, with a
missing argument writing `HTMLK_INPUT_ERROR: MISSING_ARG` and an over-capacity
argument `HTMLK_INPUT_ERROR: OUT_OF_RANGE` to stderr and exiting 67. A Linux
final `<halt code="N"/>` flushes buffered stdout and exits with N (or 1 if that
stdout write fails).

For Ring3, `htmlk check --native --target user` reports `HK212_NATIVE_SCOPE`
when code and text exceed 4064 bytes or the aligned frame sum plus a 768-byte
reserve exceeds 4096 bytes. The Linux and kernel targets have separate layouts.
See [the differential tests](M2_SWITCH_STRUCTS.md#evidence-and-reproduction).

### 2.2 Targets and their packaging

| Target | Entry | I/O | Packaging evidence |
| --- | --- | --- | --- |
| `kernel` (ring 0) | `kernel_main(void)` | `outb` to COM1 `0x3f8` and QEMU debugcon `0xe9`, optional mapped framebuffer | Limine ISO through `scripts/build_boot.py`; QEMU BIOS boot is a required gate ([STATUS.md](STATUS.md)) |
| `linux` (host user) | `int main(void)` | `stdout` bytes only | differential host runs in `scripts/test_*.py` |
| `user` (ring 3 HKEX) | `htmlk_user_main` | register `int 0x80` ABI: bounded numeric report (unsigned `2`, signed `4`), bounded text report `3`, exit status `1`, abort `99` | one-page HKEX image built either by `scripts/build_html_user_image.py` (generated C) or directly by `compiler/native_x86.py --target user` (N3); loaded from ROMFS and run at CPL3 under x2APIC timeout and guarded fault recovery |

Ring3 imposes the hardest artifact constraint: a **single 4 KiB page** image
with no absolute relocations, byte-identical proof of the exact source
(`--user-app-html-proof`), at most 8 report events, printable-ASCII text ≤95
bytes, and a final unconditional `<print>` before `<halt/>`. Any backend that
emits "reasonable" code with a normal runtime prologue and literal pools can
miss that budget; code size is a first-class acceptance criterion here, not an
optimization afterthought.

### 2.3 The differential oracle that must be satisfied

Today's evidence chain is:

* `compiler/htmlk.py` + `compiler/function_codegen.py` emit C; GCC and TinyCC
  build it; UBSan runs at `-O0`/`-O3`.
* Real BIOS QEMU boots verify kernel and CPL3 behaviour, including fault
  markers `HTMLK_DIVIDE_BY_ZERO` (Linux exit 65, QEMU test exit 35) and
  `HTMLK_ARRAY_BOUNDS` (66 / 37).
* Independent Python arithmetic oracles check **464** signed/unsigned bit
  patterns and **512** division/remainder cases (see STATUS.md entries for
  PR #29/#36).
* `tests/test_typed_ir.py` (added with this change) additionally shows the IR
  lowering preserves the C checker's type at every expression site and
  reproduces the recorded native stdout for 17 example programs.

A direct backend must match those outputs bit-for-bit, including trap
behaviour, before any boot claim. The C path is therefore not just a
convenience: it defines the language's observable semantics.

### 2.4 Reproducibility and attestation

Existing builds demand more than "it runs": the Ring3 path proves that the
image was produced from the exact HTML source used for the proof, and CI
rebuilds artifacts. A new backend must be deterministic (same input → same
bytes), embed enough attestation (source digest/backend identity) for N3, and
must fail closed on anything outside the supported subset rather than emitting
a guessed instruction.

### 2.5 Browser path

`site/live/compiler-worker.mjs` runs the **unmodified Python compiler** in the
browser through Pyodide and produces C only; it explicitly does not produce a
native executable (M2-UX7-A). N5 asks for a browser-hosted direct backend that
produces real x86 code for the in-page guest (#112). That path must download
and run in a phone browser with a Pyodide-class runtime already loaded, so the
backend's own weight matters more than a desktop compiler's.

---

## 3. Candidate A — direct x86-64 emitter

Write our own machine-code emitter over the typed IR: instruction encoding, a
trivial register/stack allocator, the System V AMD64 subset we need
(`RDI, RSI, RDX, RCX, R8, R9` for arguments, `RAX` for return, 16-byte stack
alignment at calls, callee-saved `RBX/RBP/R12–R15`), ELF relocations for the
kernel object, and a flat one-page layout for HKEX.

### What has to be built

| Area | Work |
| --- | --- |
| Encoder | ModRM/SIB/REX, ~40 opcodes: `mov r/m,imm`, `mov r,r`, `add/sub/imul`, `idiv/div`, `and/or/xor/shl/shr/sar`, `cmp/test`, `jcc/jmp`, `call/ret`, `lea`, `movzx/movsx`, `push/pop`, `leave`, `ud2`, `int3` |
| Semantics | `idiv` traps on `INT_MIN/-1` and on zero → explicit compare-and-branch to the same fault path the C helpers use; x86 masks shift counts → explicit `cmp`/`jae zero` |
| Guards | array index compare against length before load/store; branch to the existing bounds-fault exit |
| ABI | small integer args/returns only; stack slots for arrays and spilled locals; no red zone in kernel |
| Objects | ELF64 relocatable: sections `.text/.rodata/.data/.bss`, `R_X86_64_PLT32`/`PC32` for helper calls, symbol table |
| HKEX | single-page flat image, no absolute relocations, bounded text in `.rodata`, entry at page start |
| Attestation | embed source SHA-256 and backend version in a read-only note/section |
| Tests | encode/decode round-trip against an independent disassembler, differential output vs C, fault-path tests, byte-identical rebuild, size gate |

### Assessment

* **Target support**: x86-64 only at first; aarch64 would be a second emitter,
  not a flag.
* **Artifact size**: best case. We control every byte, so a 4 KiB page remains
  feasible and dead helpers can be omitted per program.
* **Compilation time**: best case. In-process Python, no process spawn, no
  optimization passes; dominated by parsing and IR lowering. Compiling the
  whole example corpus is already milliseconds in unit tests.
* **Runtime performance**: the real weakness. There is no optimizer, no
  register allocation beyond a simple scheme, and no instruction scheduling;
  a naive stack-machine-style lowering could be several times slower than
  `gcc -O2` output. [PERFORMANCE.md](PERFORMANCE.md) forbids speed claims
  without matched benchmarks, so this must be measured, not assumed. A
  peephole pass over the IR (constant folding, branch folding, local value
  reuse) is cheap insurance for the bounded programs this language allows.
* **Licensing**: no third-party code; the emitter is ours.
* **Browser portability**: best case. Pure Python runs under the Pyodide
  worker that already exists; no new download. If the emitter is later written
  in JavaScript/WASM, it stays small.
* **Risk**: the correctness burden is entirely ours. An encoder bug produces
  wrong machine code silently. This is mitigated, not eliminated, by
  differential tests and disassembler round-trips.
* **Existing prior art for the pattern**: the M2-UX7-B1 TinyCC backend already
  shows the project is willing to own an experimental second backend end to
  end (`scripts/build_tcc_html_user_image.py`, `docs/M2_TCC_NATIVE_PROOF.md`).

---

## 4. Candidate B — LLVM IR / object emission

Build LLVM IR from the typed IR (or re-lower the AST), then ask a
`TargetMachine` to emit an object file with
`addPassesToEmitFile(..., CodeGenFileType::ObjectFile, ...)`, exactly as the
Kaleidoscope "Compiling to Object Code" chapter does
([LLVM tutorial ch. 8](https://llvm.org/docs/tutorial/MyFirstLanguageFrontend/LangImpl08.html)).
Alternatively run an in-process JIT (ORC/LLJIT) for host-side tests.

### Assessment

* **Target support**: strongest. x86-64, AArch64, RISC-V, WebAssembly and more,
  with mature instruction selection, scheduling and register allocation.
* **Artifact size**: usually good with size-oriented optimization and section
  GC, but LLVM emits its own metadata/prologue conventions; hitting a single
  4 KiB page for a small program needs explicit size gating and `-Oz`-class
  settings. Not guaranteed by construction.
* **Compilation time**: heaviest. For small modules the fixed cost of target
  initialization, passes and MC emission dominates; the Wasmer benchmark of
  wasm runtimes measured an LLVM-based engine compiling roughly **154× slower**
  than a single-pass baseline and about **7× slower than Cranelift**
  ([Wasmer benchmark](https://blog.wasmer.io/benchmarking-webassembly-runtimes-18497ce0d76e)).
  Those are wasm-module numbers, not HTMLK numbers, but the order of magnitude
  is the relevant signal.
* **Runtime performance**: best code quality of the three, which is exactly why
  it is useful as an *oracle/baseline* even if it is not the shipped backend.
* **Licensing**: Apache-2.0 **with LLVM exceptions**, including the object-code
  embedding exception ([LLVM LICENSE](https://llvm.org/LICENSE.txt)). Compatible
  with this repository; notice obligations are simple.
* **Browser portability**: technically possible but heavy. Clang/LLD compiled
  to WebAssembly is tens of megabytes: `clang.wasm` ≈ 43 MB and `lld.wasm` ≈
  23 MB in one published package, ~23 MB compressed for YoWASP, and a
  production runtime reports "74 MB → 20 MB gzipped"
  ([browsercc](https://cdn.jsdelivr.net/npm/browsercc@0.1.1/README.md),
  [YoWASP/clang](https://www.npmjs.com/package/@live-codes/clang-wasm),
  [wasm-clang-runtime](https://github.com/cppstudio-io/wasm-clang-runtime)).
  That is a poor fit for a phone browser that already loads Pyodide.
* **Integration cost**: binding to libLLVM (C++ API) or its C API; the textual
  IR is explicitly **not** a stable interface across releases, and bitcode only
  guarantees reading versions since 3.0
  ([LLVM Developer Policy](https://llvm.org/docs/DeveloperPolicy.html#ir-backwards-compatibility)).
  Practically: pin one LLVM version, regenerate, and expect churn on upgrade.
  Build footprint is significant: a distro `libLLVM-18` is ~25 MB compressed
  and ~118 MiB installed on amd64
  ([Debian package data](https://openfactory.tech/packages/debian-13/libllvm18));
  building LLVM from source wants ~3.5 GB disk and installs ~964 MB
  ([BLFS LLVM-18](https://www.linuxfromscratch.org/blfs/view/12.2/general/llvm.html)).
* **Determinism**: controllable but must be engineered (file-prefix maps,
  fixed CPU/features, fixed pass pipeline, no embedder paths). Any upgrade can
  change output bytes, which collides with byte-identical attestation unless
  the toolchain version is pinned in the proof.

**Verdict**: the right tool if HTMLK needed an optimizer or many ISAs today. It
does not; and it is the worst fit for the one-page Ring3 image and the browser
path.

---

## 5. Candidate C — Cranelift

Cranelift is a retargetable code generator written in Rust, used by Wasmtime
for JIT and AOT ([cranelift.dev](https://cranelift.dev/)). A frontend builds
Cranelift IR with `cranelift-frontend`, compiles with `cranelift-codegen`
(instruction selection + `regalloc2`), and `cranelift-object` writes native
object files through the `object` crate
([cranelift-object](https://docs.rs/cranelift-object/latest/cranelift_object/struct.ObjectModule.html)).

### Assessment

* **Target support**: x86-64, AArch64, s390x, riscv64; the x86-64 backend
  supports the System V AMD64 ABI. No 32-bit targets
  ([Cranelift README](https://github.com/bytecodealliance/wasmtime/blob/main/cranelift/README.md)).
* **Artifact size**: comparable to LLVM on small functions, with less metadata
  to strip (unwind info can be disabled). Still no by-construction 4 KiB
  guarantee.
* **Compilation time**: its main selling point — measured "about an order of
  magnitude faster than an equivalent LLVM-based system"
  ([cranelift.dev](https://cranelift.dev/)). For HTMLK's tiny modules the
  absolute gain over a direct emitter is small, and over LLVM it is real but
  not the deciding factor.
* **Runtime performance**: no aggressive optimizer; the same Cranelift page
  reports generated code "~2% slower than V8 (TurboFan) and ~14% slower than an
  LLVM-based system" on third-party benchmarks. That is likely acceptable for
  this language, but it must be measured against `gcc -O2` output before any
  claim.
* **Licensing**: Apache-2.0 with LLVM exception
  ([cranelift/codegen/LICENSE](https://github.com/bytecodealliance/wasmtime/blob/main/cranelift/codegen/LICENSE)).
* **Browser portability**: possible but less proven than a pure-Python emitter.
  Wasmtime documents that its `cranelift`/`winch` features (not the runtime)
  can be compiled to WebAssembly, on `wasm32-wasip1` as a tier-3 target
  "supported but not tested"
  ([Wasmtime tiers](https://docs.wasmtime.dev/stability-tiers.html)), and
  `cranelift-codegen` has since gained `no_std` support
  ([PR #9007](https://github.com/bytecodealliance/wasmtime/pull/9007)). A
  several-megabyte wasm bundle is the realistic outcome.
* **Integration cost**: adds a Rust toolchain to the build and to CI for a
  repo whose compiler is Python today; `cargo` dependency and supply-chain
  surface; no linker included, so the existing packer/linker steps stay.
* **Determinism**: deterministic for a pinned crate version and settings, but
  the crate version becomes part of the attestation.

**Verdict**: a credible middle path if the project decides that the backend
should be Rust. It buys compile speed (which HTMLK does not lack) and one ISA
of headroom (which HTMLK does not use yet) at the price of a new toolchain.

---

## 6. Comparison

Legend: ✅ strong, ◐ workable, ✗ weak. "Evidence" says how solid the cell is.

| Criterion | Direct x86-64 emitter | LLVM IR → object | Cranelift |
| --- | --- | --- | --- |
| x86-64 support | ✅ ours | ✅ mature | ✅ mature |
| Extra ISAs | ✗ second emitter needed | ✅ many | ✅ aarch64/s390x/riscv64 |
| 4 KiB HKEX feasibility | ✅ by construction | ◐ needs size gating | ◐ needs size gating |
| Artifact size | ✅ smallest | ◐ | ◐ |
| Compile time (tiny modules) | ✅ in-process, no passes | ✗ fixed overhead | ✅ |
| Runtime performance vs `gcc -O2` | ✗ without an optimizer | ✅ best | ◐ within ~14% of LLVM-class (upstream claim) |
| New toolchain dependency | ✅ none | ✗ libLLVM + pinned version | ◐ Rust toolchain + crates |
| License | ✅ ours | ✅ Apache-2.0 + LLVM exception | ✅ Apache-2.0 + LLVM exception |
| Browser/WASM portability | ✅ pure Python in existing Pyodide worker | ✗ 20–74 MB wasm toolchain | ◐ possible, tier-3, several MB |
| Determinism / attestation | ✅ under our control | ◐ pin version, remove paths | ◐ pin crate version |
| Failure containment | ◐ bugs are ours | ✅ widely exercised | ✅ widely exercised |
| Effort to first real ELF | ✗ highest | ◐ lowest | ◐ medium |
| Fit to N2 (small integer subset) | ✅ language is tiny | ✅ | ✅ |

All percentages and multipliers above are upstream claims for other workloads
or expectations for our spike. None is an HTMLK measurement.

### Where the evidence is thin

* No HTMLK workload has been compiled by any of the three. Code-size and
  performance differences for *our* programs are unknown until N2 runs.
* The direct-emitter effort estimate is an engineering judgement, not a
  measurement. The honest lower bound is "encoder + ABI + two target packagings
  + differential suite", which is the largest single item in this table.
* Cranelift's browser story is documented as tier-3 "supported but not tested";
  a phone-browser build has not been attempted here.

---

## 7. Proposed N2 evaluation plan (no backend commitment)

This is a proposal for the next issue step, not a decision taken here.

1. **Direct-emitter spike, time-boxed, integer subset first.** Lower the typed
   IR to x86-64 for `linux` only: `let/set/print`, arithmetic, comparisons,
   `if`, `repeat`, `while`, one function call, one array. Emit a real ELF that
   runs without GCC/TinyCC in the pipeline. Acceptance:
   * byte-identical stdout to the C path on the existing corpus, plus the same
     fault exits/markers for zero division and bounds;
   * `INT_MIN/-1` and `shift >= width` behaviour reproduced explicitly;
   * two builds byte-identical; source SHA-256 embedded;
   * an independent disassembler (`objdump -d`, iced-x86) round-trips every
     encoded instruction in a property test;
   * unsupported IR nodes fail closed with a diagnostic, never a guess.
2. **Size gate before Ring3.** Only after (1) passes, measure the HKEX page
   budget for the same subset; if a program cannot fit one page, record it and
   stop rather than relaxing the page layout.
3. **Cranelift spike only if Rust becomes acceptable.** Same corpus, same
   acceptance, measure compile time, object size and runtime against the direct
   emitter and GCC `-O2`. Keep it behind a build flag; it must not replace the
   C path.
4. **LLVM as oracle, not as first backend.** Use LLVM `-O2` object output as a
   performance ceiling for matched benchmarks (PERFORMANCE.md), and revisit
   LLVM only if multi-ISA or optimization becomes a product requirement.
5. **Browser path last (N5).** A pure-Python emitter keeps the existing
   Pyodide worker usable; any wasm-toolchain option must justify its download
   size on a phone before it is considered.

Decision thresholds to record when the spike finishes: total source lines of
the emitter, corpus differential failures, max HKEX page usage, compile time
per program, runtime ratio vs GCC `-O2` on matched workloads, and rebuild
determinism. Until those exist, the honest status is "no backend chosen".

Recorded after the N2 spike (Linux target; artifacts and commands in
[N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md)): emitter ~1.1k source lines, **0**
corpus differential failures across 23 examples against `gcc -O2`, largest image
1752 bytes (1320 code + 96 rodata), ~1.8 ms to compile the largest example,
byte-identical rebuilds.

Recorded after the N3 spike (Ring3 target; artifacts and commands in
[N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md)): the same emitter
(`compiler/native_x86.py`, then ~1.4k lines) packages a one-page HKEX image whose
largest corpus program uses **483 of the 4064 available code bytes** (11.9 %;
948 with the synthetic semantics differential),
with 0 differential report/exit failures against the C/HKEX backend in real
CPL3 QEMU boots. The runtime ratio against `gcc -O2` on matched workloads stays
**unmeasured**, so that threshold remains open.

Recorded after the N4 spike (kernel target; artifacts and commands in
[N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md)): the same emitter (now ~1.9k
lines) writes a relocatable ELF64 object — `.text` 151–1308 bytes, `.rodata`
139–235 bytes, 0–5 `R_X86_64_PC32` relocations, object 1216–2528 bytes for the
13 kernel examples — that the unchanged Limine ISO chain links and boots; all 13
programs plus both faults produced **identical** debugcon traces and exit
statuses to the generated-C kernel in real BIOS QEMU. The runtime ratio against
`gcc -O2` for this target is likewise **unmeasured**.

## 7a. N2 outcome

`compiler/native_x86.py` is the direct emitter §7 item 1 asked for: the N0
typed IR is lowered to x86-64 machine code and packaged as a static ELF64
executable for the Linux target, with an in-process encoder (no LLVM, no
Cranelift, no C compiler), explicit fault paths for zero divisors and array
bounds, a `PT_NOTE` attestation binding the exact source SHA-256, and
byte-identical rebuilds.

## 7b. N3 outcome

The same emitter also answers §7 item 2 (the Ring3 size gate):
`--target user` packages the checked IR as a 32-byte-header `HKEX` image whose
code and literal text share the single 4 KiB read-only page, addressed only
through RIP-relative `LEA` so the loader may place it at `0x400000000000`, and
speaking the kernel's `int 0x80` ABI (probe `0`, unsigned report `2`, signed
report `4`, text report `3`, exit `1`, abort `99`). Code-page overflow (>4064
bytes), stack-page overflow (>4096 bytes of frames), a ninth report, over-long
or unprintable text and kernels (N4) all fail closed at build time.
`scripts/test_native_ring3.py` boots each corpus program in real BIOS QEMU at
CPL3 and requires the same report/exit events as the C/HKEX backend. Details and
limits: [N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md).

## 7c. N4 outcome

The same emitter answers §7's N4 item: `--target kernel` writes a complete
relocatable ELF64 object (`ET_REL`) that defines the global `kernel_main` the
existing `boot/kernel_entry.c` calls, with `.text`, an allocatable `.rodata`
holding every literal, a `.rela.text` of `R_X86_64_PC32` entries (addend `-4`)
onto that pool, a properly ordered symbol table and an empty
`.note.GNU-stack`. Ring-0 conventions follow the C kernel exactly: the same
seven `serial_init` UART writes, `<print>` bytes through QEMU debugcon `0xe9`
and COM1 `0x3f8`, decimal printing with the same digits and newline, both fault
markers/statuses and the QEMU test-exit tail. `scripts/build_boot.py
--kernel-native` links it with the unmoved `boot/` runtime into the same Limine
ISO and `scripts/test_native_kernel.py` boots every kernel example, a mutated
source and both fault programs against the generated-C kernel, requiring
identical traces and statuses. The mapped framebuffer channel is refused on
this path rather than silently degraded. Details and limits:
[N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md).

---

## 8. N0 delivered in this change

`compiler/ir.py` lowers the **one** canonical parser output
(`compiler.language.parse`) into an immutable typed IR. It does not parse HTML,
does not emit C, and does not modify any existing compiler file, so it cannot
conflict with diagnostic or boot work.

| IR element | What it makes explicit |
| --- | --- |
| `ProgramIR` | target (`kernel`/`linux`/`user`), root form, entry statements, functions, `Privilege`, `Budget`, source SHA-256 |
| `FunctionIR` | name, typed parameters, return type, body, estimated steps |
| `Binding` | unique id, name, `TypeRef` (`u32/u64/i32/i64/bool` or `ArrayType(element, length)`), declaring scope, kind, position |
| `StmtIR` subclasses | `let`, `set`, `array`, `store`, `print` (text/value), `if/else`, `repeat`/`for` with index binding and first value, `while` with max, `break`, `continue`, `return`, `halt` code; each carries its enclosing scope chain and static work weight |
| `ExprIR` subclasses | literals, variable references (to a `Binding`), array loads (bounds rule + fault), calls (callee name, argument types), conversions (identity/zero-extend/sign-extend/truncate/bit reinterpret/unsigned wrap), unary, binary (wrap/fault/shift rules), comparisons, boolean ops (short-circuit), `not` |
| `Budget` | estimated output bytes/steps from the canonical estimator, plus the hard limits |

Semantics that the IR *records* rather than re-derives at emission time:

* unsigned arithmetic wraps modulo 2^width; signed arithmetic wraps on the
  two's-complement bit pattern (never C UB);
* `INT_MIN / -1 → INT_MIN`, `INT_MIN % -1 → 0`, any zero divisor faults;
* `shift >= width → 0`;
* literal constant indices are proven in range, dynamic indices are guarded,
  and both carry `FaultRule.ARRAY_BOUNDS`;
* no implicit conversion: every width/sign change is a `ConvertIR` with a rule;
* entry and function scopes are separate; a `<let>` initializer cannot see its
  own new binding; shadowing produces distinct bindings referenced by identity;
* target privileges (ring, ABI, allowed I/O, Ring3 report budget and text
  limit) are data on the program, not comments in an emitter.

Parity evidence in `tests/test_typed_ir.py`:

* every checked expression site in 24 example files is compared against the C
  checker's own `expression()` verdict (types must be equal);
* scope invariants: every reference resolves to the nearest enclosing
  declaration, entry/function scopes never mix;
* a test-only reference evaluator reproduces the stdout that the repository's
  Linux/QEMU acceptance scripts recorded for 17 example programs, plus the two
  fault markers and signed division wrap;
* if a host `gcc` exists (CI), the same 17 programs are additionally compiled
  by the unchanged C backend and executed, and stdout is compared to both the
  recorded expectation and the IR evaluator;
* invalid sources are rejected by both front ends; target rules (program root
  vs kernel, halt code placement, final Ring3 print) agree.

Both expression checkers now count calls per source statement and share the
call depth and function cost calculation. IR budgets include nested calls,
bounded guard evaluations and the more expensive branch. The entry limit is
20,000 steps. See `tests/test_branch_bounds.py` for exact costs, including
`choose(0)` at 12,803 function steps in `examples/branch-budget.html`.

N0 itself emits no code. The native
artifacts came later — a Linux process image in N2
([N2_NATIVE_BACKEND.md](N2_NATIVE_BACKEND.md)), a Ring3 HKEX page in N3
([N3_NATIVE_BACKEND.md](N3_NATIVE_BACKEND.md)) and a relocatable kernel object in
N4 ([N4_NATIVE_BACKEND.md](N4_NATIVE_BACKEND.md)).

---

## 9. Open questions for the owner

1. Is a Rust toolchain acceptable in the build and CI (Cranelift path), or
   should the compiler stay Python-only until N3?
2. Is a second ISA (AArch64) a near-term goal? If not, an x86-64-only emitter
   is not a limitation.
3. Is the browser-hosted direct backend (N5) a product requirement or an
   experiment? It changes the weight given to browser portability in §6.
4. When N2 measures the direct emitter, which ratio against `gcc -O2` output is
   acceptable for shipping, and does the 4 KiB Ring3 page remain fixed?
5. Given limited CI minutes (QEMU jobs are expensive), should the direct
   backend's differential suite run on every PR or on a label/dispatch?

---

## 10. Sources

Repository facts: `compiler/language.py`, `compiler/htmlk.py`,
`compiler/function_codegen.py`, `compiler/numeric_types.py`,
`scripts/build_html_user_image.py`, `scripts/build_boot.py`,
`docs/STATUS.md`, `docs/VALIDATION.md`, `docs/PERFORMANCE.md`,
`docs/M2_TCC_NATIVE_PROOF.md`, `docs/M2_BROWSER_COMPILER_C.md`,
`docs/LANGUAGE_HUMAN_AGENT.md`, `CODEMAP.md`.

Upstream references:

* LLVM — compiling to object code:
  <https://llvm.org/docs/tutorial/MyFirstLanguageFrontend/LangImpl08.html>
* LLVM — IR backwards compatibility:
  <https://llvm.org/docs/DeveloperPolicy.html#ir-backwards-compatibility>
* LLVM license (Apache-2.0 with LLVM exceptions): <https://llvm.org/LICENSE.txt>
* LLVM build footprint: <https://www.linuxfromscratch.org/blfs/view/12.2/general/llvm.html>
* libLLVM package size (Debian 13 amd64): <https://openfactory.tech/packages/debian-13/libllvm18>
* Cranelift overview and targets: <https://cranelift.dev/>
* Cranelift README (ABIs, targets, benchmark summary):
  <https://github.com/bytecodealliance/wasmtime/blob/main/cranelift/README.md>
* Cranelift object emission: <https://docs.rs/cranelift-object/latest/cranelift_object/struct.ObjectModule.html>
* Cranelift license:
  <https://github.com/bytecodealliance/wasmtime/blob/main/cranelift/codegen/LICENSE>
* Wasmtime platform/tier support (cranelift/winch compiled to wasm):
  <https://docs.wasmtime.dev/stability-tiers.html>
* `cranelift-codegen` `no_std` support:
  <https://github.com/bytecodealliance/wasmtime/pull/9007>
* Wasmer wasm-runtime compile-time benchmark (LLVM vs Cranelift vs Dynasm):
  <https://blog.wasmer.io/benchmarking-webassembly-runtimes-18497ce0d76e>
* System V AMD64 psABI: <https://gitlab.com/x86-psABIs/x86-64-ABI>
* x86 instruction set reference (Intel SDM):
  <https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html>
* x86 encoder/decoder libraries usable as test oracles:
  iced-x86 (MIT) <https://github.com/icedland/iced>,
  asmjit (zlib) <https://github.com/asmjit/asmjit>,
  Capstone (BSD) <https://github.com/capstone-engine/capstone>,
  Keystone (GPLv2 — not suitable to embed in this repository)
  <https://github.com/keystone-engine/keystone>
* LLVM-in-browser sizes:
  <https://cdn.jsdelivr.net/npm/browsercc@0.1.1/README.md>,
  <https://www.npmjs.com/package/@live-codes/clang-wasm>,
  <https://github.com/cppstudio-io/wasm-clang-runtime>
