# HTMLK application examples

Small, real programs written in the existing HTMLK language and run by the
Linux x86-64 backend. They add no language feature: each one streams its
input, keeps only static buffers, prints a fixed summary a script can check,
and is pinned to an independent Python oracle in the test suite.

| Program | What it shows | Oracle test |
| --- | --- | --- |
| [csv_stats.html](csv_stats.html) | Streaming CSV column statistics over stdin: a 4096-byte line buffer, `<read mode="line">` with `eof=`/`truncated=`, a `<struct>` returned from a function, `parse_u64_range` from `@stdlib/text.html`, an optional numeric argument through `<input arg="1" ok="has">`, and exit codes 0, 1 and 2 | [tests/test_apps_csv_stats.py](../../tests/test_apps_csv_stats.py) |
| [logstats.html](logstats.html) | Streaming CSV/log analyzer with a strict 5-field schema, a 64-service table, a 371-bucket latency histogram and exit codes 0/2/3/64 | [tests/test_logstats_app.py](../../tests/test_logstats_app.py) |
| [ppm_gray.html](ppm_gray.html) | Binary P6 PPM on stdin to grey P5 PGM on stdout: 4096-pixel chunks over static buffers, `#` comments and CRLF header lines, a 255-byte header-line cap, exit codes 0/1/2 | [tests/test_apps_ppm_gray.py](../../tests/test_apps_ppm_gray.py) |
| [ppm_filter.html](ppm_filter.html) | Streaming P6 PPM filter (grayscale, invert, hflip, 3x3 box blur) one row at a time through fixed row buffers: header cap, CRLF and lone-CR terminators, exit codes 0/2/3/64/65 | [tests/test_ppm_filter_app.py](../../tests/test_ppm_filter_app.py) |
| [raycast.html](raycast.html) | Fixed-point Q16.16 ray caster: one 160x90 scene (checkerboard plane, three spheres, one directional light, hard shadows) rendered with i64 arithmetic to a 43,214-byte P6 PPM, no arguments | [tests/test_apps_raycast.py](../../tests/test_apps_raycast.py) |

## csv_stats — column statistics over stdin

### Build and run

From the repository root on x86-64 Linux:

```sh
printf 'name,amount\nalice,120\nbob,30\ncarol,50\n' | python3 scripts/htmlk.py run --native examples/apps/csv_stats.html
printf 'name,amount\nalice,120\nbob,30\ncarol,50\n' | python3 scripts/htmlk.py run --native examples/apps/csv_stats.html 1
python3 scripts/htmlk.py build --native examples/apps/csv_stats.html --out /tmp/csv_stats
/tmp/csv_stats < some.csv
```

The first command prints one `name=value` per line:

```text
rows=3
good=3
bad=0
cut=0
sum=200
min=30
max=120
mean=66
```

The second command selects column 1 (`id`-style data) and prints
`rows=3 good=0 bad=3 cut=0 sum=0 min=0 max=0` with `bad line 2` through
`bad line 4` on stderr, exiting 1.

### csv_stats contract

- `csv_stats [column] < file.csv`. The column is 1-based and defaults to 2;
  an argument that is not a decimal u64 keeps the default; column 0 prints
  `usage: csv_stats [column] < file.csv` on stderr and exits 2.
- Line 1 is a header and is skipped. Fields are separated by `,` with no
  quoting, and the requested field must exist, be one or more ASCII digits
  (`0`-`9`, no sign or space, leading zeros allowed) and fit in u64.
- A line longer than the 4096-byte line buffer is cut: it counts as both
  `cut` and `bad` and its column is never parsed.
- stdout is `rows=`, `good=`, `bad=`, `cut=`, `sum=`, `min=`, `max=` in that
  order, plus `mean=` (floor of `sum / good`) when at least one row was good.
  `sum` is u64 arithmetic and wraps past 18446744073709551615.
- stderr names the first three bad rows as `bad line N`, counting the header
  as line 1.
- Exit status is 0 when `bad` is 0, 1 when `bad` is greater than 0, and 2 for
  the usage error.

Measured on 2027-01-03 on an x86-64 Linux VM with the native backend, on a
47.3 MB, 1,000,000-row mixed file (2% non-numeric, 1% empty, 1% past u64):
115.9-116.7 ms wall per run, child utime 0.11 s, 84-88 KiB resident peak for
the running binary (sampled `VmHWM`), and a 3,632-byte ELF binary. The same
input gave `rows=1000000 good=960005 bad=39995 cut=0 sum=48016516743
min=0 max=100000 mean=50016` with `bad line 25`, `bad line 26` and
`bad line 29` on stderr, which is what the Python oracle computes too.
`os.wait4` reports `ru_maxrss` 8,192 KiB for the same run because the
launcher's fork high-water mark carries into the child's rusage.

### Tests

```sh
python3 -m unittest tests.test_apps_csv_stats -v
```

