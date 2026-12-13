#!/usr/bin/env python3
"""Native whole-program benchmarks: fixed trusted programs, not CPU throughput."""
from __future__ import annotations

import argparse
from bisect import bisect_left
import zlib
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.htmlk import compile_html
from compiler.native_x86 import compile_source
from tests.test_algorithm_examples import (
    SEED, draws, fibonacci_lines, output, pi_lines, rule30_lines, xoshiro_lines,
)

from tests.test_bitset_rle_examples import sieve_cases, rle_cases
from tests.test_tiny_cpu_example import DEFAULT as CPU_DEFAULT, reference as cpu_reference

FLAGS = {"gcc": ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror"],
         "g++": ["-std=c++20", "-O2", "-Wall", "-Wextra", "-Werror"],
         "rustc": ["--edition=2021", "-C", "opt-level=2", "-D", "warnings"]}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_output(result, expected):
    if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
        raise RuntimeError("benchmark output or exit status differs from independent oracle")


def stats(values):
    return {"median_ns": statistics.median(values), "min_ns": min(values),
            "max_ns": max(values), "samples_ns": values}


def cases():
    values = draws(SEED)
    items = sorted([9, 0, 5, 3, 5, 2**64-1, 2, 1])
    queries = [0, 5, 6, 2**64-1]
    indices = [bisect_left(items, q) if q in items else len(items) for q in queries]
    return {"fibonacci": output(fibonacci_lines()), "rule30": output(rule30_lines()),
            "xoshiro256": output(xoshiro_lines(SEED, values)), "monte-carlo-pi": output(pi_lines(values)),
            "crc32": output([zlib.crc32(b"123456789")]),
            "sort-search": output(items + indices),
            "bitset-sieve": list(sieve_cases())[-1][2],
            "rle-roundtrip": next(rle_cases())[2],
            "tiny-cpu": output(cpu_reference(CPU_DEFAULT))}


def timed(action):
    start = time.perf_counter_ns()
    action()
    return time.perf_counter_ns() - start


def build(kind, text, work, binary, tools):
    if kind == "direct":
        image = compile_source(text)
        image.write(binary)
        return len(image.text)
    else:
        if kind == "gcc":
            src = work / "generated.c"
            src.write_text(compile_html(text, target="linux"), encoding="utf-8")
        else:
            src = ROOT / "benchmarks" / ("monte_carlo.cpp" if kind == "g++" else "monte_carlo.rs")
        subprocess.run([tools[kind], *FLAGS[kind], str(src), "-o", str(binary)],
                       check=True, capture_output=True, timeout=90)


