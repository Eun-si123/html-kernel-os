#!/usr/bin/env python3
"""One-task, five-language comparison: compile on the first attempt, then repair.

Why this exists: docs/AGENT_MEMORY.md (PR #209) and
docs/RESEARCH_IMPROVEMENTS_20261213.md (PR #210) record an HTMLK failure
sequence but no measured comparison, and docs/M2_MODEL_TRIALS.md says the
external model experiment was blocked. This runner closes neither gap by
itself — it is a *harness*: a fixed task set, one fixed model, one fixed prompt
template and one repair budget, so that a real run (or a rerun on another
model) produces the same measurements for HTMLK and for four control
languages.

What it measures per (language, task): first-attempt compile success,
first-attempt functional correctness, repair rounds used, prompt+completion
tokens, wall-clock seconds, and the exact compiler output and program text of
every attempt. Nothing is averaged away: a failed attempt stays a failure.

Honesty rules built into the harness:

  * The same model, temperature (0), max_tokens, attempt budget, fenced-block
    extraction rule and output contract for every language. Only the language
    reference in the prompt and the toolchain that answers differ.
  * Repair feedback is the *real* output of that language's own toolchain
    (compiler diagnostics for compiled languages, the interpreter's traceback
    for Python), truncated to one character budget. HTMLK's diagnostics carry
    hints by design; that asymmetry is the treatment, not an accident, and the
    report must say so.
  * A language whose toolchain is missing on this host is reported as
    `unavailable`, never as a failure of that language.
  * The runner never claims a benchmark. One model, one seed, four tasks and
    one trial per cell is a pilot; docs/AGENT_LANGUAGE_COMPARISON.md records
    that limitation next to the numbers.

Model access is not built in:

  * `--plan` prints the frozen plan and makes no requests.
  * `--endpoint URL --model NAME` posts OpenAI-compatible chat completions to a
    loopback gateway (`HTMLK_EVAL_API_KEY` optionally supplies the key).
  * `--adapter FILE` loads a local module that exposes
    `generate(messages, max_new_tokens) -> dict` and optionally
    `count_tokens(text) -> int`. This is how a local model runs without adding
    a runtime dependency to the repository.

Examples:

    python3 scripts/eval_language_comparison.py --plan
    python3 scripts/eval_language_comparison.py --verify-references
    python3 scripts/eval_language_comparison.py --endpoint http://127.0.0.1:20128/v1/chat/completions \\
        --model YOUR_MODEL --out build/language-comparison-001
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Callable
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
COMPARISON = ROOT / "agent-evals" / "comparison"
TASKS_FILE = COMPARISON / "tasks.json"
REFERENCE = COMPARISON / "reference"
SCHEMA_VERSION = 1

SYSTEM = ("You write small programs that are compiled or interpreted and run. "
          "Reply with one fenced code block containing only the complete program. "
          "No explanation before or after the block.")

PROMPT = """Language: {display}

Write a program in {display} that:
{task}

Output contract: {contract}

{reference}
"""

REPAIR_COMPILE = """Your program did not compile. The compiler said:

{feedback}

Fix it and reply with the complete corrected program in one fenced code block."""

REPAIR_OUTPUT = """Your program compiled and ran, but its output was not the expected result.

It printed:
{actual}
Expected:
{expected}

