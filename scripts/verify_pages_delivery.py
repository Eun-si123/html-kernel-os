#!/usr/bin/env python3
"""Verify the delivery contract of the published boot lab, offline or over HTTP.

The browser Boot Lab is only real if the files GitHub Pages actually serves are
the files this repository commits and builds, reached through project-relative
URLs with media types a browser can execute. Today that is confirmed by hand in
a browser session; this is the part a machine can confirm on every build.

Two modes answer the same questions about two different surfaces:

  --artifact-dir public   the assembled Pages bundle that was uploaded
  --base https://...      the deployed site, fetched over HTTPS

What a pass proves
------------------
* every entry page returns 200 with an HTML media type, an encoding
  declaration, a viewport declaration and a document language;
* every same-origin URL those pages reference is relative, stays inside the
  published project path, and resolves to a served asset;
* each referenced asset carries the media type its extension requires, so
  ``.wasm`` is ``application/wasm`` and not a download;
* where a digest is pinned - the committed source file, the live ISO manifest,
  or the published compiler manifest - the served bytes match that digest, so a
  stale, partial or hand-edited deployment fails instead of looking fine;
* every checked ISO carries the ISO 9660 volume descriptor at sector 16;
* no page references one path under two different cache tokens.

Advisory findings stay separate from errors: large assets with no cache token
are reported because a changed file can pair with a cached copy, and the
cross-origin isolation headers are reported because their absence (not a
repository choice - GitHub Pages cannot send them) is why SharedArrayBuffer and
wasm threads are unavailable in the lab.

What a pass does NOT prove
--------------------------
No browser boot, no CPU execution, no user-click path, no mobile rendering and
no service-worker behaviour is exercised here. A green delivery report is not a
"LIVE BOOT PASS"; that evidence stays with the browser session and the QEMU
tests. Nor does this replace source-tree Gitleaks or
``scripts/verify_published_secrets.py``.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

SCHEMA_VERSION = 1
ROOT = Path(__file__).resolve().parents[1]

DEFAULT_BASE = "https://eun-si123.github.io/html-kernel-os/"
ENTRY_PAGES = ("index.html", "play.html", "live/index.html")
LIVE_MANIFEST = "html-kernel-live.json"
COMPILER_MANIFEST = "compiler/manifest.json"
# Repository directory -> published path prefix. The Pages workflow copies
# site/ to the published root and copies selected examples/ files unchanged.
REPO_MAPPINGS = (("site", ""), ("examples", "examples"))
CACHE_ADVISORY_BYTES = 512 * 1024
CHARSET_HEAD = 1024
SIGNATURE_OFFSET = 0x8001
SIGNATURE = b"CD001"
MAX_ASSET_BYTES = 16 * 1024 * 1024
USER_AGENT = "html-kernel-os-pages-delivery-check/1"
ERROR = "error"
WARNING = "warning"
INFO = "info"

# Extension -> media types that let a browser use the file for its purpose.
# Calibrated against what GitHub Pages serves for this repository (2026-12-13).
MEDIA_TYPES = {
    ".html": ("text/html",),
    ".htm": ("text/html",),
    ".css": ("text/css",),
    ".js": ("text/javascript", "application/javascript"),
    ".mjs": ("text/javascript", "application/javascript"),
    ".json": ("application/json",),
    ".wasm": ("application/wasm",),
    ".bin": ("application/octet-stream",),
    ".iso": ("application/octet-stream", "application/x-iso9660-image",
             "application/x-cd-image"),
    ".txt": ("text/plain",),
    ".md": ("text/plain", "text/markdown"),
    ".py": ("application/octet-stream", "text/x-python", "text/plain"),
    ".svg": ("image/svg+xml",),
    ".png": ("image/png",),
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".webp": ("image/webp",),
    ".ico": ("image/x-icon", "image/vnd.microsoft.icon"),
    ".webmanifest": ("application/manifest+json", "application/json"),
}
# Tags whose target the page loads itself; a broken one breaks the lab.
ASSET_ATTRIBUTES = {
    "script": "src",
    "link": "href",
    "img": "src",
    "source": "src",
    "iframe": "src",
    "video": "src",
    "audio": "src",
    "object": "data",
    "embed": "src",
}
NAV_TAG = "a"
# Literal same-origin file a script will fetch itself (emulator binary, BIOS,
# an imported module). A typo here fails only at boot, so it is checked too.
JS_ASSET = re.compile(r"""['"]([./][^'"\n\\$]*?\.(?:wasm|bin|iso|mjs|js|css|json))['"]""")
SCRIPT_SUFFIXES = (".js", ".mjs")
MAX_SCRIPT_BYTES = 1024 * 1024
HTML_LANG = re.compile(r"<html\b[^>]*\slang\s*=\s*[\"']([A-Za-z0-9_-]+)", re.IGNORECASE)
CHARSET = re.compile(rb"charset\s*=\s*[\"']?\s*utf-8", re.IGNORECASE)
VIEWPORT = re.compile(r"width\s*=\s*device-width", re.IGNORECASE)


class DeliveryError(Exception):
    """The check could not run to a verdict (bad arguments or unsafe input)."""


@dataclass(frozen=True)
class Fetched:
    path: str
    status: int
    media_type: str
    body: bytes | None
    length: int | None
    headers: dict[str, str]

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def digest(self) -> str | None:
        return hashlib.sha256(self.body).hexdigest() if self.body is not None else None


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    subject: str
    detail: str

    def row(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity,
                "subject": self.subject, "detail": self.detail}


class _RefParser(HTMLParser):
    """Collect the URLs a page loads and navigates to, with no JavaScript."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        values = {name.lower(): (value or "") for name, value in attrs}
        attribute = ASSET_ATTRIBUTES.get(tag)
        if attribute and values.get(attribute):
            self.references.append((tag, attribute, values[attribute]))
        elif tag == NAV_TAG and values.get("href"):
            self.references.append((tag, "href", values["href"]))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def media_type_for(path: str) -> tuple[str, ...]:
    suffix = Path(urlsplit(path).path).suffix.lower()
    return MEDIA_TYPES.get(suffix, ())