[The test module](../../tests/test_apps_csv_stats.py) recomputes line
splitting, field splitting, the u64 number rule, the wrapped sum and the
exit status in Python, then compares stdout, stderr and exit status byte for
byte against the native build for header-only and empty input, CRLF and
unterminated lines, non-numeric and empty fields, short lines, a column past
the last field, u64 max and max plus one, leading zeros, trailing commas,
every column-argument shape, 4096- and 4097-byte lines, more than three bad
rows and a deterministic 20,000-row mixed file. When gcc is present the
generated-C Linux build is compared with the native one; on a non-x86-64 or
non-Linux host the execution cases are skipped. The saved file is also
checked with `htmlk check`, `htmlk fmt --check` and `htmlk run --native`.

## logstats — a streaming CSV/log analyzer in HTMLK

[`logstats.html`](./logstats.html) is HTMLK's first real application: a streaming CSV/log analyzer written entirely in HTMLK with **no compiler or stdlib changes**. It reads `timestamp,level,service,latency_ms,status` lines from stdin, keeps only static tables (about 37 KiB of buffers and arrays; memory does not grow with the input), and prints a deterministic summary plus per-service totals in first-seen order.

### Usage

```sh
python3 scripts/htmlk.py check examples/apps/logstats.html --json
python3 scripts/htmlk.py fmt --check examples/apps/logstats.html
python3 scripts/htmlk.py build examples/apps/logstats.html --native --out /tmp/logstats
/tmp/logstats <max_bad> < input.csv
```

`max_bad` (argv[1]) is the allowed number of `malformed + truncated` lines. It is parsed by Linux `<input type="u64" arg="1" ok="has">`: surrounding ASCII whitespace is ignored, the token must otherwise be an unsigned decimal integer that fits in u64 (no `+`/`-` sign), and any later argv entry is not inspected (G1). Missing, non-numeric or out-of-range `argv[1]` all produce the same usage error and exit 64.

### Input schema

- The stream is stdin; one line is one record. LF or CRLF ends a line. A lone CR is content, not a line terminator.
- An optional header is recognized **only** when the first physical line is exactly `timestamp,level,service,latency_ms,status` (41 bytes). The same text later is just a malformed data row.
- A data row is **strict CSV**: exactly 5 comma-separated fields, no quotes, no escaping and no trimming. Anything else is `malformed`.
- Each line is classified exclusively, in this order: header (first line only) → `truncated` (content over 4096 bytes; never parsed) → `blank` (empty or only space/tab) → `malformed` → `valid`.
- Invariants: `rows = valid + blank + malformed + truncated` (header excluded) and `bad = malformed + truncated`. A row is fully validated before any counter or service entry is updated, so a malformed or truncated row never inserts a service name.

| # | Field | Valid when |
| --- | --- | --- |
| 1 | `timestamp` | 1..20 ASCII digits, fits in u64 (leading zeros allowed) |
| 2 | `level` | exactly `DEBUG`, `INFO`, `WARN` or `ERROR` (case-sensitive) |
| 3 | `service` | 1..32 bytes from `A-Za-z0-9_.-`; at most 64 distinct names, kept in first-seen order |
| 4 | `latency_ms` | 1..20 ASCII digits, fits in u64, value ≤ 86,400,000 (24 h) |
| 5 | `status` | exactly 3 ASCII digits, value 100..599 |

Derived values: `lat_sum_ms` uses saturating u64 addition; `lat_avg_us` is the mean in integer microseconds rounded down; latency percentiles are the **upper bounds of 371 fixed buckets** (`0..99` width 10 ms, `100..189` width 100 ms, `190..279` width 1 s, `280..369` width 10 s, and one overflow bucket), which is why the keys say `_bucket_ms`. They are deterministic approximations, not exact order statistics. Service lines print in first appearance order; there is no sorting.

### Output and exit codes

The summary prints fixed `key=value` lines (`logstats v1`, `header`, `rows`, `valid`, `blank`, `malformed`, `truncated`, `bad`, `level_*`, `status_*`, `lat_*`, `services`), followed by one `svc=<name> req=<n> err5xx=<n> err4xx=<n> sum_ms=<n>` line per distinct service.

| Exit | Meaning | stdout | stderr |
| ---: | --- | --- | --- |
| 0 | success, `bad <= max_bad` | full summary | empty |
| 2 | `bad > max_bad` | full summary (flushed first) | `logstats: bad=<bad> limit=<limit>` |
| 3 | a 65th distinct service appears (processing stops immediately) | empty | `logstats: too many distinct services (max 64)` |
| 64 | missing or invalid `argv[1]` | empty | `usage: logstats <max_bad>` |

Runtime-only codes outside the normal contract: 66 `HTMLK_ARRAY_BOUNDS` (would mean an internal buffer bound was exceeded; the summary buffer holds the worst-case ~10.2 KiB in 16 KiB), 67 `HTMLK_INPUT_ERROR` (not reachable here because `eof=`/`truncated=` are supplied), and 1 for a failed stdout write.