Fix it and reply with the complete corrected program in one fenced code block."""

FEEDBACK_LIMIT = 1200
RUN_TIMEOUT = 10
BUILD_TIMEOUT = 120
BLOCK = re.compile(r"```[a-zA-Z0-9_+-]*\s*\n(?P<body>.*?)```", re.S)


def _which(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _cc_command() -> list[str] | None:
    cc = _which("cc", "gcc")
    if cc:
        return [cc]
    zig = _which("zig")  # a Zig toolchain also provides a C compiler
    return [zig, "cc"] if zig else None


def _cxx_command() -> list[str] | None:
    cxx = _which("c++", "g++")
    if cxx:
        return [cxx]
    zig = _which("zig")
    return [zig, "c++"] if zig else None


def _rust_command() -> list[str] | None:
    rustc = _which("rustc")
    return [rustc] if rustc else None


def _plain_build(command: list[str], flags: list[str], source: Path,
                 output: Path) -> tuple[bool, str]:
    done = subprocess.run(command + flags + [str(source), "-o", str(output)],
                          capture_output=True, text=True, timeout=BUILD_TIMEOUT)
    text = "\n".join(part for part in (done.stdout.strip(), done.stderr.strip()) if part)
    return done.returncode == 0 and output.exists(), text


def _htmlk_build(source: Path, output: Path) -> tuple[bool, str]:
    """Check with the real compiler, then build with the direct x86-64 backend.

    The check is what emits `HKnnn` codes and hints; the build needs no C
    compiler. Both come from the language's own toolchain, the same way `cargo`
    and `rustc` are Rust's.
    """
    checked = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "check", str(source),
         "--target", "linux", "--json"],
        capture_output=True, text=True, timeout=BUILD_TIMEOUT)
    try:
        report = json.loads(checked.stdout)
    except json.JSONDecodeError:
        return False, (checked.stdout + checked.stderr).strip() or "check produced no JSON"
    if not report.get("ok"):
        return False, checked.stdout.strip()
    built = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "htmlk.py"), "build", str(source),
         "--target", "linux", "--native", "--out", str(output)],
        capture_output=True, text=True, timeout=BUILD_TIMEOUT)
    return built.returncode == 0 and output.exists(), (built.stdout + built.stderr).strip()


def _python_build(source: Path, output: Path) -> tuple[bool, str]:
    """Python's compile step: the interpreter's own syntax check."""
    done = subprocess.run(
        [sys.executable, "-c",
         "import sys;compile(open(sys.argv[1],encoding='utf-8').read(),sys.argv[1],'exec')",
         str(source)], capture_output=True, text=True, timeout=BUILD_TIMEOUT)
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def _run_process(path: Path, prefix_python: bool = False) -> tuple[int, str, str]:
    command = ([sys.executable] if prefix_python else []) + [str(path)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=RUN_TIMEOUT,
                          cwd=str(path.parent))
    return done.returncode, done.stdout, done.stderr


HTMLK_DOC = """HTML Kernel Language: strict HTML-shaped source, not browser HTML.
Entry: <program><main> ... </main></program>. The program ends with <halt/>.
Print: <print value="EXPR"/> prints one number; use one <print> per number.
Variables: <let name="x" value="1"/> binds, <set name="x" value="x + 1"/> assigns.
Types are u32, u64, i32 and i64 only; a let infers its type from the initializer.
Arrays: <array name="a" values="7, 3, 9"/> or <array name="a" type="u64" length="8"/>
  (zero-filled). Read a[i]; write <store name="a" index="i" value="EXPR"/>.
Loops: <for name="i" from="0" to="7"> ... </for> is an inclusive literal range of at
  most 64 iterations. <while test="i &lt; 8" max="64"> ... </while>, <repeat times="N">.
Branches: <if test="EXPR"> ... </if> with <else> ... </else>.
Comparisons (<, >, ==, !=, &lt;=, &gt;=) are conditions: they are accepted in test= only,
  never as a number, so keep a flag by setting 1/0 inside an <if>.
Operators: + - * / % &amp; | &lt;&lt; &gt;&gt; ~ on integers.
Limits: 64 elements per array, 16 arrays, 64 iterations per loop, 20000 estimated steps,
  16384 output bytes. Array indexes are 0..length-1.
Functions: <function name="f" params="a:u64, b:u64" returns="u64"><return value="a + b"/>
  </function>, called as f(1, 2).
No strings, floats, pointers or recursion beyond these limits."""

PYTHON_DOC = """Python 3, standard library only.
Entry: a module-level script; statements run from top to bottom.
Print: print(value) writes one value per line.
Variables: x = 1 assigns; no declarations or types.
Lists: a = [7, 3, 9] or a = [0] * 8; read a[i], write a[i] = value, len(a).
Loops: for i in range(0, 8): counts 0..7. while i < 8:
Branches: if cond: / elif cond: / else: with indentation.
Operators: + - * / // % & | << >> ~ on integers.
Comparisons (<, >, ==, !=, <=, >=) produce True/False, which is also 1/0 in arithmetic.
Functions: def f(a, b): ... return a + b
No external packages, no input(), no files, no network."""

C_DOC = """C11, standard library only.
Entry: int main(void) { ... return 0; }
Print: printf("%llu\\n", (unsigned long long)value); or printf("%d\\n", value);
Variables: unsigned long long x = 1; assignment x = x + 1;
Arrays: unsigned long long a[8] = {7, 3, 9}; or a fixed size, then a[i] = 0;
Loops: for (int i = 0; i < 8; i++) { ... }
Branches: if (cond) { ... } else { ... }
Operators: + - * / % & | << >> ~ on integers.
Comparisons (<, >, ==, !=, <=, >=) produce an int 0 or 1.
Functions: static unsigned long long f(unsigned long long a, unsigned long long b) {
  return a + b; }
