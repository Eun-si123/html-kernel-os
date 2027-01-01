#!/usr/bin/env python3
"""Whole-program Linux benchmark harness for the fixed fixtures under benchmarks/linux/.

Every program is validated byte-for-byte against an independent Python oracle
before any timing, then measured as a whole process (startup, input and output
included). Reference columns are built with GCC, G++ and rustc when those
compilers exist; otherwise they are reported as unavailable. This is a
descriptive same-host measurement tool, not a CI timing gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.htmlk import compile_html
from compiler.native_x86 import compile_source

FIX = ROOT / "benchmarks" / "linux"
WORKLOADS = ("bytes-upper-loop", "fizzbuzz", "wordcount", "sieve", "tiny-cpu")
REFERENCE_KINDS = ("gcc", "g++", "rustc")
GCC_FLAGS = ["-std=c11", "-O2", "-static", "-Wall", "-Wextra"]
GXX_FLAGS = ["-std=c++20", "-O2", "-Wall", "-Wextra", "-Werror"]
RUSTC_FLAGS = ["--edition=2021", "-C", "opt-level=2", "-D", "warnings"]
TOOL_NAMES = {"gcc": "gcc", "g++": "g++", "rustc": "rustc"}
REFERENCE_EXT = {"g++": ".cpp", "rustc": ".rs"}
DEFAULT_WORDCOUNT_BYTES = 22 * 1024 * 1024
MIN_WORDCOUNT_BYTES = 1024
MAX_WORDCOUNT_BYTES = 64 * 1024 * 1024
DEFAULT_SIEVE_N = 100_000_000
MIN_SIEVE_N = 2
MAX_SIEVE_N = 100_000_000
DEFAULT_TINY_CPU_LIMIT = 5_000_000
MIN_TINY_CPU_LIMIT = 1
MAX_TINY_CPU_LIMIT = 10_000_000
# The guest program of benchmarks/linux/tiny-cpu.html: sums 1..limit into memory
# cell 0 with four instructions per iteration after a four-instruction preamble.
TINY_CPU_CODE = (4352, 4097, 4865, 16911, 8448, 12848, 8240, 25092, 20736, 0)
MIN_TRIALS, MAX_TRIALS = 3, 51
MAX_WARMUPS = 10
MIN_TIMEOUT_S, MAX_TIMEOUT_S = 1, 120
COMPILE_TIMEOUT_S = 120
MASK64 = (1 << 64) - 1
WORDS = (
    b"alpha", b"beta", b"gamma", b"delta", b"epsilon", b"zeta", b"eta", b"theta",
    b"iota", b"kappa", b"lambda", b"mu", b"nu", b"xi", b"omicron", b"pi",
    b"rho", b"sigma", b"tau", b"upsilon",
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def wordcount_text(size: int) -> bytes:
    """Deterministic stdin for wordcount: 20 cycling Greek words, newline every 12 words."""
    if isinstance(size, bool) or not isinstance(size, int) or not MIN_WORDCOUNT_BYTES <= size <= MAX_WORDCOUNT_BYTES:
        raise ValueError(f"wordcount input size must be an integer in [{MIN_WORDCOUNT_BYTES}, {MAX_WORDCOUNT_BYTES}]")
    out = bytearray()
    index = 0
    while len(out) < size:
        out += WORDS[index % len(WORDS)]
        index += 1
        out += b"\n" if index % 12 == 0 else b" "
    return bytes(out[:size])


def sieve_input(n: int) -> bytes:
    """Deterministic stdin for sieve: the decimal limit n followed by a newline."""
    if isinstance(n, bool) or not isinstance(n, int) or not MIN_SIEVE_N <= n <= MAX_SIEVE_N:
        raise ValueError(f"sieve n must be an integer in [{MIN_SIEVE_N}, {MAX_SIEVE_N}]")
    return f"{n}\n".encode("ascii")


def tiny_cpu_fuel(limit: int) -> int:
    """Interpreter step budget for tiny-cpu: the guest program halts after 4 * limit + 6 steps."""
    return 4 * limit + 16


def tiny_cpu_input(limit: int) -> bytes:
    """Deterministic stdin for tiny-cpu: the interpreter fuel, a space, then the guest limit."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not MIN_TINY_CPU_LIMIT <= limit <= MAX_TINY_CPU_LIMIT:
        raise ValueError(f"tiny-cpu limit must be an integer in [{MIN_TINY_CPU_LIMIT}, {MAX_TINY_CPU_LIMIT}]")
    return f"{tiny_cpu_fuel(limit)} {limit}\n".encode("ascii")