def bare_media_type(value: str) -> str:
    return value.split(";")[0].strip().lower()


def published_path(value: str) -> str | None:
    """Site-relative path for a URL, "" for the site root, None if it escapes.

    Percent escapes are decoded, "." and "" segments dropped and ".." refused,
    so a reference can never point outside the published project path.
    """
    parts: list[str] = []
    for piece in unquote(urlsplit(value).path).split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            return None
        parts.append(piece)
    return "/".join(parts)


def reference_path(value: str) -> str | None:
    """Path a page reference resolves to, with the site root as index.html."""
    resolved = published_path(value)
    if resolved is None:
        return None
    return resolved or "index.html"


def page_path(value: str) -> str:
    resolved = published_path(value)
    if resolved is None:
        raise DeliveryError("page path escapes the site: " + value)
    return resolved or "index.html"


class ArtifactSource:
    """Read the assembled Pages bundle from one local directory. No network."""

    mode = "artifact"

    def __init__(self, root: Path) -> None:
        if root.is_symlink() or not root.is_dir():
            raise DeliveryError("artifact directory missing or unsafe: " + str(root))
        self.root = root.resolve()

    def fetch(self, path: str, *, body: bool = True) -> Fetched:
        target = (self.root / path).resolve()
        if not target.is_relative_to(self.root):
            raise DeliveryError("artifact path escapes the bundle: " + path)
        if target.is_dir():
            target = target / "index.html"
        if target.is_symlink() or not target.is_file():
            return Fetched(path, 404, "", None, None, {})
        size = target.stat().st_size
        if size > MAX_ASSET_BYTES:
            raise DeliveryError(f"artifact file too large to check: {path}")
        expected = media_type_for(path)
        return Fetched(path, 200, expected[0] if expected else "",
                       target.read_bytes() if body else None, size, {})


class HttpSource:
    """Read the deployed site over HTTP(S), one request per path."""

    mode = "http"

    def __init__(self, base: str, timeout: float = 30.0) -> None:
        parts = urlsplit(base)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise DeliveryError("--base must be an http(s) URL")
        self.base = base if base.endswith("/") else base + "/"
        self.timeout = timeout
        self.requests = 0

    def url(self, path: str) -> str:
        return urljoin(self.base, path)

    def fetch(self, path: str, *, body: bool = True) -> Fetched:
        url = self.url(path)
        request = Request(url, headers={"User-Agent": USER_AGENT,
                                        "Cache-Control": "no-cache"})
        self.requests += 1
        try:
            with urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                headers = {name.lower(): value for name, value in response.headers.items()}
                declared = response.headers.get("Content-Length")
                length = int(declared) if declared and declared.isdigit() else None
                if length is not None and length > MAX_ASSET_BYTES:
                    data = None
                else:
                    data = response.read(MAX_ASSET_BYTES + 1)
                    if len(data) > MAX_ASSET_BYTES:
                        raise DeliveryError(f"response too large: {url}")
                    if length is None:
                        length = len(data)
                return Fetched(path, response.status,
                               bare_media_type(response.headers.get("Content-Type", "")),
                               data if body else None, length, headers)
        except HTTPError as error:
            return Fetched(path, error.code, "", None, None, {})
        except (URLError, TimeoutError, OSError) as error:
            raise DeliveryError(f"request failed for {url}: {error}") from error