def read_optional(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def run(builds, runs, seed, include_refs=True):
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError("requires x86-64 Linux")
    import resource

    if not 1 <= builds <= 20 or not 3 <= runs <= 200:
        raise ValueError("builds must be 1..20 and runs 3..200")
    names = ["gcc", "g++", "rustc"] if include_refs else ["gcc"]
    tools = {name: shutil.which(name) for name in names}
    if not all(tools.values()):
        raise RuntimeError("required compilers unavailable: " + str([k for k,v in tools.items() if not v]))
    rng = random.Random(seed)
    cpu = read_optional('/proc/cpuinfo') or ''
    cpu_model = next((line.split(':', 1)[1].strip() for line in cpu.splitlines() if line.startswith('model name')), None)
    microcode = next((line.split(':', 1)[1].strip() for line in cpu.splitlines() if line.startswith('microcode')), None)
    affinity = sorted(os.sched_getaffinity(0))
    cpu_base = f'/sys/devices/system/cpu/cpu{affinity[0]}/cpufreq/'
    report = {"schema": 2, "scope": "whole-process wall latency and child CPU; includes startup and output; not CPU throughput",
              "head": subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
              "harness_sha256": digest(Path(__file__).read_bytes()),
              "source_hashes": {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in [*sorted((ROOT/'compiler').glob('*.py')), ROOT/'tests/test_algorithm_examples.py', ROOT/'tests/test_bitset_rle_examples.py', ROOT/'tests/test_tiny_cpu_example.py', ROOT/'benchmarks/monte_carlo.cpp', ROOT/'benchmarks/monte_carlo.rs']},
              "host": {"cpu": cpu_model, "kernel": platform.release(), "python": platform.python_version(),
                       "microcode": microcode, "affinity": affinity, "governor": read_optional(cpu_base+'scaling_governor'),
                       "scaling_min_khz": read_optional(cpu_base+'scaling_min_freq'),
                       "scaling_max_khz": read_optional(cpu_base+'scaling_max_freq'),
                       "load_before": list(os.getloadavg())},
              "tools": {name: subprocess.check_output([path,'--version'],text=True).splitlines()[0] for name,path in tools.items()},
              "flags": {name: FLAGS[name] for name in names}, "seed":seed, "builds":builds,"runs":runs,
              "warmups":3,"cases":{}}
    with tempfile.TemporaryDirectory(prefix='htmlk-benchmark-') as directory:
        work = Path(directory)
        for name, expected in cases().items():
            source = ROOT/'examples'/'algorithms'/f'{name}.html'
            text = source.read_text(encoding='utf-8')
            kinds = ['direct','gcc'] + (['g++','rustc'] if include_refs and name=='monte-carlo-pi' else [])
            binaries = {k:work/f'{name}-{k}' for k in kinds}
            build_times = {k:[] for k in kinds}
            run_times = {k:[] for k in kinds}
            cpu_times = {k:[] for k in kinds}
            text_sizes = []
            def execute(k):
                result = subprocess.run([str(binaries[k])],stdin=subprocess.DEVNULL,capture_output=True,timeout=20)
                check_output(result,expected)
            for _ in range(builds):
                order = kinds.copy(); rng.shuffle(order)
                for k in order:
                    start = time.perf_counter_ns()
                    text_size = build(k, text, work, binaries[k], tools)
                    build_times[k].append(time.perf_counter_ns() - start)
                    if k == 'direct':
                        text_sizes.append(text_size)
                    execute(k)
            for _ in range(3):
                for k in kinds:
                    execute(k)
            for _ in range(runs):
                order = kinds.copy(); rng.shuffle(order)
                for k in order:
                    before = resource.getrusage(resource.RUSAGE_CHILDREN)
                    run_times[k].append(timed(lambda:execute(k)))
                    after = resource.getrusage(resource.RUSAGE_CHILDREN)
                    cpu_times[k].append(round(((after.ru_utime - before.ru_utime)
                                               + (after.ru_stime - before.ru_stime)) * 1e9))
            if len(set(text_sizes)) != 1:
                raise RuntimeError("nondeterministic native text size")
            report['cases'][name] = {'source_sha256':digest(source.read_bytes()),'oracle_stdout_sha256':digest(expected),
                'backends':{k:{'artifact_bytes':binaries[k].stat().st_size,'build':stats(build_times[k]),'run':stats(run_times[k]),'child_cpu':stats(cpu_times[k]),
                               **({'text_bytes':text_sizes[0]} if k == 'direct' else {})} for k in kinds}}
    report['host']['load_after'] = list(os.getloadavg())
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--builds',type=int,default=5)
    parser.add_argument('--runs',type=int,default=31)
    parser.add_argument('--seed',type=int,default=118)
    parser.add_argument('--htmlk-only',action='store_true',help='omit independent C++/Rust reference programs')
    parser.add_argument('--out',type=Path,required=True,help='new JSON report, never overwrite')
    args=parser.parse_args()
    if args.out.exists():
        parser.error('output already exists')
    result=run(args.builds,args.runs,args.seed,not args.htmlk_only)
    with args.out.open('x',encoding='utf-8') as file:
        json.dump(result,file,indent=2); file.write('\n')
    for name, case in result['cases'].items():
        for kind, row in case['backends'].items():
            print(f"{name:16} {kind:7} build={row['build']['median_ns']/1e6:9.3f} ms run={row['run']['median_ns']/1e6:7.3f} ms size={row['artifact_bytes']} B")


if __name__=='__main__':
    main()