def tiny_cpu_reference(fuel: int, limit: int) -> bytes:
    """Independent Python interpreter for the fixture's guest program (same eight-opcode ISA)."""
    code = TINY_CPU_CODE
    registers = [0] * 4
    memory = [0] * 16
    memory[15] = limit
    pc = steps = 0
    status = 4
    while steps < fuel:
        if pc >= len(code):
            status = 1
            break
        word = code[pc]
        pc += 1
        steps += 1
        if word == 0:
            status = 0
            break
        opcode = word >> 12
        a = (word >> 8) & 15
        b = (word >> 4) & 15
        immediate = word & 255
        if opcode > 7:
            status = 2
            break
        if (a >= 4 or (opcode in (2, 3, 7) and (b >= 4 or (word & 15) != 0))
                or (opcode in (4, 5) and immediate >= 16)
                or (opcode == 6 and immediate >= len(code))):
            status = 3
            break
        if opcode == 1:
            registers[a] = immediate
        elif opcode == 2:
            registers[a] = (registers[a] + registers[b]) & MASK64
        elif opcode == 3:
            registers[a] = (registers[a] - registers[b]) & MASK64
        elif opcode == 4:
            registers[a] = memory[immediate]
        elif opcode == 5:
            memory[immediate] = registers[a]
        elif opcode == 6:
            if registers[a]:
                pc = immediate
        else:
            registers[a] ^= registers[b]
    return "".join(f"{value}\n" for value in (status, steps, pc, *registers, *memory)).encode("ascii")


