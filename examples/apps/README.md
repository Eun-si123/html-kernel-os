# HTMLK application examples

Small, real programs written in the existing HTMLK language and run by the
Linux x86-64 backend. They add no language feature: each one streams its
input, prints a fixed summary a script can check, and is pinned to an
independent Python oracle in [the test suite](../../tests/test_apps_csv_stats.py).

| Program | What it shows | Reference result |
| --- | --- | --- |
| [csv_stats.html](csv_stats.html) | Streaming CSV column statistics over stdin: a 4096-byte line buffer, `<read mode="line">` with `eof=`/`truncated=`, a `<struct>` returned from a function, `parse_u64_range` from `@stdlib/text.html`, an optional numeric argument through `<input arg="1" ok="has">`, and exit codes 0, 1 and 2 | `name,amount` / `alice,120` / `bob,30` / `carol,50` prints `rows=3 good=3 bad=0 cut=0 sum=200 min=30 max=120 mean=66` and exits 0 |

## Build and run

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

## csv_stats contract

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

## Tests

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
