#!/usr/bin/env python3
"""Check local Markdown links, section anchors and the Boot Lab demo count (no network)."""
from __future__ import annotations

import html
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
# Documents whose presence is part of the documentation contract. Every other
# Markdown file in the checkout is discovered by document_paths().
REQUIRED_DOCS = [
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
# Directories never scanned for Markdown: VCS metadata, generated output, and
# the pinned agent-standards copies under .agents/ (checked by check_standards.py).
EXCLUDED_DIRS = {".git", "build", "node_modules", ".agents"}
LINK = re.compile(r"(!?)\[([^\[\]]+)\]\(([^)\n]+)\)")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
HTML_ID = re.compile(r"""\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
LINE_FRAGMENT = re.compile(r"L(\d+)(?:-L?(\d+))?")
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


def _fence_mask(lines: list[str]) -> list[bool]:
    """True for each line that belongs to a fenced code block, fences included."""
    mask = [False] * len(lines)
    in_fence = False
    fence_char = ""
    fence_len = 0
    for i, line in enumerate(lines):
        match = FENCE.match(line)
        if match:
            marker = match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            mask[i] = True
            continue
        mask[i] = in_fence
    return mask


def _blank_code_spans(text: str) -> str:
    """Replace `code` spans (any backtick run length) with spaces, keeping newlines."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] != "`":
            out.append(text[i])
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        run = j - i
        k = j
        end = -1
        while k < n:
            if text[k] == "`":
                m = k
                while m < n and text[m] == "`":
                    m += 1
                if m - k == run:
                    end = m
                    break
                k = m
            else:
                k += 1
        if end == -1:
            out.append(text[i:j])
            i = j
        else:
            out.append(re.sub(r"[^\n]", " ", text[i:end]))
            i = end
    return "".join(out)


def _scannable_text(markdown: str) -> str:
    """Markdown with fenced code, inline code spans and HTML comments blanked."""
    lines = markdown.splitlines()
    mask = _fence_mask(lines)
    text = "\n".join("" if mask[i] else line for i, line in enumerate(lines))
    text = COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    return _blank_code_spans(text)


def _link_target(raw: str) -> str:
    target = raw.strip()
    if target.startswith("<") and ">" in target:
        return target[1:target.index(">")]
    match = re.match(r"^(\S+)\s+[\"'(].*$", target)
    return match.group(1) if match else target


def local_links(markdown: str) -> list[str]:
    """Targets of inline links and images outside fenced code; link text may wrap lines."""
    return [_link_target(m.group(3)) for m in LINK.finditer(_scannable_text(markdown))]


def _plain_heading(text: str) -> str:
    """Visible heading text as GitHub's anchor filter reads it.

    Code spans keep their characters (so `<let>` stays in the text); raw HTML
    tags, emphasis markers and image syntax contribute no text.
    """
    saved: list[str] = []

    def keep(match: re.Match[str]) -> str:
        saved.append(match.group(2))
        return f"\x00{len(saved) - 1}\x00"

    text = re.sub(r"(`+)(.+?)\1", keep, text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\[[^\]]*\]", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\*\*?|__", "", text)
    text = html.unescape(text)
    return re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m.group(1))], text)


def github_slug(heading: str) -> str:
    """Anchor GitHub generates for a heading.

    Lowercase, keep letters/digits/space/'-'/'_', turn each space into '-'
    (runs of spaces therefore stay as runs of hyphens).
    """
    text = _plain_heading(heading).strip().lower()
    kept = [ch for ch in text if ch in " -_" or ch.isalnum()]
    return "".join(kept).replace(" ", "-")


