"""Single source of truth for the HTMLK target x feature support matrix.

One checked HTML-shaped language is delivered to four targets:

* **linux** (``--target linux``) -- userspace C / direct x86-64 ELF, stdout;
* **kernel** (``--target kernel``) -- freestanding C / direct object, port I/O;
* **ring3** (``--target user``) -- the ``int 0x80`` register ABI HKEX image;
* **browser** -- the ``/live/`` workbench: the same canonical Python front end
  inside Pyodide, then the typed IR through ``site/live/x86.mjs``.

``FEATURE_SUPPORT`` is the one copy of the 24 x 4 table. ``docs/TARGET_PARITY.md``
prints it and ``tests/test_target_parity.py`` re-derives every cell by driving
the real front ends for that target. This module imports nothing (no compiler
module, no front end), so ``compiler.diagnostics`` can publish it as
``capabilities()["target_support"]`` without a cycle and the tests can treat it
as ground truth.

Names: the matrix column ``ring3`` is spelled ``user`` on the compiler CLI and
in ``describe()["supported_targets"]`` (``kernel``, ``linux``, ``user``); the
``browser`` column is the ``/live/`` page, not a compiler target. ``ALIASES``
and ``canonical_target()`` map between the two spellings instead of guessing.
"""
from __future__ import annotations

TARGETS = ("linux", "kernel", "ring3", "browser")

#: Meaning of one matrix cell.
STATES = {
    "full": "compiles and runs with no extra restriction on that target",
    "bounded": "compiles, but a documented privilege bound can still refuse a program",
    "none": "refused with a named diagnostic code, never lowered",
    "ring3": "accepted only where a Ring3 exit status exists",
}

#: Matrix column -> the compiler's own ``--target`` spelling. The browser
#: column is a page, not a compiler target, so it has no spelling here.
COMPILER_TARGET = {"linux": "linux", "kernel": "kernel", "ring3": "user"}

#: Column -> alias published beside the matrix (describe capabilities).
ALIASES = {
    "ring3": "user",
    "browser": "browser (/live/ page, not a compiler target)",
}

#: feature -> target -> support state, in docs/TARGET_PARITY.md row order.
FEATURE_SUPPORT = {
    "int_types": dict.fromkeys(TARGETS, "full"),
    "arithmetic": dict.fromkeys(TARGETS, "full"),
    "bitwise": dict.fromkeys(TARGETS, "full"),
    "logic": dict.fromkeys(TARGETS, "full"),
    "branches": dict.fromkeys(TARGETS, "full"),
    "branch_chain": dict.fromkeys(TARGETS, "full"),
    # M2-UX21: <switch> lowers to the same if/else tree while parsing, so every
    # target -- including the browser IR -- carries it with no new node.
    "switch": dict.fromkeys(TARGETS, "full"),
    "loops": dict.fromkeys(TARGETS, "full"),
    "arrays": dict.fromkeys(TARGETS, "full"),
    "functions": dict.fromkeys(TARGETS, "full"),
    # M2-UX22: the browser IR schema and site/live/x86.mjs carry struct
    # declarations, field reads and writes.
    "structs": dict.fromkeys(TARGETS, "full"),
    # M2-UX28: one whole struct value (return, by-value parameter, copy, array
    # element, nested member) is one block of slots on every target.
    "struct_values": dict.fromkeys(TARGETS, "full"),
    # M2-UX26: == / != lower to per-slot comparisons, so every target carries
    # them with no new node.
    "struct_equality": dict.fromkeys(TARGETS, "full"),
    # M2-UX27: bool is one canonical 0/1 slot the same way on every target.
    "bool": dict.fromkeys(TARGETS, "full"),
    # <import> is a pre-parse resolution step over real files; the browser
    # editor compiles one in-memory document and refuses it (HK230_IMPORT).
    "modules": {"linux": "full", "kernel": "full", "ring3": "full", "browser": "none"},
    # `htmlk bundle --library` rewrites app + library into one self-contained
    # document, so reusable functions reach every target; the browser cell is
    # bounded by the editor's 4096-byte input, not by a missing file system.
    "library_bundle": {"linux": "full", "kernel": "full", "ring3": "full",
                       "browser": "bounded"},
    "text_output": {"linux": "full", "kernel": "full", "ring3": "bounded",
                    "browser": "bounded"},
    "numeric_report": {"linux": "full", "kernel": "full", "ring3": "bounded",
                       "browser": "bounded"},
    # <halt code> is a Linux process exit status and a Ring3 exit status; the
    # kernel target has no such channel and refuses it (HK211_TARGET).
    "halt_code": {"linux": "full", "kernel": "none", "ring3": "ring3",
                  "browser": "ring3"},
    # <input> reads the Linux process's stdin/argv; kernel, Ring3 and browser
    # have no input channel and refuse it by name (HK211_TARGET).
    "input": {"linux": "full", "kernel": "none", "ring3": "none",
              "browser": "none"},
    # <read> fills a Linux bytes buffer from stdin; Linux-only like <input>.
    "read": {"linux": "full", "kernel": "none", "ring3": "none",
             "browser": "none"},
    # bytes buffers are fixed-length Linux stack byte storage; kernel, Ring3
    # and browser have no Linux output channel and refuse them (HK211_TARGET).
    "bytes": {"linux": "full", "kernel": "none", "ring3": "none",
              "browser": "none"},
    # Bounded recursion (max_depth, 4 MiB stack budget, exit 68) is Linux-only;
    # other targets refuse cycles and max_depth by name (HK211_TARGET).
    "recursion": {"linux": "full", "kernel": "none", "ring3": "none",
                  "browser": "none"},
    "diagnostics": dict.fromkeys(TARGETS, "full"),
}