### Reproduce

```sh
# Build the direct x86-64 ELF and run a hand-checked sample.
python3 scripts/htmlk.py build examples/apps/logstats.html --native --out /tmp/logstats
printf 'timestamp,level,service,latency_ms,status\n1735891200,INFO,auth,12,200\n1735891201,ERROR,billing-api,5000,503\n   \nbad\n' > /tmp/logstats-sample.csv
/tmp/logstats 1 < /tmp/logstats-sample.csv

# Generated C backend (needs gcc on PATH) gives byte-identical output.
python3 scripts/htmlk.py build examples/apps/logstats.html --out /tmp/logstats_c
/tmp/logstats_c 1 < /tmp/logstats-sample.csv

# Three-way contract tests: native vs generated C vs independent Python oracle.
python3 -m unittest tests.test_logstats_app tests.test_nested_structs -q

# Repository checks.
python3 scripts/check_docs.py
python3 .agents/check_standards.py .
python3 scripts/roadmap.py --check

# Reproduce the benchmark workloads (not committed; exact bytes, no RNG drift).
python3 tests/test_logstats_app.py --emit 778 250000 --header > /tmp/big_mix.csv
python3 tests/test_logstats_app.py --emit 777 500000 --header --no-mixed > /tmp/big_valid.csv
# big_mix.csv: 66,765,302 B sha256 ad511367272bddc7…  (250k mixed rows, cut lines, 64 KiB refills)
# big_valid.csv: 15,815,546 B sha256 e9bfe3a61d568bf5… (500k valid rows)
/tmp/logstats 1000000 < /tmp/big_mix.csv | sha256sum
```

### Limits

- 64 distinct services (the 65th exits 3), 4096-byte line cap (longer lines are counted as `truncated` and skipped), service names up to 32 bytes, latency 0..86,400,000 ms, summary output buffer 16 KiB (worst case ~10.2 KiB with 64 maximal service rows).
- Strict CSV only: no quoted fields, embedded commas/newlines, trimming, BOM handling or automatic log-format detection. One input stream per run; no multiple-file arguments or sorted top-N output.
- Linux target only: `<input>` and `<read>` are refused by `user`/`kernel` targets.
- Byte literals carry hand-counted `length=` values (there is no automatic literal-length inference); the oracle byte comparison in `tests/test_logstats_app.py` catches any drift.
- Measured on one x86-64 Linux host (AMD EPYC 9R45, gcc 14.2, Python 3.12, page cache warm, 15 alternating rounds after warmup): on `big_mix.csv` (`--native` median 146.5 ms, generated C `-O2` 163.1 ms, Python oracle 811.5 ms); on `big_valid.csv` (native 96.6 ms, C 73.3 ms, Python 1,575.3 ms). Max RSS: native 648–692 KB, generated C 1,440–1,512 KB, Python 10.2–10.5 MB — flat in input size for the compiled binaries. These are single-host observations, not a performance guarantee.

### Friction found by building a real app (G1–G7)

None of these blocked v1; all are recorded as evidence for later language/tooling work rather than compiler changes in this PR.

| ID | Gap observed | Workaround in `logstats.html` |
| --- | --- | --- |
| G1 | No argv strings/flags or argc count. `<input>` reads only one u64 per arg, and cannot distinguish missing from non-numeric or overflow (`ok=` folds all three to false). Extra argv entries cannot be detected. | One required positional `<input ... arg="1" ok="has">`; all three failures map to the same usage error and exit 64. `--help`/flags need a future `<arg>` or bytes-input capability. |
| G2 | `<print>` has no `offset=` (it prints from byte 0 only), so a service name stored in an arena cannot be printed directly. | Assemble the whole summary in an `out` buffer with `append_slice` and print it once with `length=opos newline="false"`. |
| G3 | No `str`/slice value type; functions cannot return `bytes`; struct fields/array elements cannot hold `bytes`. | Keep one `arena` bytes buffer and store `(off, len)` u64 fields in the service struct; compare and copy with the 6-argument `bytes_eq`/`append_slice` helpers. |
| G4 | No map/set or dynamic string table. | Hand-written FNV-1a 32-bit hash with a 128-slot open-addressing `Svc[128]` struct array, a 4096-byte name arena and an explicit 64-service cap (exit 3). |
| G5 | No float/decimal type (`f64` is rejected). | Average is an integer microsecond floor; percentiles are reported as bucket upper bounds with `_bucket_ms` in the key name. |
| G6 | `bool` cannot be printed by `<print value=...>` (HK202-class rejection). | `header` is kept as a u64 counter (0/1) instead of a bool. |
| G7 | Struct array elements cannot be passed to functions (scalar `u64[]` reference parameters exist, but functions also cannot access caller globals). | Service-table probing/updating stays in `<main>` with direct `svc[slot].field` assignments; only scalar helpers (`hash32`, `svc_byte_ok`, `bucket_upper`, `put_kv`) are functions. |
