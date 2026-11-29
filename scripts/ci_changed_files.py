#!/usr/bin/env python3
"""Fail-open GitHub Actions path classifier: skip heavy CI only for proven documentation/standards metadata diffs.

The caller must checkout with fetch-depth: 0. If the event, commit range, or
Git graph cannot be proven, full validation remains mandatory.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

_SHA = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args], cwd=root, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=False,
    )


def needs_heavy_validation(
    event: str, base: str, head: str, before: str, root: Path,
) -> bool:
    """True unless a verifiable diff is restricted to regular Markdown and an existing standards lock."""
    if event == "pull_request":
        start = base
    elif event == "push":
        start = before
    else:  # workflow_dispatch, schedule, unknown events: full coverage
        return True

    if not _SHA.fullmatch(start or "") or not _SHA.fullmatch(head or ""):
        return True
    if _git(root, "cat-file", "-e", f"{start}^{{commit}}").returncode:
        return True
    if _git(root, "cat-file", "-e", f"{head}^{{commit}}").returncode:
        return True
    if _git(
        root, "merge-base", "--is-ancestor", start, head
    ).returncode:
        return True

    # Do not let rename detection hide a deleted runtime source behind a new .md name.
    # Raw modes also keep symlinks, executable bits and type changes out of the cheap lane.
    result = _git(root, "diff", "--raw", "--no-renames", "-z", start, head)
    if result.returncode or not result.stdout.endswith(b"\0"):
        return True
    fields = result.stdout[:-1].split(b"\0")
    if not fields or len(fields) % 2:
        return True
    for meta, path in zip(fields[::2], fields[1::2]):
        parts = meta.split()
        if len(parts) != 5 or not parts[0].startswith(b":") or not path:
            return True
        old_mode, new_mode, status = parts[0][1:], parts[1], parts[4]
        if status not in (b"A", b"M", b"D"):
            return True
        if old_mode not in (b"000000", b"100644") or new_mode not in (b"000000", b"100644"):
            return True
        if path == b".agents/standards-lock.json":
            # Only updating an existing ordinary lock is metadata-only. The independent
            # standards-integrity workflow still verifies its contents and managed files.
            if status != b"M" or old_mode != b"100644" or new_mode != b"100644":
                return True
        elif not path.lower().endswith(b".md"):
            return True
    return False


def main() -> None:
    heavy = needs_heavy_validation(
        os.environ.get("GITHUB_EVENT_NAME", ""),
        os.environ.get("PR_BASE_SHA", ""),
        os.environ.get("PR_HEAD_SHA", "") or os.environ.get("GITHUB_SHA", ""),
        os.environ.get("PUSH_BEFORE_SHA", ""),
        Path.cwd(),
    )
    choice = "true" if heavy else "false"
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as f:
            f.write(f"heavy={choice}\n")
    print(f"Heavy code tests: {choice} (unknown ranges fail open)")


if __name__ == "__main__":
    main()
