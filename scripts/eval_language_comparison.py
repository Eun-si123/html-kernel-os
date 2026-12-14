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
  * The runner never claims a benchmark. One model, one seed, a small task set and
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
import subprocess
import sys
import time
from typing import Any, Callable

if __package__:
    from .comparison_sandbox import isolated, probe, SandboxError
    from .run_function_trials import endpoint as validate_endpoint, request as request_completion
else:
    from comparison_sandbox import isolated, probe, SandboxError
    from run_function_trials import endpoint as validate_endpoint, request as request_completion

ROOT = Path(__file__).resolve().parents[1]
COMPARISON = ROOT / "agent-evals" / "comparison"
TASKS_FILE = COMPARISON / "tasks.json"
REFERENCE = COMPARISON / "reference"
SCHEMA_VERSION = 2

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
STATIC_TIMEOUT = 60
BLOCK = re.compile(r"```[a-zA-Z0-9_+-]*\s*\n(?P<body>.*?)```", re.S)


def _which(*names: str) -> str | None:
    # Only system toolchains visible in the sandbox are eligible. Never mount
    # a developer's home or inherit a user-configured compiler executable.
    for name in names:
        found = Path("/usr/bin") / name
        if found.is_file() and os.access(found, os.X_OK):
            resolved = found.resolve()
            if resolved.is_relative_to("/usr"):
                return str(resolved)
    return None


def _cc_command() -> list[str] | None:
    cc = _which("gcc", "clang")
    return [cc] if cc else None


def _cxx_command() -> list[str] | None:
    cxx = _which("g++", "clang++")
    return [cxx] if cxx else None


def _rust_command() -> list[str] | None:
    rustc = _which("rustc")
    return [rustc] if rustc and _cc_command() else None


def _python_command() -> list[str] | None:
    python = _which("python3")
    return [python] if python else None


def _plain_build(command: list[str], flags: list[str], source: Path,
                 output: Path) -> tuple[bool, str]:
    done = isolated(source.parent, command + flags + ["/work/" + source.name,
                    "-o", "/work/" + output.name], timeout=BUILD_TIMEOUT, build=True)
    text = "\n".join(part for part in (done.stdout.strip(), done.stderr.strip()) if part)
    return done.returncode == 0 and output.is_file() and not output.is_symlink(), text


def _htmlk_build(source: Path, output: Path) -> tuple[bool, str]:
    """Check and build the real native backend inside the build sandbox."""
    command = _python_command()
    if command is None:
        raise RuntimeError("system Python unavailable")
    args = command + ["-B", "/repo/scripts/htmlk.py"]
    checked = isolated(source.parent, args + ["check", "/work/" + source.name,
                       "--target", "linux", "--json"], timeout=BUILD_TIMEOUT,
                       build=True, compiler_root=ROOT)
    try:
        report = json.loads(checked.stdout)
    except json.JSONDecodeError:
        return False, (checked.stdout + checked.stderr).strip() or "check produced no JSON"
    if checked.returncode != 0 or not report.get("ok"):
        return False, checked.stdout.strip()
    built = isolated(source.parent, args + ["build", "/work/" + source.name,
                      "--target", "linux", "--native", "--out", "/work/" + output.name],
                     timeout=BUILD_TIMEOUT, build=True, compiler_root=ROOT)
    return (built.returncode == 0 and output.is_file() and not output.is_symlink(),
            (built.stdout + built.stderr).strip())