No input, no files, no network, and no headers beyond <stdio.h>."""

CPP_DOC = """C++20, standard library only.
Entry: int main() { ... return 0; }
Print: std::cout << value << "\\n"; with #include <iostream>
Variables: unsigned long long x = 1; assignment x = x + 1;
Arrays: unsigned long long a[8] = {7, 3, 9}; or std::array<unsigned long long, 8> a{};
Loops: for (int i = 0; i < 8; i++) { ... }
Branches: if (cond) { ... } else { ... }
Operators: + - * / % & | << >> ~ on integers.
Comparisons produce bool, which std::cout prints as 0/1.
Functions: unsigned long long f(unsigned long long a, unsigned long long b) { return a + b; }
No input, no files, no network."""

RUST_DOC = """Rust 2021, standard library only.
Entry: fn main() { ... }
Print: println!("{}", value); writes one value per line.
Variables: let mut x: u64 = 1; assignment x = x + 1; let y = x + 1;
Arrays: let mut a: [u64; 8] = [7, 3, 9, 0, 0, 0, 0, 0]; read a[i], write a[i] = v;
Loops: for i in 0..8 { ... } counts 0..7. while i < 8 { ... }
Branches: if cond { ... } else { ... }
Operators: + - * / % & | << >> ! on integers; use u64 for unsigned math.
Comparisons produce bool (true/false).
Functions: fn f(a: u64, b: u64) -> u64 { a + b }
A literal must fit its declared type; u64 arithmetic panics on overflow in a debug
build and wraps in a release build. No external crates, no input, no files, no network."""


@dataclass(frozen=True)
class Language:
    """One compared language: how its source is built, run and documented."""

    ident: str
    display: str
    suffix: str
    reference: str
    toolchain: Callable[[], list[str] | None]
    build: Callable[[Path, Path], tuple[bool, str]]
    run: Callable[[Path], tuple[int, str, str]]
    interpreter: bool = False

    def command(self) -> list[str] | None:
        return self.toolchain()

    def available(self) -> bool:
        return self.command() is not None


def _c_build(source: Path, output: Path) -> tuple[bool, str]:
    command = _cc_command()
    if command is None:
        raise RuntimeError("no C compiler")
    return _plain_build(command, ["-std=c11", "-O2"], source, output)


def _cpp_build(source: Path, output: Path) -> tuple[bool, str]:
    command = _cxx_command()
    if command is None:
        raise RuntimeError("no C++ compiler")
    return _plain_build(command, ["-std=c++20", "-O2"], source, output)


def _rust_build(source: Path, output: Path) -> tuple[bool, str]:
    command = _rust_command()
    if command is None:
        raise RuntimeError("no Rust compiler")
    return _plain_build(command, ["-O", "--edition", "2021"], source, output)


def _python_run(path: Path) -> tuple[int, str, str]:
    return _run_process(path, prefix_python=True)


LANGUAGES: tuple[Language, ...] = (
    Language("htmlk", "HTML Kernel Language (HTMLK)", ".html", HTMLK_DOC,
             lambda: ([sys.executable] if sys.platform.startswith("linux")
                      and platform.machine() == "x86_64" else None),
             _htmlk_build, _run_process),
    Language("python", "Python 3", ".py", PYTHON_DOC,
             lambda: [sys.executable], _python_build, _python_run, interpreter=True),
    Language("c", "C (C11)", ".c", C_DOC, _cc_command, _c_build, _run_process),
    Language("cpp", "C++ (C++20)", ".cpp", CPP_DOC, _cxx_command, _cpp_build, _run_process),
    Language("rust", "Rust (2021)", ".rs", RUST_DOC, _rust_command, _rust_build, _run_process),
)


def extract_block(text: str) -> str:
    """The one extraction rule for every language: fenced block, else the text."""
    match = BLOCK.search(text)
    body = match.group("body") if match else text
    return body.strip("\n") + "\n"


def normalise(stdout: str) -> str:
    return "\n".join(line.rstrip() for line in stdout.strip().splitlines()) + "\n"


def load_tasks() -> dict[str, Any]:
    return json.loads(TASKS_FILE.read_text(encoding="utf-8"))


def signature() -> dict[str, Any]:
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "harness_sha256": digest(Path(__file__).resolve()),
        "tasks_sha256": digest(TASKS_FILE),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
    }


@dataclass
class Outcome:
    ok: bool
    build_output: str = ""
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    error: str | None = None


def run_once(language: Language, source: str, workdir: Path) -> Outcome:
    """Build and run one candidate; every refusal is an outcome, not an exception."""
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / f"program{language.suffix}"
    path.write_text(source, encoding="utf-8")
    binary = workdir / "program.bin"
    try:
        compiled, text = language.build(path, binary)
    except (subprocess.TimeoutExpired, RuntimeError) as error:
        return Outcome(False, error=f"build error: {error}")
    if not compiled:
        return Outcome(False, build_output=text)
    try:
        code, stdout, stderr = language.run(binary if not language.interpreter else path)
    except subprocess.TimeoutExpired:
        return Outcome(True, stdout="", stderr="", exit_code=None, error="run timed out")
    return Outcome(True, build_output=text, stdout=stdout, stderr=stderr, exit_code=code)


class GatewayAdapter:
    """OpenAI-compatible loopback chat completions, one request per attempt."""

    def __init__(self, endpoint: str, model: str, key: str | None):
        parsed = urlparse(endpoint)
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("only a loopback endpoint is accepted; see M2_MODEL_TRIALS.md")
        self.endpoint = endpoint
        self.model = model
        self.key = key

    def generate(self, messages: list[dict[str, str]], max_new_tokens: int) -> dict[str, Any]:
        import urllib.request

        payload = json.dumps({"model": self.model, "messages": messages, "temperature": 0,
                              "max_tokens": max_new_tokens, "stream": False}).encode()
        request = urllib.request.Request(self.endpoint, payload, {
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {self.key}"} if self.key else {})})
        with urllib.request.urlopen(request, timeout=600) as response:
            body = json.loads(response.read().decode("utf-8"))
        usage = body.get("usage") or {}
        return {"text": body["choices"][0]["message"]["content"],
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "model": body.get("model", self.model)}


def load_adapter(path: str):
    spec = importlib.util.spec_from_file_location("htmlk_comparison_adapter", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load adapter {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "generate"):
        raise ValueError("an adapter module must define generate(messages, max_new_tokens)")
    return module


def plan_document(tasks: dict[str, Any], languages: tuple[Language, ...],
                  attempts: int, max_tokens: int) -> dict[str, Any]:
    groups = []
    for language in languages:
        command = language.command()
        for task in tasks["tasks"]:
            groups.append({
                "language": language.ident,
                "task": task["id"],
                "available": command is not None,
                "toolchain": " ".join(command) if command else None,
                "reference_tokens_approx": len(language.reference.split()),
            })
    return {
        "schema_version": SCHEMA_VERSION,
        "note": "A plan is not a result: no request has been made.",
        "signature": signature(),
        "attempts_per_cell": attempts,
        "max_new_tokens": max_tokens,
        "temperature": 0,
        "languages": [language.ident for language in languages],
        "reference_words": {language.ident: len(language.reference.split())
                            for language in languages},
        "groups": groups,
        "request_budget": len(groups) * attempts,
    }


def verify_references(languages: tuple[Language, ...]) -> dict[str, Any]:
    """Prove every task is solvable in every compared language, by running it."""
    tasks = load_tasks()
    results = []
    ok = True
    for language in languages:
        if not language.available():
            results.append({"language": language.ident, "status": "unavailable"})
            continue
        for task in tasks["tasks"]:
            path = REFERENCE / language.ident / f"{task['id']}{language.suffix}"
            if not path.exists():
                results.append({"language": language.ident, "task": task["id"],
                                "status": "missing", "path": str(path.relative_to(ROOT))})
                ok = False
                continue
            with _tempdir() as directory:
                workdir = Path(directory) / f"{language.ident}-{task['id']}"
                workdir.mkdir(parents=True)
                binary = workdir / "program.bin"
                compiled, text = language.build(path, binary)
                if not compiled:
                    results.append({"language": language.ident, "task": task["id"],
                                    "status": "did not compile", "build_output": text[:FEEDBACK_LIMIT]})
                    ok = False
                    continue
                code, stdout, stderr = language.run(binary if not language.interpreter else path)
            correct = normalise(stdout) == task["expected_stdout"]
            ok = ok and correct
            results.append({"language": language.ident, "task": task["id"],
                            "status": "ok" if correct else "wrong output",
                            "stdout": stdout if not correct else "",
                            "exit_code": code})
    return {"schema_version": SCHEMA_VERSION, "ok": ok, "results": results}


class _tempdir:
    def __enter__(self):
        import tempfile

        self._directory = tempfile.TemporaryDirectory(prefix="htmlk-comparison-")
        return self._directory.name

    def __exit__(self, *exc):
        self._directory.cleanup()
        return False


def run_cell(language: Language, task: dict[str, Any], tasks: dict[str, Any],
             adapter, attempts: int, max_tokens: int) -> list[dict[str, Any]]:
    """Attempts for one (language, task) cell; never raises on model or toolchain error."""
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": PROMPT.format(
            display=language.display, task=task["prompt"],
            contract=tasks["output_contract"], reference=language.reference)},
    ]
    records: list[dict[str, Any]] = []
    feedback: str | None = None
    for attempt in range(1, attempts + 1):
        started = time.time()
        try:
            reply = adapter.generate(messages, max_tokens)
        except Exception as error:  # adapter, network or gateway refusal
            records.append({"attempt": attempt, "status": "provider_error",
                            "error": f"{type(error).__name__}: {error}"})
            break
        source = extract_block(reply["text"])
        with _tempdir() as directory:
            outcome = run_once(language, source, Path(directory) / "cell")
        elapsed = round(time.time() - started, 2)
        correct = (outcome.ok and outcome.error is None
                   and normalise(outcome.stdout) == task["expected_stdout"])
        records.append({
            "attempt": attempt,
            "source": source,
            "compiled": outcome.ok,
            "build_output": outcome.build_output[:FEEDBACK_LIMIT * 2],
            "stdout": outcome.stdout[:FEEDBACK_LIMIT],
            "stderr": outcome.stderr[:FEEDBACK_LIMIT],
            "exit_code": outcome.exit_code,
            "run_error": outcome.error,
            "functional": correct,
            "prompt_tokens": reply.get("prompt_tokens"),
            "completion_tokens": reply.get("completion_tokens"),
            "model": reply.get("model"),
            "seconds": elapsed,
            "raw_reply_tail": reply["text"][-200:],
        })
        if correct:
            break
        messages = messages + [{"role": "assistant", "content": reply["text"]}]
        if not outcome.ok:
            messages.append({"role": "user", "content": REPAIR_COMPILE.format(
                feedback=outcome.build_output[:FEEDBACK_LIMIT] or "no compiler output")})
        else:
            messages.append({"role": "user", "content": REPAIR_OUTPUT.format(
                actual=outcome.stdout[:FEEDBACK_LIMIT] or "(no output)",
                expected=task["expected_stdout"])})
    return records


def summarise(cells: list[dict[str, Any]], languages: tuple[Language, ...]) -> dict[str, Any]:
    per_language: dict[str, dict[str, Any]] = {}
    for language in languages:
        own = [cell for cell in cells if cell["language"] == language.ident]
        if not own:
            continue
        first_compile = sum(1 for cell in own
                            if cell["attempts"] and cell["attempts"][0].get("compiled"))
        first_correct = sum(1 for cell in own
                            if cell["attempts"] and cell["attempts"][0].get("functional"))
        final_correct = sum(1 for cell in own if cell["solved"])
        repairs = sum(max(len(cell["attempts"]) - 1, 0) for cell in own)
        prompt_tokens = sum(record.get("prompt_tokens") or 0
                            for cell in own for record in cell["attempts"])
        completion_tokens = sum(record.get("completion_tokens") or 0
                                for cell in own for record in cell["attempts"])
        elapsed = round(sum(record.get("seconds") or 0
                            for cell in own for record in cell["attempts"]), 2)
        total = len(own)
        per_language[language.ident] = {
            "cells": total,
            "first_attempt_compiled": first_compile,
            "first_attempt_compile_rate": round(first_compile / total, 3),
            "first_attempt_functional": first_correct,
            "first_attempt_functional_rate": round(first_correct / total, 3),
            "solved": final_correct,
            "solved_rate": round(final_correct / total, 3),
            "repair_rounds": repairs,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "tokens_per_solved_cell": round((prompt_tokens + completion_tokens) / final_correct, 1)
            if final_correct else None,
            "seconds": elapsed,
        }
    return {"per_language": per_language}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", action="store_true", help="Print the frozen plan; no requests")
    parser.add_argument("--verify-references", action="store_true",
                        help="Compile and run every reference program; no model")
    parser.add_argument("--endpoint", help="OpenAI-compatible loopback chat-completions URL")
    parser.add_argument("--model", help="Explicit model identifier; never guessed")
    parser.add_argument("--adapter", help="Path to a local adapter module with generate()")
    parser.add_argument("--attempts", type=int, default=2, help="Attempts per cell (1..3)")
    parser.add_argument("--max-tokens", type=int, default=512,
                        help="max_tokens for one completion (64..1024)")
    parser.add_argument("--language", action="append", choices=[language.ident for language in LANGUAGES],
                        help="Restrict to one language; repeatable")
    parser.add_argument("--task", action="append", help="Restrict to one task id; repeatable")
    parser.add_argument("--out", help="New directory for manifest/attempts/summary JSON")
    args = parser.parse_args()

    tasks = load_tasks()
    languages = tuple(language for language in LANGUAGES
                      if not args.language or language.ident in args.language)

    if args.verify_references:
        report = verify_references(languages)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    if args.plan or not (args.endpoint or args.adapter):
        print(json.dumps(plan_document(tasks, languages, args.attempts, args.max_tokens),
                         ensure_ascii=False, indent=2))
        if not args.plan:
            print("No --endpoint or --adapter: nothing was requested.", file=sys.stderr)
        return 0

    if not 1 <= args.attempts <= 3:
        parser.error("--attempts must be 1..3")
    if not 64 <= args.max_tokens <= 1024:
        parser.error("--max-tokens must be 64..1024")
    if args.out is None:
        parser.error("--out is required when executing")
    out = Path(args.out)
    if out.exists():
        parser.error(f"{out} already exists; a new directory keeps runs separate")

    if args.adapter:
        adapter = load_adapter(args.adapter)
        model_label = f"adapter:{args.adapter}"
    else:
        if not args.model:
            parser.error("--model is required with --endpoint")
        adapter = GatewayAdapter(args.endpoint, args.model, os.environ.get("HTMLK_EVAL_API_KEY"))
        model_label = args.model

    out.mkdir(mode=0o700)
    selected = [task for task in tasks["tasks"] if not args.task or task["id"] in args.task]
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model": model_label,
        "adapter_sha256": hashlib.sha256(Path(args.adapter).read_bytes()).hexdigest()
        if args.adapter else None,
        "attempts_per_cell": args.attempts,
        "max_new_tokens": args.max_tokens,
        "temperature": 0,
        "signature": signature(),
        "languages": {language.ident: {"available": language.available(),
                                       "toolchain": " ".join(language.command() or []),
                                       "reference_words": len(language.reference.split())}
                      for language in languages},
        "tasks": [task["id"] for task in selected],
        "limitations": [
            "One model, one trial per cell, four tasks: a pilot, not a benchmark.",
            "The language reference in each prompt differs in wording and length; the "
            "reference word count is recorded but not equalised.",
            "HTMLK diagnostics carry hints by design; control-language compilers do not.",
            "Candidate programs run as ordinary local processes with a timeout; this host "
            "has no namespace isolation, so no sandbox claim is made.",
        ],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    attempts_file = (out / "attempts.jsonl").open("w", encoding="utf-8")
    cells: list[dict[str, Any]] = []
    for language in languages:
        if not language.available():
            cells.append({"language": language.ident, "task": "*", "status": "unavailable",
                          "attempts": [], "solved": False})
            continue
        for task in selected:
            record = {"language": language.ident, "task": task["id"]}
            attempts = run_cell(language, task, tasks, adapter, args.attempts, args.max_tokens)
            record["attempts"] = attempts
            record["solved"] = bool(attempts and attempts[-1].get("functional"))
            record["repairs"] = max(len(attempts) - 1, 0) if attempts else 0
            cells.append(record)
            attempts_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            attempts_file.flush()
    attempts_file.close()
    summary = {"schema_version": SCHEMA_VERSION, "model": model_label,
               "cells": cells, **summarise(cells, languages)}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(json.dumps(summary["per_language"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
