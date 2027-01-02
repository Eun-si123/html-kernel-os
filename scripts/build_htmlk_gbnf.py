#!/usr/bin/env python3
"""Derive a GBNF grammar for HTMLK from the compiler's own public metadata.

Why this exists: a grammar-constrained decoder can only help an agent if the
grammar is the language's grammar. Hand-copying tag and attribute lists into a
GBNF file would drift from `compiler/` on the next language change, so this
script builds the grammar from `compiler.diagnostics.describe()` -- the same
compiler-derived tables that `htmlk describe --brief` publishes -- and a test
fails when the committed `agent-evals/comparison/htmlk.gbnf` no longer matches.

What the grammar does and does not constrain:

  * It fixes the document shape: one fenced block, a `<program>` or `<kernel>`
    root, only tags the compiler knows, and each tag only inside a parent the
    compiler accepts, with matched open/close names.
  * Each attribute may appear only on tags that declare it, and its value is an
    integer expression, a condition, a literal number, an identifier, a member
    path, a type name, a parameter list or a literal list, chosen from a small
    table below.
  * It does not decide names, values, array lengths, loop iteration counts,
    step budgets or typing. A program can satisfy the grammar and still be
    refused by `htmlk check`; that refusal is the treatment's remaining work
    and is measured separately.

GBNF has no back-references, so a generic `<x>...</x>` rule cannot check that
the closing name matches. Every tag therefore gets its own rule pair, which
also carries the compiler's parent table into the grammar.

Usage:
    python3 scripts/build_htmlk_gbnf.py            # write the .gbnf file
    python3 scripts/build_htmlk_gbnf.py --check    # fail on drift, write nothing
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import describe  # noqa: E402

OUT = ROOT / "agent-evals" / "comparison" / "htmlk.gbnf"

# Constant, language-independent parts of the grammar. Everything that names a
# tag, a parent or an attribute comes from the compiler instead.
FIXED = r"""
# ---- document frame: exactly one fenced block, no prose -------------------
root ::= fence ws document ws close
fence ::= "```html\n"
close ::= "```"
document ::= el-program | el-kernel

# ---- whitespace and identifiers ------------------------------------------
ws ::= [ \t\n]*
ident ::= [A-Za-z_] [A-Za-z_0-9]*
num ::= [0-9]+ | "0x" [0-9A-Fa-f]+
type ::= "u32" | "u64" | "i32" | "i64" | ident
arrtype ::= ( "u32" | "u64" | "i32" | "i64" ) "[]"

# ---- integer expressions (a value, never a condition) --------------------
exp ::= unary ( ws op ws unary )*
op ::= "+" | "-" | "*" | "/" | "%" | amp | "|" | "^" | shl | shr
shl ::= "&lt;&lt;" | "<<"
shr ::= "&gt;&gt;" | ">>"
# A literal ampersand and its entity are equivalent (the parser unescapes both).
amp ::= "&amp;" | "&"
unary ::= ( "+" | "-" | "~" )? primary
primary ::= num | path | call | "(" ws exp ws ")"
path ::= ident ( "." ident | "[" ws exp ws "]" )*
call ::= ident "(" ws ( exp ( ws "," ws exp )* )? ws ")"

# ---- conditions: a comparison is a condition, never a number ------------
comp ::= "==" | "!=" | "&lt;=" | "&gt;=" | "&lt;" | "&gt;" | "<=" | ">=" | "<" | ">"
cterm ::= exp ws comp ws exp
cond ::= ( "not" ws )? cterm ( ws ( "and" | "or" ) ws ( "not" ws )? cterm )*

# ---- literal lists and parameter lists ----------------------------------
numlist ::= num ( ws "," ws num )*
# Console text inside <print>...</print>: no child elements, no < character.
text ::= ( [^<>] )*
# <print newline="true|false"> and stream="stdout|stderr" values.
newlineval ::= "true" | "false"
streamval ::= "stdout" | "stderr"
# A bytes text="..." literal: any character except a double quote or backslash,
# or one of the four supported backslash escapes (\n, \t, \\, \").
attrtext ::= ( [^"\\] | "\\" ( "n" | "t" | "\\" | "\"" ) )*
params ::= ( ident ws ":" ws ( type | arrtype ) ( ws "," ws ident ws ":" ws ( type | arrtype ) )* )?
modulepath ::= [A-Za-z0-9._/-]+

