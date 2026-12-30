#!/usr/bin/env python3
"""Deterministic verifier for the Issue #104 M2-UX4 five-task usability protocol.

Grades candidate `.html` (HTMLK) or `.py` (Python baseline) solutions against
fixed stdout oracles and writes a structured JSON report. It is a task oracle
for recording sessions, NOT a human or model session, NOT a sandbox, and NOT
M2-UX4 usability evidence. The protocol is docs/M2_USABILITY_EVAL_PROTOCOL.md.

Candidate files are named `<task>.html` or `<task>.py` for the five canonical
task ids: print, variables, branching, loops, helpers.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 1
TARGET = "linux"
DEFAULT_TIMEOUT = 15.0
EXTENSIONS = {"htmlk": "html", "python": "py"}
RUNNERS = {
    "htmlk": "python3 scripts/htmlk.py check <file> --target linux --json; "
             "python3 scripts/htmlk.py run <file> --native --json",
    "python": "python3 -I -c \"compile(path.read_bytes(), ...)\"; python3 -I <file>",
}
HINT_RATINGS = ("helpful", "partly_helpful", "unhelpful", "misleading", "missing",
                "not_applicable")

# Fixed oracles for the five canonical tasks. The prompt, expected stdout and
# task order are identical for HTMLK and the Python baseline; the reference
# solutions are only used to prove the oracles are achievable in both languages.
TASKS = (
    {
        "id": "print",
        "prompt": "Print exactly `Hello, HTMLK!` on one line and nothing else.",
        "expected_stdout": "Hello, HTMLK!\n",
        "htmlk": "<program>\n  <print>Hello, HTMLK!</print>\n</program>\n",
        "python": 'print("Hello, HTMLK!")\n',
    },
    {
        "id": "variables",
        "prompt": "Declare x = 7 and y = 5, compute x * y + 3 in a third variable "
                  "named total, and print total.",
        "expected_stdout": "38\n",
        "htmlk": "<program>\n  <let name=\"x\" value=\"7\"/>\n  <let name=\"y\" value=\"5\"/>\n"
                 "  <let name=\"total\" value=\"x * y + 3\"/>\n  <print value=\"total\"/>\n</program>\n",
        "python": "x = 7\ny = 5\ntotal = x * y + 3\nprint(total)\n",
    },
    {
        "id": "branching",
        "prompt": "Set n = 7. If n is at least 5 print `big`, otherwise print `small`.",
        "expected_stdout": "big\n",
        "htmlk": "<program>\n  <let name=\"n\" value=\"7\"/>\n  <if test=\"n >= 5\">\n"
                 "    <print>big</print>\n    <else><print>small</print></else>\n  </if>\n</program>\n",
        "python": 'n = 7\nif n >= 5:\n    print("big")\nelse:\n    print("small")\n',
    },
    {
        "id": "loops",
        "prompt": "Use a loop to add the integers 1 through 10 inclusive and print the sum.",
        "expected_stdout": "55\n",
        "htmlk": "<program>\n  <let name=\"total\" value=\"0\"/>\n  <for name=\"i\" from=\"1\" to=\"10\">\n"
                 "    <set name=\"total\" value=\"total + i\"/>\n  </for>\n  <print value=\"total\"/>\n</program>\n",
        "python": "total = 0\nfor i in range(1, 11):\n    total += i\nprint(total)\n",
    },
    {
        "id": "helpers",
        "prompt": "Define a function square(x) that returns x * x, and print square(9).",
        "expected_stdout": "81\n",
        "htmlk": "<program>\n  <function name=\"square\" params=\"x:u64\" returns=\"u64\">\n"
                 "    <return value=\"x * x\"/>\n  </function>\n  <main>\n"
                 "    <print value=\"square(9)\"/>\n  </main>\n</program>\n",
        "python": "def square(x):\n    return x * x\n\nprint(square(9))\n",
    },
)
TASK_IDS = tuple(task["id"] for task in TASKS)

PY_CHECK = "import pathlib, sys\ncompile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], 'exec')\n"


def task_by_id(task_id: str) -> dict:
    for task in TASKS:
        if task["id"] == task_id:
            return task
    raise KeyError(task_id)


def _run(command: list[str], *, cwd: Path, timeout: float) -> dict:
    """Run one bounded subprocess; returns captured output, never raises on timeout."""
    try:
        process = subprocess.Popen(
            command, cwd=str(cwd), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", start_new_session=True)
    except OSError as exc:
        return {"returncode": None, "stdout": "", "stderr": str(exc),
                "timed_out": False, "start_error": str(exc)}
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        stdout, stderr = process.communicate()
        timed_out = True
    return {"returncode": process.returncode, "stdout": stdout, "stderr": stderr,
            "timed_out": timed_out, "start_error": None}


def _normalise_diagnostics(raw: object) -> list[dict]:
    rows = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        hint = item.get("hint")
        hint = hint if isinstance(hint, str) and hint.strip() else None
        rows.append({
            "code": item.get("code"),
            "severity": item.get("severity", "error"),
            "line": item.get("line"),
            "column": item.get("column"),
            "message": item.get("message"),
            "hint": hint,
        })
    return rows


def check_htmlk(path: Path, *, cwd: Path, timeout: float) -> dict:
    """Run `htmlk.py check --target linux --json` and parse its diagnostic JSON."""
    done = _run([sys.executable, str(ROOT / "scripts" / "htmlk.py"), "check",
                 str(path), "--target", TARGET, "--json"], cwd=cwd, timeout=timeout)
    record = {"ok": False, "returncode": done["returncode"],
              "timed_out": done["timed_out"], "diagnostics": [], "error": None}
    if done["timed_out"]:
        record["error"] = "check timed out"
        return record
    if done["start_error"]:
        record["error"] = "check did not start: " + done["start_error"]
        return record
    try:
        payload = json.loads(done["stdout"])
    except (json.JSONDecodeError, TypeError):
        detail = (done["stderr"] or done["stdout"]).strip()[:300]
        record["error"] = "check did not return JSON: " + detail
        return record
    if not isinstance(payload, dict):
        record["error"] = "check JSON was not an object"
        return record
    record["diagnostics"] = _normalise_diagnostics(payload.get("diagnostics"))
    errors = [item for item in record["diagnostics"]
              if item.get("severity", "error") == "error"]
    declared = payload.get("ok") is True
    record["ok"] = declared and done["returncode"] == 0 and not errors
    if declared != (done["returncode"] == 0):
        record["error"] = "check JSON ok disagreed with its exit code"
        record["ok"] = False
    return record


def check_python(path: Path, *, cwd: Path, timeout: float) -> dict:
    """Syntax-check a Python candidate with the interpreter's own compiler."""
    done = _run([sys.executable, "-I", "-c", PY_CHECK, str(path)], cwd=cwd, timeout=timeout)
    record = {"ok": False, "returncode": done["returncode"],
              "timed_out": done["timed_out"], "diagnostics": [], "error": None}
    if done["timed_out"]:
        record["error"] = "check timed out"
        return record
    if done["start_error"]:
        record["error"] = "check did not start: " + done["start_error"]
        return record
    if done["returncode"] == 0:
        record["ok"] = True
        return record
    lines = [line for line in done["stderr"].splitlines() if line.strip()]
    message = lines[-1].strip() if lines else "syntax check failed"
    match = re.search(r'File ".*", line (\d+)', done["stderr"])
    record["diagnostics"] = [{
        "code": "SyntaxError", "severity": "error",
        "line": int(match.group(1)) if match else None, "column": None,
        "message": message, "hint": None,
    }]
    return record