def heading_anchors(markdown: str) -> set[str]:
    """Section anchors GitHub generates for a Markdown document, plus explicit HTML ids."""
    lines = markdown.splitlines()
    mask = _fence_mask(lines)
    anchors: set[str] = set()
    used: dict[str, int] = {}

    def add(slug: str) -> None:
        if slug in used:
            count = used[slug]
            while f"{slug}-{count}" in used:
                count += 1
            used[slug] = count + 1
            slug = f"{slug}-{count}"
        else:
            used[slug] = 1
        anchors.add(slug)

    for i, line in enumerate(lines):
        if mask[i]:
            continue
        match = ATX_HEADING.match(line)
        if match:
            add(github_slug(match.group(2)))
            continue
        if (i + 1 < len(lines) and line.strip() and not mask[i + 1]
                and not re.match(r"^\s*[-*+]\s", line)
                and not line.lstrip().startswith(("|", ">"))
                and SETEXT_UNDERLINE.match(lines[i + 1])):
            add(github_slug(line))
    unfenced = "\n".join(line for i, line in enumerate(lines) if not mask[i])
    unfenced = COMMENT.sub("", unfenced)
    for match in HTML_ID.finditer(unfenced):
        anchors.add(match.group(1))
    return anchors


def document_paths(root: Path) -> list[str]:
    """Every Markdown document in the checkout, minus EXCLUDED_DIRS, as sorted POSIX paths."""
    root = Path(root)
    found = []
    for path in root.rglob("*.md"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in EXCLUDED_DIRS for part in rel_parts[:-1]):
            continue
        found.append(path.relative_to(root).as_posix())
    return sorted(set(found))


def repository_docs(root: Path) -> list[str]:
    """Required contract documents plus every discovered Markdown document."""
    return sorted(set(REQUIRED_DOCS) | set(document_paths(root)))


def _line_count(path: Path) -> int | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:8000]:
        return None
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def validate_file(root: Path, rel: str) -> list[str]:
    doc = root / rel
    if not doc.is_file():
        return [f"{rel}: missing documentation file"]
    root_resolved = root.resolve()
    text = doc.read_text(encoding="utf-8")
    anchors: set[str] | None = None
    target_anchors: dict[Path, set[str]] = {}
    errors = []
    for link in local_links(text):
        if not link or link.startswith("//") or link.startswith(REMOTE):
            continue
        if link.startswith("#"):
            fragment = unquote(link[1:])
            if fragment:
                if anchors is None:
                    anchors = heading_anchors(text)
                if fragment not in anchors:
                    errors.append(f"{rel}: broken anchor {link}")
            continue
        parts = urlsplit(link)
        path = unquote(parts.path)
        if not path:
            continue
        target = (doc.parent / path).resolve()
        if not target.is_relative_to(root_resolved) or not target.exists():
            errors.append(f"{rel}: invalid local link {link}")
            continue
        fragment = unquote(parts.fragment)
        if not fragment or target.is_dir():
            continue
        if target.suffix.lower() in (".md", ".markdown"):
            if target not in target_anchors:
                target_anchors[target] = heading_anchors(target.read_text(encoding="utf-8"))
            if fragment not in target_anchors[target]:
                errors.append(f"{rel}: broken anchor {link}")
        else:
            line_match = LINE_FRAGMENT.fullmatch(fragment)
            if line_match:
                start = int(line_match.group(1))
                end = int(line_match.group(2) or start)
                total = _line_count(target)
                if total is not None and (start < 1 or end < start or end > total):
                    errors.append(f"{rel}: invalid line anchor {link}")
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


def validate_repository(root: Path) -> list[str]:
    """Every documentation check for the checkout: links, anchors and demo counts."""
    errors = []
    for rel in repository_docs(root):
        errors.extend(validate_file(root, rel))
    errors.extend(validate_boot_lab_demo_counts(root))
    return errors


def main() -> int:
    errors = validate_repository(ROOT)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        print(f"Documentation checks FAILED: {len(errors)} errors", file=sys.stderr)
        return 1
    print(f"Documentation links OK: {len(repository_docs(ROOT))} documents")
    print(f"Boot Lab demo count OK: {boot_lab_demo_count(ROOT)} demos in {PLAY_HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