# ---- a module file (functions and imports only); not a generation root --
fragment ::= ws ( ( el-import | el-function ) ws )*
"""

# A GBNF string holding one double quote, as it must appear in the grammar text.
QUOTE = r'"\""'

# Two tags need a hand-written shape. <print> is a value print
# (`<print value="x"/>`), a raw bytes print (`<print value="s" length="n"/>`)
# or a console text print (`<print>text</print>`), and the compiler refuses a
# value plus a text body (HK105_TEXT) -- one rule cannot say "one or the other"
# while keeping the refused mix out. A bytes print pairs value with length; a
# length alone is refused, so it never appears by itself.
SPECIAL = {
    "print": [
        # Attributes are order-free on every tag; <print> needs value= (plus
        # optional length= and newline= in any order) when self-closing, and only
        # newline= before a text body, so the refused value+text mix stays out.
        'el-print ::= "<" "print" ( at-print-newline | at-print-length | at-print-stream )* '
        'at-print-value ( at-print-newline | at-print-length | at-print-stream )* ws "/>" '
        '| "<" "print" ( ( at-print-newline | at-print-stream ) ws )* '
        '">" text "</" "print" ">"',
        'at-print-value ::= ws "value" ws "=" ws ' + QUOTE + ' exp ' + QUOTE,
        'at-print-length ::= ws "length" ws "=" ws ' + QUOTE + ' exp ' + QUOTE,
        'at-print-newline ::= ws "newline" ws "=" ws ' + QUOTE + ' newlineval ' + QUOTE,
        'at-print-stream ::= ws "stream" ws "=" ws ' + QUOTE + ' streamval ' + QUOTE,
    ],
}

# Attribute value category per attribute name. A name missing from this table
# is a generator error, not a silently permissive rule.
# A <case> value is an integer literal, not an expression, so it gets its own
# category even though the attribute is spelled "value".
CASE_VALUE = "num"

VALUES = {
    "name": "path",          # variable, member path, function or struct name
    "value": "exp",
    "index": "exp",
    "expr": "exp",
    "code": "exp",
    "test": "cond",
    "from": "num",
    "to": "num",
    "times": "num",
    "max": "num",
    # argv index for both <input arg="k"> and <read arg="k">; the compiler
    # accepts only a positive decimal literal 1..2147483647 at check time.
    "arg": "num",
    # <input ok="flag"> names a pre-declared bool variable (Linux only).
    "ok": "ident",
    "length": "num",
    "values": "numlist",
    "type": "type",
    "params": "params",
    "returns": "type",
    "max_depth": "num",
    "arch": "ident",
    "into": "ident",
    "count": "ident",
    "mode": "ident",
    "eof": "ident",
    # <read mode="bytes" want="limit"> and <read mode="line" truncated="cut">
    # each name a pre-declared u64 / bool variable (Linux only).
    "want": "ident",
    "truncated": "ident",
    "newline": "newlineval",
    "stream": "streamval",
    "text": "attrtext",
    "path": "modulepath",
}


# The compiler treats an <elseif>, <case> or <default> body as an ordinary
# statement block of its parent block (compiler/language.py:
# `parent = {"elseif": "if", "case": "if", "default": "if"}.get(parent, parent)`),
# while describe()'s parent table records only where those tags may be placed.
# The grammar follows the compiler, not the shorter table.
BLOCK_ALIAS = {"elseif": "if", "elif": "if", "case": "if", "default": "if"}


def _tag_rules(tags: dict) -> list[str]:
    children: dict[str, list[str]] = {name: [] for name in tags}
    for name, spec in sorted(tags.items()):
        for parent in spec["parents"]:
            if parent in children:
                children[parent].append(name)
    for alias, block in BLOCK_ALIAS.items():
        children[alias] = list(children[block])
    lines: list[str] = []
    lines.append("# ---- one rule pair per compiler tag (parent table included) ----")
    for name in sorted(tags):
        if name in SPECIAL:
            lines.extend(SPECIAL[name])
            continue
        attributes = sorted(tags[name]["attributes"])
        body = " | ".join(f"el-{child}" for child in sorted(children[name]))
        if body:
            lines.append(f"el-{name} ::= \"<\" \"{name}\" at-{name} ( \"/>\" | \">\" body-{name} \"</\" \"{name}\" \">\" )")
        else:
            # A tag that holds no child keeps its self-closing form only:
            # <halt></halt> is a dead end that a weak model will happily nest.
            lines.append(f"el-{name} ::= \"<\" \"{name}\" at-{name} ws \"/>\"")
        required = sorted(tags[name].get("required_attributes", []))
        if attributes and attributes == required and len(attributes) == 1:
            # One attribute, and the compiler requires it: exactly once, no
            # alternative spelling to choose between.
            lines.append(f"at-{name} ::= at-{name}-{attributes[0]}")
        elif attributes:
            alternation = " | ".join(f"at-{name}-{attribute}" for attribute in attributes)
            lines.append(f"at-{name} ::= ( {alternation} )*")
        else:
            lines.append(f"at-{name} ::= ws")
        for attribute in attributes:
            value = VALUES.get(attribute)
            if name == "case" and attribute == "value":
                value = CASE_VALUE
            if value is None:
                raise SystemExit(f"no value category for attribute {attribute!r} of <{name}>")
            lines.append(f"at-{name}-{attribute} ::= ws \"{attribute}\" ws \"=\" ws \"\\\"\" {value} \"\\\"\"")
        if body:
            lines.append(f"body-{name} ::= ws ( ( {body} ) ws )*")
    return lines


# describe() omits <import>: it is resolved before parsing, so it is not in the
# parser's tag table, but it is a real root-level element (see the compiler's
# module notes). The grammar keeps it at the two document roots.
EXTRA_TAGS = {"import": {"parents": ["kernel", "program"], "attributes": ["path"],
                         "required_attributes": ["path"]}}


def generate() -> str:
    metadata = describe()
    tags = dict(metadata["tags"])
    tags.update(EXTRA_TAGS)
    # <elif> is the compiler's accepted alias of <elseif> (TAG_ALIASES in
    # compiler/language.py); describe() lists one spelling.
    tags["elif"] = {"parents": list(tags["elseif"]["parents"]),
                    "attributes": list(tags["elseif"]["attributes"]),
                    "required_attributes": list(tags["elseif"]["required_attributes"])}
    text = [
        "# HTMLK (HTML Kernel Language) grammar for grammar-constrained decoding.",
        "# Generated by scripts/build_htmlk_gbnf.py from compiler/diagnostics.py",
        "# (`describe()`), i.e. the same tables `htmlk describe --brief` prints.",
        "# Do not edit by hand: change the generator or the compiler, then rerun it.",
        "# The grammar constrains tags, parents, attribute names and value shape.",
        "# It cannot check types, limits, names or budgets; `htmlk check` still does.",
    ]
    text.append(FIXED.strip("\n"))
    text.append("")
    text.extend(_tag_rules(tags))
    return "\n".join(text).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true",
                        help="verify the committed file matches the compiler; write nothing")
    args = parser.parse_args()
    payload = generate()
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if current != payload:
            print(f"HTMLK_GBNF_DRIFT {OUT.relative_to(ROOT)}", file=sys.stderr)
            return 1
        print(f"HTMLK_GBNF_OK {digest}")
        return 0
    OUT.write_text(payload, encoding="utf-8")
    print(f"HTMLK_GBNF_BYTES={len(payload.encode('utf-8'))}")
    print(f"HTMLK_GBNF_RULES={sum(1 for line in payload.splitlines() if ' ::= ' in line)}")
    print(f"HTMLK_GBNF_SHA256={digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