def static_check(source: str, workdir: Path) -> Outcome:
    """Run only `htmlk check --json` on a candidate; never build or run it.

    This exists for hosts without bubblewrap: it answers "does the compiler
    accept this text" and nothing else. No candidate binary is produced, no
    candidate process is started, and no exit status or output is observed.
    The caller must label such a run `static-check-only`: it is not an isolated
    run and it is not a functional-correctness result.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    if len(source.encode("utf-8")) > 128 * 1024:
        return Outcome(False, build_output="source exceeds 128 KiB")
    path = workdir / "program.html"
    path.write_text(source, encoding="utf-8")
    command = [sys.executable, "-B", str(ROOT / "scripts" / "htmlk.py"),
               "check", str(path), "--target", "linux", "--json"]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=STATIC_TIMEOUT, cwd=str(workdir))
    except subprocess.TimeoutExpired:
        return Outcome(False, build_output=f"static check timed out after {STATIC_TIMEOUT}s")
    text = "\n".join(part for part in (done.stdout.strip(), done.stderr.strip()) if part)
    try:
        report = json.loads(done.stdout)
    except json.JSONDecodeError:
        return Outcome(False, build_output=text or "check produced no JSON")
    return Outcome(bool(report.get("ok")) and done.returncode == 0, build_output=text)


def _python_build(source: Path, output: Path) -> tuple[bool, str]:
    command = _python_command()
    if command is None:
        raise RuntimeError("system Python unavailable")
    done = isolated(source.parent, command + ["-I", "-B", "-c",
        "import sys;compile(open(sys.argv[1],encoding='utf-8').read(),sys.argv[1],'exec')",
        "/work/" + source.name], timeout=BUILD_TIMEOUT, build=True)
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def _run_process(path: Path, prefix_python: bool = False) -> tuple[int, str, str]:
    command = (_python_command() if prefix_python else [])
    if command is None:
        raise RuntimeError("system Python unavailable")
    if prefix_python:
        command += ["-I", "-B"]
    done = isolated(path.parent, command + ["/input/" + path.name], timeout=RUN_TIMEOUT)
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
    return _plain_build(command, ["-O", "--edition", "2021",
                                  "-C", "linker=" + _cc_command()[0]], source, output)


def _python_run(path: Path) -> tuple[int, str, str]:
    return _run_process(path, prefix_python=True)


LANGUAGES: tuple[Language, ...] = (
    Language("htmlk", "HTML Kernel Language (HTMLK)", ".html", HTMLK_DOC,
             lambda: (_python_command() if sys.platform.startswith("linux")
                      and platform.machine() == "x86_64" else None),
             _htmlk_build, _run_process),
    Language("python", "Python 3", ".py", PYTHON_DOC,
             _python_command, _python_build, _python_run, interpreter=True),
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
    return "\n".join(line.rstrip() for line in stdout.rstrip("\n").splitlines()) + "\n"


def load_tasks() -> dict[str, Any]:
    return json.loads(TASKS_FILE.read_text(encoding="utf-8"))


def signature() -> dict[str, Any]:
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "harness_sha256": digest(Path(__file__).resolve()),
        "tasks_sha256": digest(TASKS_FILE),
        "sandbox_sha256": digest(ROOT / "scripts/comparison_sandbox.py"),
        "transport_sha256": digest(ROOT / "scripts/run_function_trials.py"),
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
    if len(source.encode("utf-8")) > 128 * 1024:
        return Outcome(False, error="source exceeds 128 KiB")
    path.write_text(source, encoding="utf-8")
    binary = workdir / "program.bin"
    try:
        compiled, text = language.build(path, binary)
    except SandboxError:
        raise
    except (subprocess.TimeoutExpired, RuntimeError) as error:
        return Outcome(False, error=f"build error: {error}")
    if not compiled:
        return Outcome(False, build_output=text)
    try:
        code, stdout, stderr = language.run(binary if not language.interpreter else path)
    except subprocess.TimeoutExpired:
        return Outcome(True, stdout="", stderr="", exit_code=None, error="run timed out")
    return Outcome(True, build_output=text, stdout=stdout, stderr=stderr, exit_code=code)


def is_correct(outcome: Outcome, task: dict[str, Any]) -> bool:
    return (outcome.ok and outcome.error is None and outcome.exit_code == 0
            and not outcome.stderr and normalise(outcome.stdout) == task["expected_stdout"])


def validate_reply(reply: dict[str, Any], max_tokens: int) -> None:
    if not isinstance(reply.get("text"), str):
        raise ValueError("adapter did not return text")
    for key in ("prompt_tokens", "completion_tokens"):
        count = reply.get(key)
        if count is not None and (type(count) is not int or count < 0):
            raise ValueError(f"invalid {key}: {count!r}")
    count = reply.get("completion_tokens")
    if count is not None and count > max_tokens:
        raise ValueError(f"completion token count {count} exceeds budget {max_tokens}")


class GatewayAdapter:
    """OpenAI-compatible loopback chat completions, one request per attempt."""

    def __init__(self, endpoint: str, model: str, key: str | None):
        validate_endpoint(endpoint)
        self.endpoint = endpoint
        self.model = model
        self.key = key

    def generate(self, messages: list[dict[str, str]], max_new_tokens: int) -> dict[str, Any]:
        reply = request_completion(self.endpoint, self.model, messages,
                                   key=self.key, max_tokens=max_new_tokens, timeout=600)
        return {"text": reply["source"], "prompt_tokens": reply["input_tokens"],
                "completion_tokens": reply["output_tokens"],
                "model": reply["returned_model"] or self.model,
                "finish_reason": reply["finish_reason"]}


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
                "reference_words": len(language.reference.split()),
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


def verify_references(languages: tuple[Language, ...], tasks=None) -> dict[str, Any]:
    """Prove every task is solvable in every compared language, by running it."""
    tasks = load_tasks() if tasks is None else tasks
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
                outcome = run_once(language, path.read_text(encoding="utf-8"), workdir)
            correct = is_correct(outcome, task)
            ok = ok and correct
            results.append({"language": language.ident, "task": task["id"],
                            "status": "ok" if correct else "failed",
                            "stdout": outcome.stdout if not correct else "",
                            "build_output": outcome.build_output[:FEEDBACK_LIMIT] if not correct else "",
                            "error": outcome.error, "exit_code": outcome.exit_code})
    return {"schema_version": SCHEMA_VERSION, "ok": ok, "results": results}


class _tempdir:
    def __enter__(self):
        import tempfile

        self._directory = tempfile.TemporaryDirectory(prefix="htmlk-comparison-")
        return self._directory.name

    def __exit__(self, *exc):
        self._directory.cleanup()
        return False


def repair_compile_feedback(outcome: Outcome, *, targeted: bool = False, preserve_values: bool = False) -> str:
    """Optional experimental syntax hints; never alter the candidate or oracle."""
    original = outcome.build_output[:FEEDBACK_LIMIT] or outcome.error or "no compiler output"
    if not (targeted or preserve_values):
        return original
    try:
        diagnostic = json.loads(outcome.build_output)["diagnostics"][0]
        message, code = diagnostic["message"], diagnostic["code"]
    except (ValueError, KeyError, IndexError, TypeError):
        return original
    if not isinstance(message, str) or not isinstance(code, str):
        return original
    hint = None
    if code == "HK102_ATTRS" and "invalid attributes on <let>" in message and "'values'" in message:
        hint = ('Declare a list with <array name="a" values="4, 5"/> (not <let>). '
                'Read a[i]; write <store name="a" index="i" value="expression"/>. '
                '<let> declares a single scalar with value=; <set> changes a scalar.')
    elif code == "HK102_ATTRS" and "invalid attributes on <set>" in message and "'index'" in message:
        hint = ('Replace <set name="a" index="i" value="expression"/> with '
                '<store name="a" index="i" value="expression"/> for an array element.')
    elif code == "HK100_COMPILE" and message.startswith("undefined function "):
        hint = ('There are no implicit algorithm helper functions. Define each called '
                'function explicitly before <main>, with typed parameters and a final '
                '<return value="expression"/>, or implement the logic in <main>. '
                'Numeric results in test= require a comparison such as helper(n) != 0.')
    if preserve_values:
        # No worked numeric examples: the model must preserve task data rather
        # than replace it with an unrelated literal from the repair prompt.
        hint = None
        if code == "HK102_ATTRS" and "invalid attributes on <let>" in message and "'values'" in message:
            hint = ('Rename the array declaration tag from let to array, keeping its existing name '
                    'and exact values attribute. For array element assignments rename set to store, '
                    'keeping name, index and value. Preserve all initial values, input data, '
                    'expressions, loop bounds and required print statements.')
        elif code == "HK102_ATTRS" and "invalid attributes on <set>" in message and "'index'" in message:
            hint = ('Rename the indexed set tag to store. Keep its name, index and value '
                    'attributes unchanged. Preserve the original input data and intended computation.')
        elif code == "HK100_COMPILE" and message.startswith("undefined function "):
            hint = ('Define the missing helper explicitly as a function directly under program, '
                    'a sibling BEFORE main, never inside main. Use typed parameters and a final '
                    'return. Compare its numeric result against zero in a condition. '
                    'Preserve the requested calculation and input data.')
    if hint is None:
        return original
    suffix = "\nSyntax repair hint: " + hint
    return original[:FEEDBACK_LIMIT - len(suffix)] + suffix


def run_cell(language: Language, task: dict[str, Any], tasks: dict[str, Any],
             adapter, attempts: int, max_tokens: int, *, targeted_repair: bool = False,
             preserve_values: bool = False, static_only: bool = False) -> list[dict[str, Any]]:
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
            validate_reply(reply, max_tokens)
        except Exception as error:  # adapter, network or gateway refusal
            records.append({"attempt": attempt, "status": "provider_error",
                            "error": f"{type(error).__name__}: {error}"})
            break
        source = extract_block(reply["text"])
        if static_only:
            with _tempdir() as directory:
                outcome = static_check(source, Path(directory) / "cell")
        else:
            try:
                with _tempdir() as directory:
                    outcome = run_once(language, source, Path(directory) / "cell")
            except SandboxError as error:
                records.append({"attempt": attempt, "status": "sandbox_error", "error": str(error)})
                break
        elapsed = round(time.time() - started, 2)
        correct = False if static_only else is_correct(outcome, task)
        records.append({
            "attempt": attempt,
            "source": source,
            # In static mode nothing was built, so "compiled" stays unknown and
            # the only verdict recorded is the static check itself.
            "compiled": None if static_only else outcome.ok,
            "static_ok": outcome.ok if static_only else None,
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
            "finish_reason": reply.get("finish_reason"),
            "grammar_sha256": reply.get("grammar_sha256"),
        })
        if correct or (static_only and outcome.ok):
            break
        messages = messages + [{"role": "assistant", "content": reply["text"]}]
        if attempt == attempts:
            break
        if not outcome.ok:
            feedback = REPAIR_COMPILE.format(feedback=repair_compile_feedback(
                outcome, targeted=targeted_repair and language.ident == "htmlk",
                preserve_values=preserve_values and language.ident == "htmlk"))
            records[-1]["repair_prompt"] = feedback
            messages.append({"role": "user", "content": feedback})
        else:
            messages.append({"role": "user", "content": REPAIR_OUTPUT.format(
                actual=(outcome.stdout[:FEEDBACK_LIMIT] or "(no output)") +
                f"\nExit: {outcome.exit_code}; error: {outcome.error or 'none'}; stderr: {outcome.stderr[:FEEDBACK_LIMIT]}",
                expected=task["expected_stdout"])})
    return records


def summarise(cells: list[dict[str, Any]], languages: tuple[Language, ...]) -> dict[str, Any]:
    per_language: dict[str, dict[str, Any]] = {}
    for language in languages:
        own = [cell for cell in cells if cell["language"] == language.ident]
        if not own:
            continue
        if all(cell.get("status") == "unavailable" for cell in own):
            per_language[language.ident] = {"status": "unavailable", "cells": 0}
            continue
        first_compile = sum(1 for cell in own
                            if cell["attempts"] and cell["attempts"][0].get("compiled"))
        first_correct = sum(1 for cell in own
                            if cell["attempts"] and cell["attempts"][0].get("functional"))
        final_correct = sum(1 for cell in own if cell["solved"])
        repairs = sum(max(len(cell["attempts"]) - 1, 0) for cell in own)
        records = [record for cell in own for record in cell["attempts"]]
        def total_tokens(key: str) -> int | None:
            counts = [record.get(key) for record in records]
            if not counts or any(type(n) is not int or n < 0 for n in counts):
                return None
            return sum(counts)
        prompt_tokens = total_tokens("prompt_tokens")
        completion_tokens = total_tokens("completion_tokens")
        elapsed = round(sum(record.get("seconds") or 0
                            for cell in own for record in cell["attempts"]), 2)
        total = len(own)
        observed = sum(bool(cell["attempts"] and "compiled" in cell["attempts"][0])
                       for cell in own)
        complete = sum(bool(cell["solved"] or (cell["attempts"] and
                            "compiled" in cell["attempts"][-1])) for cell in own)
        per_language[language.ident] = {
            "cells": total,
            "first_attempt_compiled": first_compile,
            "first_attempt_observed_cells": observed,
            "first_attempt_compile_rate": round(first_compile / observed, 3) if observed else None,
            "first_attempt_functional": first_correct,
            "first_attempt_functional_rate": round(first_correct / observed, 3) if observed else None,
            "solved": final_correct,
            "completed_cells": complete,
            "solved_rate": round(final_correct / complete, 3) if complete else None,
            "repair_rounds": repairs,
            "infrastructure_error_cells": sum(any(r.get("status") in ("provider_error", "sandbox_error")
                                                    for r in cell["attempts"]) for cell in own),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "tokens_per_solved_cell": round((prompt_tokens + completion_tokens) / final_correct, 1)
            if final_correct and prompt_tokens is not None and completion_tokens is not None else None,
            "seconds": elapsed,
        }
    return {"per_language": per_language}


def summarise_static(cells: list[dict[str, Any]], languages: tuple[Language, ...]) -> dict[str, Any]:
    """Summarise static-check-only cells without pretending they were run.

    The only measured outcome is whether `htmlk check --json` accepted the
    candidate. `functional`, exit status and program output are absent from the
    result on purpose: no candidate process was started.
    """
    per_language: dict[str, dict[str, Any]] = {}
    for language in languages:
        own = [cell for cell in cells if cell["language"] == language.ident]
        if not own:
            continue
        records = [record for cell in own for record in cell["attempts"]]
        first = sum(1 for cell in own if cell["attempts"] and cell["attempts"][0].get("static_ok"))
        final = sum(1 for cell in own if cell["attempts"] and cell["attempts"][-1].get("static_ok"))
        def total(key: str) -> int | None:
            counts = [record.get(key) for record in records]
            if not counts or any(type(n) is not int or n < 0 for n in counts):
                return None
            return sum(counts)
        per_language[language.ident] = {
            "mode": "static-check-only",
            "cells": len(own),
            "first_attempt_static_pass": first,
            "first_attempt_static_rate": round(first / len(own), 3),
            "final_static_pass": final,
            "final_static_rate": round(final / len(own), 3),
            "attempts": len(records),
            "infrastructure_error_cells": sum(
                any(r.get("status") in ("provider_error", "sandbox_error") for r in cell["attempts"])
                for cell in own),
            "prompt_tokens": total("prompt_tokens"),
            "completion_tokens": total("completion_tokens"),
            "seconds": round(sum(record.get("seconds") or 0 for record in records), 2),
        }
    return {"mode": "static-check-only", "per_language": per_language}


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
    parser.add_argument("--grammar-file",
                        help="GBNF file handed to the adapter (grammar-constrained generation)")
    parser.add_argument("--static-check-only", action="store_true",
                        help="HTMLK only: run `htmlk check --json` and nothing else "
                             "(no candidate build, no candidate process); needs no sandbox")
    repairs = parser.add_mutually_exclusive_group()
    repairs.add_argument("--targeted-repair", action="store_true",
                        help="Experimental HTMLK syntax hints for compile failures only")
    repairs.add_argument("--preserve-values-repair", action="store_true",
                         help="Experimental syntax guidance without example data")
    args = parser.parse_args()

    tasks = load_tasks()
    if args.task and set(args.task) - {task["id"] for task in tasks["tasks"]}:
        parser.error("unknown task id")
    tasks = {**tasks, "tasks": [task for task in tasks["tasks"]
                               if not args.task or task["id"] in args.task]}
    languages = tuple(language for language in LANGUAGES
                      if not args.language or language.ident in args.language)

    if args.grammar_file and not args.adapter:
        parser.error("--grammar-file is an adapter option; it needs --adapter")
    if args.grammar_file and not Path(args.grammar_file).is_file():
        parser.error(f"--grammar-file not found: {args.grammar_file}")
    if args.static_check_only:
        if [language.ident for language in languages] != ["htmlk"]:
            parser.error("--static-check-only is HTMLK-only: pass --language htmlk")
        if not args.adapter:
            parser.error("--static-check-only needs --adapter (it is a model run)")

    if args.verify_references:
        try:
            probe()
        except (SandboxError, subprocess.TimeoutExpired) as exc:
            parser.error(str(exc))
        report = verify_references(languages, tasks)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    if args.plan or not (args.endpoint or args.adapter):
        print(json.dumps({**plan_document(tasks, languages, args.attempts, args.max_tokens),
                          "targeted_repair": args.targeted_repair,
                          "preserve_values_repair": args.preserve_values_repair}, ensure_ascii=False, indent=2))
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

    if not args.static_check_only:
        try:
            probe()
        except (SandboxError, subprocess.TimeoutExpired) as exc:
            parser.error(str(exc))

    if args.adapter:
        adapter = load_adapter(args.adapter)
        if args.grammar_file:
            configure = getattr(adapter, "configure_grammar", None)
            if configure is None:
                parser.error(
                    "this adapter has no configure_grammar(); --grammar-file cannot be applied")
            configure(args.grammar_file)
        model_label = f"adapter:{args.adapter}"
    else:
        if not args.model:
            parser.error("--model is required with --endpoint")
        adapter = GatewayAdapter(args.endpoint, args.model, os.environ.get("HTMLK_EVAL_API_KEY"))
        model_label = args.model

    out.mkdir(mode=0o700)
    selected = tasks["tasks"]
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model": model_label,
        "adapter_sha256": hashlib.sha256(Path(args.adapter).read_bytes()).hexdigest()
        if args.adapter else None,
        "attempts_per_cell": args.attempts,
        "max_new_tokens": args.max_tokens,
        "temperature": 0,
        "execution_isolation": ("none-static-check-only" if args.static_check_only
                                else "bubblewrap-required"),
        "mode": "static-check-only" if args.static_check_only else "isolated-run",
        "grammar_file": args.grammar_file,
        "grammar_sha256": (hashlib.sha256(Path(args.grammar_file).read_bytes()).hexdigest()
                           if args.grammar_file else None),
        "targeted_repair": args.targeted_repair,
        "preserve_values_repair": args.preserve_values_repair,
        "signature": signature(),
        "languages": {language.ident: {"available": language.available() or args.static_check_only,
                                       "toolchain": " ".join(language.command() or []),
                                       "reference_words": len(language.reference.split())}
                      for language in languages},
        "tasks": [task["id"] for task in selected],
        "limitations": [
            f"One model, one trial per cell, {len(selected)} tasks: a pilot, not a benchmark.",
            "The language reference in each prompt differs in wording and length; the "
            "reference word count is recorded but not equalised.",
            "HTMLK diagnostics carry hints by design; control-language compilers do not.",
            ("HTMLK static check only: no compiler build and no candidate process." if args.static_check_only
             else "Build and execution use separate bubblewrap namespaces with resource limits; "
                  "system toolchains remain trusted dependencies, not a hardened VM."),
            "Fixed stdout tasks measure output reproduction, not general algorithm correctness.",
            ("Static-check-only: only `htmlk check --json` ran. No candidate was built or "
             "executed, so there is no functional-correctness or isolation result."
             if args.static_check_only else
             "Build and execution use bubblewrap namespaces; see execution_isolation."),
        ],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    attempts_file = (out / "attempts.jsonl").open("w", encoding="utf-8")
    cells: list[dict[str, Any]] = []
    for language in languages:
        # A static check needs the repository's own compiler and the interpreter
        # that already runs this script, not the sandboxed /usr/bin toolchain.
        if not args.static_check_only and not language.available():
            cells.append({"language": language.ident, "task": "*", "status": "unavailable",
                          "attempts": [], "solved": False})
            continue
        for task in selected:
            record = {"language": language.ident, "task": task["id"]}
            attempts = run_cell(language, task, tasks, adapter, args.attempts, args.max_tokens,
                                targeted_repair=args.targeted_repair,
                                preserve_values=args.preserve_values_repair,
                                static_only=args.static_check_only)
            record["attempts"] = attempts
            record["solved"] = bool(attempts and attempts[-1].get("functional"))
            record["repairs"] = max(len(attempts) - 1, 0) if attempts else 0
            cells.append(record)
            attempts_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            attempts_file.flush()
    attempts_file.close()
    if args.static_check_only:
        summary = {"schema_version": SCHEMA_VERSION, "model": model_label,
                   "mode": "static-check-only", "grammar_file": args.grammar_file,
                   "cells": cells, **summarise_static(cells, languages)}
    else:
        summary = {"schema_version": SCHEMA_VERSION, "model": model_label,
                   "cells": cells, **summarise(cells, languages)}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(json.dumps(summary["per_language"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