class Checker:
    """Run the delivery contract against one source and collect findings."""

    def __init__(self, source, *, repo: Path | None) -> None:
        self.source = source
        self.repo = repo
        self.findings: list[Finding] = []
        self.assets: dict[str, Fetched] = {}
        self.pages: list[str] = []

    # -- helpers ---------------------------------------------------------
    def add(self, code: str, severity: str, subject: str, detail: str) -> None:
        self.findings.append(Finding(code, severity, subject, detail))

    def fetch(self, path: str, *, body: bool = True) -> Fetched:
        cached = self.assets.get(path)
        if cached is not None and (cached.body is not None or not body):
            return cached
        result = self.source.fetch(path, body=body)
        if body or cached is None:
            self.assets[path] = result
        return result

    def repo_file(self, published: str, *, examples: bool = True) -> Path | None:
        if self.repo is None:
            return None
        for directory, prefix in REPO_MAPPINGS:
            if not examples and directory == "examples":
                continue
            top = f"{prefix}/" if prefix else ""
            if top and not published.startswith(top):
                continue
            inside = published[len(top):]
            if not inside:
                continue
            candidate = self.repo / directory / inside
            if candidate.is_file() and not candidate.is_symlink():
                return candidate
        return None

    # -- page contract ---------------------------------------------------
    def check_pages(self, pages: list[str]) -> None:
        for page in pages:
            self.pages.append(page)
            result = self.fetch(page, body=True)
            if not result.ok:
                self.add("page.status", ERROR, page, f"HTTP {result.status}")
                continue
            actual = bare_media_type(result.media_type)
            if actual and actual not in MEDIA_TYPES[".html"]:
                self.add("page.media_type", ERROR, page,
                         f"served as {actual}, not HTML")
            if result.body is None:
                self.add("page.body", ERROR, page, "page body was not read")
                continue
            if not CHARSET.search(result.body[:CHARSET_HEAD]):
                self.add("page.charset", ERROR, page,
                         "no UTF-8 encoding declaration in the first 1024 bytes")
            text = result.body.decode("utf-8", "replace")
            if not VIEWPORT.search(text):
                self.add("page.viewport", ERROR, page,
                         "no <meta name=viewport content=width=device-width>")
            if not HTML_LANG.search(text):
                self.add("page.html_lang", ERROR, page, "no lang attribute on <html>")
            self.check_references(page, text)

    def check_references(self, page: str, text: str) -> None:
        parser = _RefParser()
        try:
            parser.feed(text)
        except Exception as error:  # noqa: BLE001 - uploaded HTML may be malformed
            self.add("page.parse", ERROR, page, f"HTML could not be parsed: {error}")
            return
        tokens: dict[str, set[str]] = {}
        base = "/" + page
        for tag, _, raw in parser.references:
            value = raw.strip()
            parts = urlsplit(value)
            if not value or value.startswith("#"):
                continue
            if parts.scheme in ("mailto", "tel", "data", "javascript"):
                continue
            if parts.scheme or value.startswith("//"):
                continue  # another origin; not part of this delivery
            subject = f"{page} -> {value}"
            severity = WARNING if tag == NAV_TAG else ERROR
            if parts.path.startswith("/"):
                self.add("ref.absolute", severity, subject,
                         "root-absolute URL works only at a domain root, "
                         "not at the published project path")
                continue
            # Resolve against the page's own directory, exactly as a browser does.
            path = published_path(urljoin(base, parts.path))
            if path is None:
                self.add("ref.escape", severity, subject,
                         "reference escapes the published project path")
                continue
            path = path or "index.html"
            if path == page:
                continue  # the page itself, e.g. a nav link back to it
            tokens.setdefault(path, set()).add(parts.query)
            result = self.fetch(path, body=False)
            self.check_asset(path, result, severity=severity, subject=subject)
            if result.ok:
                self.check_cache(path, parts.query, result)
        for path, values in tokens.items():
            if len(values) > 1:
                self.add("cache.mixed_version", ERROR, path,
                         "referenced with different cache tokens: "
                         + ", ".join(sorted(v or "(none)" for v in values)))

    def check_asset(self, path: str, result: Fetched, *, severity: str,
                    subject: str) -> None:
        if not result.ok:
            self.add("ref.missing", severity, subject, f"HTTP {result.status} for {path}")
            return
        expected = media_type_for(path)
        actual = bare_media_type(result.media_type)
        if expected:
            if actual and actual not in expected:
                self.add("ref.media_type", severity, subject,
                         f"served as {actual}, expected {' or '.join(expected)}")
            elif not actual and self.source.mode == "http":
                self.add("ref.media_type", severity, subject, "no content type served")
        if result.length == 0:
            self.add("ref.empty", severity, subject, "served with zero bytes")

    def check_cache(self, path: str, token: str, result: Fetched) -> None:
        if self.source.mode != "http":
            return
        suffix = Path(path).suffix.lower()
        if (not token and result.length and result.length >= CACHE_ADVISORY_BYTES
                and suffix in (".wasm", ".bin", ".iso", ".mjs", ".js", ".css")):
            # The Boot Lab compares the guest's serial output with the expected
            # text, so a stale ISO is caught at boot; a stale emulator binary is
            # not, because the page has nothing to compare it against.
            level = INFO if suffix == ".iso" else WARNING
            self.add("cache.unversioned_large", level, path,
                     f"{result.length} bytes served without a ?v= token; after a "
                     "deployment a changed file can pair with a cached copy for "
                     "the hosting cache lifetime")
        if not result.headers.get("cache-control"):
            self.add("cache.missing_header", WARNING, path,
                     "no cache-control header; refresh behaviour is unknown")

    # -- attested artifacts ---------------------------------------------
    def check_manifests(self) -> None:
        self.check_live_manifest()
        self.check_compiler_manifest()

    def check_live_manifest(self) -> None:
        result = self.fetch(LIVE_MANIFEST, body=True)
        if not result.ok:
            self.add("manifest.missing", ERROR, LIVE_MANIFEST,
                     f"HTTP {result.status}; the published ISO is not attested")
            return
        try:
            manifest = json.loads((result.body or b"").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            self.add("manifest.invalid", ERROR, LIVE_MANIFEST, f"not valid JSON: {error}")
            return
        if not isinstance(manifest, dict):
            self.add("manifest.invalid", ERROR, LIVE_MANIFEST, "not a JSON object")
            return
        image = manifest.get("image")
        digest = manifest.get("image_sha256")
        size = manifest.get("image_bytes")
        if not isinstance(image, str) or not isinstance(digest, str):
            self.add("manifest.invalid", ERROR, LIVE_MANIFEST,
                     "image / image_sha256 missing")
        else:
            published = page_path(image)
            iso = self.fetch(published, body=True)
            if not iso.ok:
                self.add("manifest.iso_missing", ERROR, published,
                         f"HTTP {iso.status} for the attested ISO")
            else:
                actual = iso.digest()
                if actual is not None and actual != digest:
                    self.add("manifest.iso_sha256", ERROR, published,
                             f"served {actual}, manifest attests {digest}")
                if isinstance(size, int) and iso.length is not None and iso.length != size:
                    self.add("manifest.iso_bytes", ERROR, published,
                             f"served {iso.length} bytes, manifest attests {size}")
        for digest_key, path_key in (("user_source_sha256", "user_source"),
                                     ("kernel_source_sha256", "kernel_source")):
            pinned = manifest.get(digest_key)
            source_path = manifest.get(path_key)
            if not isinstance(pinned, str) or not isinstance(source_path, str):
                continue
            published = page_path(source_path)
            source = self.fetch(published, body=True)
            if not source.ok:
                self.add("manifest.source_missing", ERROR, published,
                         f"HTTP {source.status} for {source_path}")
                continue
            actual = source.digest()
            if actual is not None and actual != pinned:
                self.add("manifest.source_sha256", ERROR, published,
                         f"served {actual}, manifest attests {pinned}")
        embedded = manifest.get("embedded_source_sha256")
        user = manifest.get("user_source_sha256")
        if isinstance(embedded, str) and isinstance(user, str) and embedded != user:
            self.add("manifest.inconsistent", ERROR, LIVE_MANIFEST,
                     "embedded source digest differs from the published user source")

    def check_compiler_manifest(self) -> None:
        result = self.fetch(COMPILER_MANIFEST, body=True)
        if not result.ok:
            self.add("compiler_manifest.missing", WARNING, COMPILER_MANIFEST,
                     f"HTTP {result.status}; the published compiler is not attested")
            return
        try:
            manifest = json.loads((result.body or b"").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            self.add("compiler_manifest.invalid", ERROR, COMPILER_MANIFEST,
                     f"not valid JSON: {error}")
            return
        files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(files, dict):
            self.add("compiler_manifest.invalid", ERROR, COMPILER_MANIFEST,
                     "files mapping missing")
            return
        for name, entry in sorted(files.items()):
            if not isinstance(entry, dict):
                self.add("compiler_manifest.invalid", ERROR, COMPILER_MANIFEST,
                         f"{name}: entry is not an object")
                continue
            published = page_path(f"compiler/{name}")
            served = self.fetch(published, body=True)
            if not served.ok:
                self.add("compiler_manifest.missing_file", ERROR, published,
                         f"HTTP {served.status}")
                continue
            actual = served.digest()
            pinned = entry.get("sha256")
            if isinstance(pinned, str) and actual is not None and actual != pinned:
                self.add("compiler_manifest.sha256", ERROR, published,
                         f"served {actual}, manifest attests {pinned}")
            pinned_bytes = entry.get("bytes")
            if (isinstance(pinned_bytes, int) and served.length is not None
                    and served.length != pinned_bytes):
                self.add("compiler_manifest.bytes", ERROR, published,
                         f"served {served.length} bytes, manifest attests {pinned_bytes}")
            local = (self.repo / "compiler" / name) if self.repo else None
            if local is not None and local.is_file() and actual is not None:
                if sha256_hex(local.read_bytes()) != actual:
                    severity = ERROR if self.source.mode == "artifact" else INFO
                    self.add("compiler_manifest.repo_drift", severity, published,
                             "published compiler file differs from this checkout")

    def check_iso_signatures(self) -> None:
        for path in sorted(self.assets):
            if Path(path).suffix.lower() != ".iso":
                continue
            result = self.assets[path]
            if not result.ok:
                continue
            if result.body is None:
                if self.source.mode != "artifact":
                    continue  # do not download every 4 MiB ISO over the network
                result = self.fetch(path, body=True)
            if result.body is None:
                continue
            if result.body[SIGNATURE_OFFSET:SIGNATURE_OFFSET + len(SIGNATURE)] != SIGNATURE:
                self.add("iso.signature", ERROR, path,
                         "no ISO 9660 volume descriptor signature at sector 16")

    def check_script_assets(self) -> None:
        """Every same-origin file a served script names must exist and be usable.

        The emulator binary, the BIOS images and imported ES modules are only
        named inside JavaScript, so a wrong path there breaks the lab at boot
        with nothing in the HTML to catch it.
        """
        scripts = [path for path, result in sorted(self.assets.items())
                   if result.ok and Path(path).suffix.lower() in SCRIPT_SUFFIXES]
        for script in scripts:
            result = self.fetch(script, body=True)
            if result.body is None or len(result.body) > MAX_SCRIPT_BYTES:
                continue
            text = result.body.decode("utf-8", "replace")
            base = "/" + script.rpartition("/")[0]
            seen: set[str] = set()
            for match in JS_ASSET.finditer(text):
                literal = match.group(1)
                if "${" in literal or "<" in literal:
                    continue
                path = published_path(urljoin(base + "/x", literal))
                if not path or path in seen:
                    continue
                seen.add(path)
                subject = f"{script} -> {literal}"
                asset = self.fetch(path, body=False)
                self.check_asset(path, asset, severity=ERROR, subject=subject)
                if asset.ok:
                    self.check_cache(path, urlsplit(literal).query, asset)

    def check_published_sources(self) -> None:
        """Anything this delivery checked must be byte-identical to the commit.

        In artifact mode the bundle was built from this checkout, so a
        difference is an error. On the live site the published build may
        legitimately lag the local HEAD, so a difference is reported as drift.
        """
        if self.repo is None:
            return
        severity = ERROR if self.source.mode == "artifact" else WARNING
        code = "artifact.repo_mismatch" if severity == ERROR else "artifact.repo_drift"
        for path in sorted(self.assets):
            local = self.repo_file(path)
            if local is None:
                continue
            served = self.fetch(path, body=True)
            if not served.ok:
                continue
            if served.digest() != sha256_hex(local.read_bytes()):
                self.add(code, severity, path,
                         f"served bytes differ from committed {local.relative_to(self.repo).as_posix()}")

    def report_headers(self) -> None:
        if not self.pages:
            return
        page = self.assets.get(self.pages[0])
        if page is None or not page.ok:
            return
        opener = page.headers.get("cross-origin-opener-policy", "(absent)")
        embedder = page.headers.get("cross-origin-embedder-policy", "(absent)")
        self.add("headers.cross_origin_isolation", INFO, page.path,
                 f"cross-origin-opener-policy={opener}, "
                 f"cross-origin-embedder-policy={embedder}; without both, "
                 "SharedArrayBuffer and wasm threads stay unavailable")

    # -- report ----------------------------------------------------------
    def run(self, pages: list[str]) -> dict:
        self.check_pages(pages)
        self.check_script_assets()
        self.check_manifests()
        self.check_iso_signatures()
        self.check_published_sources()
        if self.source.mode == "http":
            self.report_headers()
        return self.report()

    def report(self) -> dict:
        unique: dict[tuple[str, str, str], Finding] = {}
        for finding in self.findings:
            unique.setdefault((finding.code, finding.severity, finding.subject), finding)
        counts = {ERROR: 0, WARNING: 0, INFO: 0}
        for finding in unique.values():
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
        rows = [finding.row() for finding in sorted(
            unique.values(), key=lambda f: (f.severity != ERROR, f.code, f.subject))]
        assets = [{"path": path, "status": result.status,
                   "media_type": result.media_type, "bytes": result.length,
                   "sha256": result.digest()}
                  for path, result in sorted(self.assets.items())]
        return {
            "schema_version": SCHEMA_VERSION,
            "mode": self.source.mode,
            "entry_pages": self.pages,
            "checked_assets": len(assets),
            "counts": counts,
            "findings": rows,
            "assets": assets,
        }


def summarize(report: dict) -> str:
    counts = report["counts"]
    lines = [
        f"Pages delivery check ({report['mode']}): "
        f"{counts.get(ERROR, 0)} error(s), {counts.get(WARNING, 0)} warning(s), "
        f"{counts.get(INFO, 0)} note(s) across {report['checked_assets']} asset(s)"]
    for finding in report["findings"]:
        if finding["severity"] == INFO:
            continue
        lines.append(f"  [{finding['severity'].upper()}] {finding['code']}: "
                     f"{finding['subject']} - {finding['detail']}")
    if counts.get(ERROR):
        lines.append("FAIL: the published site does not satisfy the delivery contract.")
    else:
        lines.append("No delivery-contract error. This is not a browser boot result.")
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify the published boot lab delivery contract.",
        epilog="Pass at most one of --artifact-dir or --base. "
               "A pass is a delivery result, not a browser boot.")
    parser.add_argument("--artifact-dir", type=Path,
                        help="assembled Pages bundle to check without network")
    parser.add_argument("--base", default=None,
                        help=f"deployed site root (default {DEFAULT_BASE})")
    parser.add_argument("--page", action="append", default=[],
                        help="entry page path, repeatable "
                             f"(default: {', '.join(ENTRY_PAGES)})")
    parser.add_argument("--repo", type=Path, default=ROOT,
                        help="checkout whose site/ and examples/ must be published")
    parser.add_argument("--no-repo", action="store_true",
                        help="skip comparison with the local checkout")
    parser.add_argument("--timeout", type=float, default=30.0,
                        help="per-request timeout in seconds for --base")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    parser.add_argument("--report-out", type=Path, default=None,
                        help="write the JSON report to this path")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.artifact_dir and args.base:
        print("error: pass at most one of --artifact-dir or --base", file=sys.stderr)
        return 2
    repo = None if args.no_repo else args.repo.absolute()
    if repo is not None and not repo.is_dir():
        print(f"error: --repo is not a directory: {repo}", file=sys.stderr)
        return 2
    try:
        source = (ArtifactSource(args.artifact_dir) if args.artifact_dir
                  else HttpSource(args.base or DEFAULT_BASE, timeout=args.timeout))
        pages = [page_path(page) for page in (args.page or ENTRY_PAGES)]
        checker = Checker(source, repo=repo)
        started = time.monotonic()
        report = checker.run(pages)
    except DeliveryError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    report["seconds"] = round(time.monotonic() - started, 3)
    if isinstance(source, HttpSource):
        report["base"] = source.base
        report["requests"] = source.requests
    else:
        report["artifact_dir"] = str(args.artifact_dir)
    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else summarize(report))
    return 1 if report["counts"].get(ERROR) else 0


if __name__ == "__main__":
    sys.exit(main())