def oracle(name: str, stdin_bytes: bytes | None = None) -> bytes:
    """Independent Python expectation for a fixed workload's stdout."""
    if name == "bytes-upper-loop":
        if stdin_bytes is not None:
            raise ValueError("bytes-upper-loop takes no stdin")
        lower = bytes(97 + (i % 26) for i in range(65536))
        upper = bytes(value - 32 for value in lower)
        return f"{upper[0]}\n{upper[65535]}\n".encode("ascii")
    if name == "fizzbuzz":
        if stdin_bytes is not None:
            raise ValueError("fizzbuzz takes no stdin")
        out = bytearray()
        for value in range(1, 1000001):
            if value % 15 == 0:
                out += b"FizzBuzz\n"
            elif value % 3 == 0:
                out += b"Fizz\n"
            elif value % 5 == 0:
                out += b"Buzz\n"
            else:
                out += str(value).encode("ascii") + b"\n"
        return bytes(out)
    if name == "wordcount":
        if stdin_bytes is None:
            raise ValueError("wordcount requires generated stdin")
        words = stdin_bytes.split()
        chars = sum(len(word) for word in words)
        return f"{len(words)}\n{chars}\n".encode("ascii")
    if name == "sieve":
        if stdin_bytes is None:
            raise ValueError("sieve requires generated stdin")
        try:
            n = int(stdin_bytes.decode("ascii").strip())
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("sieve stdin must be a decimal integer followed by a newline") from exc
        if not MIN_SIEVE_N <= n <= MAX_SIEVE_N:
            raise ValueError(f"sieve n must be an integer in [{MIN_SIEVE_N}, {MAX_SIEVE_N}]")
        prime = bytearray(b"\x01") * (n + 1)
        prime[0:2] = b"\x00\x00"
        p = 2
        while p * p <= n:
            if prime[p]:
                start = p * p
                prime[start:n + 1:p] = b"\x00" * (((n - start) // p) + 1)
            p += 1
        count = prime.count(1)
        total = sum(k for k, flag in enumerate(prime) if flag)
        return f"{count}\n{total}\n".encode("ascii")
    if name == "tiny-cpu":
        if stdin_bytes is None:
            raise ValueError("tiny-cpu requires generated stdin")
        try:
            parts = stdin_bytes.decode("ascii").split()
            fuel, limit = (int(parts[0]), int(parts[1])) if len(parts) == 2 else (0, 0)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("tiny-cpu stdin must be two decimal integers (fuel limit) and a newline") from exc
        if fuel < 1 or not MIN_TINY_CPU_LIMIT <= limit <= MAX_TINY_CPU_LIMIT:
            raise ValueError("tiny-cpu stdin must be fuel >= 1 and a limit in "
                             f"[{MIN_TINY_CPU_LIMIT}, {MAX_TINY_CPU_LIMIT}]")
        return tiny_cpu_reference(fuel, limit)
    raise ValueError(f"unknown workload: {name}")


def check_output(result: subprocess.CompletedProcess[bytes], expected: bytes, label: str) -> None:
    if result.returncode != 0 or result.stdout != expected or result.stderr != b"":
        raise RuntimeError(
            f"{label}: output or exit status differs from independent oracle "
            f"(exit={result.returncode}, stdout={len(result.stdout)} B vs {len(expected)} B, "
            f"stderr={len(result.stderr)} B)"
        )


def validate_binary(binary: Path, args: tuple[str, ...], expected: bytes,
                    input_bytes: bytes | None, timeout_s: int, label: str) -> None:
    command = [str(binary), *(str(arg) for arg in args)]
    try:
        if input_bytes is None:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=timeout_s)
        else:
            result = subprocess.run(command, input=input_bytes, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{label}: validation timed out after {timeout_s}s") from exc
    check_output(result, expected, label)


def elf_text_bytes(path: Path) -> int | None:
    """Read the .text section size from an ELF64 little-endian file without binutils."""
    try:
        data = Path(path).read_bytes()
        if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
            return None
        e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
        e_shentsize = struct.unpack_from("<H", data, 0x3A)[0]
        e_shnum = struct.unpack_from("<H", data, 0x3C)[0]
        e_shstrndx = struct.unpack_from("<H", data, 0x3E)[0]
        if e_shentsize < 40 or e_shnum == 0 or e_shstrndx >= e_shnum:
            return None
        str_header = e_shoff + e_shstrndx * e_shentsize
        if str_header + 24 > len(data):
            return None
        str_offset = struct.unpack_from("<Q", data, str_header + 24)[0]
        for index in range(e_shnum):
            base = e_shoff + index * e_shentsize
            if base + 40 > len(data):
                return None
            name_offset = struct.unpack_from("<I", data, base)[0]
            start = str_offset + name_offset
            if start >= len(data):
                continue
            end = data.find(b"\0", start)
            if end < 0:
                end = len(data)
            if data[start:end] == b".text":
                return struct.unpack_from("<Q", data, base + 32)[0]
        return None
    except (OSError, struct.error):
        return None


def stats(values: list[int]) -> dict:
    return {"median_ns": statistics.median(values), "min_ns": min(values),
            "max_ns": max(values), "samples_ns": values}


def order_schedule(kinds: list[str], trials: int, order: str,
                   rng: random.Random | None = None) -> list[list[str]]:
    """Per-trial backend order: forward/reverse ABBA alternation or seeded shuffle."""
    if order == "abba":
        return [list(kinds) if index % 2 == 0 else list(reversed(kinds)) for index in range(trials)]
    if order == "shuffle":
        if rng is None:
            raise ValueError("shuffle order requires a seeded random generator")
        schedule = []
        for _ in range(trials):
            current = list(kinds)
            rng.shuffle(current)
            schedule.append(current)
        return schedule
    raise ValueError(f"unknown order: {order}")


def _run_quiet(binary: Path, args: tuple[str, ...], input_path: Path | None,
               timeout_s: int) -> tuple[int, int]:
    """One timed process run: wall from posix_spawn return to wait4, plus child CPU."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    fin = os.open(input_path, os.O_RDONLY) if input_path is not None else os.open(os.devnull, os.O_RDONLY)
    actions = [
        (os.POSIX_SPAWN_DUP2, fin, 0),
        (os.POSIX_SPAWN_DUP2, devnull, 1),
        (os.POSIX_SPAWN_DUP2, devnull, 2),
    ]
    argv = [str(binary), *(str(arg) for arg in args)]
    killed = threading.Event()
    try:
        pid = os.posix_spawn(str(binary), argv, os.environ, file_actions=actions)
        start = time.perf_counter_ns()

        def stop() -> None:
            killed.set()
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

        timer = threading.Timer(timeout_s, stop)
        timer.daemon = True
        timer.start()
        try:
            _, status, usage = os.wait4(pid, 0)
        finally:
            timer.cancel()
        end = time.perf_counter_ns()
    finally:
        os.close(fin)
        os.close(devnull)
    if killed.is_set():
        raise RuntimeError(f"timed out after {timeout_s}s: {argv[0]}")
    if os.WIFSIGNALED(status):
        raise RuntimeError(f"terminated by signal {os.WTERMSIG(status)}: {argv[0]}")
    if not os.WIFEXITED(status) or os.WEXITSTATUS(status) != 0:
        raise RuntimeError(f"exit status {os.WEXITSTATUS(status) if os.WIFEXITED(status) else status}: {argv[0]}")
    wall_ns = end - start
    cpu_ns = round((usage.ru_utime + usage.ru_stime) * 1_000_000_000)
    return wall_ns, cpu_ns


def _read_optional(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def host_metadata() -> dict:
    try:
        cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        cpuinfo = ""
    affinity = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else []
    cpu0 = affinity[0] if affinity else 0
    base = f"/sys/devices/system/cpu/cpu{cpu0}/cpufreq/"
    return {
        "cpu": next((line.split(":", 1)[1].strip() for line in cpuinfo.splitlines()
                     if line.startswith("model name")), None),
        "microcode": next((line.split(":", 1)[1].strip() for line in cpuinfo.splitlines()
                           if line.startswith("microcode")), None),
        "cpu_count": os.cpu_count(),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "affinity": affinity,
        "governor": _read_optional(base + "scaling_governor"),
        "scaling_min_khz": _read_optional(base + "scaling_min_freq"),
        "scaling_max_khz": _read_optional(base + "scaling_max_freq"),
        "load_before": list(os.getloadavg()),
        "load_after": None,
    }


def detect_tool(kind: str) -> dict:
    name = TOOL_NAMES[kind]
    path = shutil.which(name)
    if not path:
        return {"status": "unavailable", "reason": f"{name} not found on PATH"}
    try:
        probe = subprocess.run([path, "--version"], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unavailable", "reason": f"{name} --version failed: {exc}"}
    if probe.returncode != 0 or not probe.stdout:
        return {"status": "unavailable", "reason": f"{name} --version exited {probe.returncode}"}
    version = probe.stdout.decode("utf-8", "replace").splitlines()[0].strip()
    return {"status": "available", "path": path, "version": version}


def _command(argv: list, timeout_s: int) -> None:
    result = subprocess.run([str(arg) for arg in argv], capture_output=True, timeout=timeout_s)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()[:500]
        raise RuntimeError(f"command failed with exit {result.returncode}: {' '.join(map(str, argv))}\n{detail}")


def _linkage(kind: str) -> str:
    if kind in ("direct", "gcc"):
        return "static ELF (-static)"
    if kind == "g++":
        return "default target linkage (dynamic glibc/libstdc++)"
    return "rustc default target linkage (dynamic glibc on x86_64-unknown-linux-gnu)"


def build_direct(text: str, binary: Path) -> tuple[int, int]:
    start = time.perf_counter_ns()
    image = compile_source(text)
    image.write(binary)
    return time.perf_counter_ns() - start, len(image.text)


def build_reference(kind: str, name: str, text: str, work: Path, binary: Path, tool: str) -> int:
    if kind == "gcc":
        source = work / f"{name}.generated.c"
        source.write_text(compile_html(text, target="linux"), encoding="utf-8")
        argv = [tool, *GCC_FLAGS, str(source), "-o", str(binary)]
    elif kind == "g++":
        argv = [tool, *GXX_FLAGS, str(FIX / f"{name}.cpp"), "-o", str(binary)]
    elif kind == "rustc":
        argv = [tool, *RUSTC_FLAGS, str(FIX / f"{name}.rs"), "-o", str(binary)]
    else:
        raise ValueError(f"unknown reference backend: {kind}")
    start = time.perf_counter_ns()
    _command(argv, COMPILE_TIMEOUT_S)
    return time.perf_counter_ns() - start


def validate_parameters(*, trials: int, warmups: int, seed: int, timeout_s: int,
                        wordcount_bytes: int, order: str, workloads: list[str],
                        sieve_n: int = DEFAULT_SIEVE_N,
                        tiny_cpu_limit: int = DEFAULT_TINY_CPU_LIMIT) -> list[str]:
    if isinstance(trials, bool) or not isinstance(trials, int) or not MIN_TRIALS <= trials <= MAX_TRIALS:
        raise ValueError(f"trials must be an integer in [{MIN_TRIALS}, {MAX_TRIALS}]")
    if isinstance(warmups, bool) or not isinstance(warmups, int) or not 0 <= warmups <= MAX_WARMUPS:
        raise ValueError(f"warmups must be an integer in [0, {MAX_WARMUPS}]")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MASK64:
        raise ValueError("seed must be an unsigned 64-bit integer")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int) or not MIN_TIMEOUT_S <= timeout_s <= MAX_TIMEOUT_S:
        raise ValueError(f"timeout must be an integer in [{MIN_TIMEOUT_S}, {MAX_TIMEOUT_S}] seconds")
    if isinstance(wordcount_bytes, bool) or not isinstance(wordcount_bytes, int) or not MIN_WORDCOUNT_BYTES <= wordcount_bytes <= MAX_WORDCOUNT_BYTES:
        raise ValueError(f"wordcount bytes must be an integer in [{MIN_WORDCOUNT_BYTES}, {MAX_WORDCOUNT_BYTES}]")
    if isinstance(sieve_n, bool) or not isinstance(sieve_n, int) or not MIN_SIEVE_N <= sieve_n <= MAX_SIEVE_N:
        raise ValueError(f"sieve n must be an integer in [{MIN_SIEVE_N}, {MAX_SIEVE_N}]")
    if isinstance(tiny_cpu_limit, bool) or not isinstance(tiny_cpu_limit, int) or not MIN_TINY_CPU_LIMIT <= tiny_cpu_limit <= MAX_TINY_CPU_LIMIT:
        raise ValueError(f"tiny-cpu limit must be an integer in [{MIN_TINY_CPU_LIMIT}, {MAX_TINY_CPU_LIMIT}]")
    if order not in ("abba", "shuffle"):
        raise ValueError("order must be 'abba' or 'shuffle'")
    if not workloads or len(set(workloads)) != len(workloads) or any(name not in WORKLOADS for name in workloads):
        raise ValueError(f"workloads must be a non-empty unique subset of {WORKLOADS}")
    return list(workloads)


def _ratio(first: float, second: float) -> float | None:
    return None if second == 0 else first / second


def _git_head() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=30).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def guard_output_path(path: Path) -> Path:
    """A report path must be new: never overwrite or follow an existing entry."""
    path = Path(path)
    if path.exists() or path.is_symlink():
        raise ValueError(f"output path already exists: {path}")
    if not path.parent.is_dir():
        raise ValueError(f"output directory does not exist: {path.parent}")
    return path


def run(*, workloads: list[str] | None = None, trials: int = 21, warmups: int = 3,
        seed: int = 118, order: str = "abba", aa: bool = False, htmlk_only: bool = False,
        wordcount_bytes: int = DEFAULT_WORDCOUNT_BYTES, timeout_s: int = 30,
        sieve_n: int = DEFAULT_SIEVE_N, tiny_cpu_limit: int = DEFAULT_TINY_CPU_LIMIT) -> dict:
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError("requires x86-64 Linux")
    chosen = validate_parameters(trials=trials, warmups=warmups, seed=seed, timeout_s=timeout_s,
                                 wordcount_bytes=wordcount_bytes, order=order,
                                 workloads=list(WORKLOADS) if workloads is None else workloads,
                                 sieve_n=sieve_n, tiny_cpu_limit=tiny_cpu_limit)
    rng = random.Random(seed)
    report = {
        "schema": 1,
        "scope": "whole-process wall and child CPU time per program run; includes child startup, "
                 "stdin reads and output to /dev/null; excludes build time, oracle generation and "
                 "harness overhead; x86-64 Linux only",
        "head": _git_head(),
        "harness_sha256": digest(Path(__file__).read_bytes()),
        "htmlk_only": bool(htmlk_only),
        "aa_enabled": bool(aa),
        "seed": seed,
        "trials": trials,
        "warmups": warmups,
        "order": order,
        "wordcount_bytes": wordcount_bytes,
        "sieve_n": sieve_n,
        "tiny_cpu_limit": tiny_cpu_limit,
        "timeout_s": timeout_s,
        "compile_timeout_s": COMPILE_TIMEOUT_S,
        "flags": {"gcc": GCC_FLAGS, "g++": GXX_FLAGS, "rustc": RUSTC_FLAGS},
        "host": host_metadata(),
        "backends": {},
        "source_sha256": {},
        "cases": {},
    }
    backend_status: dict[str, dict] = {
        "direct": {"status": "available", "builder": "compiler.native_x86.compile_source",
                   "linkage": _linkage("direct")},
    }
    if not htmlk_only:
        for kind in REFERENCE_KINDS:
            status = detect_tool(kind)
            if status["status"] == "available":
                status["linkage"] = _linkage(kind)
            backend_status[kind] = status
    report["backends"] = backend_status

    source_files = []
    for name in chosen:
        source_files.append(FIX / f"{name}.html")
        for kind in ("g++", "rustc"):
            reference = FIX / f"{name}{REFERENCE_EXT[kind]}"
            if reference.is_file():
                source_files.append(reference)
    source_files.extend(sorted((ROOT / "compiler").glob("*.py")))
    report["source_sha256"] = {path.relative_to(ROOT).as_posix(): digest(path.read_bytes())
                               for path in source_files}

    with tempfile.TemporaryDirectory(prefix="htmlk-linux-bench-") as directory:
        work = Path(directory)
        for name in chosen:
            source = FIX / f"{name}.html"
            text = source.read_text(encoding="utf-8")
            input_generator = None
            if name == "wordcount":
                input_bytes = wordcount_text(wordcount_bytes)
                input_generator = ("wordcount_text(size): 20 cycling Greek words, "
                                   "newline every 12 words, truncated to size")
            elif name == "sieve":
                input_bytes = sieve_input(sieve_n)
                input_generator = "sieve_input(n): decimal n followed by a newline"
            elif name == "tiny-cpu":
                input_bytes = tiny_cpu_input(tiny_cpu_limit)
                input_generator = ("tiny_cpu_input(limit): interpreter fuel 4 * limit + 16, "
                                   "a space, then the guest loop limit")
            else:
                input_bytes = None
            expected = oracle(name, input_bytes)
            input_path = None
            if input_bytes is not None:
                input_path = work / f"{name}.stdin"
                input_path.write_bytes(input_bytes)
            args: tuple[str, ...] = ()

            case_backends: dict[str, dict] = {}
            active_refs: list[str] = []
            if not htmlk_only:
                for kind in REFERENCE_KINDS:
                    status = backend_status[kind]
                    if status["status"] == "available":
                        reference = FIX / f"{name}{REFERENCE_EXT[kind]}" if kind in REFERENCE_EXT else None
                        if reference is not None and not reference.is_file():
                            status = {"status": "unavailable",
                                      "reason": f"no independent reference source {reference.relative_to(ROOT).as_posix()}"}
                    if status["status"] != "available":
                        case_backends[kind] = {"status": "unavailable", "reason": status.get("reason")}
                    else:
                        active_refs.append(kind)
            kinds = ["direct", *active_refs]

            binaries: dict[str, Path] = {}
            direct_binary = work / f"{name}-direct"
            build_ns, emitted_text_bytes = build_direct(text, direct_binary)
            binaries["direct"] = direct_binary
            text_from_elf = elf_text_bytes(direct_binary)
            case_backends["direct"] = {
                "status": "ok", "build_ns": build_ns,
                "artifact_bytes": direct_binary.stat().st_size,
                "text_bytes": text_from_elf if text_from_elf is not None else emitted_text_bytes,
                "emitted_text_bytes": emitted_text_bytes, "linkage": _linkage("direct"),
            }
            for kind in active_refs:
                binary = work / f"{name}-{kind}"
                build_ns = build_reference(kind, name, text, work, binary, backend_status[kind]["path"])
                binaries[kind] = binary
                row = {
                    "status": "ok", "build_ns": build_ns,
                    "artifact_bytes": binary.stat().st_size,
                    "text_bytes": elf_text_bytes(binary),
                    "linkage": _linkage(kind),
                }
                if kind == "gcc":
                    row["reference"] = "generated C via compiler.htmlk.compile_html(target='linux')"
                else:
                    row["reference"] = (FIX / f"{name}{REFERENCE_EXT[kind]}").relative_to(ROOT).as_posix()
                case_backends[kind] = row

            for kind in kinds:
                validate_binary(binaries[kind], args, expected, input_bytes, timeout_s, f"{name}/{kind}")

            for _ in range(warmups):
                for kind in kinds:
                    _run_quiet(binaries[kind], args, input_path, timeout_s)

            schedule = order_schedule(kinds, trials, order, rng)
            samples = {kind: {"wall_ns": [], "cpu_ns": []} for kind in kinds}
            for trial_order in schedule:
                for kind in trial_order:
                    wall_ns, cpu_ns = _run_quiet(binaries[kind], args, input_path, timeout_s)
                    samples[kind]["wall_ns"].append(wall_ns)
                    samples[kind]["cpu_ns"].append(cpu_ns)
            for kind in kinds:
                case_backends[kind]["run"] = stats(samples[kind]["wall_ns"])
                case_backends[kind]["child_cpu"] = stats(samples[kind]["cpu_ns"])

            ratios = {}
            direct_wall = case_backends["direct"]["run"]["median_ns"]
            direct_cpu = case_backends["direct"]["child_cpu"]["median_ns"]
            for kind in active_refs:
                ratios[kind] = {
                    "wall_median_direct_over_ref": _ratio(direct_wall, case_backends[kind]["run"]["median_ns"]),
                    "cpu_median_direct_over_ref": _ratio(direct_cpu, case_backends[kind]["child_cpu"]["median_ns"]),
                }

            aa_block = None
            if aa:
                arms = ["direct_a", "direct_b"]
                aa_schedule = order_schedule(arms, trials, order, rng)
                aa_samples = {arm: {"wall_ns": [], "cpu_ns": []} for arm in arms}
                for trial_order in aa_schedule:
                    for arm in trial_order:
                        wall_ns, cpu_ns = _run_quiet(direct_binary, args, input_path, timeout_s)
                        aa_samples[arm]["wall_ns"].append(wall_ns)
                        aa_samples[arm]["cpu_ns"].append(cpu_ns)
                aa_block = {
                    "note": "both arms execute the same direct binary; this is the measurement noise floor, not a comparison",
                    "order_schedule": aa_schedule,
                    "arms": {arm: {"run": stats(aa_samples[arm]["wall_ns"]),
                                   "child_cpu": stats(aa_samples[arm]["cpu_ns"])} for arm in arms},
                    "wall_median_ratio_a_over_b": _ratio(statistics.median(aa_samples["direct_a"]["wall_ns"]),
                                                         statistics.median(aa_samples["direct_b"]["wall_ns"])),
                    "cpu_median_ratio_a_over_b": _ratio(statistics.median(aa_samples["direct_a"]["cpu_ns"]),
                                                        statistics.median(aa_samples["direct_b"]["cpu_ns"])),
                }

            ordered_backends = {kind: case_backends[kind] for kind in ("direct", *REFERENCE_KINDS)
                                if kind in case_backends}
            report["cases"][name] = {
                "source": source.relative_to(ROOT).as_posix(),
                "source_sha256": digest(source.read_bytes()),
                "args": list(args),
                "input": None if input_bytes is None else {
                    "bytes": len(input_bytes), "sha256": digest(input_bytes),
                    "generator": input_generator,
                },
                "expected_stdout": {"bytes": len(expected), "sha256": digest(expected)},
                "order_schedule": schedule,
                "backends": ordered_backends,
                "ratios": ratios,
                "aa": aa_block,
            }
            for path in binaries.values():
                path.unlink()
            if input_path is not None:
                input_path.unlink()
    report["host"]["load_after"] = list(os.getloadavg())
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new JSON report path; never overwrites")
    parser.add_argument("--htmlk-only", action="store_true", help="omit the GCC, G++ and rustc reference backends")
    parser.add_argument("--workloads", default=",".join(WORKLOADS),
                        help="comma-separated subset of: " + ", ".join(WORKLOADS))
    parser.add_argument("--trials", type=int, default=21,
                        help=f"independent timed trials per backend ({MIN_TRIALS}..{MAX_TRIALS})")
    parser.add_argument("--warmups", type=int, default=3, help=f"warm-up rounds before timing (0..{MAX_WARMUPS})")
    parser.add_argument("--seed", type=int, default=118, help="seed for --order shuffle")
    parser.add_argument("--order", choices=("abba", "shuffle"), default="abba",
                        help="trial order: forward/reverse alternation (ABBA) or seeded shuffle")
    parser.add_argument("--aa", action="store_true",
                        help="also run an A/A noise-floor arm (same direct binary in both slots)")
    parser.add_argument("--wordcount-bytes", type=int, default=DEFAULT_WORDCOUNT_BYTES,
                        help="generated stdin size for wordcount in bytes")
    parser.add_argument("--sieve-n", type=int, default=DEFAULT_SIEVE_N,
                        help=f"sieve upper limit n written to stdin ({MIN_SIEVE_N}..{MAX_SIEVE_N})")
    parser.add_argument("--tiny-cpu-limit", type=int, default=DEFAULT_TINY_CPU_LIMIT,
                        help=f"guest loop count for tiny-cpu ({MIN_TINY_CPU_LIMIT}..{MAX_TINY_CPU_LIMIT})")
    parser.add_argument("--timeout", type=int, default=30, help="per-process timeout in seconds")
    args = parser.parse_args(argv)
    try:
        guard_output_path(args.out)
        names = [part.strip() for part in args.workloads.split(",") if part.strip()]
        report = run(workloads=names, trials=args.trials, warmups=args.warmups, seed=args.seed,
                     order=args.order, aa=args.aa, htmlk_only=args.htmlk_only,
                     wordcount_bytes=args.wordcount_bytes, timeout_s=args.timeout,
                     sieve_n=args.sieve_n, tiny_cpu_limit=args.tiny_cpu_limit)
        with args.out.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
    except (ValueError, RuntimeError, FileExistsError) as exc:
        parser.error(str(exc))
    for name, case in report["cases"].items():
        for kind, row in case["backends"].items():
            if row["status"] != "ok":
                print(f"{name:16} {kind:7} unavailable: {row.get('reason')}")
                continue
            ratio = case["ratios"].get(kind, {}).get("wall_median_direct_over_ref")
            ratio_text = f" direct/ref wall={ratio:.3f}" if ratio is not None else ""
            print(f"{name:16} {kind:7} wall={row['run']['median_ns'] / 1e6:8.3f} ms "
                  f"cpu={row['child_cpu']['median_ns'] / 1e6:8.3f} ms "
                  f"text={row['text_bytes']} B bin={row['artifact_bytes']} B{ratio_text}")
        if case["aa"]:
            aa_block = case["aa"]
            print(f"{name:16} aa      "
                  f"wall_ratio_a/b={aa_block['wall_median_ratio_a_over_b']:.3f} "
                  f"cpu_ratio_a/b={aa_block['cpu_median_ratio_a_over_b']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
