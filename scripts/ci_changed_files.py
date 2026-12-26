#!/usr/bin/env python3
"""Fail-open GitHub Actions path classifier: retain full CI for unproven change ranges.

The caller must checkout with fetch-depth: 0. If the event, commit range, or
Git graph cannot be proven, full validation remains mandatory.
"""
from __future__ import annotations

import os
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

_GOOGLE_LINE = re.compile(
    rb'^<meta name="google-site-verification" content="([A-Za-z0-9_-]{20,128})"[ \t]*/?>\n',
    re.MULTILINE,
)


# Recognize only the homepage's explicit, initial head prelude. This excludes
# inert nested content and malformed duplicate heads without depending on the
# permissive event parser to model browser HTML recovery.
_HEAD_PRELUDE = re.compile(
    rb'(?:<!doctype html>\n)?<html(?: lang="[A-Za-z0-9-]+")?>\n'
    rb'<head>\n<meta charset="utf-8">\n'
)


class _VerificationHead(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_head = False
        self.matches: list[tuple[bool, str | None]] = []

    def handle_starttag(self, tag, attrs):
        if tag == "head":
            self.in_head = True
        if tag == "meta":
            values = dict(attrs)
            if (values.get("name") or "").lower() == "google-site-verification":
                self.matches.append((self.in_head, values.get("content")))

    def handle_endtag(self, tag):
        if tag == "head" or tag == "body":
            self.in_head = False


_SHA = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args], cwd=root, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=False,
    )


def _verified_start(
    event: str, base: str, head: str, before: str, root: Path,
) -> str | None:
    if event == "pull_request":
        start = base
    elif event == "push":
        start = before
    else:  # workflow_dispatch, schedule, unknown events: full coverage
        return None

    if not _SHA.fullmatch(start or "") or not _SHA.fullmatch(head or ""):
        return None
    if _git(root, "cat-file", "-e", f"{start}^{{commit}}").returncode:
        return None
    if _git(root, "cat-file", "-e", f"{head}^{{commit}}").returncode:
        return None
    if _git(
        root, "merge-base", "--is-ancestor", start, head
    ).returncode:
        return None

    return start


def _strip_google_line(data: bytes) -> tuple[bytes, str | None] | None:
    # Fast path is intentionally restricted to the canonical standalone tag;
    # arbitrary HTML, scripts, other metadata, or malformed files still run full CI.
    tags = list(_GOOGLE_LINE.finditer(data))
    if len(tags) > 1 or (tags and not _HEAD_PRELUDE.fullmatch(data[:tags[0].start()])):
        return None
    token = tags[0][1].decode("ascii") if tags else None
    parser = _VerificationHead()
    try:
        parser.feed(data.decode("utf-8"))
        parser.close()
    except (UnicodeError, ValueError, AssertionError):
        return None
    if parser.matches != ([(True, token)] if token else []):
        return None
    return _GOOGLE_LINE.sub(b"", data), token


def site_verification_only(
    event: str, base: str, head: str, before: str, root: Path,
) -> bool:
    start = _verified_start(event, base, head, before, root)
    if start is None:
        return False
    diff = _git(root, "diff", "--raw", "--no-renames", "-z", start, head)
    if diff.returncode:
        return False
    fields = diff.stdout.split(b"\0")
    if len(fields) != 3 or fields[1:] != [b"site/index.html", b""]:
        return False
    modes = fields[0].split()
    if len(modes) != 5 or modes[:2] != [b":100644", b"100644"] or modes[-1] != b"M":
        return False
    old = _git(root, "show", f"{start}:site/index.html")
    new = _git(root, "show", f"{head}:site/index.html")
    if old.returncode or new.returncode:
        return False
    previous = _strip_google_line(old.stdout)
    proposed = _strip_google_line(new.stdout)
    return bool(previous and proposed and proposed[1] and
                previous[1] != proposed[1] and previous[0] == proposed[0])


def site_static_only(
    event: str, base: str, head: str, before: str, root: Path,
) -> bool:
    """True when a verifiable diff only touches regular files under site/."""
    start = _verified_start(event, base, head, before, root)
    if start is None:
        return False
    diff = _git(root, "diff", "--raw", "--no-renames", "-z", start, head)
    if diff.returncode or not diff.stdout.endswith(b"\0"):
        return False
    fields = diff.stdout[:-1].split(b"\0")
    if not fields or len(fields) % 2:
        return False
    for meta, path in zip(fields[::2], fields[1::2]):
        parts = meta.split()
        if len(parts) != 5 or not parts[0].startswith(b":"):
            return False
        old_mode, new_mode, status = parts[0][1:], parts[1], parts[4]
        if status not in (b"A", b"M", b"D"):
            return False
        if old_mode not in (b"000000", b"100644") or new_mode not in (b"000000", b"100644"):
            return False
        if not path.startswith(b"site/") or len(path) == len(b"site/"):
            return False
    return True


def needs_heavy_validation(
    event: str, base: str, head: str, before: str, root: Path,
) -> bool:
    """True unless a verifiable diff is restricted to regular Markdown and an existing standards lock."""
    start = _verified_start(event, base, head, before, root)
    if start is None:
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
    args = (
        os.environ.get("GITHUB_EVENT_NAME", ""),
        os.environ.get("PR_BASE_SHA", ""),
        os.environ.get("PR_HEAD_SHA", "") or os.environ.get("GITHUB_SHA", ""),
        os.environ.get("PUSH_BEFORE_SHA", ""),
        Path.cwd(),
    )
    heavy = needs_heavy_validation(*args)
    choice = "true" if heavy else "false"
    lane = "docs" if not heavy else (
        "site-verification" if site_verification_only(*args) else (
            "site-static" if site_static_only(*args) else "full"
        )
    )
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as f:
            f.write(f"heavy={choice}\nvalidation_lane={lane}\n")
    print(f"CI route: {lane}, heavy security analysis: {choice} (unknown ranges run full CI)")


if __name__ == "__main__":
    main()