def run_htmlk(path: Path, *, cwd: Path, timeout: float) -> dict:
    """Run the checked candidate with the native backend and parse run --json."""
    done = _run([sys.executable, str(ROOT / "scripts" / "htmlk.py"), "run",
                 str(path), "--native", "--json"], cwd=cwd, timeout=timeout)
    record = {"ok": False, "returncode": done["returncode"], "exit_code": None,
              "stdout": "", "stderr": done["stderr"], "timed_out": done["timed_out"],
              "error": None}
    if done["timed_out"]:
        record["error"] = "run timed out"
        return record
    if done["start_error"]:
        record["error"] = "run did not start: " + done["start_error"]
        return record
    try:
        payload = json.loads(done["stdout"])
    except (json.JSONDecodeError, TypeError):
        record["error"] = "run did not return JSON: " + (done["stdout"] or done["stderr"]).strip()[:300]
        return record
    if not isinstance(payload, dict):
        record["error"] = "run JSON was not an object"
        return record
    record["ok"] = payload.get("ok") is True
    record["exit_code"] = payload.get("exit_code")
    record["stdout"] = payload.get("stdout") if isinstance(payload.get("stdout"), str) else ""
    record["stderr"] = payload.get("stderr") if isinstance(payload.get("stderr"), str) else ""
    if not record["ok"] and not record["stderr"]:
        record["stderr"] = "htmlk run reported ok=false"
    return record


