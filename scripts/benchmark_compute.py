#!/usr/bin/env python3
"""Experimental function-only N5 baseline, with the same driver for all backends.

Fixed repository fixture only. Not a public HTMLK ABI or arbitrary code runner.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.htmlk import compile_html
from compiler.ir import Type, lower
from compiler.native_x86 import _CodeGen, compile_source

FIX = ROOT / 'benchmarks' / 'compute'
MASK = (1 << 64) - 1
FLAGS = ['-O2', '-Wall', '-Wextra', '-Werror', '-fno-lto']
RUST_FLAGS = ['--edition=2021', '--crate-type=lib', '--emit=obj', '-C', 'opt-level=2', '-C', 'panic=abort', '-D', 'warnings']


WORKLOADS = ("mix", "branch", "array", "calls", "compound", "phases", "dead-stores", "loop-constants", "invariant-prefix", "local-cse", "constant-branch", "dyn-array", "noninline", "stream")

#: Extra HTMLK functions emitted next to ``mix`` and covered by the extracted
#: region: the calls fixture's inlined helper and the non-inlined step helper.
WORKLOAD_HELPERS = {"calls": ("step",), "noninline": ("step",)}

#: The only runtime helper an extracted guarded kernel may reference: the
#: compiler's own array-bounds trap (stderr marker, exit 66). The guarded
#: dyn-array kernel declares it so the extraction still refuses every other
#: outside target (print, input, recursion depth, divide, data). The timing
#: driver only passes in-range seeds, so the trap path is never taken.
EXTERNAL_HELPERS = frozenset({"fault_array_bounds"})
WORKLOAD_EXTERNAL = {"dyn-array": ("fault_array_bounds",)}

WORKLOAD_DESCRIPTIONS = {
    "dyn-array": "fill 64 u64 slots, then 64 data-dependent indexed load/store rounds whose index carries a runtime bounds guard",
    "noninline": "64 calls per invocation to a two-statement helper the emitter keeps out of line (same arithmetic as calls, which is inlined)",
    "stream": "fill a 1024-byte bytes buffer, then 8 sequential byte-sum passes over it",
}
ROUNDS_PER_CALL = {"stream": 8}


def oracle(seed, calls, workload="mix"):
    if workload not in WORKLOADS:
        raise ValueError("unknown workload")
    v = seed
    for i in range(calls):
        v ^= i
        if workload == "array":
            a, b = v, v ^ 0x9e3779b97f4a7c15
            for _ in range(64):
                c = (a + b) & MASK
                d = c ^ (b >> 7)
                a = (3 * d) & MASK
                b = c ^ (a >> 11)
            v = a ^ b
        elif workload == "branch":
            for _ in range(64):
                v = ((v >> 1) ^ 0x9e3779b97f4a7c15) if v % 2 == 0 else (3*v+1) & MASK
        elif workload == "compound":
            for _ in range(64):
                if (v & 1 == 0 and v & 6 != 0) or v & 8 == 0:
                    v = (v >> 1) ^ 0x9e3779b97f4a7c15
                else:
                    v = (3*v+1) & MASK
        elif workload in ("phases", "dead-stores", "loop-constants", "constant-branch"):
            for _ in range(64):
                v = (3 * (v ^ (v >> 7)) + 1) & MASK
        elif workload == "invariant-prefix":
            bias = ((v ^ (v >> 17))*5 + 7) & MASK
            for _ in range(64):
                v = ((v ^ (v >> 7)) + bias) & MASK
        elif workload == "local-cse":
            for _ in range(64):
                v = (6 * (v ^ (v >> 7)) + 1) & MASK
        elif workload in ("calls", "noninline"):
            for _ in range(64):
                v = (3 * (v ^ (v >> 17)) + 0x9e3779b97f4a7c15) & MASK
        elif workload == "dyn-array":
            a = [0] * 64
            for k in range(64):
                a[k] = ((v ^ (v >> 17)) * 3 + k) & MASK
                v = (v * 5 + 1) & MASK
            j = v % 64
            for _ in range(64):
                t = a[j]
                v = (t ^ (t >> 7)) & MASK
                a[j] = (v + 1) & MASK
                j = (j + ((v & 7) + 1)) & MASK
                if j >= 64:
                    j -= 64
        elif workload == "stream":
            # Eight identical addition passes add sum(buf) eight times; the
            # reference keeps the per-call fill loop and multiplies once.
            buf = bytearray(1024)
            for k in range(1024):
                buf[k] = ((v ^ (v >> 7)) + k) & 0xFF
                v = (v * 5 + 1) & MASK
            v = ((sum(buf) * 8) ^ v) & MASK
        else:
            for _ in range(64):
                v = ((v ^ (v >> 30)) * 0xbf58476d1ce4e5b9) & MASK
                v = ((v ^ (v >> 27)) * 0x94d049bb133111eb) & MASK
                v = ((v ^ (v >> 31)) + 0x9e3779b97f4a7c15) & MASK
    return v


def command(args):
    return subprocess.run([str(a) for a in args], check=True, capture_output=True, timeout=90)


def function_bytes(source, *, helpers=(), external_helpers=()):
    """Extract the exact contiguous function region from the public Linux image.

    Refuse any reference outside the explicitly named function region, except a
    rel32 branch/call to one of the allowlisted terminating fault helpers named
    in ``external_helpers`` (``EXTERNAL_HELPERS``). Each declared helper must
    actually be referenced from the region; its displacement is resolved to
    the helper's real address in the emitted ELF so the bytes equal ``.text``.
    The timing driver only passes in-range values, so that path is never taken.
    Do not relocate absolute addresses, include entry code, or change ABI.
    """
    program = lower(source, target='linux')
    if tuple(fn.name for fn in program.functions) != ('mix', *helpers):
        raise ValueError('unexpected benchmark function group')
    fn = program.functions[0]
    if tuple(param.type for param in fn.params) != (Type.U64,) or fn.return_type != Type.U64:
        raise ValueError('expected u64 -> u64 function ABI')
    gen = _CodeGen(program)
    gen.run()
    asm = gen.asm
    start = asm._labels[gen._function_labels['mix']]
    end = min((asm._labels[label] for label in gen._helper_labels.values()), default=len(asm.code))
    if not 0 <= start < end <= len(asm.code):
        raise RuntimeError('unexpected function extent')
    allowed = set()
    for name in external_helpers:
        if name not in EXTERNAL_HELPERS:
            raise ValueError(f'external helper {name!r} is not allowlisted')
        if name not in gen._helper_labels:
            raise RuntimeError(f'external helper {name!r} is not emitted by this program')
        allowed.add(gen._helper_labels[name])
    used_external = set()
    for fix in asm._fixups:
        if start <= fix.offset < end:
            if fix.kind == 'rel32' and fix.label in allowed and fix.offset + 4 <= end:
                used_external.add(fix.label)
                continue
            if (fix.kind != 'rel32' or fix.label not in asm._labels
                    or not start <= asm._labels[fix.label] < end or fix.offset + 4 > end):
                raise RuntimeError('function depends on outside code or data')
    if used_external != allowed:
        raise RuntimeError('declared external helper is not referenced from the function')
    # Resolve a second generation for comparison; data fixups outside the
    # extracted range are irrelevant and are deliberately not copied.
    image = compile_source(source)
    if len(image.text) != len(asm.code):
        raise RuntimeError('native code extent mismatch')
    for fix in asm._fixups:
        if start <= fix.offset < end:
            value = asm._labels[fix.label] - (fix.offset + 4)
            asm.code[fix.offset:fix.offset+4] = value.to_bytes(4, 'little', signed=True)
    exact = image.text[start:end]
    if exact != bytes(asm.code[start:end]):
        raise RuntimeError('native function bytes do not match emitted ELF')
    return exact


def execute(binary, seed, calls, expected):
    result = command([binary, seed, calls])
    fields = result.stdout.split()
    if result.stderr or len(fields) != 3 or any(not field.isdigit() for field in fields):
        raise RuntimeError('invalid driver output')
    got, wall, cpu = map(int, fields)
    if got != expected or wall <= 0:
        raise RuntimeError('checksum or clock mismatch')
    return {'wall_ns': wall, 'cpu_ns': cpu}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(calls, trials, seed, include_refs=True, workload="mix"):
    if workload not in WORKLOADS:
        raise ValueError("unknown workload")
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        raise RuntimeError('requires x86-64 Linux')
    if not 1 <= calls <= 200000 or not 3 <= trials <= 31 or not 0 <= seed <= MASK:
        raise ValueError('invalid calls, trials or u64 seed')
    names = ['gcc', 'objcopy', 'g++', 'rustc'] if include_refs else ['gcc', 'objcopy']
    tools = {name: shutil.which(name) for name in names}
    if not all(tools.values()):
        raise RuntimeError('missing compiler')
    text = (FIX/f'{workload}.html').read_text(encoding='utf-8')
    helpers = WORKLOAD_HELPERS.get(workload, ())
    external = WORKLOAD_EXTERNAL.get(workload, ())
    exact = function_bytes(text, helpers=helpers, external_helpers=external)
    expected = oracle(seed, calls, workload)
    kinds = ['direct', 'gcc'] + (['g++', 'rustc'] if include_refs else [])
    samples = {kind: [] for kind in kinds}
    load_before = os.getloadavg()
    affinity = sorted(os.sched_getaffinity(0))
    with tempfile.TemporaryDirectory(prefix='htmlk-compute-') as temp:
        work = Path(temp)
        full = work/'original.elf'
        compile_source(text).write(full)
        original = command([full])
        if original.stderr or original.stdout != f'{oracle(20261212,1,workload)}\n'.encode():
            raise RuntimeError('original Linux ELF output differs from oracle')
        # GNU assembler only packages exact already-generated function bytes;
        # no HTMLK instruction is generated by it.
        asm = work/'mix.S'
        asm.write_text('.text\n.globl htmlk_fn_mix\n.type htmlk_fn_mix,@function\nhtmlk_fn_mix:\n'
                       + '.byte '+','.join(str(b) for b in exact)+'\n.size htmlk_fn_mix,.-htmlk_fn_mix\n.section .note.GNU-stack,"",@progbits\n')
        c = work/'mix.c'
        c.write_text(compile_html(text, target='linux'))
        objects = {kind: work/(kind+'.o') for kind in kinds}
        command([tools['gcc'], '-c', asm, '-o', objects['direct']])
        dumped = work/'direct.text'
        command([tools['objcopy'], '--dump-section', f'.text={dumped}', objects['direct']])
        if dumped.read_bytes() != exact:
            raise RuntimeError('object packaging changed function bytes')
        command([tools['gcc'], '-std=c11', *FLAGS, '-Dmain=htmlk_fixture_main', '-c', c, '-o', objects['gcc']])
        if include_refs:
            command([tools['g++'], '-std=c++20', *FLAGS, '-c', FIX/f'{workload}.cpp', '-o', objects['g++']])
            command([tools['rustc'], *RUST_FLAGS, FIX/f'{workload}.rs', '-o', objects['rustc']])
        driver = work/'driver.o'
        command([tools['gcc'], '-std=c11', *FLAGS, '-c', FIX/'driver.c', '-o', driver])
        binaries = {kind:work/kind for kind in kinds}
        for kind in kinds:
            command([tools['gcc'], driver, objects[kind], '-o', binaries[kind]])
            for edge in (0, MASK, seed):
                execute(binaries[kind], edge, 17, oracle(edge,17,workload))
            execute(binaries[kind], seed, calls, expected)
        for index in range(trials):
            order = kinds.copy() if index % 2 == 0 else kinds[::-1]
            for kind in order:
                samples[kind].append(execute(binaries[kind], seed, calls, expected))
    def optional(path):
        try: return Path(path).read_text().strip()
        except OSError: return None
    cpuinfo = Path('/proc/cpuinfo').read_text().splitlines()
    cpu_base = f'/sys/devices/system/cpu/cpu{affinity[0]}/cpufreq/'
    files = [Path(__file__), FIX/f'{workload}.html', *([FIX/f'{workload}.cpp', FIX/f'{workload}.rs'] if include_refs else []), FIX/'driver.c', *sorted((ROOT/'compiler').glob('*.py'))]
    return {'schema':1,'scope':'same native driver, timed function calls only; no process startup or printing',
            'base':command(['git','-C',ROOT,'rev-parse','HEAD']).stdout.decode().strip(),
            'host':{'cpu':next((l.split(':',1)[1].strip() for l in cpuinfo if l.startswith('model name')),None),
                    'microcode':next((l.split(':',1)[1].strip() for l in cpuinfo if l.startswith('microcode')),None),
                    'kernel':platform.release(),'python':platform.python_version(),'affinity':affinity,
                    'governor':optional(cpu_base+'scaling_governor'),'min_khz':optional(cpu_base+'scaling_min_freq'),
                    'max_khz':optional(cpu_base+'scaling_max_freq'),'load_before':load_before,'load_after':os.getloadavg()},
            'flags':{'gcc': ['-std=c11', *FLAGS, '-Dmain=htmlk_fixture_main'], 'driver':['-std=c11', *FLAGS], 'g++':['-std=c++20', *FLAGS], 'rustc':RUST_FLAGS},
            'tools':{k:command([v,'--version']).stdout.decode().splitlines()[0] for k,v in tools.items()},
            'source_sha256':{str(f.relative_to(ROOT)):sha(f.read_bytes()) for f in files},
            'native_function_bytes':len(exact),'native_function_sha256':sha(exact),
            'workload':workload,'seed':seed,'calls':calls,'rounds_per_call':ROUNDS_PER_CALL.get(workload,64),'trials':trials,'checksum':expected,
            'workload_description':WORKLOAD_DESCRIPTIONS.get(workload),'external_helpers':list(external),
            'order':'successive trials alternate forward and reversed backend order; an even trial count gives complete ABBA blocks',
            'backends':{k:{'samples':v, 'median_wall_ns':statistics.median(x['wall_ns'] for x in v), 'median_cpu_ns':statistics.median(x['cpu_ns'] for x in v)} for k,v in samples.items()}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--calls',type=int,default=50000)
    parser.add_argument('--trials',type=int,default=9)
    parser.add_argument('--seed',type=int,default=20261212)
    parser.add_argument('--htmlk-only',action='store_true')
    parser.add_argument('--workload', choices=WORKLOADS, default='mix')
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists(): parser.error('output already exists')
    report=run(args.calls,args.trials,args.seed,not args.htmlk_only,args.workload)
    with args.out.open('x') as f: json.dump(report,f,indent=2); f.write('\n')
    for k,v in report['backends'].items():
        print(f"{k}: wall {v['median_wall_ns']/1e6:.3f} ms; CPU {v['median_cpu_ns']/1e6:.3f} ms")


if __name__=='__main__': main()
