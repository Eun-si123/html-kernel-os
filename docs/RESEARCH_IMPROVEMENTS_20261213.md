# External research and one implemented delivery improvement — 2026-12-13

**Scope:** a research note plus one merged implementation. It is **not** a boot,
performance, security or compatibility result, and it does not change a
milestone or an acceptance gate. Every claim below names the source it came
from and, where it is about this repository, the checked revision
(`d979552`, 2026-12-13) and the command that shows it.

Two questions were researched, as Issue [#137](https://github.com/Eun-si123/html-kernel-os/issues/137)
and Issue [#104](https://github.com/Eun-si123/html-kernel-os/issues/104) frame them:

1. Unkernel / WebAssembly browser kernels and GitHub Pages delivery — how do
   they differ from this project's `site/` boot lab and pinned v86 build, and
   which of their properties are worth adopting?
2. Lightweight AOT compilers and AI-agent-friendly language design — what does
   the published evidence say would improve `compiler/native_x86.py` and HTMLK
   next?

Section 3 records the one change implemented from this research:
`scripts/verify_pages_delivery.py`, an automated check that the files GitHub
Pages serves are the files this repository commits, builds and attests. Section
4 lists the changes deliberately **not** made and why.

## 1. Sources consulted (read 2026-12-13)

| Source | What it establishes |
| --- | --- |
| [pithings/unkernel](https://github.com/pithings/unkernel), [docs.unkernel.dev](https://docs.unkernel.dev/) | Linux 7.x compiled to one wasm module with a real MMU; only user programs are emulated (aarch64 via `kwemu` in Zig); task switches use JSPI; hot code moves to a wasm JIT tier; disks in IndexedDB or OPFS; `snapshot()`/`encodeSnapshot()` save and restore a machine; a worker mode runs the kernel beside the page; several CPUs need a cross-origin isolated page. |
| [copy/v86](https://github.com/copy/v86) | Whole-machine x86 emulator: machine code is translated to WebAssembly at runtime; emulates CPU, PIC/PIT, VGA, PCI, IDE, NIC; upstream lists no 64-bit extensions and, since multicore, no SMP. |
| [speedyHKjournalist/v64](https://github.com/speedyHKjournalist/v64), [docs/x86-64.md](https://github.com/speedyHKjournalist/v64/blob/master/docs/x86-64.md) | The fork this repository pins in `site/vendor/`: `cpu_type: "x86_64"` adds long mode, NX, SYSCALL/SYSRET, CMPXCHG16B, 4-level paging and `extended_memory_size`; up to 8 cores take turns on one thread **or each run in its own Worker when the page is cross-origin isolated**; an x86-64 kernel boots through SeaBIOS from a disk or ISO; the virtual machine manager keeps disks in the browser and can suspend and resume a machine. |
| [MDN: Cross-Origin-Embedder-Policy](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Cross-Origin-Embedder-Policy) | COEP/COOP are the response headers that make a document cross-origin isolated; `require-corp` blocks cross-origin `no-cors` resources unless they carry CORP/CORS. |
| [gzuidhof/coi-serviceworker](https://github.com/gzuidhof/coi-serviceworker), [Tom Steiner, 2025-03-08](https://blog.tomayac.com/2025/03/08/setting-coop-coep-headers-on-static-hosting-like-github-pages/) | Headers set from a service worker are honoured, so static hosts that cannot send headers (GitHub Pages does not allow response-header configuration) can still be cross-origin isolated — at the cost of one extra reload on the first visit. |
| [aletheia-works/coi-serviceworker](https://github.com/aletheia-works/coi-serviceworker) | The scope rules that make the trick fragile: the worker controls only its own folder, every `Worker` script must live inside that scope, and cross-origin assets then need CORS/CORP. |
| [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) | 1 GB published site, 100 GB/month soft bandwidth, 10 builds/hour (not for a custom Actions workflow), deployment timeout 10 minutes. |
| [Copy-and-Patch Compilation (Xu & Kjolstad, 2021)](https://doi.org/10.1145/3485513), [arXiv 2011.13127](https://arxiv.org/abs/2011.13127) | Stitching pre-compiled binary stencils with holes patched per AST node gives near-LLVM-`-O0` code at negligible compile cost; stencil variants are how register allocation and constant operands are handled. |
| [Andrew Kelley: Zig blurs compile-time and run-time](https://andrewkelley.me/post/zig-programming-language-blurs-line-compile-time-run-time.html), [matklad: error codes for control flow](https://matklad.github.io/2025/11/06/error-codes-for-control-flow.html) | Compile-time-known values must be declared and are then fully evaluated or refused; error sets are type-tracked and diagnostics travel through a separate sink. |
| [COBOLAssist (arXiv 2604.03978)](https://arxiv.org/html/2604.03978) | Compiler-feedback self-repair lifted compilation success for GPT-4o from 41.8% to 95.9%, against 54.8% for refinement without compiler output. |
| [Generative Compilation (arXiv 2607.13921)](https://doi.org/10.48550/arxiv.2607.13921) | Post-generation compiler feedback cut the compiler-error rate from 65.9% to 20.7%, and on-the-fly feedback to 13.1%, over 14 model/dataset configurations. |
| [LSP diagnostics vs raw compiler output for repair](https://urn.kb.se/resolve?urn=urn%3Anbn%3Ase%3Alnu%3Adiva-147966) | On 59 translation units, structured LSP feedback added no statistically significant compilation gain over raw compiler output; it shifted cost from repair rounds to per-round latency. |
| [Good-Enough Structured Generation (JSON Schema study)](https://ivanyeelee.com/assets/pdf/good-enough-struct.pdf) | A verify-retry loop that carries the validator's exact error back reaches ~95% schema coverage where grammar-constrained decoding implementations collapse on real-world schemas; the constraint is feedback, not decoding. |

## 2. What the comparison showed

**F1 — Unkernel is not a delivery path for this project; it is a design
reference.** Unkernel compiles the kernel itself to wasm and emulates only user
code, so a BIOS + Limine + ISO image — what this repository actually builds and
what `scripts/test_boot.py` proves in QEMU — has nothing to run on there. Issue
#137 already decided against switching to Linux; nothing found here justifies
revisiting that. What transfers is the delivery vocabulary: session snapshots,
persistent disks, a worker-hosted machine, and explicit isolation requirements.

**F2 — The lab runs the guest CPU on the page's main thread.** `site/play.js`
and `site/live/live.js` call `new V86({...})` inline and never pass v64's
`worker` option, so emulated CPU work shares the thread that renders the page
and journals the serial log. The pinned build does contain a CPU Worker path
(`new Worker(cpu_worker_url || "build/cpu-worker.js")` in
`site/vendor/libv86.mjs`). Unkernel's worker mode is the same idea. Not
changed here because it needs a browser measurement to be worth anything.

**F3 — No cross-origin isolation, therefore no SharedArrayBuffer and no
multicore.** GitHub Pages does not allow response-header configuration, and the
deployed pages send neither COOP nor COEP (reported by the new check as
`headers.cross_origin_isolation`). The pinned build degrades quietly:
`site/vendor/libv86.mjs` falls back to `ArrayBuffer` where
`SharedArrayBuffer` is missing and carries a helper that names the reason a
page cannot run extra CPUs (`not cross-origin isolated`, `no
SharedArrayBuffer`). v64 states that extra cores work only when each runs in
its own Worker on a cross-origin isolated page. A service-worker header shim is
the only route on Pages, and it isolates every page in its scope and costs one
reload.

**F4 — Cache behaviour is a silent failure mode the site only half covers.**
Pages serves `cache-control: max-age=600` and cannot be configured. The site
versions its own CSS/JS with `?v=` tokens (`site/play.html`, `site/index.html`,
`site/live/index.html`), but the emulator binary, the BIOS images and the ISO
download links carry no token. The Boot Lab compares the guest's **serial
output** against the expected text, so a stale ISO is caught at boot; a stale
`v86.wasm` has nothing to compare it against, and would pair with a fresh
`libv86.mjs` for up to the cache lifetime.

**F5 — The attestation chain already exists on paper and was not enforced over
HTTP.** `html-kernel-live.json` pins the ISO's size and SHA-256 plus the kernel
and user source digests, and `compiler/manifest.json` pins every published
compiler file. Nothing compared the deployed bytes with those pins: the
workflow's `test -s` checks existence, not identity. Running the new check on
2026-12-13 shows the pins currently hold — the served ISO is
`dc3decf9…` for `4403200` bytes exactly as the manifest attests, both published
sources match their digests, every compiler file matches its manifest entry,
and the ISO carries the `CD001` volume descriptor at sector 16.

**F6 — The direct backend is behind GCC on the one recorded workload.** The
[compute baseline](../benchmarks/compute/README.md) records 22.02 ms direct
against 11.74 ms GCC on 50,000 calls of the fixed 64-round mixer, and names
stack spills, constant shift lowering and register allocation as the next
candidates. Copy-and-patch explains why a stencil/variant scheme buys both
speed and simplicity, but changing the emitter is a different task from this
one and `compiler/native_x86.py` is being edited by an open pull request
(#205).

**F7 — For an agent, compiler feedback is the lever, and the repository's own
evidence agrees.** The two studies above agree that the same model succeeds far
more often when it gets real compiler output; the LSP study says richer
structure is not what is missing. `docs/AGENT_MEMORY.md` (PR #209) records a
concrete HTMLK failure sequence — an array length of 101 against the limit of
64, a comparison stored in a `u64` let, a stray backslash — each already
producing a precise code, line, column and hint. The gap is not knowledge that
the compiler lacks; it is that limits and the boolean/number boundary are not
visible *before* the first attempt, and that a near-limit program gets one
error instead of its remaining headroom.

## 3. Implemented: `scripts/verify_pages_delivery.py`

Chosen because it is the item that is unambiguously valuable, verifiable
without a browser, and free of overlap with the code the four pull requests
open at the time were editing (#205 structs, #207 branch chains, #208 kernel
heap, #209 agent-memory note all touched `compiler/`, `boot/` or
`agent-evals/`); the two shared documentation files, `docs/README.md` and
`docs/STATUS.md`, merged cleanly when this branch was rebased onto `d22675f`.
It turns Issue #137's Pages checklist — relative paths,
wasm loading, cache refresh, mobile metadata — into a command that runs on
every build and against the live site.

```sh
# Before upload, against the assembled bundle (no network, CI-safe):
python3 scripts/verify_pages_delivery.py --artifact-dir public --json

# After deployment, against the real site:
python3 scripts/verify_pages_delivery.py --base https://eun-si123.github.io/html-kernel-os/ \
  --report-out build/pages-delivery.json
```

It reports a version-1 JSON document (`counts`, `findings`, `assets`) and exits
1 on any error, 2 on a usage problem. Error findings: a missing or non-HTML
entry page; a page without an encoding declaration, a viewport declaration or a
document language; a root-absolute reference; an asset that 404s; an asset
served with a media type its extension forbids (`v86.wasm` not
`application/wasm`); bytes that differ from the committed file (an error in
bundle mode, reported drift on the live site); a mismatch against the ISO
manifest or the compiler manifest; a non-ISO-9660 `.iso`; one path referenced
under two different cache tokens. It also follows the file names a served
script itself will fetch (`wasm_path`, BIOS, imported modules), because a typo
there fails only at boot. Warnings: an unversioned large emulator binary, a
missing `cache-control`, drift between the deployed build and the checkout.
Notes: the absent COOP/COEP headers, and unversioned ISOs, whose staleness the
page's serial-output comparison already exposes.

**Evidence obtained (2026-12-13, live site):** 0 errors, 2 warnings, 14 notes
across 44 checked assets in 67 requests, 3.2 s. The two warnings are
`vendor/v86.wasm` and `vendor/libv86.mjs` served without a cache token; the
notes are the eight ISO download links, the `(absent)` COOP/COEP pair, and
`compiler/manifest.repo_drift` for four compiler files, because the deployed
build predates this checkout (`d979552`). The same check over a local mirror of
the deployed bundle (`--artifact-dir` with `--repo`) reports 0 errors and 0
warnings across 44 assets, so bundle mode passes on a real complete bundle and
not only on the test fixtures. A green run is a **delivery** result only.

**Evidence NOT obtained:** no browser boot, no CPU execution, no mobile
rendering, no service-worker behaviour, no upload to Pages from this change.
The Pages workflow itself was not modified, because the connected GitHub app
cannot push `.github/workflows/`.

## 4. Not done here, and why

| Candidate | Blocked by |
| --- | --- |
| Add the bundle check to `pages.yml` before `upload-pages-artifact` | `.github/workflows/` push permission; the owner must add the step. Command is above and needs no network. |
| Version the emulator URLs (`wasm_path`, `bios.url`, `vga_bios.url` in `site/play.js` and `site/live/live.js`) with the pinned build id from `scripts/fetch_browser_assets.py`, plus a test that the token equals the pin | A wrong token breaks the live demo at boot, and no test in this repository boots v64; it needs one browser session to verify before shipping. |
| Cross-origin isolation through a service worker, to unlock `SharedArrayBuffer` and v64 multicore (F3) | Isolates every page in scope, requires CORS/CORP on anything cross-origin, costs a first-visit reload, and needs real-browser verification. Worth a separate experiment page first. |
| Worker-hosted CPU, suspend/resume of a boot session, IndexedDB disks (F2, F1) | Product changes needing browser measurement; snapshot support in the pinned build is unverified. |
| An expression-domain diagnostic with numeric `0/1` alternatives and a bounded bitset example (F7) | `compiler/diagnostics.py` and `compiler/language.py` are edited by open PRs #205/#207; boolean-to-integer conversion is a language-semantics decision the owner has not approved. |
| Register allocation / spill elimination in the direct emitter (F6) | `compiler/native_x86.py` is edited by PR #205; it deserves a before/after measurement in the existing harness, not a rider on another change. |

## 5. Reproduce

```sh
python3 -m unittest scripts.test_verify_pages_delivery -v
python3 scripts/verify_pages_delivery.py --artifact-dir public
python3 scripts/verify_pages_delivery.py --base https://eun-si123.github.io/html-kernel-os/ --json
curl -sI https://eun-si123.github.io/html-kernel-os/vendor/v86.wasm   # application/wasm, max-age=600
```
