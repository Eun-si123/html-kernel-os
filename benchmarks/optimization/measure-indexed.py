"""Compare fixed trusted indexed-array ELF artifacts from two checkouts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).with_name("indexed-array.html")


def oracle():
    a = [0] * 16
    i, v, mask = 0, 20261214, (1 << 64) - 1
    for _ in range(1024):
        i = (i + 5) & 15
        a[i] = (a[i] + v) & mask
        v = ((a[i] ^ v) * 3 + 1) & mask
        a[(i + 1) & 15] = v
    return ("\n".join(map(str, [v, *a])) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def measure(before, after, samples):
    expected = oracle()
    results = {}
    report = {"scope": "whole-process CPU and wall time, includes startup and output",
              "source_sha256": sha(SOURCE.read_bytes()),
              "harness_sha256": sha(Path(__file__).read_bytes()),
              "oracle_sha256": sha(expected),
              "host": {"kernel": platform.release(), "python": platform.python_version(),
                       "affinity": sorted(os.sched_getaffinity(0)),
                       "load_before": os.getloadavg()},
              "samples_per_run": samples, "artifacts": results, "runs": []}
    with tempfile.TemporaryDirectory() as tmp:
        paths = {}
        for label, repo in (("before", before), ("after", after)):
            paths[label] = binary = Path(tmp) / label
            command = ("from pathlib import Path; import sys,json; "
                       "from compiler.native_x86 import compile_source; "
                       "x=compile_source(Path(sys.argv[1]).read_text()); "
                       "x.write(Path(sys.argv[2])); print(json.dumps({'text_bytes':len(x.text)}))")
            meta = json.loads(subprocess.check_output(
                [sys.executable, "-c", command, str(SOURCE), str(binary)],
                cwd=repo, timeout=30))
            results[label] = dict(meta, elf_bytes=binary.stat().st_size,
                                  elf_sha256=sha(binary.read_bytes()),
                                  revision=subprocess.check_output(
                                      ["git", "rev-parse", "HEAD"], cwd=repo,
                                      text=True).strip(),
                                  compiler_sha256=sha((repo/"compiler/native_x86.py").read_bytes()))
        def run(label):
            r = resource.getrusage(resource.RUSAGE_CHILDREN)
            start = time.perf_counter_ns()
            p = subprocess.run([str(paths[label])], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=10)
            wall = time.perf_counter_ns() - start
            s = resource.getrusage(resource.RUSAGE_CHILDREN)
            if (p.returncode, p.stdout, p.stderr) != (0, expected, b""):
                raise RuntimeError("output mismatch")
            return [wall, round((s.ru_utime+s.ru_stime-r.ru_utime-r.ru_stime)*1e9)]
        for label in paths:
            for _ in range(5):
                run(label)
        for label in ("before", "after", "after", "before"):
            values = [run(label) for _ in range(samples)]
            report["runs"].append({"condition": label, "samples_wall_cpu_ns": values,
                                  "median_wall_ns": statistics.median(v[0] for v in values),
                                  "median_cpu_ns": statistics.median(v[1] for v in values)})
    report["host"]["load_after"] = os.getloadavg()
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--before", type=Path, required=True)
    p.add_argument("--after", type=Path, default=ROOT)
    p.add_argument("--samples", type=int, default=201)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64" or not 3 <= args.samples <= 501:
        p.error("requires Linux x86-64 and 3..501 samples")
    if args.out.exists():
        p.error("output already exists")
    report = measure(args.before.resolve(), args.after.resolve(), args.samples)
    with args.out.open("x") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    print(report["artifacts"])
    for r in report["runs"]:
        print(r["condition"], r["median_wall_ns"], r["median_cpu_ns"])