FEATURES = tuple(FEATURE_SUPPORT)

#: Every outright refused (``none``) cell, keyed ``"feature.target"`` -> code.
REFUSALS = {
    "modules.browser": "HK230_IMPORT",
    "halt_code.kernel": "HK211_TARGET",
    "input.kernel": "HK211_TARGET",
    "input.ring3": "HK211_TARGET",
    "input.browser": "HK211_TARGET",
    "read.kernel": "HK211_TARGET",
    "read.ring3": "HK211_TARGET",
    "read.browser": "HK211_TARGET",
    "bytes.kernel": "HK211_TARGET",
    "bytes.ring3": "HK211_TARGET",
    "bytes.browser": "HK211_TARGET",
    "recursion.kernel": "HK211_TARGET",
    "recursion.ring3": "HK211_TARGET",
    "recursion.browser": "HK211_TARGET",
}

#: Named codes that bound a ``bounded`` cell: the cell compiles, but a program
#: crossing the target's privilege bound is refused with one of these codes.
#: An empty tuple means the bound has no diagnostic code (see BOUNDED_REASONS).
BOUNDED_CODES = {
    "library_bundle.browser": (),
    "text_output.ring3": ("HK214_USER_TEXT", "HK210_USER_TARGET"),
    "text_output.browser": ("HK214_USER_TEXT", "HK210_USER_TARGET"),
    "numeric_report.ring3": ("HK210_USER_TARGET",),
    "numeric_report.browser": ("HK210_USER_TARGET",),
}

#: One line per ``bounded`` cell saying what the bound is.
BOUNDED_REASONS = {
    "library_bundle.browser": ("one /live/ document is limited to the 4096-byte "
                               "editor input (site/live/editor.mjs SOURCE_LIMIT; "
                               "refused before compiling, no HK code)"),
    "text_output.ring3": ("one line of 1..95 printable ASCII bytes per report; reports "
                          "stream under the mandatory x2APIC CPU-time limit; final "
                          "<print> then <halt/>"),
    "text_output.browser": ("one line of 1..95 printable ASCII bytes; at most 8 reports "
                            "(the v86 guest has no user timer); final <print> then <halt/>"),
    "numeric_report.ring3": ("reports stream (no count cap) under the mandatory x2APIC "
                             "CPU-time limit; final <print> then <halt/>"),
    "numeric_report.browser": ("at most 8 reports (the v86 guest has no user timer); "
                               "final <print> then <halt/>"),
}

