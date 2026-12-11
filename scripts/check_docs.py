#!/usr/bin/env python3
"""Check local Markdown links and the documented Boot Lab demo count (no network)."""
from __future__ import annotations

from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCS = [
    "README.md", "AGENTS.md", "CODEMAP.md", "CLAUDE.md",
    ".github/copilot-instructions.md",
    "docs/README.md", "docs/STATUS.md", "docs/VALIDATION.md",
    "docs/ARCHITECTURE.md", "docs/DECISIONS.md",
    "docs/ROADMAP.md", "docs/LANGUAGE_DESIGN.md", "docs/PROJECT_RISKS.md",
    "docs/PERFORMANCE.md",
    "docs/AGENT_GOVERNANCE.md", "docs/AGENT_WORK_QUEUE.md",
    "docs/AGENT_MEMORY.md", "docs/AGENT_COMMIT_IDENTITY.md",
    "docs/NATIVE_BACKEND.md", "docs/N2_NATIVE_BACKEND.md",
    "docs/N3_NATIVE_BACKEND.md", "docs/N4_NATIVE_BACKEND.md",
    "agent-evals/README.md",
]
LINK = re.compile(r"(?<!!)\[[^\]\n]+\]\(([^)\n]+)\)")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
REMOTE = ("http:", "https:", "mailto:", "tel:", "data:")

PLAY_HTML = "site/play.html"
DEMO_SELECT = re.compile(r'<select[^>]*\bid="kernel-demo"[^>]*>(.*?)</select>', re.DOTALL)
DEMO_OPTION = re.compile(r'<option\b[^>]*\bvalue="[^"]+"')
# Public documents that state how many demos the browser Boot Lab offers.
# Each pattern must capture that number, so a stale count fails instead of drifting.
DEMO_COUNT_CLAIMS = {
    "README.md": re.compile(r"\bBoot Lab[^.\n]{0,80}?(\d+) demos"),
    "docs/STATUS.md": re.compile(r"public Boot Lab now has (\d+) demos"),
}


def local_links(markdown: str) -> list[str]:
    in_fence = False
    fence_char = ""
    fence_len = 0
    found = []
    for line in markdown.splitlines():
        match = FENCE.match(line)
        if match:
            marker = match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if in_fence:
            continue
        found.extend(m.group(1).split(' "')[0] for m in LINK.finditer(line))
    return found


def validate_file(root: Path, rel: str) -> list[str]:
    doc = root / rel
    if not doc.is_file():
        return [f"{rel}: missing documentation file"]
    errors = []
    for link in local_links(doc.read_text(encoding="utf-8")):
        if not link or link.startswith(("#", "//")) or link.startswith(REMOTE):
            continue
        path = unquote(urlsplit(link).path)
        if not path:
            continue
        target = (doc.parent / path).resolve()
        if not target.is_relative_to(root.resolve()) or not target.exists():
            errors.append(f"{rel}: invalid local link {link}")
    return errors


def boot_lab_demo_count(root: Path) -> int:
    """Count the demo options the browser Boot Lab demo picker actually offers."""
    page = root / PLAY_HTML
    if not page.is_file():
        raise ValueError(f"{PLAY_HTML}: missing browser Boot Lab page")
    match = DEMO_SELECT.search(page.read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"{PLAY_HTML}: no demo picker select#kernel-demo")
    return len(DEMO_OPTION.findall(match.group(1)))


def validate_boot_lab_demo_counts(root: Path) -> list[str]:
    """Compare each documented Boot Lab demo count with site/play.html."""
    try:
        actual = boot_lab_demo_count(root)
    except ValueError as error:
        return [str(error)]
    errors = []
    for rel, pattern in DEMO_COUNT_CLAIMS.items():
        doc = root / rel
        if not doc.is_file():
            errors.append(f"{rel}: missing documentation file")
            continue
        claims = [int(value) for value in pattern.findall(doc.read_text(encoding="utf-8"))]
        if not claims:
            errors.append(f"{rel}: no Boot Lab demo count matched {pattern.pattern}")
        for claim in claims:
            if claim != actual:
                errors.append(
                    f"{rel}: public Boot Lab claimed {claim} demos, but "
                    f"{PLAY_HTML} offers {actual}")
    return errors


def main() -> int:
    errors = []
    for name in DOCS:
        errors.extend(validate_file(ROOT, name))
    errors.extend(validate_boot_lab_demo_counts(ROOT))
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        print(f"Documentation checks FAILED: {len(errors)} errors", file=sys.stderr)
        return 1
    print(f"Documentation links OK: {len(DOCS)} documents")
    print(f"Boot Lab demo count OK: {boot_lab_demo_count(ROOT)} demos in {PLAY_HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
