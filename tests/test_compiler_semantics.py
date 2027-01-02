"""Issue #11: pin the shared HTML-like compiler surface and rejection boundary.

Every case here is taken from the actual behavior of ``compiler/language.py``
and ``compiler/htmlk.py`` and is described for readers in
``docs/M2_SYNTAX_BOUNDARY.md``.  ``scripts/htmlk_check.py --describe --json``
exposes the same tag/attribute tables to machine clients, so the documentation
table is compared against the compiler tables instead of being trusted.

The invalid cases assert an *explicit* diagnostic: an error with a source
position (or a clearly worded whole-document error).  None of them may be
silently accepted, and none may produce C.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler.diagnostics import describe
from compiler.htmlk import CompileError, compile_html
from compiler.language import (
    ALLOWED,
    CHILDREN,
    MAX_OUTPUT_BYTES,
    MAX_SOURCE_BYTES,
    REQUIRED,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "kernel.html"
DOC = ROOT / "docs" / "M2_SYNTAX_BOUNDARY.md"
CLI = ROOT / "compiler" / "htmlk.py"
POSITION = re.compile(r"line (\d+), column (\d+):")
PROGRAM_FOR_USER = ("<program><main><let name=\"x\" value=\"3\"/>"
                    "<print value=\"x\"/><halt/></main></program>")


def kernel(body: str) -> str:
    return f'<kernel arch="x86_64"><onboot>{body}</onboot></kernel>'


def program(body: str, functions: str = "") -> str:
    return f"<program>{functions}<main>{body}</main></program>"


def message_bytes(generated: str) -> list[bytes]:
    """Return every emitted literal byte string, in source order."""
    return [bytes(int(part, 16) for part in re.findall(r"0x([0-9a-f]{2})", block))
            for block in re.findall(r"message\[\] = \{([^}]*)\}", generated)]


# One accepted source per documented tag, covering every allowed attribute at
# least once.  The coverage assertion below turns a compiler-side tag or
# attribute addition into a test failure until the matrix and docs are updated.
SURFACE: list[tuple[str, str, str]] = [
    ("kernel root with arch", '<kernel arch="x86_64"><onboot><print>x</print></onboot></kernel>', "kernel"),
    ("kernel root without arch", "<kernel><onboot><print>x</print></onboot></kernel>", "kernel"),
    ("program/main root aliases", program('<print value="1"/>'), "linux"),
    ("print text", kernel("<print>plain text</print>"), "kernel"),
    ("print value", kernel('<let name="x" value="1"/><print value="x + 1"/>'), "kernel"),
    ("print text without a newline",
     kernel('<let name="x" value="1"/><print newline="false">n=</print><print value="x"/>'),
     "kernel"),
    ("bytes text literal (Linux only)",
     program('<let name="s" type="bytes" length="8" text="hi"/>'
             '<print value="s" length="2"/><halt/>'), "linux"),
    ("bytes print slice with offset (Linux only)",
     program('<let name="s" type="bytes" length="8" text="hi"/>'
             '<print value="s" offset="1" length="1"/><halt/>'), "linux"),
    ("bytes text literal with count (Linux only)",
     program('<let name="n" type="u64" value="0"/>'
             '<let name="s" type="bytes" length="8" text="hi" count="n"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("let with type", kernel('<let name="x" type="u32" value="1"/><print value="x"/>'), "kernel"),
    ("let inferred", kernel('<let name="x" value="1"/><set name="x" value="x + 1"/><print value="x"/>'), "kernel"),
    ("struct fields and field write",
     '<kernel><struct name="Point"><field name="x" type="i64"/><field name="y" type="u32"/></struct>'
     '<onboot><let name="p" type="Point"/><set name="p.x" value="-2"/>'
     '<print value="p.x + i64(p.y)"/><halt/></onboot></kernel>', "kernel"),
    ("array type and length", kernel('<array name="a" type="u64" length="2"/>'
                                     '<store name="a" index="0" value="7"/><print value="a[0]"/>'), "kernel"),
    ("array values", kernel('<array name="a" values="1, -2"/><print value="a[1]"/>'), "kernel"),
    ("if and else", kernel('<let name="x" value="1"/>'
                           '<if test="x == 1"><print>yes</print><else><print>no</print></else></if>'), "kernel"),
    ("flat elseif chain", kernel('<let name="x" value="1"/>'
                                 '<if test="x == 2"><print>two</print></if>'
                                 '<elseif test="x == 1"><print>one</print>'
                                 '<else><print>other</print></else></elseif>'), "kernel"),
    ("repeat", kernel('<repeat times="2"><print>x</print></repeat>'), "kernel"),
    ("for", kernel('<for name="i" from="0" to="2"><print value="i"/></for>'), "kernel"),
    ("while with break", kernel('<let name="n" value="0"/>'
                                '<while test="n &lt; 3" max="3"><break/></while>'
                                '<print value="n"/>'), "kernel"),
    ("continue", kernel('<repeat times="2"><continue/></repeat><print>x</print>'), "kernel"),
    ("function and return",
     '<kernel><function name="double" params="x:u64" returns="u64">'
     '<return value="x * 2"/></function>'
     '<onboot><print value="double(2)"/></onboot></kernel>', "kernel"),
    ("switch with cases and a default",
     kernel('<let name="x" value="2"/><switch expr="x">'
            '<case value="1"><print>one</print></case>'
            '<case value="2"><print value="x"/></case>'
            '<default><print>other</print></default></switch><halt/>'), "kernel"),
    ("struct parameter and struct array",
     '<kernel><struct name="Point"><field name="x" type="i64"/></struct>'
     '<function name="get" params="p:Point" returns="i64">'
     '<return value="p.x"/></function>'
     '<onboot><array name="pts" type="Point" length="2"/>'
     '<let name="p" type="Point"/><set name="p.x" value="5"/>'
     '<set name="pts[1].x" value="p.x"/>'
     '<print value="get(p)"/><print value="pts[1].x"/><halt/></onboot></kernel>', "kernel"),
    ("halt", kernel("<print>x</print><halt/>"), "kernel"),
    ("halt code for Ring3", program('<print value="1"/><halt code="0"/>'), "user"),
    ("halt code on Linux", program('<print value="1"/><halt code="3"/>'), "linux"),
    ("print stream stderr on Linux",
     program('<print stream="stderr">err</print><print stream="stdout">out</print><halt/>'),
     "linux"),
    ("void early bare return",
     program('<print>ok</print><halt/>',
             '<function name="v" params="" returns="void">'
             '<if test="1 == 1"><return/></if></function>'), "linux"),
    ("input from stdin (Linux only)",
     program('<input name="n" type="u64"/><print value="n"/><halt/>'), "linux"),
    ("input from argv (Linux only)",
     program('<input name="n" type="u64" arg="1"/><print value="n"/><halt/>'), "linux"),
    ("input with ok flag (Linux only)",
     program('<let name="done" type="bool" value="false"/>'
             '<input name="n" type="u64" arg="1" ok="done"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("read a line into a bytes buffer (Linux only)",
     program('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<let name="done" type="bool" value="false"/>'
             '<read into="buf" count="n" mode="line" eof="done"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("read a word into a bytes buffer (Linux only)",
     program('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" mode="word"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("read raw bytes with want (Linux only)",
     program('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<let name="want" type="u64" value="4"/>'
             '<let name="done" type="bool" value="false"/>'
             '<read into="buf" count="n" mode="bytes" want="want" eof="done"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("read a truncated line with truncated flag (Linux only)",
     program('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<let name="done" type="bool" value="false"/>'
             '<let name="cut" type="bool" value="false"/>'
             '<read into="buf" count="n" mode="line" eof="done" truncated="cut"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("read argv[k] into a bytes buffer (Linux only)",
     program('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<read into="buf" count="n" arg="1"/>'
             '<print value="n"/><halt/>'), "linux"),
    ("call statement and void function",
     '<program><function name="bump" params="a:u64[],n:u64" returns="void">'
     '<store name="a" index="0" value="n"/></function>'
     '<main><array name="a" type="u64" length="2"/><call value="bump(a, 7)"/>'
     '<print value="a[0]"/><halt/></main></program>', "linux"),
    ("bounded recursion with max_depth (Linux only)",
     '<program><function name="down" params="n:u64" returns="u64" max_depth="100">'
     '<if test="n == 0"><return value="0"/></if>'
     '<return value="down(n - 1)"/></function>'
     '<main><print value="down(3)"/><halt/></main></program>', "linux"),
]

# (label, source, target, diagnostic fragment, must carry line/column)
INVALID: list[tuple[str, str, str, str, bool]] = [
    # Malformed nested / closed tags.
    ("mismatched closing tag",
     '<kernel><onboot><repeat times="2"><print>x</print></onboot></kernel>',
     "kernel", r"unexpected closing tag </onboot>", True),
    ("stray closing tag",
     "<kernel><onboot><print>x</print></onboot></kernel></onboot>",
     "kernel", r"unexpected closing tag </onboot>", True),
    ("closing tag of the wrong kind",
     "<kernel><onboot><repeat times=\"1\"><print>x</print></if></onboot></kernel>",
     "kernel", r"unexpected closing tag </if>", True),
    ("unclosed root", "<kernel><onboot><print>x</print>",
     "kernel", r"expected closed <kernel><onboot>\.\.\.</onboot></kernel>; <onboot> is not closed", True),
    ("unclosed program root", "<program><main><print value=\"1\"/>",
     "kernel", r"expected closed <program><main>\.\.\.</main></program>; <main> is not closed", True),
    ("empty source", "", "kernel",
     r"expected a <kernel> or <program> root element with <onboot> or <main>", True),
    ("no output statement", "<kernel><onboot><halt/></onboot></kernel>",
     "kernel", r"at least one <print> is required", False),
    ("entrypoint without root", "<onboot><print>x</print></onboot>",
     "kernel", r"<onboot> is not allowed under <None>", True),
    ("two roots",
     '<kernel><onboot><print>x</print></onboot></kernel>'
     '<kernel><onboot><print>y</print></onboot></kernel>',
     "kernel", r"only one x86_64 <kernel> or <program> root", True),
    ("two entrypoints",
     "<kernel><onboot><print>x</print></onboot><onboot><print>y</print></onboot></kernel>",
     "kernel", r"only one <onboot> is allowed", True),
    ("element inside print",
     "<kernel><onboot><print>x<if test=\"1 == 1\"><print>y</print></if></print></onboot></kernel>",
     "kernel", r"<if> is not allowed under <print>", True),
    ("text outside print",
     "<kernel><onboot>loose text<print>x</print></onboot></kernel>",
     "kernel", r"text is only allowed inside <print>", True),
    ("statement after halt", kernel('<print>x</print><halt/><print>y</print>'),
     "kernel", r"no statements are allowed after <halt/>", True),
    ("else without if", kernel("<else><print>x</print></else>"),
     "kernel", r"a top-level <else> must directly follow an </if>, </elseif> or </elif>", True),
    ("elseif without a preceding if", kernel('<print>a</print><elseif test="1 == 1"><print>b</print></elseif>'),
     "kernel", r"an <elseif> must directly follow an </if>, </elseif> or </elif>", True),
    ("elseif after the final else",
     kernel('<if test="1 == 1"><print>a</print></if><elseif test="2 == 2"><print>b</print></elseif>'
            '<else><print>c</print></else><elseif test="3 == 3"><print>d</print></elseif>'),
     "kernel", r"already ends with <else>|cannot follow a final <else>", True),
    ("two statement-level else in one chain",
     kernel('<if test="1 == 2"><print>a</print></if><elseif test="1 == 3"><print>b</print></elseif>'
            '<else><print>c</print></else><else><print>d</print></else>'),
     "kernel", r"already ends with <else>", True),
    ("elif without a preceding if", kernel('<elif test="1 == 1"><print>a</print></elif>'),
     "kernel", r"an <elif> must directly follow an </if>, </elseif> or </elif>", True),
    ("elseif without test", kernel('<if test="1 == 1"><print>a</print></if><elseif><print>b</print></elseif>'),
     "kernel", r"invalid attributes on <elseif>", True),
    ("two else in one if",
     kernel('<if test="1 == 1"><else><print>a</print></else>'
            "<else><print>b</print></else></if>"),
     "kernel", r"<if> may contain at most one <else>", True),
    ("else before a later sibling",
     kernel('<if test="1 == 1"><else><print>a</print></else><print>b</print></if>'),
     "kernel", r"<else> must be the final child of <if>", True),
    ("return outside a function", kernel('<return value="1"/>'),
     "kernel", r"<return> is not allowed under <onboot>", True),
    ("break outside a loop", kernel("<break/><print>x</print>"),
     "kernel", r"<break> is not allowed under <onboot>", True),
    ("function without final return",
     '<kernel><function name="f" params="" returns="u64">'
     '<let name="x" value="1"/></function><onboot><print>x</print></onboot></kernel>',
     "kernel", r"<function> must end with a top-level <return", True),
    ("program root on the kernel target", program('<print value="1"/>'),
     "kernel", r"<program><main> is for Linux or Ring3 user apps", False),
    ("implicit program statements mixed with main",
     '<program><print>x</print><main><print>y</print></main></program>',
     "linux", r"implicit program statements cannot mix with <main> or <function>", True),
    # Duplicate and invalid attributes.
    ("duplicate attribute on print",
     '<kernel><onboot><print value="1" value="2"/></onboot></kernel>',
     "kernel", r"duplicate attributes on <print>", True),
    ("duplicate attribute on let",
     kernel('<let name="x" name="y" value="1"/><print value="x"/>'),
     "kernel", r"duplicate attributes on <let>", True),
    ("duplicate attribute on root",
     '<kernel arch="x86_64" arch="x86_64"><onboot><print>x</print></onboot></kernel>',
     "kernel", r"duplicate attributes on <kernel>", True),
    ("unknown attribute", kernel('<print value="1" extra="2"/>'),
     "kernel", r"invalid attributes on <print>", True),
    ("missing required attribute", '<kernel><onboot><repeat><print>x</print></repeat></onboot></kernel>',
     "kernel", r"invalid attributes on <repeat>", True),
    ("attribute without a value", "<kernel><onboot><print value>x</print></onboot></kernel>",
     "kernel", r"missing value for attribute 'value' on <print>; write value=\"\.\.\.\"", True),
    ("required attribute without a value",
     '<kernel><onboot><repeat times><print>x</print></repeat></onboot></kernel>',
     "kernel", r"missing value for attribute 'times' on <repeat>", True),
    ("two attributes without values",
     '<kernel><onboot><while test max><print>x</print></while></onboot></kernel>',
     "kernel", r"missing values for attributes 'max', 'test' on <while>", True),
    ("empty value expression", kernel('<print value=""/>'),
     "kernel", r"expression must contain 1\.\.256 UTF-8 bytes", True),
    ("value and text together", kernel('<print value="1">text</print>'),
     "kernel", r'<print value="\.\.\."/> cannot contain text', True),
    ("unknown type", kernel('<let name="x" type="i16" value="1"/><print value="x"/>'),
     "kernel", r"only type=u32/u64/i32/i64/bool is implemented", True),
    ("array values and length together",
     kernel('<array name="a" values="1, 2" length="2"/><print value="a[0]"/>'),
     "kernel", r"array values and length are mutually exclusive", True),
    ("non-integer array values", kernel('<array name="a" values="1, 2.5"/><print value="a[0]"/>'),
     "kernel", r"array values require 1\.\.64 decimal integer literals", True),
    ("array length above the limit",
     kernel('<array name="a" type="u64" length="65"/><print value="a[0]"/>'),
     "kernel", r"array length must be a decimal integer between 1 and 64", True),
    ("descending for range", kernel('<for name="i" from="3" to="1"><print value="i"/></for>'),
     "kernel", r"for requires ascending inclusive u64 bounds", True),
    ("while above the limit",
     kernel('<while test="1 == 1" max="65"><print>x</print></while>'),
     "kernel", r"while max must be between 0 and 64", True),
    ("halt code outside 0..255", kernel('<print>x</print><halt code="256"/>'),
     "kernel", r"halt code must be a decimal integer between 0 and 255", True),
    ("halt code on the kernel target", kernel('<print>x</print><halt code="1"/>'),
     "kernel", r"halt code is only valid on the Linux and native Ring3 user targets", True),
    ("print stream unknown value", kernel('<print stream="err">x</print>'),
     "kernel", r"stream must be \"stdout\" or \"stderr\"", True),
    ("print stream stderr on the kernel target", kernel('<print stream="stderr">x</print>'),
     "kernel", r'stream="stderr" is only supported on the Linux target', True),
    ("print stream stderr on Ring3", program('<print stream="stderr">x</print><halt/>'),
     "user", r'stream="stderr" is only supported on the Linux target', True),
    ("void return with a value",
     program('<print>ok</print><halt/>',
             '<function name="v" params="" returns="void"><return value="1"/></function>'),
     "linux", r"has no value to return", True),
    ("bare return in a value function",
     program('<print>ok</print><halt/>',
             '<function name="v" params="" returns="u64"><return/></function>'),
     "linux", r"must return one", True),
    # Limits.
    ("print text above 4096 bytes", kernel("<print>" + "A" * 4097 + "</print>"),
     "kernel", r"<print> must contain 1\.\.4096 UTF-8 bytes", True),
    ("estimated output above 16384 bytes",
     kernel("<print>" + "A" * 4095 + "</print><print>" + "B" * 4095 + "</print>"
            "<print>" + "C" * 4095 + "</print><print>" + "D" * 4096 + "</print>"),
     "kernel", r"estimated output exceeds 16384 bytes", True),
    ("expression above 256 bytes", kernel('<print value="1' + "+1" * 200 + '"/>'),
     "kernel", r"expression must contain 1\.\.256 UTF-8 bytes", True),
    ("expression above 64 AST nodes",
     kernel('<print value="(1' + "+1" * 40 + ')"/>'),
     "kernel", r"expression too complex \(over 64 AST nodes\)", True),
    ("too many nodes or too deep nesting",
     kernel('<repeat times="1">' * 14 + "<print>x</print>" + "</repeat>" * 14),
     "kernel", r"source contains too many nodes or deeply nested elements", True),
    ("source above 128 KiB", None, "kernel", r"source exceeds 131072 bytes", True),
    # Unsupported syntax.
    ("DOCTYPE declaration",
     "<!DOCTYPE html><kernel><onboot><print>x</print></onboot></kernel>",
     "kernel", r"declarations / DOCTYPE are not valid kernel source", True),
    ("processing instruction",
     "<?php echo 1; ?><kernel><onboot><print>x</print></onboot></kernel>",
     "kernel", r"processing instructions are not valid kernel source", True),
    ("unterminated comment", kernel("<print>x</print><!-- oops"),
     "kernel", r"only complete <!-- \.\.\. --> comments are supported", True),
    ("comment inside print", kernel("<print>x<!--bad--></print>"),
     "kernel", r"comments within <print> are not supported", True),
    ("unknown tag", kernel("<div/><print>x</print>"),
     "kernel", r"<div> is not allowed under <onboot>", True),
    ("script-like tag", kernel("<script>alert(1)</script><print>x</print>"),
     "kernel", r"<script> is not allowed under <onboot>", True),
    ("string literal expression", kernel('<print value="\'a\'"/>'),
     "kernel", r"unsupported expression syntax|invalid expression", True),
    ("list literal expression", kernel('<print value="[1, 2]"/>'),
     "kernel", r"unsupported expression syntax|invalid expression", True),
    ("routine call expression", kernel('<print value="__import__(\'os\')"/>'),
     "kernel", r"unsupported function call|invalid expression|undefined function", True),
    ("attribute access expression", kernel('<print value="x.real"/>'),
     "kernel", r"unsupported expression syntax|undefined variable", True),
    ("float literal expression", kernel('<print value="1.5"/>'),
     "kernel", r"unsupported expression syntax|invalid expression", True),
    ("exponent operator expression", kernel('<print value="2 ** 3"/>'),
     "kernel", r"unsupported binary operator", True),
    ("conditional expression", kernel('<print value="1 if 2 else 3"/>'),
     "kernel", r"unsupported expression syntax|invalid expression", True),
    ("chained comparison", kernel('<print value="1 < 2 < 3"/>'),
     "kernel", r"chained|unsupported|invalid expression", True),
    ("division by a zero literal", kernel('<print value="1 / 0"/>'),
     "kernel", r"division or remainder by zero literal", True),
    ("literal array index out of bounds",
     kernel('<array name="a" type="u64" length="2"/><print value="a[5]"/>'),
     "kernel", r"array index 5 out of bounds for length 2", True),
    ("negative literal array index",
     kernel('<array name="a" type="u64" length="2"/><print value="a[-1]"/>'),
     "kernel", r"array index -1 out of bounds for length 2", True),
    ("non-boolean if test", kernel('<if test="42"><print>x</print></if>'),
     "kernel", r"expected boolean expression, got number", True),
    ("number expected, comparison given",
     kernel('<let name="x" value="1 == 1"/><print value="x"/>'),
     "kernel", r"expected number expression, got boolean", True),
    ("undefined variable", kernel('<print value="missing"/>'),
     "kernel", r"undefined variable", True),
    ("redeclared variable",
     kernel('<let name="x" value="1"/><let name="x" value="2"/><print value="x"/>'),
     "kernel", r"variable 'x' is already declared in this scope", True),
    ("invalid identifier", kernel('<let name="hello-world" value="1"/><print value="x"/>'),
     "kernel", r"invalid variable name", True),
    ("duplicate function", '<kernel><function name="f" params="" returns="u64">'
     '<return value="1"/></function><function name="f" params="" returns="u64">'
     '<return value="2"/></function><onboot><print>x</print></onboot></kernel>',
     "kernel", r"function 'f' already defined", True),
    ("duplicate parameter",
     '<kernel><function name="f" params="a:u64, a:u64" returns="u64">'
     '<return value="a"/></function><onboot><print>x</print></onboot></kernel>',
     "kernel", r"duplicate parameter 'a'", True),
    ("unknown function", kernel('<print value="nope(1)"/>'),
     "kernel", r"undefined function 'nope'", True),
    ("wrong argument count",
     '<kernel><function name="f" params="a:u64" returns="u64"><return value="a"/></function>'
     '<onboot><print value="f(1, 2)"/></onboot></kernel>',
     "kernel", r"function 'f' expects 1 arguments; got 2", True),
    # <switch> placement and values.
    ("switch without a case", kernel('<switch expr="1"><default><print>x</print>'
                                      '</default></switch>'),
     "kernel", r"a <switch> needs at least one <case>", True),
    ("duplicate case value", kernel('<let name="x" value="1"/><switch expr="x">'
                                     '<case value="1"><print>a</print></case>'
                                     '<case value="0x1"><print>b</print></case>'
                                     '</switch>'),
     "kernel", r"duplicate <case> value 0x1 in one <switch>", True),
    ("two defaults", kernel('<let name="x" value="1"/><switch expr="x">'
                             '<case value="1"><print>a</print></case>'
                             '<default><print>b</print></default>'
                             '<default><print>c</print></default></switch>'),
     "kernel", r"a <switch> may contain at most one <default>", True),
    ("case after the default", kernel('<let name="x" value="1"/><switch expr="x">'
                                       '<default><print>b</print></default>'
                                       '<case value="1"><print>a</print></case>'
                                       '</switch>'),
     "kernel", r"<case> cannot follow the final <default>", True),
    ("case value is not a literal", kernel('<let name="x" value="1"/>'
                                            '<switch expr="x">'
                                            '<case value="x"><print>a</print></case>'
                                            '</switch>'),
     "kernel", r"<case> value 'x' must be an integer literal", True),
    ("case outside a switch", kernel('<case value="1"><print>a</print></case>'),
     "kernel", r"<case> is not allowed under <onboot>", True),
    ("else after a switch", kernel('<let name="x" value="1"/><switch expr="x">'
                                    '<case value="1"><print>a</print></case>'
                                    '</switch><else><print>b</print></else>'),
     "kernel", r"an <else> cannot continue a <switch>", True),
]


def padded_source(size: int) -> str:
    """A valid program padded with a comment to an exact UTF-8 byte size."""
    base = kernel("<!----><print>x</print><halt/>")
    pad = size - len(base)
    return kernel("<!--" + "p" * pad + "--><print>x</print><halt/>")


def oversized_source() -> str:
    """A source exactly one byte above the documented limit."""
    return padded_source(MAX_SOURCE_BYTES + 1)


class SurfaceTests(unittest.TestCase):
    def test_every_documented_tag_and_attribute_is_accepted(self):
        entry = {"kernel": "void kernel_main(void)",
                 "linux": "int main(void)",
                 "user": "void htmlk_user_main(void)"}
        for label, source, target in SURFACE:
            with self.subTest(label=label, target=target):
                generated = compile_html(source, target=target)
                if 'arg="' in source:
                    # argv access needs the process arguments in main.
                    self.assertIn("int main(int argc, char **argv)", generated)
                else:
                    self.assertIn(entry[target], generated)

    def test_matrix_covers_the_whole_compiler_table(self):
        used_tags = set()
        used_attributes = set()
        for _, source, _ in SURFACE:
            used_tags |= set(re.findall(r"<([a-z]+)[\s/>]", source))
            used_attributes |= set(re.findall(r"\b([a-z_]+)=\"", source))
        self.assertEqual(set(CHILDREN) - used_tags, set())
        missing = set().union(*ALLOWED.values()) - used_attributes
        self.assertEqual(missing, set(),
                         f"surface matrix does not exercise attributes: {sorted(missing)}")

    def test_explicit_for_alias_and_nested_control_flow(self):
        source = kernel(
            '<let name="n" value="0"/>'
            '<while test="n &lt; 3" max="3">'
            '<for name="i" from="0" to="1">'
            '<if test="i == 0"><print value="n"/><else><continue/></else></if>'
            '</for><set name="n" value="n + 1"/></while><halt/>')
        generated = compile_html(source)
        self.assertIn("for (uint64_t htmlk_loop_", generated)
        self.assertIn("continue;", generated)
        self.assertIn("htmlk_v_n = ", generated)

    def test_shadowing_and_scope_limits_are_real(self):
        generated = compile_html(kernel(
            '<let name="x" value="1"/><repeat times="1">'
            '<let name="x" value="2"/><print value="x"/></repeat><print value="x"/>'))
        self.assertIn("uint64_t htmlk_v_x = UINT64_C(1);", generated)
        self.assertIn("uint64_t htmlk_block_", generated)
        self.assertEqual(generated.count("htmlk_print_u64(htmlk_"), 2)


class EntityTests(unittest.TestCase):
    def test_character_references_in_text(self):
        cases = {
            "a &amp; b": b"a & b\n",
            "a &lt; b &gt; c": b"a < b > c\n",
            "&#65;&#x42;": b"AB\n",
            "&quot;q&quot; &apos;s&apos;": b'"q" \'s\'\n',
            "a&AMP;b": b"a&b\n",
            "a&nbsp;b": "a\u00a0b\n".encode(),
            "caf&#233;": "caf\u00e9\n".encode(),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(message_bytes(compile_html(kernel(f"<print>{text}</print>"))),
                                 [expected])

    def test_unknown_reference_and_raw_ampersand_stay_literal(self):
        self.assertEqual(message_bytes(compile_html(kernel("<print>a&bogus;b</print>"))),
                         [b"a&bogus;b\n"])
        self.assertEqual(message_bytes(compile_html(kernel("<print>a & b</print>"))),
                         [b"a & b\n"])
        self.assertEqual(message_bytes(compile_html(kernel("<print>a &amp</print>"))),
                         [b"a &\n"])

    def test_escaped_markup_is_text_not_structure(self):
        generated = compile_html(kernel("<print>&lt;script&gt;alert(1)&lt;/script&gt;</print>"))
        self.assertEqual(message_bytes(generated), [b"<script>alert(1)</script>\n"])
        with self.assertRaisesRegex(CompileError, "not allowed under"):
            compile_html(kernel("<script>alert(1)</script><print>x</print>"))

    def test_references_decode_inside_quoted_attributes(self):
        generated = compile_html(kernel(
            '<let name="x" value="1"/><if test="x &lt; 2 and x &gt; 0"><print>ok</print></if>'))
        self.assertIn("htmlk_v_x < UINT64_C(2)", generated)
        self.assertIn("htmlk_v_x > UINT64_C(0)", generated)
        self.assertIn("&&", generated)


class DeterminismTests(unittest.TestCase):
    def test_same_source_gives_byte_identical_c(self):
        for source, target in ((EXAMPLE.read_text(), "kernel"),
                               (EXAMPLE.read_text(), "linux"),
                               (PROGRAM_FOR_USER, "user")):
            with self.subTest(target=target):
                first = compile_html(source, target=target)
                self.assertEqual(first, compile_html(source, target=target))
                self.assertEqual(hashlib.sha256(first.encode()).hexdigest(),
                                 hashlib.sha256(compile_html(source, target=target).encode()).hexdigest())
                self.assertNotIn(str(ROOT), first)
                self.assertNotIn(str(Path.home()), first)

    def test_generated_c_does_not_depend_on_hash_seed(self):
        probe = ("import hashlib,sys;"
                 "from compiler.htmlk import compile_html;"
                 "src=open(sys.argv[1]).read();"
                 "print(hashlib.sha256(compile_html(src,target='linux').encode()).hexdigest())")
        digests = set()
        for seed in ("0", "1", "4294967295"):
            environment = dict(os.environ, PYTHONHASHSEED=seed)
            result = subprocess.run([sys.executable, "-c", probe, str(EXAMPLE)],
                                    cwd=ROOT, capture_output=True, text=True,
                                    env=environment, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            digests.add(result.stdout.strip())
        self.assertEqual(len(digests), 1, digests)

    def test_cli_output_equals_in_process_output(self):
        source = kernel('<let name="x" value="3"/><print value="x * 2"/><halt/>')
        with tempfile.TemporaryDirectory() as directory:
            html = Path(directory) / "input.html"
            out = Path(directory) / "kernel.c"
            html.write_text(source, encoding="utf-8")
            result = subprocess.run([sys.executable, str(CLI), str(html), "--out", str(out)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), compile_html(source))


class RejectionTests(unittest.TestCase):
    def test_invalid_sources_fail_with_an_explicit_diagnostic(self):
        for label, source, target, fragment, positioned in INVALID:
            with self.subTest(label=label, target=target):
                document = oversized_source() if source is None else source
                with self.assertRaises(CompileError) as caught:
                    compile_html(document, target=target)
                message = str(caught.exception)
                self.assertRegex(message, fragment)
                self.assertTrue(message.strip(), "diagnostic must contain text")
                if positioned:
                    self.assertRegex(message, POSITION,
                                     f"{label}: expected a line/column position")
                else:
                    self.assertNotRegex(message, POSITION,
                                        f"{label}: documented as a whole-document error")

    def test_boundary_values_below_the_limits_are_accepted(self):
        print_limit = kernel("<print>" + "A" * 4096 + "</print>")
        self.assertIn("0x41", compile_html(print_limit))
        output_limit = kernel("<print>" + "A" * 4095 + "</print>" * 1 +
                              "<print>" + "B" * 4095 + "</print>"
                              "<print>" + "C" * 4095 + "</print>"
                              "<print>" + "D" * 4095 + "</print>")
        self.assertIn("0x44", compile_html(output_limit))
        source_limit = padded_source(MAX_SOURCE_BYTES)
        self.assertEqual(len(source_limit.encode()), MAX_SOURCE_BYTES)
        self.assertIn("0x78", compile_html(source_limit))
        thirteen = kernel('<repeat times="1">' * 13 + "<print>x</print>" + "</repeat>" * 13)
        self.assertIn("htmlk_loop_0", compile_html(thirteen))
        node_limit = kernel('<let name="x" value="1"/>' + "<print value=\"x\"/>" * 500)
        self.assertIn("htmlk_v_x", compile_html(node_limit))

    def test_limits_come_from_the_compiler_tables(self):
        self.assertEqual(MAX_OUTPUT_BYTES, 16384)
        self.assertEqual(MAX_SOURCE_BYTES, 131072)
        tags = describe()["tags"]
        self.assertEqual(set(tags), set(CHILDREN))
        self.assertEqual(describe()["limits"]["estimated_output_bytes"], MAX_OUTPUT_BYTES)
        self.assertEqual(describe()["limits"]["source_bytes"], MAX_SOURCE_BYTES)


class StructuralPositionTests(unittest.TestCase):
    """Structural failures name the exact line and column, not just the problem.

    Positions are 1-based. Source size and a missing root have no element of
    their own, so they point at line 1, column 1; a declaration, a processing
    instruction or a comment points at its own opening character, and an
    unclosed element points at the element whose closing tag is missing.
    """

    def position(self, source: str) -> tuple[int, int, str]:
        with self.assertRaises(CompileError) as caught:
            compile_html(source)
        message = str(caught.exception)
        matched = POSITION.match(message)
        self.assertIsNotNone(matched, message)
        return int(matched.group(1)), int(matched.group(2)), message

    def test_doctype_points_at_the_declaration(self):
        line, column, message = self.position("\n  <!DOCTYPE html>")
        self.assertEqual((line, column), (2, 3))
        self.assertIn("declarations / DOCTYPE", message)

    def test_processing_instruction_points_at_its_start(self):
        line, column, message = self.position(
            "<kernel><onboot>\n<print>x</print>\n<?php echo 1; ?>\n</onboot></kernel>")
        self.assertEqual((line, column), (3, 1))
        self.assertIn("processing instructions", message)

    def test_unterminated_comment_points_at_the_comment(self):
        line, column, message = self.position(
            "<kernel><onboot>\n<print>x</print>\n  <!-- oops")
        self.assertEqual((line, column), (3, 3))
        self.assertIn("only complete", message)

    def test_unclosed_element_is_located_where_its_closing_tag_is_missing(self):
        line, column, message = self.position("<kernel>\n  <onboot>\n<print>x</print>")
        self.assertEqual((line, column), (2, 3))
        self.assertIn("<onboot> is not closed", message)
        line, column, message = self.position("<kernel>\n  <onboot>\n<print>x</print>\n</onboot>")
        self.assertEqual((line, column), (1, 1))
        self.assertIn("<kernel> is not closed", message)

    def test_missing_root_and_source_size_point_at_line_one(self):
        self.assertEqual(self.position("")[:2], (1, 1))
        self.assertEqual(self.position(oversized_source())[:2], (1, 1))

    def test_valueless_attribute_points_at_its_element(self):
        line, column, message = self.position(
            "<kernel>\n  <onboot>\n<print value>x</print>\n  </onboot></kernel>")
        self.assertEqual((line, column), (3, 1))
        self.assertIn("missing value for attribute 'value'", message)

    def test_cli_json_reports_the_same_position_and_hint(self):
        source = "\n  <!DOCTYPE html>\n"
        with tempfile.TemporaryDirectory() as directory:
            html = Path(directory) / "bad.html"
            html.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk_check.py"),
                 str(html), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 1, result.stderr)
            diagnostic, = json.loads(result.stdout)["diagnostics"]
            self.assertEqual((diagnostic["line"], diagnostic["column"]), (2, 3))
            self.assertEqual(diagnostic["code"], "HK106_DOCUMENT")
            self.assertIn("start with <kernel> or <program>", diagnostic["hint"])
            self.assertIn("declarations / DOCTYPE", diagnostic["message"])
            human = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk_check.py"), str(html)],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(human.returncode, 1)
            self.assertIn(":2:3:", human.stderr)

    def test_valueless_attribute_hint_names_allowed_attributes(self):
        source = kernel("<print value>x</print>")
        with tempfile.TemporaryDirectory() as directory:
            html = Path(directory) / "bad.html"
            html.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "htmlk_check.py"),
                 str(html), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            diagnostic, = json.loads(result.stdout)["diagnostics"]
            self.assertEqual(diagnostic["code"], "HK102_ATTRS")
            self.assertIn("Allowed attributes: length, newline, offset, stream, value",
                          diagnostic["hint"])
            self.assertIn("bare name has no value", diagnostic["hint"])


class DiagnosticCliTests(unittest.TestCase):
    def test_invalid_file_exits_with_position_and_writes_no_output(self):
        with tempfile.TemporaryDirectory() as directory:
            html = Path(directory) / "bad.html"
            out = Path(directory) / "kernel.c"
            html.write_text(kernel('<print value="1 +"/>'), encoding="utf-8")
            result = subprocess.run([sys.executable, str(CLI), str(html), "--out", str(out)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn(str(html), result.stderr)
            self.assertRegex(result.stderr, POSITION)
            self.assertFalse(out.exists(), "invalid source must not produce C output")

    def test_whole_document_error_is_still_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            html = Path(directory) / "bad.html"
            out = Path(directory) / "kernel.c"
            html.write_text("<!DOCTYPE html>", encoding="utf-8")
            result = subprocess.run([sys.executable, str(CLI), str(html), "--out", str(out)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn("DOCTYPE", result.stderr)
            self.assertFalse(out.exists())


class DocumentationTests(unittest.TestCase):
    ROW = re.compile(r"^\| `\<([a-z]+)\>` \| (.+?) \| (.+?) \| (.+?) \|$")

    def table(self) -> dict[str, tuple[set[str], set[str], str]]:
        rows: dict[str, tuple[set[str], set[str], str]] = {}
        for line in DOC.read_text(encoding="utf-8").splitlines():
            match = self.ROW.match(line)
            if not match:
                continue
            attributes, required, parents = match.groups()[1:]
            rows[match.group(1)] = (set(re.findall(r"`([^`]+)`", attributes)),
                                    set(re.findall(r"`([^`]+)`", required)),
                                    parents)
        return rows

    def test_documented_table_matches_the_compiler_tables(self):
        self.assertTrue(DOC.is_file(), f"missing {DOC}")
        rows = self.table()
        self.assertEqual(set(rows), set(CHILDREN))
        for tag, (attributes, required, parents) in rows.items():
            with self.subTest(tag=tag):
                self.assertEqual(attributes, ALLOWED[tag])
                self.assertEqual(required, REQUIRED.get(tag, set()))
                expected = set(CHILDREN[tag]) - {None}
                if None in CHILDREN[tag]:
                    expected |= {"document root"}
                self.assertEqual(set(re.findall(r"`([^`]+)`", parents)) |
                                 ({"document root"} if "document root" in parents else set()),
                                 expected)

    def test_documented_function_print_rule_is_bytes_only(self):
        text = DOC.read_text(encoding="utf-8")
        row = next(line for line in text.splitlines()
                   if line.startswith("| `<print>` |"))
        self.assertIn('`function` only for bytes <print value="buf" length="n"/>',
                      row)
        self.assertIn("text/numeric <print> belong in <main>/<onboot>", row)
        self.assertIn(
            "Inside `<function>`, only the raw-bytes form\n"
            "`<print value=\"buf\" length=\"n\"/>` is accepted",
            text.replace("\r\n", "\n"))

    def test_documented_limits_match_the_compiler(self):
        text = DOC.read_text(encoding="utf-8")
        limits = describe()["limits"]
        for key in ("source_bytes", "estimated_output_bytes", "ast_nodes", "loop_max"):
            with self.subTest(limit=key):
                self.assertIn(f"| `{key}` | {limits[key]} |", text)


class M0PreservationTests(unittest.TestCase):
    def test_example_still_compiles_deterministically(self):
        source = EXAMPLE.read_text(encoding="utf-8")
        generated = compile_html(source)
        self.assertIn("void kernel_main(void)", generated)
        self.assertIn("serial_init();", generated)
        self.assertEqual(message_bytes(generated),
                         [b"Hello from HTML Kernel!\n", b"Native code, not a browser.\n"])
        self.assertEqual(generated, compile_html(source))

    @unittest.skipUnless(shutil.which("gcc"), "gcc is not installed")
    def test_example_builds_a_real_x86_64_object(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "kernel.c"
            target = Path(directory) / "kernel.o"
            source.write_text(compile_html(EXAMPLE.read_text(encoding="utf-8")),
                              encoding="utf-8")
            result = subprocess.run(
                ["gcc", "-std=c11", "-ffreestanding", "-fno-stack-protector",
                 "-fno-pie", "-Wall", "-Wextra", "-Werror", "-c", str(source),
                 "-o", str(target)],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertGreater(target.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