def run_python(path: Path, *, cwd: Path, timeout: float) -> dict:
    """Run the syntax-checked Python candidate in isolated mode."""
    done = _run([sys.executable, "-I", str(path)], cwd=cwd, timeout=timeout)
    record = {"ok": not done["timed_out"] and not done["start_error"],
              "returncode": done["returncode"], "exit_code": done["returncode"],
              "stdout": done["stdout"], "stderr": done["stderr"],
              "timed_out": done["timed_out"], "error": None}
    if done["timed_out"]:
        record["error"] = "run timed out"
    elif done["start_error"]:
        record["error"] = "run did not start: " + done["start_error"]
    return record


def grade_candidate(task: dict, language: str, path: Path, *,
                    timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Grade one candidate file against the task's fixed oracle."""
    # The check/run subprocesses use the candidate's directory as their cwd, so
    # the path they receive must be absolute: a relative --candidates path
    # would otherwise be resolved twice (cwd + relative path) and not found.
    path = Path(path).resolve()
    row = {
        "id": task["id"],
        "prompt": task["prompt"],
        "language": language,
        "expected_stdout": task["expected_stdout"],
        "candidate": path.name,
        "status": "missing",
        "first_attempt_check_pass": False,
        "runtime_oracle_pass": False,
        "error_count": 0,
        "diagnostics_with_hint": 0,
        "diagnostics_without_hint": 0,
        "diagnostics": [],
        "check": {"performed": False, "ok": False, "returncode": None,
                  "timed_out": False, "error": None},
        "run": {"performed": False, "ok": False, "returncode": None, "exit_code": None,
                "stdout": "", "stderr": "", "timed_out": False, "error": None},
        "stdout_matches_oracle": False,
        "hint_helpfulness": None,
    }
    if not path.is_file():
        return row
    cwd = path.parent
    if language == "htmlk":
        check = check_htmlk(path, cwd=cwd, timeout=timeout)
    else:
        check = check_python(path, cwd=cwd, timeout=timeout)
    diagnostics = check["diagnostics"]
    errors = [item for item in diagnostics if item.get("severity", "error") == "error"]
    row["check"] = {"performed": True, "ok": check["ok"],
                    "returncode": check["returncode"],
                    "timed_out": check["timed_out"], "error": check["error"]}
    row["diagnostics"] = diagnostics
    row["error_count"] = len(errors)
    row["diagnostics_with_hint"] = sum(1 for item in errors if item["hint"])
    row["diagnostics_without_hint"] = sum(1 for item in errors if not item["hint"])
    row["first_attempt_check_pass"] = check["ok"]
    if not check["ok"]:
        row["status"] = "check_error" if check["error"] and not diagnostics else "check_failed"
        return row
    if language == "htmlk":
        run = run_htmlk(path, cwd=cwd, timeout=timeout)
    else:
        run = run_python(path, cwd=cwd, timeout=timeout)
    row["run"] = {"performed": True, "ok": run["ok"], "returncode": run["returncode"],
                  "exit_code": run["exit_code"], "stdout": run["stdout"],
                  "stderr": run["stderr"], "timed_out": run["timed_out"],
                  "error": run["error"]}
    row["stdout_matches_oracle"] = (
        run["error"] is None and not run["timed_out"] and run["exit_code"] == 0
        and run["stdout"] == task["expected_stdout"])
    row["runtime_oracle_pass"] = run["ok"] and row["stdout_matches_oracle"]
    if row["runtime_oracle_pass"]:
        row["status"] = "pass"
    elif run["error"] is not None or run["timed_out"] or run["exit_code"] != 0:
        row["status"] = "run_failed"
    else:
        row["status"] = "oracle_mismatch"
    return row


def load_ratings(path: Path) -> dict[str, str]:
    """Load an evaluator's per-task hint helpfulness ratings (JSON object)."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("ratings must be a JSON object mapping task id to a rating")
    ratings = {}
    for task_id, value in payload.items():
        if task_id not in TASK_IDS:
            raise ValueError(f"unknown task id in ratings: {task_id!r}")
        if value not in HINT_RATINGS:
            raise ValueError(f"unknown hint rating for {task_id!r}: {value!r}; "
                             f"expected one of {', '.join(HINT_RATINGS)}")
        ratings[task_id] = value
    return ratings


def summarise(rows: list[dict]) -> dict:
    total = len(rows)
    submitted = sum(1 for row in rows if row["status"] != "missing")
    check_passed = sum(1 for row in rows if row["first_attempt_check_pass"])
    oracle_passed = sum(1 for row in rows if row["runtime_oracle_pass"])
    return {
        "tasks_total": total,
        "submitted": submitted,
        "missing": total - submitted,
        "first_attempt_check_passed": check_passed,
        "first_attempt_check_pass_rate": round(check_passed / total, 4) if total else 0.0,
        "runtime_oracle_passed": oracle_passed,
        "runtime_oracle_pass_rate": round(oracle_passed / total, 4) if total else 0.0,
        "total_errors": sum(row["error_count"] for row in rows),
        "diagnostics_with_hint": sum(row["diagnostics_with_hint"] for row in rows),
        "diagnostics_without_hint": sum(row["diagnostics_without_hint"] for row in rows),
        "hint_helpfulness_rated": sum(1 for row in rows if row["hint_helpfulness"] is not None),
        "hint_helpfulness_helpful": sum(1 for row in rows if row["hint_helpfulness"] == "helpful"),
    }


def evaluate(language: str, candidates: Path | None = None, *, reference: bool = False,
             timeout: float = DEFAULT_TIMEOUT, ratings: dict[str, str] | None = None) -> dict:
    """Grade all five tasks from a candidate directory or the embedded references."""
    if language not in EXTENSIONS:
        raise ValueError(f"unknown language: {language!r}")
    if reference == (candidates is not None):
        raise ValueError("pass exactly one of candidates directory or reference mode")
    ratings = ratings or {}
    if candidates is not None:
        candidates = Path(candidates).resolve()
    rows = []
    with tempfile.TemporaryDirectory(prefix="htmlk-ux-eval-") as directory:
        for task in TASKS:
            if reference:
                path = Path(directory) / f"{task['id']}.{EXTENSIONS[language]}"
                path.write_text(task[language], encoding="utf-8")
            else:
                path = Path(candidates) / f"{task['id']}.{EXTENSIONS[language]}"
            row = grade_candidate(task, language, path, timeout=timeout)
            row["hint_helpfulness"] = ratings.get(task["id"])
            rows.append(row)
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "deterministic-usability-task-verifier",
        "scope": "Deterministic oracle check of candidate solutions only; NOT a human or "
                 "model session and NOT M2-UX4 usability evidence (NOT RUN).",
        "language": language,
        "mode": "reference" if reference else "candidates",
        "target": TARGET,
        "candidates": None if reference else str(candidates),
        "runner": RUNNERS[language],
        "tasks": rows,
        "summary": summarise(rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=tuple(EXTENSIONS), default="htmlk")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--candidates", type=Path,
                        help="directory holding <task>.html (HTMLK) or <task>.py (Python)")
    source.add_argument("--reference", action="store_true",
                        help="grade the embedded reference solution of every task")
    parser.add_argument("--out", type=Path, help="write the JSON report here instead of stdout")
    parser.add_argument("--ratings", type=Path,
                        help="optional evaluator ratings JSON: {task_id: rating}")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"seconds per subprocess (default {DEFAULT_TIMEOUT:g})")
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    ratings = {}
    if args.ratings is not None:
        try:
            ratings = load_ratings(args.ratings)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            parser.error(str(exc))
    if args.candidates is not None and not args.candidates.is_dir():
        parser.error(f"not a directory: {args.candidates}")
    report = evaluate(args.language, args.candidates, reference=args.reference,
                      timeout=args.timeout, ratings=ratings)
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        summary = report["summary"]
        print(f"{summary['runtime_oracle_passed']}/{summary['tasks_total']} runtime oracle pass; "
              f"{summary['first_attempt_check_passed']}/{summary['tasks_total']} first-attempt check pass; "
              f"{summary['total_errors']} check errors; report: {args.out}")
    else:
        sys.stdout.write(text)
    return 0 if report["summary"]["runtime_oracle_passed"] == len(TASKS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