#: Named diagnostic codes this matrix cites. HK214_USER_TEXT and
#: HK203_ARRAY_SCALAR are the two dedicated codes #484 (Blood PR-B) gave the
#: last HK100_COMPILE fall-throughs; the rest are target refusals.
REJECTION_CODES = {
    "HK211_TARGET": ("a feature or attribute is supported on another target only "
                      "(Linux-only input/read/bytes/recursion/array references, "
                      "kernel halt code, Ring3/browser newline=false and stream=stderr)"),
    "HK230_IMPORT": "the /live/ browser workbench compiles one in-memory document and refuses <import> (no file system)",
    "HK210_USER_TARGET": ("Ring3/browser report contract: a final unconditional <print> "
                          "immediately before <halt/>; the browser /live/ guest (no user "
                          "timer) also allows at most 8 reports"),
    "HK214_USER_TEXT": "Ring3/browser text <print> is one line of 1..95 printable ASCII bytes (the compiler adds the final LF)",
    "HK203_ARRAY_SCALAR": 'an array name used where one scalar value belongs, on every target; the only whole-array argument is the Linux-only params="a:u64[]" reference form',
}


def canonical_target(name: str) -> str:
    """Return the matrix column for a target name or alias.

    Accepts the four column names and the compiler spelling ``user`` for the
    ``ring3`` column (case-insensitive). Anything else raises ValueError rather
    than guessing a column, so a caller cannot silently query a nonexistent
    target.
    """
    key = str(name).strip().lower()
    if key in TARGETS:
        return key
    for column, compiler_name in COMPILER_TARGET.items():
        if key == compiler_name:
            return column
    raise ValueError(
        f"unknown target {name!r}: expected one of {', '.join(TARGETS)} "
        f"or the compiler alias 'user' for 'ring3'")


def support(feature: str, target: str) -> str:
    """One cell: ``full``, ``bounded``, ``none`` or ``ring3``.

    ``target`` accepts the compiler alias ``user`` for the ``ring3`` column.
    """
    if feature not in FEATURE_SUPPORT:
        raise ValueError(
            f"unknown feature {feature!r}: expected one of {', '.join(FEATURES)}")
    return FEATURE_SUPPORT[feature][canonical_target(target)]


def refusal_code(feature: str, target: str) -> str | None:
    """The named code that refuses this cell (``none``), or ``None`` if accepted."""
    column = canonical_target(target)
    if support(feature, column) != "none":
        return None
    return REFUSALS[f"{feature}.{column}"]


def target_support(target: str | None = None, feature: str | None = None):
    """Query the canonical target support matrix.

    * ``target_support()`` -- the whole JSON-ready table: ``targets``,
      ``aliases``, ``states``, ``features`` (feature -> target -> state),
      ``refusals`` (``"feature.target"`` -> code) and ``bounded_codes``.
    * ``target_support("kernel")`` -- one column: ``{feature: state}``;
      ``"user"`` is the alias of the ``ring3`` column.
    * ``target_support("user", "bytes")`` -- one cell: the state string.
    """
    if target is None:
        if feature is not None:
            raise ValueError("target_support() needs a target to look up a feature")
        return {
            "targets": list(TARGETS),
            "aliases": dict(ALIASES),
            "states": dict(STATES),
            "features": {name: dict(cells) for name, cells in FEATURE_SUPPORT.items()},
            "refusals": dict(REFUSALS),
            "bounded_codes": {cell: list(codes) for cell, codes in BOUNDED_CODES.items()},
        }
    column = canonical_target(target)
    if feature is None:
        return {name: cells[column] for name, cells in FEATURE_SUPPORT.items()}
    return support(feature, column)
